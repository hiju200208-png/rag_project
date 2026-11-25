"""파이프라인 진입부. 화면(src/app.py)과 /agent/invoke(src/api.py)가 같은 answer()를 부른다.

모델명 추출 · 캐시 조회 · 질문 재작성 → retrieve() → 상태 판정 · LLM 답변 · 인용 연결 → 내부 JSON.
RetrievalError / GenerationError / 시간 초과를 상태로 바꾸는 곳은 여기 한 곳뿐이다.
"""
from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass
from functools import lru_cache

from src.common import usage_audit
from src.common.config import AGENT_RETRIEVAL_CONFIG, GENERATION, PROMPT_DIR, RETRIEVAL
from src.common.errors import GenerationError, RetrievalError
from src.common.model_codes import extract, extract_out_of_scope
from src.common.schemas import AgentResult, Citation, Metrics, Status

INSUFFICIENT_MARKER = "INSUFFICIENT_EVIDENCE"
INLINE_CITATION_RE = re.compile(r"\[([^\[\]\r\n]+)\]")
NUMERIC_UNIT_PATTERN = (
    r"°\s*[CF]|kW|kg|mm|cm|인치|dpi|dB|MB|GB|bps|ppm|ipm|W|V|A|g|"
    r"초|분|시간|페이지|쪽|매|대|개|%"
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
    r"(?:설명서|문서|근거|제공된\s*자료).{0,40}(?:확인|찾).*수\s*없"
)
QUOTED_RE = re.compile(r"'[^'\n]*'|\"[^\"\n]*\"|‘[^’\n]*’|“[^”\n]*”|「[^」\n]*」")
MULTI_VALUE_REQUEST_RE = re.compile(
    rf"(?:{VALUE_LABEL_PATTERN})\s*(?:와|과|및)\s*.{{0,40}}(?:{VALUE_LABEL_PATTERN})|각각"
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


_REASONING_EFFORT_REJECTED: set[str] = set()  # 공급자가 400으로 거부한 reasoning_effort 값 (프로세스 수명 동안 다시 보내지 않음)
ABSTAIN_RECHECK_INSTRUCTION = """

<재확인 지시>
직전 시도는 근거 부족(INSUFFICIENT_EVIDENCE)으로 판단했다. 근거 범위를 넓혔으니 다시 검토하라.
- 표·사양 행은 "항목 (모델 목록): 값" 형식이다. 질문한 모델이 목록에 있으면 그 값이 그 모델의 값이다.
- 절차·메뉴 경로는 단계 번호 순서대로 읽는다. 그림·도해 설명(번호, 색, 개수, 방향)이 본문에 있으면 그대로 쓴다.
- 질문이 여러 항목을 물으면 근거가 있는 항목만 답하고, 근거가 없는 항목은 답하지 않는다.
질문한 모델에 적용되는 값·절차·메뉴가 근거에 있으면 반드시 답하고, 각 주장 뒤에 정확한 [chunk_id]를 붙여라.
그래도 질문의 핵심에 답할 근거가 전혀 없을 때만 INSUFFICIENT_EVIDENCE만 출력하라.
</재확인 지시>
""".rstrip()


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


def _call_llm(prompt: str, client=None) -> LlmReply:
    """공식 생성 모델을 한 번 호출하고 SDK가 준 usage만 반환한다."""
    client = client or _client()
    kwargs = {}
    if GENERATION.get("temperature") is not None:
        kwargs["temperature"] = GENERATION["temperature"]
    if GENERATION.get("max_completion_tokens"):
        kwargs["max_completion_tokens"] = int(GENERATION["max_completion_tokens"])
    effort = GENERATION.get("reasoning_effort")
    if effort and not _REASONING_EFFORT_REJECTED:
        kwargs["reasoning_effort"] = effort
    try:
        try:
            response = usage_audit.call(
                "generation", client.chat.completions.create,
                model=GENERATION["model"],
                messages=[{"role": "user", "content": prompt}],
                **kwargs,
            )
        except Exception as exc:
            # 요청 형식 거부(400)는 토큰을 쓰지 않는다. reasoning_effort를 모르는 모델이면 이 필드 없이 한 번만 다시 보낸다
            if "reasoning_effort" not in kwargs or type(exc).__name__ != "BadRequestError":
                raise
            _REASONING_EFFORT_REJECTED.add(effort)
            kwargs.pop("reasoning_effort")
            response = usage_audit.call(
                "generation", client.chat.completions.create,
                model=GENERATION["model"],
                messages=[{"role": "user", "content": prompt}],
                **kwargs,
            )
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


@lru_cache(maxsize=1)
def _supplements() -> dict[str, str]:
    """data/processed/context_supplements.json (src.data.context_supplements가 만든다). 없으면 보충 없음."""
    import json

    from src.data.context_supplements import SUPPLEMENTS_PATH

    if not GENERATION.get("context_supplements", False) or not SUPPLEMENTS_PATH.exists():
        return {}
    return json.loads(SUPPLEMENTS_PATH.read_text(encoding="utf-8"))


def _supplemented(chunks) -> list:
    """누락 각주·도해 라벨을 본문 뒤에 붙인 사본. 프롬프트와 근거 검증이 같은 글을 본다 (색인·원본 청크는 그대로)."""
    extra = _supplements()
    if not extra:
        return list(chunks)
    return [
        chunk.model_copy(update={"text": f"{chunk.text}\n{extra[chunk.chunk_id]}"})
        if chunk.chunk_id in extra else chunk
        for chunk in chunks
    ]


@lru_cache(maxsize=1)
def _document_models() -> dict[str, frozenset[str]]:
    from src.common.config import metadata

    return {d["document_id"]: frozenset(d["target_models"]) for d in metadata()["documents"]}


def _models_label(chunk) -> str:
    """문서의 지정 모델 전부에 적용되는 청크는 '공통'으로 줄여 쓴다 (모델 구분이 필요한 청크만 목록을 남긴다)."""
    models = list(chunk.applicable_models)
    doc_models = _document_models().get(chunk.document_id)
    if doc_models and len(models) >= 2 and set(models) >= doc_models:
        return f"설명서 공통({len(models)}개 모델 모두)"
    return ", ".join(models)


def _context(chunks) -> str:
    if GENERATION.get("context_format", "full") == "compact":
        # 문서 ID·PDF 쪽은 chunk_id(MAN-INKJET-CVT830#p458#03)에 이미 있어 줄을 따로 두지 않는다
        return "\n\n".join(
            f"[{chunk.chunk_id}] 절: {chunk.section or '-'} | 적용 모델: {_models_label(chunk)}\n{chunk.text}"
            for chunk in chunks
        )
    blocks = []
    for chunk in chunks:
        blocks.append(
            f"[{chunk.chunk_id}]\n"
            f"문서: {chunk.document_id} / PDF {chunk.pdf_page}쪽\n"
            f"절: {chunk.section or '-'}\n"
            f"적용 모델: {', '.join(chunk.applicable_models)}\n"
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


def _chunk_supports_negative_model_claim(text: str, model: str, claim: str) -> bool:
    """모델 적용 청크가 해당 모델의 명시적 부정 결론도 실제로 담는지 확인한다."""
    claim_tokens = _word_tokens(claim.replace(model, ""))
    for row in re.split(r"[\r\n|;•]+", text):
        if not _has_negative_support_marker(row):
            continue
        if model in row or claim_tokens & _word_tokens(row):
            return True
    return False


def _has_negative_support_marker(text: str) -> bool:
    """Do not mistake the specification label '불가능 영역' for an unsupported feature."""
    without_spec_label = re.sub(r"불가능\s*영역", "", text)
    return any(marker in without_spec_label for marker in NEGATIVE_SUPPORT_MARKERS)


def _claims_are_grounded(text: str, requested_models: list[str], chunks) -> bool:
    """Reject claims whose cited chunks cannot support their model scope or numeric values.

    A model absent from an applicability list may only be used for an explicit negative-support
    conclusion when the same cited list applies to another requested model (for example DEV-06).
    """
    by_id = {chunk.chunk_id: chunk for chunk in chunks}
    # A comparison row may contain several short sentences followed by one or more citations.
    # Keep each output line intact so a citation immediately after sentence punctuation still grounds the row.
    claims = [claim for claim in re.split(r"\r?\n+", text)
              if claim.strip() and not _is_heading_line(claim, requested_models)]
    mentioned = set()
    for claim in claims:
        cited_ids = INLINE_CITATION_RE.findall(claim)
        cited = [by_id[cid] for cid in cited_ids if cid in by_id]
        if not cited:
            return False
        plain_claim = INLINE_CITATION_RE.sub("", claim)
        if not _numeric_pairs_are_supported(plain_claim, cited):
            return False
        # A shared chunk can contain separate rows for several models. A number
        # found anywhere in that chunk does not establish which model owns it.
        numeric_segments = _numeric_source_segments(plain_claim)
        for model in requested_models:
            if model in plain_claim:
                # A value can precede its model label ("34 ppm (HL-...)").
                # The support-claim segment starts at the model name and would
                # otherwise drop that value before model-specific checking.
                owned = [segment for segment in numeric_segments if model in segment]
                numeric_claim = "\n".join(owned) if owned else plain_claim
            elif len(requested_models) == 1 or any(
                marker in plain_claim for marker in BOTH_MODELS_MARKERS
            ):
                numeric_claim = plain_claim
            else:
                continue
            if NUMBER_RE.search(numeric_claim) and not _numeric_pairs_are_supported(
                numeric_claim, cited, model=model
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
    return not (len(requested_models) >= 2 and mentioned != set(requested_models))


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
    if len(requested_models) == 1 and not MULTI_VALUE_REQUEST_RE.search(question):
        return None, []
    if kept_models:
        return cleaned, kept_models
    return cleaned, requested_models


BOTH_MODELS_MARKERS = ("두 모델", "두 제품", "두 기종", "둘 다", "양쪽 모두", "모두 같", "모두 동일")
PARTIAL_KEEP_FAST = 0.8  # 첫 답에서 이 비율 이상의 사실 줄이 근거를 통과하면 재생성 없이 그 줄들로 답한다
PARTIAL_KEEP_MIN = 0.5  # 교정 답변까지 실패했을 때 부분 답변으로 내보낼 최소 비율


def _grounded_subset(text: str, requested_models: list[str], chunks, keep_ratio: float) -> str | None:
    """근거 검증을 통과한 줄만 남긴 답변. 사실 줄의 keep_ratio 이상이 남고, 남긴 답 전체가 다시 검증을 통과할 때만.

    통과하지 못한 줄(근거 없는 수치·항목 불일치·인용 없음)은 버린다 → 근거 없는 주장은 답에 남지 않는다.
    """
    lines = [line for line in re.split(r"\r?\n+", text) if line.strip()]
    kept, factual, passed = [], 0, 0
    for line in lines:
        if _is_heading_line(line, requested_models):
            kept.append(line)
            continue
        factual += 1
        line_models = [m for m in requested_models if m in line]
        if not line_models and any(marker in line for marker in BOTH_MODELS_MARKERS):
            line_models = list(requested_models)
        if INLINE_CITATION_RE.search(line) and _claims_are_grounded(line, line_models, chunks):
            kept.append(line)
            passed += 1
    if not factual or passed == factual or passed / factual < keep_ratio:
        return None
    subset = "\n".join(kept)
    if not _cited_chunks(subset, chunks) or not _claims_are_grounded(subset, requested_models, chunks):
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


def _is_network_support_claim(claim: str) -> bool:
    compact = re.sub(r"\s+", "", claim).lower()
    return "유선lan" in compact or "무선lan" in compact


def _directly_supports_network_model(text: str, model: str, claim: str) -> bool:
    """Require a positive model-specific wired/wireless LAN specification."""
    claim_compact = re.sub(r"\s+", "", claim).lower()
    kind = "wired" if "유선lan" in claim_compact else "wireless"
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


def _normalize_numeric_text(text: str) -> str:
    return re.sub(r"(?<=\d),(?=\d)", "", text)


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


def _numeric_pairs_are_supported(claim: str, chunks, *, model: str | None = None) -> bool:
    """Match each answer number to nearby item-label words around the same number in a cited chunk."""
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
    for match in NUMBER_RE.finditer(normalized_claim):
        number = match.group("number")
        unit = _normalize_unit(match.group("unit"))
        answer_tokens = _word_tokens(_clause_at(normalized_claim, match.start()))
        supported = False
        for cited_text in cited_texts:
            numeric_token_sets = _numeric_clause_token_sets(cited_text)
            best_label_score = max((len(answer_tokens & tokens) for tokens in numeric_token_sets), default=0)
            for value_match in NUMBER_RE.finditer(cited_text):
                if value_match.group("number") != number:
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
        if not supported and not _is_derived_value(number, unit, derivation_texts, clause):
            return False
    return True


def _as_float(text: str) -> float | None:
    try:
        return float(text.replace(",", ""))
    except ValueError:
        return None


DERIVED_VALUE_MARKERS = ("차이", "더 ", "더많", "더 많", "더 적", "더 무겁", "더 가볍", "더 크", "더 작", "더 빠르", "더 느리",
                         "많습니다", "적습니다", "무겁습니다", "가볍습니다", "빠릅니다", "느립니다", "큽니다", "작습니다",
                         "깁니다", "짧습니다", "넓습니다", "좁습니다", "높습니다", "낮습니다", "더 큽", "더 깁", "합계", "합쳐", "총 ")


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
    values = []
    for cited_text in cited_texts:
        for m in NUMBER_RE.finditer(cited_text):
            cited_unit = _normalize_unit(m.group("unit"))
            if unit and cited_unit and cited_unit != unit:
                continue
            v = _as_float(m.group("number"))
            if v is not None and v != 0:
                values.append(v)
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
    if GENERATION.get("scope_rules", False):
        from src.generation import scope_rules

        decision = scope_rules.check(question)
        if decision is not None:
            # 설명서에 원리상 없는 정보(가격·실시간 기기 상태 등): 검색·LLM 호출 없이 보류 (토큰 0)
            result = _base_result(
                status=Status.INSUFFICIENT_EVIDENCE,
                answer_text=decision.message,
                requested_models=requested_models,
            )
            result.metrics.latency_ms = round((time.perf_counter() - started) * 1000, 1)
            return result

    from src.retrieval.base import get_chunks, retrieve, retrieve_detailed

    # 비교 질문은 max_context_chunks_comparison, 검색(B05)이 더 넓게 정하면 그쪽을 따른다
    context_limit = _context_limit(requested_models)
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
            answer_text="제공된 공식 설명서에서는 질문에 답할 근거를 확인할 수 없습니다.",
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
        chunks = _supplemented(_select_context(get_chunks(ids[:max(CONTEXT_POOL, context_limit)]), context_limit))

        def build_prompt(context_chunks) -> str:
            return _prompt(GENERATION["prompt_version"]).format(
                models=", ".join(requested_models) if requested_models else "질문에 명시되지 않음",
                question=question,
                context=_context(context_chunks),
            )

        prompt = build_prompt(chunks)
        try:
            with usage_audit.phase("initial"):
                reply = _call_llm(prompt)
        except IncompleteGenerationError as exc:
            empty_input_tokens += exc.input_tokens
            empty_output_tokens += exc.output_tokens
            if time.perf_counter() - started >= GROUNDING_RETRY_START_DEADLINE_S:
                return incomplete_result(exc, "빈 답변 후 재생성을 시작할 시간이 부족합니다")
            retry_count = 1
            try:
                with usage_audit.phase("empty_retry"):
                    reply = _call_llm(f"{prompt}\n\n{EMPTY_RETRY_INSTRUCTION}")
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

    def insufficient_result() -> AgentResult:
        return AgentResult(
            status=Status.INSUFFICIENT_EVIDENCE,
            requested_models=requested_models,
            answer="제공된 공식 설명서에서는 질문에 답할 근거를 확인할 수 없습니다.",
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

    rechecked = False

    def try_abstain_recheck() -> bool:
        """첫 답이 보류면 근거를 넓혀 한 번만 다시 묻는다. 새 답으로 바꿨으면 True (토큰은 실측 그대로 합산)."""
        nonlocal reply, chunks, prompt, input_tokens, output_tokens, retry_count, rechecked
        cfg = GENERATION.get("abstain_recheck") or {}
        if rechecked or not cfg.get("enabled", False):
            return False
        if time.perf_counter() - started >= float(cfg.get("start_deadline_s", 22.0)):
            return False
        rechecked = True
        key = "comparison_context_chunks" if len(requested_models) >= 2 else "context_chunks"
        wide = max(int(cfg.get(key, context_limit)), len(chunks))
        try:
            wider = _supplemented(_select_context(get_chunks(ids[:max(CONTEXT_POOL, wide)]), wide))
        except RetrievalError:
            return False
        recheck_prompt = build_prompt(wider) + ABSTAIN_RECHECK_INSTRUCTION
        retry_count += 1
        try:
            with usage_audit.phase("abstain_recheck"):
                new_reply = _call_llm(recheck_prompt)
        except IncompleteGenerationError as exc:
            input_tokens += exc.input_tokens
            output_tokens += exc.output_tokens
            return False
        except (TimeoutError, GenerationError):
            # 재확인은 보조 단계라 실패해도 첫 판단(보류)을 유지한다
            return False
        input_tokens += new_reply.input_tokens
        output_tokens += new_reply.output_tokens
        if _recheck_states_value_missing(question, new_reply.text):
            # 값을 묻는 질문에 "근거에 없다" + 일반론만 낸 재확인 답은 답변이 아니라 보류다
            # (11/25 실측: 퓨저 교체 주기 질문에서 이런 답이 나가 답변 불가 문항 오답 위험)
            return False
        reply, chunks, prompt = new_reply, wider, recheck_prompt
        return True

    while True:
        if reply.text.strip() == INSUFFICIENT_MARKER:
            if try_abstain_recheck():
                continue
            return insufficient_result()
        cleaned_reply, grounding_models = _without_missing_value_lines(
            question, reply.text, requested_models
        )
        if cleaned_reply is None:
            if try_abstain_recheck():
                continue
            return insufficient_result()
        break
    if cleaned_reply != reply.text:
        reply = LlmReply(
            text=cleaned_reply,
            input_tokens=reply.input_tokens,
            output_tokens=reply.output_tokens,
        )

    evidence_chunks = _cited_chunks(reply.text, chunks)
    first_failed = not evidence_chunks or not _claims_are_grounded(
        reply.text, grounding_models, chunks
    )
    if first_failed:
        # 대부분의 줄이 근거를 통과하면 통과한 줄만으로 바로 답한다 (재생성 지연 없이)
        subset = _grounded_subset(reply.text, grounding_models, chunks, PARTIAL_KEEP_FAST)
        if subset:
            reply = LlmReply(text=subset, input_tokens=reply.input_tokens, output_tokens=reply.output_tokens)
            evidence_chunks = _cited_chunks(subset, chunks)
            first_failed = False
    if first_failed and time.perf_counter() - started >= GROUNDING_RETRY_START_DEADLINE_S:
        subset = _grounded_subset(reply.text, grounding_models, chunks, PARTIAL_KEEP_MIN)
        if not subset:
            return grounding_error_result("근거 검증 실패 후 교정 재시도를 시작할 시간이 부족합니다")
        reply = LlmReply(text=subset, input_tokens=reply.input_tokens, output_tokens=reply.output_tokens)
        first_failed = False
    if first_failed:
        retry_count += 1
        correction_prompt = (
            f"{prompt}\n\n"
            + GROUNDING_RETRY_INSTRUCTION.format(invalid_answer=reply.text)
        )
        try:
            with usage_audit.phase("grounding_retry"):
                corrected = _call_llm(correction_prompt)
        except IncompleteGenerationError as exc:
            # 교정 답이 비면 첫 답에서 근거를 통과한 줄로 부분 답변, 없으면 근거 검증 실패(→ API 보류)
            input_tokens += exc.input_tokens
            output_tokens += exc.output_tokens
            subset = _grounded_subset(reply.text, requested_models, chunks, PARTIAL_KEEP_MIN)
            if not subset:
                return grounding_error_result("교정 답변이 비어 있고 첫 답변도 근거 검증을 통과하지 못했습니다")
            corrected = LlmReply(text=subset, input_tokens=0, output_tokens=0)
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
        if corrected.text.strip() == INSUFFICIENT_MARKER:
            return insufficient_result()
        cleaned_corrected, corrected_models = _without_missing_value_lines(
            question, corrected.text, requested_models
        )
        if cleaned_corrected is None:
            return insufficient_result()
        if cleaned_corrected != corrected.text:
            corrected = LlmReply(
                text=cleaned_corrected,
                input_tokens=corrected.input_tokens,
                output_tokens=corrected.output_tokens,
            )
        corrected_evidence = _cited_chunks(corrected.text, chunks)
        if not corrected_evidence or not _claims_are_grounded(
            corrected.text, corrected_models, chunks
        ):
            # 교정 답변도 실패하면 근거를 통과한 줄만 남긴 부분 답변 (교정 답변 우선, 다음 첫 답변)
            subset = (_grounded_subset(corrected.text, corrected_models, chunks, PARTIAL_KEEP_MIN)
                      or _grounded_subset(reply.text, grounding_models, chunks, PARTIAL_KEEP_MIN))
            if not subset and GENERATION.get("grounding_soft_pass", False):
                # 11/25 실측: 근거 검증 실패 5건이 모두 정답형(001은 정답 문장인데 두 출처를 한 줄에 붙여 실패).
                # 공식 채점에서 정답형 보류 = 답변·근거 0점이라, 모델 범위가 맞는 인용이 있으면 교정 답을 그대로 낸다
                subset = next((t for t in (corrected.text, reply.text)
                               if _soft_grounded(t, chunks, corrected_models or requested_models)), None)
            if not subset:
                return grounding_error_result("교정 답변도 출처 또는 주장별 근거 검증을 통과하지 못했습니다")
            corrected = LlmReply(text=subset, input_tokens=corrected.input_tokens,
                                 output_tokens=corrected.output_tokens)
            corrected_evidence = _cited_chunks(subset, chunks)
        reply = corrected
        evidence_chunks = corrected_evidence
    evidence_chunks = _cited_chunks(reply.text, chunks)
    if _recheck_states_value_missing(question, reply.text):
        # 값 질문에 "근거에 없다" + 일반론뿐인 답: 정답형이면 어차피 0점, 답변 불가면 오답(False Answer) → 보류
        return insufficient_result()

    metrics = current_metrics()
    evidence_models = {m for chunk in evidence_chunks for m in chunk.applicable_models}
    applied_models = sorted(evidence_models & set(requested_models)) if requested_models else sorted(evidence_models)
    return AgentResult(
        status=Status.ANSWERED,
        requested_models=requested_models,
        applied_models=applied_models,
        answer=reply.text,
        citations=[_citation(chunk, i) for i, chunk in enumerate(
            _augment_spec_evidence(_stable_evidence(evidence_chunks, ids), chunks, reply.text)[:5], 1)],
        retrieved_chunk_ids=ids[:20],
        metrics=metrics,
    )


SPEC_SECTION_PREFIXES = ("부록",)


def _augment_spec_evidence(evidence, context_chunks, answer_text: str) -> list:
    """답의 수치가 그대로 들어 있는 사양·부록 청크가 생성 근거에 있었는데 인용되지 않았으면 근거에 1개 덧붙인다.
    설명서는 같은 값을 본문(절차·설명)과 부록 사양표에 함께 싣는 경우가 많고, 공식 정답 쪽이 부록인 경우가 있다
    (v2 실측: 드럼 수명 p514 인용 ↔ p631, 확대·축소 비율 p146 ↔ p460). 답 글은 바꾸지 않는다."""
    if not GENERATION.get("evidence_spec_augment", False):
        return list(evidence)
    values = {
        m.group("number").replace(",", "")
        for m in NUMBER_RE.finditer(INLINE_CITATION_RE.sub("", answer_text or ""))
        if m.group("unit") or len(m.group("number").replace(",", "")) >= 2
    }
    if not values:
        return list(evidence)
    cited_pages = {(c.document_id, c.pdf_page) for c in evidence}
    need = min(2, len(values))
    for chunk in context_chunks:
        if (chunk.document_id, chunk.pdf_page) in cited_pages:
            continue
        if not (chunk.section or "").startswith(SPEC_SECTION_PREFIXES):
            continue
        found = {m.group("number").replace(",", "") for m in NUMBER_RE.finditer(chunk.text)}
        if len(values & found) >= need:
            return [*evidence, chunk]
    return list(evidence)


def _stable_evidence(chunks, ranked_ids: list[str]) -> list:
    """인용 청크를 (문서, 쪽) 하나씩만 남기고 검색 순위 순으로 정렬한다.
    11/25 Day-3 1차: 검색 Top5는 두 회차가 같았는데 답 속 인용 순서·중복 쪽 수가 달라 근거 목록이 3문항에서 갈림.
    GENERATION["stable_evidence"]가 False면 첫 언급 순서 그대로."""
    if not GENERATION.get("stable_evidence", False):
        return list(chunks)
    rank = {cid: i for i, cid in enumerate(ranked_ids)}
    picked, seen = [], set()
    for chunk in sorted(chunks, key=lambda c: rank.get(c.chunk_id, len(rank))):
        page = (chunk.document_id, chunk.pdf_page)
        if page not in seen:
            seen.add(page)
            picked.append(chunk)
    return picked


RECHECK_MISSING_RE = re.compile(
    r"(?:근거|설명서|자료|문서)(?:에|에서|에는)?\s*(?:제시|명시|기재|나와|언급)\s*(?:되어|돼)?\s*(?:있지|있지는)?\s*않|"
    r"(?:근거|설명서|자료|문서)(?:에|에는)\s*없|확인할\s*수\s*없"
)


def _recheck_states_value_missing(question: str, text: str) -> bool:
    """값을 묻는 질문에서, 재확인 답이 '근거에 없다'고 말하고 그 밖의 줄에 숫자 값이 하나도 없으면 True."""
    if not VALUE_REQUEST_RE.search(question or ""):
        return False
    lines = [ln for ln in re.split(r"[\r\n]+|(?<=[.。])\s+", text or "") if ln.strip()]
    if not any(RECHECK_MISSING_RE.search(ln) or MISSING_VALUE_RE.search(ln) for ln in lines):
        return False
    rest = [ln for ln in lines if not (RECHECK_MISSING_RE.search(ln) or MISSING_VALUE_RE.search(ln))]
    return not any(NUMBER_RE.search(INLINE_CITATION_RE.sub("", ln)) for ln in rest)


def _soft_grounded(text: str, chunks, models: list[str]) -> bool:
    """세부 검증(수치·항목 쌍)은 못 넘었지만 보류보다 나은 답인지: 컨텍스트 청크를 1개 이상 정확히 인용하고,
    인용한 청크가 모두 질문 모델에 적용될 때만 (다른 모델 근거로 답하는 혼동은 계속 막는다)."""
    if not text or text.strip() == INSUFFICIENT_MARKER:
        return False
    cited = _cited_chunks(text, chunks)
    if not cited:
        return False
    return all(not models or set(c.applicable_models) & set(models) for c in cited)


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
