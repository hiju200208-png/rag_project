"""manifest 검증 테스트 (PR #6 안정화 TASK 2). 정상·누락·손상·불일치, 공식/scratch 분리. API 호출 없음."""
from __future__ import annotations

import hashlib
import json

import pytest

from src.retrieval import run_search, search_log
from src.retrieval.search_log import ManifestError, index_info, verify_manifest

FP = "a" * 64
MODEL = "text-embedding-3-small"
GOOD = {"fingerprint": FP, "chunks": 20, "embedding_model": MODEL, "built_at": "2026-11-22T13:02:34+00:00",
        "git_commit": "f28c7ef", "by_document": {"x": 20}, "embedded_now": 0}


def write(path, data):
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
    return path


def verify(path, **kw):
    args = {"bm25_fingerprint": FP, "vector_fingerprint": FP, "embedding_model": MODEL, "chunk_count": 20} | kw
    return verify_manifest(path, **args)


# --- verify_manifest ---
def test_valid_manifest(tmp_path):
    assert verify(write(tmp_path / "m.json", GOOD))["chunks"] == 20


def test_git_commit_may_be_null(tmp_path):
    verify(write(tmp_path / "m.json", GOOD | {"git_commit": None}))


def test_missing_file(tmp_path):
    with pytest.raises(ManifestError, match="manifest 없음"):
        verify(tmp_path / "none.json")


@pytest.mark.parametrize("raw", ["{", "", "not json", '{"fingerprint": '])
def test_broken_json(tmp_path, raw):
    with pytest.raises(ManifestError, match="JSON 형식 오류"):
        verify(write(tmp_path / "m.json", raw))


@pytest.mark.parametrize("raw", ["[]", '"text"', "123", "null"])
def test_not_an_object(tmp_path, raw):
    with pytest.raises(ManifestError, match="객체가 아님"):
        verify(write(tmp_path / "m.json", raw))


@pytest.mark.parametrize("field", ["fingerprint", "chunks", "embedding_model", "built_at", "git_commit"])
def test_missing_required_field(tmp_path, field):
    data = {k: v for k, v in GOOD.items() if k != field}
    with pytest.raises(ManifestError, match=f"필수 필드 없음: {field}"):
        verify(write(tmp_path / "m.json", data))


@pytest.mark.parametrize(("field", "bad"), [("chunks", "20"), ("chunks", True), ("fingerprint", 1),
                                            ("embedding_model", None), ("built_at", 0)])
def test_wrong_field_type(tmp_path, field, bad):
    with pytest.raises(ManifestError, match=f"필드 형식 오류: {field}"):
        verify(write(tmp_path / "m.json", GOOD | {field: bad}))


@pytest.mark.parametrize(("kw", "msg"), [
    ({"bm25_fingerprint": "b" * 64}, "BM25 색인"),
    ({"vector_fingerprint": "c" * 64}, "벡터 색인"),
    ({"vector_fingerprint": None}, "벡터 색인"),
    ({"embedding_model": "text-embedding-3-large"}, "임베딩 모델 불일치"),
    ({"chunk_count": 19}, "청크 수 불일치"),
])
def test_mismatch_with_loaded_index(tmp_path, kw, msg):
    with pytest.raises(ManifestError, match=msg):
        verify(write(tmp_path / "m.json", GOOD), **kw)


def test_all_problems_reported_together(tmp_path):
    with pytest.raises(ManifestError) as e:
        verify(write(tmp_path / "m.json", GOOD), embedding_model="x", chunk_count=1)
    assert "임베딩 모델" in str(e.value) and "청크 수" in str(e.value)


def test_verify_is_read_only(tmp_path):
    p = write(tmp_path / "m.json", GOOD)
    before = p.read_bytes()
    verify(p)
    assert p.read_bytes() == before


def test_index_info():
    assert index_info(GOOD, verified=True)["verified"] is True
    bad = index_info(None, verified=False, problem="manifest 없음")
    assert bad == {"fingerprint": None, "chunks": None, "embedding_model": None, "built_at": None,
                   "git_commit": None, "verified": False, "problem": "manifest 없음"}


# --- run_search.main: 공식 / scratch 분리 ---
class _Idx:
    def __init__(self, fp):
        self.fingerprint = fp


def fake_runtime(monkeypatch, *, bm25_fp=FP, vector_fp=FP, chunks=20):
    from src.retrieval import runtime

    monkeypatch.setattr(runtime, "warmup", lambda: None)
    monkeypatch.setattr(runtime, "store", lambda: list(range(chunks)))
    monkeypatch.setattr(runtime, "bm25", lambda: _Idx(bm25_fp))
    monkeypatch.setattr(runtime, "vector", lambda: _Idx(vector_fp))


def good_manifest(monkeypatch, tmp_path, data=GOOD):
    path = tmp_path / "manifest.json"
    if data is not None:
        write(path, data)
    monkeypatch.setattr(search_log, "MANIFEST_PATH", path)
    return path


@pytest.fixture()
def calls(monkeypatch):
    """run()이 불렸는지와 받은 index 정보를 기록 (실제 검색·API 없음)."""
    seen = []

    def fake_run(questions, methods, retrieve_fn, store, out, fp, index, gold_chunks=None):
        seen.append(index)
        search_log.append([{"run_id": "new", "index": index}], out)
        return [{"run_id": "new", "method": m, "questions": 1, "scored": 0, "hit5": 0, "mrr20": None,
                 "errors": 0, "error_ids": [], "latency_p95_ok_ms": None, "misses": []} for m in methods]

    monkeypatch.setattr(run_search, "run", fake_run)
    return seen


@pytest.fixture()
def official(monkeypatch, tmp_path):
    """공식 로그 경로를 임시 파일로 바꾸고, 기존 성공 로그가 한 줄 있는 상태로 만든다."""
    log = tmp_path / "retrieval_results.jsonl"
    log.write_text('{"run_id": "old-success"}\n', encoding="utf-8")
    monkeypatch.setattr(run_search, "LOG_PATH", log)
    q = write(tmp_path / "q.json", [{"query_id": "X", "question": "q", "type": "spec"}])
    monkeypatch.setattr(run_search, "QUESTIONS_PATH", q)  # 이 임시 파일을 공개 DEV 문항으로 취급
    return {"log": log, "argv": ["--questions", str(q), "--methods", "B_hybrid", "--out", str(log)]}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_official_ok_with_valid_manifest(monkeypatch, tmp_path, calls, official):
    fake_runtime(monkeypatch)
    good_manifest(monkeypatch, tmp_path)
    assert run_search.main(official["argv"]) == 0
    assert calls[0]["verified"] is True and calls[0]["fingerprint"] == FP
    lines = official["log"].read_text(encoding="utf-8").splitlines()
    assert lines[0] == '{"run_id": "old-success"}' and len(lines) == 2  # 기존 줄 유지 + 새 줄 추가


@pytest.mark.parametrize("case", ["missing", "broken", "fields", "fingerprint", "model", "chunks"])
def test_official_fails_before_start_and_keeps_log(monkeypatch, tmp_path, calls, official, case):
    fake_runtime(monkeypatch, bm25_fp="b" * 64 if case == "fingerprint" else FP,
                 chunks=19 if case == "chunks" else 20)
    data = {"missing": None, "broken": "{", "fields": {"fingerprint": FP},
            "fingerprint": GOOD, "model": GOOD | {"embedding_model": "other"}, "chunks": GOOD}[case]
    good_manifest(monkeypatch, tmp_path, data)
    before = digest(official["log"])
    assert run_search.main(official["argv"]) == 1
    assert calls == []  # 검색을 시작하지 않음
    assert digest(official["log"]) == before  # 기존 성공 로그 그대로


def test_official_rejects_allow_unverified(monkeypatch, tmp_path, calls, official):
    fake_runtime(monkeypatch)
    good_manifest(monkeypatch, tmp_path)
    before = digest(official["log"])
    assert run_search.main(official["argv"] + ["--allow-unverified-index"]) == 1
    assert calls == [] and digest(official["log"]) == before


def test_scratch_fails_by_default_with_reason(monkeypatch, tmp_path, calls, capsys):
    fake_runtime(monkeypatch)
    good_manifest(monkeypatch, tmp_path, None)
    q = write(tmp_path / "q.json", [{"query_id": "X", "question": "q", "type": "spec"}])
    assert run_search.main(["--questions", str(q), "--out", str(tmp_path / "s.jsonl")]) == 1
    err = capsys.readouterr().err
    assert "manifest 없음" in err and "--allow-unverified-index" in err
    assert calls == []


def test_scratch_allowed_with_flag_marks_unverified(monkeypatch, tmp_path, calls, capsys):
    fake_runtime(monkeypatch)
    good_manifest(monkeypatch, tmp_path, None)
    q = write(tmp_path / "q.json", [{"query_id": "X", "question": "q", "type": "spec"}])
    out = tmp_path / "s.jsonl"
    assert run_search.main(["--questions", str(q), "--out", str(out), "--allow-unverified-index"]) == 0
    assert calls[0]["verified"] is False and "manifest 없음" in calls[0]["problem"]
    assert json.loads(out.read_text(encoding="utf-8"))["index"]["verified"] is False
    assert "[경고]" in capsys.readouterr().err
