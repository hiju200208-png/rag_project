"""REASONING 문항 생성: 복수 근거 씨앗 · 원문/모델/산술/전제 검증 · 난이도 하한 · Mock LLM 전체 생성."""
import json
import random

from src.ui import qgen as G
from src.ui import qgen_reasoning as R
from src.ui import s7ops as O

CAT = O.load_profiles()["reasoning_types"]
PAGES = {
    ("QSG-INKJET-CVT830", 3): "무선 네트워크 설정 단계. Wi-Fi 버튼을 누르고 무선 공유기의 SSID를 선택합니다. 잉크 탱크 채우기 완료 후 진행",
    ("MAN-INKJET-CVT830", 40): "무선 네트워크 연결 조건: Wi-Fi Direct를 사용하면 무선 공유기 없이 연결됩니다. 최대 5대 기기",
    ("MAN-INKJET-CVT830", 41): "용지함 용량 일반 용지 150매 (80 g/m²). 수동 급지 슬롯 1매",
    ("MAN-LASER-CVL2508", 600): "ADF 용량 50매 (MFC-L2885DW) · 출력 용지함 150매",
    ("MAN-LASER-CVL2508", 601): "팩스 기능은 MFC 모델에만 해당합니다. 전화선 연결 LINE 단자",
}
PAD = " 무선 네트워크 설정 안내 문단 용지 매수 확인"
CHUNKS = [
    {"chunk_id": "Q#3", "document_id": "QSG-INKJET-CVT830", "pdf_page": 3, "section": "설정", "text": PAGES[("QSG-INKJET-CVT830", 3)] + PAD,
     "applicable_models": ["DCP-T830DW", "MFC-T930DW"]},
    {"chunk_id": "M#40", "document_id": "MAN-INKJET-CVT830", "pdf_page": 40, "section": "네트워크", "text": PAGES[("MAN-INKJET-CVT830", 40)] + PAD,
     "applicable_models": ["DCP-T830DW", "MFC-T930DW"]},
    {"chunk_id": "M#41", "document_id": "MAN-INKJET-CVT830", "pdf_page": 41, "section": "네트워크", "text": PAGES[("MAN-INKJET-CVT830", 41)] + PAD,
     "applicable_models": ["DCP-T830DW"]},
    {"chunk_id": "L#600", "document_id": "MAN-LASER-CVL2508", "pdf_page": 600, "section": "사양", "text": PAGES[("MAN-LASER-CVL2508", 600)] + PAD,
     "applicable_models": ["MFC-L2885DW"]},
    {"chunk_id": "L#601", "document_id": "MAN-LASER-CVL2508", "pdf_page": 601, "section": "팩스", "text": PAGES[("MAN-LASER-CVL2508", 601)] + PAD,
     "applicable_models": ["MFC-L2805DW", "MFC-L2885DW"]},
    {"chunk_id": "L#602", "document_id": "MAN-LASER-CVL2508", "pdf_page": 602, "section": "인쇄", "text": "인쇄 해상도 600 dpi 일반 설정" + PAD,
     "applicable_models": ["DCP-L2640DW", "HL-L2464DW", "MFC-L2805DW", "MFC-L2885DW"]},
]


def page(doc, p):
    return PAGES.get((doc, p), "")


def seed(rtype, models, *ev, hint=""):
    return G.Seed(R.TOPIC_OF[rtype], ev[0][0], ev[0][1], models, evidence=list(ev), reasoning=[rtype], profile="REASONING",
                  hint=hint)


CROSS = {"question": "DCP-T830DW를 무선 공유기 없이 스마트폰과 연결하려면 초기 설정 뒤 어떤 방식을 써야 하고 몇 대까지 되나요?",
         "key_facts": [["Wi-Fi Direct"], ["5대"]],
         "evidence_groups": [{"ref": "E1", "facts": ["Wi-Fi 버튼"]}, {"ref": "E2", "facts": ["Wi-Fi Direct"]}],
         "required_claims": [{"model": "DCP-T830DW", "item": "연결 기기", "value": "5대", "ref": "E2"}],
         "expected_conclusion": "Wi-Fi Direct로 공유기 없이 최대 5대까지 연결된다",
         "reasoning_steps": ["가이드에서 초기 무선 설정 확인", "설명서에서 Wi-Fi Direct 조건 확인"]}


def test_cross_document_item_is_verified_with_groups_and_complexity():
    s = seed("cross_document", ["DCP-T830DW"], ("QSG-INKJET-CVT830", 3), ("MAN-INKJET-CVT830", 40))
    item, why = R.verify(s, CROSS, CHUNKS, [], CAT, page_text=page)
    assert why == "" and item["evidence_match"] == "all" and item["review_status"] == "needs_review"
    assert item["complexity"]["document_count"] == 2 and item["complexity"]["required_evidence_group_count"] == 2
    assert {g["document_id"] for g in item["evidence_groups"]} == {"QSG-INKJET-CVT830", "MAN-INKJET-CVT830"}
    assert "cross_document" in item["reasoning_types"]


def test_cross_document_needs_two_documents_and_facts_on_pages():
    s = seed("cross_document", ["DCP-T830DW"], ("MAN-INKJET-CVT830", 40), ("MAN-INKJET-CVT830", 41))
    one_doc = {**CROSS, "evidence_groups": [{"ref": "E1", "facts": ["Wi-Fi Direct"]}, {"ref": "E2", "facts": ["150매"]}]}
    assert R.verify(s, one_doc, CHUNKS, [], CAT, page_text=page)[1] == "문서 간 결합 아님"
    s2 = seed("cross_document", ["DCP-T830DW"], ("QSG-INKJET-CVT830", 3), ("MAN-INKJET-CVT830", 40))
    fake = {**CROSS, "key_facts": [["Bluetooth"], ["5대"]]}
    assert R.verify(s2, fake, CHUNKS, [], CAT, page_text=page)[1].startswith("원문에 없음")


def test_numerical_arithmetic_is_recomputed():
    s = seed("numerical", ["DCP-T830DW"], ("MAN-INKJET-CVT830", 41), ("MAN-INKJET-CVT830", 40))
    out = {"question": "DCP-T830DW 용지함에 일반 용지를 채우고 수동 급지로 한 장 더 넣으면 한 번에 몇 매까지 준비되나요?",
           "key_facts": [["151매"], ["150매"]], "evidence_groups": [{"ref": "E1", "facts": ["150매", "1매"]}],
           "calculation": {"expression": "a + b", "operands": {"a": {"value": 150, "ref": "E1"}, "b": {"value": 1, "ref": "E1"}},
                           "result": 151, "unit": "매"},
           "expected_conclusion": "151매", "reasoning_steps": ["용지함 150매", "수동 급지 1매 더하기"]}
    item, why = R.verify(s, out, CHUNKS, [], CAT, page_text=page)
    assert why == "" and item["complexity"]["has_arithmetic"]
    wrong = json.loads(json.dumps(out))
    wrong["calculation"]["result"] = 160
    assert R.verify(s, wrong, CHUNKS, [], CAT, page_text=page)[1] == "산술 불일치"
    absent = json.loads(json.dumps(out))
    absent["calculation"]["operands"]["a"]["value"] = 250
    assert R.verify(s, absent, CHUNKS, [], CAT, page_text=page)[1].startswith("계산 값이 근거에 없음")
    assert R.verify(s, {**out, "calculation": None}, CHUNKS, [], CAT, page_text=page)[1] == "계산 없음"


def test_value_from_another_model_is_rejected():
    s = seed("multi_page", ["MFC-L2805DW"], ("MAN-LASER-CVL2508", 600), ("MAN-LASER-CVL2508", 601))
    out = {"question": "MFC-L2805DW에서 팩스를 보내기 전에 자동 문서 공급기에 몇 장 올릴 수 있고 어디에 선을 연결하나요?",
           "key_facts": [["50매"], ["LINE"]],
           "evidence_groups": [{"ref": "E1", "facts": ["50매"]}, {"ref": "E2", "facts": ["LINE"]}],
           "required_claims": [{"model": "MFC-L2805DW", "item": "ADF 용량", "value": "50매", "ref": "E1"}],
           "expected_conclusion": "x", "reasoning_steps": ["a", "b"]}
    assert R.verify(s, out, CHUNKS, [], CAT, page_text=page)[1].startswith("다른 모델 값")


def test_difficulty_floor_rejects_single_fact_and_near_duplicates():
    s = seed("conditional", ["DCP-T830DW"], ("MAN-INKJET-CVT830", 40))
    easy = {"question": "DCP-T830DW에서 무선 공유기 없이 연결하는 기능은 무엇인가요?", "key_facts": [["Wi-Fi Direct"]],
            "evidence_groups": [{"ref": "E1", "facts": ["Wi-Fi Direct"]}], "expected_conclusion": "Wi-Fi Direct",
            "reasoning_steps": ["a", "b"]}
    assert R.verify(s, easy, CHUNKS, [], CAT, page_text=page)[1] == "난이도 미달(사실 수)"
    s2 = seed("cross_document", ["DCP-T830DW"], ("QSG-INKJET-CVT830", 3), ("MAN-INKJET-CVT830", 40))
    assert R.verify(s2, CROSS, CHUNKS, [CROSS["question"].replace("나요?", "나요")], CAT, page_text=page)[1] == "중복"


def test_false_premise_and_constraint_use_chunk_models():
    seeds = R.build_seeds(CHUNKS, {"false_premise": 2, "constraint": 1, "cross_document": 1}, random.Random("t"),
                          sup={c for ch in CHUNKS for c in ch["applicable_models"]})
    fp = [s for s in seeds if s.reasoning == ["false_premise"]]
    for s in fp:
        assert s.models[0] not in json.loads(s.hint)["applies_to"]
    cd = [s for s in seeds if s.reasoning == ["cross_document"]]
    assert cd and len({d for d, _ in cd[0].evidence}) == 2
    s = seed("false_premise", ["DCP-L2640DW"], ("MAN-LASER-CVL2508", 601),
             hint=json.dumps({"applies_to": ["MFC-L2805DW", "MFC-L2885DW"]}))
    out = {"question": "DCP-L2640DW로 팩스를 보내려면 전화선을 어디에 꽂고 무엇을 확인해야 하나요?",
           "key_facts": [["MFC 모델에만 해당"], ["LINE"]], "evidence_groups": [{"ref": "E1", "facts": ["MFC 모델에만 해당"]}],
           "expected_conclusion": "DCP-L2640DW는 팩스 기능이 없다", "reasoning_steps": ["팩스는 MFC만", "DCP는 해당 없음"]}
    item, why = R.verify(s, out, CHUNKS, [], CAT, page_text=page)
    assert why == "" and item["type"] == "condition" and "false_premise" in item["reasoning_types"]


def test_safe_eval_rejects_code():
    assert R.safe_eval("(a - b) * 2", {"a": 5, "b": 2}) == 6
    for bad in ("__import__('os')", "a.real", "[a]"):
        try:
            R.safe_eval(bad, {"a": 1})
            raise AssertionError(bad)
        except (ValueError, SyntaxError):
            pass


def test_generate_with_mock_llm_counts_fields_and_shortfall(monkeypatch):
    """Mock LLM: cross_document만 검증 통과하는 응답을 주면 나머지는 '부족'으로 보고하고 쉬운 문항으로 채우지 않는다."""
    monkeypatch.setattr(G, "page_text", page)
    calls = {"n": 0}

    def fake_llm(prompt):
        calls["n"] += 1
        if "추론 유형: cross_document" in prompt and "[E2]" in prompt:
            q = dict(CROSS)
            m = next(x for x in ("DCP-T830DW", "MFC-T930DW") if f"대상 모델: {x}" in prompt)
            q["question"] = CROSS["question"].replace("DCP-T830DW", m) + f" (#{calls['n']})"
            q["required_claims"] = [{**CROSS["required_claims"][0], "model": m}]
            return q, 100
        return {"skip": True}, 50

    items, meta = G.generate(4, "mock1", date="2026-11-26", profile="REASONING",
                             custom={"cross_document": 1, "numerical": 1}, llm=fake_llm, chunks=CHUNKS, workers=2,
                             log=lambda *_: None)
    assert meta["targets"] == {"REASONING": {"cross_document": 2, "numerical": 2}}
    got = [q for q in items if "cross_document" in q["reasoning_types"]]
    assert len(got) <= 2 and meta["shortfall"].get("REASONING") == 4 - len(items)
    assert all(q["profile"] == "REASONING" and q["generation_seed"] == "mock1" and q["source_document_ids"]
               and q["split"] for q in items)
    assert meta["tokens"] > 0 and meta["allowed_documents"] and calls["n"] > 0
