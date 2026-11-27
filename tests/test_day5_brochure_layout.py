"""Synthetic geometry tests; no manufacturer text or evaluation answers."""
import pytest
from src.data.day5_brochure_layout import restore_table

TARGET = ['DCP-T111DW', 'MFC-T222DW']
EXCLUDED = ['MFC-T333DW']


def grid():
    return [['', TARGET[0], TARGET[1]+'/'+EXCLUDED[0]],
            ['Category', None, None], ['Shared', 'maximum 123 units', None],
            ['Separate', '-', 'supported']], [
                [(0,0,10,10),(10,0,20,10),(20,0,30,10)],
                [(0,10,30,20),None,None],
                [(0,20,10,30),(10,20,30,30),None],
                [(0,30,10,40),(10,30,20,40),(20,30,30,40)]]


def run(rows, boxes):
    return restore_table(rows, boxes,target_models=TARGET,excluded_models=EXCLUDED)


def test_geometry_merge_and_shared_model_header():
    result = run(*grid())
    assert result['state'] == 'layout_candidate'
    section, shared, separate = result['rows']
    assert section['state'] == 'section' and shared['section'] == 'Category'
    assert shared['cells'][0]['target_models'] == TARGET
    assert shared['cells'][0]['excluded_models'] == EXCLUDED
    assert shared['cells'][0]['text'] == 'maximum 123 units'
    assert separate['cells'][0]['text'] == '-'
    assert separate['cells'][1]['target_models'] == [TARGET[1]]
    assert not any(c['verified'] for r in result['rows'] for c in r['cells'])


@pytest.mark.parametrize('fault', ['partial', 'overlap', 'vertical', 'missing', 'misaligned', 'extra_text'])
def test_ambiguous_row_keeps_raw_only(fault):
    rows, boxes = grid()
    if fault == 'partial': boxes[2][1] = (10,20,25,30)
    elif fault == 'overlap': boxes[2][2] = (20,20,30,30)
    elif fault == 'vertical': boxes[2][1] = (10,20,30,40)
    elif fault == 'missing': boxes[2][1] = None
    elif fault == 'misaligned': boxes[2][1] = (11,20,30,30)
    else: rows[2][2] = 'unexpected value'
    r = run(rows,boxes)
    assert r['state'] == 'unresolved'
    assert r['rows'][1]['state'] == 'unresolved' and not r['rows'][1]['cells']
    assert r['raw_rows'][2]['text'] == rows[2]


@pytest.mark.parametrize('fault', ['unknown', 'duplicate', 'header_gap', 'missing_header'])
def test_untrusted_header(fault):
    rows, boxes = grid()
    if fault == 'unknown': rows[0][2] = 'MFC-T999DW'
    elif fault == 'duplicate': rows[0][2] = TARGET[0]
    elif fault == 'header_gap': boxes[0][2] = (22,0,30,10)
    else: rows[0][2] = ''
    r = run(rows,boxes)
    assert r['state'] == 'unresolved' and not r['rows']


def test_blank_explicit_cell_is_not_inherited():
    rows, boxes = grid()
    rows[3][1] = ''
    r = run(rows,boxes)
    assert r['rows'][2]['cells'][0]['text'] == ''
