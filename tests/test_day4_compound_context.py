"""Synthetic offline compound selection, no evaluation IDs or answer bank."""
from types import SimpleNamespace

import pytest

from src.common import config
from src.common.schemas import Chunk
from src.generation import integration
from src.retrieval import compound_context as cc
from src.retrieval.corpus import chunks_fingerprint, evidence_fingerprint
from src.retrieval.reviewed_structure import record_digest
from src.retrieval.verified_context import prepare_bundle

MODEL = 'MFC-T930DW'


def chunk(cid, text, section, *, doc='guide', model=MODEL, kind='text', page=1):
    return Chunk(chunk_id=cid, document_id=doc, applicable_models=[model], source_url='https://example.test',
                 title='Synthetic', version='test', collected_at='test', pdf_page=page,
                 section=section, chunk_type=kind, text=text)


def render(cs):
    return '\n'.join(c.chunk_id + ': ' + c.text for c in cs)


def noise(n=5):
    return [chunk(f'other-{i}', '관련 없는 중복 안내 ' * 90, '기타') for i in range(n)]


def enable(monkeypatch, bundle):
    monkeypatch.setitem(config.GENERATION, 'day4_integration', True)
    monkeypatch.setitem(config.GENERATION, 'verified_context_records', 'dummy')
    monkeypatch.setitem(config.GENERATION, 'day4_compound_context', True)
    monkeypatch.setattr(integration, 'load_bundle', lambda: bundle)


def test_setup_pair_requires_explicit_step_and_preserves_rank(monkeypatch):
    a = chunk('start', '무선 설정에 성공하면 LCD에 [OK]가 표시됩니다. k 단계로 이동하여 앱을 다운로드합니다.', '빠른 설정 가이드 > j 무선')
    b = chunk('download', '앱을 sample.example.test에서 다운로드합니다.', '빠른 설정 가이드 > k 다운로드')
    distractor = chunk('wrong', '앱 다운로드 https://wrong.example.test', '빠른 설정 가이드 > x 지원')
    ranked = [a, *noise(), distractor, b]
    base = ranked[:5]
    bundle = SimpleNamespace(lookup={c.chunk_id:c for c in ranked}, fingerprint='pin')
    enable(monkeypatch,bundle)
    q = MODEL + ' 무선 설정 가이드의 성공 LCD 표시와 앱 다운로드 주소를 알려 주세요.'
    result = integration.select(q, ranked, base, limit=5, render=render, models=[MODEL])
    assert result.policy == 'compound_ranked'
    assert result.protected_ids == ('start','download')
    assert len(result.chunks) <= 5 and len(render(result.chunks).encode()) <= len(render(base).encode())
    assert [c.chunk_id for c in result.chunks] == [c.chunk_id for c in ranked if c in result.chunks]
    assert not cc.ranked_pair('setup_followup', MODEL, ranked[:-1])
    assert not cc.ranked_pair('setup_followup', MODEL, [*ranked, b.model_copy(update={'chunk_id':'ambiguous'})])
    monkeypatch.setitem(config.GENERATION, 'day4_compound_context', False)
    monkeypatch.setitem(config.GENERATION, 'day4_integration', False)
    assert integration.select(q,ranked,base,limit=5,render=render,models=[MODEL]).chunks == tuple(base)


def test_clock_cross_document_pair_and_wrong_model():
    a = chunk('init','LCD 지침에 따라 날짜 및 시간을 설정합니다.','빠른 설정 가이드 > h 날짜 및 시간 설정')
    b = chunk('retention','날짜 및 시간은 약 18시간 유지됩니다.','제품 설정 > 정전 시',doc='manual')
    q = MODEL+' 초기 설정 가이드의 날짜 및 시간 설정 지침과 정전 시 유지 시간을 알려 주세요.'
    assert cc.classify(q) == 'clock_setup_retention'
    assert cc.ranked_pair('clock_setup_retention',MODEL,[a,b]) == (a,b)
    assert not cc.ranked_pair('clock_setup_retention',MODEL,[a,b.model_copy(update={'applicable_models':['DCP-T830DW']})])
    assert not cc.ranked_pair('clock_setup_retention',MODEL,[a,b.model_copy(update={'document_id':'guide'})])
    assert not cc.pack_ranked_pair((a,b),[a,b],[a],limit=1,render=render)
    assert not cc.pack_ranked_pair((a,b),[a,b],[a],limit=2,render=render)


@pytest.mark.parametrize('label,q,kind', [
    ('ADF 길이 1 (MFC-T930DW)', MODEL+' ADF 길이 310mm일 때 최대 길이 여유와 각주에 따른 한 번에 급지할 장수는?', 'adf_length_note'),
    ('첫 복사본 출력 시간 1', MODEL+' 첫 복사본 출력 시간의 온도, 대기 모드, 용지함 조건을 알려 주세요.', 'copy_time_note'),
])
def test_reviewed_note_requires_pin_and_protects_outside_prefix(monkeypatch,label,q,kind):
    row = chunk('row',label+': 사양 값','사양',doc='manual',kind='table_row')
    note = chunk('note','1 시험 또는 제한 조건','사양',doc='manual')
    ranked = [row,*noise(),note]
    r = {'record_id':'r','parent_chunk_id':'row','document_id':'manual','content_type':'table_row',
         'applicable_models':[MODEL],'item_path':['사양',label],'source_pages':[1],'scope_id':'s',
         'linked_record_ids':['f'],'verified':True,'audit':{'markers':[1],'problems':[]}}
    f = {**r,'record_id':'f','parent_chunk_id':'note','content_type':'footnote','linked_record_ids':[],
         'audit':{'footnote_no':1,'footnote_text':'시험 또는 제한 조건'}}
    structure={'chunks_fingerprint':chunks_fingerprint(ranked),'records':[r,f]}
    hashes={'manual':'a'*64,'guide':'b'*64}
    review={'version':1,'corpus_fingerprint':structure['chunks_fingerprint'],'relations':[]}
    def make():
        pin=evidence_fingerprint(ranked,hashes,structure={'structure':structure,'review':review})
        return prepare_bundle(ranked,structure,review,hashes,expected_fingerprint=pin)
    assert cc.classify(q)==kind
    enable(monkeypatch,make())
    assert integration.select(q,ranked,ranked[:5],limit=5,render=render,models=[MODEL]).reason=='compound_note_not_reviewed'
    review['relations']=[{'root':'r','kind':'verified_same_page_footnote','pdf_sha256':hashes['manual'],
                          'review':'synthetic approved','records':{x['record_id']:record_digest(x) for x in [r,f]}}]
    enable(monkeypatch,make())
    result=integration.select(q,ranked,ranked[:5],limit=5,render=render,models=[MODEL])
    assert result.policy=='verified_conditional' and set(result.protected_ids)=={'row','note'}
    # Same evidence is explicitly added from the approved relation if outside pool.
    result=integration.select(q,ranked[:-1],ranked[:5],limit=5,render=render,models=[MODEL])
    assert result.additions[0]['target_chunk_id']=='note'
    assert len(render(result.chunks).encode()) <= len(render(ranked[:5]).encode())


@pytest.mark.parametrize('q',[
    'ADF 길이 300mm 각주에 따른 최소 대기 시간은?',
    '첫 복사본 출력 시간 온도 시작 모드 수동 급지 조건으로 보장되나요?',
    '날짜 및 시간 설정 가이드에서 정전 시 정확히 몇 시간 유지되나요?',
    '무선 설정 가이드의 앱 다운로드 주소만 알려 주세요.',
])
def test_uncertain_or_single_requirements_do_not_trigger(q):
    assert cc.classify(q) is None
