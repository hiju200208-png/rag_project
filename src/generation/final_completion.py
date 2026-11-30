"""FINAL 완결성 보완: 답이 질문의 일부 항목을 빠뜨렸으면 넓은 근거에서 빠진 항목만 채운다 (기본 OFF).

FINAL(11/30, 공지 #742)은 토큰 가산·감점이 없고 답변·근거 품질과 2회 재현성만 평가한다.
1~5일차 종합 60문항 × 2회 실측에서 감점의 약 40%가 "부분 답"이었다. 질문이 두세 가지를 묻는데
한 가지 항목이 답에서 통째로 빠지는 경우다 (예: 두 모델 중 한 모델 값, 브로슈어 + 설명서 중 한쪽,
합계는 답하고 남는 허용 중량은 누락).

기본 켜짐 (FINAL 재배포 때 환경 변수를 깜빡해도 적용되도록). RAG_FINAL_COMPLETION=0이면 끈다.
실측 (1~5일차 종합 두 세트 115문항 × 2회, B = main + #133 기준): 문항별 2회 최솟값 평균 80.3 → 81.7,
두 회 만점 80 → 85, 정상 보류 15/20 그대로, 부당 보류 10 → 9, 최대 응답 20.8초, 토큰/문항 약 2배.

동작 (이미 답한 결과에만):
1. 검색 순위 상위 근거(기본 12개)와 현재 답을 주고, 질문이 묻는 항목 중 답에 없는 것만 새 줄로 쓰게 한다.
2. 새 줄은 기존 주장별 근거 검증(_claims_are_grounded)을 한 줄씩 통과한 것만 답 끝에 붙인다.
   "확인되지 않습니다"류 줄, 기존 줄과 같은 내용은 버린다.
3. 보류·오류 결과는 건드리지 않는다 → 정보 없는 문항의 정상 보류는 그대로 유지된다.
"""
from __future__ import annotations

import os
import re
import time

COMPLETION_INSTRUCTION = """당신은 Brother 프린터 공식 문서 기반 기술지원 답변을 점검합니다.

[질문]
{question}

[현재 답변]
{answer}

[근거 목록] (각 항목의 [ID]를 인용에 그대로 씁니다)
{context}

할 일:
- 질문이 묻는 항목(모델별 값, 문서별 값, 각 단계, 계산 결과 등)을 하나씩 확인합니다.
- 현재 답변에 이미 있는 항목은 다시 쓰지 않습니다.
- 현재 답변에 빠진 항목이 있고, 그 내용이 근거 목록에 명시돼 있을 때만 그 항목을 새 줄로 씁니다.
- 각 줄은 "- "로 시작하는 완전한 한국어 문장이고, 줄 끝에 근거 ID를 [ID] 형식으로 붙입니다.
- 계산이 필요하면 근거 값과 질문의 값만 써서 식과 결과를 함께 적습니다.
- 근거 목록에 없는 내용은 추측하지 말고 쓰지 않습니다.
- 빠진 항목이 없거나 근거가 없으면 정확히 "없음" 한 단어만 출력합니다."""

MISSING_MARKERS = ("확인되지 않", "확인할 수 없", "근거가 없", "명시되어 있지 않", "알 수 없", "제공된 근거")


def enabled() -> bool:
    return os.environ.get("RAG_FINAL_COMPLETION", "1") != "0"


def _limit() -> int:
    try:
        return max(5, int(os.environ.get("RAG_FINAL_COMPLETION_CONTEXT", "12")))
    except ValueError:
        return 12


def _normalize(line: str) -> str:
    return re.sub(r"\[[^\]]+\]|[\s*`'\"‘’“”()\[\]·,.:：-]", "", line)


def complete(question: str, result, *, requested_models: list[str], deadline_s: float = 28.0):
    """이미 답한 AgentResult에 빠진 항목 줄을 덧붙인 새 결과를 돌려준다. 실패하면 원래 결과 그대로."""
    from src.common.schemas import Status
    from src.generation import answer as core
    from src.retrieval.base import get_chunks

    if result.status != Status.ANSWERED or not (result.answer or "").strip():
        return result
    started = time.perf_counter()
    ranked_ids = list(dict.fromkeys(result.retrieved_chunk_ids))
    cited_ids = [c.chunk_id for c in result.citations]
    wanted = list(dict.fromkeys(cited_ids + ranked_ids[: _limit()]))
    try:
        chunks = [c for c in get_chunks(wanted) if c is not None]
    except Exception:
        return result
    if not chunks:
        return result
    by_id = {c.chunk_id: c for c in chunks}
    context = core._context(chunks, requested_models=tuple(requested_models))
    prompt = COMPLETION_INSTRUCTION.format(question=question, answer=result.answer, context=context)
    try:
        reply = core._call_llm(prompt)
    except Exception:
        return result
    result.metrics.input_tokens += reply.input_tokens
    result.metrics.output_tokens += reply.output_tokens
    text = (reply.text or "").strip()
    if not text or text.startswith("없음") or time.perf_counter() - started > deadline_s:
        return result

    def grounded(line: str) -> bool:
        # 새 줄 하나를 그 줄이 말하는 모델 기준으로 검증한다. 두 모델 질문에서 빠진 모델 한 줄은
        # 질문 모델 전체로 보면 "모든 모델 언급" 조건에 걸리므로, 줄에 적힌 모델만 범위로 쓴다.
        cited = [by_id[cid] for cid in dict.fromkeys(core.INLINE_CITATION_RE.findall(line)) if cid in by_id]
        models = [m for m in requested_models if m in line]
        return bool(cited) and core._claims_are_grounded(line, models, cited, question=question)

    merged = result.answer.rstrip()
    existing = {_normalize(line) for line in merged.splitlines() if line.strip()}
    added: list[str] = []
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith(("-", "•", "*")) or any(m in line for m in MISSING_MARKERS):
            continue
        ids = [cid for cid in dict.fromkeys(core.INLINE_CITATION_RE.findall(line)) if cid in by_id]
        if not ids or _normalize(line) in existing:
            continue
        line = "- " + line.lstrip("-•* ").strip()
        # 기존 주장별 근거 검증(모델 범위·수치·계산)을 통과한 줄만 붙인다
        if not grounded(line):
            continue
        merged = merged + "\n" + line
        added.append(line)
        existing.add(_normalize(line))
    if not added:
        return result
    citations = list(result.citations)
    known = {c.chunk_id for c in citations}
    for line in added:
        for cid in core.INLINE_CITATION_RE.findall(line):
            if cid in by_id and cid not in known:
                citations.append(core._citation(by_id[cid], len(citations) + 1))
                known.add(cid)
    return result.model_copy(update={"answer": merged, "citations": citations})
