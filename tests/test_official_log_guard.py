"""공식 로그 경로 보호 테스트 (PR #6 P1). 공개 DEV가 아닌 질문은 어떤 경로 표기로도 공식 로그에 쓰지 못한다."""
from __future__ import annotations

import hashlib
import os
import sys

import pytest

from src.retrieval import run_search
from tests.test_manifest_check import calls, fake_runtime, good_manifest, write  # noqa: F401  (fixture 재사용)

Q = [{"query_id": "X", "question": "q", "type": "spec"}]


@pytest.fixture()
def env(monkeypatch, tmp_path):
    """임시 폴더에 공식 로그(기존 성공 줄 1개)·공개 DEV 문항·개인 질문 파일을 만든다."""
    results = tmp_path / "results"
    (results / "scratch").mkdir(parents=True)
    log = results / "retrieval_results.jsonl"
    log.write_text('{"run_id": "old-success"}\n', encoding="utf-8")
    dev = write(tmp_path / "questions.json", Q)
    mine = write(tmp_path / "my_questions.json", Q)
    monkeypatch.setattr(run_search, "LOG_PATH", log)
    monkeypatch.setattr(run_search, "SCRATCH_LOG_PATH", results / "scratch" / "retrieval_results.jsonl")
    monkeypatch.setattr(run_search, "QUESTIONS_PATH", dev)
    fake_runtime(monkeypatch)
    good_manifest(monkeypatch, tmp_path)
    return {"log": log, "results": results, "dev": dev, "mine": mine, "tmp": tmp_path}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def refused(env, calls, argv, capsys):  # noqa: F811
    before = digest(env["log"])
    assert run_search.main(argv) == 1
    assert calls == []  # 검색 시작 안 함
    assert digest(env["log"]) == before  # 공식 로그 그대로
    assert "공개 DEV 문항" in capsys.readouterr().err


def test_non_dev_with_official_out_is_refused(env, calls, capsys):  # noqa: F811
    refused(env, calls, ["--questions", str(env["mine"]), "--out", str(env["log"])], capsys)


def test_relative_path_bypass_is_refused(env, calls, capsys, monkeypatch):  # noqa: F811
    monkeypatch.chdir(env["tmp"])
    refused(env, calls, ["--questions", "my_questions.json", "--out", "results/retrieval_results.jsonl"], capsys)


def test_dotdot_bypass_is_refused(env, calls, capsys):  # noqa: F811
    sneaky = env["results"] / "scratch" / ".." / "retrieval_results.jsonl"
    refused(env, calls, ["--questions", str(env["mine"]), "--out", str(sneaky)], capsys)


@pytest.mark.skipif(sys.platform != "win32", reason="대소문자 무시는 Windows 파일 시스템 동작")
def test_case_bypass_is_refused_on_windows(env, calls, capsys):  # noqa: F811
    upper = env["results"] / "RETRIEVAL_RESULTS.JSONL"
    refused(env, calls, ["--questions", str(env["mine"]), "--out", str(upper)], capsys)


def test_hardlink_bypass_is_refused(env, calls, capsys):  # noqa: F811
    link = env["results"] / "scratch" / "alias.jsonl"
    try:
        os.link(env["log"], link)
    except OSError:
        pytest.skip("이 파일 시스템은 하드 링크를 지원하지 않음")
    refused(env, calls, ["--questions", str(env["mine"]), "--out", str(link)], capsys)


def test_non_dev_defaults_to_scratch(env, calls):  # noqa: F811
    before = digest(env["log"])
    assert run_search.main(["--questions", str(env["mine"])]) == 0
    assert len(calls) == 1
    assert digest(env["log"]) == before
    assert (env["results"] / "scratch" / "retrieval_results.jsonl").exists()


def test_non_dev_with_other_out_is_allowed(env, calls):  # noqa: F811
    out = env["tmp"] / "mine.jsonl"
    assert run_search.main(["--questions", str(env["mine"]), "--out", str(out)]) == 0
    assert out.exists() and len(calls) == 1


def test_dev_questions_to_official_log_allowed(env, calls):  # noqa: F811
    assert run_search.main(["--questions", str(env["dev"]), "--out", str(env["log"])]) == 0
    assert len(env["log"].read_text(encoding="utf-8").splitlines()) == 2  # 기존 줄 + 새 줄


def test_dev_questions_with_other_spelling_still_dev(env, calls, monkeypatch):  # noqa: F811
    monkeypatch.chdir(env["tmp"])
    assert run_search.main(["--questions", "./results/../questions.json", "--out", str(env["log"])]) == 0


def test_same_path():
    from pathlib import Path

    here = Path(__file__)
    assert run_search.same_path(here, here.parent / "." / here.name)
    assert not run_search.same_path(here, here.parent / "nope.py")
