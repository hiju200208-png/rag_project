import pytest

from src.common.config import metadata
from src.common.schemas import Candidate, RetrievalResult, Status
from src.generation import answer, setup_alert
from src.retrieval import base
from tests.chunk_index import patch_chunk_index
from tests.test_generation_number_forms import chunk, scripted

GUIDE = next(d for d in metadata()["documents"] if d["document_id"] == "QSG-INKJET-CVT830")
OWNER = "DCP-T835DW"
OTHER = "DCP-T530DW"
MODELS = [OWNER, OTHER]
Q = (f"{OWNER}의 초기 설치 과정에서 펌웨어 업데이트 정보 화면이 나타나면 무엇을 해야 하나요? "
     f"{OTHER}에도 이 단계가 적용되나요?")
STEP = chunk(GUIDE["document_id"] + "#p3#07",
             f"{OWNER} 모델만 이 단계를 따르십시오. 펌웨어 업데이트 정보 화면이 나타나면 펌웨어 설정을 조정하십시오.",
             [OWNER]).model_copy(update={"section": "빠른 설정 가이드 > c 펌웨어 업데이트 알림 설정",
                                         "version": GUIDE["version"], "source_url": GUIDE["source_url"]})
REF = f"[{STEP.chunk_id}]"
COMPLETE = (f"- {OWNER}: 화면이 나타나면 펌웨어 설정을 조정하십시오. {REF}\n"
            f"- {OTHER}: 이 단계는 적용되지 않습니다. {REF}")


@pytest.mark.parametrize("draft", [
    "INSUFFICIENT_EVIDENCE",
    f"이 화면에서는 두 제품 모두 최신 버전을 다운로드합니다. {REF}",
    f"- {OWNER}: 펌웨어 설정을 조정하십시오. {REF}",
    f"- {OWNER}: 펌웨어 설정을 조정하십시오. {REF}\n- {OTHER}: 이 모델은 건너뜁니다. {REF}",
    f"{OWNER}: 이 단계가 적용되지 않습니다. {REF}\n{OTHER}: 이 단계는 적용되지 않습니다. 펌웨어 설정을 조정하십시오. {REF}",
    f"{OWNER}: 펌웨어 설정을 조정하십시오. {REF}\n{OTHER}: 펌웨어 업데이트 기능이 적용되지 않습니다. {REF}",
    COMPLETE,
])
def test_answer_uses_exclusive_step_once_and_preserves_complete_draft(monkeypatch, draft):
    patch_chunk_index(monkeypatch, [STEP])
    monkeypatch.setattr(base, "retrieve", lambda *a, **kw: RetrievalResult(
        method="B_hybrid", query=Q, filter_models=MODELS,
        candidates=[Candidate(chunk_id=STEP.chunk_id, rank=1, score=1)]))
    monkeypatch.setattr(base, "get_chunks", lambda ids: [STEP] if STEP.chunk_id in ids else [])
    calls = scripted(monkeypatch, answer.LlmReply(draft, 14, 6))
    result = answer.answer(Q)
    assert result.status == Status.ANSWERED and result.metrics.retry_count == 0 and len(calls) == 1
    assert f"{OWNER}:" in result.answer and "펌웨어 설정을 조정하십시오." in result.answer
    assert f"{OTHER}: 이 " in result.answer and "단계는 적용되지 않습니다." in result.answer
    assert "다운로드" not in result.answer
    assert [(c.document_id, c.pdf_page) for c in result.citations] == [(STEP.document_id, STEP.pdf_page)]
    if draft == COMPLETE:
        assert result.answer == draft
    else:
        assert result.answer == setup_alert.certify(Q, MODELS, [STEP]).render()


@pytest.mark.parametrize("changed", [
    {"applicable_models": [OTHER]},
    {"text": STEP.text.replace("모델만", "모델은")},
    {"section": "빠른 설정 가이드 > 다른 설정"},
    {"source_url": "https://example.invalid/unrelated.pdf"},
    {"version": "different edition"},
    {"pdf_page_end": 7},
])
def test_exclusion_requires_matching_guide_list_step_and_explicit_exclusivity(changed):
    assert setup_alert.certify(Q, MODELS, [STEP.model_copy(update=changed)]) is None


def test_other_models_extra_topics_and_multiple_possible_steps_do_not_resolve():
    assert setup_alert.certify(Q, MODELS, [STEP, STEP]) is None
    assert setup_alert.certify(Q.replace(OTHER, "DCP-L2605DW"), [OWNER, "DCP-L2605DW"], [STEP]) is None
    for extra in (" 최신 버전도 알려주세요.", " 어떤 버튼으로 펌웨어를 설치하나요?", " 절전 설정은?"):
        assert setup_alert.certify(Q + extra, MODELS, [STEP]) is None
    q = f"{OTHER}와 {OWNER}의 초기 설치 중 펌웨어 업데이트 안내 화면이 뜨면 어떻게 하나요?"
    alert = setup_alert.certify(q, [OTHER, OWNER], [STEP])
    assert alert.included == (OWNER,) and alert.excluded == (OTHER,)
