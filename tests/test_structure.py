from dataclasses import replace
from types import SimpleNamespace as NS

import pytest

from src.retrieval.structure import StructureRecord, resolve_links, table_signals

# Original NIGHT04 synthetic records and test oracles. Never used in retrieval.
FIXTURE = {'purpose': 'synthetic_offline_fixture_only',
 'schema_status': 'proposal_not_production',
 'records': [{'record_id': 'a',
              'parent_chunk_id': 'fixture-chunk-a',
              'document_id': 'fixture-doc',
              'content_type': 'table_row',
              'applicable_models': ['MODEL-A'],
              'item_path': ['전력', '절전'],
              'value_text': '약 3W',
              'source_pages': [10],
              'linked_record_ids': ['fn-a'],
              'scope_id': 'table-A'},
             {'record_id': 'b',
              'parent_chunk_id': 'fixture-chunk-b',
              'document_id': 'fixture-doc',
              'content_type': 'table_row',
              'applicable_models': ['MODEL-B'],
              'item_path': ['전력', '절전'],
              'value_text': '약 4W',
              'source_pages': [10],
              'linked_record_ids': ['fn-b'],
              'scope_id': 'table-A'},
             {'record_id': 'fn-a',
              'parent_chunk_id': 'fixture-chunk-fn-a',
              'document_id': 'fixture-doc',
              'content_type': 'footnote',
              'applicable_models': ['MODEL-A'],
              'item_path': ['측정 조건'],
              'value_text': '조건 A',
              'source_pages': [11],
              'linked_record_ids': [],
              'scope_id': 'table-A'},
             {'record_id': 'fn-b',
              'parent_chunk_id': 'fixture-chunk-fn-b',
              'document_id': 'fixture-doc',
              'content_type': 'footnote',
              'applicable_models': ['MODEL-B'],
              'item_path': ['측정 조건'],
              'value_text': '조건 B',
              'source_pages': [11],
              'linked_record_ids': [],
              'scope_id': 'table-A'},
             {'record_id': 'common',
              'parent_chunk_id': 'fixture-chunk-common',
              'document_id': 'fixture-doc',
              'content_type': 'table_row',
              'applicable_models': ['MODEL-A', 'MODEL-B'],
              'item_path': ['메모리'],
              'value_text': '128MB',
              'source_pages': [10],
              'linked_record_ids': [],
              'scope_id': 'table-A'},
             {'record_id': 'other-fn',
              'parent_chunk_id': 'fixture-chunk-other-fn',
              'document_id': 'fixture-doc',
              'content_type': 'footnote',
              'applicable_models': ['MODEL-A'],
              'item_path': ['측정 조건'],
              'value_text': '다른 표 조건',
              'source_pages': [12],
              'linked_record_ids': [],
              'scope_id': 'table-B'},
             {'record_id': 'fig-a',
              'parent_chunk_id': 'fixture-chunk-fig-a',
              'document_id': 'fixture-doc',
              'content_type': 'figure',
              'applicable_models': ['MODEL-A'],
              'item_path': ['크기', '높이'],
              'value_text': '** = 200mm',
              'source_pages': [20],
              'linked_record_ids': ['fig-label'],
              'scope_id': 'fig-A'},
             {'record_id': 'fig-label',
              'parent_chunk_id': 'fixture-chunk-fig-label',
              'document_id': 'fixture-doc',
              'content_type': 'figure',
              'applicable_models': ['MODEL-A'],
              'item_path': ['크기', '기호'],
              'value_text': '** = 높이',
              'source_pages': [20],
              'linked_record_ids': [],
              'scope_id': 'fig-A'},
             {'record_id': 'fig-b',
              'parent_chunk_id': 'fixture-chunk-fig-b',
              'document_id': 'fixture-doc',
              'content_type': 'figure',
              'applicable_models': ['MODEL-B'],
              'item_path': ['크기', '높이'],
              'value_text': '** = 300mm',
              'source_pages': [21],
              'linked_record_ids': [],
              'scope_id': 'fig-B'},
             {'record_id': 'dangling',
              'parent_chunk_id': 'fixture-chunk-dangling',
              'document_id': 'fixture-doc',
              'content_type': 'table_row',
              'applicable_models': ['MODEL-A'],
              'item_path': ['용량'],
              'value_text': '100매',
              'source_pages': [30],
              'linked_record_ids': ['missing'],
              'scope_id': 'table-A'},
             {'record_id': 'cycle-a',
              'parent_chunk_id': 'fixture-chunk-cycle-a',
              'document_id': 'fixture-doc',
              'content_type': 'table_row',
              'applicable_models': ['MODEL-A'],
              'item_path': ['설정'],
              'value_text': '단계 A',
              'source_pages': [31],
              'linked_record_ids': ['cycle-b'],
              'scope_id': 'table-A'},
             {'record_id': 'cycle-b',
              'parent_chunk_id': 'fixture-chunk-cycle-b',
              'document_id': 'fixture-doc',
              'content_type': 'table_row',
              'applicable_models': ['MODEL-A'],
              'item_path': ['설정'],
              'value_text': '단계 B',
              'source_pages': [31],
              'linked_record_ids': ['cycle-a'],
              'scope_id': 'table-A'},
             {'record_id': 'cross',
              'parent_chunk_id': 'fixture-chunk-cross',
              'document_id': 'fixture-doc',
              'content_type': 'table_row',
              'applicable_models': ['MODEL-A'],
              'item_path': ['전력'],
              'value_text': '5W',
              'source_pages': [40],
              'linked_record_ids': ['foreign'],
              'scope_id': 'table-A'},
             {'record_id': 'foreign',
              'parent_chunk_id': 'fixture-chunk-foreign',
              'document_id': 'fixture-other',
              'content_type': 'footnote',
              'applicable_models': ['MODEL-A'],
              'item_path': ['조건'],
              'value_text': '외부 문서 조건',
              'source_pages': [40],
              'linked_record_ids': [],
              'scope_id': 'table-A'}],
 'cases': [{'id': 'S01',
            'query': '모델 A 절전 전력 및 조건',
            'seed_record_ids': ['a', 'b'],
            'expected_include': ['a', 'fn-a'],
            'expected_exclude': ['b', 'fn-b'],
            'expected_state': 'candidate'},
           {'id': 'S02',
            'query': '모델 A/B 공통 메모리',
            'seed_record_ids': ['common'],
            'expected_include': ['common'],
            'expected_exclude': [],
            'expected_state': 'candidate'},
           {'id': 'S03',
            'query': '모델 A 절전 전력 조건',
            'seed_record_ids': ['a', 'other-fn'],
            'expected_include': ['a', 'fn-a'],
            'expected_exclude': ['other-fn'],
            'expected_state': 'candidate'},
           {'id': 'S04',
            'query': '모델 A 높이',
            'seed_record_ids': ['fig-a', 'fig-b'],
            'expected_include': ['fig-a', 'fig-label'],
            'expected_exclude': ['fig-b'],
            'expected_state': 'candidate'},
           {'id': 'S05',
            'query': '모델 A 용량 및 조건',
            'seed_record_ids': ['dangling'],
            'expected_include': [],
            'expected_exclude': [],
            'expected_state': 'fallback'},
           {'id': 'S06',
            'query': '순환 참조',
            'seed_record_ids': ['cycle-a'],
            'expected_include': [],
            'expected_exclude': [],
            'expected_state': 'fallback_or_bounded'},
           {'id': 'S07',
            'query': '문서가 다른 각주',
            'seed_record_ids': ['cross'],
            'expected_include': [],
            'expected_exclude': ['foreign'],
            'expected_state': 'fallback'},
           {'id': 'S08',
            'query': '레코드 없음',
            'seed_record_ids': [],
            'expected_include': [],
            'expected_exclude': [],
            'expected_state': 'fallback'},
           {'id': 'S09',
            'query': '모델 B 절전 전력',
            'seed_record_ids': ['a'],
            'expected_include': [],
            'expected_exclude': ['a', 'fn-a'],
            'expected_state': 'no_signal_or_unknown'},
           {'id': 'S10',
            'query': '실제 페이지 유지',
            'seed_record_ids': ['a'],
            'expected_include': ['a', 'fn-a'],
            'expected_exclude': [],
            'expected_state': 'candidate'}]}


PARAMS = {
    "S01": (["MODEL-A"], ["전력", "절전"]),
    "S02": (["MODEL-A", "MODEL-B"], ["메모리"]),
    "S03": (["MODEL-A"], ["전력", "절전"]),
    "S04": (["MODEL-A"], ["크기", "높이"]),
    "S05": (["MODEL-A"], ["용량"]),
    "S06": (["MODEL-A"], ["설정"]),
    "S07": (["MODEL-A"], ["전력"]),
    "S08": (["MODEL-A"], ["전력"]),
    "S09": (["MODEL-B"], ["전력", "절전"]),
    "S10": (["MODEL-A"], ["전력", "절전"]),
}


def records():
    # Synthetic relation verification is explicit in tests only.
    return tuple(StructureRecord(
        record_id=r["record_id"], parent_chunk_id=r["parent_chunk_id"],
        document_id=r["document_id"], content_type=r["content_type"],
        applicable_models=tuple(r["applicable_models"]), item_path=tuple(r["item_path"]),
        source_pages=tuple(r["source_pages"]), scope_id=r["scope_id"],
        linked_record_ids=tuple(r["linked_record_ids"]), verified=True,
    ) for r in FIXTURE["records"])


@pytest.mark.parametrize("case", FIXTURE["cases"], ids=lambda c: c["id"])
def test_night04(case):
    models, terms = PARAMS[case["id"]]
    out = resolve_links(records(), case["seed_record_ids"], models=models, item_terms=terms)
    state = {"fallback_or_bounded": "fallback", "no_signal_or_unknown": "unknown"}.get(
        case["expected_state"], case["expected_state"])
    assert out.state == state
    ids = {r.record_id for r in out.records}
    assert ids == set(case["expected_include"])
    assert ids.isdisjoint(case["expected_exclude"])
    if case["id"] == "S10":
        assert [r.source_pages for r in out.records] == [(10,), (11,)]
        assert out.chunk_ids == ("fixture-chunk-a", "fixture-chunk-fn-a")


@pytest.mark.parametrize("field,value", [
    ("verified", False), ("scope_id", "wrong"), ("applicable_models", ("MODEL-B",)),
    ("source_pages", (0,)), ("linked_record_ids", ("a",)),
])
def test_bad_link_falls_back(field, value):
    rs = tuple(replace(r, **{field: value}) if r.record_id == "fn-a" else r for r in records())
    out = resolve_links(rs, ["a"], models=["MODEL-A"], item_terms=["전력"])
    assert out.state == "fallback" and not out.records


def test_duplicate_id_and_missing_model():
    rs = records()
    assert resolve_links(rs + (rs[0],), ["a"], models=["MODEL-A"], item_terms=["전력"]).state == "fallback"
    assert resolve_links(rs, ["a"], models=["MODEL-A", "MODEL-B"], item_terms=["전력"]).state == "fallback"


def query(model="DCP-T830DW", clause="DCP-T830DW 절전 소비 전력", fallback=False):
    req = NS(requirement_id="R1", model=model, scope_kind="model_specific", item="소비 전력",
             expected_evidence_type=("spec_table",), clause=clause)
    return NS(fallback_required=fallback, requested_models=(model,), requirements=(req,))


def chunk(cid, models, text, kind="table_row", page=10):
    return NS(chunk_id=cid, document_id="synthetic", chunk_type=kind, applicable_models=models,
              text=text, pdf_page=page, pdf_page_end=None)


def test_table_model_item_qualifier_and_source():
    rows = [
        chunk("wrong-model", ["DCP-T730DW"], "소비 전력: 절전 0.6W"),
        chunk("shared", ["DCP-T830DW", "DCP-T835DW"], "소비 전력: 절전 0.8W"),
        chunk("wrong-mode", ["DCP-T830DW"], "소비 전력: 복사 16W"),
        chunk("wrong-label", ["DCP-T830DW"], "설명: 절전 소비 전력"),
        chunk("note", ["DCP-T830DW"], "소비 전력: 절전 조건", kind="text"),
    ]
    signals = table_signals(query(), rows)
    assert [s.chunk_id for s in signals] == ["shared"]
    assert signals[0].matched_qualifiers == ("절전",)
    assert signals[0].pages == (10,)
    assert not table_signals(query(fallback=True), rows)


def test_table_ambiguous_rows_not_arbitrarily_selected():
    rows = [chunk("a", ["DCP-T830DW"], "소비 전력: 절전 0.8W"),
            chunk("b", ["DCP-T830DW"], "소비 전력: 절전 0.9W")]
    assert len(table_signals(query(), rows)) == 2


@pytest.mark.parametrize("term", ["최대", "최소", "A4", "Letter"])
def test_qualifier_required(term):
    rows = [chunk("without", ["DCP-T830DW"], "소비 전력: 절전 0.8W"),
            chunk("with", ["DCP-T830DW"], f"소비 전력: 절전 {term} 0.8W")]
    assert [s.chunk_id for s in table_signals(query(clause=f"절전 소비 전력 {term}"), rows)] == ["with"]


def test_real_b03_contract():
    from src.retrieval.query_understanding import analyze

    analysis = analyze("DCP-T830DW 절전 모드 소비 전력은 얼마인가요?")
    rows = [chunk("target", ["DCP-T830DW", "DCP-T835DW"], "소비 전력: 절전 약 0.8W")]
    assert [s.chunk_id for s in table_signals(analysis, rows)] == ["target"]


def shared_row(fn_b_models=("MODEL-B",), **row):
    base = {'parent_chunk_id': "c-row", 'document_id': "d", 'content_type': "table_row",
                'applicable_models': ("MODEL-A", "MODEL-B"), 'item_path': ("전력",), 'source_pages': (10,),
                'scope_id': "s", 'verified': True}
    fn = {'document_id': "d", 'content_type': "footnote", 'item_path': ("조건",), 'source_pages': (11,),
              'scope_id': "s", 'verified': True}
    return (StructureRecord("row", linked_record_ids=("fnA", "fnB"), **{**base, **row}),
            StructureRecord("fnA", "c-fnA", applicable_models=("MODEL-A",), **fn),
            StructureRecord("fnB", "c-fnB", applicable_models=fn_b_models, **fn))


@pytest.mark.parametrize("models,expected", [
    (["MODEL-A"], {"row", "fnA"}), (["MODEL-B"], {"row", "fnB"}),
    (["MODEL-A", "MODEL-B"], {"row", "fnA", "fnB"}),
])
def test_shared_row_keeps_only_requested_model_footnotes(models, expected):
    out = resolve_links(shared_row(), ["row"], models=models, item_terms=["전력"])
    assert out.state == "candidate"
    assert {r.record_id for r in out.records} == expected
    assert {r.record_id: r.source_pages for r in out.records}["row"] == (10,)


def test_shared_row_common_footnote_applies_to_both():
    out = resolve_links(shared_row(fn_b_models=("MODEL-A", "MODEL-B")), ["row"],
                        models=["MODEL-A"], item_terms=["전력"])
    assert {r.record_id for r in out.records} == {"row", "fnA", "fnB"}


@pytest.mark.parametrize("change", [
    {"fn_b_models": ("MODEL-C",)},             # footnote outside the row's models
    {"fn_b_models": ("MODEL-B", "MODEL-C")},
])
def test_shared_row_out_of_range_footnote_still_falls_back(change):
    out = resolve_links(shared_row(**change), ["row"], models=["MODEL-A"], item_terms=["전력"])
    assert out.state == "fallback" and out.reason == "invalid_or_nested_link"


@pytest.mark.parametrize("field,value", [
    ("verified", False), ("scope_id", "x"), ("document_id", "x"), ("content_type", "figure"),
    ("linked_record_ids", ("row",)), ("source_pages", (0,)),
])
def test_shared_row_irrelevant_but_invalid_footnote_falls_back(field, value):
    rs = tuple(replace(r, **{field: value}) if r.record_id == "fnB" else r for r in shared_row())
    out = resolve_links(rs, ["row"], models=["MODEL-A"], item_terms=["전력"])
    assert out.state == "fallback" and not out.records


def seeds(n):
    return tuple(StructureRecord(f"r{i}", f"c{i}", "d", "table_row", ("MODEL-A",), ("전력",), (10,), "s",
                                 verified=True) for i in range(n))


def test_unlinked_seeds_are_bounded_by_max_records():
    rs = seeds(100)
    out = resolve_links(rs, [r.record_id for r in rs], models=["MODEL-A"], item_terms=["전력"], max_links=1)
    assert out.state == "fallback" and out.reason == "record_budget" and not out.records


@pytest.mark.parametrize("n,state", [(19, "candidate"), (20, "candidate"), (21, "fallback")])
def test_record_budget_boundary(n, state):
    rs = seeds(n)
    out = resolve_links(rs, [r.record_id for r in rs], models=["MODEL-A"], item_terms=["전력"])
    assert out.state == state
    assert len(out.records) == (n if state == "candidate" else 0)


def test_record_budget_counts_links_and_ignores_duplicate_seeds():
    rs = shared_row()
    ok = resolve_links(rs, ["row", "row"], models=["MODEL-A", "MODEL-B"], item_terms=["전력"], max_records=3)
    assert ok.state == "candidate" and len(ok.records) == 3
    over = resolve_links(rs, ["row"], models=["MODEL-A", "MODEL-B"], item_terms=["전력"], max_records=2)
    assert over.state == "fallback" and over.reason == "record_budget"
    assert resolve_links(rs + (rs[1],), ["row"], models=["MODEL-A"], item_terms=["전력"]).reason == "duplicate_record_id"


@pytest.mark.parametrize("budget", [0, -1, 1.5, "20", None, True])
def test_bad_record_budget_type_falls_back(budget):
    out = resolve_links(seeds(1), ["r0"], models=["MODEL-A"], item_terms=["전력"], max_records=budget)
    assert out.state == "fallback" and out.reason == "unclear_request_or_budget"


def test_link_budget_meaning_unchanged():
    out = resolve_links(shared_row(), ["row"], models=["MODEL-A"], item_terms=["전력"], max_links=1)
    assert out.state == "fallback" and out.reason == "link_budget"
