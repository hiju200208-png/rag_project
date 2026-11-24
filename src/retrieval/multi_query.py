"""질의 분해 + 적용 범위 (B04-A). B03 QueryAnalysis의 요구사항으로 모델별·항목별·조건별 하위 질의를 만든다.

원래 질의의 검색 결과를 그대로 두고, 하위 질의 결과를 같은 모델 그룹의 목록에 RRF로 **합친다**.
- 정답 위치·모델별 quota를 강제하지 않는다: 하위 질의에서도 관련성이 높게 나온 청크만 자연스럽게 올라온다.
- 하위 질의는 원래 질문 조각(clause)에서 **다른 형제 요구사항의 표지(다른 항목 이름·다른 조건 변형·다른 모델 코드)만 지운** 글이다.
  조건·부정·예외 표현은 지우지 않으므로 그대로 남는다.
- 모델 범위: 요구사항의 model이 있으면 그 모델 필터, 제품군 공통(family_common)이면 같은 설명서의 지정 모델 전체 필터
  (기존 applicable_models 필터 재사용). 모델 미지정 요구사항이 있으면 분해하지 않는다.
- 추가 API 호출 0: 하위 질의의 벡터 검색은 원래 질문의 임베딩을 재사용한다 (BM25·사양 절 목록만 하위 질의 글로).
- 불확실하면(fallback_required, 미지정 모델, 하위 질의 1개 이하, 상한 초과) 계획을 만들지 않는다 = 기존 검색 그대로.

생성·완결성 쪽이 쓸 수 있게 각 하위 질의는 requirement_id·coverage_key·expected_evidence_type을 그대로 가진다.
"""
from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import asdict, dataclass

from src.common.config import metadata
from src.retrieval.hybrid import Hits, rrf
from src.retrieval.query_understanding import QueryAnalysis, Requirement
from src.retrieval.tokenizer import remove_model_codes

VERSION = "mq_v1"
MAX_SUBQUERIES = 6  # 넘으면 분해를 믿지 않고 기존 검색 (검색 시간 상한)
TRIGGER_RELATIONS = {"multi_part", "condition_variants", "model_plus_family_common", "multi_item"}


@dataclass(frozen=True)
class SubQuery:
    requirement_ids: tuple[str, ...]
    coverage_keys: tuple[tuple[str | None, str | None], ...]
    text: str                       # BM25·사양 절 검색에 쓰는 하위 질의 글
    models: tuple[str, ...]         # 적용할 모델 필터
    attach_model: str | None        # 합칠 모델 그룹 (None = 제품군 공통 → 범위가 겹치는 모델 그룹)
    scope_kind: str
    expected_evidence_type: tuple[str, ...]


@dataclass(frozen=True)
class DecompositionPlan:
    version: str
    subqueries: tuple[SubQuery, ...]
    relations: tuple[str, ...]

    def as_dict(self) -> dict:
        return asdict(self)


def family_models(model: str) -> tuple[str, ...]:
    """그 모델의 온라인 사용자 설명서(MAN)가 다루는 지정 모델 전체 (제품군 공통 범위). metadata.json에서만 읽는다."""
    for d in metadata()["documents"]:
        if d.get("kind") != "qsg" and model in d["target_models"]:
            return tuple(d["target_models"])
    return (model,)


def _label_rx(label: str) -> re.Pattern:
    # 더 긴 낱말의 일부("저소음" 안의 "소음")는 지우지 않는다. 뒤에 조사가 붙는 것은 허용
    return re.compile(r"(?<![가-힣A-Za-z0-9])" + r"\s*".join(re.escape(p) for p in label.split()), re.IGNORECASE)


def _strip_once(text: str, label: str) -> str:
    return re.sub(r"\s+", " ", _label_rx(label).sub(" ", text, count=1)).strip()


def _labels(req: Requirement) -> tuple[str | None, str | None]:
    """(항목 이름, 조건 변형). 기능 라벨(function:…)은 질문의 표면 글이 아니라 지우지 않는다."""
    if not req.item:
        return None, None
    item, _, variant = req.item.partition("|")
    item = None if ":" in item or item == "value" else item
    return item, (variant or None)


def _subquery_text(req: Requirement, siblings: list[Requirement], all_models: tuple[str, ...]) -> str:
    text = req.clause
    # 모델 요구사항: 다른 모델 코드를 지운다. 제품군 공통: 특정 모델 코드를 모두 지운다 (범위는 필터가 정함)
    others = [m for m in all_models if m != req.model]
    if others:
        text = remove_model_codes(text, others)
    item, variant = _labels(req)
    if not item and not variant:
        return text  # 기능 라벨만 있는 요구사항은 다른 항목 이름을 지우면 뜻이 사라진다 → 조각 그대로
    for sib in siblings:
        s_item, s_variant = _labels(sib)
        if s_variant and s_variant != variant:
            text = _strip_once(text, s_variant)
        elif not s_variant and s_item and s_item != item and not (item and s_item in item):
            text = _strip_once(text, s_item)
    return text


def plan(analysis: QueryAnalysis | None, filter_models: list[str]) -> DecompositionPlan | None:
    """하위 질의 계획. 분해가 필요 없거나 안전하지 않으면 None (= 기존 검색)."""
    if analysis is None or analysis.fallback_required:
        return None
    if not set(analysis.relation_types) & TRIGGER_RELATIONS:
        return None
    reqs = list(analysis.requirements)
    if any(r.model is None and r.scope_kind != "family_common" for r in reqs):
        return None  # 모델 미지정 요구사항: 범위를 정할 수 없음
    if any(r.model and r.model not in filter_models for r in reqs):
        return None  # 호출자가 준 모델 필터와 다른 모델 요구 → 기존 검색 존중
    by_clause: dict[str, list[Requirement]] = {}
    for r in reqs:
        by_clause.setdefault(r.clause, []).append(r)
    merged: dict[tuple[str, tuple[str, ...]], SubQuery] = {}
    for r in reqs:
        siblings = [s for s in by_clause[r.clause] if s is not r and s.model == r.model]
        text = _subquery_text(r, siblings, analysis.requested_models)
        if r.model:
            models, attach = (r.model,), r.model
        else:
            models, attach = tuple(dict.fromkeys(m for t in filter_models for m in family_models(t))), None
        key = (text, models)
        if key in merged:  # 같은 글·같은 범위 하위 질의는 한 번만 (요구사항 ID만 모은다)
            old = merged[key]
            merged[key] = SubQuery(old.requirement_ids + (r.requirement_id,), old.coverage_keys + (r.coverage_key,),
                                   old.text, old.models, old.attach_model, old.scope_kind,
                                   tuple(dict.fromkeys(old.expected_evidence_type + r.expected_evidence_type)))
        else:
            merged[key] = SubQuery((r.requirement_id,), (r.coverage_key,), text, models, attach, r.scope_kind,
                                   r.expected_evidence_type)
    # 원래 질의와 같은 글·같은 범위의 하위 질의는 원래 목록과 중복이라 뺀다
    original = re.sub(r"\s+", " ", analysis.normalized_query.strip(" ?？!.")).strip()
    subs = [sq for sq in merged.values()
            if not (sq.text.strip(" ?？!.") == original and sq.attach_model is not None and len(filter_models) == 1)]
    if not subs or len(subs) > MAX_SUBQUERIES:
        return None
    return DecompositionPlan(VERSION, tuple(subs), tuple(analysis.relation_types))


SearchFn = Callable[[str, list[str]], Hits]  # (하위 질의 글, 모델 필터) → 순위 목록


def apply(decomp: DecompositionPlan, groups: list[list[str]], lists: list[Hits], search: SearchFn,
          rrf_k: int) -> list[Hits]:
    """모델 그룹별 원래 목록에 그 그룹의 하위 질의 결과를 RRF로 합친다. 하위 질의가 없는 그룹은 그대로."""
    out = []
    for group, hits in zip(groups, lists, strict=True):
        extra = [search(sq.text, list(sq.models)) for sq in decomp.subqueries
                 if sq.attach_model in group or (sq.attach_model is None and set(group) & set(sq.models))]
        out.append(rrf([hits, *extra], rrf_k=rrf_k) if extra else hits)
    return out
