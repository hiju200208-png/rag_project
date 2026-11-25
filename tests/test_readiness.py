from copy import deepcopy

import pytest

from src.evaluation import metrics, readiness
from src.evaluation.run import attach_scores, load_questions

A, B = "MAN#p1#01", "MAN#p2#01"
CLAIM = {
    "model": "MFC-L2805DW",
    "item": "power",
    "value": "270",
    "unit": "W",
    "condition": "quiet mode",
    "conclusion": "supported",
    "polarity": True,
}
ANSWER = "MFC-L2805DW quiet mode power 270 W supported (지원)"
QUESTION = {
    "query_id": "Q1",
    "question": "quiet power?",
    "answerable": True,
    "key_facts": ["270 W"],
    "readiness_claims": [CLAIM],
    "gold_evidence": [{"document_id": "MAN", "pdf_page": 1}],
    "evidence_groups": [{"id": "value", "alternatives": [[A]]}, {"id": "condition", "alternatives": [[B]]}],
}


def bundle(i, q=QUESTION, **overrides):
    commit = "1234567" if i < 3 else "1234568"
    meta = {
        "run_id": f"run-{i}",
        "questions_sha256": "hash",
        "questions": [q["query_id"]],
        "server_commit": commit,
        "server_commit_start": commit,
        "server_commit_end": commit,
        "corpus_fingerprint": "corpus",
        "corpus_count": 2,
        "settings": {**dict.fromkeys(readiness.SETTINGS, "fixture"), "timeout_s": 60},
    }
    tokens = 100 if i < 3 else 80
    row = {
        "run_id": meta["run_id"],
        "query_id": q["query_id"],
        "question": q["question"],
        "kind": "ok",
        "abstained": False,
        "answer": ANSWER,
        "evidence": q.get("gold_evidence", []),
        "evidence_chunk_ids": [A, B],
        "retrieved_chunk_ids": [A, B],
        "context_chunk_ids": [A, B],
        "usage": {"input_tokens": tokens, "output_tokens": 0, "total_tokens": tokens},
        "usage_audit": {
            "audit_complete": True,
            "llm_totals_match": True,
            "llm_total_tokens": tokens,
            "embedding_total_tokens": 3,
            "reported_input_tokens": tokens,
            "reported_output_tokens": 0,
            "llm_calls": 1,
            "embedding_calls": 1,
        },
        "actual_cost": tokens / 1000,
        "latency_ms": tokens,
        "attempts": 1,
        "validator_decision": {"blocked": False, "should_block": False},
    }
    return meta, [{**row, **overrides}]


def evaluate(*runs):
    return readiness.evaluate([QUESTION], "hash", list(runs), {A, B})


def test_legacy_evidence_preserved_and_missing_usage_not_zero():
    row = bundle(1, abstained=True, usage=None)[1][0]
    attach_scores([row], {"Q1": QUESTION})
    summary = metrics.summarize([row])
    assert summary["evidence_accuracy"] is None
    assert summary["internal_evidence_accuracy"] == 0
    assert summary["unjust_refusals"] == summary["usage_counts"]["missing"] == 1
    assert summary["tokens_per_item"] is None
    assert summary["correct_abstention_rate"] is None


@pytest.mark.parametrize(
    "wrong",
    [
        ANSWER.replace("MFC-L2805DW", "MFC-L2885DW"),
        ANSWER.replace("270", "1270"),
        ANSWER.replace("270", "270.0") + " or 72 W",
        ANSWER.replace("quiet mode", "normal mode"),
        ANSWER.replace(" W", " V"),
        ANSWER.replace("지원", "미지원"),
        ANSWER + "\nMFC-L2805DW quiet mode power 72 W supported (지원)",
    ],
)
def test_scoped_claim_rejects_confusion(wrong):
    assert readiness.claim_hits(ANSWER, [CLAIM]) == [True]
    assert readiness.claim_hits(wrong, [CLAIM]) == [False]


def test_group_loss_with_unchanged_page_score_and_one_failed_repeat():
    report = evaluate(bundle(1), bundle(2), bundle(3), bundle(4, evidence_chunk_ids=[A]))
    assert report["status"] == "NO-GO"
    result = report["items"]["Q1"]
    assert "groups" in result["losses"]
    assert result["repeats"]["candidate"]["minimum"]["evidence"] == 1
    assert result["repeats"]["candidate"]["same"]["groups"] is False

    report = evaluate(bundle(1), bundle(2), bundle(3), bundle(4, abstained=True))
    assert report["items"]["Q1"]["repeats"]["candidate"]["minimum"]["answer"] == 0
    assert report["diagnostic_losses"]["false_abstention"] == 1


def test_two_wrong_values_still_have_different_fact_signatures():
    report = evaluate(bundle(1), bundle(2), bundle(3, answer=ANSWER.replace("270", "72")),
                      bundle(4, answer=ANSWER.replace("270", "73")))
    same = report["items"]["Q1"]["repeats"]["candidate"]["same"]
    assert same["facts"] is True
    assert same["claim_signature"] is False


def test_identical_mean_does_not_hide_per_question_regression():
    second = {**QUESTION, "query_id": "Q2"}
    runs = []
    for i in range(1, 5):
        first = bundle(i, answer=ANSWER if i < 3 else "wrong")
        other = bundle(i, q=second, answer="wrong" if i < 3 else ANSWER)
        first[0]["questions"].append("Q2")
        runs.append((first[0], first[1] + other[1]))
    report = readiness.evaluate([QUESTION, second], "hash", runs, {A, B})
    assert report["status"] == "NO-GO"
    assert "answer" in report["items"]["Q1"]["losses"]
    assert not report["items"]["Q2"]["losses"]


def test_gate_pass_only_with_two_complete_comparable_repetitions():
    assert evaluate(*(bundle(i) for i in range(1, 5)))["status"] == "PASS"
    assert evaluate(bundle(1), bundle(3))["status"] == "HOLD"
    assert evaluate(bundle(1), bundle(2), bundle(3), bundle(4, context_chunk_ids=None))["status"] == "HOLD"
    assert evaluate(bundle(1), bundle(2), bundle(3), bundle(4, usage=None))["status"] == "NO-GO"
    candidate = bundle(4, kind="timeout")
    assert evaluate(bundle(1), bundle(2), bundle(3), candidate)["diagnostic_losses"]["failure"] == 1
    candidate[0].update(corpus_fingerprint="different", questions_sha256="different")
    report = evaluate(bundle(1), bundle(2), bundle(3), candidate)
    assert report["status"] == "HOLD"
    assert "environment differs" in report["comparison_issues"]
    assert "run 4: questions_sha256" in report["comparison_issues"]


def test_reviewed_validator_and_usage_mismatch():
    report = evaluate(bundle(1), bundle(3, validator_decision={"blocked": True, "should_block": False}))
    assert report["diagnostic_losses"] == {"overblock": 1}
    report = evaluate(
        bundle(1), bundle(3, usage={"input_tokens": 81, "output_tokens": 0, "total_tokens": 81})
    )
    assert report["diagnostic_losses"] == {"sdk_usage_mismatch": 1}
    assert evaluate(bundle(1), bundle(3, validator_decision=None))["diagnostic_losses"] == {}


def test_duplicate_ids_and_incomplete_labels(tmp_path):
    path = tmp_path / "questions.json"
    path.write_text('[{"query_id":"Q","question":"a"},{"query_id":"Q","question":"b"}]')
    with pytest.raises(SystemExit, match="Q"):
        load_questions(path)
    incomplete = deepcopy(QUESTION)
    del incomplete["readiness_claims"]
    del incomplete["evidence_groups"]
    _, issues = readiness.labels_for([incomplete], {A, B})
    assert set(issues["Q1"]) == {"structured_answer_unmeasured", "required_groups_unmeasured"}


def test_saved_sdk_journal_requires_linked_verified_invocation():
    row = bundle(1)[1][0]
    api = {
        "request_id": "run-1:Q1",
        "usage_audit_id": "inv",
        "question_sha": readiness.question_fingerprint(row["question"]),
        "input_tokens": 100,
        "output_tokens": 0,
    }
    common = {"version": 1, "invocation_id": "inv", "request_id": "run-1:Q1"}
    usage = {**row["usage_audit"], "embedding_calls": 0, "embedding_total_tokens": 0}
    journal = [
        {**common, "event": "request_started"},
        {**common, "event": "call_started", "call_id": "call"},
        {
            **common,
            "event": "call_finished",
            "call_id": "call",
            "stage": "generation",
            "raw_usage": {"prompt_tokens": 100, "completion_tokens": 0, "total_tokens": 100},
        },
        {**common, **usage, "event": "request_finished"},
    ]
    (joined,) = readiness.join_usage([row], journal, [api])
    measured = readiness.snapshot(QUESTION, joined, None, [])
    assert measured["actual_tokens"] == 100
    assert measured["sdk_calls"] == 1
    for invalid in (journal[:-1], journal[1:]):
        (joined,) = readiness.join_usage([row], invalid, [api])
        assert readiness.snapshot(QUESTION, joined, None, [])["actual_tokens"] is None
    (joined,) = readiness.join_usage([row], journal, [{**api, "question_sha": "other"}])
    assert readiness.snapshot(QUESTION, joined, None, [])["actual_tokens"] is None
