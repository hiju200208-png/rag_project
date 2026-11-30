"""상담 화면(S1~S6)의 판단 로직. Streamlit에 의존하지 않아 테스트할 수 있다.

화면은 로컬 /agent/invoke를 부른다 (평가와 같은 경로). 계약에 conditions 인자가 없으므로
사용자가 답한 조건은 질문 문장 끝에 붙여 넘긴다. 공식 /agent/invoke 계약은 바꾸지 않는다.
"""
from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from src.common.config import ROOT, RAW_DIR, UI_MAX_FOLLOWUPS, metadata
from src.common.model_codes import extract, extract_out_of_scope, recognition

# ------------------------------------------------------------------ S2 모델 목록
_LINE_TITLE = {"inkjet": "잉크젯 공통 온라인 사용자 설명서", "laser_mono": "흑백 레이저 공통 온라인 사용자 설명서"}


def model_groups(meta: dict | None = None) -> list[tuple[str, list[str]]]:
    """제품군(설명서)별로 묶은 지원 모델 10종 [(제목, [모델 코드…])].

    Day-2부터 같은 모델을 다루는 문서가 늘어난다 (MAN + QSG). 문서마다 묶으면 S2 목록에 같은 모델이 두 번 나오므로
    product_line(없으면 제목)으로 묶고, 모델은 처음 나온 순서로 한 번만 넣는다.
    """
    groups: dict[str, list[str]] = {}
    titles: dict[str, str] = {}
    seen: set[str] = set()
    for d in (meta or metadata())["documents"]:
        key = d.get("product_line") or d["title"]
        titles.setdefault(key, _LINE_TITLE.get(key, d["title"]))
        for code in d["target_models"]:
            if code not in seen:
                seen.add(code)
                groups.setdefault(key, []).append(code)
    return [(titles[k], v) for k, v in groups.items()]


def scope_text(meta: dict | None = None) -> tuple[str, str]:
    """(S1 하단 안내, 근거 부족 안내) — 색인 문서 목록(metadata)에서 만든다. 문서가 늘어도 화면 문구를 고치지 않게."""
    docs = (meta or metadata())["documents"]
    n_models = len({c for d in docs for c in d["target_models"]})
    counts = Counter(document_kind(d.get("kind"), d["title"]) for d in docs)
    kinds = [f"{name} {count}종" for name, count in counts.items()]
    s1 = f"지원 모델 {n_models}종의 한국어 공식 {'과 '.join(kinds)}을 기준으로 답해요."
    info = f"확인한 자료 범위: {', '.join(d['title'] for d in docs)} (지원 모델 {n_models}종)"
    return s1, info


def document_kind(kind: str | None, title: str) -> str:
    if kind in ("qsg", "quick_start") or "빠른 설정" in title:
        return "빠른 설정 가이드"
    if kind in ("brochure", "catalog", "spec_sheet") or "브로슈어" in title:
        return "브로슈어"
    return "사용자 설명서"


def source_kind(document_id: str) -> str | None:
    doc = next((entry for entry in metadata()["documents"] if entry["document_id"] == document_id), None)
    return document_kind(doc.get("kind"), doc["title"]) if doc else None


@lru_cache(maxsize=12)
def _verified_pdf(path, expected_hash: str, modified_ns: int, size: int) -> bool:
    from src.data.verify_sources import sha256

    return sha256(path) == expected_hash


def preview_pdf_page(document_id: str, page: int) -> bytes | None:
    """Render one verified local page in memory. The caller limits display to loopback."""
    import pymupdf

    doc = next((entry for entry in metadata()["documents"] if entry["document_id"] == document_id), None)
    if not doc or not 1 <= page <= doc.get("pages", 0):
        return None
    try:
        path = (ROOT / doc["local_file"]).resolve()
        if not path.is_relative_to(RAW_DIR.resolve()):
            return None
        stat = path.stat()
        if not doc.get("sha256") or not _verified_pdf(path, doc["sha256"], stat.st_mtime_ns, stat.st_size):
            return None
        with pymupdf.open(path) as pdf:
            if page > len(pdf):
                return None
            sheet = pdf[page - 1]
            scale = min(1.5, 1200 / max(sheet.rect.width, sheet.rect.height))
            return sheet.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False).tobytes("png")
    except (OSError, RuntimeError, ValueError):
        return None


def approved_product_image(model: str) -> Path | None:
    """Use an exact model mapping with locally recorded usage permission."""
    directory = RAW_DIR / "product-images"
    try:
        manifest = json.loads((directory / "approved.json").read_text(encoding="utf-8"))
        item = manifest.get(model)
        if not item or not item.get("permission"):
            return None
        path = (directory / item["file"]).resolve()
        if path.is_relative_to(directory.resolve()) and path.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp") and path.is_file():
            return path
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        pass
    return None


def retarget_question(question: str, source_models: list[str], target: str) -> str:
    """명시적으로 기기를 바꿨을 때 기존 모델만 교체하고 질문의 나머지 부분을 보존한다."""
    normalized = recognition(question).normalized_query
    for model in source_models:
        family, tail = model.split("-", 1)
        pattern = rf"(?<![A-Z0-9_-])(?:{family}[ \t-]*{tail[0]}[ \t-]*{tail[1:]}|{tail})(?![A-Z0-9_-])"
        normalized = re.sub(pattern, lambda match: target if extract(match[0]) == [model] else match[0],
                            normalized, flags=re.IGNORECASE | re.ASCII)
    return api_question(normalized, target)


def search_models(query: str) -> list[tuple[str, list[str]]]:
    """모델 코드 검색 (대소문자·하이픈·공백 무시). 일치하는 모델이 있는 설명서만 남긴다."""
    q = re.sub(r"[^A-Z0-9]", "", query.upper())
    if not q:
        return model_groups()
    out = []
    for title, codes in model_groups():
        hit = [c for c in codes if q in re.sub(r"[^A-Z0-9]", "", c.upper())]
        if hit:
            out.append((title, hit))
    return out


# ------------------------------------------------------------------ 모델 확인 (충돌은 화면 전용)
@dataclass
class ModelDecision:
    kind: str  # "ok" | "conflict" | "out_of_scope"
    question_models: list[str]
    selected: str | None
    pass_model: str | None = None  # answer(model=...)에 넘길 값. 질문에 모델이 있으면 None(질문 기준)

    @property
    def applied(self) -> list[str]:
        if self.question_models:
            return self.question_models
        return [self.selected] if self.selected else []


def resolve_model(question: str, selected: str | None) -> ModelDecision:
    """질문 속 모델과 화면 선택 모델을 비교한다.

    - 범위 밖 모델이 질문에 있으면 out_of_scope (answer()가 같은 판정을 하므로 그대로 호출해도 된다)
    - 질문에 모델이 있고 선택 모델이 그 안에 없으면 conflict
    - 질문에 모델이 없으면 선택 모델을 answer(model=...)로 넘긴다
    """
    q_models = extract(question)
    if extract_out_of_scope(question):
        return ModelDecision("out_of_scope", q_models, selected)
    if len(q_models) >= 2 and re.search(r"비교|차이|다른 점|어느 쪽", question):
        return ModelDecision("ok", q_models, None)
    if q_models and selected and selected not in q_models:
        return ModelDecision("conflict", q_models, selected)
    if q_models:
        return ModelDecision("ok", q_models, selected, pass_model=None)
    return ModelDecision("ok", [], selected, pass_model=selected)


# ------------------------------------------------------------------ S3 추가 확인
@dataclass(frozen=True)
class Option:
    label: str  # 화면 버튼 문구
    value: str | None  # 질문에 붙일 설명서 표기. None이면 '모름'
    free_text: bool = False  # 고르면 같은 카드 안에서 입력란이 열린다
    chip: str | None = None  # 칩에 쓸 짧은 이름 (없으면 label). 시안 S4: 'Paper Jam'


@dataclass(frozen=True)
class ConditionRule:
    """답이나 첫 조치가 달라지는 조건 하나. 원문으로 갈림이 확인된 모델·증상에만 둔다."""

    key: str
    chip: str  # 조건 칩 이름 (예: 용지함)
    models: frozenset[str]
    symptom: re.Pattern
    already: re.Pattern  # 질문에 이미 이 조건이 있으면 묻지 않는다
    question: str
    options: tuple[Option, ...]
    hint: str | None = None
    symptom_label: str = ""


_PAPER_JAM = re.compile(r"용지\s*(가|이)?\s*걸|걸렸|걸림|잼|paper\s*jam", re.IGNORECASE)

# 근거: 기획안 v1.4 4장·4-1 원문 대조. DCP-T830DW/T835DW는 용지함(PDF 321~324)과 다용도(MP) 용지함(PDF 337)이
# 별도 절차이고, LCD 메시지(Paper Jam)가 절의 적용 조건이다. 다른 모델은 원문 대조 전이라 묻지 않는다.
CONDITION_RULES: tuple[ConditionRule, ...] = (
    ConditionRule(
        key="paper_source", chip="용지함",
        models=frozenset({"DCP-T830DW", "DCP-T835DW"}), symptom=_PAPER_JAM, symptom_label="용지 걸림",
        already=re.compile(r"용지함|다용도|\bMP\b|급지", re.IGNORECASE),
        question="어느 용지함에서 인쇄하고 있었나요?",
        options=(Option("일반 용지함", "용지함"), Option("다용도(MP) 용지함", "다용도(MP) 용지함"),
                 Option("잘 모르겠어요", None)),
    ),
    ConditionRule(
        key="lcd_message", chip="메시지",
        models=frozenset({"DCP-T830DW", "DCP-T835DW"}), symptom=_PAPER_JAM, symptom_label="용지 걸림",
        already=re.compile(r"paper\s*jam|메시지|표시|LCD|화면에", re.IGNORECASE),
        question="프린터 화면(LCD)에 어떤 메시지가 보이나요?",
        hint="표시된 메시지에 따라 설명서의 해결 절차가 달라요.",
        options=(Option("용지 걸림이 표시돼요", "Paper Jam (용지 걸림)", chip="Paper Jam"),
                 Option("다른 메시지가 표시돼요", "", free_text=True),
                 Option("메시지를 모르겠어요", None)),
    ),
)


def pending_rules(question: str, models: list[str]) -> list[ConditionRule]:
    """이번 질문에서 물어야 할 조건 (한 번에 하나씩, 최대 UI_MAX_FOLLOWUPS개).

    비교 질문(모델 2개 이상)이나 모델을 모를 때는 묻지 않는다 (조건보다 모델 확인이 먼저).
    """
    if len(models) != 1:
        return []
    out = [r for r in CONDITION_RULES
           if models[0] in r.models and r.symptom.search(question) and not r.already.search(question)]
    return out[:UI_MAX_FOLLOWUPS]


def symptom_of(question: str, models: list[str]) -> str | None:
    for r in CONDITION_RULES:
        if models and models[0] in r.models and r.symptom.search(question):
            return r.symptom_label
    return None


@dataclass
class Conditions:
    """사용자가 답한 값만 칩이 된다. '모름'은 칩이 아니라 조건별 안내 요청으로 남긴다."""

    values: dict[str, str] = field(default_factory=dict)  # key → 설명서 표기 값
    labels: dict[str, str] = field(default_factory=dict)  # key → 화면 표기 (일반 용지함 등)
    unknown: list[str] = field(default_factory=list)  # 모른다고 답한 조건 key

    def set(self, rule: ConditionRule, option: Option, free_text: str = "") -> None:
        if option.value is None:
            self.values.pop(rule.key, None)
            self.labels.pop(rule.key, None)
            if rule.key not in self.unknown:
                self.unknown.append(rule.key)
            return
        value = free_text.strip() if option.free_text else option.value
        self.values[rule.key] = value
        self.labels[rule.key] = value if option.free_text else (option.chip or option.label)
        if rule.key in self.unknown:
            self.unknown.remove(rule.key)

    def chips(self) -> list[str]:
        return [self.labels[r.key] for r in CONDITION_RULES if r.key in self.labels]

    def summary_line(self, models: list[str], symptom: str | None) -> list[str]:
        """S5 머리 줄 (시안: DCP-T830DW · 일반 용지함 · 용지 걸림). 증상과 같은 뜻의 메시지 칩은 한 번만."""
        out = [*models]
        for r in CONDITION_RULES:
            if r.key in self.labels and not (r.key == "lcd_message" and symptom
                                             and self.values.get(r.key, "").startswith("Paper Jam")):
                out.append(self.labels[r.key])
        if symptom:
            out.append(symptom)
        return out


def option_ready(option: Option | None, free_text: str) -> bool:
    """선택 전, 또는 '다른 메시지'를 골랐는데 입력이 비어 있으면 확인 버튼 비활성."""
    if option is None:
        return False
    return bool(free_text.strip()) if option.free_text else True


def current_option_label(rule: ConditionRule, cond: Conditions) -> str | None:
    """S5′ '조건이 달라요'에서 지금 값에 해당하는 선택지 문구 (칩 이름 'Paper Jam'도 찾는다)."""
    if rule.key in cond.unknown:
        return next((o.label for o in rule.options if o.value is None), None)
    chip = cond.labels.get(rule.key)
    return next((o.label for o in rule.options if chip is not None and chip in (o.label, o.chip)), None)


def rule_by_key(key: str) -> ConditionRule:
    return next(r for r in CONDITION_RULES if r.key == key)


def build_question(question: str, cond: Conditions) -> str:
    """answer()에 넘길 질문. 확인한 조건과 '모름' 조건을 원질문 뒤에 붙인다 (원질문은 바꾸지 않음)."""
    parts = []
    for r in CONDITION_RULES:
        if r.key in cond.values:
            parts.append(f"{r.chip}: {cond.values[r.key]}")
    tail = []
    if parts:
        tail.append("확인한 조건 - " + ", ".join(parts))
    for key in cond.unknown:
        r = rule_by_key(key)
        choices = [o.value for o in r.options if o.value]
        tail.append(f"{r.chip}은(는) 모름 - " + (" / ".join(choices) + " 경우를 각각 안내" if choices
                                                 else "가능한 경우를 각각 안내"))
    return question if not tail else f"{question} ({'; '.join(tail)})"


# ------------------------------------------------------------------ S5 답변 해석
def answer_type(question: str, models: list[str]) -> str | None:
    if len(models) >= 2 or re.search(r"비교|차이|달라|다른가|중\s*(어느|어떤|무엇)", question):
        return "comparison"
    if _PAPER_JAM.search(question) or re.search(
        r"오류|에러|안\s*(돼|되|됩)|표시돼|메시지|번져|불량|멈췄|출력되지\s*않|인쇄되지\s*않", question
    ):
        return "troubleshooting"
    if re.search(r"어떻게|방법|설정|하려면|연결", question):
        return "how_to"
    if re.search(r"얼마|몇|되나요|있나요|지원|사양|가능|무엇입니까|뭐예요", question):
        return "spec"
    return None


@dataclass
class AnswerLine:
    text: str
    refs: list[int]  # 이 줄이 인용한 근거 번호 (1부터, result.citations 순서)
    no: int | None = None  # 원문 단계 번호 ("1. …"로 시작한 줄)


def can_guide_steps(lines: list[AnswerLine]) -> bool:
    return len(lines) >= 2 and [line.no for line in lines] == list(range(1, len(lines) + 1))


@dataclass
class GuidePath:
    """번호 절차 하나. intro=절차 앞 도입·방법 제목, notes=단계 i 뒤에 붙은 번호 없는 주의·참고 줄."""
    intro: list[AnswerLine]
    steps: list[AnswerLine]
    notes: dict[int, list[AnswerLine]]


def guide_plan(lines: list[AnswerLine]) -> tuple[list[GuidePath], list[AnswerLine]] | None:
    """번호 단계 경계를 안전하게 알 수 있을 때만 (절차 목록, 마지막 안내 줄)을 돌려준다.

    - 번호 없는 줄이 첫 단계 앞이면 도입문, 단계 사이면 앞 단계의 주의·참고, 마지막 단계 뒤면 완료 안내로 본다.
    - 번호가 1로 다시 시작하면 별도 방법(예: WPS 누름 버튼 / PIN)으로 나눈다.
    - 번호가 건너뛰거나 겹치거나 2단계 미만인 절차가 있으면 경계가 모호하므로 None (전체 안내로 표시).
    """
    paths: list[GuidePath] = []
    current: GuidePath | None = None
    pending: list[AnswerLine] = []
    for line in lines:
        if line.no is None:
            pending.append(line)
            continue
        if current is not None and line.no == len(current.steps) + 1:
            if pending:
                current.notes.setdefault(len(current.steps) - 1, []).extend(pending)
                pending = []
            current.steps.append(line)
            continue
        if line.no != 1:
            return None
        current = GuidePath(pending, [line], {})
        pending = []
        paths.append(current)
    if not paths or any(len(path.steps) < 2 for path in paths):
        return None
    return paths, pending


_MARK = re.compile(r"\[([^\[\]\r\n]+)\]")
_BULLET = re.compile(r"^\s*(?:[-•*]|\d+[.)])\s+")
_CHUNK_ID = re.compile(r"^[A-Z][A-Z0-9-]*#p\d+#\d+$")


def parse_answer(text: str, citation_chunk_ids: list[str]) -> list[AnswerLine]:
    """답변 문장 속 [chunk_id] 표시를 근거 번호로 바꾼다. 근거 목록에 없는 표시는 지운다 (기억으로 만든 쪽수 금지)."""
    index = {cid: i for i, cid in enumerate(citation_chunk_ids, 1)}
    lines: list[AnswerLine] = []
    for raw in (text or "").splitlines():
        refs: list[int] = []
        for m in _MARK.findall(raw):
            n = index.get(m.strip())
            if n and n not in refs:
                refs.append(n)
        # 청크 ID 모양만 지운다. [Paper Jam (용지 걸림)] 같은 설명서 표기·메뉴명은 공식 표기 그대로 남긴다
        clean = _MARK.sub(lambda mm: "" if mm.group(1).strip() in index or _CHUNK_ID.match(mm.group(1).strip())
                          else mm.group(0), raw).strip()
        num = re.match(r"^\s*(\d+)[.)]\s+", clean)
        clean = _BULLET.sub("", clean).strip()
        if not clean:
            continue
        if num:
            # "1. A하고, 2. B합니다."처럼 한 줄에 이어 쓴 연속 번호는 단계별로 나눈다 (번호가 바로 다음 수일 때만)
            for k, part in enumerate(_split_inline_steps(clean, int(num.group(1)))):
                lines.append(AnswerLine(part, refs, int(num.group(1)) + k))
        else:
            lines.append(AnswerLine(clean, refs, None))
    return lines


def _split_inline_steps(text: str, first: int) -> list[str]:
    parts, expected, rest = [], first + 1, text
    while True:
        m = re.search(r"[,，;]?\s+%d[.)]\s+" % expected, rest)
        if not m or m.start() == 0:
            break
        parts.append(rest[:m.start()].rstrip(" ,，;"))
        rest, expected = rest[m.end():], expected + 1
    return [*parts, rest] if parts else [text]


_CONDITION_LINE = re.compile(r"경우(에)?\s*(해당|의\s*절차|입니다|절차)|해당하는\s*절차|적용\s*(조건|모델)")


def split_lead(lines: list[AnswerLine]) -> tuple[AnswerLine | None, AnswerLine | None, list[AnswerLine]]:
    """(적용 조건 문장, 첫 조치·결론, 나머지). 첫 줄이 '…경우에 해당하는 절차입니다'처럼 조건만 말하면
    시안대로 조건 줄로 떼고 다음 줄을 첫 조치로 올린다."""
    if not lines:
        return None, None, []
    if len(lines) >= 2 and _CONDITION_LINE.search(lines[0].text):
        return lines[0], lines[1], lines[2:]
    return None, lines[0], lines[1:]


ROLE_FIRST = {"troubleshooting": "첫 조치", "how_to": "첫 단계", "spec": "결론", "comparison": "비교 결과", None: "답변"}


def citation_roles(lines: list[AnswerLine], n: int, atype: str | None) -> list[str]:
    """근거마다 역할 이름 (시안: ‘적용 조건’ · ‘첫 조치’). 역할을 알 수 없으면 '근거 k'."""
    cond, lead, rest = split_lead(lines)
    roles = [f"근거 {i}" for i in range(1, n + 1)]
    follow = "이어지는 단계" if atype in ("troubleshooting", "how_to") else None
    for ln in rest:
        for r in ln.refs:
            if follow and r <= n:
                roles[r - 1] = follow
    if cond:
        for r in cond.refs:
            if r <= n:
                roles[r - 1] = "적용 조건"
    if lead:
        for r in lead.refs:
            if r <= n:
                roles[r - 1] = ROLE_FIRST.get(atype, ROLE_FIRST[None])
    # 같은 이름이 여러 개면 번호를 붙여 구분 (근거끼리 전환 버튼이 겹치지 않게)
    seen: dict[str, int] = {}
    for i, name in enumerate(roles):
        if roles.count(name) > 1:
            seen[name] = seen.get(name, 0) + 1
            roles[i] = f"{name} {seen[name]}"
    return roles


def matching_spans(source: str, cited: str, limit: int = 1500) -> list[tuple[str, bool]]:
    """원문을 문장 조각으로 나눠, 답변 줄과 단어가 가장 많이 겹치는 조각만 강조 표시 (S6 '원문 위치' 하이라이트).

    겹침 판단은 표시용일 뿐 근거 검증이 아니다. 겹치는 조각이 없으면 강조하지 않는다.
    """
    text = source[:limit]
    parts = re.split(r"(?<=[.!?。])\s+|\n+|(?=\[[^\]]+\]:)", text)
    words = {w for w in re.findall(r"[가-힣A-Za-z0-9]{2,}", cited)}
    if not words:
        return [(text, False)]
    scored = [(p, len(words & set(re.findall(r"[가-힣A-Za-z0-9]{2,}", p)))) for p in parts if p]
    best = max((s for _, s in scored), default=0)
    if best < 2:
        return [(text, False)]
    out: list[tuple[str, bool]] = []
    for p, s in scored:
        out.append((p + " ", s >= max(2, best - 1)))
    return out


def partial_models(requested: list[str], applied: list[str]) -> tuple[list[str], list[str]] | None:
    """비교 질문에서 일부 모델만 근거가 있으면 (확인된 모델, 확인 못 한 모델)."""
    if len(requested) < 2 or not applied:
        return None
    missing = [m for m in requested if m not in applied]
    return (applied, missing) if missing else None


# ------------------------------------------------------------------ 로컬 /agent/invoke 경유 (공식 평가와 같은 경로)
API_UNREACHABLE = "API_UNREACHABLE"
_CITE = re.compile(r"\[([^\[\]\r\n]+)\]")


def api_question(question: str, pass_model: str | None) -> str:
    """/agent/invoke는 질문 문장만 받는다 (Runner와 같음). 화면에서 고른 모델은 질문 앞에 붙여 전달."""
    if pass_model and pass_model.upper() not in question.upper():
        return f"{pass_model} {question}"
    return question


def from_invoke(question: str, http_status: int | None, body: dict | None, requested_models: list[str],
                lookup, error: str | None = None):
    """/agent/invoke 응답 → 화면용 AgentResult.

    - 근거 청크: 답변 속 [chunk_id] 중 retrieved_chunk_ids에 있는 것(처음 나온 순서). 없으면 evidence의 문서·쪽과
      같은 검색 청크. lookup(chunk_id)이 로컬 청크를 주면 절·인쇄 쪽·적용 모델·원문을 채운다(없으면 evidence 값만).
    - 상태: 200+abstained → 범위 밖 모델이면 out_of_scope, 아니면 insufficient_evidence. 500/504는 서버 detail로
      retrieval_error·generation_error·timeout. 연결 실패는 API_UNREACHABLE (근거 부족으로 바꾸지 않음).
    """
    from src.common.schemas import AgentResult, Citation, Metrics, Status

    if http_status is None:
        return AgentResult(status=Status.RETRIEVAL_ERROR, requested_models=requested_models,
                           failed_stage="retrieval", error=f"{API_UNREACHABLE}: {error or ''}".strip())
    body = body or {}
    if http_status != 200:
        detail = str(body.get("detail", ""))
        status = {"timeout": Status.TIMEOUT, "retrieval_error": Status.RETRIEVAL_ERROR}.get(
            detail, Status.TIMEOUT if http_status == 504 else Status.GENERATION_ERROR)
        stage = {Status.TIMEOUT: "timeout", Status.RETRIEVAL_ERROR: "retrieval"}.get(status, "generation")
        return AgentResult(status=status, requested_models=requested_models, failed_stage=stage,
                           error=f"HTTP {http_status} {detail}".strip())
    usage = body.get("usage") or {}
    metrics = Metrics(input_tokens=int(usage.get("input_tokens") or 0), output_tokens=int(usage.get("output_tokens") or 0))
    retrieved = list(body.get("retrieved_chunk_ids") or [])
    if body.get("abstained"):
        status = Status.OUT_OF_SCOPE if extract_out_of_scope(question) else Status.INSUFFICIENT_EVIDENCE
        return AgentResult(status=status, requested_models=requested_models, answer=body.get("answer"),
                           retrieved_chunk_ids=retrieved, metrics=metrics)
    answer_text = body.get("answer") or ""
    cited: list[str] = []
    for m in _CITE.findall(answer_text):
        cid = m.strip()
        if cid in retrieved and cid not in cited:
            cited.append(cid)
    if not cited:  # 답변에 표시가 없으면 evidence의 문서·쪽으로 검색 청크를 찾는다
        for ev in body.get("evidence") or []:
            cid = next((r for r in retrieved if r.startswith(f"{ev.get('document_id')}#p{ev.get('pdf_page')}#")), None)
            if cid and cid not in cited:
                cited.append(cid)
    citations, evidence_models = [], set()
    for i, cid in enumerate(cited[:5], 1):
        ch = lookup(cid)
        if ch is not None:
            evidence_models |= set(ch.applicable_models)
            citations.append(Citation(id=f"c{i}", chunk_id=cid, document_id=ch.document_id, document_title=ch.title,
                                      source_url=ch.source_url, section=ch.section, pdf_page=ch.pdf_page,
                                      printed_page=ch.printed_page, applicable_models=ch.applicable_models))
        else:
            doc, _, rest = cid.partition("#p")
            citations.append(Citation(id=f"c{i}", chunk_id=cid, document_id=doc,
                                      pdf_page=int(rest.split("#")[0]) if rest.split("#")[0].isdigit() else None))
    applied = sorted(evidence_models & set(requested_models)) if requested_models else sorted(evidence_models)
    return AgentResult(status=Status.ANSWERED, requested_models=requested_models, applied_models=applied,
                       answer=answer_text, citations=citations, retrieved_chunk_ids=retrieved, metrics=metrics)


def pdf_link(source_url: str | None, pdf_page: int | None) -> str | None:
    if not source_url:
        return None
    return f"{source_url}#page={pdf_page}" if pdf_page else source_url
