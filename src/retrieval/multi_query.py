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
from itertools import pairwise

from src.common.config import metadata
from src.retrieval.hybrid import Hits
from src.retrieval.query_understanding import QueryAnalysis, Requirement
from src.retrieval.tokenizer import remove_model_codes

VERSION = "mq_v1"
MAX_SUBQUERIES = 6  # 넘으면 분해를 믿지 않고 기존 검색 (검색 시간 상한)
TRIGGER_RELATIONS = {"multi_part", "condition_variants", "model_plus_family_common", "multi_item"}
# 하위 질의 목록 전체의 가중치 합 (원래 질의 목록 = 1.0). 1.0이면 하위 질의들이 모여도 원래 질의 하나와 같은 무게라
# 원래 순위를 다수결로 뒤집지 못하고, 원래 목록에서 비슷한 순위인 후보 사이에서만 순서를 바꾼다.
# 11/24 생성80 진단: 동일 가중 RRF(하위 2~3개 = 원래의 2~3배)에서 원래 1위 근거가 3위로 밀림 (MRR 하락 원인)
SUB_TOTAL_WEIGHT = 1.0
# 항목을 나눌 수 있는 접속 표현. "메모리 전송 용량"처럼 접속 없이 붙은 명사구는 한 항목이다
# 두 항목 사이 글 전체가 '(낱말 하나) + 접속 표현'일 때만 나열로 본다 ("무게와 크기", "소음 레벨과 소비 전력").
# "속도는 A4와 Letter 크기"처럼 접속 뒤에 다른 낱말이 끼면 수식 관계일 수 있어 나누지 않는다
_CONJ = re.compile(r"^\s*(?:\S+\s*)?(?:와|과|및|랑|하고|,)\s*(?:그리고\s+)?$")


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


def family_comparison_groups(analysis: QueryAnalysis | None, filter_models: list[str]) -> list[list[str]]:
    """확정 모델과 다른 모델군을 비교 대상으로 지목한 질문("DCP 모델과 다른 점")의 추가 모델 그룹.

    같은 설명서(metadata.json)의 지정 모델 중 그 모델군 접두어를 가진 모델들. 범위 밖·다른 설명서 모델은 넣지 않는다.
    fallback·모델 미확정이면 빈 목록 (기존 검색).
    """
    if analysis is None or analysis.fallback_required or not filter_models or not analysis.compared_families:
        return []
    manual = dict.fromkeys(m for t in filter_models for m in family_models(t))
    out = []
    for fam in analysis.compared_families:
        group = [m for m in manual if m.split("-")[0] == fam and m not in filter_models]
        if group:
            out.append(group)
    return out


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


_LEADING_CONNECTIVE = re.compile(r"^(?:그리고|또한|또|그다음에?|그\s*다음에?)\s+")


def _subquery_text(req: Requirement, siblings: list[Requirement], all_models: tuple[str, ...]) -> str:
    text = _LEADING_CONNECTIVE.sub("", req.clause)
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


def _coordinated(clause: str, labels: list[str]) -> bool:
    """항목 이름들이 질문 안에서 접속 표현(와·과·및·,)으로 이어져 있으면 True. 하나의 명사구 안이면 False."""
    spans = []
    for label in labels:
        m = _label_rx(label).search(clause)
        if not m:
            return False
        spans.append((m.start(), m.end()))
    spans.sort()
    return all(_CONJ.match(clause[a_end:b_start]) for (_, a_end), (b_start, _) in pairwise(spans))


def _decomposable(req: Requirement, siblings: list[Requirement], multi_part: bool) -> bool:
    """하위 질의를 만들 가치가 있는 요구사항인가.

    - 항목·조건 변형·제품군 공통 범위가 없는 조각(예: "어떻게 해야 하나요")은 원래 질의가 이미 다룬다 → 아님
    - 사양 항목 여러 개는 접속 표현으로 나열됐을 때만 (명사구 일부를 항목으로 잘못 나누면 하위 질의가 구절을 깨뜨린다)
    """
    if multi_part and req.scope_kind == "model_specific":
        return True  # 조각마다 모델이 다른 질문: 조각 자체가 그 모델의 하위 질의 (메뉴 경로·절차처럼 항목 이름이 없어도)
    item, variant = _labels(req)
    if not item and not variant:
        return req.scope_kind == "family_common"
    if variant:
        return True
    names = [item] + [lab[0] for lab in map(_labels, siblings) if lab[0] and not lab[1]]
    return len(names) < 2 or _coordinated(req.clause, list(dict.fromkeys(names)))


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
        if not _decomposable(r, siblings, "multi_part" in analysis.relation_types):
            continue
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


def weighted_rrf(ranked_lists: list[Hits], weights: list[float], rrf_k: int) -> Hits:
    """가중 RRF: Σ w / (rrf_k + 순위). 동점은 hybrid.rrf와 같은 규칙(먼저 나온 목록의 높은 순위 → chunk_id)."""
    score: dict[str, float] = {}
    first_seen: dict[str, tuple[int, int]] = {}
    for li, (hits, w) in enumerate(zip(ranked_lists, weights, strict=True)):
        for r, (cid, _) in enumerate(hits, 1):
            score[cid] = score.get(cid, 0.0) + w / (rrf_k + r)
            first_seen.setdefault(cid, (r, li))
    return sorted(score.items(), key=lambda x: (-x[1], first_seen[x[0]], x[0]))


def subqueries_for(decomp: DecompositionPlan, group: list[str]) -> list[SubQuery]:
    """그 모델 그룹에 합칠 하위 질의 (모델 요구사항은 그 모델 그룹, 제품군 공통은 범위가 겹치는 그룹)."""
    return [sq for sq in decomp.subqueries
            if sq.attach_model in group or (sq.attach_model is None and set(group) & set(sq.models))]


def run_subqueries(decomp: DecompositionPlan, search: SearchFn,
                   only: set[str] | None = None) -> dict[tuple[str, ...], Hits]:
    """하위 질의를 실행해 requirement_ids → 순위 목록. B05 조건부 복구용 (only: 실행할 requirement_id).

    합치지 않고 하위 질의별 결과를 그대로 돌려준다. 원래 검색과 합칠지·어떻게 쓸지는 호출하는 정책이 정한다.
    """
    return {sq.requirement_ids: search(sq.text, list(sq.models)) for sq in decomp.subqueries
            if only is None or set(sq.requirement_ids) & only}


def apply(decomp: DecompositionPlan, groups: list[list[str]], lists: list[Hits], search: SearchFn,
          rrf_k: int, sub_total_weight: float | None = None) -> list[Hits]:
    """모델 그룹별 원래 목록에 그 그룹의 하위 질의 결과를 가중 RRF로 합친다. 하위 질의가 없는 그룹은 그대로.

    가중치: 원래 목록 1.0, 하위 질의 목록들은 합이 sub_total_weight(기본 SUB_TOTAL_WEIGHT)가 되게 똑같이 나눈다.
    """
    from src.common import usage_audit
    from src.retrieval import telemetry

    total = SUB_TOTAL_WEIGHT if sub_total_weight is None else sub_total_weight
    # The callback binds the same index, method, settings and embedding source
    # for this invocation. Keep model order and query text exact.
    results: dict[tuple[str, tuple[str, ...]], Hits] = {}
    out = []
    for group, hits in zip(groups, lists, strict=True):
        extra = []
        for sq in subqueries_for(decomp, group):
            key = (sq.text, sq.models)
            if key not in results:
                with usage_audit.phase("additional_search_embedding"):
                    results[key] = telemetry.observe("additional_search", search, sq.text, list(sq.models))
            else:
                telemetry.search_reuse()
            extra.append(results[key])
        if not extra:
            out.append(hits)
            continue
        out.append(weighted_rrf([hits, *extra], [1.0] + [total / len(extra)] * len(extra), rrf_k))
    return out
