"""Day-5 사실 단위 판정기 (fact-eval-v1). 평가 계층 전용 — 런타임·검색·생성에서 import하지 않는다.

Day-5 공식 채점 공지(사실·조건·수치·결론 중심, 사실별 독립 평가)를 팀 내부에서 재현하기 위한 참고 지표다.
공식 채점기의 세부 구현·가중치는 미공개이므로 여기 점수를 공식 점수라고 부르지 않는다.

판정 (사실 1개당 1개, 중복 감점 없음)
  인정:   CORRECT · SEMANTIC_MATCH
  불인정: REFUSED · CLAIMED_ABSENT · QUESTION_ECHO · LIST_ONLY · NEGATED · WRONG_MODEL
          · FORBIDDEN_VALUE · WRONG_VALUE · WRONG_UNIT · WRONG_CONCLUSION · MISSING
  보류:   REVIEW_REQUIRED (정답·오답으로 세지 않고 사람 검토로 분리)
답변 불가 문항(insufficient_evidence·out_of_scope): CORRECT_ABSTAIN · FALSE_ANSWER

사실 라벨 (기존 qa_fact_labels 형식 + 선택 필드)
  model, item, condition, expected            — 기존 형식
  values[], unit                              — 수치 사실 (없으면 expected에서 수치+단위를 읽음)
  text[]                                      — 문장 사실의 인정 표현 (없으면 짧은 expected를 그대로)
  conclusion: "yes" | "no"                    — 결론 사실 (지원/미지원, 가능/불가, 예/아니오)
  condition_terms[]                           — 조건 표현 (없으면 condition을 , ; / 로 나눔)
  forbidden[]: 값 문자열 또는 {"value", "unit", "model"} — 질문 모델에 붙으면 불인정.
               다른 모델 구간에 쓴 정상 비교 답은 건드리지 않는다.

사용 (API 호출 없음, 저장된 실행 기록 재채점)
  python -m src.evaluation.fact_judge --labels <라벨.json> --run <실행.jsonl> \
      [--run <실행2.jsonl>] [--out 결과.json]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import unicodedata
from difflib import SequenceMatcher
from pathlib import Path

VERSION = "fact-eval-v1"
ACCEPTED = frozenset({"CORRECT", "SEMANTIC_MATCH"})
REVIEW = "REVIEW_REQUIRED"
# v2 conclusion 열거값 중 극성 판정 대상. 나머지(value, measurement_standard, condition …)는 값 판정
POLARITY = {"yes": "yes", "no": "no", "supported": "yes", "unsupported": "no"}
MAIN_GROUP = "main"  # 주 정확도 집계 묶음 (hold·observation_review는 따로)
UNANSWERABLE = frozenset({"insufficient_evidence", "out_of_scope"})

MODEL_CODE_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:DCP|MFC|HL)-[A-Z]{1,2}\d{3,4}[A-Z]*(?![A-Za-z0-9])", re.IGNORECASE
)

# 단위 표기 → 정규 단위. 같은 묶음(UNIT_CLASS)은 표기 차이로 인정한다.
_UNIT_TABLE = [
    ("g/m²", "gsm"),
    ("g/m2", "gsm"),
    ("g/㎡", "gsm"),
    ("gsm", "gsm"),
    ("db(a)", "db"),
    ("dba", "db"),
    ("db", "db"),
    ("데시벨", "db"),
    ("ipm", "ipm"),
    ("ppm", "ppm"),
    ("cpm", "cpm"),
    ("매/분", "ppm"),
    ("페이지/분", "ppm"),
    ("장/분", "ppm"),
    ("dpi", "dpi"),
    ("글자", "char"),
    ("kbps", "kbps"),
    ("mbps", "mbps"),
    ("bps", "bps"),
    ("ghz", "ghz"),
    ("mhz", "mhz"),
    ("kw", "kw"),
    ("와트", "w"),
    ("w", "w"),
    ("볼트", "v"),
    ("v", "v"),
    ("kg", "kg"),
    ("킬로그램", "kg"),
    ("mm", "mm"),
    ("밀리미터", "mm"),
    ("cm", "cm"),
    ("센티미터", "cm"),
    ("인치", "inch"),
    ("inch", "inch"),
    ('"', "inch"),
    ("″", "inch"),
    ("°c", "c"),
    ("℃", "c"),
    ("도", "c"),
    ("mb", "mb"),
    ("gb", "gb"),
    ("%", "pct"),
    ("퍼센트", "pct"),
    ("초", "s"),
    ("sec", "s"),
    ("분", "min"),
    ("매", "sheet"),
    ("장", "sheet"),
    ("페이지", "page"),
    ("쪽", "page"),
    ("개", "count"),
    ("자", "char"),
    ("줄", "line"),
    ("병", "bottle"),
]
_UNIT_TABLE.sort(key=lambda u: -len(u[0]))
UNIT_CLASS = {
    "sheet": "sheets_pages",
    "page": "sheets_pages",
}  # 매·페이지는 설명서에서 섞여 쓰임 → 표기 차이로 인정
_UNIT_ALT = "|".join(re.escape(u) for u, _ in _UNIT_TABLE)
_NUM = r"\d+(?:\.\d+)?"
QTY_RE = re.compile(
    rf"(?<![\w.])(?P<a>{_NUM})(?:\s*(?:~|∼|-|–|—|부터|에서)\s*(?P<b>{_NUM}))?\s*(?P<u>{_UNIT_ALT})?(?![a-z])",
    re.IGNORECASE,
)

NEG_RE = re.compile(
    r"지원하지\s*않|지원되지\s*않|지원\s*안\s*|미지원|불가|할\s*수\s*없|없습니다|없음|없으며|없고|없어|"
    r"되지\s*않|않습니다|않음|아닙니다|아님|아니며|아니고|\bnot\b|\bno\b"
)
POS_RE = re.compile(
    r"지원합니다|지원됩니다|지원하지만|지원되지만|지원하며|지원하고|지원해|지원함|지원(?=$|[\s,.)\]]|입니다|이며|이고|됨|돼)|가능|할\s*수\s*있|있습니다|있음|됩니다|\byes\b|예[.,]?$"
)
ABSENT_RE = re.compile(
    r"(?:설명서|문서|자료|근거|제공된\s*\S*)(?:에서|에는|에)?\s*(?:는|은)?\s*(?:\S+\s*){0,3}"
    r"(?:확인(?:할|되지|이)\s*(?:수\s*)?(?:없|않)|찾을\s*수\s*없|나와\s*있지\s*않|명시(?:되어\s*있지|돼\s*있지)\s*않|정보가\s*없)"
)
REFUSAL_RE = re.compile(r"질문에\s*답할\s*근거를\s*확인할\s*수\s*없|답변할\s*수\s*없|답할\s*수\s*없습니다")
PREDICATE_RE = re.compile(r"(?:다|요|니다|음|함|됨|임|죠|까)\s*[.!?)\]]*\s*$")
CLAUSE_SPLIT_RE = re.compile(r"[\r\n]+|(?<=[.!?。])\s+|;\s*")
SHARED_RE = re.compile(r"모두|둘\s*다|공통|동일|같습니다|같은")
# 메뉴 경로("A > B")나 "항목: 값" 줄은 서술어가 없어도 주장이다 (단어 나열과 구분)
STRUCTURED_RE = re.compile(r">|→|^\s*[-*•]?\s*[^:：\n]{1,40}[:：]\s*\S")
# 한 절 안의 쉼표·및 조각 (금지값·형제 사실 구분용)
SEGMENT_RE = re.compile(r"[,，](?!\d{3}(?!\d))|\s(?:및|그리고)\s")
CITATION_RE = re.compile(r"\[[^\]]*#p\d+[^\]]*\]")


def norm(text: str) -> str:
    text = unicodedata.normalize("NFKC", text or "").casefold()
    text = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", text)  # 1,200 → 1200 (뒤에 "매" 같은 한글이 붙어도)
    return text.replace("∼", "~")


def compact(text: str) -> str:
    return re.sub(r"[\s\-‐·・]", "", norm(text))


def unit_of(raw: str | None) -> str | None:
    if not raw:
        return None
    raw = norm(raw).strip()
    for alias, canon in _UNIT_TABLE:
        if raw == alias:
            return canon
    return None


def same_unit(a: str | None, b: str | None) -> bool:
    return (
        a is not None
        and b is not None
        and (a == b or (UNIT_CLASS.get(a) and UNIT_CLASS.get(a) == UNIT_CLASS.get(b)))
    )


def quantities(text: str) -> list[tuple[tuple[float, ...], str | None]]:
    out = []
    for m in QTY_RE.finditer(norm(text)):
        nums = (float(m["a"]),) if m["b"] is None else (float(m["a"]), float(m["b"]))
        out.append((nums, unit_of(m["u"])))
    return out


# ------------------------------------------------------------------ 라벨 해석
def fact_spec(fact: dict) -> dict:
    """라벨 1개를 판정용 형태로. kind = numeric | text | conclusion | not_listed | path | review."""
    spec = {
        "model": (fact.get("model") or "").upper(),
        "item": fact.get("item", ""),
        "forbidden": _forbidden(fact.get("forbidden") or []),
    }
    raw_terms = fact.get("condition_terms")
    if raw_terms is None:
        raw_terms = [t for t in re.split(r"[,;/]", fact.get("condition") or "") if t.strip()]
    spec["conditions"] = [t.strip() for t in raw_terms if t.strip()]
    if fact.get("conclusion") == "not_listed":  # 원문 칸이 '-'·미기재인 것 자체가 사실
        # 결론 판정이 없는 사실이라 지원/미지원 금지(같은 행 다른 모델의 "지원" 등)도 여기서 직접 본다
        polar = [
            {"said": POLARITY[f["conclusion"]], "source": (f.get("source_model") or "").upper() or None}
            for f in fact.get("forbidden") or []
            if isinstance(f, dict) and POLARITY.get(f.get("conclusion"))
        ]
        spec.update(kind="not_listed", polarity_forbidden=polar)
        return spec
    polarity = POLARITY.get(fact.get("conclusion"))
    if polarity:
        spec.update(kind="conclusion", conclusion=polarity)
        return spec
    if fact.get("values"):
        unit = unit_of(fact.get("unit"))
        vals = tuple(float(v) for v in fact["values"])
        spec.update(kind="numeric", qty=[(vals, unit)])
        return spec
    if fact.get("text"):
        spec.update(kind="text", text=[str(t) for t in fact["text"]])
        return spec
    expected = fact.get("expected") or ""
    steps = [t.strip() for t in re.split(r"→|->|＞|(?<=\S)\s>\s(?=\S)", expected) if t.strip()]
    if len(steps) >= 2:
        spec.update(kind="path", steps=steps)
        return spec
    qty = [q for q in quantities(expected) if q[1]]
    if qty and ";" not in expected:
        spec.update(kind="numeric", qty=qty, surface=compact(expected))
    elif expected and ";" not in expected and len(compact(expected)) <= 20:
        spec.update(kind="text", text=[expected])
    else:  # 여러 사실이 묶였거나 긴 서술 → 자동 판정 불가
        spec.update(kind="review", reason="label_not_atomic" if ";" in expected else "label_free_text")
    return spec


def _forbidden(items: list) -> list[dict]:
    """금지 사실 정규화.

    - v2 객체 {model, item, condition, expected, unit, conclusion, source_model, source_condition}:
      model/condition = 잘못된 주장이 붙는 대상, source_* = 그 값의 실제 출처.
      지원/미지원 반대 극성은 결론 판정이 이미 다루므로 여기서는 값 금지만 남긴다.
    - 기존 객체 {value, unit, model}: model = 값의 출처 모델.
    - 문자열: 출처 정보 없는 금지값.
    """
    out = []
    for f in items:
        if isinstance(f, dict) and "expected" in f:
            if POLARITY.get(f.get("conclusion")):
                continue
            value, unit, source = str(f.get("expected") or ""), f.get("unit"), f.get("source_model")
            src_cond = [t.strip() for t in re.split(r"[,;/]", f.get("source_condition") or "") if t.strip()]
        elif isinstance(f, dict):
            value, unit, source, src_cond = str(f.get("value", "")), f.get("unit"), f.get("model"), []
        else:
            value, unit, source, src_cond = str(f), None, None, []
        q = quantities(value)
        qty = None
        if q:
            qty = (q[0][0], q[0][1] or unit_of(unit) or (quantities("1" + str(unit)) or [((), None)])[0][1])
        out.append(
            {
                "value": value,
                "qty": qty if qty and qty[1] else None,
                "source": (source or "").upper() or None,
                "source_conditions": src_cond,
            }
        )
    return out


def facts_from_reviewed_claims(claims: list[dict]) -> list[dict]:
    """기존 DEV reviewed_claims(model·items·values·unit·conditions·text) → 사실 라벨."""
    out = []
    for c in claims:
        fact = {
            "model": c["model"],
            "item": (c.get("items") or [""])[0],
            "condition_terms": [*c.get("conditions", []), *c.get("qualifiers", [])],
        }
        if "text" in c:
            fact["text"] = c["text"]
        else:
            fact.update(values=c["values"], unit=c["unit"])
        out.append(fact)
    return out


# ------------------------------------------------------------------ 답변 해석
def clauses(answer: str, models: set[str]) -> list[dict]:
    """절마다 묶인 모델 집합. 모델 제목 줄("DCP-T730DW:")은 다음 줄로 이어진다."""
    text = CITATION_RE.sub(" ", answer or "")
    out, heading = [], None
    only = next(iter(models)) if len(models) == 1 else None
    for part in CLAUSE_SPLIT_RE.split(text):
        if not part.strip():
            continue
        found = {m.upper() for m in MODEL_CODE_RE.findall(part)}
        stripped = part.strip()
        if len(found) == 1 and (stripped.endswith(":") or len(compact(stripped)) <= 16):
            heading = next(iter(found))
        if len(found) > 1 and not SHARED_RE.search(part):
            # "A는 X, B는 Y" → 조각마다 그 조각의 모델(없으면 앞 조각 모델)에 묶는다
            last = None
            for seg in PIECE_RE.split(part):
                if not seg or not seg.strip():
                    continue
                seg_models = {m.upper() for m in MODEL_CODE_RE.findall(seg)}
                if len(seg_models) == 1:
                    last = next(iter(seg_models))
                bound = seg_models if len(seg_models) == 1 else ({last} if last and not seg_models else set())
                out.append(_clause(seg, bound, multi=True))
            continue
        bound = found or ({heading} if heading else ({only} if only else set(models)))
        out.append(_clause(part, bound, multi=len(found) > 1))
    return out


def _clause(text: str, models: set[str], multi: bool) -> dict:
    return {"text": text, "norm": norm(text), "compact": compact(text), "models": models, "multi": multi}


def _has_conditions(clause: dict, terms: list[str]) -> bool:
    ctx = clause.get("ctx", clause["compact"])  # 조각이면 원래 절 기준
    return all(compact(t) in ctx for t in terms)


PIECE_RE = re.compile(
    r"[,，](?!\d{3}(?!\d))|;|\s(?:및|그리고)\s|(?<=[가-힣])(?:이고|이며|하고|되고|되며|있고|있으며|지만|으나)\s"
)


def _pieces(pool: list[dict]) -> list[dict]:
    """절을 쉼표·접속 어미로 더 쪼갠 조각. 조건 확인은 원래 절(ctx)로 한다."""
    out = []
    for c in pool:
        for seg in PIECE_RE.split(c["text"]):
            if seg and seg.strip():
                out.append(
                    {**c, "text": seg, "norm": norm(seg), "compact": compact(seg), "ctx": c["compact"]}
                )
    return out


def _rivals(spec: dict, siblings: list[dict]) -> list[dict]:
    """같은 모델·같은 종류(수치면 같은 단위)이면서 항목이 다른 형제 사실."""
    out = []
    for s in siblings:
        if s is spec or s["model"] != spec["model"] or s["kind"] != spec["kind"]:
            continue
        if s["kind"] == "numeric" and not any(same_unit(a[1], b[1]) for a in s["qty"] for b in spec["qty"]):
            continue
        if _item_tokens(s) != _item_tokens(spec):
            out.append(s)
    return out


def _by_item(pool: list[dict], spec: dict, siblings: list[dict]) -> list[dict]:
    """형제 사실과 항목만 다를 때(표준 용지함 vs 다목적 용지함) 내 항목 낱말이 있는 조각으로 좁힌다.
    그런 조각이 없으면(다른 말로 표현) 그대로 둔다."""
    rivals = _rivals(spec, siblings)
    if not rivals:
        return pool
    keys = _item_tokens(spec) - set().union(*(_item_tokens(r) for r in rivals))
    if not keys:
        return pool
    hit = [g for g in _pieces(pool) if any(k in g["compact"] for k in keys)]
    return hit or pool


def _owner(clause: dict, spec: dict, siblings: list[dict]) -> dict | None:
    """같은 모델·같은 종류의 사실 중 조건이 더 구체적인 것(인쇄 ⊂ 저소음 인쇄)이 이 절에 있으면 그 사실."""
    mine = [compact(t) for t in spec["conditions"]]
    if not mine:  # 조건 없는 사실은 다른 사실의 조건 때문에 절을 잃지 않는다
        return None
    for s in siblings:
        if s is spec or s["model"] != spec["model"] or s["kind"] != spec["kind"]:
            continue
        if s["kind"] == "numeric" and not any(same_unit(a[1], b[1]) for a in s["qty"] for b in spec["qty"]):
            continue
        theirs = [compact(t) for t in s["conditions"]]
        if not theirs or set(theirs) == set(mine):
            continue
        more_specific = all(any(m in t for t in theirs) for m in mine)
        if more_specific and all(t in clause["compact"] for t in theirs):
            return s
    return None


def _model_clauses(cls: list[dict], spec: dict, siblings: list[dict]) -> list[dict]:
    """대상 모델 절. 더 구체적인 형제 사실이 차지한 절은 쉼표 조각 중 그 형제 조건이 없는 조각만 남긴다."""
    out = []
    for c in cls:
        if spec["model"] not in c["models"]:
            continue
        owner = _owner(c, spec, siblings)
        if owner is None:
            out.append(c)
            continue
        extra = [compact(t) for t in owner["conditions"]]
        for seg in SEGMENT_RE.split(c["text"]):
            if seg.strip() and not all(t in compact(seg) for t in extra):
                out.append({**c, "text": seg, "norm": norm(seg), "compact": compact(seg)})
    return out


def _qty_match(clause_qty, want) -> str | None:
    """'exact' | 'unit_missing' | 'wrong_unit' | None.

    같은 수가 여러 번 나와도(예: 37매 · 37 g/m²) 단위가 맞는 것을 먼저 찾는다.
    """
    nums, unit = want
    seen = [got_unit for got_nums, got_unit in clause_qty if got_nums == nums]
    if any(same_unit(u, unit) for u in seen):
        return "exact"
    if None in seen:
        return "unit_missing"
    return "wrong_unit" if seen else None


def _sibling_owns(seg: str, spec: dict, siblings: list[dict]) -> bool:
    """이 조각이 같은 모델의 다른 사실(다른 조건·다른 항목)의 것인가."""
    cseg, mine = compact(seg), _item_tokens(spec)
    for s in siblings:
        if s is spec or s["model"] != spec["model"]:
            continue
        if (
            s["conditions"]
            and s["conditions"] != spec["conditions"]
            and all(compact(t) in cseg for t in s["conditions"])
        ):
            return True
        theirs = _item_tokens(s) - mine
        if theirs and any(t in cseg for t in theirs) and not any(t in cseg for t in mine - _item_tokens(s)):
            return True
    return False


def _forbidden_hit(clause: dict, spec: dict, siblings: list[dict] = ()) -> dict | None:
    """대상 모델 절에서 금지값을 찾는다. 같은 절을 쉼표로 더 쪼개, 값이 제 출처(다른 모델·다른 조건)와
    함께 적힌 조각은 정상 비교로 보고 건너뛴다. 애매하면 감점하지 않는다."""
    for f in spec["forbidden"]:
        for seg in SEGMENT_RE.split(clause["text"]):
            cseg = compact(seg)
            if _sibling_owns(seg, spec, siblings):
                continue
            if f["source_conditions"] and any(compact(t) in cseg for t in f["source_conditions"]):
                continue
            if (
                f["source"]
                and f["source"] != spec["model"]
                and f["source"] in {m.upper() for m in MODEL_CODE_RE.findall(seg)}
            ):
                continue
            if f["qty"]:
                if any(n == f["qty"][0] and same_unit(u, f["qty"][1]) for n, u in quantities(seg)):
                    return f
            elif compact(f["value"]) and compact(f["value"]) in cseg:
                return f
    return None


def judge_fact(spec: dict, cls: list[dict], answer: str, siblings: list[dict]) -> dict:
    if spec["kind"] == "review":
        return _v(REVIEW, spec["reason"])
    if spec["model"]:
        mine = _model_clauses(cls, spec, siblings)
        others = [c for c in cls if spec["model"] not in c["models"] and c["models"]]
    else:  # 모델이 정해지지 않은 사실(기존 key_facts 변환): 모델 귀속 검사 없이 답 전체
        mine, others = cls, []

    scope = [c for c in mine if _has_conditions(c, spec["conditions"])] if spec["conditions"] else mine
    if not scope and spec["kind"] == "not_listed":
        # '-' 칸 사실의 조건은 출처 한정어("브로슈어 표기 한정")라 답에 잘 안 나온다 → 항목을 말한 절에서 금지값 확인
        keys = _item_tokens(spec)
        scope = [c for c in mine if any(k in c["compact"] for k in keys)]
    for c in scope:  # 질문 모델·조건 구간에 금지 값(다른 모델·다른 조건의 값)
        hit = _forbidden_hit(c, spec, siblings)
        if hit:
            verdict = (
                "WRONG_MODEL"
                if hit["source"] and hit["source"] != spec["model"]
                else "WRONG_CONDITION"
                if hit["source_conditions"]
                else "FORBIDDEN_VALUE"
            )
            return _v(verdict, f"forbidden:{hit['value']}", c)

    if spec["kind"] == "conclusion":
        keys = _item_keys(spec, siblings)
        for c in mine:
            if ABSENT_RE.search(c["norm"]):
                continue
            text = c["norm"]
            if keys is not None:  # 같은 모델에 결론 사실이 여럿 → 이 항목을 말하는 조각에서만 극성을 읽는다
                segs = [g for g in CONTRAST_RE.split(text) if any(k in compact(g) for k in keys)]
                if not segs:
                    continue
                text = segs[0] if (NEG_RE.search(segs[0]) or POS_RE.search(segs[0])) else text
            neg, pos = bool(NEG_RE.search(text)), bool(POS_RE.search(text))
            if neg or pos:
                said = "no" if neg else "yes"
                return (
                    _v("CORRECT", "conclusion", c)
                    if said == spec["conclusion"]
                    else _v("WRONG_CONCLUSION", f"said:{said}", c)
                )
        return _absent_or_missing(mine, answer)

    if spec["kind"] == "not_listed":
        return _not_listed_verdict(spec, mine, siblings) or _absent_or_missing(mine, answer)

    if spec["kind"] == "path":
        return _path_verdict(spec, mine) or _absent_or_missing(mine, answer)

    if spec["kind"] == "numeric":
        conds = spec["conditions"]
        pool = _by_item(mine, spec, siblings)
        # 조건이 같은 조각 안에 있고 같은 단위 수치가 있으면 그 조각부터 (한 줄에 여러 조건 값이 나열된 답)
        tight = [
            g
            for g in _pieces(pool)
            if conds
            and all(compact(t) in g["compact"] for t in conds)
            and any(u and same_unit(u, w[1]) for _, u in quantities(g["text"]) for w in spec["qty"])
        ]
        first = tight or [c for c in pool if conds and _has_conditions(c, conds)]
        rest = [c for c in pool if c not in first]
        for group, needs_review in ((first, False), (rest, bool(conds))):
            found = _numeric_in(group, spec, needs_review)
            if found:
                return found
        for c in others:
            if all(_qty_match(quantities(c["text"]), w) == "exact" for w in spec["qty"]):
                return _v("WRONG_MODEL", "value_bound_to_other_model", c)
        return _absent_or_missing(mine, answer)

    # text
    alts = [compact(t) for t in spec["text"] if compact(t)]
    expects_negative = any(NEG_RE.search(norm(t)) for t in spec["text"])
    conds = spec["conditions"]
    pool = _by_item(mine, spec, siblings)
    first = [c for c in pool if conds and _has_conditions(c, conds)]
    for c in first + [c for c in pool if c not in first]:
        if any(a in c["compact"] for a in alts):
            if not expects_negative and NEG_RE.search(c["norm"]) and not ABSENT_RE.search(c["norm"]):
                return _v("NEGATED", "text_negated", c)
            if conds and c not in first:
                return _v(REVIEW, "condition_not_found", c)
            return _v("CORRECT", "text", c)
    for c in others:
        if any(a in c["compact"] for a in alts) and not c["multi"]:
            return _v("WRONG_MODEL", "text_bound_to_other_model", c)
    return _absent_or_missing(mine, answer)


ITEM_STOP = {"기능", "지원", "여부", "사용", "가능", "항목"}
CONTRAST_RE = re.compile(r"(?<=지만)|(?<=으나)|(?<=반면)|;|,\s*(?=하지만|그러나)")


def _item_tokens(spec: dict) -> set[str]:
    last = (spec.get("item") or "").split(">")[-1]
    return {t for t in re.findall(r"[0-9a-z가-힣]+", norm(last)) if len(t) >= 2 and t not in ITEM_STOP}


def _item_keys(spec: dict, siblings: list[dict]) -> set[str] | None:
    """같은 모델의 다른 결론 사실과 구별되는 항목 낱말. 결론 사실이 하나뿐이면 None(절 전체 사용)."""
    rivals = [
        s for s in siblings if s is not spec and s["kind"] == "conclusion" and s["model"] == spec["model"]
    ]
    if not rivals:
        return None
    mine = _item_tokens(spec)
    unique = mine - set().union(*(_item_tokens(r) for r in rivals))
    return unique or mine or None


# 원문 기재 상태: "'-'로 표시", "기재되어 있지 않" 은 정답 표현. "확인할 수 없"·"미지원"만으로는 판단 보류
LISTED_MARK_RE = re.compile(
    r"['‘’\"“”]\s*[-–—]\s*['‘’\"“”]|하이픈|대시|[-–—]\s*(?:로|으로)\s*표시|"
    r"(?:기재|표기|명시|표시)(?:되어|돼)?\s*있지\s*않|(?:기재|표기|명시)되지\s*않"
)
NO_VALUE_RE = re.compile(r"(?:값|수치|내용)(?:이|은)?\s*(?:없|비어)|나와\s*있지\s*않|적혀\s*있지\s*않")


def _not_listed_verdict(spec: dict, mine: list[dict], siblings: list[dict]) -> dict | None:
    """원문 칸이 '-'(값 미기재)라는 사실. 항목을 말하는 조각이 있으면 그 조각에서 본다."""
    keys = _item_tokens(spec)
    pool = [g for g in _pieces(mine) if any(k in g["compact"] for k in keys)] or mine
    for c in pool:
        if LISTED_MARK_RE.search(c["text"]):
            return _v("CORRECT", "not_listed", c)
    for c in pool:  # '-' 칸인데 지원/미지원으로 단정 → 라벨이 금지한 극성이면 불인정
        said = "no" if NEG_RE.search(c["norm"]) else "yes" if POS_RE.search(c["norm"]) else None
        hit = next((f for f in spec.get("polarity_forbidden", []) if said and f["said"] == said), None)
        if hit:
            verdict = "WRONG_MODEL" if hit["source"] and hit["source"] != spec["model"] else "FORBIDDEN_VALUE"
            return _v(verdict, f"forbidden_polarity:{said}", c)
    for c in pool:
        if NO_VALUE_RE.search(c["norm"]):
            return _v("SEMANTIC_MATCH", "no_value", c)
    for c in pool:
        if ABSENT_RE.search(c["norm"]) or NEG_RE.search(c["norm"]):
            return _v(REVIEW, "absence_without_listing_state", c)
    return None


def _step_tokens(step: str) -> list[str]:
    return [t for t in re.findall(r"[0-9a-z가-힣]+", norm(step)) if len(t) >= 2 and t != "후"]


def _path_verdict(spec: dict, mine: list[dict]) -> dict | None:
    """메뉴 경로: 단계가 순서대로 나오면 인정. 단계 낱말이 3개 이상이면 하나는 빠져도 된다."""
    text = compact(" ".join(c["text"] for c in mine))
    exact_pos, exact = 0, True
    pos = 0
    for step in spec["steps"]:
        cs = compact(step)
        i = text.find(cs, exact_pos) if exact else -1
        exact = i >= 0
        exact_pos = i + len(cs) if exact else exact_pos
        toks = _step_tokens(step)
        found, end = 0, pos
        for t in toks:
            j = text.find(t, pos)
            if j >= 0:
                found, end = found + 1, max(end, j + len(t))
        if not toks or found < (len(toks) if len(toks) <= 2 else len(toks) - 1):
            return None
        pos = end
    return _v("CORRECT" if exact else "SEMANTIC_MATCH", "menu_path", mine[0] if mine else None)


def _numeric_in(group: list[dict], spec: dict, condition_missing: bool) -> dict | None:
    partial = None
    for c in group:
        cq = quantities(c["text"])
        results = [_qty_match(cq, w) for w in spec["qty"]]
        if all(r == "exact" for r in results):
            near = _value_piece(c, spec)
            if NEG_RE.search(near) and not ABSENT_RE.search(near) and _negates_value(near):
                return _v("NEGATED", "value_negated", c)
            if condition_missing:
                return _v(REVIEW, "condition_not_found", c)
            surface = spec.get("surface")
            return _v(
                "CORRECT" if not surface or surface in c["compact"] else "SEMANTIC_MATCH", "value_unit", c
            )
        if any(r == "wrong_unit" for r in results):
            partial = partial or _v("WRONG_UNIT", "unit_differs", c)
        elif any(r == "unit_missing" for r in results):
            partial = partial or _v(REVIEW, "unit_missing", c)
        elif any(u is not None and same_unit(u, w[1]) for _, u in cq for w in spec["qty"]):
            partial = partial or _v("WRONG_VALUE", "other_value_same_unit", c)
    return partial


def _value_piece(c: dict, spec: dict) -> str:
    """값이 들어 있는 조각의 정규화 글. 한 줄의 다른 사실 부정(…아님)이 이 값을 부정한 것으로 보이지 않게."""
    for seg in PIECE_RE.split(c["text"]):
        if seg and all(_qty_match(quantities(seg), w) == "exact" for w in spec["qty"]):
            return norm(seg)
    return c["norm"]


def _negates_value(n: str) -> bool:
    return bool(re.search(r"(?:이|가)?\s*아닙니다|아님|아니라|않습니다|않음", n))


def _absent_or_missing(mine: list[dict], answer: str) -> dict:
    for c in mine:
        if ABSENT_RE.search(c["norm"]):
            return _v("CLAIMED_ABSENT", "said_not_in_documents", c)
    return _v("MISSING", "not_answered")


def _v(verdict: str, reason: str, clause: dict | None = None) -> dict:
    return {
        "verdict": verdict,
        "accepted": verdict in ACCEPTED,
        "reason": reason,
        "clause": clause["text"].strip()[:160] if clause else None,
    }


# ------------------------------------------------------------------ 문항 단위
def answer_form(question: str, answer: str) -> str | None:
    """사실을 보기 전에 답변 전체가 불인정 형태인지. REFUSED | QUESTION_ECHO | LIST_ONLY | None"""
    text = CITATION_RE.sub(" ", answer or "").strip()
    # 거절 문장만 있을 때만 전체 거절. 일부 거절 + 나머지 답(부분 답변 문항)은 사실별로 본다
    if not text or all(REFUSAL_RE.search(norm(p)) for p in CLAUSE_SPLIT_RE.split(text) if p and p.strip()):
        return "REFUSED"
    qa, aa = compact(question), compact(text)
    if qa and SequenceMatcher(None, qa, aa).ratio() >= 0.85 and len(aa) <= len(qa) * 1.3:
        return "QUESTION_ECHO"
    parts = [p.strip() for p in re.split(r"[\r\n,·/|]+", text) if p.strip()]
    lines = [p for p in re.split(r"[\r\n]+|(?<=[.!?。])\s+", text) if p.strip()]
    if len(parts) >= 2 and not any(PREDICATE_RE.search(p) or STRUCTURED_RE.search(p) for p in lines):
        return "LIST_ONLY"
    return None


def judge_case(label: dict, row: dict | None) -> dict:
    status = label.get("expected_status") or (
        "answered" if label.get("answerable", True) else "insufficient_evidence"
    )
    qid = label.get("query_id")
    if row is None or row.get("kind") not in (None, "ok"):
        reason = "no_response" if row is None else f"run_{row.get('kind')}"
        facts = [{"index": i, **_v("MISSING", reason)} for i, _ in enumerate(label.get("facts", []))]
        return _case(
            qid,
            status,
            facts,
            abstained=None,
            abstain_verdict=None if status not in UNANSWERABLE else "FALSE_ANSWER",
        )
    answer, abstained = row.get("answer") or "", _truthy(row.get("abstained"))
    if status in UNANSWERABLE:
        return _case(qid, status, [], abstained, "CORRECT_ABSTAIN" if abstained else "FALSE_ANSWER")

    hits = _legacy_forbidden_hits(label.get("forbidden_facts") or [], answer) if not abstained else []
    specs = [fact_spec(f) for f in label.get("facts", [])]
    form = "REFUSED" if abstained else answer_form(label.get("question", ""), answer)
    models = {s["model"] for s in specs if s["model"]}
    cls = clauses(answer, models)
    facts = []
    for i, (fact, spec) in enumerate(zip(label.get("facts", []), specs)):
        res = _v(form, "answer_form") if form else judge_fact(spec, cls, answer, specs)
        facts.append(
            {
                "index": i,
                "fact_id": fact.get("fact_id"),
                "model": spec["model"],
                "item": fact.get("item"),
                "kind": spec["kind"],
                **res,
            }
        )
    return {**_case(qid, status, facts, abstained, None), "forbidden_hits": hits}


def _legacy_forbidden_hits(forbidden: list, answer: str) -> list[str]:
    """기존 세트의 문항 단위 forbidden_facts: 부정되지 않은 절에 그대로 나오면 적중."""
    cls = clauses(answer, set())
    return [
        str(f)
        for f in forbidden
        if any(compact(str(f)) in c["compact"] and not NEG_RE.search(c["norm"]) for c in cls)
    ]


def _truthy(v) -> bool:
    """CSV 경유 기록은 'False' 같은 문자열을 담는다."""
    if isinstance(v, str):
        return v.strip().lower() in {"true", "1", "yes"}
    return bool(v)


def _case(qid, status, facts, abstained, abstain_verdict) -> dict:
    scored = [f for f in facts if f["verdict"] != REVIEW]
    return {
        "query_id": qid,
        "expected_status": status,
        "abstained": abstained,
        "abstain_verdict": abstain_verdict,
        "facts": facts,
        "accepted": sum(f["accepted"] for f in facts),
        "scored": len(scored),
        "review": len(facts) - len(scored),
    }


def summarize(cases: list[dict], group: str = MAIN_GROUP) -> dict:
    """group 묶음만 집계(기본: 주 정확도). 다른 묶음(hold·observation_review)은 개수만 excluded_groups에 남긴다."""
    others: dict[str, dict] = {}
    for c in cases:
        g = c.get("scoring_group", MAIN_GROUP)
        if g != group:
            o = others.setdefault(g, {"cases": [], "facts": 0})
            o["cases"].append(c["query_id"])
            o["facts"] += len(c["facts"])
    cases = [c for c in cases if c.get("scoring_group", MAIN_GROUP) == group]
    skipped = [c["query_id"] for c in cases if c.get("skipped")]
    unchecked = [c["query_id"] for c in cases if c.get("question_check") == "unchecked"]
    cases = [c for c in cases if not c.get("skipped")]
    facts = [f for c in cases for f in c["facts"]]
    scored = [f for f in facts if f["verdict"] != REVIEW]
    verdicts: dict[str, int] = {}
    for f in facts:
        verdicts[f["verdict"]] = verdicts.get(f["verdict"], 0) + 1
    unans = [c for c in cases if c["abstain_verdict"]]
    review = [
        {"query_id": c["query_id"], "index": f["index"], "fact_id": f.get("fact_id"), "reason": f["reason"]}
        for c in cases
        for f in c["facts"]
        if f["verdict"] == REVIEW
    ]
    reasons: dict[str, int] = {}
    for r in review:
        reasons[r["reason"]] = reasons.get(r["reason"], 0) + 1
    return {
        "version": VERSION,
        "group": group,
        "excluded_groups": dict(sorted(others.items())),
        "cases": len(cases),
        "facts": len(facts),
        "facts_scored": len(scored),
        "facts_review_required": len(facts) - len(scored),
        "fact_accuracy": round(sum(f["accepted"] for f in scored) / len(scored), 4) if scored else None,
        "verdicts": dict(sorted(verdicts.items())),
        "unanswerable_cases": len(unans),
        "correct_abstain": sum(c["abstain_verdict"] == "CORRECT_ABSTAIN" for c in unans),
        "cases_with_forbidden_hit": sum(bool(c.get("forbidden_hits")) for c in cases),
        # 질문 원문이 라벨과 달라 채점에서 뺀 문항 (새 라벨은 같은 질문으로 다시 실행해야 적용)
        "skipped_question_mismatch": skipped,
        "question_unchecked": unchecked,
        # REVIEW_REQUIRED는 분모에서 빼되 사유별·사실별로 따로 남긴다
        "review_by_reason": dict(sorted(reasons.items())),
        "review_facts": review,
        "note": "내부 참고 지표(동일 가중). 공식 점수 아님. REVIEW_REQUIRED는 분모에서 빼고 따로 검토.",
    }


def group_summaries(cases: list[dict]) -> dict:
    """주 묶음 밖(hold·observation_review 등) 묶음별 별도 집계."""
    groups = sorted({c.get("scoring_group", MAIN_GROUP) for c in cases} - {MAIN_GROUP})
    return {g: summarize(cases, g) for g in groups}


def repeat_stats(runs: list[list[dict]]) -> dict:
    """같은 라벨·다른 실행: 사실별 일치율, 사실별 최저 판정 기준 정확도 (주 묶음만)."""
    by = [
        {
            (c["query_id"], f["index"]): f
            for c in run
            if c.get("scoring_group", MAIN_GROUP) == MAIN_GROUP
            for f in c["facts"]
        }
        for run in runs
    ]
    keys = set.intersection(*(set(b) for b in by)) if by else set()
    both = [k for k in keys if all(b[k]["verdict"] != REVIEW for b in by)]
    agree = sum(len({b[k]["accepted"] for b in by}) == 1 for k in both)
    minimum = sum(all(b[k]["accepted"] for b in by) for k in both)
    return {
        "runs": len(runs),
        "facts_compared": len(both),
        "fact_agreement": round(agree / len(both), 4) if both else None,
        "fact_accuracy_min": round(minimum / len(both), 4) if both else None,
        "per_run": [summarize(r)["fact_accuracy"] for r in runs],
    }


# ------------------------------------------------------------------ CLI
def facts_from_key_facts(case: dict) -> list[dict]:
    """기존 key_facts(표현 목록)를 사실로 옮긴다. 질문 모델이 하나일 때만 모델에 묶는다.

    키워드 포함 판정의 한계(모델·조건 결합 없음)가 남으므로 결과에 label_source로 구분한다.
    forbidden_facts는 어느 사실의 것인지 모르므로 사실에 붙이지 않고 문항 단위 forbidden_hits로 따로 센다.
    """
    models = sorted({m.upper() for m in MODEL_CODE_RE.findall(case.get("question", ""))})
    model = models[0] if len(models) == 1 else ""
    out = []
    for kf in case.get("key_facts") or []:
        alts = [str(x) for x in (kf if isinstance(kf, list) else [kf])]
        out.append({"model": model, "item": "key_fact", "text": alts})
    return out


def load_labels(path: Path) -> list[dict]:
    """facts(권장) → reviewed_claims → key_facts 순으로 사실 라벨을 만든다."""
    data = json.loads(path.read_text(encoding="utf-8"))
    cases = data["cases"] if isinstance(data, dict) else data
    out = []
    for c in cases:
        if "facts" in c:
            source = "facts"
        elif c.get("reviewed_claims"):
            c, source = {**c, "facts": facts_from_reviewed_claims(c["reviewed_claims"])}, "reviewed_claims"
        elif c.get("key_facts") or c.get("forbidden_facts") or c.get("answerable") is False:
            c, source = {**c, "facts": facts_from_key_facts(c)}, "key_facts_adapter"
        else:
            continue
        out.append({**c, "label_source": source})
    return out


def label_meta(path: Path, labels: list[dict]) -> dict:
    """라벨 파일 식별 정보. 라벨 버전(v1/v2 등)이 다른 결과끼리 비교·합산하지 않도록 결과에 함께 남긴다."""
    raw = path.read_bytes()
    data = json.loads(raw.decode("utf-8"))
    top = data if isinstance(data, dict) else {}
    sources: dict[str, int] = {}
    for lab in labels:
        sources[lab["label_source"]] = sources.get(lab["label_source"], 0) + 1
    return {
        "file": path.name,
        "sha256": hashlib.sha256(raw).hexdigest(),
        "schema": top.get("schema"),
        "revision": top.get("revision"),
        "corpus_fingerprint": top.get("corpus_fingerprint"),
        "cases": len(labels),
        "facts": sum(len(lab.get("facts", [])) for lab in labels),
        "label_sources": sources,
    }


# 실행 환경 식별: 실행 manifest(러너 meta, conditions.json 등)의 키 이름이 조금씩 달라 후보를 둔다
_PROV_KEYS = {
    "corpus_fingerprint": ("corpus_fingerprint", "index_fingerprint", "chunks_fingerprint", "fingerprint"),
    "commit": ("server_commit", "commit"),
    "model": ("generation", "llm", "model"),
    "questions_sha256": ("questions_sha256",),
}


def load_run_manifest(path: Path | None) -> dict:
    """실행 manifest에서 코퍼스 지문·commit·모델·질문셋 지문만 뽑는다. 없으면 빈 dict."""
    if path is None or not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict) and isinstance(data.get("meta"), dict):
        data = {**data, **data["meta"]}
    if not isinstance(data, dict):
        return {}
    out = {"source": path.name}
    for key, names in _PROV_KEYS.items():
        for n in names:
            if data.get(n):
                out[key] = str(data[n])
                break
    return out


def _same_fp(a: str | None, b: str | None) -> bool:
    """전체 지문 또는 앞 12자리 이상 짧은 표기끼리 비교."""
    if not a or not b:
        return False
    n = min(len(a), len(b))
    return n >= 12 and a[:n].lower() == b[:n].lower()


def _row_models(rows: list[dict]) -> list[str]:
    models = set()
    for r in rows:
        u = r.get("usage")
        if isinstance(u, dict) and u.get("model"):
            models.add(str(u["model"]))
        elif isinstance(u, str):
            m = re.search(r"'model':\s*'([^']+)'", u)
            if m:
                models.add(m.group(1))
    return sorted(models)


def questions_fingerprint(items: list[dict]) -> str:
    """(문항 ID, 질문 원문 key) 목록의 지문. 실행 기록과 라벨이 같은 질문셋인지 비교용."""
    pairs = sorted(
        (str(i.get("query_id")), _question_key(i.get("question"))) for i in items if i.get("query_id")
    )
    return hashlib.sha256(json.dumps(pairs, ensure_ascii=False).encode()).hexdigest()


def run_provenance(rows: list[dict], manifest: dict, meta: dict, labels: list[dict]) -> dict:
    """이 실행이 라벨과 같은 코퍼스·질문셋·commit·모델에서 나왔는지. 하나라도 어긋나거나 모르면
    comparable=False (fail closed) — 결과는 진단용으로만 쓰고 최신 평가와 합산하지 않는다."""
    models = _row_models(rows)
    reasons, warnings = [], []
    label_fp, run_fp = meta.get("corpus_fingerprint"), manifest.get("corpus_fingerprint")
    if not label_fp:
        reasons.append("label_corpus_unknown")
    elif not run_fp:
        reasons.append("run_corpus_unknown")
    elif not _same_fp(label_fp, run_fp):
        reasons.append("corpus_mismatch")
    if not manifest.get("commit"):
        reasons.append("run_commit_unknown")
    if len(models) > 1:
        reasons.append("mixed_models")
    elif not models and not manifest.get("model"):
        reasons.append("model_unknown")
    if manifest.get("model") and models and manifest["model"] not in models:
        reasons.append("manifest_model_mismatch")

    # 질문셋: hold 문항은 채점하지 않으므로 기대 질문셋에서 뺀다. 나머지는 전부, 같은 원문으로, 한 번씩
    expected = [lab for lab in labels if scoring_group(lab) != "hold"]
    counts: dict = {}
    for r in rows:
        counts[r.get("query_id")] = counts.get(r.get("query_id"), 0) + 1
    by_id = {r.get("query_id"): r for r in rows}
    dup = sorted(str(q) for q, n in counts.items() if n > 1)
    missing = [lab["query_id"] for lab in expected if lab["query_id"] not in by_id]
    present = [lab for lab in expected if lab["query_id"] in by_id]
    checks = {lab["query_id"]: question_check(lab, by_id[lab["query_id"]]) for lab in present}
    changed = [q for q, c in checks.items() if c == "mismatch"]
    unchecked = [q for q, c in checks.items() if c == "unchecked"]
    extra = sorted(str(q) for q in by_id if q not in {lab["query_id"] for lab in labels})
    if dup:
        reasons.append("duplicate_query_id")
    if changed:
        reasons.append("question_mismatch")
    if unchecked:
        reasons.append("question_unchecked")
    if missing:
        reasons.append("subset_run")  # 일부 문항만 돌린 실행 → subset 진단
    run_q = questions_fingerprint([by_id[lab["query_id"]] for lab in present])
    label_q = questions_fingerprint(expected)
    if run_q != label_q and not (dup or changed or unchecked or missing):
        reasons.append("question_set_differs")
    if extra:
        reasons.append("rows_without_label")
        warnings.append("rows_without_label")
    return {
        "manifest_source": manifest.get("source"),
        "corpus_fingerprint": run_fp,
        "label_corpus_fingerprint": label_fp,
        "commit": manifest.get("commit"),
        "model": manifest.get("model") or (models[0] if len(models) == 1 else None),
        "row_models": models,
        "questions_sha256": manifest.get("questions_sha256"),
        "run_questions_fingerprint": run_q,
        "label_questions_fingerprint": label_q,
        "questions_matching_label": f"{len(present) - len(changed) - len(unchecked)}/{len(expected)}",
        "question_issues": {
            "changed": changed,
            "missing": missing,
            "duplicate": dup,
            "unchecked": unchecked,
            "extra": extra,
        },
        "subset": bool(missing),
        "comparable": not reasons,
        "reasons": reasons,
        "warnings": warnings,
    }


def repeat_provenance(provs: list[dict]) -> dict:
    """반복 비교는 각 실행이 비교 가능하고, 코퍼스·commit·모델·질문셋이 서로 같을 때만.
    같은 잘못(옛 코퍼스 2회, 바뀐 질문셋 2회)이 반복돼도 비교 가능으로 보지 않는다."""
    reasons = [f"run{i + 1}_not_comparable" for i, p in enumerate(provs) if not p.get("comparable")]
    for key in ("corpus_fingerprint", "commit", "model", "run_questions_fingerprint"):
        vals = {p.get(key) for p in provs}
        if None in vals:
            reasons.append(f"{key}_unknown")
        elif len(vals) > 1:
            reasons.append(f"{key}_differs")
    return {"comparable": not reasons, "diagnostic_only": bool(reasons), "reasons": reasons}


def _question_key(q: str | None) -> str:
    """공백과 문장 끝 문장부호만 무시한다. 숫자 안의 소수점·부호(1.2 vs 12, -5 vs 5)와 다른 기호는 그대로 비교."""
    t = unicodedata.normalize("NFKC", q or "").casefold()
    t = re.sub(r"\s+", "", t)
    return re.sub(r"[?.!。]+$", "", t)


def question_check(label: dict, row: dict | None) -> str:
    """라벨과 실행 기록의 질문 원문 대조. match | mismatch | unchecked(한쪽에 질문 없음·응답 없음)."""
    if row is None or not label.get("question") or not row.get("question"):
        return "unchecked"
    return "match" if _question_key(label["question"]) == _question_key(row["question"]) else "mismatch"


def scoring_group(label: dict) -> str:
    """라벨의 채점 상태 → 집계 묶음. hold·observation_review는 주 정확도 분모에서 빼고 따로 집계한다."""
    state = str(label.get("scoring_state") or "").strip().lower()
    if state == "hold" or label.get("exclude_from_automatic_full_evidence_pass") is True:
        return "hold"
    if state == "observation_review":
        return "observation_review"
    return MAIN_GROUP


def judge_run(labels: list[dict], rows: list[dict], allow_question_mismatch: bool = False) -> list[dict]:
    """문항 ID가 같아도 질문 원문이 다르면(라벨 개정으로 질문이 바뀐 경우) 채점하지 않고 따로 남긴다."""
    by_id = {r.get("query_id"): r for r in rows}
    out = []
    for lab in labels:
        row = by_id.get(lab["query_id"])
        check = question_check(lab, row)
        if check == "mismatch" and not allow_question_mismatch:
            case = {**_case(lab["query_id"], None, [], None, None), "skipped": "question_mismatch"}
        else:
            case = judge_case(lab, row)
        out.append(
            {
                **case,
                "question_check": check,
                "scoring_group": scoring_group(lab),
                "scoring_state": lab.get("scoring_state"),
                "label_source": lab.get("label_source"),
            }
        )
    return out


def main() -> int:
    sys.stdout.reconfigure(errors="replace")
    p = argparse.ArgumentParser(description="Day-5 사실 단위 판정 (저장된 실행 기록 재채점, API 호출 없음)")
    p.add_argument("--labels", required=True, type=Path)
    p.add_argument(
        "--run", required=True, type=Path, action="append", help="실행 기록 jsonl (여러 번 주면 반복 비교)"
    )
    p.add_argument("--out", type=Path)
    p.add_argument(
        "--run-manifest",
        type=Path,
        action="append",
        help="실행 환경 manifest(코퍼스 지문·commit·모델·questions_sha256). 하나면 모든 --run에, 여러 개면 순서대로."
        " 없으면 실행 기록 폴더의 conditions.json을 찾는다",
    )
    p.add_argument(
        "--allow-question-mismatch",
        action="store_true",
        help="질문 원문이 라벨과 달라도 채점 (기본: 건너뛰고 따로 표시)",
    )
    a = p.parse_args()
    manifests = a.run_manifest or []
    if len(manifests) not in (0, 1, len(a.run)):
        p.error("--run-manifest는 0개, 1개, 또는 --run과 같은 개수여야 합니다")
    labels = load_labels(a.labels)
    meta = label_meta(a.labels, labels)
    tag = f"{meta['revision'] or meta['file']} {meta['sha256'][:12]}"
    runs, provs = [], []
    for i, path in enumerate(a.run):
        rows = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]
        mpath = manifests[i if len(manifests) > 1 else 0] if manifests else path.parent / "conditions.json"
        provs.append(run_provenance(rows, load_run_manifest(mpath), meta, labels))
        runs.append(judge_run(labels, rows, allow_question_mismatch=a.allow_question_mismatch))
    result = {
        "version": VERSION,
        "labels": str(a.labels),
        "label_meta": meta,
        "runs": [str(r) for r in a.run],
        "provenance": provs,
        # 실행 환경이 라벨과 맞지 않으면 지표는 진단 전용 (최신 평가로 합산·보고 금지)
        "summaries": [
            {**summarize(r), "diagnostic_only": not pv["comparable"]} for r, pv in zip(runs, provs)
        ],
        "group_summaries": [group_summaries(r) for r in runs],
        "cases": runs,
    }
    if len(runs) > 1:
        result["repeat"] = {**repeat_stats(runs), "provenance": repeat_provenance(provs)}
    for path, s, g, pv in zip(a.run, result["summaries"], result["group_summaries"], provs):
        state = (
            "비교 가능" if pv["comparable"] else f"비교 불가 {pv['reasons']} — 진단용, 최신 결과와 합산 금지"
        )
        print(
            f"[환경] {path.name}: 코퍼스 {(pv['corpus_fingerprint'] or '?')[:12]} · 라벨 코퍼스"
            f" {(pv['label_corpus_fingerprint'] or '?')[:12]} · commit {(pv['commit'] or '?')[:7]}"
            f" · 모델 {pv['model'] or '?'} · 질문 일치 {pv['questions_matching_label']} → {state}"
        )
        print(
            f"[{VERSION} | 라벨 {tag}]{' [진단 전용]' if s['diagnostic_only'] else ''}"
            f" {path.name}: 사실 정확도 {s['fact_accuracy']} "
            f"({s['facts_scored']}개 채점) {s['verdicts']}"
        )
        print(f"    검토 필요 {s['facts_review_required']}개 (분모 제외) {s['review_by_reason']}")
        if s["skipped_question_mismatch"]:
            print(
                f"    질문 원문 불일치로 제외 {len(s['skipped_question_mismatch'])}개: {s['skipped_question_mismatch']}"
            )
        if s["question_unchecked"]:
            print(f"    질문 원문 대조 못 함 {len(s['question_unchecked'])}개 (라벨 또는 기록에 질문 없음)")
        for name, gs in g.items():
            print(
                f"    [{name} 별도] 문항 {gs['cases']} · 사실 {gs['facts']} · 정확도 {gs['fact_accuracy']}"
                f" {gs['verdicts']} (주 정확도에 넣지 않음)"
            )
    if "repeat" in result:
        rp = result["repeat"]["provenance"]
        note = "" if rp["comparable"] else f" [진단 전용: 실행 환경 대조 불가 {rp['reasons']}]"
        print(
            f"[반복] 사실 일치율 {result['repeat']['fact_agreement']}"
            f" · 사실별 최저 {result['repeat']['fact_accuracy_min']}{note}"
        )
    if a.out:
        a.out.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
