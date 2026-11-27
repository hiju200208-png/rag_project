"""check_endpoint 판정 회귀 테스트 (네트워크 없이 call()을 바꿔 끼운다)."""
from __future__ import annotations

import datetime as dt
import json

import pytest

from src.ops import check_endpoint as ce

BEFORE = dt.datetime(2026, 11, 24, 8, 59, 59, tzinfo=ce.KST)
AT = dt.datetime(2026, 11, 24, 9, 0, tzinfo=ce.KST)
GOOD_USAGE = {"model": "gpt-6-luna", "cache_hit": False,
              "input_tokens": 100, "output_tokens": 20, "total_tokens": 120,
              "embedding_model": "text-embedding-3-small"}
GOOD_BODY = {"answer": "52W입니다.", "abstained": False,
             "evidence": [{"document_id": "MAN-LASER-CVL2508", "pdf_page": 622}],
             "retrieved_chunk_ids": ["MAN-LASER-CVL2508#p622#01"], "usage": GOOD_USAGE}


@pytest.fixture(autouse=True)
def fresh_lists(monkeypatch):
    monkeypatch.setattr(ce, "problems", [])
    monkeypatch.setattr(ce, "warnings", [])


def fake_call(monkeypatch, *, health=b'{"status":"ok"}', invoke: bytes | None = None,
              ctype="application/json", sec: float = 0.1):
    def call(method, url, body, timeout):
        raw = health if url.endswith("/health") else invoke
        return 200, {"Content-Type": ctype}, raw, sec
    monkeypatch.setattr(ce, "call", call)


# --- 날짜 경계 ---------------------------------------------------------------
def test_usage_required_boundary_kst():
    assert not ce.usage_required(BEFORE)
    assert ce.usage_required(AT)
    # 같은 순간을 UTC로 줘도 같은 판정 (11/24 00:00 UTC == 09:00 KST)
    assert ce.usage_required(dt.datetime(2026, 11, 24, 0, 0, tzinfo=dt.UTC))
    assert not ce.usage_required(dt.datetime(2026, 11, 23, 23, 59, tzinfo=dt.UTC))


@pytest.mark.parametrize("now, failed, warned", [(BEFORE, 0, 1), (AT, 1, 0)])
def test_missing_usage_warns_then_fails(now, failed, warned):
    ce.check_usage(None, now)
    assert (len(ce.problems), len(ce.warnings)) == (failed, warned)


@pytest.mark.parametrize("field", ["model", "embedding_model", "cache_hit", "input_tokens", "total_tokens"])
def test_missing_usage_field_by_date(field):
    usage = {k: v for k, v in GOOD_USAGE.items() if k != field}
    ce.check_usage(usage, BEFORE)
    assert ce.problems == [] and len(ce.warnings) == 1
    ce.check_usage(usage, AT)
    assert len(ce.problems) == 1 and field in ce.problems[0]


def test_good_usage_passes_after_deadline():
    ce.check_usage(GOOD_USAGE, AT)
    assert ce.problems == [] and ce.warnings == []


# --- 보고했지만 틀린 값은 날짜와 관계없이 FAIL --------------------------------
@pytest.mark.parametrize("now", [BEFORE, AT])
@pytest.mark.parametrize("patch", [
    {"model": "gpt-4o-mini"},
    {"embedding_model": "text-embedding-3-large"},
    {"total_tokens": 999},                 # 합계 불일치
    {"output_tokens": -1, "total_tokens": 99},
    {"input_tokens": "100"},               # 정수 아님
    {"input_tokens": True},                # bool은 정수로 보지 않음
    {"cache_hit": "false"},               # 문자열은 불리언이 아님
])
def test_wrong_usage_always_fails(now, patch):
    ce.check_usage({**GOOD_USAGE, **patch}, now)
    assert ce.problems, patch


@pytest.mark.parametrize("now", [BEFORE, AT])
def test_usage_not_object_fails(now):
    ce.check_usage(["gpt-6-luna"], now)
    assert len(ce.problems) == 1


# --- 최상위 JSON 형식 ------------------------------------------------------------
@pytest.mark.parametrize("raw", [b"[]", b'"ok"', b"null", b"1"])
def test_health_non_object_fails_without_exception(monkeypatch, raw):
    fake_call(monkeypatch, health=raw)
    assert ce.check_health("http://x") is False
    assert "객체가 아닙니다" in ce.problems[0]


@pytest.mark.parametrize("raw", [b"[]", b'"answer"', b"null"])
def test_invoke_non_object_fails_without_exception(monkeypatch, raw):
    fake_call(monkeypatch, invoke=raw)
    ce.check_invoke("http://x", "질문", AT)
    assert any("객체가 아닙니다" in p for p in ce.problems)


def test_invoke_good_body_passes(monkeypatch):
    fake_call(monkeypatch, invoke=json.dumps(GOOD_BODY).encode())
    ce.check_invoke("http://x", "질문", AT)
    assert ce.problems == []


@pytest.mark.parametrize("document,page,allowed", [
    ("MAN-INKJET-CVT830", 466, {"v2", "v3"}),
    ("MAN-LASER-CVL2508", 633, {"v2", "v3"}),
    ("QSG-INKJET-CVT830", 7, {"v2", "v3"}),
    ("QSG-LASER-CVL2480", 2, {"v2", "v3"}),
    ("BRO-INKJET-T830", 7, {"v3"}),
    ("BRO-INKJET-T830", 8, {"v3"}),
    ("BRO-LASER-L2805", 5, {"v3"}),
    ("BRO-LASER-L2805", 6, {"v3"}),
    ("BRO-INKJET-T830", 9, set()),
    ("BRO-LASER-L2805", 7, set()),
    ("BRO-INKJET-T830", 0, set()),
    ("BRO-UNKNOWN", 1, set()),
])
@pytest.mark.parametrize("profile", ["v2", "v3"])
def test_runner_and_both_checks_agree_on_citation(monkeypatch, document, page, allowed, profile):
    from src.api import to_runner
    from src.common.schemas import AgentResult, Citation, Metrics, Status
    from src.evaluation import contract, run
    from src.evaluation.runner_client import InvokeOutcome

    result = AgentResult(status=Status.ANSWERED, answer="테스트",
                         citations=[Citation(id="c1", chunk_id="fixture", document_id=document, pdf_page=page)],
                         metrics=Metrics(input_tokens=19, output_tokens=4))
    body = to_runner(result).model_dump()
    assert (body["evidence"][0]["document_id"], body["evidence"][0]["pdf_page"]) == (document, page)
    assert body["usage"]["total_tokens"] == 23
    fake_call(monkeypatch, invoke=json.dumps(body).encode())
    ce.check_invoke("http://x", "질문", AT, document_profile=profile)
    issues = contract.validate(body, document_profile=profile, strict_usage=True)
    monkeypatch.setattr(run, "invoke", lambda *args, **kwargs: InvokeOutcome(
        kind="ok", body=body, headers={"Content-Type": "application/json"}))
    row = run.run_one("unused", {"question": "fixture", "query_id": "fixture"}, "local", "B_hybrid",
                      document_profile=profile)
    assert row["document_profile"] == profile and row["evidence"] == body["evidence"]
    assert (not ce.problems) == (not contract.has_fail(issues)) == (not row["contract_fail"]) == (profile in allowed)


@pytest.mark.parametrize("document_id", ["QSG-INKJET-CVT830", "QSG-LASER-CVL2480"])
def test_invoke_accepts_day2_qsg_evidence(monkeypatch, document_id):
    body = {**GOOD_BODY, "evidence": [{"document_id": document_id, "pdf_page": 1}]}
    fake_call(monkeypatch, invoke=json.dumps(body).encode())
    ce.check_invoke("http://x", "질문", AT)
    assert ce.problems == []


def test_invoke_missing_abstained_fails(monkeypatch):
    body = {k: v for k, v in GOOD_BODY.items() if k != "abstained"}
    fake_call(monkeypatch, invoke=json.dumps(body).encode())
    ce.check_invoke("http://x", "질문", BEFORE)
    assert any("abstained" in p for p in ce.problems)


def test_invoke_without_usage_warns_on_1123_fails_on_1124(monkeypatch):
    body = {k: v for k, v in GOOD_BODY.items() if k != "usage"}
    fake_call(monkeypatch, invoke=json.dumps(body).encode())
    ce.check_invoke("http://x", "질문", BEFORE)
    assert ce.problems == [] and len(ce.warnings) == 1
    ce.check_invoke("http://x", "질문", AT)
    assert len(ce.problems) == 1


def test_invoke_connection_error_fails(monkeypatch):
    def boom(*a, **k):
        raise TimeoutError("timed out")
    monkeypatch.setattr(ce, "call", boom)
    ce.check_invoke("http://x", "질문", AT)
    assert "연결 실패" in ce.problems[0]


def test_main_exit_code_and_as_of(monkeypatch):
    body = {k: v for k, v in GOOD_BODY.items() if k != "usage"}
    fake_call(monkeypatch, invoke=json.dumps(body).encode())
    ce.main(["https://abc.ngrok-free.app", "--as-of", "2026-11-23T10:00"])  # 경고만 → 종료하지 않음
    with pytest.raises(SystemExit) as e:
        ce.main(["https://abc.ngrok-free.app", "--as-of", "2026-11-24T09:00"])
    assert e.value.code == 1


# --- 60초 제한 (전체 응답 시간) ---------------------------------------------------
@pytest.mark.parametrize("sec, failed, warned", [
    (1.0, 0, 0),
    (46.0, 0, 1),     # 45초(75%) 초과: 경고만
    (59.9, 0, 1),     # 제한 직전: 경고만
    (60.0, 1, 0),     # 정확히 60.0초도 보수적으로 FAIL (P2)
    (60.5, 1, 0),     # 응답은 왔지만 60초 초과 → FAIL
])
def test_invoke_total_time_limit(monkeypatch, sec, failed, warned):
    fake_call(monkeypatch, invoke=json.dumps(GOOD_BODY).encode(), sec=sec)
    ce.check_invoke("http://x", "질문", AT)
    assert (len(ce.problems), len(ce.warnings)) == (failed, warned)
    if failed:
        assert "60초" in ce.problems[0]


def test_invoke_deadline_exceeded_fails_as_timeout(monkeypatch):
    def slow(*a, **k):
        raise ce.DeadlineExceeded("60.0초 동안 응답이 끝나지 않음")
    monkeypatch.setattr(ce, "call", slow)
    ce.check_invoke("http://x", "질문", AT)
    assert len(ce.problems) == 1 and "60초 초과" in ce.problems[0]


def test_main_fails_when_invoke_over_limit(monkeypatch):
    fake_call(monkeypatch, invoke=json.dumps(GOOD_BODY).encode(), sec=61.0)
    with pytest.raises(SystemExit) as e:
        ce.main(["https://abc.ngrok-free.app", "--as-of", "2026-11-24T09:00"])
    assert e.value.code == 1


def test_call_enforces_wall_clock_deadline(monkeypatch):
    import time

    def hang(*a, **k):
        time.sleep(2)
        return 200, {}, b"{}", 2.0
    monkeypatch.setattr(ce, "_request", hang)
    start = time.monotonic()
    with pytest.raises(ce.DeadlineExceeded):
        ce.call("POST", "http://x/agent/invoke", {}, 0.2)
    assert time.monotonic() - start < 1.5  # 요청이 끝나기를 기다리지 않고 제한 시각에 끊는다


def test_call_passes_value_and_error_through(monkeypatch):
    monkeypatch.setattr(ce, "_request", lambda *a, **k: (200, {"A": "b"}, b"{}", 0.01))
    assert ce.call("GET", "http://x/health", None, 1) == (200, {"A": "b"}, b"{}", 0.01)

    def boom(*a, **k):
        raise ConnectionRefusedError("refused")
    monkeypatch.setattr(ce, "_request", boom)
    with pytest.raises(ConnectionRefusedError):
        ce.call("GET", "http://x/health", None, 1)


def test_call_cuts_trickling_server():
    """조금씩 계속 보내는 서버: 소켓 timeout(한 번에 0.3초)으로는 안 끊기지만 전체 0.3초 제한으로 끊는다."""
    import http.server
    import threading
    import time

    class Trickle(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = b'{"status":"ok"}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            for b in body:  # 0.1초마다 1바이트 → 전체 약 1.5초
                try:
                    self.wfile.write(bytes([b]))
                    self.wfile.flush()
                except OSError:
                    return
                time.sleep(0.1)

        def log_message(self, *a):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Trickle)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/health"
        with pytest.raises(ce.DeadlineExceeded):
            ce.call("GET", url, None, 0.3)
        # 대조: 기존 방식(소켓 timeout만)은 같은 서버에서 끊기지 않고 끝까지 받는다
        status, _, raw, sec = ce._request("GET", url, None, 0.3)
        assert status == 200 and raw == b'{"status":"ok"}' and sec > 0.3
    finally:
        server.shutdown()
        server.server_close()
