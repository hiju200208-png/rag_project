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
from src.common.errors import RetrievalError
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


RUN_ID_RANDOM_HEX = 12  # 48비트. 같은 초에 여러 PC·프로세스가 실행해도 겹칠 확률이 사실상 0


def new_run_id(method: str, now: datetime | None = None) -> str:
    """실행마다 고유한 ID. 형식: <YYYYMMDD-HHMMSS>KST_<검색구성>_search_<12자리 16진 난수>

    results/README.md의 <YYYYMMDD-HHMM>_<검색구성>_<옵션> 앞부분을 지키면서, 같은 초에 반복 실행해도
    충돌하지 않도록 끝에 난수(uuid4 앞 12자리)를 붙인다. 시각은 PC 시간대와 상관없이 KST(UTC+9)로 바꿔 적는다.
    """
    now = (now or datetime.now(UTC)).astimezone(KST)
    return f"{now:%Y%m%d-%H%M%S}KST_{method}_search_{uuid.uuid4().hex[:RUN_ID_RANDOM_HEX]}"


MANIFEST_PATH = INDEX_DIR / "manifest.json"
# 필드 → 허용 타입. git_commit은 git이 없는 PC에서 만든 경우 null일 수 있다.
MANIFEST_REQUIRED: dict[str, tuple[type, ...]] = {
    "fingerprint": (str,), "chunks": (int,), "embedding_model": (str,), "built_at": (str,), "git_commit": (str, type(None)),
}
MANIFEST_LOGGED = tuple(MANIFEST_REQUIRED)


class ManifestError(RetrievalError):
    """manifest가 없거나·깨졌거나·실제 색인과 다름. 공식 실험은 시작 전에 멈춘다."""


def verify_manifest(path: Path, *, bm25_fingerprint: str, vector_fingerprint: str | None,
                    embedding_model: str, chunk_count: int) -> dict:
    """build_index가 검증 통과 후에만 쓰는 manifest를 읽고, 실제로 로드한 색인과 맞는지 확인한다 (읽기 전용).

    문제가 하나라도 있으면 ManifestError (이유를 모두 모아서 알려 준다).
    """
    if not path.exists():
        raise ManifestError(f"manifest 없음: {path} — build_index가 끝나지 않았거나 실패했습니다 (build_index 다시 실행)")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise ManifestError(f"manifest를 읽을 수 없음 (JSON 형식 오류): {path} ({e})") from e
    if not isinstance(data, dict):
        raise ManifestError(f"manifest 형식 오류: JSON 객체가 아님 ({type(data).__name__})")
    problems = []
    for key, types in MANIFEST_REQUIRED.items():
        if key not in data:
            problems.append(f"필수 필드 없음: {key}")
        elif isinstance(data[key], bool) or not isinstance(data[key], types):  # bool은 int로 취급하지 않음
            problems.append(f"필드 형식 오류: {key}={data[key]!r}")
    if not problems:
        if data["fingerprint"] != bm25_fingerprint:
            problems.append(f"fingerprint 불일치: manifest {data['fingerprint'][:12]} / BM25 색인 {bm25_fingerprint[:12]}")
        if data["fingerprint"] != vector_fingerprint:
            problems.append(f"fingerprint 불일치: manifest {data['fingerprint'][:12]} / 벡터 색인 {str(vector_fingerprint)[:12]}")
        if data["embedding_model"] != embedding_model:
            problems.append(f"임베딩 모델 불일치: manifest {data['embedding_model']} / 색인·설정 {embedding_model}")
        if data["chunks"] != chunk_count:
            problems.append(f"청크 수 불일치: manifest {data['chunks']} / 로드된 청크 {chunk_count}")
    if problems:
        raise ManifestError("manifest 검증 실패: " + "; ".join(problems) + " (build_index 다시 실행)")
    return data


def index_info(manifest: dict | None, *, verified: bool, problem: str | None = None) -> dict:
    """로그 한 줄에 남길 색인 정보. 검증 여부를 함께 남겨 미검증 실험 결과를 구분한다."""
    info = {k: (manifest or {}).get(k) for k in MANIFEST_LOGGED}
    return {**info, "verified": verified, "problem": problem}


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
                answerable: bool | None = None, index: dict | None = None, llm_usage: dict | None = None,
                rerank: dict | None = None, gold_chunks: list[str] | None = None) -> dict:
    rec: dict = {
        "run_id": run_id,
        "logged_at": datetime.now(KST).isoformat(timespec="seconds"),
        "commit": commit,
        "index_fingerprint": index_fingerprint,
        # 어떤 색인으로 검색했는지 (index_info(): manifest 요약 + verified·problem)
        "index": index,
        "query_id": query_id,
        "method": method,
        "config": search_settings(method),
        "query": query,
        "status": "ok" if error is None else "retrieval_error",
        "error": None if error is None else redact(f"{type(error).__name__}: {error}"),
    }
    before = (rerank or {}).get("before", {})
    if result is not None:
        cands = []
        for c in result.candidates:
            row = {"chunk_id": c.chunk_id, "rank": c.rank, "score": c.score, "before_rank": c.before_rank}
            if c.chunk_id in before:  # C: 재정렬 전(B) 점수도 남긴다 (계약 변경 없이 로그에만)
                row["before_score"] = before[c.chunk_id]["score"]
            if store is not None and c.chunk_id in store:
                ch = store.get(c.chunk_id)
                row.update(document_id=ch.document_id, pdf_page=ch.pdf_page)
            cands.append(row)
        rec.update(rewritten=result.rewritten, filter_models=result.filter_models, latency_ms=result.latency_ms,
                   candidates=cands)
    if llm_usage is not None:
        rec["llm_usage"] = llm_usage  # SDK가 돌려준 실제 토큰 (C만)
    if rerank is not None:
        rec["rerank"] = {k: v for k, v in rerank.items() if k != "before"}  # fallback·지연·프롬프트 버전
    if method == "C_rerank":
        # 검색 성공(status)과 별개인 재정렬 상태: success = 재정렬 적용, fallback = B 순서로 복귀(이유는 rerank.fallback),
        # not_attempted = 검색 자체가 실패했거나 빈 질문이라 재정렬을 부르지 않음,
        # skipped = 설정상 재정렬 대상이 아님(비교·모델 미지정, single_model_only) → B 순서 그대로
        rec["rerank_status"] = ("not_attempted" if rerank is None
                                else "skipped" if rerank.get("skipped")
                                else "fallback" if rerank.get("fallback") else "success")
    if result is not None and store is not None:
        # 모델 범위 혼입: 질문 모델 중 어느 것에도 적용되지 않는 후보 (필터를 순위 전에 걸므로 0이어야 한다)
        fm = set(result.filter_models)
        rec["scope_violations"] = [c.chunk_id for c in result.candidates if fm and c.chunk_id in store
                                   and not fm & set(store.get(c.chunk_id).applicable_models)]
    if gold is not None:
        ranked = [(c.get("document_id"), c.get("pdf_page")) for c in rec.get("candidates", [])]
        r = gold_rank(ranked, gold)
        rec.update(answerable=answerable, gold_evidence=[g.model_dump() for g in gold], gold_rank=r,
                   hit5=None if not gold else bool(r and r <= 5),
                   recall20=None if not gold else r is not None)  # 후보 전체(최대 20) 안에 정답 쪽이 있는가
        if gold and result is not None and store is not None and len(result.filter_models) >= 2:
            # 비교 질문: 모델마다 '그 모델에 적용되는 정답 쪽 청크'가 상위 5개 안에 있는가
            want = {(g.document_id, g.pdf_page) for g in gold}
            top5 = [store.get(c.chunk_id) for c in result.candidates[:5] if c.chunk_id in store]
            rec["model_coverage5"] = {m: any((ch.document_id, ch.pdf_page) in want and m in ch.applicable_models
                                             for ch in top5) for m in result.filter_models}
        if rerank is not None and gold and store is not None:
            # C: 재정렬 전 B 검색 결과(같은 k개)에서의 정답 순위. C 결과를 거꾸로 정렬해 추정하지 않고,
            # 재정렬 전에 기록한 B 최종 순서를 그대로 쓴다 → C top-k 밖으로 밀려난 B 후보도 반영된다.
            n = len(rec.get("candidates", []))
            b_ids = [cid for cid, _ in sorted(before.items(), key=lambda kv: kv[1]["rank"])][:n]
            b_ranked = [(store.get(cid).document_id, store.get(cid).pdf_page) if cid in store else (None, None)
                        for cid in b_ids]
            rec["gold_rank_before"] = gold_rank(b_ranked, gold)
    if gold_chunks is not None:
        rec.update(chunk_metrics(result, store, gold_chunks))
    return rec


def chunk_metrics(result: RetrievalResult | None, store: ChunkStore | None, gold_chunks: list[str]) -> dict:
    """청크 기준 근거 적합성 (검증된 정답 청크 ID가 있을 때만).

    위의 hit5·recall20·gold_rank·model_coverage5는 **PDF 쪽 기준**이다 (공식 Evidence도 pdf_page로 채점).
    같은 쪽에 여러 사양표 행이 있으면 질문과 다른 행(예: LCD 질문에 메모리 행)도 쪽 적중이 된다.
    여기서는 원문으로 검증한 정답 청크 ID와 일치할 때만 적중으로 센다. 답변이 맞는지 판정하는 지표는 아니다.
    정답 청크가 비었거나 청크 파일에 없는 ID가 있으면 계산하지 않는다(None = 미측정).
    """
    none = {"chunk_gold_rank": None, "chunk_hit5": None, "chunk_recall20": None, "chunk_model_coverage5": None}
    if not gold_chunks or result is None or store is None:
        return none | {"gold_chunks": gold_chunks or None}
    unknown = [c for c in gold_chunks if c not in store]
    if unknown:  # 검증되지 않은(현재 청크와 맞지 않는) 정답 → 미측정
        return none | {"gold_chunks": gold_chunks, "gold_chunks_unknown": unknown}
    want = set(gold_chunks)
    ids = [c.chunk_id for c in result.candidates]
    r = next((i for i, cid in enumerate(ids, 1) if cid in want), None)
    out = {"gold_chunks": gold_chunks, "chunk_gold_rank": r, "chunk_hit5": bool(r and r <= 5),
           "chunk_recall20": r is not None, "chunk_model_coverage5": None}
    if len(result.filter_models) >= 2:
        # 비교 질문: 모델마다 '그 모델에 적용되는 정답 청크'가 top5에 있는가. 그 모델용 정답 청크가 없으면 None(미측정)
        top5 = set(ids[:5])
        out["chunk_model_coverage5"] = {
            m: (any(cid in top5 for cid in want if m in store.get(cid).applicable_models)
                if any(m in store.get(cid).applicable_models for cid in want) else None)
            for m in result.filter_models}
    return out


def append(records: Iterable[dict], path: Path = LOG_PATH) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    with open(path, "a", encoding="utf-8") as f:
        for rec in records:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            n += 1
    return n
