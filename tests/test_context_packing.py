"""B10 Context Packing — synthetic fixtures only (no PDF text, no official questions)."""
from itertools import permutations
from types import SimpleNamespace as NS

import pytest

from src.retrieval.context_packing import PackRequirement, groups_from_link, pack_context
from src.retrieval.structure import LinkResult, StructureRecord, resolve_links


def C(cid, text=None, models=("A",), doc="doc", page=1, end=None):
    return NS(chunk_id=cid, text=text or f"text {cid}", applicable_models=list(models),
              document_id=doc, pdf_page=page, pdf_page_end=end)


def R(rid, chunk, ctype="table_row", models=("A",), links=(), path=("전력",), scope="t1",
      doc="doc", pages=(1,), verified=True):
    return StructureRecord(rid, chunk, doc, ctype, tuple(models), tuple(path), tuple(pages),
                           scope, tuple(links), verified)


def REQ(*models, item="전력", conditions=()):
    return tuple(PackRequirement(m, item, conditions) for m in models)


def lk(*chunks):
    return {c.chunk_id: c for c in chunks}


def test_single_model_row_with_footnote_kept_together():
    look = lk(C("row"), C("x1"), C("x2"), C("x3"), C("x4"), C("fn"))
    link = resolve_links([R("r", "row", links=("f",)), R("f", "fn", "footnote")], ["r"],
                         models=["A"], item_terms=["전력"])
    out = pack_context(["x1", "row", "x2", "x3", "x4", "fn"], ["x1", "row", "x2", "x3", "x4"],
                       look, requirements=REQ("A"), link=link, limit=5)
    assert out.state == "packed"
    assert out.chunk_ids == ("x1", "row", "fn", "x2", "x3")  # x4 (lowest baseline) dropped
    assert set(out.protected_ids) == {"row", "fn"}


def test_two_models_each_footnote():
    look = lk(C("ra", models=("A",)), C("rb", models=("B",)), C("fa", models=("A",)),
              C("fb", models=("B",)), C("x"))
    recs = [R("a", "ra", links=("fa",)), R("b", "rb", models=("B",), links=("fb",)),
            R("fa", "fa", "footnote"), R("fb", "fb", "footnote", models=("B",))]
    link = resolve_links(recs, ["a", "b"], models=["A", "B"], item_terms=["전력"])
    out = pack_context(["ra", "x", "rb"], ["ra", "x", "rb"], look, requirements=REQ("A", "B"),
                       link=link, limit=5)
    assert out.chunk_ids == ("ra", "fa", "x", "rb", "fb")


def test_no_relation_keeps_baseline():
    look = lk(C("a"), C("b"))
    for link in (None, LinkResult("fallback", reason="x"), LinkResult("unknown")):
        out = pack_context(["a", "b"], ["a", "b"], look, requirements=REQ("A"), link=link, limit=5)
        assert (out.state, out.chunk_ids) == ("fallback", ("a", "b"))


def test_missing_model_coverage_is_not_success():
    look = lk(C("ra"), C("fa"), C("x"))
    link = LinkResult("candidate", (R("a", "ra", links=("fa",)), R("fa", "fa", "footnote")))
    out = pack_context(["ra"], ["x"], look, requirements=REQ("A", "B"), link=link, limit=5)
    assert out.state == "fallback" and out.unmet == ("model:B|item:전력",)
    assert out.chunk_ids == ("x",)


def test_condition_footnote_chunk_missing_falls_back():
    look = lk(C("ra"), C("x"))  # footnote chunk not available
    link = LinkResult("candidate", (R("a", "ra", links=("fa",)), R("fa", "fn-missing", "footnote")))
    out = pack_context(["ra"], ["x"], look, requirements=REQ("A"), link=link, limit=5)
    assert (out.state, out.reason) == ("fallback", "missing_group_chunk")


def test_required_over_budget_falls_back_not_truncated():
    look = lk(C("ra"), C("fa"), C("x"))
    link = LinkResult("candidate", (R("a", "ra", links=("fa",)), R("fa", "fa", "footnote")))
    out = pack_context(["ra"], ["x"], look, requirements=REQ("A"), link=link, limit=1)
    assert (out.state, out.reason, out.chunk_ids) == ("fallback", "required_over_budget", ("x",))


def test_same_text_different_models_both_kept():
    look = lk(C("ra", "same", models=("A",)), C("rb", "same", models=("B",)))
    link = LinkResult("candidate", (R("a", "ra"), R("b", "rb", models=("B",))))
    out = pack_context(["ra", "rb"], ["ra", "rb"], look, requirements=REQ("A", "B"), link=link, limit=5)
    assert out.chunk_ids == ("ra", "rb")


def test_exact_duplicate_fill_removed_but_protected_kept():
    look = lk(C("ra", "v"), C("dup", "v"), C("x"))
    link = LinkResult("candidate", (R("a", "ra"),))
    out = pack_context(["ra", "dup", "x"], ["ra", "dup", "x"], look, requirements=REQ("A"), link=link, limit=5)
    assert out.chunk_ids == ("ra", "x")


def test_same_text_different_page_not_deduplicated():
    look = lk(C("ra", "v", page=3), C("p9", "v", page=9))
    link = LinkResult("candidate", (R("a", "ra"),))
    out = pack_context(["ra", "p9"], ["ra", "p9"], look, requirements=REQ("A"), link=link, limit=5)
    assert out.chunk_ids == ("ra", "p9")


def test_figure_description_link():
    look = lk(C("fig"), C("cap"), C("x"))
    recs = [R("g", "fig", "figure", links=("c",)), R("c", "cap", "figure")]
    link = resolve_links(recs, ["g"], models=["A"], item_terms=["전력"])
    out = pack_context(["x", "fig"], ["x", "fig"], look, requirements=REQ("A"), link=link, limit=3)
    assert out.chunk_ids == ("x", "fig", "cap")


def test_structure_disabled_is_baseline_identity():
    look = lk(C("a"), C("b"), C("c"))
    out = pack_context(["c", "a", "b"], ["a", "b"], look, requirements=REQ("A"), link=None, limit=1)
    assert out.chunk_ids == ("a", "b") and out.context_chars == out.baseline_chars


def test_pages_preserved_per_chunk():
    look = lk(C("ra", page=10, end=11), C("fa", doc="doc", page=12))
    # Record pages must lie inside their chunk's page range (structure/chunk consistency).
    link = LinkResult("candidate", (R("a", "ra", links=("fa",), pages=(10, 11)),
                                    R("fa", "fa", "footnote", pages=(12,))))
    out = pack_context(["ra"], [], look, requirements=REQ("A"), link=link, limit=5)
    assert [(s.chunk_id, s.pdf_page, s.pdf_page_end) for s in out.sources] == [
        ("ra", 10, 11), ("fa", 12, None)]


def test_cycle_duplicate_and_invalid_relations_fall_back_in_b08():
    look = lk(C("ra"), C("fa"), C("x"))
    cyc = [R("a", "ra", links=("f",)), R("f", "fa", "footnote", links=("a",))]
    dup = [R("a", "ra"), R("a", "ra")]
    wrong = [R("a", "ra", links=("f",)), R("f", "fa", "footnote", scope="other")]
    for recs in (cyc, dup, wrong):
        link = resolve_links(recs, ["a"], models=["A"], item_terms=["전력"])
        out = pack_context(["ra", "x"], ["x"], look, requirements=REQ("A"), link=link, limit=5)
        assert out.state == "fallback" and out.chunk_ids == ("x",)


def test_duplicate_member_listed_once():
    look = lk(C("ra"), C("fa"))
    link = LinkResult("candidate", (R("a", "ra", links=("f", "f")), R("f", "fa", "footnote")))
    out = pack_context(["ra"], [], look, requirements=REQ("A"), link=link, limit=5)
    assert out.chunk_ids == ("ra", "fa")


def test_general_question_unchanged():
    look = lk(*(C(str(i)) for i in range(5)))
    ids = [str(i) for i in range(5)]
    out = pack_context(ids, ids, look, requirements=REQ(), link=None, limit=5)
    assert out.chunk_ids == tuple(ids) and out.state == "fallback"


def test_missing_baseline_chunk_falls_back():
    link = LinkResult("candidate", (R("a", "ra"),))
    out = pack_context(["ra"], ["ghost"], lk(C("ra")), requirements=REQ("A"), link=link, limit=5)
    assert out.reason == "missing_baseline_chunk" and out.chunk_ids == ("ghost",)


def test_deterministic_regardless_of_record_order():
    look = lk(C("ra", models=("A",)), C("rb", models=("B",)), C("fa"), C("fb", models=("B",)), C("x"))
    recs = [R("a", "ra", links=("fa",)), R("b", "rb", models=("B",), links=("fb",)),
            R("fa", "fa", "footnote"), R("fb", "fb", "footnote", models=("B",))]
    results = set()
    for p in permutations(recs):
        out = pack_context(["rb", "x", "ra"], ["rb", "x", "ra"], look, requirements=REQ("A", "B"),
                           link=LinkResult("candidate", tuple(p)), limit=5)
        results.add(out.chunk_ids)
    assert results == {("rb", "fb", "x", "ra", "fa")}


def test_bad_limit_raises():
    with pytest.raises(ValueError):
        pack_context([], [], {}, requirements=REQ("A"), link=None, limit=0)


def test_groups_from_link_models_intersection():
    link = LinkResult("candidate", (R("a", "ra", models=("A", "B")),))
    assert groups_from_link(link, ["A"])[0].models == ("A",)


# ---- review counterexamples (#68 독립 검토) ----

def test_shared_parent_records_keep_union_of_links():
    look = lk(C("row", models=("A", "B")), C("fa"), C("fb", models=("B",)))
    recs = (R("ra", "row", models=("A",), links=("fa",)), R("rb", "row", models=("B",), links=("fb",)),
            R("fa", "fa", "footnote"), R("fb", "fb", "footnote", models=("B",)))
    out = pack_context(["row"], [], look, requirements=REQ("A", "B"),
                       link=LinkResult("candidate", recs), limit=5)
    assert out.state == "packed" and set(out.chunk_ids) == {"row", "fa", "fb"}
    groups = groups_from_link(LinkResult("candidate", recs), ["A", "B"])
    assert len(groups) == 1 and groups[0].member_chunk_ids == ("row", "fa", "fb")


def test_shared_parent_order_independent_of_record_and_seed_order():
    look = lk(C("row", models=("A", "B")), C("fa"), C("fb", models=("B",)), C("x"))
    recs = [R("ra", "row", models=("A",), links=("fa",)), R("rb", "row", models=("B",), links=("fb",)),
            R("fa", "fa", "footnote"), R("fb", "fb", "footnote", models=("B",))]
    seen = set()
    for p in permutations(recs):
        link = resolve_links(p, [r.record_id for r in p if r.content_type == "table_row"],
                             models=["A", "B"], item_terms=["전력"])
        seen.add(pack_context(["x", "row", "fb", "fa"], ["x", "row"], look,
                              requirements=REQ("A", "B"), link=link, limit=5).chunk_ids)
    assert seen == {("x", "row", "fb", "fa")}


def test_inner_whitespace_difference_is_not_duplicate():
    look = lk(C("ra", "약 1 0W"), C("other", "약 10W"), C("ws", "약 1 0W\r\n"))
    link = LinkResult("candidate", (R("a", "ra"),))
    out = pack_context(["ra", "other", "ws"], ["ra", "other", "ws"], look,
                       requirements=REQ("A"), link=link, limit=5)
    assert out.chunk_ids == ("ra", "other")  # "ws" differs only by line ending -> duplicate


def test_model_covered_but_other_item_unmet_falls_back():
    look = lk(C("ra"), C("x"))
    link = LinkResult("candidate", (R("a", "ra", path=("전력",)),))
    reqs = REQ("A", item="전력") + REQ("A", item="무게")
    out = pack_context(["ra", "x"], ["x"], look, requirements=reqs, link=link, limit=1)
    assert out.state == "fallback" and out.unmet == ("model:A|item:무게",)
    assert out.chunk_ids == ("x",)  # baseline item evidence not pushed out


def test_condition_requirement_falls_back_until_contract_exists():
    look = lk(C("ra"), C("x"))
    link = LinkResult("candidate", (R("a", "ra"),))
    out = pack_context(["ra"], ["x"], look, requirements=REQ("A", conditions=("저소음 모드",)),
                       link=link, limit=5)
    assert out.reason == "unmet_requirements" and "condition_unverified" in out.unmet[0]


def test_unspecified_or_missing_requirements_fall_back():
    look = lk(C("ra"), C("x"))
    link = LinkResult("candidate", (R("a", "ra"),))
    assert pack_context(["ra"], ["x"], look, requirements=(), link=link, limit=5).reason == \
        "no_requirement_contract"
    out = pack_context(["ra"], ["x"], look, requirements=(PackRequirement("A", None),),
                       link=link, limit=5)
    assert out.state == "fallback" and out.unmet[0].endswith("unspecified")


def test_protected_ids_always_in_output():
    look = lk(*(C(c) for c in ("ra", "fa", "rb", "fb", "x1", "x2", "x3")))
    recs = (R("a", "ra", links=("f",), path=("전력",)), R("f", "fa", "footnote"),
            R("b", "rb", links=("g",), path=("무게",)), R("g", "fb", "footnote"))
    reqs = REQ("A", item="전력") + REQ("A", item="무게")
    for limit in (4, 5, 6):
        out = pack_context(["x1", "rb", "x2", "ra", "x3"], ["x1", "x2", "x3"], look,
                           requirements=reqs, link=LinkResult("candidate", recs), limit=limit)
        assert out.state == "packed" and set(out.protected_ids) <= set(out.chunk_ids)
        assert len(out.chunk_ids) <= limit


# ---- P1: shared parent must not create cross (model, item) combinations ----

def _shared_parent_link(item_a="전력", item_b="무게"):
    recs = [R("ra", "row", models=("A",), path=("사양", item_a)),
            R("rb", "row", models=("B",), path=("사양", item_b))]
    return resolve_links(recs, ["ra", "rb"], models=["A", "B"], item_terms=["사양"])


def test_shared_parent_cross_model_item_combination_is_unmet():
    link = _shared_parent_link()
    assert link.state == "candidate"  # real B08 output
    look = lk(C("row", models=("A", "B")), C("x"))
    reqs = REQ("A", item="무게") + REQ("B", item="무게")
    out = pack_context(["row", "x"], ["x"], look, requirements=reqs, link=link, limit=5)
    assert out.state == "fallback" and out.unmet == ("model:A|item:무게",)
    assert out.chunk_ids == ("x",)
    g = groups_from_link(link, ["A", "B"])[0]
    assert ("A", "무게") not in g.pairs and ("A", "전력") in g.pairs and ("B", "무게") in g.pairs


def test_shared_parent_valid_combinations_are_packed():
    link = _shared_parent_link()
    look = lk(C("row", models=("A", "B")), C("x"))
    reqs = REQ("A", item="전력") + REQ("B", item="무게")
    out = pack_context(["x", "row"], ["x"], look, requirements=reqs, link=link, limit=5)
    assert out.state == "packed" and out.chunk_ids == ("x", "row")


def test_needed_selection_uses_pairs_not_union():
    # Group 2's root covers (B, 무게) only; asking (A, 무게) must not mark it needed.
    recs = (R("ra", "r1", models=("A",), path=("무게",)),
            R("rb", "r2", models=("A", "B"), path=("전력",)),
            R("rc", "r2", models=("B",), path=("무게",), links=("f",)),
            R("f", "fn", "footnote", models=("B",)))
    look = lk(C("r1"), C("r2", models=("A", "B")), C("fn", models=("B",)), C("x"))
    out = pack_context(["r1", "x", "r2"], ["x"], look, requirements=REQ("A", item="무게"),
                       link=LinkResult("candidate", recs), limit=5)
    assert out.state == "packed" and out.protected_ids == ("r1",)
    assert out.chunk_ids == ("r1", "x")


# ---- P1 (#68 re-review): unrequested model's links must not be protected ----

def _shared_row_ab(link_via_resolve=False):
    look = lk(C("row", models=("A", "B")), C("fa", models=("A",)), C("fb", models=("B",)))
    recs = (R("ra", "row", models=("A",), links=("fa",)), R("rb", "row", models=("B",), links=("fb",)),
            R("fa", "fa", "footnote", models=("A",)), R("fb", "fb", "footnote", models=("B",)))
    if link_via_resolve:  # B08 resolved for A and B, but the question asks A only
        link = resolve_links(recs, ["ra", "rb"], models=["A", "B"], item_terms=["전력"])
        assert link.state == "candidate"
    else:
        link = LinkResult("candidate", recs)
    return look, link


@pytest.mark.parametrize("via_resolve", [False, True])
def test_unrequested_model_footnote_not_protected_limit3(via_resolve):
    look, link = _shared_row_ab(via_resolve)
    out = pack_context(["row", "fa", "fb"], [], look, requirements=REQ("A"), link=link, limit=3)
    assert out.state == "packed"
    assert set(out.protected_ids) == {"row", "fa"} and "fb" not in out.chunk_ids
    assert out.chunk_ids == ("row", "fa")


@pytest.mark.parametrize("via_resolve", [False, True])
def test_unrequested_model_footnote_does_not_force_over_budget_limit2(via_resolve):
    look, link = _shared_row_ab(via_resolve)
    out = pack_context(["row", "fa", "fb"], [], look, requirements=REQ("A"), link=link, limit=2)
    assert (out.state, out.reason, out.chunk_ids) == ("packed", "required_groups_protected", ("row", "fa"))


def test_single_ab_record_links_only_requested_model_footnote():
    look = lk(C("row", models=("A", "B")), C("fa", models=("A",)), C("fb", models=("B",)))
    recs = (R("r", "row", models=("A", "B"), links=("fa", "fb")),
            R("fa", "fa", "footnote", models=("A",)), R("fb", "fb", "footnote", models=("B",)))
    out = pack_context(["row"], [], look, requirements=REQ("A"),
                       link=LinkResult("candidate", recs), limit=2)
    assert out.state == "packed" and out.chunk_ids == ("row", "fa")


def test_unrequested_item_footnote_of_requested_model_not_protected():
    # (B, 무게) is not asked; its footnote must not ride along with (A, 전력) + (B, 전력).
    look = lk(C("row", models=("A", "B")), C("fa"), C("fb", models=("B",)), C("fw", models=("B",)))
    recs = (R("ra", "row", models=("A",), links=("fa",)), R("rb", "row", models=("B",), links=("fb",)),
            R("rw", "row", models=("B",), path=("무게",), links=("fw",)),
            R("fa", "fa", "footnote"), R("fb", "fb", "footnote", models=("B",)),
            R("fw", "fw", "footnote", models=("B",)))
    out = pack_context(["row"], [], look, requirements=REQ("A", "B"),
                       link=LinkResult("candidate", recs), limit=3)
    assert out.state == "packed" and set(out.chunk_ids) == {"row", "fa", "fb"}


# ---- P1 (#68 re-review): structure record must agree with the actual chunk ----

def _one_row(chunk, rec_kw=None, fn_chunk=None, fn_kw=None):
    links = ("f",) if fn_chunk is not None else ()
    recs = [R("a", "ra", links=links, **(rec_kw or {}))]
    look = [chunk, C("x")]
    if fn_chunk is not None:
        recs.append(R("f", "fa", "footnote", **(fn_kw or {})))
        look.append(fn_chunk)
    return lk(*look), LinkResult("candidate", tuple(recs))


@pytest.mark.parametrize("chunk,rec_kw,field", [
    (C("ra", models=("B",)), {"models": ("A",)}, "applicable_models"),
    (C("ra", doc="other"), {}, "document_id"),
    (C("ra", page=3), {"pages": (5,)}, "pdf_page"),
    (C("ra", page=3, end=4), {"pages": (4, 5)}, "pdf_page"),
])
def test_root_record_chunk_mismatch_falls_back(chunk, rec_kw, field):
    look, link = _one_row(chunk, rec_kw)
    out = pack_context(["ra", "x"], ["x"], look, requirements=REQ("A"), link=link, limit=5)
    assert (out.state, out.reason, out.chunk_ids) == ("fallback", "structure_chunk_mismatch", ("x",))
    assert out.mismatches == (f"record:a|chunk:ra|{field}",)


def test_footnote_record_chunk_mismatch_falls_back():
    look, link = _one_row(C("ra"), fn_chunk=C("fa", models=("B",)))
    out = pack_context(["ra", "x"], ["x"], look, requirements=REQ("A"), link=link, limit=5)
    assert out.reason == "structure_chunk_mismatch"
    assert out.mismatches == ("record:f|chunk:fa|applicable_models",)


def test_chunk_id_attribute_mismatch_falls_back():
    look = {"ra": C("other"), "x": C("x")}
    out = pack_context(["ra"], ["x"], look, requirements=REQ("A"),
                       link=LinkResult("candidate", (R("a", "ra"),)), limit=5)
    assert out.reason == "structure_chunk_mismatch" and out.mismatches == ("record:a|chunk:ra|chunk_id",)


def test_consistent_records_are_not_overblocked():
    # Shared A/B chunk, multi-page range, record on the second page, footnote on its own page.
    look, link = _one_row(C("ra", models=("A", "B"), page=10, end=11), {"pages": (11,)},
                          fn_chunk=C("fa", models=("A", "B"), page=12), fn_kw={"pages": (12,)})
    out = pack_context(["ra", "x"], ["x"], look, requirements=REQ("A"), link=link, limit=5)
    assert out.state == "packed" and out.mismatches == ()
    assert out.chunk_ids == ("ra", "fa", "x")


def test_unused_record_mismatch_does_not_block():
    # B's record on the shared row is wrong, but only A is asked -> not evidence, not checked.
    look = lk(C("row", models=("A", "B")), C("fa"), C("fb", models=("B",), doc="other"))
    recs = (R("ra", "row", models=("A",), links=("fa",)), R("rb", "row", models=("B",), links=("fb",)),
            R("fa", "fa", "footnote"), R("fb", "fb", "footnote", models=("B",)))
    out = pack_context(["row"], [], look, requirements=REQ("A"),
                       link=LinkResult("candidate", recs), limit=2)
    assert out.state == "packed" and out.chunk_ids == ("row", "fa")
