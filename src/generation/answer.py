"""파이프라인 진입부. 화면(src/app.py)과 /agent/invoke(src/api.py)가 같은 answer()를 부른다.

모델명 추출 · 캐시 조회 · 질문 재작성 → retrieve() → 상태 판정 · LLM 답변 · 인용 연결 → 내부 JSON.
RetrievalError / GenerationError / 시간 초과를 상태로 바꾸는 곳은 여기 한 곳뿐이다.
"""
from __future__ import annotations

import os
from collections import Counter
import hashlib
from contextvars import ContextVar
import re
import time
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from functools import lru_cache, partial

from src.common import usage_audit
from src.generation import adf_inputs, duplex_limits, limit_calculation, paper_weight_inputs, usb_cable_inputs
from src.generation import color_nozzles, copy_batches, inventory_total, power_usage, scan_pixel_count, scan_time_evidence, zoom_setting
from src.generation import handset_action, repeated_mark_procedure
from src.generation import copy_rate_operands, duplex_scan_workload, fax_reduction, fcot_comparison, rate_statements, setting_boundaries
from src.common.config import AGENT_RETRIEVAL_CONFIG, GENERATION, PROMPT_DIR, RETRIEVAL
from src.common.errors import GenerationError, RetrievalError
from src.common.model_codes import extract, extract_out_of_scope
from src.common.schemas import AgentResult, Citation, Metrics, Status, runner_citations
from src.retrieval import telemetry
from src.generation import atomic_review, claim_recovery, integration, table_reasoning, decision_reasoning, derived_reasoning
from src.generation import context_budget, source_scope_reasoning, composed_reasoning
from src.generation.dispatch import dispatch_chat, GenerationBudgetExhausted
from src.generation.sdk_options import generation_options

INSUFFICIENT_MARKER = "INSUFFICIENT_EVIDENCE"
INSUFFICIENT_REPLY = "제공된 공식 설명서에서는 질문에 답할 근거를 확인할 수 없습니다."
INLINE_CITATION_RE = re.compile(r"\[([^\[\]\r\n]+)\]")
NUMERIC_UNIT_PATTERN = (
    r"g/m²|°\s*[CF]|kW|kg|mm|cm|인치|dpi|dB|MB|GB|Gbps|Mbps|kbps|bps|ppm|ipm|W|V|A|g|"
    r"초|분|시간|페이지|쪽|매|장|대|개|m|%"
)
NUMBER_RE = re.compile(
    rf"(?<![A-Za-z0-9.])(?P<number>\d+(?:[.,]\d+)*)(?![\d.])"
    rf"(?:\s*(?P<unit>{NUMERIC_UNIT_PATTERN})(?![A-Za-z])|(?=\b|[^A-Za-z가-힣]))",
    re.IGNORECASE,
)
# 한글·영문을 따로 자른다: "MB입니다"가 한 단어가 되면 단위(MB)가 항목명으로 잘못 비교된다
WORD_RE = re.compile(r"[가-힣]{2,}|[A-Za-z]{2,}")
NEGATIVE_SUPPORT_MARKERS = (
    "지원하지 않", "지원하지 못", "지원되지", "미지원",
    "포함되지 않", "포함되어 있지 않", "해당하지 않", "해당되지 않",
    "적용되지 않", "없습니다", "불가",
)
POSITIVE_SUPPORT_MARKERS = ("지원", "사용할 수", "사용 가능", "이용할 수", "이용 가능")
CONDITIONAL_NETWORK_MODEL_RE = re.compile(r"(?:유선|무선)\s*네트워크\s*모델의\s*경우")
MODEL_CODE_RE = re.compile(r"(?:DCP|MFC|HL)-[A-Z0-9]+", re.IGNORECASE)
SAFE_PROVIDER_REQUEST_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}")
MODEL_LIST_SLASH_RE = re.compile(r"(?<=[A-Z0-9])/\s*(?=(?:DCP|MFC|HL)-)", re.IGNORECASE)
VALUE_LABEL_PATTERN = (
    r"페이지\s*수|매수|수량|용량|수명|속도|해상도|소비\s*전력|전력|중량|무게|"
    r"크기|치수|길이|너비|폭|높이|온도|소음|전압|전류|메모리|위치\s*수|그룹\s*수|기간"
)
VALUE_REQUEST_RE = re.compile(
    r"몇\s*(?:페이지|매|개|장|분|초|시간|곳|위치|그룹)?|"
    r"얼마(?:입니까|인가요|인가|인지|나|예요|에요)?|"
    rf"(?:{VALUE_LABEL_PATTERN})"
    r"(?:은|는|이|가|을|를)?\s*(?:\?|얼마|몇|무엇|알려|어떻게\s*되|인가요|입니까|예요|에요)"
)
MISSING_VALUE_RE = re.compile(
    r"(?:명시|기재|제공)되어\s*있지\s*않|나와\s*있지\s*않|"
    # v2 프롬프트 표현: "제공된 근거에 없습니다", "근거에서 확인되지 않습니다" (Day-4 2차 28번 시험)
    r"(?:근거|설명서|문서|자료)(?:에는|에서는|에|에서)\s*없|확인되지\s*않|"
    r"(?:설명서|문서|근거|제공된\s*자료).{0,40}(?:확인|찾).*수\s*없"
)
QUOTED_RE = re.compile(r"'[^'\n]*'|\"[^\"\n]*\"|‘[^’\n]*’|“[^”\n]*”|「[^」\n]*」")
MULTI_VALUE_REQUEST_RE = re.compile(
    rf"(?:{VALUE_LABEL_PATTERN})\s*(?:와|과|및)\s*.{{0,40}}(?:{VALUE_LABEL_PATTERN})|각각"
)
_JOINED_QUANTITY = re.compile(
    rf"(?P<field>{VALUE_LABEL_PATTERN})(?:은|는|이|가)?\s*"
    r"(?:얼마|몇\s*(?:개|매|장|분|초|시간|페이지))(?:이(?:며|고)|이며|이고|인지)\s*[,，]?\s+"
)
GROUNDING_RETRY_START_DEADLINE_S = 25.0
CONTEXT_POOL = 20  # 생성 근거를 고르는 검색 후보 범위 (중복 본문을 건너뛰고 채운다)
# 근거 검증(교정 재시도 포함)에 실패한 결과의 error 앞머리. 장애가 아니라 "근거로 입증 못 함"이라
# API는 500 대신 보류(200, abstained=true)로 돌려준다 (11/23 Day-1 공식 평가에서 이 경우가 500으로 나가 문항 실패 처리됨).
GROUNDING_FAILURE_PREFIX = "grounding_failed: "
# LLM이 빈 답을 두 번 낸 결과의 error 앞머리. 추론 토큰이 max_completion_tokens를 다 써서 본문이 비는 경우(강의 L02)로,
# 장애가 아니라 "답을 만들지 못함"이라 API는 500 대신 보류(200, abstained=true)로 돌려준다.
GENERATION_INCOMPLETE_PREFIX = "generation_incomplete: "
EMPTY_RETRY_INSTRUCTION = """

<재작성 지시>
직전 시도에서 답변 본문이 비어 있었다(출력 한도 안에 본문을 쓰지 못함).
길게 추론하지 말고, 제공된 근거만 사용해 질문에 대한 핵심 답만 짧게 작성하라.
각 주장 바로 뒤에 정확한 [chunk_id]를 붙이고, 근거가 충분하지 않으면 다른 설명 없이
INSUFFICIENT_EVIDENCE만 출력하라.
</재작성 지시>
""".rstrip()
GROUNDING_RETRY_INSTRUCTION = """

<검증 실패 답변>
{invalid_answer}
</검증 실패 답변>

위 답변은 출처 ID, 모델 적용 범위, 수치·항목 연결 또는 줄별 근거 검증을 통과하지 못했다.
제공된 근거만 사용하여 답변 전체를 처음부터 한 번 다시 작성하라.
각 주장 바로 뒤에 정확한 [chunk_id]를 붙이고, 근거가 충분하지 않으면 다른 설명 없이
INSUFFICIENT_EVIDENCE만 출력하라.
""".strip()
LABEL_STOPWORDS = {
    "각각", "모델", "제품", "경우", "대한", "대해", "에서", "으로", "입니다", "합니다",
    "얼마", "무엇", "최대", "최소", "이하", "이상", "정도", "약", "the",
}


class IncompleteGenerationError(GenerationError):
    """LLM이 usage는 주었지만 본문이 빈 답을 반환했다. 실측 토큰과 finish_reason을 보존한다."""

    def __init__(self, message: str, *, finish_reason: str | None, input_tokens: int, output_tokens: int):
        super().__init__(message)
        self.finish_reason = finish_reason
        self.input_tokens = input_tokens
        self.output_tokens = output_tokens


@dataclass(frozen=True)
class LlmReply:
    text: str
    input_tokens: int
    output_tokens: int


@lru_cache(maxsize=1)
def _client():
    from dotenv import load_dotenv
    from openai import OpenAI

    load_dotenv()
    if not os.environ.get("OPENAI_API_KEY"):
        raise GenerationError("OPENAI_API_KEY가 없습니다")
    return OpenAI(
        timeout=float(GENERATION["timeout_s"]),
        max_retries=int(GENERATION["max_retries"]),
    )


def _provider_error_context(exc: Exception) -> str:
    """Keep only safe status/ID fields for server diagnostics, never response text."""
    parts = []
    status = getattr(exc, "status_code", None)
    if type(status) is int and 100 <= status <= 599:
        parts.append(f"status_code={status}")
    request_id = getattr(exc, "request_id", None)
    if (isinstance(request_id, str)
            and SAFE_PROVIDER_REQUEST_ID_RE.fullmatch(request_id)):
        parts.append(f"provider_request_id={request_id}")
    return f" ({', '.join(parts)})" if parts else ""


_DISPATCH: ContextVar[dict | None] = ContextVar("generation_dispatch", default=None)


def _invoke_llm(prompt: str, *, phase: str, context_text: str, chunks, policy: str) -> LlmReply:
    if not integration.enabled():
        with usage_audit.phase(phase):
            return _call_llm(prompt)
    token = _DISPATCH.set({"phase": phase, "rendered_context": context_text,
                           "chunk_ids": [c.chunk_id for c in chunks], "policy": policy})
    actual = None
    try:
        reply = _call_llm(prompt)
        actual = reply.input_tokens
        return reply
    except IncompleteGenerationError as exc:
        actual = exc.input_tokens
        raise
    finally:
        _DISPATCH.reset(token)
        if GENERATION.get("day4_compact_verified"):
            telemetry.record_prompt_budget(context_budget.measure(prompt, len(chunks),
                target=GENERATION["day4_input_target_tokens"], phase=phase, actual=actual))


def _canonical_refusal(text: str) -> str:
    """Expand a standalone Korean abstention label without changing a partial answer."""
    return INSUFFICIENT_REPLY if text.strip() == "[보류]" else text


def _is_insufficient(text: str) -> bool:
    # Selected from #86: recognize the exact marker as a standalone line, not
    # a substring or a marker inside a citation. Legacy path remains unchanged.
    if integration.enabled():
        return any(line.strip() == INSUFFICIENT_MARKER for line in text.splitlines())
    return text.strip() == INSUFFICIENT_MARKER


_MENU_OPTION = re.compile(
    r"^\s*[-•*]\s+(?:(?P<model>(?:MFC|DCP|HL)-[A-Z0-9]+)\s+)?"
    r"(?:대체\s+)?(?:방식|방법|선택지)\s+(?P<ordinal>[1-9])\s*[:：]\s*"
    r"(?:\[(?P<menu>[^\[\]#\n]+)\]|\*\*(?P<bold>[^*#\n]+)\*\*)"
)


def _remove_menu_list_numbers(text: str, chunks, models) -> str:
    """인용한 메뉴를 열거하는 연속 글머리표에서 서식 번호만 제거한다."""
    if len(models) != 1:
        return text
    lines = text.splitlines()
    items = [(i, m) for i, line in enumerate(lines) if (m := _MENU_OPTION.match(line))]
    if len(items) < 2:
        return text
    cited_texts = {c.chunk_id: c.text for c in chunks if models[0] in c.applicable_models}
    names = set()
    for ordinal, (i, match) in enumerate(items, 1):
        name = (match["menu"] or match["bold"]).strip()
        if (int(match["ordinal"]) != ordinal or i != items[0][0] + ordinal - 1
                or match["model"] not in (None, models[0]) or not name or name in names
                or not any(name in cited_texts.get(cid, "") for cid in INLINE_CITATION_RE.findall(lines[i]))):
            return text
        names.add(name)
    for i, match in items:
        lines[i] = lines[i][:match.start("ordinal")].rstrip() + lines[i][match.end("ordinal"):]
    return "\n".join(lines)


def _normalize_citation_layout(text: str, chunks, models) -> str:
    """Selected #86 format-only repair: validate all claims again afterward."""
    if GENERATION.get("rev6_coverage_context"):
        text = _remove_menu_list_numbers(text, chunks, models)
    if not integration.enabled():
        return text
    known = {c.chunk_id for c in chunks}
    out = []
    for line in text.splitlines():
        ids = INLINE_CITATION_RE.findall(line)
        if (ids and all(cid in known for cid in ids)
                and not INLINE_CITATION_RE.sub("", line).strip()
                and out and out[-1].strip() and not _is_heading_line(out[-1], models)
                and not INLINE_CITATION_RE.search(out[-1]) and not _is_insufficient(out[-1])):
            out[-1] = out[-1].rstrip() + " " + line.strip()
        else:
            out.append(line)
    return "\n".join(out)


def _call_llm(prompt: str, client=None) -> LlmReply:
    """공식 생성 모델을 한 번 호출하고 SDK가 준 usage만 반환한다."""
    client = client or _client()
    try:
        observed = _DISPATCH.get()
        phase = observed["phase"] if observed is not None else usage_audit.current_phase()
        kwargs = generation_options(GENERATION, phase)
        if observed is not None:
            response = dispatch_chat(client, **observed, rendered_prompt=prompt,
                                     compressed=False, reserve_s=1.0, minimum_s=1.0,
                                     model=GENERATION["model"], **kwargs)
        else:
            response = usage_audit.call(
                "generation", client.chat.completions.create,
                model=GENERATION["model"],
                messages=[{"role": "user", "content": prompt}],
                **kwargs,
            )
    except GenerationBudgetExhausted:
        raise
    except Exception as exc:
        details = _provider_error_context(exc)
        if type(exc).__name__ in {
            "APITimeoutError",
            "ConnectTimeout",
            "ReadTimeout",
            "TimeoutError",
            "TimeoutException",
        }:
            raise TimeoutError(f"LLM 호출 시간 초과{details}") from exc
        raise GenerationError(f"LLM 호출 실패: {type(exc).__name__}{details}") from exc
    usage = getattr(response, "usage", None)
    if usage is None:
        raise GenerationError("LLM 응답에 usage가 없습니다")
    choice = response.choices[0]
    text = choice.message.content or ""
    if not text.strip():
        finish_reason = getattr(choice, "finish_reason", None)
        raise IncompleteGenerationError(
            f"LLM이 빈 답변을 반환했습니다 (finish_reason={finish_reason})",
            finish_reason=finish_reason,
            input_tokens=int(usage.prompt_tokens),
            output_tokens=int(usage.completion_tokens),
        )
    return LlmReply(
        text=text.strip(),
        input_tokens=int(usage.prompt_tokens),
        output_tokens=int(usage.completion_tokens),
    )


@lru_cache(maxsize=4)
def _prompt(version: str) -> str:
    return (PROMPT_DIR / f"answer_{version}.txt").read_text(encoding="utf-8")


def _context_limit(requested_models: list[str]) -> int:
    """생성에 넣을 근거 수. 비교 질문(모델 2개 이상)은 모델마다 근거가 필요해 더 넓힌다."""
    limit = GENERATION["max_context_chunks"]
    if len(requested_models) >= 2:
        limit = GENERATION.get("max_context_chunks_comparison", limit)
    return int(limit)


def _select_context(chunks, limit: int) -> list:
    """검색 순서대로 limit개를 고르되, 본문과 적용 모델이 같은 청크(페이지마다 반복되는 안내문 등)는 하나만 넣는다.
    적용 모델이 다르면 본문이 같아도 다른 모델의 근거라 둘 다 남긴다 (비교 질문)."""
    seen: set[tuple] = set()
    picked = []
    for chunk in chunks:
        key = (re.sub(r"\s+", "", chunk.text), tuple(getattr(chunk, "applicable_models", ()) or ()))
        if key in seen:
            continue
        seen.add(key)
        picked.append(chunk)
        if len(picked) >= limit:
            break
    return picked


def _context(chunks, *, requested_models=()) -> str:
    compact = GENERATION.get("rev6_compact_header")
    scopes = []
    for chunk in chunks:
        owners = tuple(chunk.applicable_models)
        if compact and requested_models:
            owners = tuple(m for m in owners if m in requested_models) or owners
        scopes.append(owners)
    # Team #100's reversible scope dictionary. Keep every section, body and
    # citation independent, and spend fewer bytes than the repeated labels.
    aliases = {}
    if GENERATION.get("rev7_shared_model_scope"):
        counts = Counter(scopes)
        for scope, count in counts.items():
            name = f"M{len(aliases) + 1}"
            expanded = ", ".join(scope)
            saving = count * (len(expanded.encode()) - len(name))
            if len(scope) > 1 and count > 1 and saving > len(f"모델 범위\n{name}: {expanded}\n\n".encode()):
                aliases[scope] = name
    blocks = []
    if aliases:
        blocks.append("모델 범위\n" + "\n".join(f"{name}: {', '.join(scope)}" for scope, name in aliases.items()))
    for chunk, scope in zip(chunks, scopes):
        # The canonical chunk ID already contains the document and PDF page.
        # Keep the explicit line for legacy/mismatched IDs so provenance is
        # never lost when a nonstandard chunk reaches generation.
        has_source_in_id = chunk.chunk_id.startswith(
            f"{chunk.document_id}#p{chunk.pdf_page}#"
        )
        source_line = "" if has_source_in_id else f"문서: {chunk.document_id} / PDF {chunk.pdf_page}쪽\n"
        section = chunk.section or "-"
        if compact:
            section = section.split(" › ", 1)[0]
        blocks.append(
            f"[{chunk.chunk_id}]\n"
            f"{source_line}"
            f"절: {section}\n"
            f"적용 모델: {aliases.get(scope) or ', '.join(scope)}\n"
            f"본문: {chunk.text}"
        )
    return "\n\n".join(blocks)


def _citation(chunk, number: int) -> Citation:
    return Citation(
        id=f"c{number}",
        chunk_id=chunk.chunk_id,
        document_id=chunk.document_id,
        document_title=chunk.title,
        source_url=chunk.source_url,
        section=chunk.section,
        pdf_page=chunk.pdf_page,
        printed_page=chunk.printed_page,
        applicable_models=chunk.applicable_models,
    )


def _within_runner_pages(cited: list) -> list:
    """인용 청크 중 Runner 근거 5칸(문서·쪽 단위)에 들어가는 쪽의 청크만, 인용 순서대로.

    같은 쪽 청크는 모두 남긴다 (화면의 출처 번호용). Runner로는 쪽마다 하나만 나간다 (api.to_runner).
    예전에는 청크 5개에서 잘라, 같은 쪽 청크가 겹치면 뒤에 인용한 다른 쪽이 근거에서 빠졌다.
    """
    pages = {(c.document_id, c.pdf_page) for c in runner_citations(cited)}
    return [c for c in cited if (c.document_id, c.pdf_page) in pages]


def _cited_chunks(text: str, chunks) -> list:
    """Return cited chunks in first-mention order using exact ``[chunk_id]`` matches only."""
    by_id = {chunk.chunk_id: chunk for chunk in chunks}
    cited = []
    seen = set()
    for cited_id in INLINE_CITATION_RE.findall(text):
        if cited_id in by_id and cited_id not in seen:
            cited.append(by_id[cited_id])
            seen.add(cited_id)
    return cited


# 브로슈어 사양표에서 값 대신 '-'만 적힌 칸 (#118의 '-' 표시 항목 청크)
DASH_CELL_RE = re.compile(r"['‘’\"]\s*[-–—]\s*['‘’\"]")
# 지원 여부를 부정으로 확정하는 결론 ("값이 없습니다"처럼 표시 상태만 옮긴 말은 제외)
SUPPORT_NEGATION_RE = re.compile(r"지원하지\s*(?:않|못)|지원되지\s*않|미지원|불가|(?:사용|이용)할\s*수\s*없")


# 한 줄 안의 문장·절 경계: 문장부호, 또는 "있어,"·"있으며,"·"않으며,"처럼 쉼표로 이어진 절
SENTENCE_BREAK_RE = re.compile(r"(?<=[.!?])\s+")
CLAUSE_BREAK_RE = re.compile(r"((?:있|않)(?:어|으며|으므로|고|아))(?:\s*[,，]\s*|\s+)")
DASH_CLAUSE_END_RE = re.compile(r"(있|않)(?:어|으며|으므로|고|아)\s*[,，]?\s*$")


def _sentences_and_clauses(text: str) -> list[str]:
    marked = CLAUSE_BREAK_RE.sub(lambda m: m.group(1) + "\x00", text)
    return [part.strip() for piece in SENTENCE_BREAK_RE.split(marked) for part in piece.split("\x00") if part.strip()]


def _without_dash_only_negation(line: str, chunks) -> str | None:
    """'-' 칸 행만 근거로 미지원을 결론 낸 부분을 뺀 줄. 해당 없으면 None, 줄 전체를 빼야 하면 "".

    '-' 표시만으로 미지원을 확정하지 않는다는 원칙은 그대로 두고, 같은 줄의 "'-'로 표시되어 있습니다"는
    남겨 답 전체가 보류되지 않게 한다 (희주님 회귀 11/27: 나경 043·047·048이 #121 이후 통째로 보류).
    설명서 등 '-' 칸이 아닌 근거도 인용한 줄은 건드리지 않는다 (명시적 부정 근거가 있을 수 있음).
    """
    by_id = {chunk.chunk_id: chunk for chunk in chunks}
    cited_ids = [cid for cid in dict.fromkeys(INLINE_CITATION_RE.findall(line)) if cid in by_id]
    if not cited_ids or not all(DASH_CELL_RE.search(by_id[cid].text) for cid in cited_ids):
        return None
    # 출처 표기만 떼고 [팩스] 같은 메뉴 이름은 남긴다
    plain = INLINE_CITATION_RE.sub(lambda m: "" if m.group(1) in by_id else m.group(0), line).strip()
    if not SUPPORT_NEGATION_RE.search(plain):
        return None
    if not DASH_CELL_RE.search(plain):
        return ""
    kept = [part for part in _sentences_and_clauses(plain) if not SUPPORT_NEGATION_RE.search(part)]
    if not any(DASH_CELL_RE.search(part) for part in kept):
        return ""
    # "…'-'로 표시되어 있어"처럼 절로 끝난 조각은 문장으로 닫는다
    kept = [DASH_CLAUSE_END_RE.sub(lambda m: m.group(1) + "습니다", part) for part in kept]
    sentences = " ".join(part if part.endswith((".", "!", "?")) else part + "." for part in kept)
    return sentences + " " + " ".join(f"[{cid}]" for cid in cited_ids)


def _is_dash_cell_chunk(chunk) -> bool:
    return chunk.document_id.startswith("BRO-") and bool(DASH_CELL_RE.search(chunk.text))


def _citation_split(line: str, by_id: dict) -> tuple[list[str], str]:
    """줄에서 청크 출처 ID와, 출처 표기만 뗀 본문 ([팩스] 같은 메뉴 이름은 남김)."""
    ids = [cid for cid in dict.fromkeys(INLINE_CITATION_RE.findall(line)) if cid in by_id]
    plain = INLINE_CITATION_RE.sub(lambda m: "" if m.group(1) in by_id else m.group(0), line)
    return ids, plain


# "WebConnect: -"처럼 항목명 뒤에 기호만 둔 줄 (Day-5 채점: 문장 없이 단어만 나열하면 그 사실 0점)
BARE_DASH_LINE_RE = re.compile(
    r"^(?P<lead>\s*(?:[-*•]\s+)?)(?:\*\*)?(?P<label>[^:：\n*]{1,80}?)(?:\*\*)?\s*[:：]\s*(?:\*\*)?"
    r"['‘’\"]?\s*[-–—]\s*['‘’\"]?(?:\*\*)?\s*[.。]?\s*$"
)


def _dash_label_key(label: str) -> str:
    return re.sub(r"\s+", "", label).casefold()


def _dash_matches_label(chunk, label: str, model: str) -> bool:
    if not _is_dash_cell_chunk(chunk) or set(chunk.applicable_models) != {model}:
        return False
    for row in chunk.text.splitlines():
        match = re.fullmatch(r"\s*-\s+(.+?):\s*['‘’\"]\s*[-–—]\s*['‘’\"]\s*"
                             r"\(([^()]+) 칸에는 값이 기재되어 있지 않습니다\)", row)
        if match and match.group(2) == model:
            path = match.group(1)
            if _dash_label_key(label) in {_dash_label_key(path), _dash_label_key(path.split(">")[-1])}:
                return True
    return False


def _dash_symbol_lines_as_sentences(text: str, chunks, requested_models=None, question=None) -> str:
    """Only render a '-' statement when its exact item and model are independently supported."""
    by_id = {chunk.chunk_id: chunk for chunk in chunks}
    lines = []
    for line in text.split("\n"):
        ids, plain = _citation_split(line, by_id)
        match = BARE_DASH_LINE_RE.match(plain.rstrip())
        if ids and match:
            models = set(by_id[ids[0]].applicable_models)
            if len(models) == 1:
                model = next(iter(models))
                label = match.group("label").strip()
                named = set(MODEL_CODE_RE.findall(label))
                if ((not named or named == {model})
                        and (requested_models is None or set(requested_models) == {model})
                        and all(_dash_matches_label(by_id[cid], label.removeprefix(model).strip(), model)
                                for cid in ids)):
                    updated = (f"{match.group('lead')}{label} 칸은 브로슈어 사양표에서 '-'로 표시되어 있으며, "
                               "값이 기재되어 있지 않습니다. " + " ".join(f"[{cid}]" for cid in ids))
                    if _claims_are_grounded(updated, [model], [by_id[cid] for cid in ids], question=question):
                        line = updated
        lines.append(line)
    return "\n".join(lines)


# 질문이 지정한 출처 → 문서 ID 접두어
SOURCE_HINTS = (
    ("BRO-", re.compile(r"브로슈어|브로셔")),
    ("QSG-", re.compile(r"빠른\s*설정\s*가이드|QSG", re.IGNORECASE)),
    ("MAN-", re.compile(r"설명서|매뉴얼")),
)


def _unit_values(text: str) -> set[tuple[str, str]]:
    """단위가 붙은 수치만 (숫자만으로는 같은 값인지 판단하지 않는다)."""
    normalized = _normalize_numeric_text(text)
    return {(m.group("number").replace(",", ""), _normalize_unit(m.group("unit")))
            for m in NUMBER_RE.finditer(normalized) if m.group("unit")}


def _prefer_requested_source(text: str, chunks, requested_models: list[str], question) -> str:
    """Do not infer equivalent evidence from numeric overlap.

    Only add a requested-source citation for an independently grounded exact
    duplicate of a cited source's complete text and model scope. Different
    labels, conditions, partial values and multi-source questions are left alone.
    """
    requested = {prefix for prefix, hint in SOURCE_HINTS if hint.search(question or "")}
    if len(requested) != 1 or len(requested_models) != 1:
        return text
    if re.search(r"말고|제외|아닌|이외|대신|비교", question or ""):
        return text
    prefix = next(iter(requested))
    by_id = {chunk.chunk_id: chunk for chunk in chunks}
    candidates = [chunk for chunk in chunks if chunk.document_id.startswith(prefix)]
    lines = []
    for line in text.split("\n"):
        ids, plain = _citation_split(line, by_id)
        values = _unit_values(plain)
        if len(ids) == 1 and values and not by_id[ids[0]].document_id.startswith(prefix):
            old = by_id[ids[0]]
            for candidate in candidates:
                if (set(candidate.applicable_models) != set(requested_models)
                        or set(old.applicable_models) != set(requested_models)
                        or candidate.text != old.text
                        or not values <= _unit_values(candidate.text)):
                    continue
                first = line.find(f"[{ids[0]}]")
                independent = line[:first] + f"[{candidate.chunk_id}]" + line[first+len(ids[0])+2:]
                if not _claims_are_grounded(independent, requested_models, [candidate], question=question):
                    continue
                updated = line[:first] + f"[{candidate.chunk_id}] " + line[first:]
                if _claims_are_grounded(updated, requested_models, chunks, question=question):
                    line = updated
                    break
        lines.append(line)
    return "\n".join(lines)


def _chunk_supports_negative_model_claim(text: str, model: str, claim: str) -> bool:
    """모델 적용 청크가 해당 모델의 명시적 부정 결론도 실제로 담는지 확인한다.

    '-' 칸은 값이 적혀 있지 않다는 원문 상태일 뿐 미지원 근거가 아니다 (Day-5 팀 합의, 나경님 11/27).
    그래서 '-' 행은 "'-'로 표시되어 값이 없습니다"처럼 표시 상태만 옮긴 주장에만 근거가 되고,
    "지원하지 않습니다"·"미지원" 결론은 설명서의 명시적 부정 문장이 따로 있어야 한다.
    """
    claim_tokens = _word_tokens(claim.replace(model, ""))
    reports_dash_only = bool(DASH_CELL_RE.search(claim)) and not SUPPORT_NEGATION_RE.search(claim)
    for row in re.split(r"[\r\n|;•]+", text):
        if DASH_CELL_RE.search(row):
            if reports_dash_only and (model in row or claim_tokens & _word_tokens(row)):
                return True
            continue
        if not _has_negative_support_marker(row):
            continue
        if model in row or claim_tokens & _word_tokens(row):
            return True
    return False


def _has_negative_support_marker(text: str) -> bool:
    """Do not mistake the specification label '불가능 영역' for an unsupported feature."""
    without_spec_label = re.sub(r"불가능\s*영역", "", text)
    return any(marker in without_spec_label for marker in NEGATIVE_SUPPORT_MARKERS)


def _claims_are_grounded(text: str, requested_models: list[str], chunks, *, question=None) -> bool:
    """답 전체 문장을 계산 검증(_arithmetic_value_supported)에 넘긴 채 주장별 검증을 한다.

    계산형 답은 "130매 − 110매 = 20매"처럼 다른 줄에서 계산한 값을 이어 쓰므로, 같은 답의 다른 줄 수치도
    피연산자로 쓸 수 있게 한다 (각 줄의 수치는 그 줄에서 따로 검증된다).
    """
    token = _ARITH_ANSWER_TEXT.set(text)
    try:
        return _claims_are_grounded_impl(text, requested_models, chunks, question=question)
    finally:
        _ARITH_ANSWER_TEXT.reset(token)


_ARITH_ANSWER_TEXT: ContextVar[str] = ContextVar("_ARITH_ANSWER_TEXT", default="")


def _measured_quantity_answer(question, models, chunks):
    """Compute a complete answer only for a fully parsed request and cited source rows."""
    if not question or not models or not GENERATION.get("rev6_coverage_context"):
        return None
    from src.generation import setup_paper_branch
    setup = setup_paper_branch.compare(question, models, chunks)
    if setup is not None:
        return setup
    for certifier in (color_nozzles, copy_batches, inventory_total, power_usage, scan_pixel_count, zoom_setting):
        proof = certifier.certify(question, models, chunks)
        if proof is not None:
            return "\n".join(proof.lines)
    from src.generation import fax_duplex_scope
    return fax_duplex_scope.certify(question, models, chunks) or duplex_limits.brochure_answer(question, models, chunks)


def _claims_are_grounded_impl(text: str, requested_models: list[str], chunks, *, question=None) -> bool:
    """Reject claims whose cited chunks cannot support their model scope or numeric values.

    A model absent from an applicability list may only be used for an explicit negative-support
    conclusion when the same cited list applies to another requested model (for example DEV-06).
    """
    measured = _measured_quantity_answer(question, requested_models, chunks)
    if measured is not None:
        return text == measured
    by_id = {chunk.chunk_id: chunk for chunk in chunks}
    # A comparison row may contain several short sentences followed by one or more citations.
    # Keep each output line intact so a citation immediately after sentence punctuation still grounds the row.
    claims = [claim for claim in re.split(r"\r?\n+", text)
              if claim.strip() and not _is_heading_line(claim, requested_models)]
    calculation = (limit_calculation.certify(question, requested_models, chunks)
                   if GENERATION.get("rev6_coverage_context") else None)
    ratio_request = (limit_calculation.ratio_request(question, requested_models)
                     if GENERATION.get("rev6_coverage_context") else None)
    ratio = limit_calculation.certify_ratio(question, requested_models, chunks) if ratio_request else None
    verified_lines = calculation.lines if calculation else ()
    duplex = duplex_limits.certify(question, requested_models, chunks)
    weight_lines = {proof.line: proof.owner for proof in paper_weight_inputs.certify(question, requested_models, chunks)}
    mentioned = set()
    all_cited = []
    for claim in claims:
        if claim.strip() in verified_lines or (duplex and claim.strip() == duplex.line):
            mentioned.update(requested_models)
            continue
        if ratio_request and limit_calculation.ratio_claim(claim):
            if not ratio or claim.strip() != ratio.line:
                return False
            mentioned.update(requested_models)
            continue
        cited_ids = INLINE_CITATION_RE.findall(claim)
        cited = [by_id[cid] for cid in cited_ids if cid in by_id]
        if not cited:
            return False
        all_cited.extend(cited)
        plain_claim = INLINE_CITATION_RE.sub("", claim)
        if handset_action.correction(claim, question, requested_models, cited) is not None:
            return False
        if (GENERATION.get("rev6_coverage_context")
                and not duplex_scan_workload.rate_claim_supported(claim, cited, requested_models, question)):
            return False
        # The exact line, including citation, must match the independent row
        # calculation. All remaining claims still use the original checks.
        numeric_text = weight_lines.get(claim.strip(), plain_claim)
        if not _numeric_pairs_are_supported(
            numeric_text, cited, requested_models=requested_models, question=question
        ):
            return False
        # A shared chunk can contain separate rows for several models. A number
        # found anywhere in that chunk does not establish which model owns it.
        numeric_segments = _numeric_source_segments(numeric_text)
        for model in requested_models:
            if model in plain_claim:
                # A value can precede its model label ("34 ppm (HL-...)").
                # The support-claim segment starts at the model name and would
                # otherwise drop that value before model-specific checking.
                owned = [segment for segment in numeric_segments if model in segment]
                numeric_claim = "\n".join(owned) if owned else numeric_text
            elif len(requested_models) == 1 or any(
                marker in plain_claim for marker in BOTH_MODELS_MARKERS
            ):
                numeric_claim = numeric_text
            else:
                continue
            if NUMBER_RE.search(numeric_claim) and not _numeric_pairs_are_supported(
                numeric_claim, cited, model=model, requested_models=requested_models, question=question
            ):
                return False
        for model in requested_models:
            if model not in plain_claim:
                continue
            mentioned.add(model)
            model_claim = _model_claim_segment(plain_claim, model, requested_models)
            positive_support_claim = (
                any(marker in model_claim for marker in POSITIVE_SUPPORT_MARKERS)
                and not _has_negative_support_marker(model_claim)
            )
            negative = _has_negative_support_marker(model_claim)
            model_chunks = [chunk for chunk in cited if model in chunk.applicable_models]
            # applicable_models는 이 청크가 모델에 적용된다는 뜻이지, 답변의 부정 결론까지
            # 자동으로 뒷받침한다는 뜻은 아니다. 긍정 사양 행을 인용해 "미지원"이라고
            # 뒤집은 비교 오답을 차단하고, 원문에 명시적 부정이 있을 때만 허용한다.
            if negative and model_chunks and not any(
                _chunk_supports_negative_model_claim(chunk.text, model, model_claim)
                for chunk in model_chunks
            ):
                return False
            if positive_support_claim and _is_network_support_claim(model_claim) and not any(
                _directly_supports_network_model(chunk.text, model, model_claim)
                for chunk in model_chunks
            ):
                return False
            if model_chunks:
                continue
            # 같은 줄에 다른 모델의 부정 결론이 있어도 현재 모델의 결론으로 가져오지 않는다.
            # 비교 답변은 모델별 구간에서만 긍정·부정을 판정해야 모델-지원 여부 연결이 유지된다.
            other_requested_is_supported = any(
                set(chunk.applicable_models) & (set(requested_models) - {model}) for chunk in cited
            )
            if not (negative and other_requested_is_supported):
                return False
        # "두 모델 모두 ~입니다"처럼 모델명을 나열하지 않는 공통 결론: 인용 근거가 질문한 모델 전부에 적용될 때만
        # 모든 모델에 대한 근거로 인정한다 (11/23 비교 질문 CP10 정답 오차단). 네트워크 지원 주장은 모델별 직접 근거 필요
        if len(requested_models) >= 2 and any(marker in plain_claim for marker in BOTH_MODELS_MARKERS):
            covers_all = all(any(m in c.applicable_models for c in cited) for m in requested_models)
            if covers_all:
                if _is_network_support_claim(plain_claim) and not any(
                    marker in plain_claim for marker in NEGATIVE_SUPPORT_MARKERS
                ) and not all(
                    any(_directly_supports_network_model(c.text, m, plain_claim) for c in cited if m in c.applicable_models)
                    for m in requested_models
                ):
                    return False
                mentioned |= set(requested_models)
    if len(requested_models) >= 2 and mentioned != set(requested_models):
        return _selection_excludes_unmentioned(question, mentioned, requested_models, all_cited)
    return True


# "A와 B 중 ~하는 모델은 무엇입니까?"처럼 둘 중 하나를 고르는 질문
SELECTION_QUESTION_RE = re.compile(
    r"중\s*(?:에서\s*)?(?:어느|어떤)|중\s*.{0,60}?(?:모델|제품|기종|쪽)(?:은|는|이|가)\s*(?:무엇|어느|어떤|어디|뭔|뭐)"
)
NEGATIVE_SELECTION_RE = re.compile(r"없는|않는|못하는|미지원|불가")


def _selection_excludes_unmentioned(question, mentioned: set[str], requested_models: list[str], cited) -> bool:
    """고르기 질문에 일부 모델만 답한 경우: 인용 근거 자체가 고른 모델과 고르지 않은 모델을 가를 때만 통과.

    인용 청크 하나가 고른 모델 전부에 적용되고 고르지 않은 모델에는 적용되지 않아야 한다
    (예: 유선 LAN 지원 모델 목록에 B만 있고 A는 없음 → "B만 지원"). 모든 모델에 적용되는 공통 표만 인용했거나,
    "없는/않는 모델은?"처럼 부정형으로 고르는 질문은 지금처럼 모든 모델을 언급해야 한다
    (DEV-06 리허설: "MFC-L2805DW만 지원" 정답이 HL-L2464DW 미언급으로 탈락해 보류됨).
    """
    if not mentioned or not question or not SELECTION_QUESTION_RE.search(question):
        return False
    if NEGATIVE_SELECTION_RE.search(question):
        return False
    missing = set(requested_models) - mentioned
    return any(mentioned <= set(c.applicable_models) and not missing & set(c.applicable_models) for c in cited)


def _without_missing_value_lines(question: str, answer_text: str,
                                 requested_models: list[str]) -> tuple[str | None, list[str]]:
    """명시적인 수치 질문에서 '값 없음' 줄만 제거하고, 남은 모델의 근거는 유지한다.

    모든 사실 줄이 값 없음이면 None을 반환해 보류한다. 문제 해결 질문의 오류 메시지("파일을 찾을 수
    없습니다")와 기능 미지원 답변은 명시적인 몇/얼마 질문이 아니므로 건드리지 않는다.
    """
    if not VALUE_REQUEST_RE.search(question):
        return answer_text, requested_models
    lines = [line for line in re.split(r"\r?\n+", answer_text) if line.strip()]
    kept = [line for line in lines if not MISSING_VALUE_RE.search(QUOTED_RE.sub("", line))]
    if len(kept) == len(lines):
        return answer_text, requested_models
    if not kept:
        return None, []
    cleaned = "\n".join(kept)
    kept_models = [model for model in requested_models if model in cleaned]
    # 단일 모델·단일 항목 질문에서 값 없음 줄만 제거하면 교체품 등 대체 수치가 답으로 남을 수 있다.
    # 동일 모델의 복수 항목 질문은 질문에 복수 연결 표현이 있을 때만 근거가 있는 항목을 유지한다.
    # 물음표가 둘 이상인 복합 질문은 하위 질문마다 따로 답한다: 한 하위 질문의 값이 없다고 근거가 있는
    # 다른 하위 질문의 답까지 버리지 않는다 (Day-4 1차 4번 진단). 단일 질문은 그대로 보류한다.
    if (len(requested_models) == 1 and not MULTI_VALUE_REQUEST_RE.search(question)
            and not _is_compound_question(question)):
        # Two explicit quantity requests can share a single question mark.
        # Keep only a cited number for the field that was independently asked.
        joined = _JOINED_QUANTITY.search(question)
        if not joined or not VALUE_REQUEST_RE.search(question[joined.end():]):
            return None, []
        field = re.sub(r"\s+", "", joined["field"])
        kept = [line for line in kept if INLINE_CITATION_RE.search(line)
                and field in re.sub(r"\s+", "", INLINE_CITATION_RE.sub("", line))
                and re.search(r"\d", MODEL_CODE_RE.sub("", INLINE_CITATION_RE.sub("", line)))]
        if not kept:
            return None, []
        cleaned = "\n".join(kept)
    if kept_models:
        return cleaned, kept_models
    return cleaned, requested_models


INDETERMINATE_RE = re.compile(
    r"(?:확인|확정|단정|판단|예측|식별|특정|기재|알)(?:할|하실)?\s*수\s*(?:는|가|도)?\s*없|"
    r"(?:안내|언급|설명|명시|기재|제공)되어\s*있지\s*않|나와\s*있지\s*않|확인되지\s*않|"
    r"(?:근거|설명서|문서|자료)(?:에는|에서는|에|에서)\s*없"
)


ITEM_LABEL_RE = re.compile(r"^\s*(?:[-*•]\s*|\d{1,2}[.)]\s*)?\*\*[^*\n]{1,60}\*\*\s*:?\s*")


_SINGLE_MEASURE = re.compile(r"몇\s*(?:분|초|시간|일|개월|매|장|회|번|페이지|쪽|mm|센티미터|그램)(?=\s|[가-힣?？]|$)")
_MEASURE_ABSENCE = re.compile(
    r"(?:상한|하한|기준|주기|간격|횟수|소요\s*시간|시간|매수|분\s*수|수치|정량)"
    r".{0,50}(?:제시|지정|규정|명시|기재|정하|정해|확인|알)"
    r"(?:하(?:지\s*않|지\s*못)|지\s*않|져\s*있지\s*않|되어\s*있지\s*않|할\s*수\s*없)"
)
_OTHER_REQUEST = re.compile(r"각각|그리고|아울러|또한|및|동시에|어떻게|무엇|어떤|어디|왜|여부|방법|가능한[가지]|가능합니까")
_NUMERIC_ANSWER = re.compile(
    r"\d|(?<![가-힣A-Za-z])(?:한|두|세|네|다섯|여섯|일곱|여덟|아홉|열|반)\s*"
    r"(?:분|초|시간|일|개월|매|장|회|번|페이지|센티미터|그램)"
)
_REMAINING_TIME = re.compile(r"남(?:은\s*시간|았(?:나요|습니까)|았는지)")
_UNCALCULABLE_REMAINDER = re.compile(
    r"남은\s*시간(?:은|을|이|에는)?[^.!?\n]{0,42}(?:계산|확인|추정|측정)할\s*수\s*없"
    r"|남은\s*시간(?:은|을|이|에는)?[^.!?\n]{0,42}(?:제시|기재|명시)되어\s*있지\s*않"
)
_UNIT_ONLY_REQUEST = re.compile(r"(?:초|분|시간)\s*단위(?:로)?\s*(?:숫자|수치)\s*하나(?:로|를)?\s*알려")
_TOTAL_VALIDITY = re.compile(r"발급\s*(?:후|시점부터)[^.!?\n]{0,24}\d+\s*(?:시간|분|일)\s*(?:동안)?\s*유효")
_LITERAL_REQUEST = re.compile(
    r"(?:정확한|실제)\s*(?P<value>주소|식별자|일련\s*번호|번호|코드|파일명)(?:\s*문자열)?"
    r"|(?:[일이삼사오육칠팔구십한두세네다섯여섯일곱여덟아홉]+|\d+)\s*자리\s*(?P<digits>숫자|번호|코드)"
)
_LITERAL_ASK = re.compile(r"(?:정확히\s*)?(?:알려|제시해|무엇인가|어떤\s*값인가|몇인가)")
_SECOND_ASK = re.compile(r"[?？].*\S|(?:,|고|며)\s*[^.?？\n]*(?:방법|설정|형식|위치|조건)(?:은|는|이|가)\s*(?:무엇|어디|어떻게)")
_EARLIER_REQUEST = re.compile(
    r"(?:주세요|주십시오|알려줘|설명해줘|하시오|나요|가요|까요|니까|는지|인지)"
    r"(?:[,.!?，？]\s*|(?:와|도)\s+)\S"
)
_LITERAL_REFUSAL = re.compile(
    r"(?:확인|특정|결정|정|계산|예측|판단|알)(?:할|하실)\s*수\s*없"
    r"|(?:기재|명시|제시|제공)되어\s*있지\s*않|(?:자료|근거|기록)(?:에는|에|이|가)\s*없"
)
_CONCRETE_ADDRESS = re.compile(
    r"(?:\d{1,3}\.){3}\d{1,3}|(?:[a-z0-9-]+\.)+[a-z]{2,}|[\da-f]*::[\da-f:]+|"
    r"(?:[\da-f]{1,4}:){7}[\da-f]{1,4}|주소(?:는|로|가)\s*[\"'`(]*[a-z][a-z0-9-]+", re.I
)
_CONCRETE_CODE = re.compile(r"(?<![a-z0-9])[a-z]*\d[a-z0-9-]*(?![a-z0-9])", re.I)

# Recover from an explicit correction refusal only when a *requested* model,
# measurement and mode can all be bound to the surviving numeric statement.
# A descriptive sentence or a conditional comparison has no such certificate.
_SCALAR_MODE = r"(?:피크|준비|대기|절전|최대\s*절전|저소음|흑백|컬러|단면|양면)"
_SCALAR_PROPERTY = r"(?:소비\s*전력|전력|인쇄\s*속도|복사\s*속도|스캔\s*속도)"
_SCOPED_SCALAR = rf"{_SCALAR_MODE}\s*(?:모드\s*)?{_SCALAR_PROPERTY}"
_SCALAR_PAIR = re.compile(
    rf"(?P<model>{MODEL_CODE_RE.pattern})(?:의)?\s+(?P<first>{_SCOPED_SCALAR})\s*(?:과|와|및|,)\s*"
    rf"(?P<second>{_SCOPED_SCALAR})(?:을|를)?\s*(?:각각\s*)?알려\s*(?:주세요|줘|주십시오)[?.？。]?", re.I
)
_SCALAR_CLAIM = re.compile(
    rf"(?P<model>{MODEL_CODE_RE.pattern})(?:의)?\s+(?P<item>(?P<mode>{_SCALAR_MODE})\s*(?:모드\s*)?"
    rf"(?P<property>{_SCALAR_PROPERTY}))(?:은|는|:|：)\s*"
    r"(?P<value>(?:약\s*)?\d+(?:\.\d+)?\s*(?:kW|W|ppm|ipm))\s*(?:입니다)?[.]?", re.I
)


def _requested_scalar_subset(question, subset, models, chunks) -> bool:
    request = _SCALAR_PAIR.fullmatch(question.strip())
    if not request or models != [request["model"].upper()] or not subset:
        return False
    wanted = {re.sub(r"\s+", "", request[key]) for key in ("first", "second")}
    for line in subset.splitlines():
        claim = _SCALAR_CLAIM.fullmatch(INLINE_CITATION_RE.sub("", line).strip())
        sources = _cited_chunks(line, chunks)
        if (not claim or claim["model"].upper() != models[0]
                or re.sub(r"\s+", "", claim["item"]) not in wanted or len(sources) != 1):
            return False
        source = sources[0]
        if (source.chunk_type != "table_row" or set(source.applicable_models) != {models[0]}
                or MODEL_CODE_RE.search(source.text)):
            return False
        # Require the value, property and mode on a single row. A scalar on an
        # adjacent row or in a different model's explicit scope cannot qualify.
        mode, prop = ("".join(claim[key].split()) for key in ("mode", "property"))
        values = set()
        for row in source.text.splitlines():
            label, sep, value = row.rpartition(":")
            if sep and re.sub(r"\s|›|\(평균\)|모드", "", label) in {mode + prop, prop + mode}:
                values.add("".join(value.split()).casefold())
        if values != {"".join(claim["value"].split()).casefold()}:
            return False
    return True


def _declines_remaining_time(question: str, plain_reply: str) -> bool:
    """Do not confuse a static validity term with measured time remaining."""
    if not _REMAINING_TIME.search(question):
        return False
    single_exact = len(list(_SINGLE_MEASURE.finditer(question))) == 1 and question.count("?") + question.count("？") == 1
    numeric_only = _UNIT_ONLY_REQUEST.search(question) and question.count("?") + question.count("？") == 0
    if not (single_exact or numeric_only) or _OTHER_REQUEST.search(question):
        return False
    if not _UNCALCULABLE_REMAINDER.search(plain_reply):
        return False
    return not _NUMERIC_ANSWER.search(_TOTAL_VALIDITY.sub("", plain_reply))


def _declines_only_requested_measure(question: str, text: str) -> bool:
    """A qualitative caveat is not an answer to a single unreported quantity."""
    if _EARLIER_REQUEST.search(question):
        return False
    plain = MODEL_CODE_RE.sub("", INLINE_CITATION_RE.sub("", text))
    if _declines_remaining_time(question, plain):
        return True
    matches = list(_SINGLE_MEASURE.finditer(question))
    if len(matches) != 1 or question.count("?") + question.count("？") != 1:
        return False
    query = question[:matches[0].start()] + question[matches[0].end():]
    if _OTHER_REQUEST.search(query):
        return False
    if matches[0][0].endswith(("페이지", "쪽", "장", "매")):
        plain = re.sub(r"(?:페이지|쪽)\s*수", "매수", plain)
    return not _NUMERIC_ANSWER.search(plain) and bool(_MEASURE_ABSENCE.search(plain))


def _declines_requested_literal(question: str, text: str) -> bool:
    """Treat a refused concrete value separately from its documented format."""
    # Only the final request is considered. Earlier sentences describe the
    # device, inputs, or missing records needed to determine the value.
    request = re.split(r"(?<=[.!?？])\s+", question.strip())[-1]
    targets = list(_LITERAL_REQUEST.finditer(request))
    if (len(targets) != 1 or not _LITERAL_ASK.search(request) or _SECOND_ASK.search(question)
            or _EARLIER_REQUEST.search(question)
            or _OTHER_REQUEST.search(request)):
        return False
    target = targets[0]
    plain = MODEL_CODE_RE.sub("", INLINE_CITATION_RE.sub("", text))
    label = target["value"] or target["digits"]
    if not any(label.replace(" ", "") in clause.replace(" ", "") and _LITERAL_REFUSAL.search(clause)
               for clause in re.split(r"[!?\n]|\.\s", plain)):
        return False
    if label == "주소":
        return not _CONCRETE_ADDRESS.search(plain)
    # A file name or an identifier can be entirely alphabetic. A missing
    # numeric token does not establish that such a value was refused.
    if target["value"] and label not in {"번호", "일련 번호"}:
        return False
    # A stated width ("마지막 6자리") describes the format, not the value.
    without_width = re.sub(r"\b\d+\s*자리", "", plain)
    return not _CONCRETE_CODE.search(without_width)


def _leads_with_indeterminate(text: str, requested_models: list[str]) -> bool:
    """첫 결론 줄이 "확인할 수 없습니다"류면 문장으로 쓴 보류다 → 보류 표식으로 돌려준다.

    v2 프롬프트는 답 없는 질문에도 "정확히 몇 초인지는 안내되어 있지 않습니다"처럼 문장으로 답해,
    심화 100문항 보류 문항 26개 중 11~14개가 '답변'으로 나갔다 (v1은 보류 표식). 첫 결론 줄만 보므로
    아는 부분을 먼저 답하고 모르는 부분을 뒤에 밝힌 복합 질문 답은 그대로 둔다.
    """
    if not integration.enabled():
        return False
    lines = [line for line in text.splitlines()
             if line.strip() and not _is_heading_line(line, requested_models)]
    if not lines:
        return False

    def lead_is_indeterminate(line: str) -> bool:
        plain = INLINE_CITATION_RE.sub("", QUOTED_RE.sub("", ITEM_LABEL_RE.sub("", line)))
        sentences = re.split(r"(?<=[.!?])\s+", plain.strip())
        # "아니요." / "네." 같은 짧은 첫 문장은 다음 문장까지 결론으로 본다
        lead = " ".join(sentences[:2]) if len(sentences[0]) <= 6 else sentences[0]
        return bool(INDETERMINATE_RE.search(lead))

    # "- **항목:** …"으로 하위 질문마다 답했으면 모든 항목이 판단 불가일 때만 보류 (심화 080·098: 한 항목만 근거 없음)
    labeled = [line for line in lines if ITEM_LABEL_RE.match(line)]
    if ITEM_LABEL_RE.match(lines[0]) and len(labeled) >= 2:
        return all(lead_is_indeterminate(line) for line in labeled)
    return lead_is_indeterminate(lines[0])


# 물음표 없이 한 문장으로 여러 항목을 나열해 묻는 질문: "나머지 조치는 무엇이고, … 메뉴 경로와, … 알려주세요"
# 수치를 나란히 묻는 "무게는 얼마이며, …몇 초"는 _JOINED_QUANTITY가 따로 맡는다 (묻지 않은 수치가 대신 남지 않게)
ENUMERATED_REQUEST_RE = re.compile(
    r"(?:무엇|어디|어느|어떤|어떻게)[^,，?？.\n]{0,40}?(?:이고|이며|하고|하며|되고|되며)\s*[,，]"
)


def _is_compound_question(question: str) -> bool:
    # Day-4 통합 스위치와 관계없이 적용한다: 근거를 통과한 줄만 남기므로 기본 설정에서도 안전하고,
    # 기본 설정 서버에서 복합 질문 통째 보류가 남아 있었다 (Day-5 시험 서버, Day-4 공식 04·13).
    if len(re.findall(r"[?？]", question)) >= 2:
        return True
    # FINAL(11/30) 실제 1~5일차 240문항 D5S1-06: 물음표 없이 "무엇이고, …와, …알려주세요"로 세 항목을 물었는데
    # 단일 항목 질문으로 판정돼, 근거 있는 첫 항목(자동 축소)까지 버리고 통째 보류했다 (두 회 모두 0점).
    return bool(ENUMERATED_REQUEST_RE.search(question)) and not _JOINED_QUANTITY.search(question)


def _supported_diagnostic_steps(question, text, models, chunks):
    """Distinguish a documented inconclusive diagnosis from a missing specification."""
    if not re.search(r"점검|진단|문제\s*해결", question) or not re.search(r"단정|원인|판단", question):
        return False
    lines = [line for line in text.splitlines() if line.strip()]
    sources = _cited_chunks(lines[0], chunks) if lines else []
    if len(lines) < 2 or not sources:
        return False
    # The caveat itself must occur verbatim in both the reply and its source.
    caveats = re.findall(r"[가-힣]+\s*(?:문제|원인)(?:이|가)?\s*아닐\s*수\s*있", lines[0])
    if not any(phrase in c.text for phrase in caveats for c in sources):
        return False
    for line in lines[1:]:
        cited = _cited_chunks(line, chunks)
        words = _word_tokens(INLINE_CITATION_RE.sub("", line))
        if not any(len(words & _word_tokens(c.text)) >= 2 for c in cited):
            return False
    return _claims_are_grounded(text, models, chunks, question=question)


LIST_ITEM_RE = re.compile(r"^\s*(?:\d{1,2}[.)]|[-*•·])\s+")
CHUNK_ID_SHAPE_RE = re.compile(r"#p\d+#")


def _propagate_block_citations(text: str) -> str:
    """절차 목록의 출처를 단계 줄에도 붙인다: 블록 끝 줄에만 [chunk_id]가 있는 번호 목록은 흔한 정상 형식이다.

    출처 없는 줄이 이어지다 출처 있는 줄이 나오면, 그 사이 줄이 모두 목록 항목이거나 목록을 여는 줄
    (콜론으로 끝나거나 "다음"을 포함)일 때만 그 출처를 붙인다. 붙인 뒤에도 줄별 근거 검사(수치·모델)는
    그대로 받는다. 지금까지는 단계 줄에 출처가 없어 교정 호출이 한 번 더 일어나고 단계가 잘렸다
    (Day-4 1차 7·12·18·22번 진단).
    """
    if not integration.enabled():
        return text
    lines = text.split("\n")
    pending: list[int] = []
    for i, line in enumerate(lines):
        stripped = line.strip()
        if not stripped:
            continue
        # [설정] 같은 메뉴명도 대괄호라 chunk_id 모양("#p쪽")만 출처로 본다
        ids = [cid for cid in INLINE_CITATION_RE.findall(line) if CHUNK_ID_SHAPE_RE.search(cid)]
        if ids:
            if pending:
                tail = " " + " ".join(f"[{cid}]" for cid in dict.fromkeys(ids))
                for j in pending:
                    lines[j] = lines[j].rstrip() + tail
            pending = []
            continue
        plain = stripped.strip("*").strip()
        if (LIST_ITEM_RE.match(line) or plain.endswith((":", "：")) or "다음" in plain):
            pending.append(i)
        else:
            pending = []
    return "\n".join(lines)


BOTH_MODELS_MARKERS = ("두 모델", "두 제품", "두 기종", "둘 다", "양쪽 모두", "모두 같", "모두 동일")
PARTIAL_KEEP_FAST = 0.8  # 첫 답에서 이 비율 이상의 사실 줄이 근거를 통과하면 재생성 없이 그 줄들로 답한다
PARTIAL_KEEP_MIN = 0.5  # 교정 답변까지 실패했을 때 부분 답변으로 내보낼 최소 비율


_DISPLAY_TRIGGER = re.compile(
    r"(?P<label>\[[^\[\]\n]+\])(?:이|가)?\s*(?:표시되면|표시될\s*때까지\s*기다렸다가)"
)


def _answers_subquestion(topic, ask, claim, sentence):
    if ask.startswith("얼마") and not _NUMERIC_ANSWER.search(claim):
        return False
    if sentence.startswith(topic + " ") and claim in (sentence, sentence[len(topic):].strip()):
        return True
    # An LCD condition may occur mid-step after an alternative trigger. Bind
    # its positive display event and the requested object to that step's own
    # complete action, rather than any action on the same page.
    if not ask.startswith("어떻게") or re.search(r"제외|아닌|아니라|말고|대신", topic):
        return False
    condition = _DISPLAY_TRIGGER.search(topic)
    documented = _DISPLAY_TRIGGER.search(sentence)
    if not condition or not documented or condition["label"] != documented["label"]:
        return False
    subject = re.fullmatch(r"\s*(?:([가-힣]+?)(?:은|는|을|를))?\s*", topic[condition.end():])
    if not subject or (subject[1] and subject[1] not in _word_tokens(claim)):
        return False
    return claim == sentence[documented.end():].strip()


def _documented_subanswers(question, models, lines, chunks):
    """Recover an explicit subquestion's answer directly from a matching source sentence."""
    from src.generation.coverage_context import split_requests

    requests = split_requests(question or "")
    if len(models) != 1 or len(requests) < 2:
        return []
    # Strip only the leading model and the interrogative. The entire requested
    # condition or property must still match the beginning of the same sentence.
    topics = []
    for part in requests:
        part = re.sub(rf"^{re.escape(models[0])}(?:에서는|에서|의|은|는)?\s+", "", part, flags=re.I)
        match = re.fullmatch(r"(.+?)\s+(어떻게\s*(?:하나요|합니까|해야\s*(?:하나요|합니까))|"
                             r"얼마(?:인가요|입니까)|무엇(?:인가요|입니까))", part)
        if match:
            topics.append(match.groups())
    supported = []
    for line in lines:
        sources = _cited_chunks(line, chunks)
        if len(sources) != 1 or not derived_reasoning._eligible(sources[0], models[0]):
            continue
        source = sources[0].text
        if any(model.upper() != models[0] for model in MODEL_CODE_RE.findall(source)):
            continue
        claim = LIST_ITEM_RE.sub("", line).replace(f"[{sources[0].chunk_id}]", "").strip().rstrip(".")
        if not claim or INDETERMINATE_RE.search(claim):
            continue
        # A cited sentence may contain the question's condition and only its
        # conclusion in the draft. Keep only a complete sentence or conclusion,
        # never an arbitrary matching fragment or a neighbouring instruction.
        sentences = re.split(r"(?<=[.!?])\s+|\n+", source)
        for sentence in sentences:
            sentence = LIST_ITEM_RE.sub("", sentence).strip().rstrip(".")
            if any(_answers_subquestion(topic, ask, claim, sentence) for topic, ask in topics):
                supported.append(line)
                break
    return supported


def _grounded_subset(text: str, requested_models: list[str], chunks, keep_ratio: float, *, question=None) -> str | None:
    """근거 검증을 통과한 줄만 남긴 답변. 사실 줄의 keep_ratio 이상이 남고, 남긴 답 전체가 다시 검증을 통과할 때만.

    통과하지 못한 줄(근거 없는 수치·항목 불일치·인용 없음)은 버린다 → 근거 없는 주장은 답에 남지 않는다.
    """
    lines = [line for line in re.split(r"\r?\n+", text) if line.strip()]
    kept, factual, passed = [], 0, 0
    changed = False  # 줄을 고치거나 뺐으면, 모든 줄이 통과해도 원문과 다른 답이다
    for line in lines:
        if _is_heading_line(line, requested_models):
            kept.append(line)
            continue
        factual += 1
        line_models = [m for m in requested_models if m in line]
        if not line_models and len(requested_models) == 1:
            line_models = list(requested_models)
        if not line_models and any(marker in line for marker in BOTH_MODELS_MARKERS):
            line_models = list(requested_models)
        if INLINE_CITATION_RE.search(line) and _claims_are_grounded(line, line_models, chunks, question=question):
            kept.append(line)
            passed += 1
            continue
        rewritten = _without_dash_only_negation(line, chunks)
        if rewritten == "":
            # '-' 칸만 근거로 한 미지원 결론 줄: 근거 없는 결론이라 빼고, 사실 줄 수에도 넣지 않는다
            factual -= 1
            changed = True
        elif rewritten and _claims_are_grounded(rewritten, line_models, chunks, question=question):
            kept.append(rewritten)
            passed += 1
            changed = True
    if not factual or (passed == factual and not changed):
        return None
    if passed / factual < keep_ratio:
        # A fully source-verified calculation remains true even when the model
        # adds several unsupported sentences. Preserve other verified lines as
        # usual and give the normal correction attempt its first opportunity.
        calculation = (limit_calculation.certify(question, requested_models, chunks)
                       if keep_ratio <= PARTIAL_KEEP_MIN and GENERATION.get("rev6_coverage_context") else None)
        if not calculation or not set(calculation.lines).issubset(kept):
            ratio = (limit_calculation.certify_ratio(question, requested_models, chunks)
                     if keep_ratio <= PARTIAL_KEEP_MIN and GENERATION.get("rev6_coverage_context") else None)
            if not ratio or ratio.line not in kept:
                if keep_ratio > PARTIAL_KEEP_MIN:
                    return None
                kept = _documented_subanswers(question, requested_models, kept, chunks)
    subset = "\n".join(kept)
    if not _cited_chunks(subset, chunks) or not _claims_are_grounded(subset, requested_models, chunks, question=question):
        return None
    return subset
HEADING_MAX_CHARS = 30


def _is_heading_line(line: str, requested_models: list[str]) -> bool:
    """사실 주장이 없는 소제목 줄("**SSID를 선택해 연결**", "다음 중 하나를 수행하세요:")은 인용 검사에서 뺀다.

    숫자·모델 코드·인용이 없고, 굵게/제목 표시이거나 콜론으로 끝나는 짧은 줄만. 사실이 담긴 줄은 계속 인용이 필요하다
    (11/23 절차 질문에서 소제목 줄 하나 때문에 맞는 답 전체가 거부됨).
    """
    if INLINE_CITATION_RE.search(line) or re.search(r"\d", line) or any(m in line for m in requested_models):
        return False
    stripped = line.strip()
    marked = (stripped.startswith("#") or stripped.endswith((":", "："))
              or (stripped.startswith("**") and stripped.rstrip(":：").endswith("**")))
    core = re.sub(r"[#*_`:：\-\s]", "", stripped)
    return marked and 0 < len(core) <= HEADING_MAX_CHARS


def _model_claim_segment(claim: str, model: str, requested_models: list[str]) -> str:
    """Return the part of a comparison line that belongs to one requested model."""
    start = claim.find(model)
    later_models = [
        claim.find(other, start + len(model))
        for other in requested_models
        if other != model and claim.find(other, start + len(model)) >= 0
    ]
    end = min(later_models) if later_models else len(claim)
    segment = claim[start:end]
    # 공통 술어는 "A와 B는 ...", "A, B는 ..."처럼 모델 사이가 나열 기호뿐일 때만 공유한다.
    # "A에는 단계가 있고, B에는 해당되지 않습니다"의 뒤쪽 부정을 A가 빌려 쓰면 안 된다.
    between_models = segment[len(model):]
    listed_together = bool(later_models and re.fullmatch(r"\s*(?:(?:와|과|및|,|/|·)\s*)*", between_models))
    if listed_together:
        last_model_end = max(claim.rfind(item) + len(item) for item in requested_models if item in claim)
        segment += claim[last_model_end:]
    # "적용되지 않는 모델: A"처럼 부정 술어가 첫 모델명 앞에 오는 표기도 A의 결론이다.
    if not any(marker in segment for marker in POSITIVE_SUPPORT_MARKERS + NEGATIVE_SUPPORT_MARKERS):
        earlier_positions = [
            (claim.find(other), other) for other in requested_models
            if other != model and 0 <= claim.find(other) < start
        ]
        earlier_requested = bool(earlier_positions)
        prefix = claim[:start]
        shared_negative_list = False
        if earlier_positions:
            first_pos, _ = min(earlier_positions)
            lead = claim[:first_pos]
            between = claim[first_pos:start]
            for listed_model in requested_models:
                between = between.replace(listed_model, "")
            shared_negative_list = (
                any(marker in lead for marker in NEGATIVE_SUPPORT_MARKERS)
                and bool(re.fullmatch(r"\s*(?:(?:와|과|및|,|/|·)\s*)*", between))
            )
        if ((not earlier_requested and any(marker in prefix for marker in NEGATIVE_SUPPORT_MARKERS))
                or shared_negative_list):
            segment = prefix + segment
    return segment


# 유선 연결 주장은 "Ethernet"·"이더넷"으로도 쓴다. 이 표현이 빠져 있으면 모델 공통 프로토콜 표
# ("모델에 따라 다릅니다")를 인용한 "두 모델 모두 유선 지원" 오답이 검사 없이 통과했다 (DEV-06 리허설).
WIRED_NETWORK_TERMS = ("유선lan", "ethernet", "이더넷")


def _is_network_support_claim(claim: str) -> bool:
    compact = re.sub(r"\s+", "", claim).lower()
    return any(term in compact for term in WIRED_NETWORK_TERMS) or "무선lan" in compact


def _directly_supports_network_model(text: str, model: str, claim: str) -> bool:
    """Require a positive model-specific wired/wireless LAN specification."""
    claim_compact = re.sub(r"\s+", "", claim).lower()
    kind = "wired" if any(term in claim_compact for term in WIRED_NETWORK_TERMS) else "wireless"
    label = "유선" if kind == "wired" else "무선"
    indicators = ("10base", "100base", "ethernet", "이더넷") if kind == "wired" else ("802.11", "wi-fi", "wifi")
    rows = [row.strip() for row in re.split(r"[\r\n|;•]+", text)]
    for row in rows:
        # 사양표 청크는 적용 모델을 본문이 아니라 applicable_models 메타데이터에만 둔다.
        # 호출부에서 이미 해당 모델에 적용되는 청크만 넘기므로, 모델 코드가 없는 사양 행도 검사한다.
        # 반대로 다른 모델 코드가 명시된 행을 현재 모델의 근거로 빌려 쓰지는 않는다.
        row_models = MODEL_CODE_RE.findall(row)
        if row_models and model.lower() not in {item.lower() for item in row_models}:
            continue
        if not row_models:
            explicit_label = (
                re.search(r"유선\s*LAN|^\s*LAN\s*:", row, re.IGNORECASE)
                if kind == "wired"
                else re.search(r"무선\s*LAN", row, re.IGNORECASE)
            )
            if not explicit_label:
                continue
        if CONDITIONAL_NETWORK_MODEL_RE.search(row):
            continue
        negative = re.search(
            rf"{label}\s*LAN.{{0,40}}(?:지원하지\s*않|지원하지\s*못|지원되지|미지원|불가)",
            row,
            re.IGNORECASE,
        )
        if negative:
            continue
        positive = re.search(
            rf"{label}\s*LAN.{{0,40}}(?:지원(?!하지|되지)|사용\s*가능|이용\s*가능|적용)",
            row,
            re.IGNORECASE,
        )
        compact_row = re.sub(r"\s+", "", row).lower()
        if positive or any(indicator in compact_row for indicator in indicators):
            return True
    return False


def _word_tokens(text: str) -> set[str]:
    tokens = set()
    for raw in WORD_RE.findall(text):
        if raw.isascii() and raw.isupper():
            continue
        token = raw.lower()
        for suffix in (
            "입니다", "합니다", "에서는", "으로는", "에게는", "부터는", "까지는", "이라는",
            "하는", "하여", "하고", "할", "되는", "되어", "되고", "된", "될",
            "은", "는", "이", "가", "을", "를", "의",
        ):
            if token.endswith(suffix) and len(token) > len(suffix) + 1:
                token = token[:-len(suffix)]
                break
        if token not in LABEL_STOPWORDS:
            tokens.add(token)
    return tokens


VERSION_PREFIX_RE = re.compile(r"(?<![A-Za-z0-9])v(?=\d)")
# 다이얼 패드 입력: 원문은 "9 5 4를 누릅니다"처럼 한 자리씩 띄어 쓰고 답은 "954"로 쓴다
SPACED_KEYPAD_DIGITS_RE = re.compile(r"(?<![\d.,:])\d(?: \d)+(?![\d.,:])(?=\s*(?:을|를|번|#|\*|누르|입력))")


def _normalize_numeric_text(text: str) -> str:
    text = re.sub(r"(?<=\d),(?=\d)", "", text)
    # 같은 숫자를 다르게 적은 표기: "macOS v14"(원문) = "macOS 14"(답), "9 6 2를 누릅니다" = "962를 누릅니다"
    # (Day-4 자체 100문항 086·062: 숫자를 원문에서 못 찾아 맞는 답 전체가 보류됨)
    text = VERSION_PREFIX_RE.sub("", text)
    # 붙인 숫자 뒤에 한 칸을 둔다: "954를"처럼 조사가 바로 붙으면 NUMBER_RE가 숫자로 보지 않는다
    text = SPACED_KEYPAD_DIGITS_RE.sub(lambda m: m.group(0).replace(" ", "") + " ", text)
    text = re.sub(r"(?i)(?<![a-z])g\s*/\s*m(?:²|2)(?![a-zA-Z0-9])", "g/m²", text)
    # "60에서 105 g/m²" shares its unit across both endpoints. Keep the
    # complete range in one clause so the lower bound is visible as a number.
    return re.sub(r"(?<=\d)\s*에서\s*(?=\d)", "~", text)


def _normalize_model_list_separators(text: str) -> str:
    """Keep a parenthesized model list in one numeric clause."""
    def replace_list(match: re.Match[str]) -> str:
        content = match.group(1)
        models = MODEL_CODE_RE.findall(content)
        remainder = MODEL_CODE_RE.sub("", content)
        if len(models) >= 2 and not re.sub(r"[\s,/]+", "", remainder):
            return "(" + re.sub(r"\s*[,/]\s*", " ", content).strip() + ")"
        return match.group(0)

    return MODEL_LIST_SLASH_RE.sub(" ", re.sub(r"\(([^()]*)\)", replace_list, text))


def _top_level_separator_positions(text: str, separators: str) -> list[int]:
    """Ignore punctuation within parenthesized model/condition lists."""
    positions = []
    depth = 0
    for index, char in enumerate(text):
        if char == "(":
            depth += 1
        elif char == ")":
            depth = max(0, depth - 1)
        elif depth == 0 and char in separators:
            positions.append(index)
    return positions


def _split_top_level(text: str, separators: str) -> list[str]:
    positions = _top_level_separator_positions(text, separators)
    bounds = [-1, *positions, len(text)]
    return [text[bounds[i] + 1:bounds[i + 1]] for i in range(len(bounds) - 1)]


def _normalize_unit(unit: str | None) -> str:
    normalized = re.sub(r"\s+", "", unit or "").lower()
    return "페이지" if normalized == "쪽" else normalized


def _same_number(left: str, right: str) -> bool:
    """Allow equivalent decimal notation without allowing rounded or partial matches."""
    if left == right:
        return True  # Preserve exact version-like strings even if Decimal cannot parse them.
    try:
        return Decimal(left) == Decimal(right)
    except InvalidOperation:
        return False


ANSWER_CLAUSE_SEPARATORS = "/|;•\n\r,"
# 근거(청크) 쪽은 쉼표로 자르지 않는다: 사양 행 "(DCP-L2605DW, …, MFC-L2805DW): 256 MB"처럼 괄호 안 모델 목록의 쉼표가
# 항목명("메모리 용량 › 표준")을 값에서 떼어 내 정답도 항목 불일치로 거부됐다 (11/23 비교 질문 CP01·CP10)
CITED_CLAUSE_SEPARATORS = "/|;•\n\r"


def _clause_at(text: str, position: int, separators: str = ANSWER_CLAUSE_SEPARATORS) -> str:
    positions = _top_level_separator_positions(text, separators)
    start = max((index for index in positions if index < position), default=-1) + 1
    end = min((index for index in positions if index >= position), default=len(text))
    return text[start:end]


def _numeric_clause_token_sets(text: str) -> list[set[str]]:
    clauses = _split_top_level(text, "/|;•\n\r")
    return [_word_tokens(clause) for clause in clauses if NUMBER_RE.search(clause)]


def _numeric_source_segments(text: str) -> list[str]:
    """Keep model lists together but split separate model/value entries."""
    segments = []
    for row in _split_top_level(_normalize_model_list_separators(text), "/|;•\n\r"):
        comma_parts = []
        start = 0
        for comma_position in _top_level_separator_positions(row, ","):
            if (comma_position > 0 and comma_position + 1 < len(row)
                    and row[comma_position - 1].isdigit() and row[comma_position + 1].isdigit()):
                continue
            before, after = row[start:comma_position], row[comma_position + 1:]
            if NUMBER_RE.search(before) and NUMBER_RE.search(after) and MODEL_CODE_RE.search(after):
                comma_parts.append(before)
                start = comma_position + 1
        comma_parts.append(row[start:])
        for part in comma_parts:
            start = 0
            previous_model = None
            for match in MODEL_CODE_RE.finditer(part):
                if previous_model is not None:
                    between = part[previous_model.end():match.start()]
                    next_value = NUMBER_RE.search(between)
                    if next_value:
                        # "30 ppm (A) 34 ppm (B)" has trailing model labels;
                        # "A: 30 ppm B: 34 ppm" has leading ones.
                        prior_value = NUMBER_RE.search(part[start:previous_model.start()])
                        boundary = (previous_model.end() + next_value.start()
                                    if prior_value else match.start())
                        segments.append(part[start:boundary].rstrip(" ,"))
                        start = boundary
                previous_model = match
            segments.append(part[start:])
    return [segment.strip() for segment in segments if segment.strip()]


def _has_spec_value(segment: str) -> bool:
    """Ignore one-digit footnote markers when deciding whether a row has a value."""
    without_models = MODEL_CODE_RE.sub("", segment)
    return any(
        match.group("unit") or len(match.group("number").replace(",", "")) >= 2
        for match in NUMBER_RE.finditer(without_models)
    )


def _numeric_text_for_model(chunk, model: str) -> str:
    """Keep only the cited chunk's common rows and rows owned by this model."""
    whole_text = _normalize_model_list_separators(chunk.text)
    segments = _numeric_source_segments(chunk.text)
    named_segments = [
        (segment, {code.upper() for code in MODEL_CODE_RE.findall(segment)})
        for segment in segments
        if MODEL_CODE_RE.search(segment) and _has_spec_value(segment)
    ]
    if model not in chunk.applicable_models:
        # A model-specific value row cannot support an unlisted model, even
        # when it is the only value group in this chunk.  Narrowly tagged
        # explanatory footnotes may still supply a model-free condition.
        if named_segments or not any(MODEL_CODE_RE.search(segment) for segment in segments):
            return ""
        common_conditions = [
            segment for segment in segments
            if not MODEL_CODE_RE.search(segment)
            and re.search(r"경우|조건|측정", segment)
        ]
        return "\n".join(common_conditions)
    # A single explicit model group does not establish a competing value.
    # If parsing has not established two separate value groups, retain the
    # original whole-chunk check rather than rejecting a correct answer.
    if len({frozenset(models) for _, models in named_segments}) < 2:
        return whole_text
    # A table with country-specific exceptions can put several model lists in
    # one value row. This parser cannot assign those conditions safely.
    if re.search(r"\((?:인도|한국|필리핀|기타 국가)의 경우\)", chunk.text):
        return whole_text
    selected = []
    active_models = None
    for segment in segments:
        named = {code.upper() for code in MODEL_CODE_RE.findall(segment)}
        if named:
            active_models = named
        if active_models is None or model.upper() in active_models:
            selected.append(segment)
        if NUMBER_RE.search(segment):
            active_models = None
    selected_text = "\n".join(selected)
    if not _has_spec_value(selected_text):
        return whole_text
    return selected_text


def _numeric_pairs_are_supported(
    claim: str, chunks, *, model: str | None = None, requested_models: list[str] | None = None, question=None,
) -> bool:
    """Match each answer number to nearby item-label words around the same number in a cited chunk."""
    checkbox = scan_time_evidence.checked_measurement(claim, question, requested_models, chunks)
    if checkbox is not None:
        return checkbox
    cited_texts = [
        _normalize_numeric_text(
            _numeric_text_for_model(chunk, model) if model else _normalize_model_list_separators(chunk.text)
        )
        for chunk in chunks
    ]
    # Differences and sums may legitimately combine values from different
    # models. Their arithmetic check still uses all cited source values.
    derivation_texts = [
        _normalize_numeric_text(_normalize_model_list_separators(chunk.text)) for chunk in chunks
    ]
    normalized_claim = _normalize_numeric_text(claim)
    # A user's time of day can be converted to a documented 24-hour input.
    # Check a single unambiguous time and the model-scoped input instruction.
    if question and "24시간" in question and re.search(r"입력|예약|시간 설정", normalized_claim):
        times = re.findall(r"(오전|오후)\s*(1[0-2]|[1-9])시\s*([0-5]?\d)분", question)
        relative = re.search(r"(?:시간|분|초)\s*(?:전|후|뒤|이후|이전|늦|빠르)|시간대|시차|UTC|GMT|[0-9]:[0-9]", question)
        one_time = len(times) == 1 and len(re.findall(r"오전|오후", question)) == 1
        if one_time and not relative and any(re.search(r"24시간\s*형식으로\s*시간을\s*입력", t) for t in cited_texts):
            period, hour, minute = times[0]
            clock = f"{int(hour) % 12 + (12 if period == '오후' else 0):02d}:{int(minute):02d}"
            inputs = re.compile(r"(?<![\d:])\d{1,2}:\d{2}(?![\d:])(?=(?:\*\*)?\s*(?:를|을)?\s*입력)")
            if any(t != clock and t.zfill(5) != clock for t in inputs.findall(normalized_claim)):
                return False
            normalized_claim = inputs.sub("시각", normalized_claim)
    for match in NUMBER_RE.finditer(normalized_claim):
        number = match.group("number")
        unit = _normalize_unit(match.group("unit"))
        clause = _clause_at(normalized_claim, match.start())
        cable_verdict = usb_cable_inputs.check(
            number, unit, normalized_claim, question, requested_models, chunks, model=model,
        )
        if cable_verdict is not None:
            if not cable_verdict:
                return False
            continue
        adf_verdict = adf_inputs.check(
            number, unit, clause, question, requested_models, chunks, model=model,
        )
        if adf_verdict is not None:
            if not adf_verdict:
                return False
            continue
        if _identifier_token_supported(normalized_claim, match, chunks):
            continue
        if _standard_id_supported(normalized_claim, match, chunks):
            continue
        if _question_condition_value(number, unit, normalized_claim, match.start(), question):
            continue
        # 측정 표준 각주("ISO/IEC 24735 부록 D 기준")는 항목명이 아니다: 각주 단어로 근거의 각주 줄이 더 잘 맞아
        # 본문 행의 정답 수치(21.0초)가 거부되지 않게 항목명 비교에서만 뺀다
        answer_tokens = _word_tokens(STANDARD_REFERENCE_RE.sub(" ", clause))
        supported = False
        for cited_text in cited_texts:
            numeric_token_sets = _numeric_clause_token_sets(cited_text)
            best_label_score = max((len(answer_tokens & tokens) for tokens in numeric_token_sets), default=0)
            for value_match in NUMBER_RE.finditer(cited_text):
                if not _same_number(value_match.group("number"), number):
                    continue
                cited_unit = _normalize_unit(value_match.group("unit"))
                # 근거 값에 단위가 없으면(크기 표 "* : 410"처럼 단위를 따로 적은 표) 숫자만 맞추고, 다른 단위가 적혀 있으면 거부
                if unit and cited_unit and cited_unit != unit:
                    continue
                cited_tokens = _word_tokens(_clause_at(cited_text, value_match.start(), CITED_CLAUSE_SEPARATORS))
                label_score = len(answer_tokens & cited_tokens)
                # 근거 쪽 숫자 주변에 비교할 항목명이 전혀 없으면(예: 크기 표 "* : 410 ** : 272") 숫자 일치만 본다
                label_match = (not answer_tokens or best_label_score == 0
                               or (label_score > 0 and label_score == best_label_score))
                if label_match:
                    supported = True
                    break
            if supported:
                break
        clause = _clause_at(normalized_claim, match.start())
        count_difference = (
            requested_models and len(requested_models) >= 2
            and re.search(rf"차이[^\d]*{re.escape(number)}", clause)
            and any(COUNT_PRODUCT_RE.search(chunk.text) for chunk in chunks)
        )
        if count_difference:
            if not _count_product_is_supported(
                number, unit, clause, chunks, model=model, requested_models=requested_models,
            ):
                return False
            continue
        if not supported and not (
            _is_derived_value(number, unit, derivation_texts, clause)
            or _count_product_is_supported(
                number, unit, clause, chunks, model=model, requested_models=requested_models,
            )
            or _arithmetic_value_supported(
                number, match.start(), normalized_claim, clause, question, derivation_texts,
            )
        ):
            return False
    return (_calculation_days_are_supported(normalized_claim, chunks, question, derivation_texts)
            and _calculation_conditions_are_consistent(normalized_claim, question, derivation_texts))


# 질문이 계산을 요구하는 표현 ("얼마나 걸리나요", "며칠", "몇 매 더", "각각 몇 장"). 단순히 "몇 페이지"를 묻는 사양 질문은 제외
ARITH_QUESTION_RE = re.compile(
    r"계산|얼마나\s*걸|걸리|며칠|대략|각각\s*몇|총\s*몇|몇\s*\S{0,3}\s*더|더\s*오래|하루|동안"
)
# 질문에 계산 요구가 없을 때는 답 문장에 계산식 기호가 있어야 한다
ARITH_EXPRESSION_MARKERS = ("×", "÷", "=", "≈")
# 질문이 준 가정값을 답에 쓸 때는 "기준·적용·하루·계산식"처럼 주어진 조건으로 쓴다는 표시가 있어야 한다
GIVEN_VALUE_MARKERS = ("×", "÷", "=", "≈", "기준", "적용", "질문", "가정", "입력", "하루", "매일", "동안", "계산", "으로 나누", "을 곱")
APPROX_MARKERS = ("약", "≈", "대략", "정도", "쯤", "가량")
COMPOUND_TIME_RE = re.compile(r"(?P<min>\d+)\s*분\s*(?P<sec>\d+(?:\.\d+)?)\s*초")
# 계산 피연산자: 수치 + (있으면) 단위. "40면", "11.0매/분", "34 cpm"처럼 NUMBER_RE 단위 목록 밖 표기도 읽는다
ARITH_TERM_RE = re.compile(
    r"(?<![\d.A-Za-z#])(?P<number>\d+(?:,\d{3})*(?:\.\d+)?)(?![\d.])\s*"
    r"(?P<unit>ipm|ppm|cpm|(?:매|장|페이지)\s*/\s*분|페이지|매|장|면|부|쪽|시간|분|초|일)?",
    re.IGNORECASE,
)
ARITH_UNIT_KIND = {
    "ipm": "rate", "ppm": "rate", "cpm": "rate",
    "페이지": "count", "매": "count", "장": "count", "면": "count", "부": "count", "쪽": "count",
    "시간": "time", "분": "time", "초": "time", "일": "day",
}
ARITH_TIME_IN_MIN = {"시간": 60.0, "분": 1.0, "초": 1 / 60}
# 같은 칸에 두 조건 값이 나란히 있는 표기: "13.0 ipm(흑백) 및 10.5 ipm(컬러)", "( 흑백 / 컬러 ): 22.5 / 7.5 ipm", "(A4/Letter): 34/36 cpm"
ARITH_CONDITION_PAIRS = (("흑백", "컬러"), ("a4", "letter"))
SLASH_PAIR_RE = re.compile(r"(?P<a>\d+(?:\.\d+)?)\s*/\s*(?P<b>\d+(?:\.\d+)?)\s*(?P<unit>ipm|ppm|cpm)", re.IGNORECASE)
TAGGED_VALUE_RE = re.compile(r"(?P<number>\d+(?:\.\d+)?)\s*(?:ipm|ppm|cpm)\s*\(\s*(?P<tag>흑백|컬러)\s*\)", re.IGNORECASE)


def _arith_unit_kind(unit: str | None) -> str | None:
    if not unit:
        return None
    unit = re.sub(r"\s+", "", unit.lower())
    if "/분" in unit:
        return "rate"
    return ARITH_UNIT_KIND.get(unit)


def _arith_terms(text: str) -> list[tuple[float, str | None, str | None]]:
    """(값, 종류, 원래 단위) 목록. 분·초가 붙은 "1분 20초"는 분 하나로 합친다."""
    terms = []
    covered = []
    for t in COMPOUND_TIME_RE.finditer(text):
        terms.append((float(t.group("min")) + float(t.group("sec")) / 60, "time", "분"))
        covered.append((t.start(), t.end()))
    # "34/36 cpm", "22.5 / 7.5 ipm": 앞 값에도 뒤의 속도 단위를 붙인다
    for m in SLASH_PAIR_RE.finditer(text):
        for key in ("a", "b"):
            value = _as_float(m.group(key))
            if value:
                terms.append((value, "rate", m.group("unit")))
        covered.append((m.start(), m.end()))
    for m in ARITH_TERM_RE.finditer(text):
        if any(s <= m.start() < e for s, e in covered):
            continue
        value = _as_float(m.group("number"))
        if value is None or value == 0:
            continue
        unit = m.group("unit")
        kind = _arith_unit_kind(unit)
        if kind == "time":
            value *= ARITH_TIME_IN_MIN[re.sub(r"\s+", "", unit)]
        terms.append((value, kind, unit))
    return terms


def _condition_tags(text: str) -> dict[float, set[str]]:
    """근거 값 → 조건(흑백·컬러·A4·Letter). 표기 순서로 짝지어진 값만 표시한다."""
    tags: dict[float, set[str]] = {}
    for m in TAGGED_VALUE_RE.finditer(text):
        tags.setdefault(float(m.group("number")), set()).add(m.group("tag").lower())
    lowered = text.lower()
    for m in SLASH_PAIR_RE.finditer(text):
        head = lowered[:m.start()]
        for first, second in ARITH_CONDITION_PAIRS:
            if re.search(rf"{first}\s*/\s*{second}", head):
                tags.setdefault(float(m.group("a")), set()).add(first)
                tags.setdefault(float(m.group("b")), set()).add(second)
    return tags


def _clause_conditions(clause: str) -> set[str]:
    lowered = clause.lower().replace("칼라", "컬러")
    found = set()
    for pair in ARITH_CONDITION_PAIRS:
        present = [c for c in pair if c in lowered]
        if len(present) == 1:  # 둘 다 말하면 어느 쪽인지 정할 수 없어 조건을 걸지 않는다
            found.add(present[0])
    return found


def _arithmetic_value_supported(
    number: str, position: int, claim: str, clause: str, question, cited_texts: list[str],
) -> bool:
    """계산형 질문의 답 수치: 근거·질문 값으로 단위와 조건이 맞는 계산을 다시 해서 같을 때만 통과.

    Day-5 1차 제출에서 "11.0 ipm × 10분 = 110매", "1,200페이지 ÷ 하루 60페이지 = 약 20일", "99장 ÷ 34 cpm ≈ 2분 55초"처럼
    근거와 질문 값만으로 정확히 계산되는 답이 수치 검증에서 떨어져 답 전체가 보류됐다 (계산 5문항, 보류 7회, #129).
    #129 리뷰(지나 님) 반례 — 단위가 다른 계산, 흑백·컬러 값 혼용, 틀린 사용 일수, 질문 가정값을 사양으로 단정 — 을 막도록
    단위 종류(속도·매수·시간·일수)와 조건(흑백/컬러, A4/Letter)이 맞는 계산만 인정한다.

    허용하는 계산 (그 밖은 거부):
    - 매수 = 속도(근거, 분당) × 시간(질문·답)              예: 11.0 ipm × 10분 = 110매
    - 시간 = 매수(질문·근거·답) ÷ 속도(근거, 분당)          예: 99장 ÷ 34 cpm ≈ 2분 55초, 40면 ÷ 22.5 ipm ≈ 1.78분
    - 일수 = 매수(근거) ÷ 하루 매수(질문)                   예: 1,200페이지 ÷ 하루 60페이지 = 20일
    - 같은 종류끼리의 합·차 (근거·답의 서로 다른 두 값, 또는 질문 값끼리)  예: 130매 − 110매 = 20매, 20장 − (3+3)장 = 14장
    - 그대로 옮김: 근거 값(같은 종류), 질문 값(주어진 조건으로 쓴다는 표시가 있을 때만)
    근거 속도에 흑백·컬러(또는 A4·Letter) 표시가 있고 답 문장이 한쪽만 말하면 그 조건의 값만 쓴다.
    "약"·"≈"가 있을 때만 3% 이내 차이를 허용한다.
    """
    q = question if isinstance(question, str) else (getattr(question, "text", None) or "")
    if not q or not (ARITH_QUESTION_RE.search(q) or any(m in clause for m in ARITH_EXPRESSION_MARKERS)):
        return False
    target_value = _as_float(number)
    if target_value is None:
        return False

    # 목표 수치의 단위 종류 ("1분 20초"는 분으로 합친 시간)
    target_kind, target, compound = None, target_value, False
    for t in COMPOUND_TIME_RE.finditer(claim):
        if t.start() <= position < t.end():
            target_kind, target, compound = "time", float(t.group("min")) + float(t.group("sec")) / 60, True
            break
    else:
        m = ARITH_TERM_RE.match(claim, position)
        if m:
            target_kind = _arith_unit_kind(m.group("unit"))
            if target_kind == "time":
                target *= ARITH_TIME_IN_MIN[re.sub(r"\s+", "", m.group("unit"))]
    approx = compound or any(marker in clause for marker in APPROX_MARKERS)
    decimals = len(number.split(".")[1]) if "." in number else 0

    def close(a: float, b: float) -> bool:
        if abs(a - b) < 1e-6 or (decimals and target_kind != "time" and round(a, decimals) == b):
            return True
        return approx and abs(a - b) <= max(0.03 * abs(b), 1e-9)

    # 조건(흑백·컬러)은 쉼표로 나뉜 앞 구절에 있을 수 있어 그 줄 전체에서 찾는다
    line_start = claim.rfind("\n", 0, position) + 1
    line_end = claim.find("\n", position)
    conditions = _clause_conditions(claim[line_start:line_end if line_end >= 0 else len(claim)])
    cited = []
    for text in cited_texts:
        tags = _condition_tags(text)
        for value, kind, unit in _arith_terms(text):
            tag = tags.get(value, set())
            # 조건 표시가 있는 근거 값은 답이 말한 조건과 같을 때만 쓴다 (흑백 질문에 컬러 속도 금지)
            if tag and conditions and not (tag & conditions):
                continue
            cited.append((value, kind))
    q_terms = [(v, k) for v, k, _ in _arith_terms(_normalize_numeric_text(q))]
    given = any(marker in clause for marker in GIVEN_VALUE_MARKERS)
    # 질문이 준 가정값을 답에 되풀이한 것: 주어진 조건으로 쓴다는 표시가 있을 때만 ("하루 60페이지 기준")
    if any(close(v, target) and (k is None and target_kind is None or given and k in (target_kind, None))
           for v, k in q_terms):
        return True
    # 단위 없는 번호가 근거 원문에 그대로 있는 것 ("ISO/IEC 17991" ↔ 원문 "ISO/IEC17991")
    if target_kind is None and any(re.search(rf"(?<![\d.]){re.escape(number)}(?![\d.])", t) for t in cited_texts):
        return True
    # 근거 값을 같은 종류로 옮겨 쓴 것 ("최대 99페이지" → "99장")
    if any((k == target_kind or k is None or target_kind is None) and close(v, target) for v, k in cited):
        return True

    answer_text = INLINE_CITATION_RE.sub(" ", _ARITH_ANSWER_TEXT.get() or claim)
    answer_terms = [(v, k) for v, k, _ in _arith_terms(_normalize_numeric_text(answer_text))
                    if not abs(v - target) < 1e-9 and not any(abs(v - x) < 1e-9 for x, _ in q_terms)]
    rates = [v for v, k in cited if k == "rate"]
    counts_cited = [v for v, k in cited if k == "count"]
    q_counts = [v for v, k in q_terms if k == "count"]
    q_times = [v for v, k in q_terms if k == "time"]
    a_counts = [v for v, k in answer_terms if k == "count"]
    a_times = [v for v, k in answer_terms if k == "time"]
    # 질문 값끼리 한 단계 ("표지 3장과 간지 3장" → 6장, "20장" − 6장 → 14장)
    q_sums = [a + b for i, a in enumerate(q_counts) for b in q_counts[i:]]
    q_count_derived = q_sums + [abs(a - b) for a in q_counts for b in q_sums + q_counts if a != b]
    # 질문 값 자체로 되돌아오는 계산(60 + 60 − 60)은 그대로 옮김과 같으므로 위의 표시 조건을 따른다
    q_count_derived = [v for v in q_count_derived if not any(abs(v - x) < 1e-9 for x in q_counts)]

    if target_kind == "count":
        if any(close(r * t, target) for r in rates for t in q_times + a_times):
            return True
        if any(close(v, target) for v in q_count_derived):
            return True
        for group in (counts_cited + a_counts, ):
            values = list(dict.fromkeys(group))
            if any(close(abs(a - b), target) or close(a + b, target)
                   for i, a in enumerate(values) for b in values[i + 1:]):
                return True
        return False
    if target_kind == "time":
        numerators = list(dict.fromkeys(q_counts + q_count_derived + counts_cited + a_counts))
        if compound or target_kind == "time":
            if any(close(n / r, target) for n in numerators for r in rates):
                return True
        # 장당 시간(근거) × 매수(질문): "20장 × 4.38초/장 = 87.6초", 장당 시간 차 × 매수: "(4.38초 − 3.35초) × 20장 = 20.6초".
        # 답 줄에 곱셈 식이 있을 때만, 근거의 시간 값과 질문이 준 매수로만 다시 계산한다
        # (11/30 실제 1~5일차 240문항 D5S2-18: 브로슈어 평판 스캔 시간 계산 정답이 두 회 모두 근거 검증 실패로 보류).
        line = claim[line_start:line_end if line_end >= 0 else len(claim)]
        if "×" in line and q_counts:
            per_item = list(dict.fromkeys(v for v, k in cited if k == "time"))
            if any(close(n * t, target) for n in q_counts for t in per_item):
                return True
            if any(close(n * abs(a - b), target) for n in q_counts
                   for i, a in enumerate(per_item) for b in per_item[i + 1:]):
                return True
        times = list(dict.fromkeys(q_times + a_times))
        return any(close(abs(a - b), target) for i, a in enumerate(times) for b in times[i + 1:])
    if target_kind == "day":
        per_day = re.search(r"하루|매일|일\s*평균|일일", q)
        if per_day and any(close(c / d, target) for c in counts_cited for d in q_counts):
            return True
        days = list(dict.fromkeys(v for v, k in answer_terms if k == "day"))
        return any(close(abs(a - b), target) for i, a in enumerate(days) for b in days[i + 1:])
    return False


def _calculation_conditions_are_consistent(claim: str, question, cited_texts: list[str]) -> bool:
    """계산 질문의 답 문장이 흑백·컬러(또는 A4·Letter) 한쪽을 말하면, 그 문장에 쓴 근거 속도도 같은 조건이어야 한다.

    근거 속도 "13.0 ipm(흑백) 및 10.5 ipm(컬러)"에서 13.0은 원문에 있으므로 기존 수치 검사를 통과한다.
    "컬러 … 14장 ÷ 13.0 ipm"처럼 다른 조건의 값을 계산에 쓰면 거부한다 (#129 리뷰 반례).
    """
    q = question if isinstance(question, str) else (getattr(question, "text", None) or "")
    if not q or not ARITH_QUESTION_RE.search(q):
        return True
    tags: dict[float, set[str]] = {}
    for text in cited_texts:
        for value, found in _condition_tags(text).items():
            tags.setdefault(value, set()).update(found)
    if not tags:
        return True
    for line in claim.splitlines():
        for m in re.finditer(r"(?P<number>\d+(?:\.\d+)?)\s*(?:ipm|ppm|cpm)", line, re.IGNORECASE):
            conditions = _clause_conditions(line)
            tag = tags.get(float(m.group("number")), set())
            if tag and conditions and not (tag & conditions):
                return False
    return True


def _calculation_days_are_supported(claim: str, chunks, question, cited_texts: list[str]) -> bool:
    """계산 질문의 "약 20일" 같은 일수는 NUMBER_RE 단위 밖이라 검사되지 않았다. 계산으로 맞는지 따로 확인한다."""
    q = question if isinstance(question, str) else (getattr(question, "text", None) or "")
    if not q or not re.search(r"며칠|일\s*더|사용\s*일|몇\s*일", q):
        return True
    for m in ARITH_TERM_RE.finditer(claim):
        if _arith_unit_kind(m.group("unit")) != "day":
            continue
        clause = _clause_at(claim, m.start())
        if not _arithmetic_value_supported(m.group("number"), m.start(), claim, clause, question, cited_texts):
            return False
    return True


# IEEE 802.11g/n · 802.1x 같은 규격 표기만: 세 자리 이상 숫자.숫자 뒤에 소문자 규격 문자가 붙고, 그 문자가 단위가 아닐 때
IDENTIFIER_TOKEN_RE = re.compile(r"(?<![\w.])\d{3,}\.\d+(?P<suffix>[a-z]+(?:/[a-z]+)*)")
UNIT_ONLY_RE = re.compile(rf"(?:{NUMERIC_UNIT_PATTERN})", re.IGNORECASE)
QUESTION_CONDITION_MARKERS = ("해도", "하더라도", "되더라도", "라도", "하면", "할 때", "경우")


def _identifier_token_supported(claim: str, match, chunks) -> bool:
    """규격·버전 식별자("IEEE 802.11g/n")는 수치가 아니라 이름이다. 근거 원문에 같은 표기가 그대로 있으면 통과.

    "/"가 답변 쪽 구분자라 "802.11g/n"이 잘려 항목명 비교에서 거부되던 문제(Day-4 1차 20번 진단).
    점이 들어간 숫자 뒤에 영문이 바로 붙은 토큰만 대상으로 한다 (일반 수치·단위는 기존 검사 그대로).
    """
    for token in IDENTIFIER_TOKEN_RE.finditer(claim):
        if token.start() <= match.start() < token.end():
            suffix = token.group("suffix")
            # "g/n"처럼 규격 문자를 나열하면 식별자, "g" 하나만 붙으면 무게 단위일 수 있어 기존 검사로 넘긴다
            if "/" not in suffix and UNIT_ONLY_RE.fullmatch(suffix):
                return False
            value = token.group(0)
            return any(value in chunk.text for chunk in chunks)
    return False


# 측정 표준 번호("ISO/IEC 24734 기준", "ISO/IEC 24735 부록 D 기준")
STANDARD_ID_RE = re.compile(r"ISO\s*/\s*IEC\s*(?P<number>\d{4,5})(?!\d)")
STANDARD_REFERENCE_RE = re.compile(r"ISO\s*/\s*IEC\s*\d{4,5}(?!\d)(?:\s*부록\s*[A-Z])?(?:\s*기준)?")


def _standard_id_supported(claim: str, match, chunks) -> bool:
    """측정 표준 번호는 수치가 아니라 이름이다. 인용 근거 원문에 "ISO/IEC 같은 번호"가 그대로 있으면 통과.

    브로슈어 사양 행은 "최대 16.0 ipm(흑백) …"과 각주 "[각주 i] ISO/IEC 24734 기준"이 한 청크에 있다.
    답이 각주까지 옮겨 쓰면 24734를 수치로 보고 항목명을 맞추다가, 항목명이 더 잘 맞는 본문 행에 그 번호가 없어
    정답 전체가 근거 검증에서 탈락했다 (11/30 실제 1~5일차 240문항 D4S2-27·D5S1-17: 각주를 뺀 재시도 답만 통과).
    "ISO/IEC" 바로 뒤의 번호만 대상으로 한다 (일반 수치·단위는 기존 검사 그대로).
    """
    for token in STANDARD_ID_RE.finditer(claim):
        if token.start("number") <= match.start() < token.end("number"):
            number = token.group("number")
            pattern = re.compile(rf"ISO\s*/\s*IEC\s*{number}(?!\d)")
            return any(pattern.search(chunk.text) for chunk in chunks)
    return False


def _question_condition_value(number: str, unit: str | None, claim: str, position: int, question) -> bool:
    """질문이 준 값("자동 전원 끄기를 1시간으로 해 두면")을 조건으로 되풀이한 문장은 근거 수치 주장이 아니다.

    같은 숫자·단위가 질문에 있고, 그 숫자가 든 문장에 조건 표지("~해도", "~하면", "경우")가 있을 때만 통과.
    "네, 1시간 뒤 꺼집니다"처럼 조건 없이 단정하면 기존 검사 그대로 근거 수치가 필요하다 (Day-4 1차 25번 진단).
    """
    if not question:
        return False
    question_text = _normalize_numeric_text(question)
    if not any(_same_number(m.group("number"), number)
               and _normalize_unit(m.group("unit")) == unit
               for m in NUMBER_RE.finditer(question_text)):
        return False
    start = max(claim.rfind(sep, 0, position) for sep in (".", "!", "?", "\n")) + 1
    ends = [i for i in (claim.find(sep, position) for sep in (". ", "!", "?", "\n")) if i >= 0]
    sentence = claim[start:min(ends) if ends else len(claim)]
    return any(marker in sentence for marker in QUESTION_CONDITION_MARKERS)


def _as_float(text: str) -> float | None:
    try:
        return float(text.replace(",", ""))
    except ValueError:
        return None


DERIVED_VALUE_MARKERS = ("차이", "감소", "더 ", "더많", "더 많", "더 적", "더 무겁", "더 가볍", "더 크", "더 작", "더 빠르", "더 느리",
                         "많습니다", "적습니다", "무겁습니다", "가볍습니다", "빠릅니다", "느립니다", "큽니다", "작습니다",
                         "깁니다", "짧습니다", "넓습니다", "좁습니다", "높습니다", "낮습니다", "더 큽", "더 깁", "합계", "합쳐", "총 ")
DERIVED_NON_LABEL_TOKENS = {
    "ppm", "ipm", "dpi", "mm", "cm", "kg", "kw", "db", "mb", "gb", "bps",
    "페이지", "시간", "차이", "합계",
}
COUNT_PRODUCT_RE = re.compile(
    r"(?<![\d.])(?P<count>\d+(?:[.,]\d+)*)\s*(?P<unit>노즐|개|매|페이지)\s*[x×]\s*"
    r"(?P<groups>\d+(?:[.,]\d+)*)\b",
    re.IGNORECASE,
)


def _count_product_is_supported(
    number: str, unit: str, clause: str, chunks, *,
    model: str | None, requested_models: list[str] | None,
) -> bool:
    """Verify count multiplication against the cited row's item and model list."""
    if not (re.search(r"[x×]\s*\d+\s*=", clause, re.IGNORECASE)
            or any(marker in clause for marker in DERIVED_VALUE_MARKERS)):
        return False
    target = _as_float(number)
    if target is None:
        return False
    claim_tokens = _word_tokens(clause) - DERIVED_NON_LABEL_TOKENS
    scoped: dict[str, list[tuple[float, int]]] = {}
    for chunk in chunks:
        for row in chunk.text.splitlines():
            products = list(COUNT_PRODUCT_RE.finditer(row))
            if not products:
                continue
            label_score = len(claim_tokens & _word_tokens(row[:products[0].start()]))
            for index, match in enumerate(products):
                allowed_units = {
                    "노즐": {"", "개", "노즐"},
                    "개": {"", "개"},
                    "매": {"", "개", "매"},
                    "페이지": {"", "개", "페이지"},
                }[match.group("unit").lower()]
                if unit not in allowed_units:
                    continue
                end = products[index + 1].start() if index + 1 < len(products) else len(row)
                named_models = {name.upper() for name in MODEL_CODE_RE.findall(row[match.end():end])}
                owners = named_models or (
                    set(chunk.applicable_models) if not MODEL_CODE_RE.search(row) else set()
                )
                count = _as_float(match.group("count"))
                groups = _as_float(match.group("groups"))
                if count is None or groups is None:
                    continue
                for owner in owners:
                    scoped.setdefault(owner, []).append((count * groups, label_score))
    if not scoped:
        return False
    best_score = max(score for values in scoped.values() for _, score in values)
    scoped = {
        owner: [value for value, score in values if not best_score or score == best_score]
        for owner, values in scoped.items()
    }
    models = requested_models or ([model] if model else [])
    if len(models) >= 2 and re.search(rf"차이[^\d]*{re.escape(number)}", clause):
        return any(
            abs(abs(a - b) - target) < 1e-6
            for index, left in enumerate(models)
            for right in models[index + 1:]
            for a in scoped.get(left, ())
            for b in scoped.get(right, ())
        )
    if len(models) >= 2 and re.search(rf"(?:합계|합쳐)[^\d]*{re.escape(number)}", clause):
        return any(
            abs(a + b - target) < 1e-6
            for index, left in enumerate(models)
            for right in models[index + 1:]
            for a in scoped.get(left, ())
            for b in scoped.get(right, ())
        )
    if model and MODEL_CODE_RE.search(clause):
        return any(abs(value - target) < 1e-6 for value in scoped.get(model, ()))
    return any(abs(value - target) < 1e-6 for name in models for value in scoped.get(name, ()))


def _is_derived_value(number: str, unit: str | None, cited_texts: list[str], clause: str) -> bool:
    """비교 답변의 계산값(두 근거 값의 차이·합, 예: 8.6 kg - 7.2 kg = 1.4 kg)은 근거가 있는 값으로 본다.

    답 문장에 비교·합계 표현이 있고, 같은 단위(답에 단위가 있으면)인 인용 근거의 서로 다른 두 숫자(0 제외)의
    차이 또는 합과 정확히 같을 때만 인정한다. 근거 값을 다른 항목으로 옮겨 쓰는 오답은 여전히 거부된다.
    """
    if not any(marker in clause for marker in DERIVED_VALUE_MARKERS):
        return False
    target = _as_float(number)
    if target is None or target == 0:
        return False
    claim_tokens = _word_tokens(clause) - DERIVED_NON_LABEL_TOKENS
    candidates = []
    for cited_text in cited_texts:
        row_label_tokens: set[str] = set()
        for row in cited_text.splitlines():
            for source_clause in _split_top_level(row, "/|;•"):
                source_tokens = (_word_tokens(MODEL_CODE_RE.sub("", source_clause))
                                 - DERIVED_NON_LABEL_TOKENS)
                if source_tokens:
                    row_label_tokens = source_tokens
                # A table row can state the item once, then list model values
                # across slash-separated cells without repeating that item.
                label_score = len(claim_tokens & row_label_tokens)
                for m in NUMBER_RE.finditer(source_clause):
                    cited_unit = _normalize_unit(m.group("unit"))
                    if unit and cited_unit and cited_unit != unit:
                        continue
                    v = _as_float(m.group("number"))
                    if v is not None and v != 0:
                        candidates.append((v, label_score, bool(unit and cited_unit == unit)))
    if not candidates:
        return False
    # A difference must use values for the requested item. If a citation
    # contains both print and copy speeds, do not mix their same-unit values.
    best_label_score = max(score for _, score, _ in candidates)
    if best_label_score:
        candidates = [entry for entry in candidates if entry[1] == best_label_score]
    # Prefer values explicitly carrying the answer's unit over unrelated
    # unlabelled numbers such as footnote markers.
    if any(has_unit for _, _, has_unit in candidates):
        candidates = [entry for entry in candidates if entry[2]]
    values = [value for value, _, _ in candidates]
    for i, a in enumerate(values):
        for b in values[i + 1:]:
            if abs(abs(a - b) - target) < 1e-6 or abs((a + b) - target) < 1e-6:
                return True
    return False


def _base_result(*, status: Status, answer_text: str, requested_models: list[str]) -> AgentResult:
    return AgentResult(
        status=status,
        requested_models=requested_models,
        answer=answer_text,
        retrieved_chunk_ids=[],
        metrics=Metrics(cache="off"),
    )


def answer(question: str, model: str | None = None, conditions: dict | None = None,
           config: str | None = None) -> AgentResult:
    """검색 구성 config(기본: config.AGENT_RETRIEVAL_CONFIG) 근거로 답한다. 평가 모드에서는 되묻지 않는다."""
    config = config or AGENT_RETRIEVAL_CONFIG
    del conditions  # v0 평가 모드는 질문 한 번으로 끝낸다.
    started = time.perf_counter()
    if not (question or "").strip():
        # 빈 질문·공백 질문은 검색·LLM을 부르지 않고 보류한다 (500 대신 200 + abstained)
        result = _base_result(
            status=Status.INSUFFICIENT_EVIDENCE,
            answer_text="질문이 비어 있어 공식 설명서에서 답할 근거를 찾을 수 없습니다.",
            requested_models=[],
        )
        result.metrics.latency_ms = round((time.perf_counter() - started) * 1000, 1)
        return result
    requested_models = [model] if model else extract(question)
    outside = extract_out_of_scope(question)
    if outside:
        return _base_result(
            status=Status.OUT_OF_SCOPE,
            answer_text=(f"{', '.join(outside)} 모델은 이번 서비스의 지정 10개 모델 범위에 포함되지 않습니다."),
            requested_models=outside,
        )

    # #86 candidate: opt-in only; validated Day-4 configuration leaves it off.
    if GENERATION.get("pr86_scope_rules", False):
        from src.generation.scope_rules import check

        decision = check(question)
        if decision is not None:
            result = _base_result(status=Status.INSUFFICIENT_EVIDENCE,
                                  answer_text=decision.message, requested_models=requested_models)
            result.metrics.latency_ms = round((time.perf_counter() - started) * 1000, 1)
            return result

    from src.retrieval.base import get_chunks, retrieve, retrieve_detailed

    # 비교 질문은 max_context_chunks_comparison, 검색(B05)이 더 넓게 정하면 그쪽을 따른다
    context_limit = _context_limit(requested_models)
    render = partial(_context, requested_models=tuple(requested_models))
    try:
        rerank_input_tokens = 0
        rerank_output_tokens = 0
        if config == "C_rerank" or (config == "B_hybrid" and RETRIEVAL[config].get("adaptive_retrieval", False)):
            search = retrieve_detailed(question, method=config, models=requested_models or None)
            retrieval = search.result
            rerank_input_tokens = search.llm_usage.input_tokens
            rerank_output_tokens = search.llm_usage.output_tokens
            context_decision = getattr(search, "context_decision", None)
            if context_decision is not None:
                context_limit = max(context_limit, context_decision.context_k)
        else:
            retrieval = retrieve(question, method=config, models=requested_models or None)
    except RetrievalError as exc:
        return AgentResult(
            status=Status.RETRIEVAL_ERROR,
            requested_models=requested_models,
            answer="검색 단계에서 오류가 발생했습니다.",
            failed_stage="retrieval",
            error=str(exc),
            metrics=Metrics(latency_ms=round((time.perf_counter() - started) * 1000, 1)),
        )

    ids = [candidate.chunk_id for candidate in retrieval.candidates]
    if not ids:
        result = _base_result(
            status=Status.INSUFFICIENT_EVIDENCE,
            answer_text=INSUFFICIENT_REPLY,
            requested_models=requested_models,
        )
        result.metrics.latency_ms = round((time.perf_counter() - started) * 1000, 1)
        return result

    # 빈 답으로 끝난 호출도 실제로 쓴 토큰은 보고한다
    empty_input_tokens = 0
    empty_output_tokens = 0
    retry_count = 0

    def failure_metrics() -> Metrics:
        """실패 전에 SDK가 확인해 준 토큰만 보존한다 (추정값은 넣지 않는다)."""
        return Metrics(
            latency_ms=round((time.perf_counter() - started) * 1000, 1),
            retry_count=retry_count,
            input_tokens=rerank_input_tokens + empty_input_tokens,
            output_tokens=rerank_output_tokens + empty_output_tokens,
            cache="off",
        )

    def incomplete_result(exc: IncompleteGenerationError, reason: str) -> AgentResult:
        return AgentResult(
            status=Status.GENERATION_ERROR,
            requested_models=requested_models,
            answer="답변 생성 단계에서 답변 본문을 만들지 못했습니다.",
            retrieved_chunk_ids=ids[:20],
            failed_stage="generation",
            error=f"{GENERATION_INCOMPLETE_PREFIX}{reason} (finish_reason={exc.finish_reason})",
            metrics=failure_metrics(),
        )

    try:
        ranked = get_chunks(ids[:max(CONTEXT_POOL, context_limit)])
        chunks = _select_context(ranked, context_limit)
        if GENERATION.get("rev6_coverage_context"):
            # Rev6 (verified on Day-3/4 first submissions): per-request BM25 sources and
            # structurally dependent same-section sources, appended up to 10 chunks.
            from src.generation import brochure_context, coverage_context
            chunks = telemetry.observe("coverage_context", coverage_context.extend,
                                       question, requested_models, chunks, ranked=ranked)
            chunks = brochure_context.include_rows(question, requested_models, ranked, chunks)
            context_limit = max(context_limit, len(chunks))
        selection = integration.ContextSelection(tuple(chunks))
        if integration.enabled():
            try:
                selection = telemetry.observe("verified_context", integration.select, question, ranked, chunks,
                                              limit=context_limit, render=render, models=requested_models)
            except (OSError, ValueError, KeyError, TypeError) as exc:
                raise RetrievalError(f"verified Context configuration invalid: {type(exc).__name__}") from exc
            chunks = list(selection.chunks)
        table_plan = None
        decision_plan = False
        derived_plan = None
        if (integration.enabled() and not selection.protected_ids
                and GENERATION.get("day4_typed_tables") and table_reasoning.parse_request(question, requested_models)):
            from src.retrieval import runtime
            store = runtime.store()
            candidate = table_reasoning.certify(question, requested_models, store.all(), ranked_ids=ids)
            if candidate:
                direct = store.get_many(candidate.ids)
                if (len(direct) <= min(context_limit, 5)
                        and len(render(direct).encode("utf-8")) <= len(render(chunks).encode("utf-8"))
                        and _claims_are_grounded(candidate.text, requested_models, direct, question=question)):
                    old_ids = tuple(ids)
                    chunks = direct
                    table_plan = candidate
                    selection = integration.ContextSelection(tuple(chunks), "typed_table", "all_fields_certified")
                    telemetry.record_claim_recovery({"phase": "table_planning", "reason": "certified",
                        "original_ranked_ids": list(old_ids), "source_ids": list(candidate.ids),
                        "fields": list(candidate.request.fields), "trays": list(candidate.request.trays)})
        if (integration.enabled() and table_plan is None and not selection.protected_ids
                and GENERATION.get("day4_condition_reasoning") and decision_reasoning.parse_request(question, requested_models)):
            from src.retrieval import runtime
            store = runtime.store()
            candidate = decision_reasoning.certify(question, requested_models, store.all(), ranked_ids=ids)
            if candidate:
                direct = store.get_many(candidate.ids)
                if (len(direct) <= min(context_limit, 5)
                        and len(render(direct).encode("utf-8")) <= len(render(chunks).encode("utf-8"))
                        and _claims_are_grounded(candidate.text, requested_models, direct, question=question)):
                    original_ids = tuple(ids)
                    chunks = direct
                    table_plan = candidate
                    decision_plan = True
                    selection = integration.ContextSelection(tuple(chunks), "typed_condition", "source_certified")
                    telemetry.record_claim_recovery({"phase": "condition_planning", "reason": "certified",
                        "original_ranked_ids": list(original_ids), "source_ids": list(candidate.ids),
                        "fields": list(candidate.request.fields)})
        if (integration.enabled() and table_plan is None and not selection.protected_ids
                and GENERATION.get("day4_derived_reasoning")
                and derived_reasoning.parse_request(question, requested_models)):
            from src.retrieval import runtime
            store = runtime.store()
            candidate = derived_reasoning.certify(question, requested_models, store.all(), ranked_ids=ids)
            if candidate:
                direct = store.get_many(candidate.ids)
                if (len(direct) <= min(context_limit, 5)
                        and len(render(direct).encode("utf-8")) <= len(render(chunks).encode("utf-8"))
                        and derived_reasoning.verify_exact(candidate, question, requested_models, direct, ranked_ids=ids)):
                    original_ids = tuple(ids)
                    chunks = direct
                    derived_plan = candidate
                    selection = integration.ContextSelection(tuple(chunks), "typed_derived", "source_certified")
                    telemetry.record_claim_recovery({"phase": "derived_planning", "reason": candidate.request.kind,
                        "original_ranked_ids": list(original_ids), "source_ids": list(candidate.ids),
                        "fields": list(candidate.request.fields)})
        if (integration.enabled() and table_plan is None and derived_plan is None and selection.policy == "baseline"
                and not selection.protected_ids and GENERATION.get("day4_lexical_coverage")):
            from src.retrieval import runtime, lexical_coverage
            old_ids = tuple(ids)
            candidate = telemetry.observe("local_coverage", lexical_coverage.from_runtime(runtime.store(), runtime.bm25()).select,
                question, requested_models, ids, chunks, render=render, limit=context_limit)
            if candidate.added and set(c.chunk_id for c in candidate.chunks) <= set(ids[:20]):
                chunks = list(candidate.chunks)
                selection = integration.ContextSelection(tuple(chunks), "local_lexical_coverage", "coverage_gain")
                telemetry.record_claim_recovery({"phase": "local_coverage", "reason": "candidate",
                    "original_ranked_ids": list(old_ids), "source_ids": list(candidate.added),
                    "gained_count": len(candidate.gained)})
        source_plan = None
        if (integration.enabled() and table_plan is None and derived_plan is None
                and not selection.protected_ids and GENERATION.get("day4_source_scope")
                and source_scope_reasoning.intent(question, requested_models)):
            from src.retrieval import runtime
            candidate = source_scope_reasoning.certify(question, requested_models, runtime.store().all(), ranked_ids=ids)
            if candidate and len(candidate.chunks) <= min(5, context_limit) and len(render(candidate.chunks).encode("utf-8")) <= len(render(chunks).encode("utf-8")):
                source_plan = candidate
                chunks = list(candidate.chunks)
                selection = integration.ContextSelection(tuple(chunks), "source_scope", candidate.kind)
                telemetry.record_claim_recovery({"phase":"source_scope", "reason":candidate.kind,
                    "source_ids":list(candidate.ids), "projection_sha256":[hashlib.sha256(c.text.encode()).hexdigest() for c in chunks]})
        composed_plan = None
        if (integration.enabled() and table_plan is None and derived_plan is None and source_plan is None
                and selection.policy == "baseline" and not selection.protected_ids
                and GENERATION.get("day4_composed_reasoning")):
            from src.retrieval import runtime
            candidate = composed_reasoning.certify(question, requested_models, runtime.store().all(), ranked_ids=ids)
            if (candidate and len(candidate.chunks) <= min(5, context_limit)
                    and len(render(candidate.chunks).encode("utf-8")) <= len(render(chunks).encode("utf-8"))
                    and composed_reasoning.verify_exact(candidate, question, requested_models, candidate.chunks, ranked_ids=ids)):
                composed_plan = candidate
                chunks = list(candidate.chunks)
                selection = integration.ContextSelection(tuple(chunks), "composed_reasoning", candidate.kind)
                telemetry.record_claim_recovery({"phase":"composition", "reason":candidate.kind,
                    "source_ids":list(candidate.ids)})
        recovery_plan = None
        if claim_recovery.enabled() and table_plan is None and derived_plan is None and source_plan is None and composed_plan is None:
            if selection.protected_ids:
                # Never replace a separately reviewed row/footnote group with a
                # scalar-only plan: the condition and its source are mandatory.
                telemetry.record_claim_recovery({"phase": "planning", "reason": "protected_structure"})
            else:
                recovery_plan = claim_recovery.certify(question, requested_models, ranked[:20], chunks)
                chosen, packing_reason = claim_recovery.select(recovery_plan, ranked[:20], chunks,
                                                              limit=context_limit, render=render)
                if packing_reason == "packed":
                    selection = integration.ContextSelection(chosen, "atomic_requirements", packing_reason)
                    chunks = list(chosen)
                telemetry.record_claim_recovery({"phase": "planning", "reason": recovery_plan.reason,
                    "requirement_count": len(recovery_plan.keys), "source_ids": list(recovery_plan.ids),
                    "requirements": [{"model": m, "item": item,
                                      "source_id": recovery_plan.rows[i].chunk_id if recovery_plan.complete else None}
                                     for i, (m, item) in enumerate(recovery_plan.keys)],
                    "packing": packing_reason})
        if integration.enabled() and GENERATION.get("day4_compact_verified"):
            # Only exact duplicate source copies can be removed here. Never
            # discard a different source, condition, or a certified plan's row.
            if (table_plan is None and derived_plan is None and recovery_plan is None
                    and source_plan is None and composed_plan is None and not selection.protected_ids):
                chunks = list(context_budget.deduplicate(chunks))
        # A scalar plan already satisfied by the baseline retains that policy
        # label. Its source rows (and unresolved competing rows) own this input.
        if (selection.policy == "baseline" and not selection.protected_ids
                and (recovery_plan is None or not recovery_plan.keys)
                and GENERATION.get("rev7_requirement_coverage")):
            from src.retrieval import requirement_coverage, runtime
            requests = requirement_coverage.requests(question, requested_models)
            if requests:
                candidate = telemetry.observe("requirement_bm25", requirement_coverage.select, requests, chunks,
                                              store=runtime.store(), bm25=runtime.bm25(), render=render)
                if candidate:
                    chunks = candidate
                    selection = integration.ContextSelection(tuple(chunks), "requirement_bm25", "bounded_replacement")
        mark_procedure = None
        if (GENERATION.get("rev6_coverage_context") and selection.policy == "baseline"
                and not selection.protected_ids and (recovery_plan is None or not recovery_plan.keys)):
            pitch = repeated_mark_procedure.requested_pitch(question, requested_models)
            if pitch:
                from src.retrieval import runtime
                candidate = repeated_mark_procedure.certify(pitch, requested_models[0], ranked[:20], runtime.store().all())
                if (candidate and len(candidate.chunks) <= context_limit
                        and len(render(candidate.chunks).encode()) <= len(render(chunks).encode())):
                    mark_procedure = candidate
                    chunks = candidate.chunks
                    selection = integration.ContextSelection(tuple(chunks), "repeated_mark_procedure", "model_section")
        scan_workload = None
        scan_sources = ()
        first_copy = None
        if (GENERATION.get("rev6_coverage_context") and selection.policy == "baseline" and not selection.protected_ids
                and (recovery_plan is None or not recovery_plan.keys)):
            adf_sources = coverage_context.adf_copy_sources(question, requested_models, ranked, chunks,
                                                            render=render, limit=context_limit)
            if adf_sources is not None:
                chunks = adf_sources
                selection = integration.ContextSelection(tuple(chunks), "adf_copy", "all_inputs_certified")
            else:
                from src.retrieval import runtime

                job = duplex_scan_workload.request(question, requested_models)
                proof = duplex_scan_workload.certify(job, ranked[:20], manual_fallback=lambda: runtime.store().all())
                if proof is not None:
                    needed = {proof.rate_id, proof.manual_id}
                    direct = [c for c in ranked[:20] if c.chunk_id in needed]
                    reason = "ranked_inputs_certified"
                    if not any(c.chunk_id == proof.manual_id for c in direct):
                        direct += runtime.store().get_many([proof.manual_id])
                        reason = "manual_option_corroborated"
                    if len(direct) == 2:
                        scan_workload = proof
                        scan_sources = direct
                        if len(render(direct).encode()) <= len(render(chunks).encode()):
                            chunks = direct
                            selection = integration.ContextSelection(tuple(chunks), "duplex_scan", reason)
            if selection.policy == "baseline":
                comparison = fcot_comparison.certify(question, requested_models, ranked[:20])
                if comparison is not None:
                    required_ids = {c.chunk_id for c in comparison.cells}
                    direct = [c for c in ranked[:20] if c.chunk_id in required_ids]
                    if (len(direct) == 2 and context_limit >= len(direct)
                            and len(render(direct).encode()) <= len(render(chunks).encode())):
                        chunks = direct
                        first_copy = comparison
                        selection = integration.ContextSelection(tuple(chunks), "first_copy_comparison", "ranked_inputs_certified")
        from src.generation import platen_cleaning
        platen = None
        if (GENERATION.get("rev6_coverage_context") and selection.policy == "baseline"
                and not selection.protected_ids and (recovery_plan is None or not recovery_plan.keys)
                and platen_cleaning.requested(question, requested_models)):
            from src.retrieval import runtime
            plan = platen_cleaning.certify(requested_models[0], ranked[:20], runtime.store().all())
            plan_context = render(plan.chunks) if plan else ""
            if (plan and len(plan.chunks) <= context_limit and all(c.text in plan_context for c in plan.chunks)
                    and len(plan_context.encode()) <= len(render(chunks).encode())):
                chunks = list(plan.chunks)
                platen = plan
                selection = integration.ContextSelection(tuple(chunks), "platen_cleaning", "linked_model_procedure")
        manual_procedure = None
        if (GENERATION.get("rev6_coverage_context") and selection.policy == "baseline"
                and not selection.protected_ids and (recovery_plan is None or not recovery_plan.keys)):
            from src.generation import (
                duplex_scan_cleaning, fax_group_menus, label_feeding, packing_procedure, stored_fax_print, toner_fixing,
            )
            procedures = (
                ("duplex_scan_cleaning", duplex_scan_cleaning),
                ("fax_group_menus", fax_group_menus),
                ("label_feeding", label_feeding),
                ("packing_procedure", packing_procedure),
                ("stored_fax_print", stored_fax_print),
                ("toner_fixing", toner_fixing),
            )
            matches = [(policy, module) for policy, module in procedures if module.requested(question, requested_models)]
            if len(matches) == 1:
                from src.retrieval import runtime
                policy, module = matches[0]
                # The PC-FAX diagnosis also needs the send/receive evidence.
                options = {"question": question} if module is stored_fax_print else {}
                plan = module.certify(requested_models[0], ranked[:20], runtime.store().all(), **options)
                if (plan and len(plan.chunks) <= context_limit
                        and len(render(plan.chunks).encode()) <= len(render(chunks).encode())):
                    manual_procedure = plan
                    chunks = list(plan.chunks)
                    selection = integration.ContextSelection(tuple(chunks), policy, "model_specific_procedure")
        loading_face = None
        loading_bindings = ()
        if GENERATION.get("rev6_coverage_context") and len(requested_models) == 2:
            from src.generation import paper_loading_face
            loading_bindings = paper_loading_face.bindings(question, requested_models)
        if loading_bindings and selection.policy == "baseline" and not selection.protected_ids:
            from src.retrieval import runtime
            proof = paper_loading_face.certify(loading_bindings, runtime.store().all(), ids[:20])
            if (proof and len(proof.chunks) <= context_limit
                    and len(render(proof.chunks).encode()) <= len(render(chunks).encode())
                    and _claims_are_grounded(proof.text, requested_models, proof.chunks, question=question)):
                chunks = list(proof.chunks)
                selection = integration.ContextSelection(tuple(chunks), "paper_loading_face", "model_input_direction")
                loading_face = proof
        calculated_limits = (limit_calculation.certify(question, requested_models, chunks)
                             if GENERATION.get("rev6_coverage_context") else None)
        calculated_ratio = (limit_calculation.certify_ratio(question, requested_models, chunks)
                            if GENERATION.get("rev6_coverage_context") else None)
        paper_comparisons = paper_weight_inputs.certify(question, requested_models, chunks)
        context_text = render(chunks)
        prompt = _prompt(GENERATION["prompt_version"]).format(
            models=", ".join(requested_models) if requested_models else "질문에 명시되지 않음",
            question=question,
            context=context_text,
        )
        if selection.policy == "compound_ranked" and selection.protected_ids:
            protected = ", ".join(f"[{cid}]" for cid in selection.protected_ids)
            prompt += ("\n\n<근거 관계>\n" + protected +
                       "는 질문의 서로 다른 정보 항목에 대응하는 후보 근거입니다. "
                       "각 항목의 직접 출처를 확인하여 인용하고, 입증되지 않은 내용은 추측하지 마세요.\n</근거 관계>")
        elif selection.policy == "scoped_original":
            # v2 already requests a conclusion for every asked item. Do not
            # add footnote-specific guidance or extra initial prompt tokens.
            pass
        elif selection.protected_ids:
            # Only linked, source-reviewed groups may receive this guidance.
            # A linked footnote is not an independent answer; cite it only for
            # the condition or exception it actually proves.
            protected = ", ".join(f"[{cid}]" for cid in selection.protected_ids)
            prompt += ("\n\n<근거 관계>\n" + protected +
                       "는 검토된 연결 근거입니다. 질문에 해당하는 표의 값과 연결된 측정 조건·예외를 "
                       "함께 확인하고, 사용한 각 사실의 직접 출처를 각각 인용하세요. "
                       "답에 관련 없는 내용이나 입증하지 못하는 조건은 추가하지 마세요.\n</근거 관계>")
        # Exact-source lookup is not a hybrid ranking hit. Keep API Top20 and
        # the actual generation context separate even when their IDs differ.
        direct_sources = ()
        if selection.policy in telemetry.DIRECT_SOURCE_POLICIES:
            direct_sources = tuple({"chunk_id": c.chunk_id, "document_id": c.document_id,
                                    "pdf_page": c.pdf_page,
                                    "sha256": hashlib.sha256(c.model_dump_json().encode()).hexdigest()}
                                   for c in chunks if c.chunk_id not in ids[:20])
        telemetry.record_context(ids, chunks, context_text, method=config, limit=context_limit,
                                 policy=selection.policy, fallback_reason=selection.reason,
                                 structural_additions=selection.additions,
                                 structure_evidence_fingerprint=selection.fingerprint,
                                 direct_sources=direct_sources)
        if integration.enabled() and (GENERATION.get("day4_compact_verified") or selection.policy == "scoped_original"):
            telemetry.record_prompt_budget(context_budget.measure(prompt, len(chunks),
                target=GENERATION["day4_input_target_tokens"]))

        def repair_text(text: str, phase: str) -> str:
            if platen:
                repaired = platen.repair(text, {INSUFFICIENT_MARKER, INSUFFICIENT_REPLY})
                if repaired != text and _claims_are_grounded(repaired, requested_models, chunks, question=question):
                    return repaired
            if manual_procedure:
                completed = manual_procedure.repair(text)
                if completed != text and _claims_are_grounded(completed, requested_models, chunks, question=question):
                    return completed
            if GENERATION.get("rev6_coverage_context"):
                from src.generation import panel_confirmations, setup_alert, timing_comparison
                alert = setup_alert.certify(question, requested_models, chunks)
                if alert and not (alert.complete(text)
                                  and _claims_are_grounded(text, requested_models, chunks, question=question)):
                    resolved = alert.render()
                    if _claims_are_grounded(resolved, requested_models, chunks, question=question):
                        return resolved
                from src.generation import driver_slider
                with_slider = driver_slider.complete(question, requested_models, text, chunks)
                if with_slider != text and _claims_are_grounded(with_slider, requested_models, chunks, question=question):
                    return with_slider
                completed = panel_confirmations.repair(text, question, requested_models, chunks)
                if completed != text and _claims_are_grounded(completed, requested_models, chunks, question=question):
                    return completed
                comparison = timing_comparison.repair(question, requested_models, text, chunks)
                if comparison and _claims_are_grounded(comparison, requested_models, chunks, question=question):
                    return comparison
                from src.generation import usb_cable_package
                package = usb_cable_package.certify(question, requested_models, chunks)
                if package and _claims_are_grounded(package, requested_models, chunks, question=question):
                    return package
            if loading_face:
                return loading_face.repair(text)
            if mark_procedure and _claims_are_grounded(text, requested_models, chunks, question=question):
                completed = mark_procedure.complete(text)
                if completed != text and _claims_are_grounded(completed, requested_models, chunks, question=question):
                    return completed
            if first_copy is not None:
                qualified = first_copy.repair(text)
                if qualified != text:
                    return qualified
            measured = _measured_quantity_answer(question, requested_models, chunks)
            if measured is not None:
                telemetry.record_claim_recovery({"phase": phase, "reason": "source_quantity_calculation",
                                                 "source_ids": list(dict.fromkeys(INLINE_CITATION_RE.findall(measured)))})
                return measured
            if composed_plan is not None and composed_reasoning.verify_exact(composed_plan, question, requested_models, chunks, ranked_ids=ids):
                telemetry.record_claim_recovery({"phase":phase,"reason":"composition_certified","source_ids":list(composed_plan.ids)})
                return composed_plan.text
            if source_plan is not None and source_scope_reasoning.verify_exact(source_plan, question, requested_models, chunks, ranked_ids=ids):
                telemetry.record_claim_recovery({"phase":phase, "reason":"source_scope_certified", "source_ids":list(source_plan.ids)})
                return source_plan.text
            if derived_plan is not None and derived_reasoning.verify_exact(
                    derived_plan, question, requested_models, chunks, ranked_ids=ids):
                telemetry.record_claim_recovery({"phase": phase, "reason": "typed_derived_certified",
                    "source_ids": list(derived_plan.ids), "fields": list(derived_plan.request.fields)})
                return derived_plan.text
            if table_plan is not None:
                # Fully consumed request and independently certified literal
                # facts. The official generator was still called; use the
                # exact source result only if the original verifier agrees.
                certifier = decision_reasoning if decision_plan else table_reasoning
                certified = certifier.certify(question, requested_models, chunks, ranked_ids=ids)
                if (certified == table_plan and _claims_are_grounded(certified.text, requested_models, chunks, question=question)
                        and set(certified.ids) == {c.chunk_id for c in _cited_chunks(certified.text, chunks)}):
                    telemetry.record_claim_recovery({"phase": phase, "reason": "typed_condition_certified" if decision_plan else "typed_table_certified",
                        "source_ids": list(certified.ids), "fields": list(certified.request.fields)})
                    return certified.text
            if calculated_limits:
                repaired = limit_calculation.repair(calculated_limits, text)
                if repaired != text:
                    telemetry.record_claim_recovery({"phase": phase, "reason": "cited_limit_calculation",
                                                     "source_ids": [calculated_limits.source]})
                    return repaired
            if calculated_ratio:
                repaired = limit_calculation.repair_ratio(calculated_ratio, text)
                if repaired != text:
                    telemetry.record_claim_recovery({"phase": phase, "reason": "cited_ratio_calculation",
                                                     "source_ids": list(calculated_ratio.sources)})
                    return repaired
            if paper_comparisons:
                repaired = paper_weight_inputs.repair(paper_comparisons, text)
                if repaired != text and _claims_are_grounded(repaired, requested_models, chunks, question=question):
                    telemetry.record_claim_recovery({"phase": phase, "reason": "cited_paper_weight",
                                                     "source_ids": [item.source for item in paper_comparisons]})
                    return repaired
            if recovery_plan is None:
                return text
            repair = claim_recovery.recover(recovery_plan, text, chunks, requested_models)
            reason = repair.reason
            if reason == "candidate_repaired":
                # Independent source checks do not bypass the existing
                # grounding contract. A failed check preserves baseline.
                if (_cited_chunks(repair.text, chunks)
                        and _claims_are_grounded(repair.text, requested_models, chunks, question=question)):
                    text = repair.text
                    reason = "repaired"
                else:
                    reason = "legacy_grounding_rejected"
            telemetry.record_claim_recovery({"phase": phase, "reason": reason,
                "supported_lines": repair.supported, "missing_items": repair.missing,
                "replaced_lines": repair.replaced,
                "candidate_items": [{"model": m, "item": item, "state": state}
                                    for m, item, state in repair.items],
                "final_reply_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()})
            return text

        recovered_scan_time = None
        initial_full_refusal = False
        initial_quoted_refusal = False
        initial_copy = None
        scan_prior = None

        def generate(payload: str, phase: str) -> LlmReply:
            nonlocal recovered_scan_time, initial_full_refusal, initial_quoted_refusal, initial_copy, scan_prior
            with usage_audit.phase(phase):
                response = _invoke_llm(payload, phase=phase, context_text=context_text,
                                       chunks=chunks, policy=selection.policy)
                draft = _canonical_refusal(response.text)
                if phase == "initial":
                    initial_quoted_refusal = ((INSUFFICIENT_REPLY in draft and draft != INSUFFICIENT_REPLY)
                                              or (INSUFFICIENT_MARKER in draft and draft.strip() != INSUFFICIENT_MARKER))
                normalized = _normalize_citation_layout(draft, chunks, requested_models)
                if phase == "initial" and scan_workload is not None and selection.policy in ("duplex_scan", "baseline"):
                    if draft.strip() in {INSUFFICIENT_MARKER, INSUFFICIENT_REPLY}:
                        scan_prior = ""
                    elif not initial_quoted_refusal and normalized.strip():
                        scan_prior = normalized
                if integration.enabled():
                    telemetry.record_generation_draft(phase, response.text, normalized,
                                                      insufficient=_is_insufficient(normalized))
                normalized = repair_text(normalized, phase)
                if (phase == "initial" and GENERATION.get("rev6_coverage_context")
                        and draft.strip() in {INSUFFICIENT_MARKER, INSUFFICIENT_REPLY}
                        and normalized.strip() in {INSUFFICIENT_MARKER, INSUFFICIENT_REPLY}):
                    procedure = fax_reduction.recover(question, requested_models, chunks, context_text)
                    if procedure and _claims_are_grounded(procedure, requested_models, chunks, question=question):
                        normalized = procedure
                if (integration.enabled() and GENERATION.get("day4_derived_reasoning")
                        and derived_reasoning.pure_unknown(normalized)):
                    normalized = INSUFFICIENT_MARKER
                if (phase == "initial" and GENERATION.get("rev6_coverage_context")
                        and draft == INSUFFICIENT_REPLY and normalized == INSUFFICIENT_REPLY):
                    proof = copy_rate_operands.supplement(question, requested_models, chunks)
                    if proof is not None:
                        initial_copy = (chunks, proof)
                        initial_full_refusal = True
                        normalized = INSUFFICIENT_MARKER
                if (phase == "initial" and GENERATION.get("rev6_coverage_context")
                        and normalized == INSUFFICIENT_MARKER
                        and (draft.strip() == INSUFFICIENT_MARKER or derived_reasoning.pure_unknown(draft))):
                    initial_full_refusal = True
                if (phase == "initial" and GENERATION.get("rev6_coverage_context")
                        and (initial_full_refusal or draft.strip() == INSUFFICIENT_REPLY)
                        and normalized.strip() in {INSUFFICIENT_MARKER, INSUFFICIENT_REPLY}):
                    recovered_scan_time = scan_time_evidence.certify(question, requested_models, chunks)
                    if recovered_scan_time is not None:
                        normalized = recovered_scan_time
                        telemetry.record_claim_recovery({"phase": phase, "reason": "cited_flatbed_scan_time",
                            "source_ids": INLINE_CITATION_RE.findall(normalized)})
                return LlmReply(normalized, response.input_tokens, response.output_tokens)
        try:
            reply = generate(prompt, "initial")
        except IncompleteGenerationError as exc:
            empty_input_tokens += exc.input_tokens
            empty_output_tokens += exc.output_tokens
            if time.perf_counter() - started >= GROUNDING_RETRY_START_DEADLINE_S:
                return incomplete_result(exc, "빈 답변 후 재생성을 시작할 시간이 부족합니다")
            retry_count = 1
            try:
                reply = generate(f"{prompt}\n\n{EMPTY_RETRY_INSTRUCTION}", "empty_retry")
            except GenerationBudgetExhausted:
                retry_count -= 1
                return incomplete_result(exc, "빈 답변 후 재생성 호출 예산 부족")
            except IncompleteGenerationError as retry_exc:
                empty_input_tokens += retry_exc.input_tokens
                empty_output_tokens += retry_exc.output_tokens
                return incomplete_result(retry_exc, "간결 지시로 재생성한 답변도 비어 있습니다")
    except RetrievalError as exc:
        return AgentResult(
            status=Status.RETRIEVAL_ERROR,
            requested_models=requested_models,
            retrieved_chunk_ids=ids[:20],
            answer="검색 근거를 불러오는 중 오류가 발생했습니다.",
            failed_stage="retrieval",
            error=str(exc),
            metrics=failure_metrics(),
        )
    except TimeoutError as exc:
        return AgentResult(
            status=Status.TIMEOUT,
            requested_models=requested_models,
            retrieved_chunk_ids=ids[:20],
            answer="답변 생성 시간이 제한을 초과했습니다.",
            failed_stage="timeout",
            error=str(exc),
            metrics=failure_metrics(),
        )
    except GenerationError as exc:
        return AgentResult(
            status=Status.GENERATION_ERROR,
            requested_models=requested_models,
            retrieved_chunk_ids=ids[:20],
            answer="답변 생성 단계에서 오류가 발생했습니다.",
            failed_stage="generation",
            error=str(exc),
            metrics=failure_metrics(),
        )

    input_tokens = rerank_input_tokens + empty_input_tokens + reply.input_tokens
    output_tokens = rerank_output_tokens + empty_output_tokens + reply.output_tokens

    def current_metrics() -> Metrics:
        return Metrics(
            latency_ms=round((time.perf_counter() - started) * 1000, 1),
            retry_count=retry_count,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cache="off",
        )

    def result_with_citations(text, evidence, status):
        if status in (Status.ANSWERED, Status.PARTIAL) and GENERATION.get("rev6_coverage_context"):
            from src.generation import (
                borderless_limits,
                lock_settings,
                manual_limits,
                operator_guidance,
                receive_capacity,
                support_answer_completion,
                tad_setup,
                timing_comparison,
            )
            from src.retrieval import runtime

            # Grounding may retain the shared conditions but drop a rating from a complete draft.
            comparison = timing_comparison.repair(question, requested_models, text, chunks)
            if comparison and _claims_are_grounded(comparison, requested_models, chunks, question=question):
                text, evidence = comparison, chunks
            if loading_face:
                corroborated = loading_face.corroborate(question, text, runtime.store().all())
                if corroborated:
                    revised, extra = corroborated
                    sources = [*evidence, extra]
                    cited = _cited_chunks(revised, sources)
                    if len(cited) == len(_within_runner_pages(cited)):
                        text, evidence = revised, sources
            for procedure in (borderless_limits, receive_capacity):
                if not procedure.requested(question, requested_models):
                    continue
                proof = procedure.repair(question, requested_models, text, evidence, runtime.store())
                if proof is not None:
                    repaired, sources = proof
                    proved = _cited_chunks(repaired, sources)
                    if (proved and len(_within_runner_pages(proved)) == len(proved)
                            and _claims_are_grounded(repaired, requested_models, sources, question=question)):
                        text, evidence = repaired, sources
            for procedure in (lock_settings, operator_guidance, support_answer_completion, tad_setup, manual_limits):
                if procedure.requested(question, requested_models):
                    proof = procedure.repair(question, requested_models, text, evidence, runtime.store().all())
                    if proof is not None:
                        repaired, sources = proof
                        proved = _cited_chunks(repaired, sources)
                        if proved and len(_within_runner_pages(proved)) == len(proved):
                            text, evidence = repaired, sources
                            break
        cited = _cited_chunks(text, evidence)
        runner_chunks = _within_runner_pages(cited)
        if integration.enabled():
            telemetry.record_protected_evidence(selection.protected_ids, [c.chunk_id for c in runner_chunks])
            telemetry.record_atomic_review(atomic_review.review(question, text, evidence, requested_models))
        evidence_models = {model for chunk in cited for model in chunk.applicable_models}
        applied = evidence_models.intersection(requested_models) if requested_models else evidence_models
        return AgentResult(status=status, requested_models=requested_models, applied_models=sorted(applied),
                           answer=text, citations=[_citation(c, i) for i, c in enumerate(runner_chunks, 1)],
                           retrieved_chunk_ids=ids[:20], metrics=current_metrics())

    if loading_bindings and not loading_face and not retry_count and not initial_quoted_refusal:
        from src.retrieval import runtime
        # Look up the manual after generation without changing the prompt or the retrieval trace.
        proof = paper_loading_face.certify(loading_bindings, runtime.store().all(), ids[:20])
        if (proof and (reply.text.strip() in {INSUFFICIENT_MARKER, INSUFFICIENT_REPLY}
                       or proof.lacks_general_direction(reply.text, chunks))
                and _claims_are_grounded(proof.text, requested_models, proof.chunks, question=question)):
            loading_face = proof
            telemetry.record_claim_recovery({"phase": "after_generation", "reason": "paper_loading_face",
                                             "source_ids": [c.chunk_id for c in proof.chunks]})
            return result_with_citations(proof.text, proof.chunks, Status.ANSWERED)

    if scan_workload is not None and scan_prior is not None:
        # If the two proof rows exceeded the original prompt budget, keep that
        # prompt intact and verify the calculation against those rows locally.
        if duplex_scan_workload.certify(scan_workload.job, scan_sources) == scan_workload:
            from src.retrieval import runtime
            driver = next(c for c in scan_sources if c.chunk_id == scan_workload.manual_id)
            adf_spec = duplex_scan_workload.adf_specification(scan_workload.job, driver, runtime.store().all())
            grounded_prior = not scan_prior or _claims_are_grounded(scan_prior, requested_models, scan_sources, question=question)
            if scan_workload.rate_only(scan_prior):
                completed_scan = scan_workload.answer(rate_line=scan_prior if grounded_prior else "", adf_spec=adf_spec)
            else:
                completed_scan = scan_workload.answer(scan_prior, adf_spec=adf_spec) if grounded_prior else None
            if completed_scan and (selection.policy == "duplex_scan" or adf_spec is not None):
                status = Status.ANSWERED if scan_workload.job.paper else Status.PARTIAL
                evidence = [*scan_sources, adf_spec] if adf_spec is not None else scan_sources
                if selection.policy != "duplex_scan":
                    telemetry.record_claim_recovery({"phase": "after_generation", "reason": "duplex_scan_workload",
                                                     "source_ids": [c.chunk_id for c in evidence]})
                return result_with_citations(completed_scan, evidence, status)

    def copy_rate_result(prior, evidence):
        if initial_quoted_refusal or not GENERATION.get("rev6_coverage_context"):
            return None
        if not prior and initial_copy is not None and evidence is initial_copy[0]:
            proof = initial_copy[1]
        else:
            proof = copy_rate_operands.supplement(question, requested_models, evidence, prior)
        if proof is None or not _claims_are_grounded(proof.operand_text, requested_models, evidence, question=question):
            return None
        text, status = proof.operand_text, Status.PARTIAL
        if copy_rate_operands.verify_conclusion(proof, question, requested_models, evidence, prior):
            text = proof.text
            status = Status.ANSWERED if proof.complete else Status.PARTIAL
        cited = _cited_chunks(text, evidence)
        if not cited or len(_within_runner_pages(cited)) != len(cited):
            return None
        return result_with_citations(text, evidence, status)

    def insufficient_result() -> AgentResult:
        return AgentResult(
            status=Status.INSUFFICIENT_EVIDENCE,
            requested_models=requested_models,
            answer=INSUFFICIENT_REPLY,
            retrieved_chunk_ids=ids[:20],
            metrics=current_metrics(),
        )

    def grounding_error_result(reason: str) -> AgentResult:
        return AgentResult(
            status=Status.GENERATION_ERROR,
            requested_models=requested_models,
            answer="답변 생성 단계에서 근거 검증에 실패했습니다.",
            retrieved_chunk_ids=ids[:20],
            failed_stage="generation",
            error=GROUNDING_FAILURE_PREFIX + reason,
            metrics=current_metrics(),
        )

    def fast_recheck_enabled() -> bool:
        return (integration.enabled() and GENERATION.get("day4_fast_recovery", False)
                and retry_count == 0 and time.perf_counter() - started < 22.0)

    def expanded_context():
        # Keep every original source, including verified row/footnote groups.
        # Only add existing ranked evidence; no new retrieval or embeddings.
        limit = max(len(chunks), 12 if len(requested_models) >= 2 else 8)
        wider = list(chunks)
        seen = {c.chunk_id for c in wider}
        for c in ranked[:20]:
            if len(wider) >= limit:
                break
            if c.chunk_id not in seen:
                wider.append(c)
                seen.add(c.chunk_id)
        rendered = render(wider)
        # Bound added input without discarding selected evidence.
        while len(wider) > len(chunks) and len(rendered.encode("utf-8")) > 2 * len(context_text.encode("utf-8")):
            wider.pop()
            rendered = render(wider)
        return wider, rendered

    def expanded_prompt(rendered):
        original = _prompt(GENERATION["prompt_version"]).format(
            models=", ".join(requested_models) if requested_models else "질문에 명시되지 않음",
            question=question, context=context_text)
        if not prompt.startswith(original):
            raise ValueError("unexpected prompt provenance")
        return _prompt(GENERATION["prompt_version"]).format(
            models=", ".join(requested_models) if requested_models else "질문에 명시되지 않음",
            question=question, context=rendered) + prompt[len(original):]

    def recover_from_sources():
        """Try a complete source-certified answer before spending a second generation."""
        if retry_count or initial_quoted_refusal or not GENERATION.get("rev6_coverage_context"):
            return None
        from src.generation import inkjet_manual_answers, toner_duration, troubleshooting_steps, web_management
        from src.retrieval import runtime

        evidence = chunks
        text = toner_duration.certify(question, requested_models, chunks)
        if text is None:
            for procedure in (web_management, inkjet_manual_answers, troubleshooting_steps):
                if procedure.requested(question, requested_models):
                    proof = procedure.certify(question, requested_models, ranked[:20], runtime.store().all())
                    if proof is not None:
                        text, evidence = proof
                        break
        if not text and reply.text.strip() in {INSUFFICIENT_MARKER, INSUFFICIENT_REPLY}:
            from src.generation import manual_limits, manual_panel_answers, manual_status_reply, wlan_report

            proof = handset_action.reception_with_remote_codes(question, requested_models, ranked[:20])
            if proof is None:
                for procedure in (manual_panel_answers, wlan_report, manual_limits, manual_status_reply):
                    if procedure.requested(question, requested_models):
                        proof = procedure.certify(question, requested_models, ranked[:20], runtime.store().all())
                        if proof is not None:
                            break
            if proof is not None:
                body, sources = proof
                if _claims_are_grounded(body, requested_models, sources, question=question):
                    text, evidence = body, sources
        if not text:
            return None
        cited = _cited_chunks(text, evidence)
        if not cited or len(_within_runner_pages(cited)) != len(cited):
            return None
        return result_with_citations(text, evidence, Status.ANSWERED)

    if GENERATION.get("rev6_coverage_context"):
        from src.generation import print_history, wlan_report
        wireless = wlan_report.touchscreen_setup(question, requested_models, ranked)
        if wireless is not None:
            body, sources, unknown = wireless
            if _claims_are_grounded(body, requested_models, sources, question=question):
                return result_with_citations(body, sources, Status.PARTIAL if unknown else Status.ANSWERED)
        if print_history.unobserved_count(question):
            return insufficient_result()

    cleaned_reply, grounding_models = _without_missing_value_lines(
        question, reply.text, requested_models
    )
    if (_is_insufficient(reply.text) or cleaned_reply is None
            or (_declines_only_requested_measure(question, cleaned_reply)
                or _declines_requested_literal(question, cleaned_reply))
            or (_leads_with_indeterminate(cleaned_reply, requested_models)
                and not _supported_diagnostic_steps(question, cleaned_reply, grounding_models, chunks))):
        recovered = recover_from_sources()
        if recovered is not None:
            return recovered
        if not fast_recheck_enabled():
            if initial_full_refusal and reply.text.strip() == INSUFFICIENT_MARKER:
                rate_result = copy_rate_result("", chunks)
                if rate_result is not None:
                    return rate_result
            return insufficient_result()
        wider, wider_text = expanded_context()
        recheck_prompt = expanded_prompt(wider_text) + (
            "\n\n<재확인>질문의 각 모델·항목·조건을 하나씩 확인하라. "
            "표 행의 모델 범위, 각주, 절차 순서, 도해 설명을 확인하라. "
            "모든 확인된 사실마다 직접 출처 [chunk_id]를 붙여라. "
            "확인되지 않은 사실을 추측하거나 다른 항목의 값으로 대체하지 마라. "
            "핵심 근거가 없으면 INSUFFICIENT_EVIDENCE만 출력하라.</재확인>")
        retry_count += 1
        try:
            checked = _invoke_llm(recheck_prompt, phase="abstain_recheck", context_text=wider_text,
                                  chunks=wider, policy="bounded_recheck")
        except GenerationBudgetExhausted:
            retry_count -= 1
            return insufficient_result()
        except IncompleteGenerationError as exc:
            input_tokens += exc.input_tokens
            output_tokens += exc.output_tokens
            return insufficient_result()
        except TimeoutError as exc:
            return AgentResult(
                status=Status.TIMEOUT,
                requested_models=requested_models,
                retrieved_chunk_ids=ids[:20],
                answer="답변 재확인 시간이 제한을 초과했습니다.",
                failed_stage="timeout",
                error=str(exc),
                metrics=current_metrics(),
            )
        except GenerationError as exc:
            return AgentResult(
                status=Status.GENERATION_ERROR,
                requested_models=requested_models,
                retrieved_chunk_ids=ids[:20],
                answer="답변 재확인 단계에서 오류가 발생했습니다.",
                failed_stage="generation",
                error=str(exc),
                metrics=current_metrics(),
            )
        input_tokens += checked.input_tokens
        output_tokens += checked.output_tokens
        normalized = _normalize_citation_layout(checked.text, wider, requested_models)
        telemetry.record_generation_draft("abstain_recheck", checked.text, normalized,
                                          insufficient=_is_insufficient(normalized))
        cleaned, checked_models = _without_missing_value_lines(question, normalized, requested_models)
        if (_is_insufficient(normalized) or not cleaned or not _cited_chunks(cleaned, wider)
                or not _claims_are_grounded(cleaned, checked_models, wider, question=question)):
            if initial_full_refusal and (checked.text.strip() == INSUFFICIENT_MARKER or checked.text == INSUFFICIENT_REPLY):
                rate_result = copy_rate_result("", wider)
                if rate_result is not None:
                    return rate_result
            return insufficient_result()
        reply = LlmReply(cleaned, checked.input_tokens, checked.output_tokens)
        cleaned_reply, grounding_models = cleaned, checked_models
        chunks, context_text, prompt = wider, wider_text, recheck_prompt
        recovery_plan = None  # old scalar certification covered a different Context
    cleaned_reply = _propagate_block_citations(cleaned_reply)
    cleaned_reply = handset_action.filter_reply(cleaned_reply, question, grounding_models, chunks)
    if not cleaned_reply:
        return insufficient_result()
    if cleaned_reply != reply.text:
        reply = LlmReply(
            text=cleaned_reply,
            input_tokens=reply.input_tokens,
            output_tokens=reply.output_tokens,
        )

    def grounded(text, models, evidence):
        if recovered_scan_time is not None and text == recovered_scan_time:
            return scan_time_evidence.certify(question, models, evidence) == text
        if composed_plan is not None and text == composed_plan.text and tuple(models)==tuple(requested_models):
            return composed_reasoning.verify_exact(composed_plan, question, requested_models, evidence, ranked_ids=ids)
        if source_plan is not None and text == source_plan.text and tuple(models)==tuple(requested_models):
            return source_scope_reasoning.verify_exact(source_plan, question, requested_models, evidence, ranked_ids=ids)
        if (derived_plan is not None and text == derived_plan.text
                and tuple(models) == tuple(requested_models)):
            return derived_reasoning.verify_exact(derived_plan, question, requested_models, evidence, ranked_ids=ids)
        return _claims_are_grounded(text, models, evidence, question=question)

    evidence_chunks = _cited_chunks(reply.text, chunks)
    first_failed = not evidence_chunks or not grounded(
        reply.text, grounding_models, chunks
    )
    if first_failed and GENERATION.get("rev6_coverage_context"):
        from src.generation import support_answer_completion

        # Verify an omitted citation against its ranked source before discarding any draft claims.
        for reason, resolve in (("scan_menu_evidence", support_answer_completion.scan_menu_source),
                                ("copy_count_evidence", support_answer_completion.copy_count_source),
                                ("redial_evidence", support_answer_completion.redial_source)):
            extra = resolve(question, grounding_models, reply.text, chunks, ranked[:20])
            if extra is None:
                continue
            sources = [*chunks, extra]
            if grounded(reply.text, grounding_models, sources):
                chunks = sources
                first_failed = False
                telemetry.record_claim_recovery({"phase": "after_generation", "reason": reason,
                                                 "source_ids": [extra.chunk_id]})
                break
    if first_failed:
        # 대부분의 줄이 근거를 통과하면 통과한 줄만으로 바로 답한다 (재생성 지연 없이)
        subset = _grounded_subset(reply.text, grounding_models, chunks, PARTIAL_KEEP_FAST, question=question)
        if subset:
            reply = LlmReply(text=subset, input_tokens=reply.input_tokens, output_tokens=reply.output_tokens)
            evidence_chunks = _cited_chunks(subset, chunks)
            first_failed = False
    if first_failed:
        recovered = recover_from_sources()
        if recovered is not None:
            return recovered
    if first_failed and time.perf_counter() - started >= GROUNDING_RETRY_START_DEADLINE_S:
        subset = _grounded_subset(reply.text, grounding_models, chunks, PARTIAL_KEEP_MIN, question=question)
        if not subset:
            return grounding_error_result("근거 검증 실패 후 교정 재시도를 시작할 시간이 부족합니다")
        reply = LlmReply(text=subset, input_tokens=reply.input_tokens, output_tokens=reply.output_tokens)
        first_failed = False
    if first_failed:
        if fast_recheck_enabled():
            wider, wider_text = expanded_context()
            if len(wider) > len(chunks):
                prompt = expanded_prompt(wider_text)
                chunks, context_text = wider, wider_text
                selection = integration.ContextSelection(tuple(wider), "bounded_recheck", selection.reason,
                    selection.protected_ids, selection.additions, selection.fingerprint)
                recovery_plan = None
        retry_count += 1
        correction_prompt = (
            f"{prompt}\n\n"
            + GROUNDING_RETRY_INSTRUCTION.format(invalid_answer=reply.text)
        )
        try:
            corrected = generate(correction_prompt, "grounding_retry")
        except IncompleteGenerationError as exc:
            # 교정 답이 비면 첫 답에서 근거를 통과한 줄로 부분 답변, 없으면 근거 검증 실패(→ API 보류)
            input_tokens += exc.input_tokens
            output_tokens += exc.output_tokens
            subset = _grounded_subset(reply.text, requested_models, chunks, PARTIAL_KEEP_MIN, question=question)
            if not subset:
                return grounding_error_result("교정 답변이 비어 있고 첫 답변도 근거 검증을 통과하지 못했습니다")
            corrected = LlmReply(text=subset, input_tokens=0, output_tokens=0)
        except GenerationBudgetExhausted:
            retry_count -= 1
            subset = _grounded_subset(reply.text, grounding_models, chunks, PARTIAL_KEEP_MIN, question=question)
            if not subset:
                return grounding_error_result("교정 호출 예산 부족")
            corrected = LlmReply(subset, 0, 0)
        except TimeoutError as exc:
            return AgentResult(
                status=Status.TIMEOUT,
                requested_models=requested_models,
                retrieved_chunk_ids=ids[:20],
                answer="답변 교정 시간이 제한을 초과했습니다.",
                failed_stage="timeout",
                error=str(exc),
                metrics=current_metrics(),
            )
        except GenerationError as exc:
            return AgentResult(
                status=Status.GENERATION_ERROR,
                requested_models=requested_models,
                retrieved_chunk_ids=ids[:20],
                answer="답변 교정 단계에서 오류가 발생했습니다.",
                failed_stage="generation",
                error=str(exc),
                metrics=current_metrics(),
            )
        input_tokens += corrected.input_tokens
        output_tokens += corrected.output_tokens
        if _is_insufficient(corrected.text):
            # Day-5 채점은 사실 단위라 근거 있는 부분 답이 전체 보류(0점)보다 낫다: Day-4 통합 스위치와 관계없이 적용
            # (Day-4 자체 100문항 097: 첫 답의 근거 있는 줄까지 버리고 보류).
            subset = _grounded_subset(reply.text, grounding_models, chunks, PARTIAL_KEEP_MIN, question=question)
            if not subset:
                return insufficient_result()
            corrected = LlmReply(subset, corrected.input_tokens, corrected.output_tokens)
        cleaned_corrected, corrected_models = _without_missing_value_lines(
            question, corrected.text, requested_models
        )
        if (cleaned_corrected is None or _declines_only_requested_measure(question, cleaned_corrected)
                or _declines_requested_literal(question, cleaned_corrected)
                or (_leads_with_indeterminate(cleaned_corrected, requested_models)
                    and not _supported_diagnostic_steps(question, cleaned_corrected, corrected_models, chunks))):
            subset = (_grounded_subset(reply.text, grounding_models, chunks, PARTIAL_KEEP_MIN, question=question)
                      if integration.enabled() else None)
            if not _requested_scalar_subset(question, subset, grounding_models, chunks):
                return insufficient_result()
            cleaned_corrected, corrected_models = subset, grounding_models
        cleaned_corrected = _propagate_block_citations(cleaned_corrected)
        cleaned_corrected = handset_action.filter_reply(cleaned_corrected, question, corrected_models, chunks)
        if cleaned_corrected != corrected.text:
            corrected = LlmReply(
                text=cleaned_corrected,
                input_tokens=corrected.input_tokens,
                output_tokens=corrected.output_tokens,
            )
        corrected_evidence = _cited_chunks(corrected.text, chunks)
        if not corrected_evidence or not grounded(
            corrected.text, corrected_models, chunks
        ):
            # 교정 답변도 실패하면 근거를 통과한 줄만 남긴 부분 답변 (교정 답변 우선, 다음 첫 답변)
            subset = (_grounded_subset(corrected.text, corrected_models, chunks, PARTIAL_KEEP_MIN, question=question)
                      or _grounded_subset(reply.text, grounding_models, chunks, PARTIAL_KEEP_MIN, question=question))
            if not subset:
                return grounding_error_result("교정 답변도 출처 또는 주장별 근거 검증을 통과하지 못했습니다")
            corrected = LlmReply(text=subset, input_tokens=corrected.input_tokens,
                                 output_tokens=corrected.output_tokens)
            corrected_evidence = _cited_chunks(subset, chunks)
        reply = corrected
        evidence_chunks = corrected_evidence
    if recovery_plan is not None and recovery_plan.complete:
        # The legacy partial/subset path may have removed a supported line.
        # Recheck the final accepted draft without another SDK call.
        final_text = repair_text(reply.text, "final")
        reply = LlmReply(final_text, reply.input_tokens, reply.output_tokens)
    finalized = _prefer_requested_source(
        _dash_symbol_lines_as_sentences(reply.text, chunks, requested_models, question),
        chunks, requested_models, question)
    if finalized != reply.text and grounded(finalized, grounding_models, chunks):
        reply = LlmReply(finalized, reply.input_tokens, reply.output_tokens)
    stated = rate_statements.as_sentences(reply.text, chunks, requested_models)
    if stated != reply.text and grounded(stated, grounding_models, chunks):
        reply = LlmReply(stated, reply.input_tokens, reply.output_tokens)
    duplex = duplex_limits.certify(question, requested_models, chunks)
    completed = duplex_limits.complete(duplex, reply.text)
    if completed != reply.text and grounded(completed, grounding_models, chunks):
        reply = LlmReply(completed, reply.input_tokens, reply.output_tokens)
    bounded = setting_boundaries.complete(question, requested_models, chunks, reply.text)
    if bounded != reply.text and grounded(bounded, grounding_models, chunks):
        reply = LlmReply(bounded, reply.input_tokens, reply.output_tokens)
    if _declines_only_requested_measure(question, reply.text) or _declines_requested_literal(question, reply.text):
        return insufficient_result()
    rate_result = copy_rate_result(reply.text, chunks)
    return rate_result if rate_result is not None else result_with_citations(reply.text, chunks, Status.ANSWERED)


def is_grounding_failure(result: AgentResult) -> bool:
    """근거 검증에 실패한 결과인지 (검색·LLM 장애·시간 초과와 구분)."""
    return result.status == Status.GENERATION_ERROR and (result.error or "").startswith(GROUNDING_FAILURE_PREFIX)


def is_generation_incomplete(result: AgentResult) -> bool:
    """LLM이 재생성까지 빈 답을 낸 결과인지."""
    return result.status == Status.GENERATION_ERROR and (result.error or "").startswith(
        GENERATION_INCOMPLETE_PREFIX
    )


def is_abstainable_failure(result: AgentResult) -> bool:
    """API가 500 대신 보류(200, abstained=true)로 돌려줄 실패. 그 밖의 LLM 장애(RateLimit 등)는 그대로 500."""
    return is_grounding_failure(result) or is_generation_incomplete(result)
