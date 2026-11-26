"""공식 Runner와 같은 조건으로 /agent/invoke를 부른다.

운영 공지 기준:
- 문항당 전체 60초 (재시도 포함). 넘으면 timeout.
- 재시도는 연결 실패 또는 HTTP 500·502·503·504일 때만, 같은 60초 안에서 1회.
- HTTP 200이 아니거나, Redirect, UTF-8 JSON 아님, 64KB 초과 → 그 문항 실패.

표준 라이브러리만 사용 (서버 PC가 아닌 노트북에서도 바로 실행).
"""
from __future__ import annotations

import json
import queue
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field

from src.common.config import RETRY_ON_HTTP, TIMEOUT_SECONDS

MAX_BYTES = 64 * 1024
USER_AGENT = "rag-team-eval/1"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):  # Redirect는 따라가지 않고 3xx 그대로 받는다
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


@dataclass
class InvokeOutcome:
    """한 문항 호출 결과. kind가 'ok'일 때만 body를 채점한다."""

    kind: str  # ok | timeout | connection_error | http_error | redirect | too_large | bad_json
    http_status: int | None = None
    body: dict | None = None
    headers: dict = field(default_factory=dict)
    size_bytes: int = 0
    latency_ms: float = 0.0  # 재시도 포함 전체 시간
    attempts: int = 0
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.kind == "ok"


def _attempt(url: str, payload: bytes, timeout: float) -> tuple[str, int | None, dict, bytes, str | None]:
    """요청 1회. (종류, 상태코드, 헤더, 본문, 오류) 반환. 시간 제한은 호출자가 건다."""
    req = urllib.request.Request(
        url, data=payload, method="POST",
        headers={"Content-Type": "application/json", "User-Agent": USER_AGENT},
    )
    try:
        with _OPENER.open(req, timeout=timeout) as r:
            return "resp", r.status, dict(r.headers), r.read(MAX_BYTES + 1), None
    except urllib.error.HTTPError as e:  # 4xx·5xx·3xx(리다이렉트 안 따라감)
        return "resp", e.code, dict(e.headers or {}), e.read(MAX_BYTES + 1) if e.fp else b"", None
    except TimeoutError as e:
        return "timeout", None, {}, b"", str(e) or "read timeout"
    except (urllib.error.URLError, ConnectionError, OSError) as e:
        reason = getattr(e, "reason", e)
        if isinstance(reason, TimeoutError):
            return "timeout", None, {}, b"", str(reason) or "connect timeout"
        return "conn", None, {}, b"", f"{type(reason).__name__}: {reason}"


def _attempt_with_deadline(url: str, payload: bytes, remaining: float):
    """소켓 timeout은 읽기 한 번 기준이라, 전체 시간을 스레드로 따로 잰다."""
    q: queue.Queue = queue.Queue(maxsize=1)
    t = threading.Thread(target=lambda: q.put(_attempt(url, payload, remaining)), daemon=True)
    t.start()
    try:
        return q.get(timeout=remaining)
    except queue.Empty:
        return "timeout", None, {}, b"", f"전체 {TIMEOUT_SECONDS}초 초과"


def invoke(base_url: str, question: str, request_id: str, budget_s: float = TIMEOUT_SECONDS) -> InvokeOutcome:
    url = base_url.rstrip("/") + "/agent/invoke"
    payload = json.dumps({"question": question, "request_id": request_id}, ensure_ascii=False).encode("utf-8")
    start = time.monotonic()
    attempts = 0

    while True:
        remaining = budget_s - (time.monotonic() - start)
        if remaining <= 0:
            return InvokeOutcome("timeout", attempts=attempts, latency_ms=_ms(start), error="시간 초과")
        attempts += 1
        kind, status, headers, raw, err = _attempt_with_deadline(url, payload, remaining)
        can_retry = attempts == 1 and (kind == "conn" or (kind == "resp" and status in RETRY_ON_HTTP))
        if can_retry and budget_s - (time.monotonic() - start) > 0:
            continue
        break

    latency = _ms(start)
    if latency > budget_s * 1000:
        kind = "timeout"
    common = {"http_status": status, "headers": headers, "size_bytes": len(raw), "latency_ms": latency,
              "attempts": attempts}

    if kind == "timeout":
        return InvokeOutcome("timeout", error=err, **common)
    if kind == "conn":
        return InvokeOutcome("connection_error", error=err, **common)
    if status is not None and 300 <= status < 400:
        return InvokeOutcome("redirect", error=f"HTTP {status} → {headers.get('Location')}", **common)
    if status != 200:
        return InvokeOutcome("http_error", error=f"HTTP {status}: {raw[:200].decode('utf-8', 'replace')}", **common)
    if len(raw) > MAX_BYTES:
        return InvokeOutcome("too_large", error=f"{len(raw):,} bytes > 64KB", **common)
    try:
        body = json.loads(raw.decode("utf-8"))
        if not isinstance(body, dict):
            raise ValueError("JSON 객체가 아님")  # noqa: TRY004 - bad_json으로 함께 처리
    except (UnicodeDecodeError, ValueError) as e:
        return InvokeOutcome("bad_json", error=f"UTF-8 JSON 아님: {e}", **common)
    return InvokeOutcome("ok", body=body, **common)


def get_health(base_url: str, timeout: float, *, manifest: bool = False) -> tuple[int | None, dict | None, str | None]:
    """GET /health. (상태코드, JSON 본문 또는 None, 오류)"""
    suffix = "/health?manifest=true" if manifest else "/health"
    req = urllib.request.Request(base_url.rstrip("/") + suffix, headers={"User-Agent": USER_AGENT})
    try:
        with _OPENER.open(req, timeout=timeout) as r:
            raw = r.read(MAX_BYTES)
            try:
                return r.status, json.loads(raw.decode("utf-8")), None
            except (UnicodeDecodeError, ValueError):
                return r.status, None, None
    except urllib.error.HTTPError as e:
        return e.code, None, f"HTTP {e.code}"
    except Exception as e:  # noqa: BLE001 - 진단용, 어떤 실패든 그대로 보여준다
        return None, None, f"{type(e).__name__}: {e}"


def _ms(start: float) -> float:
    return round((time.monotonic() - start) * 1000, 1)
