"""B10 Context Packing — synthetic fixtures only (no PDF text, no official questions)."""
from itertools import permutations
from types import SimpleNamespace as NS

import pytest

from src.retrieval.context_packing import groups_from_link, pack_context
from src.retrieval.structure import LinkResult, StructureRecord, resolve_links


def C(cid, text=None, models=("A",), doc="doc", page=1, end=None):
    return NS(chunk_id=cid, text=text or f"text {cid}", applicable_models=list(models),
              document_id=doc, pdf_page=page, pdf_page_end=end)


def R(rid, chunk, ctype="table_row", models=("A",), links=(), path=("전력",), scope="t1",
      doc="doc", pages=(1,), verified=True):
    return StructureRecord(rid, chunk, doc, ctype, tuple(models), tuple(path), tuple(pages),
                           scope, tuple(links), verified)


def lk(*chunks):
    return {c.chunk_id: c for c in chunks}


def test_single_model_row_with_footnote_kept_together():
    look = lk(C("row"), C("x1"), C("x2"), C("x3"), C("x4"), C("fn"))
    link = resolve_links([R("r", "row", links=("f",)), R("f", "fn", "footnote")], ["r"],
                         models=["A"], item_terms=["전력"])
    out = pack_context(["x1", "row", "x2", "x3", "x4", "fn"], ["x1", "row", "x2", "x3", "x4"],
                       look, models=["A"], link=link, limit=5)
    assert out.state == "packed"
    assert out.chunk_ids == ("x1", "row", "fn", "x2", "x3")  # x4 (lowest baseline) dropped
    assert set(out.protected_ids) == {"row", "fn"}


def test_two_models_each_footnote():
    look = lk(C("ra", models=("A",)), C("rb", models=("B",)), C("fa", models=("A",)),
              C("fb", models=("B",)), C("x"))
    recs = [R("a", "ra", links=("fa",)), R("b", "rb", models=("B",), links=("fb",)),
            R("fa", "fa", "footnote"), R("fb", "fb", "footnote", models=("B",))]
    link = resolve_links(recs, ["a", "b"], models=["A", "B"], item_terms=["전력"])
    out = pack_context(["ra", "x", "rb"], ["ra", "x", "rb"], look, models=["A", "B"],
                       link=link, limit=5)
    assert out.chunk_ids == ("ra", "fa", "x", "rb", "fb")


def test_no_relation_keeps_baseline():
    look = lk(C("a"), C("b"))
    for link in (None, LinkResult("fallback", reason="x"), LinkResult("unknown")):
        out = pack_context(["a", "b"], ["a", "b"], look, models=["A"], link=link, limit=5)
        assert (out.state, out.chunk_ids) == ("fallback", ("a", "b"))


def test_missing_model_coverage_is_not_success():
    look = lk(C("ra"), C("fa"), C("x"))
    link = LinkResult("candidate", (R("a", "ra", links=("fa",)), R("fa", "fa", "footnote")))
    out = pack_context(["ra"], ["x"], look, models=["A", "B"], link=link, limit=5)
    assert out.state == "fallback" and out.unmet == ("model:B",)
    assert out.chunk_ids == ("x",)


def test_condition_footnote_chunk_missing_falls_back():
    look = lk(C("ra"), C("x"))  # footnote chunk not available
    link = LinkResult("candidate", (R("a", "ra", links=("fa",)), R("fa", "fn-missing", "footnote")))
    out = pack_context(["ra"], ["x"], look, models=["A"], link=link, limit=5)
    assert (out.state, out.reason) == ("fallback", "missing_group_chunk")


def test_required_over_budget_falls_back_not_truncated():
    look = lk(C("ra"), C("fa"), C("x"))
    link = LinkResult("candidate", (R("a", "ra", links=("fa",)), R("fa", "fa", "footnote")))
    out = pack_context(["ra"], ["x"], look, models=["A"], link=link, limit=1)
    assert (out.state, out.reason, out.chunk_ids) == ("fallback", "required_over_budget", ("x",))


def test_same_text_different_models_both_kept():
    look = lk(C("ra", "same", models=("A",)), C("rb", "same", models=("B",)))
    link = LinkResult("candidate", (R("a", "ra"), R("b", "rb", models=("B",))))
    out = pack_context(["ra", "rb"], ["ra", "rb"], look, models=["A", "B"], link=link, limit=5)
    assert out.chunk_ids == ("ra", "rb")


def test_exact_duplicate_fill_removed_but_protected_kept():
    look = lk(C("ra", "v"), C("dup", "v"), C("x"))
    link = LinkResult("candidate", (R("a", "ra"),))
    out = pack_context(["ra", "dup", "x"], ["ra", "dup", "x"], look, models=["A"], link=link, limit=5)
    assert out.chunk_ids == ("ra", "x")


def test_same_text_different_page_not_deduplicated():
    look = lk(C("ra", "v", page=3), C("p9", "v", page=9))
    link = LinkResult("candidate", (R("a", "ra"),))
    out = pack_context(["ra", "p9"], ["ra", "p9"], look, models=["A"], link=link, limit=5)
    assert out.chunk_ids == ("ra", "p9")


def test_figure_description_link():
    look = lk(C("fig"), C("cap"), C("x"))
    recs = [R("g", "fig", "figure", links=("c",)), R("c", "cap", "figure")]
    link = resolve_links(recs, ["g"], models=["A"], item_terms=["전력"])
    out = pack_context(["x", "fig"], ["x", "fig"], look, models=["A"], link=link, limit=3)
    assert out.chunk_ids == ("x", "fig", "cap")


def test_structure_disabled_is_baseline_identity():
    look = lk(C("a"), C("b"), C("c"))
    out = pack_context(["c", "a", "b"], ["a", "b"], look, models=["A"], link=None, limit=1)
    assert out.chunk_ids == ("a", "b") and out.context_chars == out.baseline_chars


def test_pages_preserved_per_chunk():
    look = lk(C("ra", page=10, end=11), C("fa", doc="doc", page=12))
    link = LinkResult("candidate", (R("a", "ra", links=("fa",)), R("fa", "fa", "footnote")))
    out = pack_context(["ra"], [], look, models=["A"], link=link, limit=5)
    assert [(s.chunk_id, s.pdf_page, s.pdf_page_end) for s in out.sources] == [
        ("ra", 10, 11), ("fa", 12, None)]


def test_cycle_duplicate_and_invalid_relations_fall_back_in_b08():
    look = lk(C("ra"), C("fa"), C("x"))
    cyc = [R("a", "ra", links=("f",)), R("f", "fa", "footnote", links=("a",))]
    dup = [R("a", "ra"), R("a", "ra")]
    wrong = [R("a", "ra", links=("f",)), R("f", "fa", "footnote", scope="other")]
    for recs in (cyc, dup, wrong):
        link = resolve_links(recs, ["a"], models=["A"], item_terms=["전력"])
        out = pack_context(["ra", "x"], ["x"], look, models=["A"], link=link, limit=5)
        assert out.state == "fallback" and out.chunk_ids == ("x",)


def test_duplicate_member_listed_once():
    look = lk(C("ra"), C("fa"))
    link = LinkResult("candidate", (R("a", "ra", links=("f", "f")), R("f", "fa", "footnote")))
    out = pack_context(["ra"], [], look, models=["A"], link=link, limit=5)
    assert out.chunk_ids == ("ra", "fa")


def test_general_question_unchanged():
    look = lk(*(C(str(i)) for i in range(5)))
    ids = [str(i) for i in range(5)]
    out = pack_context(ids, ids, look, models=[], link=None, limit=5)
    assert out.chunk_ids == tuple(ids) and out.state == "fallback"


def test_missing_baseline_chunk_falls_back():
    link = LinkResult("candidate", (R("a", "ra"),))
    out = pack_context(["ra"], ["ghost"], lk(C("ra")), models=["A"], link=link, limit=5)
    assert out.reason == "missing_baseline_chunk" and out.chunk_ids == ("ghost",)


def test_deterministic_regardless_of_record_order():
    look = lk(C("ra", models=("A",)), C("rb", models=("B",)), C("fa"), C("fb", models=("B",)), C("x"))
    recs = [R("a", "ra", links=("fa",)), R("b", "rb", models=("B",), links=("fb",)),
            R("fa", "fa", "footnote"), R("fb", "fb", "footnote", models=("B",))]
    results = set()
    for p in permutations(recs):
        out = pack_context(["rb", "x", "ra"], ["rb", "x", "ra"], look, models=["A", "B"],
                           link=LinkResult("candidate", tuple(p)), limit=5)
        results.add(out.chunk_ids)
    assert results == {("rb", "fb", "x", "ra", "fa")}


def test_bad_limit_raises():
    with pytest.raises(ValueError):
        pack_context([], [], {}, models=["A"], link=None, limit=0)


def test_groups_from_link_models_intersection():
    link = LinkResult("candidate", (R("a", "ra", models=("A", "B")),))
    assert groups_from_link(link, ["A"])[0].models == ("A",)
