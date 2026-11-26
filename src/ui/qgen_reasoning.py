"""S7 REASONING 문항 생성 — 복수 근거를 묶어 추론 문항을 만들고 원문·모델·수치·결론 관계를 검증한다.

단일 쪽 문항 생성(qgen.build_seeds · build_prompt · verify)과 달리:
- Seed가 근거 여러 개(문서·쪽·청크)를 가진다 (cross_document · multi_page · constraint …).
- 프롬프트에 근거마다 E1·E2 이름을 붙여 주고, 출력에 evidence_groups · required_claims · calculation ·
  expected_conclusion · reasoning_steps를 받는다.
- 검증: 사실이 해당 근거 쪽에 있는지(그룹별), 모델-값 관계(청크 적용 모델), 산술 재계산, 전제·범위 확인,
  근사 중복, 객관 복잡도 하한. 하한 미달 문항은 쉬운 문항으로 바꾸지 않고 버린다.

팀 자체 검증용 분류(R01~R12)이며 공식 Hidden 출제 유형이 아니다. 공식 문항을 복제하지 않는다.
"""
from __future__ import annotations

import ast
import json
import operator
import random
import re
from collections import defaultdict

from src.ui import qgen as G

TOPIC_OF = {  # 기존 평가기·화면 호환용 주제 유형
    "multi_hop": "compound", "cross_document": "compound", "multi_page": "compound", "conditional": "condition",
    "constraint": "model_distinction", "causal": "compound", "numerical": "spec", "compatibility": "compound",
    "procedure_reasoning": "procedure", "exception": "condition", "false_premise": "condition",
    "evidence_boundary": "compound",
}
RULES = {
    "multi_hop": "E1의 사실과 E2의 사실을 연결해야 결론이 나오는 질문. 한 근거만 읽으면 답할 수 없어야 한다.",
    "cross_document": "빠른 설정 가이드(QSG)와 사용자 설명서(MAN)의 정보를 함께 써야 답할 수 있는 질문 (예: 초기 준비 단계 + 설명서의 연결 조건).",
    "multi_page": "같은 문서의 서로 다른 쪽(E1·E2)에 있는 정보를 합쳐야 답할 수 있는 질문.",
    "conditional": "사용자 환경·모델·설정 조건에 따라 가능/불가능이나 값이 달라지는 판단을 묻는다. 조건을 질문에 구체적으로 넣는다.",
    "constraint": "여러 요구사항을 모두 충족하는 모델을 고르게 한다. 각 모델이 요구사항마다 지원되는지는 근거의 적용 모델로 정해진다.",
    "causal": "어떤 설정·동작을 하면 무엇이 바뀌는지(결과)와 그 뒤에 해야 할 조치를 함께 묻는다.",
    "numerical": "근거의 수치 둘 이상으로 차이·합계·배수·단위 환산을 계산해야 답이 나오는 질문. calculation을 반드시 채운다.",
    "compatibility": "두 기능·설정을 동시에 쓸 수 있는지와 그 이유·조건을 묻는다. 원문이 관계를 분명히 말할 때만.",
    "procedure_reasoning": "상황에 맞는 조치 순서와 그 전에 끝나 있어야 하는 선행 조건을 묻는다.",
    "exception": "일반 규칙이 있지만 예외(각주·'~경우에는'·특정 모델 제외)가 적용되는 상황을 묻는다.",
    "false_premise": "질문 속 전제가 틀렸다(대상 모델이 그 기능·부품을 지원하지 않음). 질문은 전제를 사실처럼 묻고, 정답은 전제를 바로잡는다.",
    "evidence_boundary": "근거로 확인되는 부분과 설명서로는 확인할 수 없는 부분이 섞인 질문. 확인되는 부분은 key_facts, 확인 불가 부분은 absent_terms.",
}
EV_CHARS = 2200
_WORD = re.compile(r"[가-힣]{2,}|[A-Za-z][A-Za-z0-9-]{2,}")
_STOP = {"합니다", "있습니다", "습니다", "십시오", "경우", "사용", "설정", "확인", "선택", "누릅니다", "제품", "모델", "다음",
         "기능", "화면", "버튼", "the", "and", "for"}
_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}


# ------------------------------------------------------------------ 씨앗
def _words(text: str) -> set[str]:
    return {w.lower() for w in _WORD.findall(text or "") if w.lower() not in _STOP}


def _models(c: dict, sup: set[str]) -> list[str]:
    return sorted(m for m in c.get("applicable_models") or [] if m in sup)


def _section_top(c: dict) -> str:
    return (c.get("section") or "").split(">")[0].strip()


def build_seeds(chunks: list[dict], targets: dict[str, int], rng: random.Random, sup: set[str] | None = None,
                oversample: float = 2.0) -> list[G.Seed]:
    """추론 유형별 목표의 약 2배 후보. 근거는 모두 허용 자료(chunks에 이미 범위 필터 적용)에서만."""
    sup = sup or set(G.supported_models())
    usable = [c for c in chunks if _models(c, sup) and len(c.get("text") or "") > 60]
    man = [c for c in usable if c["document_id"].startswith("MAN")]
    qsg = [c for c in usable if c["document_id"].startswith("QSG")]
    by_doc_model: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for c in man:
        for m in _models(c, sup):
            by_doc_model[(c["document_id"], m)].append(c)
    pools = {
        "numeric": [c for c in man if re.search(r"\d+\s*(?:매|장|개|mm|ml|g|kg|W|ppm|dpi|분|초|%|페이지|시간)", c["text"])],
        "cond": [c for c in usable if re.search(r"모델에서만|에만 해당|경우에만|지원되지 않|사용할 수 없|제외|경우에는", c["text"])],
        "effect": [c for c in man if re.search(r"끄면|재설정하면|초기화|삭제됩니다|유지됩니다|분리하면|꺼지면", c["text"])],
        "relation": [c for c in usable if re.search(r"동시에|함께 사용|하나만|중 하나|선택한 경우", c["text"])],
        "proc": [c for c in man if re.search(r"누르|선택하|여십시오|닫으십시오|연결하", c["text"]) and len(c["text"]) > 120],
    }
    seeds: list[G.Seed] = []

    def ev(*cs):
        out, seen = [], set()
        for c in cs:
            k = (c["document_id"], c["pdf_page"])
            if k not in seen:
                seen.add(k)
                out.append(k)
        return out

    def partner(c: dict, model: str, *, other_doc: bool = False, other_page: bool = True) -> dict | None:
        """같은 모델에 적용되고 주제어가 겹치는 다른 근거 (다른 쪽, other_doc이면 다른 문서)."""
        if other_doc:
            line = "INKJET" if "INKJET" in c["document_id"] else "LASER"
            cand = [x for x in man if line in x["document_id"] and model in (x.get("applicable_models") or [])]
        else:
            cand = by_doc_model.get((c["document_id"], model), [])
        cand = [x for x in cand if (not other_page or x["pdf_page"] != c["pdf_page"])]
        if not cand:
            return None
        w = _words(c["text"])
        sample = rng.sample(cand, min(80, len(cand)))
        best = max(sample, key=lambda x: (len(w & _words(x["text"])) + (2 if _section_top(x) == _section_top(c) else 0)))
        return best if len(w & _words(best["text"])) >= 2 else None

    def add(rtype, cs, models, hint=""):
        seeds.append(G.Seed(TOPIC_OF[rtype], cs[0]["document_id"], cs[0]["pdf_page"], list(models),
                            [c["chunk_id"] for c in cs], hint=hint, evidence=ev(*cs), reasoning=[rtype],
                            profile="REASONING"))
        return 1

    def one(rtype: str) -> int:
        """후보 1개 시도 → 만들면 1, 조건이 안 맞으면 0. 풀이 비면 IndexError (호출한 쪽이 건너뜀)."""
        if rtype in ("multi_hop", "multi_page"):
            base = rng.choice(pools["numeric"] + pools["proc"])
            m = rng.choice(_models(base, sup))
            p = partner(base, m)
            return add(rtype, [base, p], [m]) if p else 0
        if rtype == "cross_document":
            base = rng.choice(qsg)
            m = rng.choice(_models(base, sup))
            p = partner(base, m, other_doc=True)
            return add(rtype, [base, p], [m]) if p else 0
        if rtype in ("conditional", "exception"):
            base = rng.choice(pools["cond"])
            m = rng.choice(_models(base, sup))
            p = partner(base, m)
            return add(rtype, [base] + ([p] if p and rtype == "conditional" else []), [m])
        if rtype == "constraint":
            # 적용 모델이 서로 다른 두 기능 근거 → 두 요구를 모두 충족하는 모델 = 교집합 (청크 메타데이터로 결정)
            doc = rng.choice(sorted({c["document_id"] for c in man}))
            cs = [c for c in man if c["document_id"] == doc and 0 < len(_models(c, sup)) < 5]
            a, b = rng.sample(cs, 2)
            ma, mb = set(_models(a, sup)), set(_models(b, sup))
            line_models = sorted({m for c in man if c["document_id"] == doc for m in _models(c, sup)})
            if a["pdf_page"] == b["pdf_page"] or ma == mb or not (ma & mb) or len(line_models) < 3:
                return 0
            ask = sorted(set(rng.sample(line_models, min(4, len(line_models)))) | {rng.choice(sorted(ma & mb))})
            claims = [{"model": m, "supported": m in (ma & mb)} for m in ask]
            if len(ask) < 3 or all(c["supported"] for c in claims):
                return 0
            seeds.append(G.Seed("model_distinction", doc, a["pdf_page"], ask, [a["chunk_id"], b["chunk_id"]],
                                evidence=ev(a, b), reasoning=["constraint"], profile="REASONING",
                                hint=json.dumps({"model_claims": claims}, ensure_ascii=False)))
            return 1
        if rtype in ("causal", "compatibility", "procedure_reasoning"):
            base = rng.choice(pools[{"causal": "effect", "compatibility": "relation", "procedure_reasoning": "proc"}[rtype]])
            m = rng.choice(_models(base, sup))
            p = partner(base, m)
            return add(rtype, [base] + ([p] if p else []), [m])
        if rtype == "numerical":
            base = rng.choice(pools["numeric"])
            ms = _models(base, sup)
            pair = rng.sample(ms, 2) if len(ms) >= 2 and rng.random() < 0.5 else [rng.choice(ms)]
            p = partner(base, pair[0])
            return add(rtype, [base] + ([p] if p else []), sorted(pair))
        if rtype == "false_premise":
            # 같은 문서가 다루는 모델 중 이 근거의 적용 모델에 없는 모델 → 그 모델엔 해당 기능이 없다는 전제 오류
            base = rng.choice(man)
            doc_models = sorted({m for c in man if c["document_id"] == base["document_id"] for m in _models(c, sup)})
            outside = [m for m in doc_models if m not in _models(base, sup)]
            if not outside:
                return 0
            seeds.append(G.Seed("condition", base["document_id"], base["pdf_page"], [rng.choice(outside)],
                                [base["chunk_id"]], evidence=ev(base), reasoning=["false_premise"], profile="REASONING",
                                hint=json.dumps({"applies_to": _models(base, sup)}, ensure_ascii=False)))
            return 1
        if rtype == "evidence_boundary":
            base = rng.choice(pools["numeric"] + pools["proc"])
            return add(rtype, [base], [rng.choice(_models(base, sup))])
        raise ValueError(f"알 수 없는 추론 유형 {rtype}")

    for rtype, k in targets.items():
        want = max(2, int(k * oversample))
        made = tries = 0
        while made < want and tries < want * 6:
            tries += 1
            try:
                made += one(rtype)
            except (IndexError, ValueError):  # 후보 풀이 비었거나 표본 부족 → 만들 수 없는 몫은 '부족'으로 보고
                continue
    return seeds


# ------------------------------------------------------------------ 프롬프트
def build_prompt(seed: G.Seed, types_catalog: dict | None = None) -> str:
    rtype = seed.reasoning[0]
    blocks = "".join(f"[E{i}] {doc} PDF {page}쪽\n<<<\n{G.page_text(doc, page)[:EV_CHARS]}\n>>>\n"
                     for i, (doc, page) in enumerate(seed.evidence, 1))
    extra = ""
    hint = {}
    if seed.hint.startswith("{"):
        hint = json.loads(seed.hint)
    if rtype == "constraint":
        extra = ("모델별 판정(코드가 근거의 적용 모델로 정함, 바꾸지 마라): "
                 + ", ".join(f"{c['model']}={'충족' if c['supported'] else '미충족'}" for c in hint["model_claims"])
                 + ". E1의 기능과 E2의 기능을 모두 필요로 하는 사용자 상황을 만들고, 위 모델들 중 모두 충족하는 모델을 묻는다.\n")
    if rtype == "false_premise":
        extra = (f"E1 내용은 {', '.join(hint.get('applies_to', []))}에만 해당한다. 대상 모델 {seed.models[0]}은 해당하지 않는다. "
                 "질문은 그 기능·부품이 있다고 가정하고 묻고, expected_conclusion은 전제가 틀렸음을 밝힌다. "
                 "key_facts에는 E1에서 그 기능이 적용되는 모델명이나 제한 표현을 원문 그대로 넣는다.\n")
    models = " / ".join(seed.models)
    return (
        "너는 Brother 프린터 RAG 평가의 '추론' 문항 출제자다. 한국어로 실제 사용자가 물을 법한 자연스러운 질문 1개를 만든다.\n"
        f"추론 유형: {rtype} — {RULES[rtype]}\n"
        "어려움의 기준: 질문이 길거나 모델이 둘이라서가 아니라, 근거 여러 개의 사실을 찾아 연결하고 조건을 해석해야만 결론이 나와야 한다. "
        "설명서 문장을 그대로 베끼지 말고 상황을 사용자 말로 쓴다. 모델명·숫자·단위는 그대로.\n"
        + G.STYLE + extra
        + f"대상 모델: {models} (질문에 모델명을 그대로 넣는다)\n"
        + blocks
        + "출력은 JSON 하나만:\n"
        '{"question": "...", "reasoning_types": ["주 유형", "추가로 필요한 유형(선택)"], '
        '"key_facts": [["원문 표기", "표기 변형"], ...], '
        '"evidence_groups": [{"ref": "E1", "facts": ["그 근거에 원문 그대로 있는 핵심 표기"]}, ...], '
        '"required_claims": [{"model": "모델명 또는 null", "item": "항목", "value": "원문 값", "unit": "단위", "condition": "적용 조건 또는 null", "ref": "E1"}], '
        '"calculation": null 또는 {"expression": "a - b", "operands": {"a": {"value": 숫자, "ref": "E1"}, "b": {"value": 숫자, "ref": "E2"}}, "result": 숫자, "unit": "단위"}, '
        '"expected_conclusion": "근거로 도출되는 최종 결론 한 문장", "reasoning_steps": ["1단계", "2단계"], '
        '"absent_terms": ["설명서로 확인할 수 없는 부분의 핵심어 (evidence_boundary만)"], "skip": false}\n'
        "- 결론에 꼭 필요한 근거만 evidence_groups에 넣는다 (보조 근거는 넣지 않는다). 각 facts는 그 근거 쪽에 글자 그대로 있어야 한다.\n"
        "- key_facts 첫 표기는 원문에 글자 그대로 있어야 한다 (계산 결과만 예외 — calculation.result와 같은 값).\n"
        "- 근거만으로 결론을 확실히 낼 수 없거나 대상 모델 관계가 분명하지 않으면 {\"skip\": true}.\n")


# ------------------------------------------------------------------ 검증
def _num(s) -> float | None:
    try:
        return float(str(s).replace(",", ""))
    except (TypeError, ValueError):
        return None


def safe_eval(expr: str, names: dict[str, float]) -> float:
    """+ - * / 와 괄호, 피연산자 이름만 허용하는 계산."""
    def ev(n):
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.BinOp) and type(n.op) in _OPS:
            return _OPS[type(n.op)](ev(n.left), ev(n.right))
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.USub):
            return -ev(n.operand)
        if isinstance(n, ast.Name) and n.id in names:
            return names[n.id]
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)):
            return float(n.value)
        raise ValueError("허용되지 않은 식")
    return ev(ast.parse(expr, mode="eval"))


def _shingles(s: str) -> set[str]:
    t = G.norm(s)
    return {t[i:i + 3] for i in range(max(1, len(t) - 2))}


def near_duplicate(q: str, seen: list[str], threshold: float = 0.75) -> bool:
    a = _shingles(q)
    for s in seen:
        b = _shingles(s)
        if a and b and len(a & b) / len(a | b) >= threshold:
            return True
    return False


def _page_chunks(chunks: list[dict], doc: str, page: int) -> list[dict]:
    return [c for c in chunks if c["document_id"] == doc and c["pdf_page"] == page]


def verify(seed: G.Seed, out: dict | None, chunks: list[dict], seen: list[str], catalog: dict,
           difficulty: dict | None = None, page_text=None) -> tuple[dict | None, str]:
    """(문항, 버린 이유). page_text(doc, page)는 테스트에서 바꿔 끼울 수 있다."""
    page_text = page_text or G.page_text
    difficulty = difficulty or {"min_required_facts": 2, "min_reasoning_depth": 2}
    rtype = seed.reasoning[0]
    if not out or out.get("skip"):
        return None, "skip"
    q = str(out.get("question") or "").strip()
    if len(q) < 15:
        return None, "질문 없음"
    if any(m not in q for m in seed.models):
        return None, "모델명 누락"
    if near_duplicate(q, seen):
        return None, "중복"
    refs = {f"E{i}": e for i, e in enumerate(seed.evidence, 1)}
    texts = {r: G.norm(page_text(*e)) for r, e in refs.items()}
    hint = json.loads(seed.hint) if seed.hint.startswith("{") else {}
    review: list[str] = []

    # 1) 계산 재확인 (numerical은 필수)
    calc = out.get("calculation") if isinstance(out.get("calculation"), dict) else None
    calc_result = None
    if rtype == "numerical" and not calc:
        return None, "계산 없음"
    if calc:
        try:
            ops = {k: _num(v.get("value")) for k, v in (calc.get("operands") or {}).items()}
            if any(v is None for v in ops.values()) or not ops:
                return None, "계산 피연산자 오류"
            for v in (calc.get("operands") or {}).values():
                t = texts.get(v.get("ref"), "")
                raw = str(v.get("value")).rstrip("0").rstrip(".") if "." in str(v.get("value")) else str(v.get("value"))
                if G.norm(raw) not in t:
                    return None, f"계산 값이 근거에 없음: {raw}"
            got = safe_eval(str(calc.get("expression") or ""), ops)
            want = _num(calc.get("result"))
            if want is None or abs(got - want) > max(0.01, abs(got) * 1e-6):
                return None, "산술 불일치"
            calc_result = want
        except (ValueError, SyntaxError, ZeroDivisionError, AttributeError):
            return None, "계산식 오류"

    # 2) key_facts: 근거 쪽 어딘가에 있어야 함 (계산 결과만 예외)
    groups = G._fact_groups(out.get("key_facts"))
    claims_mode = rtype == "constraint"
    if not claims_mode:
        kept = []
        for g in groups:
            if any(any(G.norm(o) in t for t in texts.values()) for o in g):
                kept.append(g)
                continue
            if calc_result is not None and any(_num(re.sub(r"[^\d.\-]", "", o)) == calc_result for o in g):
                kept.append(g)
                continue
            return None, f"원문에 없음: {g[0]}"
        groups = kept

    # 3) 필수 근거 그룹: 그룹의 사실이 그 근거 쪽에 실제로 있어야 인정
    ev_groups = []
    for eg in out.get("evidence_groups") or []:
        ref = eg.get("ref")
        if ref not in refs:
            continue
        facts = [f for f in eg.get("facts") or [] if G.norm(str(f)) and G.norm(str(f)) in texts[ref]]
        if facts:
            doc, page = refs[ref]
            ev_groups.append({"ref": ref, "document_id": doc, "pdf_page": page, "facts": facts,
                              "evidence": [{"document_id": doc, "pdf_page": page}]})
    min_groups = int((catalog.get(rtype) or {}).get("min_groups", 1))
    if len(ev_groups) < min_groups:
        return None, "필수 근거 그룹 부족"
    if rtype == "cross_document" and len({g["document_id"] for g in ev_groups}) < 2:
        return None, "문서 간 결합 아님"
    if rtype == "multi_page" and len({(g["document_id"], g["pdf_page"]) for g in ev_groups}) < 2:
        return None, "복수 페이지 아님"

    # 4) 모델-값-조건 관계: 값이 근거 쪽에 있고, 모델이 있으면 그 값을 담은 청크의 적용 모델이어야 함
    claims = []
    for c in out.get("required_claims") or []:
        ref, val = c.get("ref"), str(c.get("value") or "").strip()
        if ref not in refs or not val:
            continue
        if G.norm(val) not in texts[ref]:
            return None, f"주장 값이 근거에 없음: {val}"
        model = c.get("model")
        if model:
            owners = {m for ch in _page_chunks(chunks, *refs[ref]) if G.norm(val) in G.norm(ch.get("text"))
                      for m in ch.get("applicable_models") or []}
            if owners and model not in owners:
                return None, f"다른 모델 값: {model} ≠ {sorted(owners)[:3]}"
            if not owners:
                review.append(f"'{val}' → {model} 관계를 청크로 확인 못 함 (원문 확인)")
        claims.append({k: c.get(k) for k in ("model", "item", "value", "unit", "condition", "ref")})

    # 5) 유형별 추가 확인
    model_claims = None
    if rtype == "constraint":
        model_claims = hint.get("model_claims") or []
        if not model_claims:
            return None, "모델 판정 없음"
    if rtype == "false_premise":
        if seed.models[0] in (hint.get("applies_to") or []):
            return None, "전제가 맞음"
        if not out.get("expected_conclusion"):
            return None, "결론 없음"
    absent = []
    if rtype == "evidence_boundary":
        absent = [G.norm(t) for t in out.get("absent_terms") or [] if str(t).strip()]
        if not absent:
            return None, "확인 불가 부분 없음"
        if any(all(t in G.norm(c["text"]) for t in absent) for c in chunks):
            return None, "확인 불가라던 내용이 설명서에 있음"

    # 6) 객관 복잡도와 난이도 하한
    rtypes = [rtype] + [t for t in out.get("reasoning_types") or [] if t in catalog and t != rtype]
    steps = [s for s in out.get("reasoning_steps") or [] if str(s).strip()]
    fact_n = len(groups) + len({(c["value"], c.get("model")) for c in claims if c.get("value")
                                and not any(G.norm(c["value"]) in G.norm(o) for g in groups for o in g)})
    if model_claims:
        fact_n = max(fact_n, len(model_claims))
    pages = {(g["document_id"], g["pdf_page"]) for g in ev_groups}
    complexity = {
        "model_count": len(set(seed.models)), "required_fact_count": fact_n,
        "document_count": len({d for d, _ in pages}), "page_count": len(pages),
        "required_evidence_group_count": len(ev_groups),
        "condition_count": sum(1 for c in claims if c.get("condition")) + (1 if rtype in ("conditional", "exception") else 0),
        "has_exception": rtype == "exception" or "예외" in q, "has_arithmetic": calc is not None,
        "reasoning_depth": max(len(steps), len(ev_groups)),
    }
    if complexity["required_fact_count"] < difficulty.get("min_required_facts", 2):
        return None, "난이도 미달(사실 수)"
    if complexity["reasoning_depth"] < difficulty.get("min_reasoning_depth", 2):
        return None, "난이도 미달(추론 단계)"
    if not out.get("expected_conclusion"):
        review.append("기대 결론 없음")

    gold = [{"document_id": d, "pdf_page": p} for d, p in sorted(pages)]
    item = {
        "question": q, "type": seed.qtype, "answerable": True, "key_facts": groups, "gold_evidence": gold,
        "evidence_match": "all",  # 기존 평가기: 필수 근거 쪽을 모두 인용해야 Evidence 1.0
        "evidence_groups": ev_groups, "required_claims": claims,
        "expected_conclusion": str(out.get("expected_conclusion") or "").strip(),
        "reasoning_types": rtypes, "reasoning_steps": steps, "complexity": complexity,
        "review_status": "needs_review",  # 복수 근거 문항은 사람이 원문 대조 후 approved
    }
    if model_claims:
        item["model_claims"] = model_claims
        item["key_facts"] = []
    if calc:
        item["calculation"] = calc
    if absent:
        item["absent_terms"] = out.get("absent_terms")
    gold_pages = {(g["document_id"], g["pdf_page"]) for g in gold}
    gchunks = [c["chunk_id"] for c in chunks if (c["document_id"], c["pdf_page"]) in gold_pages
               and any(G.norm(f) in G.norm(c.get("text")) for g in ev_groups for f in g["facts"])]
    if gchunks:
        item["gold_chunk_ids"] = gchunks
    if review:
        item["review"] = review
    return item, ""
