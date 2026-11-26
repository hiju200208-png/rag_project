"""S7 문항 생성기: 공식 PDF 4종의 쪽 원문으로 평가 문항을 만들고 정답 라벨을 원문과 대조한다.

- 유형·비율: data/official/question_mix.json (공개 DEV10 유형 이름 + Day-1 공식 30문항 유형 개수 + Day-2 빠른 설정 가이드).
- 출처: 각 문항은 실제 PDF 쪽(pymupdf로 뽑은 원문)에서 만든다. 청크는 '어느 쪽·어느 모델'을 고르는 데만 쓴다
  → 우리 청킹이 틀려도 라벨은 PDF 기준이라 청킹 오류를 잡아낼 수 있다.
- 라벨 검증: key_facts의 각 항목은 그 쪽 원문에 글자 그대로(공백 무시) 있어야 한다. 없으면 버린다.
  같은 값이 다른 문서(설명서 ↔ 가이드)에도 있으면 그 쪽도 정답 근거로 같이 넣는다.
- 출력: 강 님 평가기(src.evaluation.run)가 그대로 읽는 문항 JSON. results/scratch/sets/ (이 PC에만, git 제외).
  PDF에서 만든 파생 데이터라 저장소에 올리지 않는다 (공지: PDF·청크·임베딩 비공개).

실행:
    uv run python -m src.ui.qgen --n 100            # 새 100문항
    uv run python -m src.ui.qgen --n 10 --dry-run   # LLM 없이 후보만 확인
    uv run python -m src.ui.qgen --n 30 --date 2026-11-26 --profile REASONING --reasoning-only
    uv run python -m src.ui.qgen --n 50 --date 2026-11-26 --mix STRUCTURE=40,REASONING=60

평가 날짜(--date: 허용 자료 범위)와 출제 프로필(--profile/--mix: 무엇을 검증할지)은 서로 독립이다.
REASONING 문항(복수 근거)은 src/ui/qgen_reasoning.py가 만들고 검증한다.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import re
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path

from src.common.config import GENERATION, RESULTS_DIR, ROOT, metadata

KST = timezone(timedelta(hours=9))
MIX_PATH = ROOT / "data" / "official" / "question_mix.json"
CHUNKS_PATH = ROOT / "data" / "processed" / "chunks.jsonl"
DEV_PATH = ROOT / "data" / "questions.json"
SETS_DIR = RESULTS_DIR / "scratch" / "sets"
SPEC_PREFIX = "부록 > 사양"
PAGE_CHARS = 3500
VERSION = "qgen-2"  # 2: 출제 프로필·날짜 분리 · 복수 근거 REASONING · 허용 자료 범위 강제


# ------------------------------------------------------------------ 자료
NOTICES_DIR = ROOT / "data" / "notices"
# 이번 생성의 요일 출제 포인트 (generate(date=…)가 정한다). 프롬프트·후보 고르기가 함께 읽는다
FOCUS: dict = {}


def load_focus(date: str | None, notices_dir: Path = NOTICES_DIR) -> dict:
    """그 날짜(없으면 그 이전 가장 최근) 공지의 question_focus. 요일마다 공지에 맞게 출제하기 위해."""
    if not date:
        return {}
    files = sorted(p for p in notices_dir.glob("????-??-??.json") if p.stem <= date)
    for f in reversed(files):
        try:
            n = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        focus = dict(n.get("question_focus") or {})
        if focus:
            focus.setdefault("label", n.get("label", ""))
            focus["notice"] = f.name
            return focus
    return {}


def load_mix(path: Path = MIX_PATH) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def supported_models(meta: dict | None = None) -> list[str]:
    seen: list[str] = []
    for d in (meta or metadata())["documents"]:
        for m in d["target_models"]:
            if m not in seen:
                seen.append(m)
    return seen


def out_of_scope_models(meta: dict | None = None) -> list[str]:
    sup = set(supported_models(meta))
    return sorted({m for d in (meta or metadata())["documents"] for m in d.get("out_of_scope_models", [])} - sup)


def load_chunks(path: Path = CHUNKS_PATH, allowed_docs: list[str] | set[str] | None = None) -> list[dict]:
    """청크 목록. allowed_docs를 주면 그 문서만 (평가 날짜에 허용된 공식 자료 밖은 출제에 쓰지 않는다)."""
    allowed = set(allowed_docs) if allowed_docs else None
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            c = json.loads(line)
            if allowed is not None and c.get("document_id") not in allowed:
                continue
            c["pdf_page"] = int(c["pdf_page"])
            models = c.get("applicable_models")
            if isinstance(models, str):  # 일부 청크 파일은 리스트를 문자열로 저장
                models = re.findall(r"[A-Z]{2,3}-[A-Z]\d{3,4}[A-Z]*", models)
            c["applicable_models"] = models or []
            out.append(c)
    return out


@lru_cache(maxsize=4)
def _pdf(doc_id: str):
    import pymupdf

    local = {d["document_id"]: d["local_file"] for d in metadata()["documents"]}
    return pymupdf.open(ROOT / local[doc_id])


@lru_cache(maxsize=2048)
def page_text(doc_id: str, page: int) -> str:
    """PDF 원문 (1부터 세는 쪽). 청크가 아니라 PDF에서 바로 뽑는다."""
    return _pdf(doc_id)[page - 1].get_text("text")


def norm(s: str) -> str:
    return re.sub(r"\s+", "", s or "").lower()


# ------------------------------------------------------------------ 씨앗 (어느 쪽 · 어느 모델로 만들지)
@dataclass
class Seed:
    qtype: str
    doc: str
    page: int
    models: list[str]
    chunk_ids: list[str] = field(default_factory=list)
    hint: str = ""  # 프롬프트에 줄 세부 지시 (예: 사양표 밖 기능 수치)
    evidence: list[tuple[str, int]] = field(default_factory=list)  # 복수 근거 (문서, 쪽). 비면 (doc, page) 하나
    reasoning: list[str] = field(default_factory=list)  # REASONING 추론 유형 (비면 단일 쪽 주제 문항)
    profile: str = ""  # 출제 프로필 (BASELINE · SCALE · STRUCTURE · REASONING)


def _has_number(text: str) -> bool:
    return bool(re.search(r"\d", text))


def build_seeds(chunks: list[dict], mix: dict, n_by_type: dict[str, int], rng: random.Random) -> list[Seed]:
    """유형별 목표 개수의 약 2배 후보 (라벨 검증에서 떨어지는 몫까지)."""
    sup = set(supported_models())
    by_page: dict[tuple[str, int], list[dict]] = {}
    for c in chunks:
        by_page.setdefault((c["document_id"], c["pdf_page"]), []).append(c)

    def models_of(cs: list[dict]) -> list[str]:
        return sorted({m for c in cs for m in c["applicable_models"] if m in sup})

    spec = [c for c in chunks if (c.get("section") or "").startswith(SPEC_PREFIX) and _has_number(c["text"])
            and models_of([c])]
    factual = [c for c in chunks if c["document_id"].startswith("MAN") and not (c.get("section") or "").startswith(SPEC_PREFIX)
               and re.search(r"\d+\s*(?:개|매|장|시간|분|초|%|mm|kg|W|ppm|dpi|페이지|번)", c["text"]) and models_of([c])]
    qsg = [c for c in chunks if c["document_id"].startswith("QSG") and models_of([c]) and len(c["text"]) > 60]
    man_proc = [c for c in chunks if c["document_id"].startswith("MAN") and models_of([c])
                and re.search(r"누르|선택하|여십시오|닫으십시오|연결하", c["text"]) and len(c["text"]) > 120
                and not (c.get("section") or "").startswith(SPEC_PREFIX)]
    multi_pages = [k for k, cs in by_page.items() if k[1] and any((c.get("section") or "").startswith(SPEC_PREFIX) for c in cs)
                   and len(models_of(cs)) >= 2]
    # 문제 해결·유지보수: 설명서 '문제 해결'·'일반 유지보수' 절 (증상 → 조치)
    trouble = [c for c in chunks if c["document_id"].startswith("MAN") and models_of([c]) and len(c["text"]) > 80
               and re.match(r"(?:문제 해결|일반 유지보수)", c.get("section") or "")]
    # 각주·예외·적용 조건: '~모델에서만', '~경우에만', '지원되지 않', 사양 각주(측정 조건)
    cond = [c for c in chunks if models_of([c]) and len(c["text"]) > 40
            and re.search(r"모델에서만|모델만 해당|에만 해당|경우에만|지원되지 않|사용할 수 없|측정|기준으로|제외", c["text"])]
    # Hidden 패턴: 기능 동시 사용·상호 배제, 동작의 결과·영향 ("~하면 ~됩니다")
    relation = [c for c in chunks if models_of([c]) and len(c["text"]) > 60
                and re.search(r"동시에|함께 사용|하나만|둘 중|중 하나|선택한 경우", c["text"])]
    effect = [c for c in chunks if c["document_id"].startswith("MAN") and models_of([c]) and len(c["text"]) > 60
              and re.search(r"(?:끄면|재설정하면|분리하면|꺼지면|삭제됩니다|유지됩니다|초기화됩니다)", c["text"])]
    # Hidden 패턴: 두 모델 각각의 메뉴 경로 — 같은 쪽에 적용 모델이 다른 메뉴·절차 청크가 있는 쪽
    menu_pages = [k for k, cs in by_page.items() if k[0].startswith("MAN")
                  and len({tuple(models_of([c])) for c in cs if "[" in c["text"] and models_of([c])}) >= 2]

    # STRUCTURE: 그림·도해 번호·위치 표시를 참조하는 청크, 모델 목록이 붙은 표 행(유사 모델 혼동 재료)
    figure = [c for c in chunks if models_of([c]) and len(c["text"]) > 40
              and re.search(r"\(\d\)|[①②③④⑤]|그림|도해", c["text"])]
    model_rows = [c for c in spec if c.get("chunk_type") == "table_row" and re.search(r"\((?:DCP|MFC|HL)-", c["text"])]

    def balanced(pool: list[dict], k: int) -> list[dict]:  # 잉크젯·레이저 반반
        ink = [c for c in pool if "INKJET" in c["document_id"]]
        las = [c for c in pool if "LASER" in c["document_id"]]
        out = rng.sample(ink, min(len(ink), (k + 1) // 2)) + rng.sample(las, min(len(las), k // 2))
        rng.shuffle(out)
        return out

    seeds: list[Seed] = []
    want = {t: max(2, int(n * 2)) for t, n in n_by_type.items()}
    # spec: 사양표 + 일반 쪽 기능 수치. STRUCTURE 요일은 사양표 몫의 절반을 모델 목록이 붙은 표 행에서 (모델별 값 구분)
    k_fact = round(want.get("spec", 0) * float(mix.get("spec_non_appendix_ratio", 0.2)))
    k_rows = (want.get("spec", 0) - k_fact) // 2 if FOCUS.get("table_rows") else 0
    for c in balanced(model_rows, k_rows):
        seeds.append(Seed("spec", c["document_id"], c["pdf_page"], [rng.choice(models_of([c]))], [c["chunk_id"]],
                          hint="같은 표 행에 여러 모델의 값이 있다. 대상 모델의 행·열에 해당하는 값과 단위만 묻고, 다른 모델 값과 헷갈리지 않게"))
    for c in balanced(spec, want.get("spec", 0) - k_fact - k_rows):
        seeds.append(Seed("spec", c["document_id"], c["pdf_page"], [rng.choice(models_of([c]))], [c["chunk_id"]]))
    for c in balanced(factual, k_fact):
        seeds.append(Seed("spec", c["document_id"], c["pdf_page"], [rng.choice(models_of([c]))], [c["chunk_id"]],
                          hint="사양표가 아닌 본문 쪽의 기능·수치(개수·시간·매수 등)를 묻는다"))
    # 복합: 같은 쪽 두 항목(사양) · 결과·영향 · 기능 동시 사용을 고르게 (Hidden Day-2 복합 유형)
    k_comp = want.get("compound", 0)
    k_rel, k_eff = k_comp // 4, k_comp // 4
    for c in balanced(spec, k_comp - k_rel - k_eff):
        seeds.append(Seed("compound", c["document_id"], c["pdf_page"], [rng.choice(models_of([c]))], [c["chunk_id"]]))
    for c in balanced(relation, k_rel):
        seeds.append(Seed("compound", c["document_id"], c["pdf_page"], [rng.choice(models_of([c]))], [c["chunk_id"]],
                          hint="두 기능을 함께(동시에) 쓸 수 있는지와 그 이유·조건을 묻는다. 원문이 '하나만'·'동시에 사용할 수 없' 등 관계를 분명히 말할 때만"))
    for c in balanced(effect, k_eff):
        seeds.append(Seed("compound", c["document_id"], c["pdf_page"], [rng.choice(models_of([c]))], [c["chunk_id"]],
                          hint="어떤 동작을 하면 무엇이 어떻게 되는지(결과·영향)와 관련 값 하나를 한 질문에서 묻는다 (예: '~하면 어떻게 되나요? 그리고 ~는 얼마인가요?')"))
    # 비교: 사양 값 비교 + 두 모델 각각의 메뉴 경로 (Hidden Day-2에서 비교 5문항 중 3문항)
    k_menu = want.get("model_distinction", 0) * 2 // 5
    pairs: set[tuple] = set()  # 두 모델이 나오는 쪽이 적어 같은 쪽을 다른 모델 쌍으로 다시 쓴다
    for pages, k, hint in ((menu_pages, k_menu, ("두 모델에서 같은 기능을 켜거나 바꾸는 메뉴 경로·버튼이 각각 무엇인지 묻는다. "
                            "key_facts는 모델별 메뉴 이름 2개 (원문의 [ ] 안 이름)")),
                           (multi_pages, want.get("model_distinction", 0) - k_menu, "")):
        made = 0
        for _ in range(k * 4):
            if not pages or made >= k:
                break
            key = rng.choice(pages)
            if hint:  # 메뉴 비교: 적용 범위가 다른 두 메뉴 청크에서 한 모델씩 (같은 메뉴를 공유하는 두 모델이면 비교가 안 됨)
                scopes = list({tuple(models_of([c])) for c in by_page[key] if "[" in c["text"] and models_of([c])})
                s1, s2 = rng.sample(scopes, 2)
                only1, only2 = sorted(set(s1) - set(s2)), sorted(set(s2) - set(s1))
                if not only1 or not only2:
                    continue
                pair = tuple(sorted((rng.choice(only1), rng.choice(only2))))
            else:
                ms = models_of(by_page[key])
                similar = [(a, b) for i, a in enumerate(ms) for b in ms[i + 1:] if a[:5] == b[:5]]
                # STRUCTURE: 같은 계열(예: DCP-T···끼리) 유사 모델을 먼저 — 헷갈리기 쉬운 값 비교
                pair = tuple(sorted(rng.choice(similar) if FOCUS.get("similar_models") and similar
                                    else rng.sample(ms, 2)))
            if (key, pair) in pairs:
                continue
            pairs.add((key, pair))
            made += 1
            seeds.append(Seed("model_distinction", key[0], key[1], list(pair), [c["chunk_id"] for c in by_page[key]],
                              hint=hint))
    k_qsg = round(want.get("procedure", 0) * float(mix.get("procedure_qsg_ratio", 0.7)))
    for c in balanced(qsg, k_qsg):
        seeds.append(Seed("procedure", c["document_id"], c["pdf_page"], [rng.choice(models_of([c]))], [c["chunk_id"]],
                          hint="빠른 설정 가이드의 설치·초기 설정 단계"))
    for c in balanced(man_proc, want.get("procedure", 0) - k_qsg):
        seeds.append(Seed("procedure", c["document_id"], c["pdf_page"], [rng.choice(models_of([c]))], [c["chunk_id"]],
                          hint="메뉴 경로의 앞 단계 일부를 질문에 주고(예: '~설정으로 들어간 다음') 그다음 고를 메뉴나 설정값을 묻는다"))
    for c in balanced(trouble, want.get("troubleshooting", 0)):
        seeds.append(Seed("troubleshooting", c["document_id"], c["pdf_page"], [rng.choice(models_of([c]))],
                          [c["chunk_id"]]))
    for c in balanced(figure, want.get("figure", 0)):
        seeds.append(Seed("figure", c["document_id"], c["pdf_page"], [rng.choice(models_of([c]))], [c["chunk_id"]]))
    for c in balanced(cond, want.get("condition", 0)):
        seeds.append(Seed("condition", c["document_id"], c["pdf_page"], [rng.choice(models_of([c]))], [c["chunk_id"]]))
    # 근거 없는 질문: 지원 10종 밖 모델(실제 기능 질문) + 설명서에 없는 정보
    k_oos = round(want.get("insufficient_info", 0) * float(mix.get("insufficient_out_of_scope_ratio", 0.4)))
    oos = out_of_scope_models()
    for c in rng.sample(spec + qsg, min(len(spec + qsg), k_oos)):
        seeds.append(Seed("insufficient_info", c["document_id"], c["pdf_page"], [rng.choice(oos)], [c["chunk_id"]],
                          hint="out_of_scope"))
    for _ in range(want.get("insufficient_info", 0) - k_oos):
        seeds.append(Seed("insufficient_info", "", 0, [rng.choice(sorted(sup))], hint="absent"))
    return seeds


# ------------------------------------------------------------------ 프롬프트
_RULES = {
    "spec": "대상 모델 1개의 값 하나를 묻는 질문. 답이 숫자·단위·이름처럼 짧고 분명해야 한다.",
    "compound": "대상 모델 1개에 대해 서로 다른 두 항목을 한 질문에서 묻는다 (예: '~와 ~는 각각 얼마입니까?'). key_facts는 2개.",
    "model_distinction": "두 대상 모델을 비교한다. 각 모델의 값을 묻거나('각각 얼마입니까?') 어느 모델이 지원하는지 묻는다. "
                         "원문에서 두 모델의 값이 분명히 구분될 때만 만든다. key_facts는 모델별 값 2개(또는 지원 모델명).",
    "procedure": "대상 모델의 설치·설정·연결 절차에서 사용자가 해야 할 구체적인 동작이나 메뉴 경로, 순서를 묻는다. "
                 "key_facts는 원문의 핵심 동작·메뉴 이름·버튼 이름 1~2개.",
    "troubleshooting": "사용자가 겪는 증상이나 LCD 오류 메시지를 말하고 무엇을 해야 하는지 묻는다 "
                       "(예: '~라는 메시지가 떠요. 어떻게 해야 하나요?'). 증상은 원문 표현을 쓰되 사용자 말투로. "
                       "key_facts는 원문의 핵심 조치(부품 이름·메뉴·버튼·확인할 것) 1~2개.",
    "figure": "그림·도해의 번호·위치 표시((1)·① 등)나 캡션이 가리키는 부품·위치·방향과 그 설명·값을 묻는다 "
              "(예: '~그림에서 2번으로 표시된 부분은 무엇이고 어떻게 해야 하나요?', '~의 위쪽 여백은 얼마인가요?'). "
              "원문에서 번호·표시와 설명이 분명히 연결될 때만. key_facts는 원문의 부품 이름·값 1~2개.",
    "condition": "적용 조건·예외를 묻는다: 어떤 모델·상황에서만 되는지, 측정 조건(각주), 지원되지 않는 경우 등. "
                 "(예: '~ 값은 어떤 조건에서 측정한 값입니까?', '~ 기능은 어떤 경우에 사용할 수 없습니까?'). "
                 "key_facts는 원문의 조건·예외를 나타내는 핵심 표현 1~2개.",
}
_ABSENT = ("대상 모델에 대해 공식 사용자 설명서·빠른 설정 가이드에 절대 나오지 않을 정보를 묻는 자연스러운 질문을 만든다. "
           "절반은 그럴듯한 기술 주제로 만든다 (예: 특정 OS·플랫폼용 드라이버 설치 절차, 음성 비서·스마트홈 연동, "
           "정부 인증 등급, 펌웨어 버전 이력, 클라우드 서비스 연동). 나머지는 가격·출시일·판매량·A/S 운영 시간·구매처 같은 정보. "
           "사양표에 있을 법한 값(속도·무게·전력 등)이나 설명서에 있을 법한 일반 기능은 실제로 있을 수 있으니 묻지 마라.")
# Hidden 출제 문체 (Day-1·2 공식 문항에서 관찰, 원문은 쓰지 않음): 설명서 용어를 그대로 쓰지 않고 풀어서 묻는다
STYLE = ("문체: 설명서의 메뉴·기능·부품 이름을 질문에 그대로 쓰지 말고, 그 기능이 하는 일을 사용자가 아는 말로 풀어 쓴다 "
         "(예: '수동 급지 슬롯' → '종이를 한 장씩 손으로 넣는 곳', '[Wi-Fi 네트워크 찾기]' → '주변 무선 공유기를 찾는 메뉴'). "
         "모델명·숫자·단위는 그대로 쓴다. key_facts는 반드시 원문 표기(메뉴 이름·값) 그대로.\n")


def _dev_examples(qtype: str) -> str:
    try:
        dev = json.loads(DEV_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    ex = [q for q in dev if q.get("type") == qtype] or [q for q in dev if q.get("type") == "spec"]
    return "\n".join(f"- {q['question']} → key_facts {json.dumps(q.get('key_facts'), ensure_ascii=False)}" for q in ex[:3])


def build_prompt(seed: Seed) -> str:
    head = ("너는 Brother 프린터 RAG 평가 문항 출제자다. 한국어로, 실제 사용자가 물을 법한 자연스러운 질문 1개를 만든다.\n"
            f"공개 DEV 문항 예시 (말투·길이 참고):\n{_dev_examples(seed.qtype)}\n\n")
    out_fmt = ('출력은 JSON 하나만: {"question": "...", "key_facts": [["값", "표기 변형"...], ...], "skip": false}\n'
               "- key_facts의 각 항목은 '이 중 하나만 들어 있으면 정답'인 표기 목록이다. 첫 표기는 원문에 글자 그대로 있어야 한다.\n"
               "- key_facts는 답의 핵심 값만 짧게 쓴다 (예: '34페이지', '920 W', '128 MB', '[Wi-Fi 네트워크 찾기]'). "
               "문장·괄호 설명·'최대'·'약' 같은 꾸밈말은 빼고, 변형에는 공백·단위 표기 차이만 넣는다.\n"
               "- '예', '확인' 같은 한두 글자 일반 단어는 key_facts로 쓰지 않는다.\n"
               "- 원문만으로 확실히 답할 수 없거나 대상 모델 값이 분명하지 않으면 {\"skip\": true}.\n")
    if seed.qtype == "insufficient_info" and seed.hint == "absent":
        return (head + f"대상 모델: {seed.models[0]}\n규칙: {_ABSENT}\n"
                '출력은 JSON 하나만: {"question": "...", "check_terms": ["설명서에 이 단어들이 함께 나오면 버릴 핵심어 2~3개"]}')
    text = page_text(seed.doc, seed.page)[:PAGE_CHARS]
    if seed.qtype == "insufficient_info":
        return (head + f"아래 원문은 다른 형제 모델 기준이다. 질문의 대상 모델은 지원 범위 밖인 {seed.models[0]}이다.\n"
                f"원문에 있는 기능·사양 하나를 {seed.models[0]} 모델에 대해 묻는 질문을 만든다 (모델명을 질문에 그대로 넣는다).\n"
                f"원문 ({seed.doc} PDF {seed.page}쪽):\n<<<\n{text}\n>>>\n"
                '출력은 JSON 하나만: {"question": "..."}')
    models = " / ".join(seed.models)
    focus = ""
    if FOCUS.get("instructions"):
        focus = (f"오늘({FOCUS.get('label', '')} {FOCUS.get('stage', '')}) 공지 출제 포인트 — 이 질문이 이 중 하나 이상을 시험하게 만든다:\n"
                 + "".join(f"- {x}\n" for x in FOCUS["instructions"]))
    return (head + f"유형 규칙: {_RULES[seed.qtype]}\n" + STYLE + focus + (f"추가 지시: {seed.hint}\n" if seed.hint else "")
            + f"대상 모델: {models} (질문에 모델명을 그대로 넣는다. 원문에 이 모델에 해당하는 값이 없으면 skip)\n"
            f"원문 ({seed.doc} PDF {seed.page}쪽):\n<<<\n{text}\n>>>\n" + out_fmt)


# ------------------------------------------------------------------ LLM
@lru_cache(maxsize=1)
def _client():
    from dotenv import load_dotenv
    from openai import OpenAI

    load_dotenv(ROOT / ".env")
    if not os.environ.get("OPENAI_API_KEY"):
        raise RuntimeError("OPENAI_API_KEY가 없습니다 (.env)")
    return OpenAI(timeout=60, max_retries=2)


def call_llm(prompt: str) -> tuple[dict | None, int]:
    kwargs = {}
    if GENERATION.get("temperature") is not None:
        kwargs["temperature"] = GENERATION["temperature"]
    r = _client().chat.completions.create(model=GENERATION["model"], messages=[{"role": "user", "content": prompt}],
                                          **kwargs)
    tokens = int(getattr(r.usage, "total_tokens", 0) or 0)
    text = (r.choices[0].message.content or "").strip()
    m = re.search(r"\{.*\}", text, re.DOTALL)
    try:
        return (json.loads(m.group(0)) if m else None), tokens
    except ValueError:
        return None, tokens


# ------------------------------------------------------------------ 검증 · 문항 만들기
_CORE = re.compile(r"\d[\d,.]*\s*(?:[x×]\s*\d[\d,.]*\s*)?(?:페이지|매|장|개|시간|분|초|%|mm|cm|kg|g|W|V|Hz|MB|GB|dpi|ppm|dB|°C|℃)?")
_GENERIC = {"예", "아니요", "확인", "ok", "선택", "누릅니다"}


def _fact_groups(raw) -> list[list[str]]:
    """key_facts 정리: 너무 짧거나 일반적인 표기는 빼고, '분당 최대 34페이지' 같은 표기에는 '34페이지' 핵심 변형을 더한다."""
    groups = []
    for g in raw or []:
        opts = [str(x).strip() for x in (g if isinstance(g, list) else [g]) if str(x).strip()]
        opts = [o for o in opts if len(norm(o)) >= 2 and norm(o) not in _GENERIC]
        for o in list(opts):
            m = _CORE.search(o)
            core = m.group(0).strip() if m else ""
            # 단위가 붙은 핵심 값만 더한다 ('148 - 355.6mm'에서 '148'처럼 숫자만 남으면 아무 답에나 맞음)
            if core and norm(core) != norm(o) and re.search(r"[^\d\s.,x×-]", core) and core not in opts:
                opts.append(core)
        for o in list(opts):  # 답에서 흔히 바꿔 쓰는 기호: 1200 × 1800 ↔ x, 148 - 355.6 ↔ ~ · – (en dash)
            for a, b in (("×", "x"), ("x", "×"), (" - ", "~"), ("-", "~"), ("-", "–"), ("~", "–")):
                if a in o and re.search(r"\d\s*" + re.escape(a.strip()) + r"\s*\d", o):
                    v = o.replace(a, b)
                    if v not in opts:
                        opts.append(v)
            bare = re.sub(r"\s*\([^)]*\)", "", o).strip()  # 'IEEE 802.11a/b/g/n(인프라)' → 괄호 설명 없이도 정답
            if bare and bare != o and len(norm(bare)) >= 2 and bare not in opts:
                opts.append(bare)
            m = re.fullmatch(r"(\d[\d,.]*)\s*([가-힣]+)", o)  # '200 위치' → '200개 위치'
            if m and m.group(2) not in ("개", "매", "장", "회", "분", "초", "번", "시간", "페이지"):
                v = f"{m.group(1)}개 {m.group(2)}"
                if v not in opts:
                    opts.append(v)
        if len(opts) > 1:  # 숫자만 있는 표기는 다른 표기가 있으면 뺀다
            opts = [o for o in opts if not re.fullmatch(r"[\d\s.,]+", o)] or opts
        if opts:
            groups.append(opts)
    return groups


def verify(seed: Seed, out: dict | None, chunks_by_id: dict[str, dict], all_chunks: list[dict],
           seen: set[str]) -> tuple[dict | None, str]:
    """(문항, 버린 이유). 라벨은 PDF 원문과 대조한다."""
    if not out or out.get("skip"):
        return None, "skip"
    q = str(out.get("question") or "").strip()
    if len(q) < 8:
        return None, "질문 없음"
    if norm(q) in seen:
        return None, "중복"
    for m in seed.models:
        if m not in q:
            return None, "모델명 누락"
    if seed.qtype == "insufficient_info":
        if seed.hint == "absent":
            terms = [norm(t) for t in out.get("check_terms") or [] if str(t).strip()]
            if not terms:
                return None, "check_terms 없음"
            hit = [c for c in all_chunks if all(t in norm(c["text"]) for t in terms)]
            if hit:
                return None, f"설명서에 있음({hit[0]['chunk_id']})"
        return {"question": q, "answerable": False}, ""
    groups = _fact_groups(out.get("key_facts"))
    need = 2 if seed.qtype in ("compound", "model_distinction") else 1
    if seed.qtype == "model_distinction" and len(groups) == 1 and any(m in o for o in groups[0] for m in seed.models):
        need = 1  # '어느 모델이 지원합니까?' → 답이 모델명 하나
    if len(groups) < need:
        return None, "key_facts 부족"
    page = norm(page_text(seed.doc, seed.page))
    for g in groups:
        if not any(norm(o) in page for o in g):
            return None, f"원문에 없음: {g[0]}"
        if len(norm(g[0])) < 1:
            return None, "빈 값"
    gold = [{"document_id": seed.doc, "pdf_page": seed.page}]
    # 같은 값이 다른 문서(설명서 ↔ 가이드)의 같은 모델 쪽에도 있으면 정답 근거로 같이 인정
    for c in all_chunks:
        if c["document_id"] == seed.doc or not set(seed.models) & set(c["applicable_models"]):
            continue
        t = norm(c["text"])
        if all(any(norm(o) in t for o in g) for g in groups):
            e = {"document_id": c["document_id"], "pdf_page": c["pdf_page"]}
            if e not in gold:
                gold.append(e)
        if len(gold) >= 3:
            break
    gold_pages = {(e["document_id"], e["pdf_page"]) for e in gold}
    gold_chunks = [c["chunk_id"] for c in all_chunks if (c["document_id"], c["pdf_page"]) in gold_pages
                   and all(any(norm(o) in norm(c["text"]) for o in g) for g in groups)]
    item = {"question": q, "answerable": True, "key_facts": groups, "gold_evidence": gold}
    if gold_chunks:
        item["gold_chunk_ids"] = gold_chunks
    review = _review_reasons(seed, groups, all_chunks)
    if review:
        item["review"] = review
    return item, ""


def _review_reasons(seed: Seed, groups: list[list[str]], all_chunks: list[dict]) -> list[str]:
    """사람이 확인할 점. 값이 쪽에는 있지만 그 모델용 청크에서 확인되지 않으면 다른 모델 값일 수 있다."""
    page_chunks = [c for c in all_chunks if c["document_id"] == seed.doc and c["pdf_page"] == seed.page]
    out = []
    for g in groups:
        owners = {m for c in page_chunks if any(norm(o) in norm(c["text"]) for o in g) for m in c["applicable_models"]}
        if not owners & set(seed.models):
            out.append(f"'{g[0]}'이 {'/'.join(seed.models)} 청크에서 확인 안 됨 (다른 모델 값이거나 청킹 문제)")
    if seed.qtype == "model_distinction" and len(groups) == 2 and norm(groups[0][0]) == norm(groups[1][0]):
        out.append("두 모델 값이 같음 (비교 변별력 낮음)")
    if seed.qtype in ("procedure", "troubleshooting", "condition") and any(
            len(norm(g[0])) > 14 and "[" not in g[0] for g in groups):
        out.append("정답 값이 긴 문장 (다르게 말하면 오답 처리될 수 있음)")
    return out


def preset(mix: dict, name: str | None = None) -> dict:
    """question_mix.json의 생성 구성. 예전 파일(generate100만 있는 형식)도 읽는다."""
    presets = mix.get("presets") or {}
    name = name or mix.get("default_preset")
    if name in presets:
        return presets[name]
    return {"label": "기본", "counts": mix.get("generate100", {}), "split": {"dev": 60, "val": 20, "holdout": 20}}


def plan_counts(n: int, counts: dict[str, int]) -> dict[str, int]:
    """구성 비율을 n문항으로 환산 (합이 정확히 n, 비율 0인 유형은 0). 최대 나머지 방식."""
    from src.ui.s7ops import plan_counts as exact

    return {t: k for t, k in exact(n, counts).items() if k}


def _leak_key(q: dict) -> str:
    """같은 근거 쪽을 쓰는 문항은 같은 구분에 둔다 (개발용으로 튜닝한 쪽이 최종 독립 평가에 새지 않게)."""
    ev = sorted((e["document_id"], e["pdf_page"]) for e in q.get("gold_evidence") or [])
    return json.dumps(ev[:1]) if ev else q.get("query_id", "")


def assign_split(items: list[dict], split: dict[str, int], rng: random.Random) -> None:
    """유형마다 같은 비율로 개발·검증·최종 독립을 나눈다 (최종 독립은 튜닝에 쓰지 않는 문항).
    같은 근거 쪽을 공유하는 문항 묶음은 한 구분으로 (유사 문항 누수 방지)."""
    total = sum(split.values()) or 1
    by_type: dict[str, list[dict]] = {}
    for q in items:
        by_type.setdefault(q.get("profile", "") + "/" + q.get("type", ""), []).append(q)
    for qs in by_type.values():
        clusters: dict[str, list[dict]] = {}
        for q in qs:
            clusters.setdefault(_leak_key(q), []).append(q)
        groups = list(clusters.values())
        rng.shuffle(groups)
        names = list(split)
        quota = {s: round(len(qs) * v / total) for s, v in split.items()}
        filled = {s: 0 for s in names}
        for g in groups:  # 작은 쪽(검증·독립)을 먼저 채우고 나머지는 개발용
            s = next((s for s in names[1:] if filled[s] + len(g) <= quota[s]), names[0])
            filled[s] += len(g)
            for q in g:
                q["split"] = s


def _corpus_fingerprint() -> str | None:
    """색인 Manifest fingerprint (없으면 청크 파일 SHA-256 앞 16자)."""
    try:
        return json.loads((ROOT / "index" / "manifest.json").read_text(encoding="utf-8")).get("fingerprint")
    except (OSError, ValueError):
        pass
    try:
        import hashlib

        return hashlib.sha256(CHUNKS_PATH.read_bytes()).hexdigest()[:16]
    except OSError:
        return None


def resolve_targets(n: int, *, date: str | None = None, profile: str | None = None,
                    profile_weights: dict[str, float] | None = None, reasoning_only: bool = False,
                    custom: dict[str, float] | None = None, preset_name: str | None = None,
                    mix: dict | None = None) -> dict[str, dict[str, int]]:
    """{프로필: {유형: 문항 수}}. 평가 날짜는 문항 유형을 강제로 정하지 않는다 —
    프로필·혼합 비율을 주지 않았을 때만 그 날짜 공지의 기본 프로필(question_focus.profile)을 기본값으로 쓴다."""
    from src.ui import s7ops

    profiles = s7ops.load_profiles()
    if profile_weights:
        return s7ops.mix_targets(n, profile_weights, profiles, reasoning_only=reasoning_only)
    if profile and profile != "MIXED":
        return {profile: s7ops.profile_targets(profile, n, profiles, reasoning_only=reasoning_only, custom=custom)}
    if profile == "MIXED":
        w = (profiles.get("profiles", {}).get("MIXED") or {}).get("default_weights") or {}
        return s7ops.mix_targets(n, w, profiles, reasoning_only=reasoning_only)
    mix = mix or load_mix()
    focus = load_focus(date)
    if not preset_name and focus.get("profile") in (profiles.get("profiles") or {}):
        return {focus["profile"]: s7ops.profile_targets(focus["profile"], n, profiles)}
    name = preset_name or focus.get("preset") or mix.get("default_preset")
    return {f"LEGACY:{name}": plan_counts(n, preset(mix, name)["counts"])}


def _profile_focus(name: str, profiles: dict) -> dict:
    p = (profiles.get("profiles") or {}).get(name) or {}
    return {"stage": name, "label": p.get("label", name), "profile": name, "instructions": p.get("instructions") or [],
            "table_rows": bool(p.get("table_rows")), "similar_models": bool(p.get("similar_models"))}


def _topic_complexity(q: dict) -> dict:
    models = (q.get("source") or {}).get("models") or []
    pages = {(e["document_id"], e["pdf_page"]) for e in q.get("gold_evidence") or []}
    return {"model_count": len(models), "required_fact_count": len(q.get("key_facts") or []),
            "document_count": len({d for d, _ in pages}), "page_count": len(pages),
            "required_evidence_group_count": min(1, len(pages)),
            "condition_count": 1 if q.get("type") == "condition" else 0, "has_exception": False,
            "has_arithmetic": False, "reasoning_depth": 1}


def generate(n: int, seed_value: str, mix: dict | None = None, workers: int = 6,
             log=print, preset_name: str | None = None, date: str | None = None, *,
             profile: str | None = None, profile_weights: dict[str, float] | None = None,
             reasoning_only: bool = False, custom: dict[str, float] | None = None,
             llm=None, chunks: list[dict] | None = None) -> tuple[list[dict], dict]:
    """문항 생성. date = 평가 날짜(허용 자료 범위), profile/profile_weights = 무엇을 검증할지 (서로 독립).
    llm(prompt) -> (dict|None, tokens)를 주면 그걸로 호출한다 (테스트·Mock)."""
    from src.ui import qgen_reasoning as R
    from src.ui import s7ops

    mix = mix or load_mix()
    profiles = s7ops.load_profiles()
    catalog = profiles.get("reasoning_types") or {}
    targets = resolve_targets(n, date=date, profile=profile, profile_weights=profile_weights,
                              reasoning_only=reasoning_only, custom=custom, preset_name=preset_name, mix=mix)
    allowed = s7ops.allowed_documents(date) if date else None
    chunks = chunks if chunks is not None else load_chunks(allowed_docs=allowed)
    if allowed:
        chunks = [c for c in chunks if c["document_id"] in set(allowed)]
    by_id = {c["chunk_id"]: c for c in chunks}
    rng = random.Random(seed_value)
    call = llm or call_llm
    log(f"[범위] 평가 날짜 {date or '-'} · 허용 자료 {', '.join(allowed) if allowed else '전체'} · 청크 {len(chunks)}")
    log("[계획] 목표 " + str(n) + "문항 · " + " · ".join(f"{p} {sum(t.values())} {dict(t)}" for p, t in targets.items()))
    items_all: list[dict] = []
    rejects: Counter = Counter()
    made: dict[str, dict[str, int]] = {}
    seen: set[str] = set()
    seen_list: list[str] = []
    tokens = 0
    started = time.time()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for pname, tmap in targets.items():
            legacy = pname.startswith("LEGACY:")
            focus = load_focus(date) if legacy else _profile_focus(pname, profiles)
            diff = (profiles.get("difficulty") or {}).get(pname) or {}
            part: dict[str, int] = dict(tmap)
            reg = part.pop("regression", 0)  # REASONING의 회귀 몫은 STRUCTURE 주제 유형으로
            jobs = []
            if reg:
                jobs.append(("regression", plan_counts(reg, profiles["profiles"]["STRUCTURE"]["counts"]),
                             _profile_focus("STRUCTURE", profiles)))
            if part:
                jobs.append(("main", part, focus))
            for kind, want, fx in jobs:
                FOCUS.clear()
                FOCUS.update(fx)
                got: dict[str, list[dict]] = {t: [] for t in want}
                is_r = pname == "REASONING" and kind == "main"
                for rnd in range(1, 5):  # 검증에서 떨어진 유형만 다시 뽑는다 (쉬운 유형으로 대체하지 않음)
                    short = {t: k - len(got[t]) for t, k in want.items() if len(got[t]) < k}
                    if not short:
                        break
                    pending = R.build_seeds(chunks, short, rng) if is_r else build_seeds(chunks, mix, short, rng)
                    if rnd > 1:
                        log(f"[보충 {rnd}회차] {pname}/{kind} 부족 {short} · 후보 {len(pending)}개")
                    tokens += _run_round(pool, pending, want, got, rejects, seen, by_id, chunks, workers, n, log,
                                         call=call, reasoning=is_r, catalog=catalog, difficulty=diff,
                                         seen_list=seen_list)
                for qs in got.values():
                    for q in qs:
                        q["profile"] = "STRUCTURE" if kind == "regression" else ("LEGACY" if legacy else pname)
                        q.setdefault("reasoning_types", [])
                        if kind == "regression":
                            q["regression"] = True
                    items_all += qs
                made[f"{pname}/regression" if kind == "regression" else pname] = {t: len(v) for t, v in got.items()}
    fp = _corpus_fingerprint()
    pver = profiles.get("version")
    for i, q in enumerate(items_all, 1):
        q["query_id"] = f"GEN-{seed_value}-{i:03d}"
        q.setdefault("review_status", "needs_review" if q.get("review") else "draft")
        q.setdefault("complexity", _topic_complexity(q))
        q.setdefault("evidence_groups", [{"document_id": e["document_id"], "pdf_page": e["pdf_page"], "evidence": [e]}
                                         for e in (q.get("gold_evidence") or [])[:1]])
        q["source_document_ids"] = sorted({e["document_id"] for e in q.get("gold_evidence") or []})
        q["generation_profile_version"] = pver
        q["generation_seed"] = seed_value
        q["corpus_fingerprint"] = fp
        q["eval_date"] = date
    items = [{"query_id": q.pop("query_id"), **q} for q in items_all]
    split_conf = (preset(mix, preset_name).get("split") if preset_name else None) or {"dev": 60, "val": 20, "holdout": 20}
    assign_split(items, split_conf, random.Random(f"{seed_value}#split"))
    shortfall = {}
    for p, t in targets.items():
        got_n = sum(sum(v.values()) for k, v in made.items() if k.split("/")[0] == p)
        if sum(t.values()) - got_n:
            shortfall[p] = sum(t.values()) - got_n
    meta = {"generator": VERSION, "seed": seed_value, "model": GENERATION["model"], "n_requested": n,
            "targets": targets, "target": {t: k for tm in targets.values() for t, k in tm.items()},
            "profile": profile or ("MIXED" if profile_weights else None), "profile_weights": profile_weights,
            "reasoning_only": reasoning_only, "preset": preset_name, "date": date, "allowed_documents": allowed,
            "profiles_version": pver, "corpus_fingerprint": fp,
            "focus": {"label": f"평가일 {date}" if date else "", "stage": " + ".join(t.split(":")[-1] for t in targets)},
            "split": dict(Counter(q.get("split") for q in items)),
            "made": dict(Counter(q.get("type") for q in items)), "made_by_profile": made, "shortfall": shortfall,
            "rejected": dict(rejects), "tokens": tokens,
            "seconds": round(time.time() - started, 1), "created_at": datetime.now(KST).isoformat(timespec="seconds")}
    if shortfall:
        log(f"[부족] 검증을 통과한 문항이 목표보다 적어요 {shortfall} — 쉬운 문항으로 채우지 않았어요")
    return items, meta


def _run_round(pool, pending: list[Seed], n_by_type: dict, got: dict, rejects: Counter, seen: set, by_id: dict,
               chunks: list[dict], workers: int, n: int, log, *, call=None, reasoning: bool = False,
               catalog: dict | None = None, difficulty: dict | None = None, seen_list: list[str] | None = None) -> int:
    """후보를 병렬로 LLM에 보내고 검증을 통과한 문항을 got에 채운다. 쓴 토큰 수를 돌려준다."""
    from src.ui import qgen_reasoning as R

    call = call or call_llm
    seen_list = seen_list if seen_list is not None else []

    def key(s):
        return s.reasoning[0] if reasoning else s.qtype
    used = 0
    while pending:
        batch = []
        for s in list(pending):  # 유형마다 남은 자리만큼만 보낸다. 못 보낸 후보는 다음 묶음에 (앞 묶음이 떨어질 수 있으니)
            if key(s) in got and len(got[key(s)]) + sum(1 for b in batch if key(b) == key(s)) < n_by_type[key(s)]:
                batch.append(s)
                pending.remove(s)
            if len(batch) >= workers * 2:
                break
        if not batch:
            break  # 남은 후보는 이미 다 채운 유형 것
        futs = {pool.submit(call, R.build_prompt(s, catalog) if reasoning else build_prompt(s)): s for s in batch}
        for f in as_completed(futs):
            s = futs[f]
            try:
                out, tk = f.result()
            except Exception as e:  # noqa: BLE001 - 한 문항 실패로 전체를 멈추지 않는다
                rejects[f"호출 실패 {type(e).__name__}"] += 1
                continue
            used += tk
            if len(got[key(s)]) >= n_by_type[key(s)]:
                continue
            if reasoning:
                item, why = R.verify(s, out, chunks, seen_list, catalog or {}, difficulty)
            else:
                item, why = verify(s, out, by_id, chunks, seen)
            if item is None:
                rejects[why.split("(")[0].split(":")[0]] += 1
                continue
            seen.add(norm(item["question"]))
            seen_list.append(item["question"])
            item.update({"type": item.get("type") or s.qtype,
                         "source": {"generator": VERSION, "doc": s.doc or None, "page": s.page or None,
                                    "evidence": [list(e) for e in s.evidence] or None, "models": s.models,
                                    "hint": None if s.hint.startswith("{") else (s.hint or None)}})
            got[key(s)].append(item)
            log(f"  [{sum(len(v) for v in got.values()):3d}] {key(s):19s} {item['question'][:60]}")
    return used


def save(items: list[dict], meta: dict, out_dir: Path = SETS_DIR) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    slug = re.sub(r"[^0-9A-Za-z가-힣_-]+", "-", meta.get("name") or "").strip("-")[:40]
    path = out_dir / f"gen_{meta['seed']}{'_' + slug if slug else ''}_{len(items)}.json"
    path.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
    path.with_suffix(".meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def parse_weights(text: str | None) -> dict[str, float] | None:
    """'REASONING=70,STRUCTURE=30' → {'REASONING': 70.0, 'STRUCTURE': 30.0}"""
    if not text:
        return None
    out = {}
    for part in text.split(","):
        if "=" in part:
            k, v = part.split("=", 1)
            out[k.strip()] = float(v)
    return out or None


def dry_run(n: int, seed: str, *, date: str | None = None, profile: str | None = None,
            profile_weights: dict | None = None, reasoning_only: bool = False, preset_name: str | None = None,
            custom: dict | None = None, chunks: list[dict] | None = None) -> dict:
    """LLM 없이: 목표 수량 · 허용 자료 · 유형별 후보 수 (비용 0)."""
    from src.ui import qgen_reasoning as R
    from src.ui import s7ops

    targets = resolve_targets(n, date=date, profile=profile, profile_weights=profile_weights,
                              reasoning_only=reasoning_only, custom=custom, preset_name=preset_name)
    allowed = s7ops.allowed_documents(date) if date else None
    chunks = chunks if chunks is not None else load_chunks(allowed_docs=allowed)
    rng = random.Random(seed)
    cand: dict[str, int] = {}
    sample_prompt = ""
    for pname, tmap in targets.items():
        part = {k: v for k, v in tmap.items() if k != "regression"}
        if pname == "REASONING":
            seeds = R.build_seeds(chunks, part, rng)
            if seeds and not sample_prompt:
                try:
                    sample_prompt = R.build_prompt(seeds[0])[-1200:]
                except Exception as e:  # noqa: BLE001 - PDF가 없는 PC에서도 계획은 보여 준다
                    sample_prompt = f"(프롬프트 미리보기 불가: {type(e).__name__})"
            for sd in seeds:
                cand[sd.reasoning[0]] = cand.get(sd.reasoning[0], 0) + 1
        elif part:
            for sd in build_seeds(chunks, load_mix(), part, rng):
                cand[f"{pname}/{sd.qtype}"] = cand.get(f"{pname}/{sd.qtype}", 0) + 1
    return {"targets": targets, "total": sum(sum(t.values()) for t in targets.values()), "allowed": allowed,
            "chunks": len(chunks), "candidates": cand, "sample_prompt": sample_prompt}


def main(argv: list[str] | None = None) -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(description="공식 PDF 원문으로 평가 문항 생성 (S7)")
    p.add_argument("--n", type=int, default=100)
    p.add_argument("--seed", default=None, help="같은 seed면 같은 쪽·모델 후보 (기본: 지금 시각)")
    p.add_argument("--workers", type=int, default=6)
    p.add_argument("--preset", default=None, help="question_mix.json presets 이름 (예전 구성)")
    p.add_argument("--name", default=None, help="세트 이름 (파일 이름·S7 목록에 표시)")
    p.add_argument("--date", default=None, help="평가 날짜 — 허용 자료 범위·기본 프로필 (예: 2026-11-26)")
    p.add_argument("--profile", default=None, help="출제 프로필 BASELINE|SCALE|STRUCTURE|REASONING|MIXED (날짜와 독립)")
    p.add_argument("--mix", default=None, help="복수 일차 혼합 비율 (예: STRUCTURE=40,REASONING=60)")
    p.add_argument("--custom", default=None, help="세부 유형 비율 직접 지정 (예: multi_hop=2,numerical=1)")
    p.add_argument("--reasoning-only", action="store_true", help="REASONING의 기존 회귀 몫을 빼고 재배분")
    p.add_argument("--dry-run", action="store_true", help="LLM 없이 계획·후보만 (비용 0)")
    a = p.parse_args(argv)
    seed = a.seed or datetime.now(KST).strftime("%m%d%H%M")
    kw = {"date": a.date, "profile": a.profile, "profile_weights": parse_weights(a.mix),
          "reasoning_only": a.reasoning_only, "preset_name": a.preset, "custom": parse_weights(a.custom)}
    if a.dry_run:
        r = dry_run(a.n, seed, **kw)
        print(f"[범위] {r['allowed'] or '전체'} · 청크 {r['chunks']}")
        print(f"[계획] 총 {r['total']}문항 {json.dumps(r['targets'], ensure_ascii=False)}")
        print(f"[후보] {json.dumps(r['candidates'], ensure_ascii=False)}")
        if r["sample_prompt"]:
            print("--- 추론 프롬프트 끝부분 ---")
            print(r["sample_prompt"])
        return
    items, meta = generate(a.n, seed, workers=a.workers, **kw)
    if a.name:
        meta["name"] = a.name
    path = save(items, meta)
    print(f"[결과] {len(items)}문항 · 유형 {meta['made']} · 버림 {meta['rejected']} · 토큰 {meta['tokens']:,} · "
          f"{meta['seconds']}초" + (f" · 부족 {meta['shortfall']}" if meta.get("shortfall") else ""))
    print(f"[저장] {path.relative_to(ROOT).as_posix()}")


if __name__ == "__main__":
    main()
