"""prepare_server 판정 회귀 테스트. 하위 명령(run)·git·색인 입구를 바꿔 끼워 PDF·API 없이 돈다."""
from __future__ import annotations

import hashlib
import json

import pytest

from src.ops import prepare_server as ps


@pytest.fixture(autouse=True)
def fresh(monkeypatch, tmp_path):
    monkeypatch.setattr(ps, "results", [])
    monkeypatch.setattr(ps, "ROOT", tmp_path)
    monkeypatch.setattr(ps, "INDEX_LOCK", tmp_path / "index" / ".build.lock")


@pytest.fixture(autouse=True)
def fake_clock(monkeypatch):
    """요청 간격·백오프 대기를 실제로 기다리지 않고 기록만 한다 (시계는 SLEEP만큼 흐른다)."""
    clock = {"t": 1000.0}
    sleeps: list[float] = []
    def sleep(sec):
        sleeps.append(sec)
        clock["t"] += sec
    monkeypatch.setattr(ps, "SLEEP", sleep)
    monkeypatch.setattr(ps, "NOW", lambda: clock["t"])
    monkeypatch.setattr(ps, "_last_request", None)
    return sleeps


def statuses(step: str) -> list[str]:
    return [s for s, name, _ in ps.results if name == step]


def fake_run(monkeypatch, fail: set[tuple[str, ...]] = frozenset()):
    calls = []
    def run(module, *args):
        calls.append((module, *args))
        return (module, *args) not in fail
    monkeypatch.setattr(ps, "run", run)
    return calls


# --- P0-2 색인 ---------------------------------------------------------------
def test_no_index_entry_fails_in_submit_mode_warns_in_dev(monkeypatch):
    monkeypatch.setattr(ps, "has_index_entry", lambda: False)
    ps.index_step(build=True, strict=True)
    ps.index_step(build=True, strict=False)
    assert statuses("색인") == ["[실패]", "[경고]"]


def test_build_then_check_ok(monkeypatch):
    monkeypatch.setattr(ps, "has_index_entry", lambda: True)
    calls = fake_run(monkeypatch)
    ps.index_step(build=True, strict=True)
    assert calls == [("src.data.build_index",), ("src.data.build_index", "--check")]
    assert statuses("색인") == ["[OK]"]


@pytest.mark.parametrize("strict", [True, False])
def test_check_failure_is_fail_by_exit_code(monkeypatch, strict):
    monkeypatch.setattr(ps, "has_index_entry", lambda: True)
    fake_run(monkeypatch, fail={("src.data.build_index", "--check")})
    ps.index_step(build=False, strict=strict)
    assert statuses("색인") == ["[실패]"]


def test_build_failure_skips_check(monkeypatch):
    monkeypatch.setattr(ps, "has_index_entry", lambda: True)
    calls = fake_run(monkeypatch, fail={("src.data.build_index",)})
    ps.index_step(build=True, strict=True)
    assert calls == [("src.data.build_index",)]
    assert statuses("색인") == ["[실패]"]


def test_leftover_lock_fails_without_running(monkeypatch):
    monkeypatch.setattr(ps, "has_index_entry", lambda: True)
    ps.INDEX_LOCK.parent.mkdir(parents=True)
    ps.INDEX_LOCK.write_text("pid", encoding="utf-8")
    calls = fake_run(monkeypatch)
    ps.index_step(build=True, strict=False)
    assert calls == [] and statuses("색인") == ["[실패]"]


# --- P1 Git ----------------------------------------------------------------------
def fake_git(monkeypatch, *, head="a" * 40, remote="a" * 40, dirty="", fetch_ok=True):
    def git(*args):
        if args[0] == "fetch":
            return "" if fetch_ok else None
        if args == ("rev-parse", "HEAD"):
            return head
        if args == ("rev-parse", "--abbrev-ref", "HEAD"):
            return "main"
        if args == ("rev-parse", "origin/main"):
            return remote
        if args[0] == "status":
            return dirty
        raise AssertionError(args)
    monkeypatch.setattr(ps, "git", git)


@pytest.mark.parametrize("kw, strict, expect", [
    ({}, True, "[OK]"),
    ({"remote": "b" * 40}, True, "[실패]"),
    ({"remote": "b" * 40}, False, "[경고]"),
    ({"fetch_ok": False}, True, "[실패]"),
    ({"fetch_ok": False}, False, "[경고]"),
    ({"dirty": " M src/x.py"}, False, "[실패]"),
    ({"head": None}, False, "[실패]"),
])
def test_git_judgement(monkeypatch, kw, strict, expect):
    fake_git(monkeypatch, **kw)
    ps.check_git(strict)
    assert statuses("Git") == [expect]


# --- P1 PDF 재수집 -------------------------------------------------------------
def setup_meta(monkeypatch, tmp_path, content: bytes):
    meta = tmp_path / "metadata.json"
    meta.write_text(json.dumps({"documents": [{
        "document_id": "MAN-LASER-CVL2508", "source_url": "https://example.invalid/a.pdf",
        "local_file": "data/raw/laser.pdf", "sha256": hashlib.sha256(content).hexdigest()}]}), encoding="utf-8")
    monkeypatch.setattr(ps, "METADATA_PATH", meta)
    return tmp_path / "data" / "raw" / "laser.pdf"


def test_download_good_existing_file_untouched(monkeypatch, tmp_path):
    pdf = setup_meta(monkeypatch, tmp_path, b"good")
    pdf.parent.mkdir(parents=True)
    pdf.write_bytes(b"good")
    monkeypatch.setattr(ps, "fetch", lambda *a: pytest.fail("받으면 안 됨"))
    ps.download()
    assert ps.results == []


def test_download_mismatch_not_overwritten_without_flag(monkeypatch, tmp_path):
    pdf = setup_meta(monkeypatch, tmp_path, b"good")
    pdf.parent.mkdir(parents=True)
    pdf.write_bytes(b"old")
    monkeypatch.setattr(ps, "fetch", lambda *a: pytest.fail("받으면 안 됨"))
    ps.download()
    assert pdf.read_bytes() == b"old" and statuses("PDF 받기") == ["[실패]"]


def test_redownload_backs_up_and_replaces(monkeypatch, tmp_path):
    pdf = setup_meta(monkeypatch, tmp_path, b"good")
    pdf.parent.mkdir(parents=True)
    pdf.write_bytes(b"old")
    monkeypatch.setattr(ps, "fetch", lambda url, dest: dest.write_bytes(b"good"))
    ps.download(redownload=True)
    assert pdf.read_bytes() == b"good"
    assert (pdf.parent / "laser.mismatch.pdf").read_bytes() == b"old"
    assert statuses("PDF 받기") == ["[OK]"]


def test_downloaded_file_with_wrong_hash_not_placed(monkeypatch, tmp_path):
    pdf = setup_meta(monkeypatch, tmp_path, b"good")
    monkeypatch.setattr(ps, "fetch", lambda url, dest: dest.write_bytes(b"changed"))
    ps.download()
    assert not pdf.exists() and (pdf.parent / "laser.pdf.part").exists()
    assert statuses("PDF 받기") == ["[실패]"]


def test_download_network_error_cleans_part(monkeypatch, tmp_path):
    pdf = setup_meta(monkeypatch, tmp_path, b"good")
    def boom(url, dest):
        dest.write_bytes(b"half")
        raise OSError("reset")
    monkeypatch.setattr(ps, "fetch", boom)
    ps.download()
    assert not pdf.exists() and not (pdf.parent / "laser.pdf.part").exists()
    assert statuses("PDF 받기") == ["[실패]"]


# --- 전체 흐름: 색인 입구 없으면 제출 준비는 종료 코드 1 -----------------------------
def test_main_without_index_entry_exits_1(monkeypatch):
    for name in ("check_packages", "check_api_key", "check_chunks"):
        monkeypatch.setattr(ps, name, lambda: None)
    fake_run(monkeypatch)
    fake_git(monkeypatch)
    monkeypatch.setattr(ps, "has_index_entry", lambda: False)
    assert ps.main([]) == 1
    assert ps.main(["--dev"]) == 0


# --- Brother 요청 규칙: 간격 8초·재시도 2회·403 즉시 중단 ---------------------------
def setup_two_docs(monkeypatch, tmp_path):
    docs = []
    for name in ("inkjet", "laser"):
        docs.append({"document_id": name, "source_url": f"https://example.invalid/{name}.pdf",
                     "local_file": f"data/raw/{name}.pdf", "sha256": hashlib.sha256(name.encode()).hexdigest()})
    meta = tmp_path / "metadata.json"
    meta.write_text(json.dumps({"documents": docs}), encoding="utf-8")
    monkeypatch.setattr(ps, "METADATA_PATH", meta)


def http_error(code):
    import urllib.error
    return urllib.error.HTTPError("https://example.invalid", code, "x", {}, None)


def test_two_downloads_are_spaced_at_least_6s(monkeypatch, tmp_path, fake_clock):
    setup_two_docs(monkeypatch, tmp_path)
    times = []
    def fetch(url, dest):
        times.append(ps.NOW())
        dest.write_bytes(url.rsplit("/", 1)[1].removesuffix(".pdf").encode())
    monkeypatch.setattr(ps, "fetch", fetch)
    ps.download()
    assert statuses("PDF 받기") == ["[OK]", "[OK]"]
    assert len(times) == 2 and times[1] - times[0] >= 6  # 가이드 최소 6초
    assert ps.REQUEST_INTERVAL >= 8                         # 권장 8~10초


def test_403_stops_all_downloads_without_retry(monkeypatch, tmp_path, fake_clock):
    setup_two_docs(monkeypatch, tmp_path)
    calls = []
    def fetch(url, dest):
        calls.append(url)
        raise http_error(403)
    monkeypatch.setattr(ps, "fetch", fetch)
    ps.download()
    assert len(calls) == 1                       # 재시도도, 다음 문서 요청도 없음
    assert statuses("PDF 받기") == ["[실패]"] and "403" in ps.results[0][2]
    assert not list((tmp_path / "data" / "raw").glob("*.part"))


def test_503_retried_with_backoff_then_succeeds(monkeypatch, tmp_path, fake_clock):
    setup_meta(monkeypatch, tmp_path, b"good")
    answers = [http_error(503), None]
    def fetch(url, dest):
        err = answers.pop(0)
        if err:
            raise err
        dest.write_bytes(b"good")
    monkeypatch.setattr(ps, "fetch", fetch)
    ps.download()
    assert statuses("PDF 받기") == ["[OK]"]
    assert ps.BACKOFF_BASE in fake_clock            # 첫 재시도 전 백오프 10초


def test_network_error_retried_twice_then_fails(monkeypatch, tmp_path, fake_clock):
    setup_meta(monkeypatch, tmp_path, b"good")
    calls = []
    def fetch(url, dest):
        calls.append(url)
        raise TimeoutError("timed out")
    monkeypatch.setattr(ps, "fetch", fetch)
    ps.download()
    assert len(calls) == 1 + ps.MAX_RETRIES == 3
    assert [s for s in fake_clock if s >= ps.BACKOFF_BASE] == [10.0, 20.0]
    assert statuses("PDF 받기") == ["[실패]"]


def test_404_not_retried(monkeypatch, tmp_path, fake_clock):
    setup_meta(monkeypatch, tmp_path, b"good")
    calls = []
    def fetch(url, dest):
        calls.append(url)
        raise http_error(404)
    monkeypatch.setattr(ps, "fetch", fetch)
    ps.download()
    assert len(calls) == 1 and statuses("PDF 받기") == ["[실패]"]


# --- 근거 보충 파일 (Day-3) ------------------------------------------------------
def _write_supplements(tmp_path, monkeypatch, supplements, chunk_ids):
    processed = tmp_path / "data" / "processed"
    processed.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(ps, "PROCESSED_DIR", processed)
    (processed / "chunks.jsonl").write_text(
        "\n".join(json.dumps({"chunk_id": cid}) for cid in chunk_ids), encoding="utf-8")
    if supplements is not None:
        (processed / "context_supplements.json").write_text(json.dumps(supplements), encoding="utf-8")


def test_supplements_built_after_index_and_matched_to_chunks(monkeypatch, tmp_path):
    _write_supplements(tmp_path, monkeypatch, {"A#p1#01": "[각주 1] x"}, ["A#p1#01", "A#p2#01"])
    calls = fake_run(monkeypatch)
    ps.supplements_step(build=True, strict=True)
    assert calls == [("src.data.context_supplements",)]
    assert statuses("근거 보충") == ["[OK]"]


@pytest.mark.parametrize("strict,expect", [(True, "[실패]"), (False, "[경고]")])
def test_missing_supplements_file(monkeypatch, tmp_path, strict, expect):
    _write_supplements(tmp_path, monkeypatch, None, ["A#p1#01"])
    fake_run(monkeypatch)
    ps.supplements_step(build=False, strict=strict)
    assert statuses("근거 보충") == [expect]


def test_stale_supplements_after_rechunk_fail(monkeypatch, tmp_path):
    _write_supplements(tmp_path, monkeypatch, {"OLD#p9#01": "[각주 1] x"}, ["A#p1#01"])
    fake_run(monkeypatch)
    ps.supplements_step(build=False, strict=True)
    assert statuses("근거 보충") == ["[실패]"]


def test_supplements_build_failure(monkeypatch, tmp_path):
    _write_supplements(tmp_path, monkeypatch, None, ["A#p1#01"])
    fake_run(monkeypatch, fail={("src.data.context_supplements",)})
    ps.supplements_step(build=True, strict=True)
    assert statuses("근거 보충") == ["[실패]"]
