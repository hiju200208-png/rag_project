"""설정값은 이 파일 한 곳에 둔다 (모델 이름·버전·top_k·RRF 상수 등).

문서 출처·해시·버전 같은 자료 목록은 data/metadata.json에 있고, 여기서는 읽기만 한다.
값을 바꾸면 결과 로그에 남는 config 이름도 바꾼다.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# --- 경로 (raw·processed·index는 저장소에 올리지 않음) ---
DATA_DIR = ROOT / "data"
RAW_DIR = DATA_DIR / "raw"
PROCESSED_DIR = DATA_DIR / "processed"
METADATA_PATH = DATA_DIR / "metadata.json"
QUESTIONS_PATH = DATA_DIR / "questions.json"
INDEX_DIR = ROOT / "index"
RESULTS_DIR = ROOT / "results"
PROMPT_DIR = ROOT / "src" / "generation" / "prompts"

# --- 공식 문서 ID (운영 공지) ---
DOC_INKJET = "MAN-INKJET-CVT830"
DOC_LASER = "MAN-LASER-CVL2508"


@lru_cache
def metadata() -> dict:
    with open(METADATA_PATH, encoding="utf-8") as f:
        return json.load(f)


def target_model_codes() -> list[str]:
    """지정 10개 모델 코드."""
    return [code for d in metadata()["documents"] for code in d["target_models"]]


def out_of_scope_model_codes() -> list[str]:
    """설명서 표지에는 있지만 과제 범위 밖인 모델. 선택 목록·답변 대상에서 제외."""
    return [code for d in metadata()["documents"] for code in d["out_of_scope_models"]]


def document_for_model(code: str) -> str | None:
    for d in metadata()["documents"]:
        if code in d["target_models"]:
            return d["document_id"]
    return None


# --- 검색 (고나경) ---  A/B/C 비교 시 생성 모델·프롬프트·질문은 고정
EMBEDDING = {"provider": "openai", "model": "text-embedding-3-small", "batch_size": 64}  # 미정: 버전 고정
VECTOR_STORE = {"backend": "chroma", "path": INDEX_DIR / "chroma"}  # 미정: 로컬 실행형
BM25 = {"tokenizer": "kiwi", "path": INDEX_DIR / "bm25.pkl"}  # 모델 코드가 쪼개지지 않게 사용자 사전
RETRIEVAL = {
    "A_vector": {"top_k": 20},
    "B_hybrid": {"vector_k": 20, "bm25_k": 20, "rrf_k": 60, "top_k": 20},
    "C_rerank": {"base": "B_hybrid", "reranker": "BAAI/bge-reranker-v2-m3", "candidates": 20, "top_k": 5},
}
MODEL_FILTER = True  # 질문의 모델 코드 → applicable_models 필터

# --- 생성 (황지나) ---  API 키는 OpenAI만 사용 가능
GENERATION = {
    "provider": "openai",
    "prompt_version": "v1",
    "temperature": 0,
    "max_context_chunks": 5,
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
