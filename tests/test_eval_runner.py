"""평가 실행기: Runner 규칙(60초·조건부 재시도 1회·Redirect·64KB·형식)과 채점 규칙 회귀 테스트."""
import socket
import threading

import pytest

from src.evaluation import contract, metrics
from src.evaluation.fake_agent import USAGE, serve
from src.evaluation.runner_client import invoke

INK = "MAN-INKJET-CVT830"
GOLD = [{"document_id": INK, "pdf_page": 321}, {"document_id": INK, "pdf_page": 320}]


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def agent():
    servers = []

    def start(mode="ok", delay=0.0):
        port = _free_port()
        srv = serve(port, mode, delay)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        servers.append(srv)
        return f"http://127.0.0.1:{port}"

    yield start
    for s in servers:
        s.shutdown()


# ------------------------------------------------------------------ Runner 규칙
def test_ok(agent):
    out = invoke(agent("ok"), "DCP-T830DW 용지 걸림", "r1")
    assert out.ok and out.attempts == 1 and out.body["evidence"][0]["pdf_page"] == 321


def test_retry_once_on_503(agent):
    out = invoke(agent("flaky"), "DCP-T830DW 용지 걸림", "r1")
    assert out.ok and out.attempts == 2


def test_500_twice_fails_after_one_retry(agent):
    out = invoke(agent("error"), "q", "r1")
    assert out.kind == "http_error" and out.attempts == 2


def test_timeout_counts_whole_budget(agent):
    out = invoke(agent("slow", delay=3), "q", "r1", budget_s=1)
    assert out.kind == "timeout" and out.latency_ms < 2000


def test_redirect_not_followed(agent):
    out = invoke(agent("redirect"), "q", "r1")
    assert out.kind == "redirect" and out.attempts == 1


def test_over_64kb(agent):
    assert invoke(agent("huge"), "q", "r1").kind == "too_large"


def test_connection_refused_retries_then_fails():
    out = invoke(f"http://127.0.0.1:{_free_port()}", "q", "r1", budget_s=5)
    assert out.kind == "connection_error" and out.attempts == 2


# ------------------------------------------------------------------ 응답 계약
def test_contract_valid():
    body = {"answer": "x", "abstained": False, "evidence": [{"document_id": INK, "pdf_page": 321}], "usage": USAGE}
    assert not contract.has_fail(contract.validate(body, {"Content-Type": "application/json"}, strict_usage=True))


@pytest.mark.parametrize("document_id", ["QSG-INKJET-CVT830", "QSG-LASER-CVL2480"])
def test_contract_accepts_day2_qsg_evidence(document_id):
    body = {
        "answer": "x",
        "abstained": False,
        "evidence": [{"document_id": document_id, "pdf_page": 1}],
        "usage": USAGE,
    }
    assert not contract.has_fail(contract.validate(body, strict_usage=True))


def test_contract_bad_fields():
    body = {"answer": "", "evidence": [{"document_id": "WRONG", "pdf_page": 0}]}
    assert contract.has_fail(contract.validate(body, strict_usage=False))


def test_usage_missing_warn_before_1124_fail_after():
    body = {"answer": "x", "evidence": [{"document_id": INK, "pdf_page": 1}]}
    assert not contract.has_fail(contract.validate(body, strict_usage=False))
    assert contract.has_fail(contract.validate(body, strict_usage=True))


def test_usage_total_mismatch_and_wrong_model():
    bad = {**USAGE, "total_tokens": 1}
    assert contract.has_fail(contract.validate({"answer": "x", "evidence": [], "usage": bad}))
    other = {**USAGE, "model": "gpt-4o"}
    assert contract.has_fail(contract.validate({"answer": "x", "evidence": [], "usage": other}))


# ------------------------------------------------------------------ 채점 규칙
def _row(**kw):
    base = {"kind": "ok", "contract_fail": False, "abstained": False, "answer": "", "evidence": [],
            "retrieved_chunk_ids": None, "latency_ms": 1000, "attempts": 1, "answerable": True}
    return {**base, **kw}


def test_evidence_page_doc_only_and_wrong_page():
    assert metrics.evidence_score([{"document_id": INK, "pdf_page": 321}], GOLD) == 1.0
    assert metrics.evidence_score([{"document_id": INK, "pdf_page": None}], GOLD) == metrics.DOC_ONLY_CREDIT
    assert metrics.evidence_score([{"document_id": INK, "pdf_page": 99}], GOLD) == 0.0


def test_only_first_five_evidence_scored():
    ev = [{"document_id": INK, "pdf_page": p} for p in (1, 2, 3, 4, 5, 321)]
    assert metrics.evidence_score(ev, GOLD) == 0.0


def test_hit_at_5_reads_page_from_chunk_id():
    assert metrics.hit_at_k(["MAN-INKJET-CVT830#p320#03"], GOLD) is True
    assert metrics.hit_at_k(["MAN-INKJET-CVT830#p100#01"], GOLD) is False
    assert metrics.hit_at_k(None, GOLD) is None


def test_key_facts_ignore_spaces_and_alternatives():
    assert metrics.answer_score("팩스 를 지원하지 않습니다", [["지원하지않", "불가"]]) == 1.0
    assert metrics.answer_score("플러그를 뽑습니다", ["DCP-T830DW", "플러그"]) == 0.5
    assert metrics.answer_score("무엇이든", []) is None


def test_unjust_refusal_is_wrong_and_excluded_from_evidence():
    s = metrics.score_item({"answerable": True, "gold_evidence": GOLD, "key_facts": ["플러그"]},
                           _row(abstained=True))
    assert s["answer"] == 0.0 and s["unjust_refusal"] and s["evidence"] is None


@pytest.mark.parametrize("profile,expected_n,expected_evidence,expected_composite", [
    ("v2", 1, 1.0, 65.0), ("v3", 2, 0.5, 50.0),
])
def test_evidence_and_composite_use_the_same_profile(profile, expected_n, expected_evidence, expected_composite):
    q = {"answerable": True, "gold_evidence": GOLD, "key_facts": ["fixture"]}
    rows = [_row(answer="fixture", evidence=GOLD), _row(abstained=True)]
    for row in rows:
        row["document_profile"] = profile
        row["scores"] = metrics.score_item(q, row)
    assert rows[1]["scores"]["evidence"] == (0.0 if profile == "v3" else None)
    for saved_evidence in (rows[1]["scores"]["evidence"], None):
        rows[1]["scores"]["evidence"] = saved_evidence
        sm = metrics.summarize(rows)
        assert (sm["answer_accuracy"], sm["evidence_n"], sm["evidence_accuracy"]) == (0.5, expected_n, expected_evidence)
        assert sm["composite_estimate"] == pytest.approx(expected_composite)


def test_correct_refusal_scores_one():
    s = metrics.score_item({"answerable": False}, _row(answerable=False, abstained=True))
    assert s["answer"] == 1.0 and s["abstain_ok"]


def test_rescore_citations_preserves_unrelated_contract_failure():
    from src.evaluation.run import attach_scores

    evidence = [{"document_id": "BRO-INKJET-T830", "pdf_page": 7}]
    old = [("fail", "evidence[0].document_id mismatch"), ("fail", "invalid Content-Type")]
    row = _row(query_id="B", answer="fixture", evidence=evidence, contract_fail=True, contract_issues=old)
    questions = {"B": {"answerable": True, "key_facts": ["fixture"], "gold_evidence": evidence}}
    attach_scores([row], questions, document_profile="v3")
    assert row["contract_fail"] and row["contract_issues"] == [old[1]]
    row.update(contract_fail=False, contract_issues=[])
    attach_scores([row], questions, document_profile="v2")
    assert row["contract_fail"]
    attach_scores([row], questions, document_profile="v3")
    assert not row["contract_fail"] and row["scores"]["evidence"] == 1


def test_run_and_saved_v3_rescore_use_answerable_denominator(monkeypatch, tmp_path, capsys):
    import json

    from src.evaluation import run
    from src.evaluation.runner_client import InvokeOutcome

    questions = [{"query_id": qid, "question": qid, "answerable": True,
                  "gold_evidence": GOLD, "key_facts": ["fixture"]} for qid in ("a", "b")]

    def simulate(endpoint, question, request_id):
        abstained = question == "b"
        return InvokeOutcome(kind="ok", attempts=1, headers={"Content-Type": "application/json"}, body={
            "answer": "unknown" if abstained else "fixture", "abstained": abstained,
            "evidence": [] if abstained else GOLD,
            "usage": {"model": "gpt-6-luna", "embedding_model": "text-embedding-3-small", "cache_hit": False,
                      "input_tokens": 1, "output_tokens": 1, "total_tokens": 2},
        })

    monkeypatch.setattr(run, "invoke", simulate)
    monkeypatch.setattr(run, "server_commit", lambda _: "abc1234")
    monkeypatch.setattr(run, "RUNS_DIR", tmp_path)
    monkeypatch.setattr(run, "SCORES_CSV", tmp_path / "summary.csv")
    source = tmp_path / "questions.json"
    source.write_text(json.dumps(questions), encoding="utf-8")
    rows, summary, log = run.run("local-mock", questions, "B_hybrid", None, None, source, document_profile="v3")
    assert [r["scores"]["evidence"] for r in rows] == [1.0, 0.0]
    assert summary["answer_accuracy"] == summary["evidence_accuracy"] == 0.5
    assert summary["composite_estimate"] == 50.0 and summary["evidence_n"] == 2
    capsys.readouterr()
    run.rescore(log, source)
    text = capsys.readouterr().out
    assert "50.0%  (n=2)" in text and "50.0  (= 100" in text


def test_failure_scores_zero_but_stays_in_denominator():
    q = {"answerable": True, "gold_evidence": GOLD, "key_facts": ["플러그"]}
    rows = [_row(answer="플러그", evidence=[{"document_id": INK, "pdf_page": 321}]),
            _row(kind="timeout", latency_ms=60000)]
    for r in rows:
        r["scores"] = metrics.score_item(q, r)
    sm = metrics.summarize(rows)
    assert sm["answer_accuracy"] == 0.5        # 타임아웃도 분모
    assert sm["evidence_accuracy"] == 0.5      # 실패는 0점으로 포함, 거부만 제외
    assert sm["timeout_rate"] == 0.5
    assert sm["latency_ms"]["completed_n"] == 1
    assert sm["composite_estimate"] == pytest.approx(100 * (0.7 * 0.5 + 0.3 * 0.5))


def test_unanswerable_answered_line_does_not_crash():
    """정보 부족형에 서버가 거부하지 않고 답하면(근거 없는 단정) 채점은 0점, 출력 줄은 죽지 않고 그 사실을 표시."""
    from src.evaluation.run import _line

    row = _row(answerable=False, abstained=False, answer="평일 9시~18시입니다.", query_id="DEV-09")
    row["scores"] = metrics.score_item({"answerable": False}, row)
    assert row["scores"]["answer"] == 0.0 and row["scores"]["evidence"] is None
    line = _line(row)
    assert "DEV-09" in line and "근거 없는 단정" in line


# ------------------------------------------------------------------ 평가 조건 기록 (서버 commit·평가셋 SHA)
def _isolated_run(monkeypatch, tmp_path):
    import json

    from src.evaluation import run as run_module

    monkeypatch.setattr(run_module, "RUNS_DIR", tmp_path / "eval_runs")
    monkeypatch.setattr(run_module, "SCORES_CSV", tmp_path / "quality_scores.csv")
    qpath = tmp_path / "questions.json"
    questions = [{"query_id": "Q1", "question": "DCP-T830DW 용지 걸림", "answerable": True,
                  "gold_evidence": GOLD, "key_facts": ["플러그"]}]
    qpath.write_text(json.dumps(questions, ensure_ascii=False), encoding="utf-8")
    return run_module, questions, qpath


def _summary(path):
    import json

    return json.loads(path.with_name(path.name.replace(".jsonl", ".summary.json")).read_text(encoding="utf-8"))


def test_run_records_server_commit_and_questions_sha(monkeypatch, tmp_path, agent):
    import hashlib

    run_module, questions, qpath = _isolated_run(monkeypatch, tmp_path)
    monkeypatch.setattr(run_module, "git_commit", lambda: "fake000")

    _, _, path = run_module.run(agent("ok"), questions, "B_hybrid", "gpt-6-luna", None, questions_path=qpath)
    meta = _summary(path)

    assert meta["server_commit_start"] == meta["server_commit_end"] == meta["server_commit"] == "fake000"
    assert meta["questions_file"] == str(qpath)
    assert meta["questions_sha256"] == hashlib.sha256(qpath.read_bytes()).hexdigest()
    assert meta["condition_notes"] == []


def test_run_warns_when_local_commit_differs_from_server(monkeypatch, tmp_path, agent):
    run_module, questions, qpath = _isolated_run(monkeypatch, tmp_path)
    monkeypatch.setattr(run_module, "git_commit", lambda: "95a9622")

    _, _, path = run_module.run(agent("ok"), questions, "B_hybrid", "gpt-6-luna", None, questions_path=qpath)
    meta = _summary(path)

    assert meta["commit"] == "95a9622" and meta["server_commit"] == "fake000"
    assert any("작업 폴더 commit" in n for n in meta["condition_notes"])


def test_run_warns_when_server_commit_changes_mid_run(monkeypatch, tmp_path, agent):
    run_module, questions, qpath = _isolated_run(monkeypatch, tmp_path)
    commits = iter(["84b65ad", "95a9622"])
    monkeypatch.setattr(run_module, "server_commit", lambda endpoint: next(commits))
    monkeypatch.setattr(run_module, "git_commit", lambda: "95a9622")

    _, _, path = run_module.run(agent("ok"), questions, "B_hybrid", "gpt-6-luna", None, questions_path=qpath)
    meta = _summary(path)

    assert meta["server_commit_start"] == "84b65ad" and meta["server_commit_end"] == "95a9622"
    assert meta["server_commit"] is None  # 한 코드 기준이 아니면 값을 비운다
    assert any("평가 도중" in n for n in meta["condition_notes"])


def test_commit_condition_notes_rules():
    from src.evaluation.run import _same_commit, commit_condition_notes, server_commit

    assert _same_commit("95a9622", "95a9622b849d027e0a89498287a5bb4e5de0b120")
    assert not _same_commit("95a9622", None)
    assert commit_condition_notes("95a9622", "95a9622b849d", "95a9622") == []
    notes = commit_condition_notes("95a9622", None, None)
    assert len(notes) == 1 and "확인 실패" in notes[0]
    # 서버가 꺼져 있어도 평가 기록은 None으로 남고 예외가 나지 않는다
    assert server_commit(f"http://127.0.0.1:{_free_port()}") is None
