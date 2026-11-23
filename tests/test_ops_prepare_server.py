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
