"""PR #25 리뷰 반영: 모델별 지원 판정(model_claims), 복수 쪽 근거(evidence_match=all), 청크 단위 Hit@5."""
import json
from pathlib import Path

import pytest

from src.evaluation import metrics

LAS = "MAN-LASER-CVL2508"
NFC = [{"model": "MFC-L2885DW", "supported": True}, {"model": "DCP-L2640DW", "supported": False}]


def _row(**kw):
    base = {"kind": "ok", "contract_fail": False, "abstained": False, "answer": "", "evidence": [],
            "retrieved_chunk_ids": None, "latency_ms": 1000, "attempts": 1, "answerable": True}
    return {**base, **kw}


@pytest.mark.parametrize("answer", [
    "- MFC-L2885DW: NFC를 지원합니다. [c1]\n- DCP-L2640DW: NFC 적용 모델 목록에 없습니다. [c1]",
    "NFC는 MFC-L2885DW만 지원하고 DCP-L2640DW는 지원하지 않습니다. [c1]",
    "MFC-L2885DW는 NFC를 지원합니다. DCP-L2640DW는 NFC 적용 모델 목록에 포함돼 있지 않습니다. [c1]",
    "NFC를 지원하는 모델은 MFC-L2885DW입니다. DCP-L2640DW는 해당하지 않습니다.",
    "NFC는 MFC-L2885DW만 지원합니다. [c1]",
    # 재리뷰 P1: 술어가 모델 앞에 오는 절, "대상이 아닙니다" 부정
    "NFC를 지원하는 모델은 MFC-L2885DW이고, 지원하지 않는 모델은 DCP-L2640DW입니다.",
    "MFC-L2885DW는 NFC를 지원하고, DCP-L2640DW는 지원 대상이 아닙니다.",
    "지원하지 않는 모델은 DCP-L2640DW이며 지원하는 모델은 MFC-L2885DW입니다.",
    "DCP-L2640DW는 지원 대상이 아니고, MFC-L2885DW는 지원합니다.",
])
def test_model_claims_correct_variants_full_score(answer):
    assert metrics.model_claims_score(answer, NFC) == 1.0


@pytest.mark.parametrize("answer, expected", [
    ("NFC는 DCP-L2640DW만 지원하고 MFC-L2885DW는 지원하지 않습니다.", 0.0),  # 판정 뒤바꿈
    ("- DCP-L2640DW: NFC를 지원합니다.\n- MFC-L2885DW: NFC 목록에 없습니다.", 0.0),
    ("MFC-L2885DW와 DCP-L2640DW 모두 NFC를 지원합니다.", 0.5),  # 둘 다 지원: 미지원 판정 실패
    ("MFC-L2885DW와 DCP-L2640DW를 비교했습니다.", 0.0),  # 모델명만 언급
    ("NFC를 지원하는 모델은 DCP-L2640DW이고, 지원하지 않는 모델은 MFC-L2885DW입니다.", 0.0),  # 절 단위 뒤바꿈
    ("MFC-L2885DW, DCP-L2640DW 모두 NFC를 지원합니다.", 0.5),
])
def test_model_claims_wrong_answers_not_full(answer, expected):
    assert metrics.model_claims_score(answer, NFC) == expected


def test_old_key_facts_gave_reversed_answer_full_score():
    """리뷰 지적 재현: 기존 key_facts 방식은 판정을 뒤바꿔도 1.0."""
    old = ["MFC-L2885DW", ["지원하지않", "미지원", "목록에없"]]
    assert metrics.answer_score("NFC는 DCP-L2640DW만 지원하고 MFC-L2885DW는 지원하지 않습니다.", old) == 1.0


def test_model_claims_used_in_score_item():
    q = {"answerable": True, "gold_evidence": [{"document_id": LAS, "pdf_page": 628}],
         "key_facts": ["MFC-L2885DW"], "model_claims": NFC}
    r = _row(answer="MFC-L2885DW와 DCP-L2640DW 모두 지원합니다.",
             evidence=[{"document_id": LAS, "pdf_page": 628}])
    assert metrics.score_item(q, r)["answer"] == 0.5


GOLD2 = [{"document_id": LAS, "pdf_page": 622}, {"document_id": LAS, "pdf_page": 623}]


def test_evidence_all_requires_every_page():
    one = [{"document_id": LAS, "pdf_page": 622}]
    both = one + [{"document_id": LAS, "pdf_page": 623}]
    assert metrics.evidence_score(one, GOLD2) == 1.0  # 기본(any) 동작은 그대로
    assert metrics.evidence_score(one, GOLD2, require_all=True) == 0.5
    assert metrics.evidence_score(both, GOLD2, require_all=True) == 1.0
    assert metrics.evidence_score([{"document_id": LAS, "pdf_page": None}], GOLD2, require_all=True) \
        == metrics.DOC_ONLY_CREDIT


def test_hit_all_requires_every_page():
    ids = [f"{LAS}#p622#09", f"{LAS}#p100#01"]
    assert metrics.hit_at_k(ids, GOLD2) is True
    assert metrics.hit_at_k(ids, GOLD2, require_all=True) is False
    assert metrics.hit_at_k(ids + [f"{LAS}#p623#01"], GOLD2, require_all=True) is True


def test_score_item_evidence_match_all():
    q = {"answerable": True, "gold_evidence": GOLD2, "key_facts": [["480W"], ["280W"]],
         "evidence_match": "all"}
    r = _row(answer="일반 480 W, 저소음 280 W", evidence=[{"document_id": LAS, "pdf_page": 622}],
             retrieved_chunk_ids=[f"{LAS}#p622#08"])
    s = metrics.score_item(q, r)
    assert s["answer"] == 1.0 and s["evidence"] == 0.5 and s["hit5"] is False


def test_chunk_hit_separates_same_page_wrong_row():
    q = {"answerable": True, "gold_evidence": [{"document_id": LAS, "pdf_page": 622}],
         "gold_chunk_ids": [f"{LAS}#p622#09"], "key_facts": ["270W"]}
    wrong_row = _row(answer="270 W", retrieved_chunk_ids=[f"{LAS}#p622#06"])
    s = metrics.score_item(q, wrong_row)
    assert s["hit5"] is True and s["hit5_chunk"] is False
    right_row = _row(answer="270 W", retrieved_chunk_ids=[f"{LAS}#p622#09"])
    assert metrics.score_item(q, right_row)["hit5_chunk"] is True
    assert metrics.score_item({"answerable": True, "gold_evidence": []}, right_row)["hit5_chunk"] is None


def test_chunk_hit_distinguishes_required_chunks_from_alternatives():
    first = f"{LAS}#p622#04"
    second = f"{LAS}#p622#05"
    q = {"gold_evidence": [{"document_id": LAS, "pdf_page": 622}],
         "gold_chunk_ids": [first, second], "key_facts": ["LCD"]}
    r = _row(answer="LCD", retrieved_chunk_ids=[first])
    assert metrics.score_item(q, r)["hit5_chunk"] is True
    q["gold_chunk_match"] = "all"
    assert metrics.score_item(q, r)["hit5_chunk"] is False
    r["retrieved_chunk_ids"] += [f"{LAS}#p622#0{i}" for i in (1, 2, 3, 6)] + [second]
    assert metrics.score_item(q, r)["hit5_chunk"] is False
    r["retrieved_chunk_ids"][4] = second
    assert metrics.score_item(q, r)["hit5_chunk"] is True


def test_summary_reports_chunk_hit_only_for_labeled():
    q1 = {"answerable": True, "gold_evidence": [{"document_id": LAS, "pdf_page": 622}],
          "gold_chunk_ids": [f"{LAS}#p622#09"], "key_facts": ["270W"]}
    q2 = {"answerable": True, "gold_evidence": [{"document_id": LAS, "pdf_page": 622}], "key_facts": ["920W"]}
    rows = [_row(answer="270 W", retrieved_chunk_ids=[f"{LAS}#p622#09"]),
            _row(answer="920 W", retrieved_chunk_ids=[f"{LAS}#p622#06"])]
    for q, r in zip((q1, q2), rows):
        r["scores"] = metrics.score_item(q, r)
    sm = metrics.summarize(rows)
    assert sm["hit_chunk_n"] == 1 and sm["hit_at_5_chunk"] == 1.0 and sm["hit_n"] == 2


SELF_SPEC = Path(__file__).resolve().parents[1] / "data" / "questions_self_spec_v1.json"


def test_self_spec_set_is_scorable():
    qs = json.loads(SELF_SPEC.read_text(encoding="utf-8"))
    assert len(qs) == 29 and len({q["query_id"] for q in qs}) == 29
    for q in qs:
        if q["answerable"]:
            assert q.get("key_facts") or q.get("model_claims"), q["query_id"]
            assert q["gold_evidence"], q["query_id"]
        else:
            assert not q["gold_evidence"]
    claims = {q["query_id"] for q in qs if q.get("model_claims")}
    assert claims == {"SPEC-14", "SPEC-15", "SPEC-16"}
    assert next(q for q in qs if q["query_id"] == "SPEC-19")["evidence_match"] == "all"


@pytest.mark.parametrize("qid, answer", [
    ("SPEC-20", "작동 시 20 % ~ 80 %, 보관 시 35%에서 85%입니다."),
    ("SPEC-20", "작동 20-80%(결로 없음) / 보관 35–85%"),
    ("SPEC-25", "작동 온도는 10°C부터 35°C까지, 최상의 인쇄 품질은 20~33℃입니다."),
    ("SPEC-25", "작동 10 - 35 °C, 최상의 인쇄 품질 20도에서 33도"),
])
def test_self_spec_range_aliases(qid, answer):
    q = next(q for q in json.loads(SELF_SPEC.read_text(encoding="utf-8")) if q["query_id"] == qid)
    assert metrics.answer_score(answer, q["key_facts"]) == 1.0
