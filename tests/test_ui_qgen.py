"""S7 문항 생성기: 라벨이 PDF 원문과 맞는지 걸러 내는 규칙 (LLM 호출 없이)."""
import json
import random

from src.ui import qgen as G
from src.ui import workspace as W

PAGE = "소비 전력 (평균) › 인쇄 25 °C에서 약 920 W\n인쇄 속도 A4 단면 분당 최대 34페이지\n저소음 모드 270 W"
CHUNKS = [
    {"chunk_id": "MAN-LASER-CVL2508#p622#01", "document_id": "MAN-LASER-CVL2508", "pdf_page": 622,
     "applicable_models": ["MFC-L2805DW"], "section": "부록 > 사양 › 일반 사양", "text": "인쇄 25 °C에서 약 920 W"},
    {"chunk_id": "MAN-LASER-CVL2508#p622#02", "document_id": "MAN-LASER-CVL2508", "pdf_page": 622,
     "applicable_models": ["HL-L2464DW"], "section": "부록 > 사양 › 일반 사양", "text": "저소음 모드 270 W"},
    {"chunk_id": "QSG-LASER-CVL2480#p1#01", "document_id": "QSG-LASER-CVL2480", "pdf_page": 1,
     "applicable_models": ["MFC-L2805DW"], "section": "빠른 설정 가이드", "text": "피크 920W 참고"},
]
BY_ID = {c["chunk_id"]: c for c in CHUNKS}


def _seed(qtype="spec", models=("MFC-L2805DW",), hint=""):
    return G.Seed(qtype, "MAN-LASER-CVL2508", 622, list(models), [CHUNKS[0]["chunk_id"]], hint)


def _patch_page(monkeypatch, text=PAGE):
    monkeypatch.setattr(G, "page_text", lambda doc, page: text)


def test_key_facts_cleanup_adds_core_value_and_drops_weak_variants():
    groups = G._fact_groups([["148 - 355.6mm", "148"], ["분당 최대 34페이지(A4 크기)"], ["예"], ["920 W"]])
    assert len(groups) == 3 and groups[2] == ["920 W"]  # '예'는 빠짐
    assert "148" not in groups[0] and {"148~355.6mm", "148 – 355.6mm"} <= set(groups[0])  # 숫자만 X, ~·– 변형
    assert {"34페이지", "분당 최대 34페이지"} <= set(groups[1])  # 핵심 값, 괄호 설명 뺀 표기
    assert G._fact_groups([["1200 × 1800dpi"], ["HL-L2464DW"]]) == [["1200 × 1800dpi", "1200 x 1800dpi"],
                                                                     ["HL-L2464DW"]]  # 모델명의 '-'는 그대로
    assert "200개 위치" in G._fact_groups([["200 위치"]])[0]


def test_verify_keeps_only_facts_found_in_pdf_page(monkeypatch):
    _patch_page(monkeypatch)
    item, why = G.verify(_seed(), {"question": "MFC-L2805DW의 인쇄 소비 전력은?", "key_facts": [["920 W", "920W"]]},
                         BY_ID, CHUNKS, set())
    assert why == "" and item["answerable"]
    assert item["gold_chunk_ids"] == [CHUNKS[0]["chunk_id"], CHUNKS[2]["chunk_id"]]  # 원래 쪽 + 같은 값이 있는 가이드 청크
    # 같은 값이 가이드 쪽(같은 모델)에도 있으면 그 쪽도 정답 근거
    assert {"document_id": "QSG-LASER-CVL2480", "pdf_page": 1} in item["gold_evidence"]
    assert "review" not in item
    _, why = G.verify(_seed(), {"question": "MFC-L2805DW의 무게는?", "key_facts": [["11.4 kg"]]}, BY_ID, CHUNKS, set())
    assert why.startswith("원문에 없음")
    _, why = G.verify(_seed(), {"question": "인쇄 소비 전력은?", "key_facts": [["920 W"]]}, BY_ID, CHUNKS, set())
    assert why == "모델명 누락"
    _, why = G.verify(_seed(), {"skip": True}, BY_ID, CHUNKS, set())
    assert why == "skip"


def test_verify_flags_value_from_another_models_chunk(monkeypatch):
    _patch_page(monkeypatch)
    item, _ = G.verify(_seed(), {"question": "MFC-L2805DW의 저소음 모드 전력은?", "key_facts": [["270 W"]]},
                       BY_ID, CHUNKS, set())
    assert item and any("청크에서 확인 안 됨" in r for r in item["review"])


def test_compound_needs_two_facts_and_duplicates_are_dropped(monkeypatch):
    _patch_page(monkeypatch)
    out = {"question": "MFC-L2805DW의 소비 전력과 인쇄 속도는?", "key_facts": [["920 W"]]}
    assert G.verify(_seed("compound"), out, BY_ID, CHUNKS, set())[1] == "key_facts 부족"
    out["key_facts"].append(["34페이지"])
    item, _ = G.verify(_seed("compound"), out, BY_ID, CHUNKS, set())
    assert item and len(item["key_facts"]) == 2
    assert G.verify(_seed("compound"), out, BY_ID, CHUNKS, {G.norm(out["question"])})[1] == "중복"


def test_absent_info_question_is_dropped_if_manual_has_it(monkeypatch):
    seed = G.Seed("insufficient_info", "", 0, ["MFC-L2805DW"], hint="absent")
    item, _ = G.verify(seed, {"question": "MFC-L2805DW의 출시 가격은?", "check_terms": ["출시", "가격"]},
                       BY_ID, CHUNKS, set())
    assert item == {"question": "MFC-L2805DW의 출시 가격은?", "answerable": False}
    _, why = G.verify(seed, {"question": "MFC-L2805DW의 저소음 전력은?", "check_terms": ["저소음", "270"]},
                      BY_ID, CHUNKS, set())
    assert why.startswith("설명서에 있음")


def test_seeds_follow_type_targets():
    chunks = [{**c, "applicable_models": c["applicable_models"]} for c in CHUNKS]
    seeds = G.build_seeds(chunks, G.load_mix(), {"spec": 2, "insufficient_info": 2}, random.Random("t"))
    kinds = {s.qtype for s in seeds}
    assert kinds <= {"spec", "insufficient_info"} and "insufficient_info" in kinds
    oos = [s for s in seeds if s.hint == "out_of_scope"]
    assert all(m not in G.supported_models() for s in oos for m in s.models)


def test_mix_file_matches_day1_and_adds_qsg():
    mix = G.load_mix()
    assert sum(mix["day1_observed"][t] for t in ("spec", "model_distinction", "compound", "insufficient_info")) == 30
    assert sum(mix["random30"].values()) == 30 and all(sum(v["counts"].values()) == 100 for v in mix["presets"].values())
    assert mix["random30"]["procedure"] > 0  # Day-2 빠른 설정 가이드


def test_sample_by_mix_and_excluded(tmp_path):
    qs = [{"query_id": f"G{i:03d}", "type": t} for i, t in enumerate(
        [t for t, k in G.preset(G.load_mix())["counts"].items() for _ in range(k)])]
    mix = G.load_mix()["random30"]
    a = W.sample_by_mix(qs, mix, 30, seed="2026-11-24#0")
    assert len(a) == 30 and a == W.sample_by_mix(qs, mix, 30, seed="2026-11-24#0")
    assert sum(q["type"] == "procedure" for q in a) == mix["procedure"]
    assert a != W.sample_by_mix(qs, mix, 30, seed="2026-11-24#1")
    p = tmp_path / "gen_x.json"
    p.write_text(json.dumps([{"query_id": "A", "question": "q"}, {"query_id": "B", "question": "q", "excluded": True}]),
                 encoding="utf-8")
    assert [q["query_id"] for q in W.merge_sets([p])] == ["A"]


# ------------------------------------------------------------------ 100점 목표 구성 · 품질 기준
def test_target100_preset_and_split():
    mix = G.load_mix()
    assert G.preset(mix)["label"].startswith("Hidden 출제 패턴")  # 기본 = Day-1·2 Hidden 유형 비율 + 문체
    conf = G.preset(mix, "target100")
    assert conf["counts"] == {"spec": 20, "procedure": 15, "troubleshooting": 15, "model_distinction": 15,
                              "compound": 15, "condition": 10, "insufficient_info": 10}
    assert G.plan_counts(100, conf["counts"]) == conf["counts"] and sum(G.plan_counts(30, conf["counts"]).values()) == 30
    items = [{"query_id": f"Q{i}", "type": t} for t, k in conf["counts"].items() for i in range(k)]
    G.assign_split(items, conf["split"], random.Random("s"))
    from collections import Counter
    assert Counter(q["split"] for q in items) == {"dev": 60, "val": 20, "holdout": 20}
    # 유형마다 같은 비율 (최종 독립에도 모든 유형이 들어감)
    assert {q["type"] for q in items if q["split"] == "holdout"} == set(conf["counts"])


def test_quality_check_lists_failing_questions():
    def row(qid, kind="ok", answer=1.0, evidence=1.0, abstained=False, answerable=True, qtype="spec"):
        return {"query_id": qid, "kind": kind, "answerable": answerable, "type": qtype,
                "scores": {"completed": kind == "ok", "abstained": abstained, "answer": answer, "evidence": evidence,
                           "hit5_chunk": True}}
    rows = [row("A"), row("B", answer=0.5, qtype="compound"), row("C", kind="timeout", answer=0.0, evidence=0.0),
            row("U", answerable=False, abstained=True, evidence=None)]
    s = {"answer_accuracy": 0.625, "evidence_accuracy": 0.67, "hit_at_5_chunk": 1.0}
    res = {c["key"]: c for c in W.quality_check(rows, s)}
    assert res["answer"]["ok"] is False and res["answer"]["items"] == ["B", "C"]
    assert res["model_complete"]["value"] == 0.0 and res["model_complete"]["items"] == ["B"]
    assert res["timeouts"]["value"] == 1 and res["timeouts"]["items"] == ["C"]
    assert res["false_answer"]["ok"] is True and res["http_error"]["ok"] is True


def test_generated_set_label_uses_name():
    from pathlib import Path
    meta = {"name": "day2-qsg-1차", "made": {"spec": 20, "procedure": 10}, "created_at": "2026-11-24T13:11:05+09:00"}
    assert W.gen_label((Path("gen_11241311_day2-qsg-1차_30.json"), meta)) == "day2-qsg-1차 · 30문항 · 11/24 13:11"
    assert W.gen_label((Path("gen_11241301_100.json"), {})) == "11241301_100"


def test_hidden_pattern_seeds_menu_pairs_differ_and_style_in_prompt():
    """Hidden 출제 패턴: 두 모델 각각 메뉴 비교는 적용 범위가 다른 두 메뉴 청크에서 한 모델씩, 문체 지시가 프롬프트에 들어감."""
    mix = G.load_mix()
    chunks = [
        {"chunk_id": "D#p10#01", "document_id": "MAN-LASER-CVL2508", "pdf_page": 10, "section": "설정",
         "text": "[설정] > [네트워크] > [WLAN] 선택", "applicable_models": ["MFC-L2885DW"]},
        {"chunk_id": "D#p10#02", "document_id": "MAN-LASER-CVL2508", "pdf_page": 10, "section": "설정",
         "text": "메뉴를 누르고 [네트워크] > [WLAN] 선택", "applicable_models": ["HL-L2464DW", "MFC-L2805DW"]},
    ]
    seeds = G.build_seeds(chunks, mix, {"model_distinction": 5}, random.Random("x"))
    menu = [s for s in seeds if s.hint]
    assert menu and all("MFC-L2885DW" in s.models and len(set(s.models)) == 2 for s in menu)
    assert "MFC-L2805DW" not in menu[0].models or "HL-L2464DW" not in menu[0].models
    assert "일상어" not in G.STYLE and "풀어 쓴다" in G.STYLE


def test_daily_notice_focus_drives_preset_seeds_and_prompt():
    """요일마다 그날 공지(question_focus)에 맞게 출제: Day-3 STRUCTURE → 구성·후보·프롬프트가 바뀐다."""
    f3 = G.load_focus("2026-11-25")
    assert f3["stage"] == "STRUCTURE" and f3["preset"] == "structure100" and f3["table_rows"] and f3["similar_models"]
    assert G.load_focus("2026-11-24")["preset"] == "hidden100"
    assert G.load_focus("2026-11-26")["stage"] == "REASONING"  # Day-4 참고 공지
    assert G.load_focus("2026-11-27")["stage"] == "MAXIMUM"  # Day-5 자료 안내 공지
    assert G.load_focus("2026-11-28")["stage"] == "MAXIMUM"  # 공지 전 날짜는 직전 공지를 따른다
    assert G.load_focus(None) == {}
    mix = G.load_mix()
    assert "figure" in G.preset(mix, "structure100")["counts"]
    chunks = [
        {"chunk_id": "D#p5#01", "document_id": "MAN-INKJET-CVT830", "pdf_page": 5, "section": "용지 넣기",
         "text": "용지 가이드(1)를 용지 크기에 맞게 조정합니다. 출력 용지함 지지대(2)를 당겨 펼칩니다.",
         "applicable_models": ["DCP-T830DW"], "chunk_type": "procedure"},
        {"chunk_id": "D#p9#01", "document_id": "MAN-INKJET-CVT830", "pdf_page": 9, "section": "부록 > 사양 › 일반",
         "text": "무게 (DCP-T830DW, DCP-T835DW): 9.6 kg", "applicable_models": ["DCP-T830DW", "DCP-T835DW"],
         "chunk_type": "table_row"},
    ]
    G.FOCUS.clear()
    G.FOCUS.update(f3)
    try:
        seeds = G.build_seeds(chunks, mix, {"figure": 1, "spec": 4, "model_distinction": 1}, random.Random("f"))
        assert any(s.qtype == "figure" for s in seeds)
        assert any(s.qtype == "spec" and s.hint.startswith("같은 표 행") for s in seeds)
        md = [s for s in seeds if s.qtype == "model_distinction"]
        assert md and sorted(md[0].models) == ["DCP-T830DW", "DCP-T835DW"]  # 같은 계열 유사 모델
        real_page_text = G.page_text
        G.page_text = lambda doc, page: chunks[0]["text"]  # PDF 없이 프롬프트만 확인
        try:
            prompt = G.build_prompt(next(s for s in seeds if s.qtype == "figure"))
        finally:
            G.page_text = real_page_text
        assert "Day-3 STRUCTURE" in prompt and "공지 출제 포인트" in prompt and "그림·도해의 번호" in prompt
    finally:
        G.FOCUS.clear()
