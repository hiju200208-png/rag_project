import pytest

from src.retrieval.evidence_eval import compare, load_run, parse_label, score, summarize

KNOWN = {"a", "b", "c", "d", "e", "noise"}


def question():
    return {"query_id": "q", "question": "synthetic", "evidence_models": ["A", "B"],
            "evidence_groups": [{"id": "speed", "models": ["A"], "alternatives": [["a"], ["b", "c"]]},
                                {"id": "resolution", "models": ["B"], "alternatives": [["d"]]},
                                {"id": "condition", "models": ["A"], "condition": "quiet",
                                 "alternatives": [["e"]]}]}


@pytest.mark.parametrize("ids,full,coverage,model_full", [
    (["a", "d", "e"], True, 1, 1), (["b", "c", "d", "e"], True, 1, 1),
    (["b", "d", "e"], False, 1, .5), (["noise", "a"], False, .5, 0), ([], False, 0, 0),
])
def test_group_logic(ids, full, coverage, model_full):
    result = score(parse_label(question(), KNOWN), ids, 5)
    assert (result["all_evidence"], result["model_coverage"], result["model_full_coverage"]) == (full, coverage, model_full)


@pytest.mark.parametrize("mode,expected", [("all", False), ("any", True)])
def test_explicit_legacy(mode, expected):
    label = parse_label({"gold_chunk_match": mode, "gold_chunk_ids": ["a", "b"]}, KNOWN)
    assert score(label, ["a"], 5)["all_evidence"] is expected
    assert score(label, ["a"], 5)["model_coverage"] is None


def test_unreviewed_flat_labels_and_unanswerable_are_unscored():
    assert parse_label({"gold_chunk_ids": ["a"]}, KNOWN) is None
    assert parse_label({"answerable": False}, KNOWN) is None
    assert summarize({}, {}, 5)["all_evidence_recall"] is None


@pytest.mark.parametrize("case", ["missing_model", "duplicate_group", "unknown_chunk", "empty_alt", "wrong_model", "unanswerable"])
def test_invalid_labels(case):
    q = question()
    if case == "missing_model":
        q["evidence_models"].append("C")
    elif case == "duplicate_group":
        q["evidence_groups"].append(q["evidence_groups"][0])
    elif case == "unknown_chunk":
        q["evidence_groups"][0]["alternatives"] = [["missing"]]
    elif case == "empty_alt":
        q["evidence_groups"][0]["alternatives"] = [[]]
    elif case == "wrong_model":
        q["evidence_groups"][0]["models"] = ["C"]
    else:
        q["answerable"] = False
    with pytest.raises(ValueError):
        parse_label(q, KNOWN)


def row():
    return {"run_id": "run", "query_id": "q", "query": "synthetic", "commit": "sha", "method": "B_hybrid",
            "config": {"retrieval": {}}, "index_fingerprint": "fp", "status": "ok",
            "index": {"verified": True, "fingerprint": "fp", "embedding_model": "text-embedding-3-small"},
            "candidates": [{"chunk_id": "a", "rank": 1}, {"chunk_id": "b", "rank": 2}]}


def test_run_errors_count_as_zero_not_missing():
    r = row()
    r["status"] = "retrieval_error"
    ranked, meta = load_run([r], "run", {"q": question()}, "fp", KNOWN)
    assert ranked == {"q": []} and meta["errors"] == 1
    assert summarize({"q": parse_label(question(), KNOWN)}, ranked, 5)["all_evidence_recall"] == 0


@pytest.mark.parametrize("case", ["missing", "duplicate", "unverified", "wrong_fp", "rank", "wrong_query", "unknown_id", "duplicate_chunk", "no_run"])
def test_run_validation(case):
    r = row()
    rows = [r]
    qs = {"q": question()}
    if case == "missing":
        qs["another"] = question()
    elif case == "duplicate":
        rows.append(r.copy())
    elif case == "unverified":
        r["index"]["verified"] = False
    elif case == "wrong_fp":
        r["index_fingerprint"] = "other"
    elif case == "rank":
        r["candidates"][0]["rank"] = 2
    elif case == "wrong_query":
        r["query"] = "different"
    elif case == "unknown_id":
        r["candidates"][0]["chunk_id"] = "missing"
    elif case == "duplicate_chunk":
        r["candidates"][1]["chunk_id"] = "a"
    else:
        rows = []
    with pytest.raises(ValueError):
        load_run(rows, "run", qs, "fp", KNOWN)


def test_paired_comparison_and_cutoff():
    label = parse_label(question(), KNOWN)
    labels = {"q1": label, "q2": label}
    a = {"q1": ["a", "d", "e"], "q2": ["a", "noise", "d"]}
    b = {"q1": ["a", "noise", "d"], "q2": ["a", "d", "e"]}
    result = compare(labels, a, b, 3)
    assert result["all_evidence_gains"] == result["all_evidence_losses"] == result["group_losses"] == 1
    assert result["baseline"]["all_evidence_recall"] == result["candidate"]["all_evidence_recall"] == .5
    assert score(label, ["a", "d", "noise", "e"], 3)["all_evidence"] is False
    assert score(label, ["a", "d", "noise", "e"], 4)["all_evidence"] is True


def test_cli_offline_reads_two_saved_runs(monkeypatch, tmp_path, capsys):
    import json
    import sys
    from types import SimpleNamespace as NS

    from src.retrieval.evidence_eval import main

    monkeypatch.setitem(sys.modules, "src.retrieval.corpus", NS(
        load_chunks=lambda: [NS(chunk_id=c) for c in sorted(KNOWN)],
        chunks_fingerprint=lambda chunks: "fp"))
    qpath = tmp_path / "questions.json"
    qpath.write_text(json.dumps([question()]), encoding="utf-8")
    old = row()
    new = row() | {"run_id": "new", "commit": "candidate", "candidates": [
        {"chunk_id": cid, "rank": i} for i, cid in enumerate(["a", "d", "e"], 1)]}
    path = tmp_path / "runs.jsonl"
    path.write_text("\n".join(json.dumps(r) for r in [old, new]), encoding="utf-8")
    assert main(["--questions", str(qpath), "--baseline-log", str(path), "--baseline-run", "run",
                 "--candidate-log", str(path), "--candidate-run", "new", "--details", "--k", "5"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["metrics"][0]["all_evidence_gains"] == 1
    assert result["metrics"][0]["details"][0]["groups"][2]["condition"] == "quiet"
    assert result["unscored"] == 0 and result["index_fingerprint"] == "fp"
    assert len(result["labels_sha256"]) == 64
