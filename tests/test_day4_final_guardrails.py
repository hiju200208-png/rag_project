"""Independent regression checks for rank integrity and scoring, no API."""
from __future__ import annotations
import sys
from types import ModuleType, SimpleNamespace
import pytest
from src.common import config, request_budget, usage_audit
from src.common.schemas import Status
from src.evaluation.metrics import answer_score, legacy_answer_score
from src.generation import answer, context_budget
from src.retrieval import telemetry
from test_day4_runtime_candidate import candidate, chunk, fake_retrieval, MockSDK, MODEL
from test_day4_derived_reasoning import ENERGY, power

@pytest.mark.parametrize('text,fact,score', [
    ('PIN은 네 자리입니다.', '4자리', 1), ('PIN 4자리', '4자리', 1),
    ('11.8 kg', '1.8 kg', 0), ('120 매', '12', 0), ('12.', '12', 1),
    ('-12 kg', '12 kg', 0), ('2,400 dpi', '2400dpi', 1),
    ('60–90 g/m²', '60~90 gsm', 1), ('60–95 g/m²', '60~90 gsm', 0),
    ('이 모델은 지원하지 않습니다.', '지원', 0), ('이 모델은 불가능합니다.', '가능', 0),
    ('이 모델은 지원합니다.', '지원', 1), ('[설정]을 누릅니다.', '[설정]', 1),
    ('근거: [MAN-SYNTHETIC#p622#02]', '622', 0),
])
def test_scoring_equivalence(text,fact,score):
    assert answer_score(text,[fact]) == score

def test_legacy_is_available():
    assert legacy_answer_score('11.8 kg',['1.8 kg']) == 1
    assert answer_score('11.8 kg',['1.8 kg']) == 0

def test_dedup_preserves_pages_and_model_scope():
    a=chunk(1,'same'); b=chunk(2,'same'); c=chunk(3,'same',page=2)
    d=chunk(4,'same').model_copy(update={'applicable_models':['DCP-T730DW']})
    assert context_budget.deduplicate([a,b,c,d])==(a,c,d)

def test_budget_records_actual_not_bytes():
    b=context_budget.measure('한글'*2000,3,actual=2100)
    assert b['actual_sdk_tokens']==2100 and b['budget_status']=='within_target'
    assert context_budget.measure('x',3,actual=4100)['budget_status']=='over_target'
    assert context_budget.measure('x',3)['budget_status']=='unmeasured'

def test_direct_lookup_does_not_fabricate_hybrid_rank(candidate,monkeypatch,tmp_path):
    import src.retrieval as pkg
    source=power(); distractors=[chunk(i+10,'다른 설명 '+str(i)+' '*100+'설명 '*100) for i in range(5)]
    fake_retrieval(monkeypatch,distractors)
    all_chunks=[*distractors,source]
    fake=ModuleType('src.retrieval.runtime')
    fake.store=lambda:SimpleNamespace(all=lambda:all_chunks,get_many=lambda ids:[{c.chunk_id:c for c in all_chunks}[i] for i in ids])
    monkeypatch.setitem(sys.modules,'src.retrieval.runtime',fake);monkeypatch.setattr(pkg,'runtime',fake,raising=False)
    for key in ('day4_derived_reasoning','day4_compact_verified'):
        monkeypatch.setitem(config.GENERATION,key,True)
    monkeypatch.setitem(config.GENERATION,'day4_fast_recovery',False)
    sdk=MockSDK(['INSUFFICIENT_EVIDENCE']);monkeypatch.setattr(answer,'_client',lambda:sdk)
    with request_budget.capture(seconds=15),telemetry.capture() as trace,usage_audit.capture('test',path=tmp_path/'audit',store=lambda x:None):
        result=answer.answer(ENERGY); snap=trace.snapshot()
    assert result.status==Status.ANSWERED and len(sdk.calls)==1
    assert result.retrieved_chunk_ids==[c.chunk_id for c in distractors]
    assert snap['context']['top5']==result.retrieved_chunk_ids
    assert snap['context']['direct_sources'][0]['chunk_id']==source.chunk_id
    assert result.citations[0].chunk_id==source.chunk_id
    assert snap['prompt_budgets'][-1]['actual_sdk_tokens']==10
