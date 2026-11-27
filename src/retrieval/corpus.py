"""청크 저장소: chunks.jsonl을 읽어 chunk_id → Chunk(원문·문서·PDF 쪽·적용 모델)를 돌려준다.

생성 담당(answer())은 retrieve()가 준 chunk_id로 여기서 본문과 출처를 꺼낸다.
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path

from src.common.config import CHUNKS_PATH
from src.common.errors import RetrievalError
from src.common.schemas import Chunk


def index_text(chunk: Chunk, use_section: bool = True) -> str:
    """검색용 글 (BM25·임베딩 공통). 원문 text는 바꾸지 않고 section(절 경로)을 앞에 붙일지만 고른다."""
    return f"{chunk.section}\n{chunk.text}" if use_section and chunk.section else chunk.text


def chunks_fingerprint(chunks: Sequence[Chunk]) -> str:
    """어떤 청크로 만든 색인인지 (chunk_id + 적용 모델 + 검색용 글 해시). 청크가 바뀌면 값이 달라진다."""
    h = hashlib.sha256()
    for c in chunks:
        h.update(c.chunk_id.encode())
        h.update("|".join(c.applicable_models).encode())
        h.update(hashlib.sha256(index_text(c).encode()).digest())
    return h.hexdigest()


def evidence_fingerprint(chunks: Sequence[Chunk], source_hashes: Mapping[str, str], *,
                         structure: Mapping | None = None) -> str:
    """Versioned digest of evidence content and provenance, independent of ranking order."""
    h = hashlib.sha256(b"evidence-v1\n")
    h.update(json.dumps(dict(source_hashes), sort_keys=True).encode())
    fields = {"chunk_id", "document_id", "document_type", "pdf_page", "pdf_page_end",
              "printed_page", "applicable_models", "section", "source_url", "title",
              "version", "chunk_type", "text"}
    for chunk in sorted(chunks, key=lambda c: c.chunk_id):
        record = chunk.model_dump(include=fields)
        record["applicable_models"] = sorted(record["applicable_models"])
        h.update(b"\n")
        h.update(json.dumps(record, ensure_ascii=False, sort_keys=True).encode())
    if structure is not None:
        h.update(b"\nstructure-v1\n")
        h.update(json.dumps(structure, ensure_ascii=False, sort_keys=True).encode())
    return h.hexdigest()


def load_chunks(path: Path = CHUNKS_PATH) -> list[Chunk]:
    """chunks.jsonl 전체. 파일이 없거나 깨졌으면 RetrievalError (근거 부족으로 바꾸지 않는다)."""
    if not path.exists():
        raise RetrievalError(f"청크 파일 없음: {path} (python -m src.data.chunk 먼저 실행)")
    chunks: list[Chunk] = []
    with open(path, encoding="utf-8") as f:
        for n, line in enumerate(f, 1):
            if not line.strip():
                continue
            try:
                chunks.append(Chunk.model_validate_json(line))
            except ValueError as e:
                raise RetrievalError(f"{path} {n}번째 줄 형식 오류: {e}") from e
    if not chunks:
        raise RetrievalError(f"청크 파일이 비어 있음: {path}")
    return chunks


class ChunkStore:
    def __init__(self, chunks: Iterable[Chunk]):
        self._by_id: dict[str, Chunk] = {}
        for c in chunks:
            if c.chunk_id in self._by_id:
                raise ValueError(f"chunk_id 중복: {c.chunk_id}")
            self._by_id[c.chunk_id] = c

    @classmethod
    def from_file(cls, path: Path = CHUNKS_PATH) -> ChunkStore:
        return cls(load_chunks(path))

    def __len__(self) -> int:
        return len(self._by_id)

    def __contains__(self, chunk_id: str) -> bool:
        return chunk_id in self._by_id

    def all(self) -> list[Chunk]:
        return list(self._by_id.values())

    def get(self, chunk_id: str) -> Chunk:
        try:
            return self._by_id[chunk_id]
        except KeyError:
            raise RetrievalError(f"색인과 청크 파일이 맞지 않음: {chunk_id} 없음 (색인 재생성 필요)") from None

    def get_many(self, chunk_ids: Iterable[str]) -> list[Chunk]:
        """순서를 유지한다."""
        return [self.get(i) for i in chunk_ids]

    def ids_in_section(self, prefix: str) -> set[str]:
        """절(section)이 prefix로 시작하는 청크 (예: '부록 > 사양' = 두 설명서의 사양표)."""
        return {i for i, c in self._by_id.items() if (c.section or "").startswith(prefix)}

    def ids_for_model(self, model: str) -> set[str]:
        """그 모델에 적용되는 청크만 (applicable_models에 모델 코드가 있는 것)."""
        return {i for i, c in self._by_id.items() if model in c.applicable_models}

    def ids_for_scope(self, *, models: Sequence[str] | None = None,
                      document_ids: Sequence[str] | None = None) -> set[str]:
        """Model OR within a group, intersected with an explicit document set."""
        docs = None if document_ids is None else set(document_ids)
        wanted = set(models or ())
        return {cid for cid, c in self._by_id.items()
                if (docs is None or c.document_id in docs)
                and (not wanted or wanted.intersection(c.applicable_models))}
