"""검색 로그 (results/retrieval_results.jsonl). 한 줄 = 한 질문 × 한 검색 구성.

results/README.md 규칙을 따른다.
- 청크 본문은 넣지 않는다. 후보는 chunk_id·순위·점수 + 문서 ID·PDF 쪽만.
- 덮어쓰지 않고 줄을 추가한다. 실패(retrieval_error)도 지우지 않고 남긴다.
- run_id·커밋·색인 fingerprint·검색 설정을 같이 남겨 수치를 원본까지 되짚을 수 있게 한다.
- 오류 메시지에 API 키 조각이 섞이지 않도록 가린다.
"""
from __future__ import annotations

import json
import re
import subprocess
import uuid
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

from src.common.config import BM25, EMBEDDING, INDEX_DIR, RESULTS_DIR, RETRIEVAL
from src.common.schemas import GoldEvidence, RetrievalResult
from src.retrieval.corpus import ChunkStore

LOG_PATH = RESULTS_DIR / "retrieval_results.jsonl"  # 공식 로그 (커밋 대상, 공개 DEV 문항만)
SCRATCH_LOG_PATH = RESULTS_DIR / "scratch" / "retrieval_results.jsonl"  # 개인 실험 (gitignore)
KST = timezone(timedelta(hours=9), "KST")  # Windows에는 tz 데이터가 없을 수 있어 고정 오프셋 사용
_SECRET = re.compile(r"(sk-[A-Za-z0-9_\-*]{4,}|Bearer\s+\S+)")


def redact(text: str) -> str:
    return _SECRET.sub("[가림]", text)


def git_commit() -> str | None:
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True,
                              timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None


def new_run_id(method: str, now: datetime | None = None) -> str:
    """실행마다 고유한 ID. 형식: <YYYYMMDD-HHMMSS>KST_<검색구성>_search_<6자리 난수>

    results/README.md의 <YYYYMMDD-HHMM>_<검색구성>_<옵션> 앞부분을 지키면서, 같은 초에 반복 실행해도
    충돌하지 않도록 끝에 난수를 붙인다. 시각은 PC 시간대와 상관없이 KST(UTC+9)로 바꿔 적는다.
    """
    now = (now or datetime.now(UTC)).astimezone(KST)
    return f"{now:%Y%m%d-%H%M%S}KST_{method}_search_{uuid.uuid4().hex[:6]}"


def index_manifest(path: Path = INDEX_DIR / "manifest.json") -> dict | None:
    """build_index가 남긴 manifest (fingerprint·청크 수·임베딩 모델·만든 시각·커밋). 없으면 None."""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def search_settings(method: str) -> dict:
    """결과를 재현하는 데 필요한 검색 설정 전부 (구성 설정 + BM25 + 임베딩)."""
    def plain(d: dict) -> dict:
        return {k: (str(v) if isinstance(v, Path) else v) for k, v in d.items() if k != "path"}

    return {"retrieval": plain(RETRIEVAL.get(method, {})), "bm25": plain(BM25), "embedding": plain(EMBEDDING)}


def gold_rank(ranked: list[tuple[str, int]], gold: Iterable[GoldEvidence]) -> int | None:
    """(document_id, pdf_page) 후보 목록에서 정답 쪽이 처음 나온 순위 (1부터). 없으면 None."""
    want = {(g.document_id, g.pdf_page) for g in gold}
    for r, key in enumerate(ranked, 1):
        if key in want:
            return r
    return None


def make_record(*, run_id: str, query: str, method: str, result: RetrievalResult | None, store: ChunkStore | None,
                query_id: str | None = None, commit: str | None = None, index_fingerprint: str | None = None,
                error: Exception | None = None, gold: list[GoldEvidence] | None = None,
                answerable: bool | None = None, manifest: dict | None = None) -> dict:
    rec: dict = {
        "run_id": run_id,
        "logged_at": datetime.now(KST).isoformat(timespec="seconds"),
        "commit": commit,
        "index_fingerprint": index_fingerprint,
        # 어떤 색인으로 검색했는지 (build_index manifest). 색인을 만든 커밋·시각·청크 수
        "index": None if manifest is None else {k: manifest.get(k) for k in
                                                 ("fingerprint", "chunks", "embedding_model", "built_at", "git_commit")},
        "query_id": query_id,
        "method": method,
        "config": search_settings(method),
        "query": query,
        "status": "ok" if error is None else "retrieval_error",
        "error": None if error is None else redact(f"{type(error).__name__}: {error}"),
    }
    if result is not None:
        cands = []
        for c in result.candidates:
            row = {"chunk_id": c.chunk_id, "rank": c.rank, "score": c.score, "before_rank": c.before_rank}
            if store is not None and c.chunk_id in store:
                ch = store.get(c.chunk_id)
                row.update(document_id=ch.document_id, pdf_page=ch.pdf_page)
            cands.append(row)
        rec.update(rewritten=result.rewritten, filter_models=result.filter_models, latency_ms=result.latency_ms,
                   candidates=cands)
    if gold is not None:
        ranked = [(c.get("document_id"), c.get("pdf_page")) for c in rec.get("candidates", [])]
        r = gold_rank(ranked, gold)
        rec.update(answerable=answerable, gold_evidence=[g.model_dump() for g in gold], gold_rank=r,
                   hit5=None if not gold else bool(r and r <= 5))
    return rec


def append(records: Iterable[dict], path: Path = LOG_PATH) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    with open(path, "a", encoding="utf-8") as f:
        for rec in records:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            n += 1
    return n
