"""Runner 응답 계약 검사 (API 규격 v2, 2026-11-22 개정).

공지에 등록된 문서·인용 쪽 검사는 src.ops.check_endpoint와 공유한다.
issues는 (level, message) 목록. level = "fail"(그 문항 0점 위험) | "warn"(점수 손해 가능).
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from functools import lru_cache

from src.common.config import DATA_DIR, EVIDENCE_SCORED, MAX_RETRIEVED_CHUNK_IDS

DOCUMENT_PROFILES = {"v2": "2026-11-26", "v3": "2026-11-27"}
GENERATION_MODEL = "gpt-6-luna"  # 공식 평가 모델 (PR #3 기준, 공지로 재확인)
EMBEDDING_MODEL = "text-embedding-3-small"
KST = timezone(timedelta(hours=9))
USAGE_REQUIRED_FROM = datetime(2026, 11, 24, 9, 0, tzinfo=KST)  # 이때부터 usage 누락 = 사전 테스트 FAIL

Issue = tuple[str, str]


def usage_required(now: datetime | None = None) -> bool:
    return (now or datetime.now(KST)) >= USAGE_REQUIRED_FROM


@lru_cache(maxsize=2)
def _document_pages(profile: str) -> dict[str, int]:
    notice = DATA_DIR / "notices" / f"{DOCUMENT_PROFILES[profile]}.json"
    documents = json.loads(notice.read_text(encoding="utf-8"))["documents"]
    return {doc_id: spec["pages"] for doc_id, spec in documents.items()}


def citation_issues(evidence: list, document_profile: str) -> list[Issue]:
    pages = _document_pages(document_profile)
    issues: list[Issue] = []
    for i, item in enumerate(evidence):
        doc = item.get("document_id") if isinstance(item, dict) else None
        if not isinstance(doc, str) or doc not in pages:
            issues.append(("fail", f"evidence[{i}].document_id가 공식 문서 ID가 아님 ({document_profile}): {item}"))
            continue
        page = item.get("pdf_page")
        if page is not None and (type(page) is not int or page < 1):
            issues.append(("fail", f"evidence[{i}].pdf_page는 1 이상 정수 또는 null: {page!r}"))
        elif page is not None and document_profile == "v3" and page > pages[doc]:
            issues.append(("fail", f"evidence[{i}].pdf_page가 {doc}의 실제 {pages[doc]}쪽을 초과: {page}"))
        elif page is None and i < EVIDENCE_SCORED:
            issues.append(("warn", f"evidence[{i}].pdf_page 없음 → 문서 일치만 인정"))
    return issues


def validate(body: dict, headers: dict | None = None, *, strict_usage: bool | None = None,
             document_profile: str = "v2") -> list[Issue]:
    issues: list[Issue] = []
    strict = usage_required() if strict_usage is None else strict_usage

    if headers is not None:
        ctype = next((v for k, v in headers.items() if k.lower() == "content-type"), "")
        if "application/json" not in ctype:
            issues.append(("fail", f"Content-Type이 application/json이 아님: {ctype!r}"))

    answer = body.get("answer")
    if not isinstance(answer, str) or not answer.strip():
        issues.append(("fail", "answer는 비어 있지 않은 문자열이어야 함"))

    abstained = body.get("abstained", False)  # 선택 필드, 기본 false
    if not isinstance(abstained, bool):
        issues.append(("fail", "abstained는 true/false"))

    evidence = body.get("evidence")
    if not isinstance(evidence, list):
        issues.append(("fail", "evidence는 배열이어야 함 (근거 없으면 [])"))
    else:
        issues.extend(citation_issues(evidence, document_profile))
        if abstained is True and evidence:
            issues.append(("warn", "abstained=true인데 evidence가 있음 (거부면 [])"))
        if abstained is False and not evidence:
            issues.append(("warn", "답변했는데 evidence가 비어 있음 → 근거 점수 0"))

    ids = body.get("retrieved_chunk_ids")
    if ids is not None and (not isinstance(ids, list) or len(ids) > MAX_RETRIEVED_CHUNK_IDS):
        issues.append(("fail", f"retrieved_chunk_ids는 최대 {MAX_RETRIEVED_CHUNK_IDS}개 배열"))

    issues += _validate_usage(body.get("usage"), strict)
    return issues


def _validate_usage(usage: object, strict: bool) -> list[Issue]:
    missing_level = "fail" if strict else "warn"
    if usage is None:
        return [(missing_level, "usage 없음 (11/24 09:00부터 사전 테스트 FAIL)")]
    if not isinstance(usage, dict):
        return [("fail", "usage는 객체여야 함")]
    out: list[Issue] = []
    for key, official in (("model", GENERATION_MODEL), ("embedding_model", EMBEDDING_MODEL)):
        val = usage.get(key)
        if not val:
            out.append((missing_level, f"usage.{key} 없음"))
        elif val != official:
            out.append(("fail", f"usage.{key}={val!r} - 공식 모델 {official}와 다름"))
    cache_hit = usage.get("cache_hit")
    if cache_hit is None:
        out.append((missing_level, "usage.cache_hit 없음"))
    elif not isinstance(cache_hit, bool):
        out.append(("fail", "usage.cache_hit는 true/false여야 함"))
    toks = {k: usage.get(k) for k in ("input_tokens", "output_tokens", "total_tokens")}
    bad = [k for k, v in toks.items() if not isinstance(v, int) or isinstance(v, bool) or v < 0]
    if bad:
        out.append(("fail", f"usage 토큰은 0 이상 정수여야 함: {bad}"))
    elif toks["total_tokens"] != toks["input_tokens"] + toks["output_tokens"]:
        out.append(("fail", "usage.total_tokens ≠ input_tokens + output_tokens"))
    return out


def has_fail(issues: list[Issue]) -> bool:
    return any(level == "fail" for level, _ in issues)
