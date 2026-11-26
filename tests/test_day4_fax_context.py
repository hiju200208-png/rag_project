"""Synthetic offline checks: no evaluation prompts, IDs or answer bank."""
from types import SimpleNamespace

import pytest

from src.retrieval.fax_context import classify, ranked_pair
from src.retrieval.compound_context import pack_ranked_pair

MODEL = 'MFC-TEST'


def chunk(cid, label, body='가상 조치', **overrides):
    fields = dict(chunk_id=cid, applicable_models=[MODEL], document_type='pdf',
                  document_id='test-manual', chunk_type='table_row',
                  section='문제 해결 > 전화 및 팩스 문제', text=f'팩스 송신 › {label}: {body}')
    return SimpleNamespace(**(fields | overrides))


@pytest.mark.parametrize(('question', 'expected'), [
    ('팩스 발신 후 상대방이 검은 세로줄을 보고했다. 별개 건은 발신 실패다. 각각 조치는?', ('vertical', 'failure', False)),
    ('보낸 팩스가 백지다. 다른 건에서 송신 실패가 VoIP와 관련됐다. 두 경우 해결 방법은?', ('blank', 'failure', True)),
    ('팩스 송신 품질이 좋지 않다. 발신 후 상대방은 검은색 세로줄을 발견했다. 각각 조치는?', ('quality', 'vertical', False)),
    ('팩스 송신 실패의 해결 방법은?', None),
    ('팩스 송신 실패와 수신 실패를 각각 해결하는 방법은?', None),
    ('수신한 팩스에 검은 세로줄이 있다. 송신 실패 건의 조치는 각각?', None),
    ('보낸 팩스가 백지다. 송신 실패 건이 있다. 두 건의 비용은?', None),
    ('보낸 팩스가 백지다. 송신 실패 건이 있다. 각각 조치는? VoIP도 알려줘.', None),
    ('팩스 발신 후 검은 세로줄이 있다. 별도 송신 실패. 각각 원인이 먼지인지 특정해 주세요.', None),
])
def test_classify(question, expected):
    assert classify(question) == expected


def pool():
    return [chunk('send', '팩스를 송신할 수 없습니다', 'VoIP 가상 조치'),
            chunk('line', '팩스 송신 시 검은색 세로줄이 나타납니다'),
            chunk('other', '송신 확인 리포트', 'VoIP 검은 세로줄 가상 문장')]


def test_select_distinct_rows():
    assert [c.chunk_id for c in ranked_pair(('vertical', 'failure', True), MODEL, pool())] == ['line', 'send']


@pytest.mark.parametrize('change', [
    {'applicable_models': ['OTHER']}, {'document_type': 'faq'}, {'chunk_type': 'paragraph'},
    {'section': '일반 설정'}, {'document_id': 'other-manual'}, {'text': '팩스를 송신할 수 없습니다: 일반 조치'},
    {'text': '팩스 수신 문제: VoIP 가상 문장'},
])
def test_incompatible_evidence(change):
    candidates = pool()
    for key, value in change.items():
        setattr(candidates[0], key, value)
    assert not ranked_pair(('vertical', 'failure', True), MODEL, candidates)


def test_ambiguous_and_rank_limit():
    candidates = pool()
    assert not ranked_pair(('vertical', 'failure', True), MODEL, [*candidates, chunk('duplicate', '팩스를 송신할 수 없습니다', 'VoIP 다른 가상 조치')])
    assert not ranked_pair(('vertical', 'failure', True), MODEL, [candidates[0], *[chunk(str(i), '다른 항목') for i in range(19)], candidates[1]])


def test_missing_or_same_chunk():
    candidates = pool()
    assert not ranked_pair(('vertical', 'failure', True), MODEL, candidates[:1])
    candidates[0].text += '\n' + candidates[1].text
    assert not ranked_pair(('vertical', 'failure', True), MODEL, candidates[:1])


def test_pack_same_budget():
    a, b, distractor = pool()
    ranked = [distractor, a, *[chunk(f'noise{i}', '다른 항목', '가상 정보 ' * 80) for i in range(9)], b]
    base = ranked[:5]
    pair = ranked_pair(('vertical', 'failure', True), MODEL, ranked)

    def render(cs):
        return '\n'.join(c.chunk_id + ': ' + c.text for c in cs)

    selected = pack_ranked_pair(pair, ranked, base, limit=5, render=render)
    assert {'line', 'send'} <= {c.chunk_id for c in selected}
    assert len(selected) <= 5 and len(render(selected).encode()) <= len(render(base).encode())
    assert [c.chunk_id for c in selected] == [c.chunk_id for c in ranked if c in selected]
    assert not pack_ranked_pair(pair, ranked, base, limit=1, render=render)
    assert not pack_ranked_pair(pair, ranked, [a], limit=2, render=render)


def test_integration_opt_in_and_fallback(monkeypatch):
    from src.common import config
    from src.generation import integration

    model = 'MFC-T930DW'
    a = chunk('blank', '송신된 팩스가 백지 상태입니다', applicable_models=[model])
    b = chunk('send', '팩스를 송신할 수 없습니다', 'VoIP 가상 조치', applicable_models=[model])
    noise = [chunk(f'noise{i}', '다른 항목', '가상 안내 ' * 90, applicable_models=[model]) for i in range(10)]
    ranked = [noise[0], a, *noise[1:], b]
    base = ranked[:5]
    bundle = SimpleNamespace(lookup={c.chunk_id: c for c in ranked}, fingerprint='synthetic-pin')
    monkeypatch.setitem(config.GENERATION, 'day4_integration', True)
    monkeypatch.setitem(config.GENERATION, 'verified_context_records', 'dummy')
    monkeypatch.setitem(config.GENERATION, 'day4_compound_context', True)
    monkeypatch.setattr(integration, 'load_bundle', lambda: bundle)

    def render(cs):
        return '\n'.join(c.chunk_id + ': ' + c.text for c in cs)

    q = model + '에서 보낸 팩스가 백지다. 다른 건에서 송신 실패가 VoIP와 관련됐다. 두 경우 해결 방법은?'
    result = integration.select(q, ranked, base, limit=5, render=render, models=[model])
    assert result.policy == 'compound_ranked'
    assert set(result.protected_ids) == {'blank', 'send'}
    assert result.reason == 'fax_separate_cases'
    assert len(render(result.chunks).encode()) <= len(render(base).encode())
    missing = integration.select(q, ranked[:-1], base, limit=5, render=render, models=[model])
    assert missing.policy == 'baseline' and missing.chunks == tuple(base)
    monkeypatch.setitem(config.GENERATION, 'day4_integration', False)
    assert integration.select(q, ranked, base, limit=5, render=render, models=[model]).chunks == tuple(base)


# Fixed candidate pool: change only the symptom's direction or polarity.
_DIRECTION_CASES = [
    ('우리 기기가 보낸 팩스에 검은 세로줄이 보인다고 수신자가 알려왔다.', True),
    ('상대방이 보낸 팩스를 받아 보니 검은 세로줄이 보인다.', False),
    ('우리 기기가 전송한 팩스에는 검은 세로줄은 나타나지 않는다.', False),
    ('상대방이 송신한 팩스에 검은 세로줄이 보인다.', False),
    ('팩스를 수신해 보니 검은 세로줄이 보인다.', False),
    ('상대방이 검은 세로줄을 발견했다.', False),
    ('우리 기기가 보낸 팩스에는 검은색 세로줄이 보이지 않는다.', False),
    ('우리 기기가 전송한 팩스에 검은 세로줄이 안 보인다.', False),
    ('우리 기기가 전송한 팩스에 검은 세로줄은 없다.', False),
    ('우리 기기가 전송한 팩스에는 검은 세로줄이 전혀 생기지 않는다.', False),
    ('우리 기기가 전송한 팩스에는 검은 세로줄이 나타난다.', True),
    ('우리가 팩스를 보냈고 수신자가 검은색 세로줄을 보고했다.', True),
    ('우리 기기가 발신한 팩스는 백지다.', True),
    ('우리 기기가 전송한 팩스의 품질이 좋지 않다.', True),
]


@pytest.mark.parametrize(('first', 'protect'), _DIRECTION_CASES)
def test_direction_polarity_fixed_candidates(first, protect):
    question = first + ' 별도 건은 VoIP로 발신 실패다. 각각 조치는?'
    a, b, distractor = pool()
    blank = chunk('blank', '송신된 팩스가 백지 상태입니다')
    quality = chunk('quality', '송신된 팩스의 품질이 좋지 않습니다')
    ranked = [distractor, a, *[chunk(f'noise{i}', '다른 항목', '가상 정보 ' * 80) for i in range(9)], b, blank, quality]
    base = ranked[:5]
    req = classify(question)
    pair = ranked_pair(req, MODEL, ranked)

    def render(cs):
        return '\n'.join(c.chunk_id + ': ' + c.text for c in cs)

    if not protect:
        assert req is None and not pair
        assert not pack_ranked_pair(pair, ranked, base, limit=5, render=render)
        return
    expected = 'blank' if '백지' in first else 'quality' if '품질' in first else 'line'
    assert req is not None and req[2] is True
    assert {c.chunk_id for c in pair} == {expected, 'send'}
    selected = pack_ranked_pair(pair, ranked, base, limit=5, render=render)
    assert {expected, 'send'} <= {c.chunk_id for c in selected}
    assert len(render(selected).encode()) <= len(render(base).encode())


@pytest.mark.parametrize(('first', 'protect'), _DIRECTION_CASES[:3])
def test_integration_direction_polarity(monkeypatch, first, protect):
    from src.common import config
    from src.generation import integration

    model = 'MFC-T930DW'
    a = chunk('send', '팩스를 송신할 수 없습니다', 'VoIP 가상 조치', applicable_models=[model])
    b = chunk('line', '팩스 송신 시 검은색 세로줄이 나타납니다', applicable_models=[model])
    noise = [chunk(f'noise{i}', '다른 항목', '가상 안내 ' * 90, applicable_models=[model]) for i in range(10)]
    ranked = [noise[0], a, *noise[1:], b]
    base = ranked[:5]
    bundle = SimpleNamespace(lookup={c.chunk_id: c for c in ranked}, fingerprint='synthetic-pin',
                             records=(), reviewed_root_ids=())
    # Provide the metadata used by the generic packing fallback for synthetic chunks.
    for c in ranked:
        c.pdf_page = 1
        c.pdf_page_end = None
    monkeypatch.setitem(config.GENERATION, 'day4_integration', True)
    monkeypatch.setitem(config.GENERATION, 'verified_context_records', 'dummy')
    monkeypatch.setitem(config.GENERATION, 'day4_compound_context', True)
    monkeypatch.setattr(integration, 'load_bundle', lambda: bundle)

    def render(cs):
        return '\n'.join(c.chunk_id + ': ' + c.text for c in cs)

    result = integration.select(model + ': ' + first + ' 별도 건은 VoIP로 발신 실패다. 각각 조치는?',
                                ranked, base, limit=5, render=render, models=[model])
    if protect:
        assert result.policy == 'compound_ranked' and set(result.protected_ids) == {'line', 'send'}
        assert len(render(result.chunks).encode()) <= len(render(base).encode())
    else:
        assert result.policy == 'baseline' and result.chunks == tuple(base) and not result.protected_ids
