import hashlib
from pathlib import Path
from types import SimpleNamespace

from src.evaluation import readiness, reviewed_claims
from src.evaluation.context_replay import audit_context
from src.evaluation.run import load_questions
from src.retrieval import telemetry
from src.retrieval.context_requirements import context_requirements
from src.retrieval.corpus import chunks_fingerprint, evidence_fingerprint
from src.retrieval.evidence_eval import parse_label
from src.retrieval.query_understanding import analyze
from tests.test_context_packing import REQ, C, R, lk
from tests.test_generation_answer import chunk


def test_reviewed_dev_claims_and_missing_measurement_condition():
    questions = {q["query_id"]: q for q in load_questions(Path("data/questions_readiness_dev_v2.json"))}
    known = {cid for q in questions.values() for group in q.get("evidence_groups", [])
             for alternative in group["alternatives"] for cid in alternative}
    labels, issues = readiness.labels_for(list(questions.values()), known)
    assert not issues and len(labels) == 8
    for qid, good, bad in [
        ("DEV-01", "잉크젯입니다.", "잉크젯이 아닙니다."),
        ("DEV-04", "보관 온도는 0°C~40°C입니다.", "보관 온도는 -10°C~40°C입니다."),
        ("DEV-05", "저소음 모드 인쇄 전력은 25 °C에서 약 270 W입니다.",
         "저소음 모드 인쇄 전력은 30 °C에서 약 270 W입니다."),
        ("DEV-07", "HL-L2464DW는 10.1 kg, DCP-L2640DW는 11.4 kg.",
         "HL-L2464DW는 11.4 kg, DCP-L2640DW는 10.1 kg."),
        ("DEV-08", "스캔 너비는 최대 208 mm, 인쇄 너비는 최대 207.4 mm.",
         "스캔 너비는 최대 207.4 mm, 인쇄 너비는 최대 208 mm."),
    ]:
        claims = questions[qid]["reviewed_claims"]
        assert all(reviewed_claims.score(good, claims))
        assert not any(reviewed_claims.score(bad, claims))


def test_evidence_fingerprint_tracks_non_indexed_source_changes():
    original = chunk()
    changed = original.model_copy(update={"pdf_page_end": original.pdf_page + 1})
    assert chunks_fingerprint([original]) == chunks_fingerprint([changed])
    assert evidence_fingerprint([original], {"manual": "hash"}) != evidence_fingerprint(
        [changed], {"manual": "hash"}
    )


def test_audit_distinguishes_pool_and_packing_loss_for_complete_alternatives():
    label = parse_label({"evidence_groups": [
        {"id": "row_and_note", "alternatives": [["row", "note"], ["copy"]]},
        {"id": "absent", "alternatives": [["second"]]},
    ]}, {"row", "note", "copy", "second"})
    assert audit_context(label, ["row", "note"], ["row"])["groups"] == {
        "row_and_note": "context_omission", "absent": "retrieval_miss",
    }


def test_trace_context_hash_and_request_join_rejects_mismatching_rank():
    with telemetry.capture() as trace:
        telemetry.record_context(["a", "b"], [SimpleNamespace(chunk_id="b")], "context body",
                                 method="B_hybrid", limit=5)
    snapshot = trace.snapshot()
    digest = hashlib.sha256(b"context body").hexdigest()
    assert snapshot["context"]["content_sha256"] == digest
    assert "context body" not in str(snapshot)
    row = {"run_id": "r", "query_id": "q", "question": "q", "http_status": 200, "attempts": 1,
           "retrieved_chunk_ids": ["a", "b"]}
    log = {"request_id": "r:q", "commit": "1234567", "question_sha": readiness.question_fingerprint("q"),
           "retrieval_trace": snapshot, "http_status": 200, "retrieved_chunk_ids": ["a", "b"]}
    joined, = readiness.join_context([row], [log], "1234567")
    assert joined["context_chunk_ids"] == ["b"] and joined["context_sha256"] == digest
    joined, = readiness.join_context([row], [{**log, "retrieved_chunk_ids": ["b", "a"]}], "1234567")
    assert joined == row


def test_candidate_requirements_keep_specific_conditions_and_width_items():
    reqs = context_requirements(analyze("MFC-L2805DW에서 저소음 모드로 인쇄할 때 소비 전력은?"))
    assert len(reqs) == 1 and reqs[0].item == "소비 전력" and "저소음" in reqs[0].conditions
    reqs = context_requirements(analyze("MFC-L2885DW의 팩스 스캔 너비와 인쇄 너비는 각각?"))
    assert {r.item for r in reqs} == {"스캔 너비", "인쇄 너비"}
    assert all(r.model == "MFC-L2885DW" and "팩스" in r.conditions for r in reqs)


def test_packing_estimates_the_group_before_fill_and_retains_source_distinctions():
    from src.retrieval.context_packing import pack_context
    from src.retrieval.structure import LinkResult

    lookup = lk(C("row", "same"), C("fn"), C("different_section", "same"))
    lookup["different_section"].section = "another condition"
    link = LinkResult("candidate", (R("r", "row", links=("f",)), R("f", "fn", "footnote")))
    kwargs = {"requirements": REQ("A"), "link": link, "limit": 3,
              "estimate_tokens": lambda ids: len(ids) * 10}
    for budget, state, ids in [
        (19, "fallback", ("row", "different_section")), (20, "packed", ("row", "fn")),
        (30, "packed", ("row", "fn", "different_section")),
    ]:
        result = pack_context(["row"], ["row", "different_section"], lookup, token_budget=budget, **kwargs)
        assert result.state == state and result.chunk_ids == ids
        assert result.estimated_tokens == (len(ids) * 10 if state == "packed" else None)
