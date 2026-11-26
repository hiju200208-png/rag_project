"""text-embedding-3-small 호출 + 디스크 캐시.

- 공식 평가 임베딩 모델은 text-embedding-3-small 하나뿐이다 (config.EMBEDDING). 다른 값이면 바로 실패한다.
- 캐시 키 = 모델 이름 + 입력 글 sha256. 같은 청크로 색인을 다시 만들면 API를 다시 부르지 않는다.
- 캐시 파일 index/embedding_cache.npz 는 index/ 아래라 커밋되지 않는다.
- API 실패는 RetrievalError (근거 부족으로 바꾸지 않는다). 키 값은 로그·예외에 남기지 않는다.
"""
from __future__ import annotations

import hashlib
import os
import zipfile
from collections.abc import Callable, Sequence
from functools import lru_cache
from pathlib import Path

import numpy as np

from src.common import usage_audit
from src.common.config import EMBEDDING, INDEX_DIR
from src.common.errors import RetrievalError
from src.retrieval import telemetry

OFFICIAL_EMBEDDING_MODEL = "text-embedding-3-small"
CACHE_PATH = INDEX_DIR / "embedding_cache.npz"

EmbedFn = Callable[[list[str]], list[list[float]]]


def model_name() -> str:
    name = EMBEDDING["model"]
    if name != OFFICIAL_EMBEDDING_MODEL:
        raise RetrievalError(f"공식 임베딩 모델이 아님: {name} (허용: {OFFICIAL_EMBEDDING_MODEL})")
    return name


def _key(text: str) -> str:
    return hashlib.sha256(f"{model_name()}\n{text}".encode()).hexdigest()


def client_settings(purpose: str) -> tuple[float, int]:
    """(타임아웃 초, 재시도 횟수). purpose = "query"(실시간 질문) | "build"(색인 만들기)."""
    if purpose not in ("query", "build"):
        raise ValueError(purpose)
    return float(EMBEDDING[f"{purpose}_timeout_s"]), int(EMBEDDING[f"{purpose}_max_retries"])


def make_client(purpose: str, http_client=None):
    """OpenAI 클라이언트. 재시도는 SDK가 연결 오류·408·429·5xx에만 한다. http_client는 테스트용."""
    from dotenv import load_dotenv
    from openai import OpenAI

    load_dotenv()
    if not os.environ.get("OPENAI_API_KEY"):
        raise RetrievalError("OPENAI_API_KEY가 없음 (.env 확인)")
    timeout, retries = client_settings(purpose)
    return OpenAI(timeout=timeout, max_retries=retries, http_client=http_client)


@lru_cache(maxsize=2)
def _client(purpose: str):
    return make_client(purpose)


def embed_with(client, texts: list[str]) -> list[list[float]]:
    try:
        resp = usage_audit.call(
            "embedding", telemetry.observe, "embedding_sdk", client.embeddings.create,
            model=model_name(), input=texts,
        )
        telemetry.embedding_usage(resp)
    except RetrievalError:
        raise
    except Exception as e:  # 네트워크·인증·한도·타임아웃 등. 메시지에 키는 들어가지 않는다
        raise RetrievalError(f"임베딩 API 실패: {type(e).__name__}: {e}") from e
    return [d.embedding for d in sorted(resp.data, key=lambda d: d.index)]


def openai_embed(texts: list[str]) -> list[list[float]]:
    """색인 만들기용 (오프라인, 넉넉한 타임아웃·재시도)."""
    return embed_with(_client("build"), texts)


def openai_embed_query(texts: list[str]) -> list[list[float]]:
    """질문 임베딩용 (실시간, 60초 예산 안에서 짧은 타임아웃·재시도 1회)."""
    with usage_audit.phase("question_embedding", default=True):
        return embed_with(_client("query"), texts)


class EmbeddingCache:
    def __init__(self, path: Path = CACHE_PATH):
        self.path = path
        self._data: dict[str, np.ndarray] = {}
        if path.exists():
            try:
                with np.load(path) as z:
                    self._data = {k: z[k] for k in z.files}
            except (OSError, ValueError, zipfile.BadZipFile):
                self._data = {}  # 캐시가 깨졌으면 버리고 다시 부른다 (색인 정확성과 무관)

    def __len__(self) -> int:
        return len(self._data)

    def get(self, key: str) -> np.ndarray | None:
        return self._data.get(key)

    def put(self, key: str, vec: Sequence[float]) -> None:
        self._data[key] = np.asarray(vec, dtype=np.float32)

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.stem + ".tmp.npz")
        np.savez(tmp, **self._data)
        tmp.replace(self.path)


def embed_texts(texts: Sequence[str], *, embed_fn: EmbedFn = openai_embed, cache: EmbeddingCache | None = None,
                batch_size: int = EMBEDDING["batch_size"]) -> tuple[np.ndarray, int]:
    """(행렬 [len(texts), dim], 실제 API로 보낸 글 수). 캐시에 있는 글은 다시 보내지 않는다."""
    cache = cache if cache is not None else EmbeddingCache()
    keys = [_key(t) for t in texts]
    missing = sorted({k: i for i, k in reversed(list(enumerate(keys))) if cache.get(k) is None}.items(),
                     key=lambda kv: kv[1])  # 같은 글은 한 번만, 원래 순서대로
    for start in range(0, len(missing), batch_size):
        batch = missing[start:start + batch_size]
        vecs = embed_fn([texts[i] for _, i in batch])
        if len(vecs) != len(batch):
            raise RetrievalError(f"임베딩 개수 불일치: 보낸 {len(batch)}개, 받은 {len(vecs)}개")
        for (k, _), v in zip(batch, vecs, strict=True):
            cache.put(k, v)
        cache.save()  # 중간에 끊겨도 받은 만큼은 남긴다
    return np.stack([cache.get(k) for k in keys]), len(missing)


def embed_query(text: str, *, embed_fn: EmbedFn = openai_embed_query) -> np.ndarray:
    """질문 임베딩은 캐시하지 않는다 (질문마다 다르고, 캐시 기능은 생성 쪽 최적화 작업에서 따로 다룬다)."""
    if not text.strip():
        raise RetrievalError("빈 질문은 임베딩할 수 없음")
    return np.asarray(embed_fn([text])[0], dtype=np.float32)
