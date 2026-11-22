"""포털 사전 테스트 전에 Team Agent 주소를 같은 규칙으로 미리 확인한다 (API 규격 v2, 2026-11-22 개정).

Runner처럼 인증 헤더·ngrok 우회 헤더 없이 GET /health → POST /agent/invoke를 부르고 응답 계약을 검사한다.
표준 라이브러리만 써서 서버 PC가 아닌 다른 PC(예: 팀원 노트북, 다른 와이파이)에서도 바로 돌릴 수 있다.

사용:
  python -m src.ops.check_endpoint https://<우리 고정 주소>.ngrok-free.app
  python -m src.ops.check_endpoint http://10.2.161.25:8000 --question "HL-L2464DW 토너 카트리지 교체 방법"
  python -m src.ops.check_endpoint http://127.0.0.1:8000 --local   # 내 PC에서 응답 형식만 볼 때

주의: 내 PC에서 PASS여도 포털 서버에서 그 주소에 닿지 않으면 사전 테스트는 실패한다.
다른 네트워크의 PC에서 한 번 더 돌려 보는 것이 가장 확실하다.
"""
from __future__ import annotations

import argparse
import ipaddress
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

OFFICIAL_DOCS = {"MAN-INKJET-CVT830", "MAN-LASER-CVL2508"}
GENERATION_MODEL = "gpt-6-luna"
EMBEDDING_MODEL = "text-embedding-3-small"
HEALTH_TIMEOUT = 10
INVOKE_TIMEOUT = 60
MAX_BYTES = 64 * 1024
FORBIDDEN_HOSTS = {"localhost", "127.0.0.1", "0.0.0.0", "::1"}
FORBIDDEN_PORTS = {22, 3389, 5432, 3306}
SAMPLE_QUESTION = "MFC-L2805DW의 피크 소비 전력은 얼마입니까?"

problems: list[str] = []
warnings: list[str] = []


def fail(msg: str) -> None:
    problems.append(msg)
    print(f"  [실패] {msg}")


def warn(msg: str) -> None:
    warnings.append(msg)
    print(f"  [경고] {msg}")


def ok(msg: str) -> None:
    print(f"  [OK] {msg}")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):  # 다른 주소로 Redirect하면 계약 오류
        return None


OPENER = urllib.request.build_opener(NoRedirect)


def call(method: str, url: str, body: dict | None, timeout: float) -> tuple[int, dict, bytes, float]:
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Content-Type": "application/json", "User-Agent": "rag-team-check/1"})
    start = time.monotonic()
    try:
        with OPENER.open(req, timeout=timeout) as r:
            return r.status, dict(r.headers), r.read(), time.monotonic() - start
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read(), time.monotonic() - start


def check_address(base: str, local: bool) -> str:
    print(f"[주소] {base}")
    u = urllib.parse.urlparse(base)
    if u.scheme not in ("http", "https") or not u.hostname:
        fail("http:// 또는 https:// 로 시작하는 기본 주소여야 합니다")
        return base
    if u.path not in ("", "/") or u.query:
        fail(f"경로 없는 기본 주소여야 합니다 (지금 경로: {u.path})")
    if u.port in FORBIDDEN_PORTS:
        fail(f"관리/DB 포트 {u.port}는 제출할 수 없습니다")
    if u.hostname in FORBIDDEN_HOSTS:
        (warn if local else fail)(f"{u.hostname}은 포털에 등록할 수 없습니다 (내 PC 확인용으로만 사용)")
    else:
        try:
            ip = ipaddress.ip_address(u.hostname)
            if ip.is_private:
                warn(f"{ip}는 내부망 주소입니다 - 포털 서버와 같은 학원 네트워크(KANT_16F)에서만 닿습니다")
        except ValueError:
            pass  # 도메인 (ngrok 등)
    return base.rstrip("/")


def check_health(base: str) -> bool:
    print("[GET /health]")
    try:
        status, headers, raw, sec = call("GET", base + "/health", None, HEALTH_TIMEOUT)
    except Exception as e:  # 연결 실패·시간 초과
        fail(f"연결 실패: {type(e).__name__}: {e}")
        return False
    if status != 200:
        fail(f"HTTP {status} (200이어야 함)")
        if b"ngrok" in raw.lower():
            fail("ngrok 안내 화면/오류가 응답됨 - 터널이 꺼졌거나 주소가 다릅니다")
        return False
    try:
        body = json.loads(raw)
    except ValueError:
        fail("JSON이 아닙니다" + (" (ngrok 안내 화면일 수 있음)" if b"ngrok" in raw.lower() else ""))
        return False
    if body.get("status") != "ok":
        fail(f'{{"status": "ok"}}가 아닙니다: {body}')
        return False
    ok(f"200 {body} · {sec:.2f}초")
    return True


def check_usage(usage: object) -> None:
    if usage is None:
        warn("usage 없음 - 11/24 09:00부터 사전 테스트 FAIL")
        return
    if not isinstance(usage, dict):
        fail("usage는 객체여야 합니다")
        return
    model = usage.get("model")
    if not model:
        warn("usage.model 없음 - 11/24 09:00부터 FAIL")
    elif model != GENERATION_MODEL:
        fail(f"usage.model={model!r} - 공식 생성 모델 {GENERATION_MODEL}와 다르면 FAIL")
    else:
        ok(f"usage.model = {model}")
    emb = usage.get("embedding_model")
    if not emb:
        warn("usage.embedding_model 없음 - 11/24 09:00부터 FAIL")
    elif emb != EMBEDDING_MODEL:
        fail(f"usage.embedding_model={emb!r} - 공식 임베딩 모델 {EMBEDDING_MODEL}와 다르면 FAIL")
    else:
        ok(f"usage.embedding_model = {emb}")
    tokens = {k: usage.get(k) for k in ("input_tokens", "output_tokens", "total_tokens")}
    bad = [k for k, v in tokens.items() if not isinstance(v, int) or isinstance(v, bool) or v < 0]
    if bad:
        fail(f"토큰 값은 0 이상의 정수여야 합니다: {bad}")
    elif tokens["total_tokens"] != tokens["input_tokens"] + tokens["output_tokens"]:
        fail(f"total_tokens {tokens['total_tokens']} ≠ input + output {tokens['input_tokens'] + tokens['output_tokens']}")
    else:
        ok(f"토큰 input {tokens['input_tokens']} · output {tokens['output_tokens']} · total {tokens['total_tokens']}")
        if tokens["total_tokens"] == 0:
            warn("토큰 0 - 캐시로 LLM을 전혀 부르지 않은 경우에만 허용됩니다")


def check_invoke(base: str, question: str) -> None:
    print("[POST /agent/invoke]")
    print(f"  질문: {question}")
    try:
        status, headers, raw, sec = call("POST", base + "/agent/invoke",
                                         {"question": question, "request_id": "r-local-check"}, INVOKE_TIMEOUT)
    except Exception as e:
        fail(f"연결 실패 또는 {INVOKE_TIMEOUT}초 초과: {type(e).__name__}: {e}")
        return
    if status != 200:
        fail(f"HTTP {status} - {raw[:200].decode('utf-8', 'replace')}")
        return
    ok(f"200 · {sec:.1f}초 · {len(raw):,} bytes")
    if sec > INVOKE_TIMEOUT * 0.75:
        warn(f"{sec:.0f}초 - 60초 제한에 가깝습니다 (Runner 측 네트워크 시간도 포함됨)")
    if len(raw) > MAX_BYTES:
        fail(f"응답 {len(raw):,} bytes - 64KB 초과")
    ctype = next((v for k, v in headers.items() if k.lower() == "content-type"), "")
    if "application/json" not in ctype:
        fail(f"Content-Type이 application/json이 아닙니다: {ctype}")
    try:
        body = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        fail("UTF-8 JSON이 아닙니다")
        return

    answer = body.get("answer")
    if not isinstance(answer, str) or not answer.strip():
        fail("answer는 빈 문자열이 아닌 문자열이어야 합니다")
    else:
        ok(f"answer: {answer[:80]}{'...' if len(answer) > 80 else ''}")

    abstained = body.get("abstained")
    if not isinstance(abstained, bool):
        fail("abstained는 true/false여야 합니다")

    evidence = body.get("evidence")
    if not isinstance(evidence, list):
        fail("evidence는 배열이어야 합니다 (근거가 없으면 [])")
    else:
        for i, e in enumerate(evidence):
            if not isinstance(e, dict) or e.get("document_id") not in OFFICIAL_DOCS:
                fail(f"evidence[{i}].document_id가 공식 문서 ID가 아닙니다: {e}")
            elif e.get("pdf_page") is not None and (not isinstance(e["pdf_page"], int) or e["pdf_page"] < 1):
                fail(f"evidence[{i}].pdf_page는 1 이상의 정수 또는 null이어야 합니다: {e['pdf_page']}")
        pages = [f"{e.get('document_id')} p{e.get('pdf_page')}" for e in evidence[:5] if isinstance(e, dict)]
        ok(f"evidence {len(evidence)}개 (채점은 앞 5개): {', '.join(pages) or '없음'}")
        if abstained is True and evidence:
            warn("abstained=true인데 evidence가 있습니다")
        if abstained is False and not evidence:
            warn("답변했는데 evidence가 비어 있습니다 - 근거 점수 0")

    ids = body.get("retrieved_chunk_ids")
    if ids is not None and (not isinstance(ids, list) or len(ids) > 20):
        fail("retrieved_chunk_ids는 최대 20개 배열이어야 합니다")

    check_usage(body.get("usage"))


def main() -> None:
    sys.stdout.reconfigure(errors="replace")  # Windows 콘솔(cp949)에서 못 찍는 글자는 ?로
    p = argparse.ArgumentParser(description="Team Agent 주소 사전 점검 (포털 사전 테스트와 같은 규칙)")
    p.add_argument("base_url", help="경로 없는 기본 주소 (예: https://xxxx.ngrok-free.app)")
    p.add_argument("--question", default=SAMPLE_QUESTION)
    p.add_argument("--local", action="store_true", help="localhost 주소 허용 (응답 형식만 확인)")
    args = p.parse_args()

    base = check_address(args.base_url, args.local)
    if check_health(base):
        check_invoke(base, args.question)

    print()
    if problems:
        print(f"[실패] FAIL - 문제 {len(problems)}개, 경고 {len(warnings)}개")
        sys.exit(1)
    print(f"[OK] PASS (경고 {len(warnings)}개) - 포털 [사전 테스트]에서 한 번 더 확인하세요")


if __name__ == "__main__":
    main()
