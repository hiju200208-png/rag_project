"""설정값은 이 파일 한 곳에 둔다 (모델 이름·버전·top_k·RRF 상수 등).

문서 출처·해시·버전 같은 자료 목록은 data/metadata.json에 있고, 여기서는 읽기만 한다.
값을 바꾸면 결과 로그에 남는 config 이름도 바꾼다.
"""
from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# --- 경로 (raw·processed·index는 저장소에 올리지 않음) ---
DATA_DIR = ROOT / "data"
RAW_DIR = DATA_DIR / "raw"
PROCESSED_DIR = DATA_DIR / "processed"
CHUNKS_PATH = PROCESSED_DIR / "chunks.jsonl"  # src.data.chunk가 만들고 검색이 읽는다
METADATA_PATH = DATA_DIR / "metadata.json"
QUESTIONS_PATH = DATA_DIR / "questions.json"
INDEX_DIR = ROOT / "index"
RESULTS_DIR = ROOT / "results"
PROMPT_DIR = ROOT / "src" / "generation" / "prompts"

# --- 공식 문서 ID (운영 공지) ---
DOC_INKJET = "MAN-INKJET-CVT830"
DOC_LASER = "MAN-LASER-CVL2508"
DOC_QSG_INKJET = "QSG-INKJET-CVT830"  # Day-2 추가 (BROTHER10-PUBLIC-v2)
DOC_QSG_LASER = "QSG-LASER-CVL2480"


@lru_cache
def metadata() -> dict:
    with open(METADATA_PATH, encoding="utf-8") as f:
        return json.load(f)


def target_model_codes() -> list[str]:
    """지정 10개 모델 코드. 빠른 설정 가이드(QSG)는 설명서와 같은 모델을 다시 적으므로 중복을 뺀다."""
    return list(dict.fromkeys(code for d in metadata()["documents"] for code in d["target_models"]))


def out_of_scope_model_codes() -> list[str]:
    """설명서·가이드 표지에는 있지만 과제 범위 밖인 모델. 선택 목록·답변 대상에서 제외."""
    return list(dict.fromkeys(code for d in metadata()["documents"] for code in d["out_of_scope_models"]))


def document_kind(document: dict) -> str | None:
    """Classify official PDF families; MAN has no kind in legacy metadata."""
    prefix = document["document_id"].partition("-")[0]
    expected = {"MAN": "manual", "QSG": "qsg", "BRO": "brochure"}.get(prefix)
    return expected if expected and document.get("kind", expected) == expected else None


def documents_for_model(code: str | None, kind: str | None = None, *,
                        documents: list[dict] | None = None) -> list[str]:
    """Official applicability, NOT index readiness. Explicit empty stays empty."""
    docs = metadata()["documents"] if documents is None else documents
    return list(dict.fromkeys(d["document_id"] for d in docs
                              if document_kind(d) is not None
                              and (kind is None or document_kind(d) == kind)
                              and (code is None or code in d["target_models"])))


def document_for_model(code: str) -> str | None:
    """모델의 온라인 사용자 설명서(MAN) 문서 ID. QSG는 같은 모델을 다루는 보조 문서라 고르지 않는다."""
    for d in metadata()["documents"]:
        if document_kind(d) == "manual" and code in d["target_models"]:
            return d["document_id"]
    return None


# --- 검색 (고나경) ---  A/B/C 비교 시 생성 모델·프롬프트·질문은 고정
# 질문 임베딩(실시간)은 공식 60초 안에서 생성 LLM 호출 시간을 남겨야 한다.
# 최악: query_timeout × (1 + query_max_retries) + 재시도 대기(약 1초) ≈ 17초. 색인용(오프라인)은 넉넉하게.
EMBEDDING = {"provider": "openai", "model": "text-embedding-3-small", "batch_size": 64,
             "query_timeout_s": 8.0, "query_max_retries": 1,
             "build_timeout_s": 60.0, "build_max_retries": 3}
# backend: "chroma" = 로컬 파일(chunks.jsonl·bm25.pkl·index/chroma, PC·VM) | "supabase" = Supabase DB (Vercel 서버).
# 서버에서만 환경 변수 RAG_INDEX_BACKEND=supabase로 바꾼다 (src/retrieval/remote_index.py, docs/vercel-supabase.md)
VECTOR_STORE = {"backend": os.environ.get("RAG_INDEX_BACKEND", "chroma"), "path": INDEX_DIR / "chroma"}
# 모델 코드는 Kiwi에 넣기 전에 정규식으로 떼어 한 토큰으로 보존한다 (src/retrieval/tokenizer.py)
BM25 = {"tokenizer": "kiwi", "path": INDEX_DIR / "bm25.pkl", "k1": 1.5, "b": 0.75, "use_section": True}
RETRIEVAL = {
    "A_vector": {"top_k": 20, "vector_strip_model_codes": True},
    # 11/22 실청크 자체 점검 17+5문항(공식 DEV 아님)으로 정한 값. 근거: docs/search-comparison.md
    # - vector_strip_model_codes: 모델 필터를 이미 걸었으므로 임베딩 질문에서는 모델 코드를 뺀다
    #   (코드가 남으면 '모델명이 적힌 청크' 쪽으로 끌려감)
    # - bm25_family_token: 질문에 DCP-T830DW가 있으면 BM25 질문에 'dcp'도 넣는다. 설명서가 "DCP 모델은 …"처럼
    #   모델군 이름으로 쓰는 문장을 찾기 위해 (예: 팩스 미지원 문장 13위 → 1위)
    # - rrf_k 60 → 20: 상위 순위 차이를 더 크게 반영
    "B_hybrid": {"vector_k": 20, "bm25_k": 20, "rrf_k": 20, "top_k": 20, "vector_strip_model_codes": True,
                 "bm25_family_token": True,
                 # E1 실험 (11/23): 비교 질문의 모델별 BM25 질의에서 다른 비교 모델 코드 제거. 채택 전 기본 끔
                 "comparison_drop_other_codes": False,
                 # 사양 절(두 설명서 '부록 > 사양') BM25 상위 k개를 RRF 세 번째 입력으로. 11/23 공식 DEV 5→7/8,
                 # 자체 25 20→21/24, 비교 11 8→10/11 (쪽 기준, 새로 놓친 문항 0). k=0이면 끔.
                 # family_token=False(사양 목록에 모델군 토큰 안 붙임)로 DEV 7→8/8, 다른 세트 지표 동일
                 "spec_section": {"prefix": "부록 > 사양", "k": 3, "family_token": False},
                 # 질의 재작성: 일상 표현 → 설명서 용어 토큰을 BM25 질의에 덧붙임 (src/retrieval/rewrite.py).
                 # 11/23: 비교 11 청크 Hit@5 7→10·Recall@20 8→11, 자체 25 MRR 0.68→0.72, 공식 DEV top5 불변
                 "query_synonyms": True,
                 # 절차 1단계 보장: 상위 window 안에 절차의 중간 단계만 있으면 그 절차의 '1.' 단계를 바로 앞에 넣는다.
                 # 단일 모델 질문만 (비교 질문은 다른 모델 근거가 밀림: 비교11 CP07 실측). 0이면 끔.
                 # 11/24: 대표 시나리오 DCP-T830DW 용지 걸림 1단계(321쪽) 9위 → Top5, 다용도 용지함 1단계(337쪽)도 Top5.
                 # 자체29+DEV10·비교11 지표 불변, 떼어 둔 자체25 쪽 Hit@5 21 → 22 (H5)
                 "procedure_first_step": {"window": 5},
                 # B04-A 질의 분해: 복합 질문의 하위 질의 결과를 모델 그룹별 원래 목록에 가중 RRF로 합친다
                 # (src/retrieval/multi_query.py, 하위 질의 합 = 원래 질의 1개 무게). 추가 임베딩 호출 0.
                 # 11/24 실측(B_hybrid): 분해 12문항(조건 변형) Top5 근거·Recall@20 불변, MRR 자체29 0.891 → 0.897,
                 # DEV10·QSG15·생성80 dev+val 불변 → Top5 근거 확보 개선이 없어 **기본 끔**
                 "query_decomposition": False,
                 # 제품군 비교 범위: "DCP 모델과 다른 점"처럼 모델군을 비교 대상으로 지목하면 같은 설명서의 그 모델군을
                 # 별도 그룹으로 찾아 번갈아 섞는다 (multi_query.family_comparison_groups). 추가 임베딩 0.
                 # 11/24 실측: B_hybrid 134문항 중 QSG-06만 변화(필수 근거 Top5 1/2 → 2/2), 나머지 동일.
                 # C_rerank E2E 2문항(QSG-06·합성): 끔 → 둘 다 근거 부족 보류, 켬 → 둘 다 모델별 정확 인용 답변,
                 # 재정렬 생략으로 토큰·시간 감소 → 기본 켬. 되돌릴 때 False
                 "family_comparison_scope": True,
                 # 절차 다음 단계 보장: 질문이 순서("~한 다음")를 물을 때 상위 window 절차 청크의 다음 단계를 바로 뒤에.
                 # 쪽을 넘어 끊긴 절차용. 0이면 끔
                 "procedure_next_step": {"window": 0},
                 # B05: lexical candidate diagnosis, prefix context, bounded recovery; validate before enabling.
                 "error_message_expansion": os.environ.get("RAG_PR86_ERROR_MESSAGE_EXPANSION") == "1",
                 "adaptive_retrieval": False},
    # C: B 후보를 gpt-6-luna로 재정렬 (공지: LLM 기반 Reranking도 공식 생성 모델만 허용).
    # 로컬 cross-encoder(bge-reranker 등)는 허용 여부가 불명확해 쓰지 않는다.
    # 시간 예산: 질문 임베딩 최악 ~17초 + 재정렬 timeout_s → 생성에 30초 이상 남긴다. 실패하면 B 순서 그대로.
    # 11/22 실호출 2건: 지연 7~8.5초, 출력 ~800토큰(대부분 추론 토큰, 보이는 JSON은 ~100) →
    # timeout 15초(최악: 임베딩 17 + 재정렬 15 = 32초, 생성에 28초), 출력 상한 2000(추론이 길어질 때 비용·시간 상한)
    "C_rerank": {"base": "B_hybrid", "reranker": "llm", "llm_model": "gpt-6-luna", "candidates": 20,
                 # excerpt_mode: head(앞 N자, 기준) | focus(첫 줄 + 질문과 겹치는 줄, 원문 순서). 11/23 H1 실험 중 — 기본 head 유지
                 "score_candidates_limit": None,  # None: legacy full union; int: global unique scoring cap
                 "max_chars_per_candidate": 300, "excerpt_mode": "head",
                 "timeout_s": 15.0, "max_retries": 0, "max_output_tokens": 2000,
                 # gpt-6-luna는 temperature 기본값(1)만 허용(0을 보내면 400) → None이면 보내지 않는다 (11/22 실호출 확인)
                 "prompt_version": "rerank_v1", "temperature": None,
                 # 지정 모델이 정확히 하나일 때만 C. 비교·모델 미지정은 B 순서 유지.
                 "single_model_only": True},
}
MODEL_FILTER = True  # 질문의 모델 코드 → applicable_models 필터
# 공식 API(/agent/invoke)와 answer()의 기본 검색 구성. 11/24 2차 제출부터 C (단일 모델 질문만 재정렬, 비교·모델 미지정은 B 순서).
# 근거: #39 격리 서버 회귀 (같은 색인 07cce650c928) — Composite B → C: DEV10 93.0 → 100, 자체29 95.2 → 96.5,
# 자체96 83.0 → 85.7, 오류·타임아웃 0, 응답 최대 12.2초.
# 11/25 Day-3부터 B_hybrid (재정렬 끔): 공지 #727 토큰 조정. Day-3 v2 100문항 2회 회귀(1,824 c1e096e) —
# 토큰/문항 C 5,667 → B 2,236 (−61%), 기본(문항별 낮은 점수) 81.5 → 81.2, 재현성 94.4 → 97.1.
# 정답형 보류가 회차마다 흔들림(16/9). 재정렬을 다시 켤 때는 "C_rerank"로 바꾼다.
AGENT_RETRIEVAL_CONFIG = "B_hybrid"

# --- 생성 (황지나) ---  API 키는 OpenAI만 사용 가능
GENERATION = {
    "provider": "openai",
    "model": "gpt-6-luna",
    # Day-4 2차부터 v2 기본 (재확인 FAST_RECOVERY와 분리). Day-4 1차 30문항 진단: v1은 복합 질문에서 한 부분만
    # 모자라도 전체를 보류했고, v2는 첫 답에서 그 문항들을 답하면서 근거 없는 수치 문항은 보류를 유지했다.
    # 되돌릴 때 RAG_PROMPT_VERSION=v1
    "prompt_version": os.environ.get("RAG_PROMPT_VERSION", "v2"),
    "rev51_reasoning_effort": os.environ.get("RAG_REV51_REASONING_EFFORT", ""),
    # Local experiment only. Defaults preserve the validated baseline.
    "day5_scoped_candidate": os.environ.get("RAG_DAY5_SCOPED_CANDIDATE") == "1",
    "day5_single_brochure_candidate": os.environ.get("RAG_DAY5_SINGLE_BROCHURE_CANDIDATE") == "1",
    "day5_corpus_pin": os.environ.get("RAG_DAY5_CORPUS_PIN", ""),
    "day5_evidence_pin": os.environ.get("RAG_DAY5_EVIDENCE_PIN", ""),
    "day4_compound_context": os.environ.get("RAG_DAY4_COMPOUND_CONTEXT") == "1",
    "day4_scoped_context": os.environ.get("RAG_DAY4_SCOPED_CONTEXT") == "1",
    "day4_composed_reasoning": os.environ.get("RAG_DAY4_COMPOSED_REASONING") == "1",
    "pr86_scope_rules": os.environ.get("RAG_PR86_SCOPE_RULES") == "1",
    "day4_source_scope": os.environ.get("RAG_DAY4_SOURCE_SCOPE") == "1",
    "day4_compact_verified": os.environ.get("RAG_DAY4_COMPACT_VERIFIED") == "1",
    "day4_input_target_tokens": 4000,  # local estimate, not provider token count
    "day4_integration": os.environ.get("RAG_DAY4_INTEGRATION") == "1",
    "day4_claim_recovery": os.environ.get("RAG_DAY4_CLAIM_RECOVERY") == "1",
    "day4_fast_recovery": os.environ.get("RAG_DAY4_FAST_RECOVERY") == "1",
    "day4_derived_reasoning": os.environ.get("RAG_DAY4_DERIVED_REASONING") == "1",
    "day4_condition_reasoning": os.environ.get("RAG_DAY4_CONDITION_REASONING") == "1",
    "day4_typed_tables": os.environ.get("RAG_DAY4_TYPED_TABLES") == "1",
    "day4_lexical_coverage": os.environ.get("RAG_DAY4_LEXICAL_COVERAGE") == "1",
    "rev7_requirement_coverage": os.environ.get("RAG_REV7_REQUIREMENT_COVERAGE") == "1",
    # Rev8의 Day-5 및 Day-3·4 A/B에서 검증한 정확도 프로필. 각 기능은 0으로 끌 수 있다.
    "rev6_coverage_context": os.environ.get("RAG_REV6_COVERAGE_CONTEXT", "1") == "1",
    "rev6_compact_header": os.environ.get("RAG_REV6_COMPACT_HEADER", "1") == "1",
    "rev7_shared_model_scope": os.environ.get("RAG_REV7_SHARED_MODEL_SCOPE") == "1",
    "verified_context_records": os.environ.get("RAG_DAY4_STRUCTURE_RECORDS", ""),
    "verified_context_review": os.environ.get("RAG_DAY4_REVIEWED_LINKS", ""),
    "verified_context_fingerprint": os.environ.get("RAG_DAY4_EVIDENCE_FINGERPRINT", ""),
    # gpt-6-luna는 기본 temperature(1)만 허용한다. None이면 API 요청에 필드를 보내지 않는다.
    "temperature": None,
    "max_context_chunks": 5,
    # 비교 질문(모델 2개 이상)은 근거를 모델끼리 나눠 써서 한 모델의 메뉴 · 절차 청크가 6~9위로 밀린다
    # (11/24 Day-2 1차: "두 모델 각각의 메뉴" 3문항 전부 보류). 8이면 3문항 중 2문항, 10이면 3문항 모두 정답
    # (용지 확인 문항: DCP 설정 표 행이 중복 제거 후 9번째, 검색 고정 5회 반복 8=0/5 · 10=5/5)
    "max_context_chunks_comparison": 10,
    "timeout_s": 25.0,
    "max_retries": 0,
    "max_completion_tokens": 2000,
    # 미정: 2종. 단가는 OpenAI 가격 페이지 기준일과 함께 기록
    "models": [
        {"name": None, "price_per_1m_input": None, "price_per_1m_output": None,
         "price_per_1m_cached_input": None, "currency": "USD", "price_date": None},
        {"name": None, "price_per_1m_input": None, "price_per_1m_output": None,
         "price_per_1m_cached_input": None, "currency": "USD", "price_date": None},
    ],
}

# --- 평가 (윤강) ---  공식 기준. 재시도는 Runner가 적용
TIMEOUT_SECONDS = 60
HEALTH_TIMEOUT_SECONDS = 10
RETRY_ON_HTTP = (500, 502, 503, 504)  # + 연결 실패, 같은 60초 안에서 1회
EVIDENCE_SCORED = 5  # evidence 앞 5개만 채점
HIT_K = 5
MAX_RETRIEVED_CHUNK_IDS = 20

# --- 화면 UX (팀 정책, 기획안 12장) ---
UI_SLOW_NOTICE_SECONDS = 20
UI_MAX_FOLLOWUPS = 2
