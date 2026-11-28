"""Loading directions must be attested by a procedure for the specific input and model."""
import pytest

from src.common.schemas import Chunk
from src.generation import paper_loading_face as loading


MODELS = ["DCP-T530DW", "MFC-L2805DW"]
TRAY, SLOT = "용지함", "수동 공급 슬롯"
PAIRS = tuple(zip(MODELS, (TRAY, SLOT)))
QUESTION = f"{MODELS[0]}의 {TRAY}과 {MODELS[1]}의 {SLOT}에 넣을 때 인쇄면은 어느 방향인가요?"


def row(model, feed, face, page):
    doc = "MAN-TEST"
    return Chunk(chunk_id=f"{doc}#p{page}#01", document_id=doc, document_type="pdf", pdf_page=page,
                 source_url="https://example.invalid/manual", title="공개 설명서 예시",
                 section=f"인쇄 > 용지 적재 > {feed}에 일반 용지 적재",
                 applicable_models=[model], chunk_type="procedure", version="1", collected_at="2026-01-01",
                 text=f"3. 용지의 인쇄면이 {face}로 향하도록 {feed}에 적재합니다.")


def test_reads_each_models_own_input_and_direction_from_the_source():
    assert loading.bindings(QUESTION, MODELS) == PAIRS
    sources = [row(MODELS[0], TRAY, "위", 1), row(MODELS[1], SLOT, "아래", 2)]
    plan = loading.certify(PAIRS, sources[::-1], ())
    for line, source in zip(plan.text.splitlines(), sources, strict=True):
        assert source.applicable_models[0] in line and source.chunk_id in line
        assert source.text.split("인쇄면이 ")[1].split(" 향하도록")[0] in line
    equivalent = plan.text.replace("넣습니다", "넣으세요")
    assert plan.repair(equivalent) == equivalent
    assert plan.repair(equivalent.replace("아래로", "위로")) == plan.text


@pytest.mark.parametrize("suffix", [" 봉투도 같은가요?", " 수용량은 얼마인가요?", " ADF의 인쇄면도 알려주세요."])
def test_keeps_unbound_extra_requirements_in_the_normal_path(suffix):
    assert not loading.bindings(QUESTION + suffix, MODELS)


def test_refuses_mismatched_models_special_media_or_conflicting_directions():
    tray = row(MODELS[0], TRAY, "아래", 1)
    slot = row(MODELS[1], SLOT, "위", 2)
    mismatches = [
        [tray, slot.model_copy(update={"applicable_models": [MODELS[0]]})],
        [tray, slot.model_copy(update={"section": slot.section.replace("일반 용지", "봉투")})],
        [tray, slot.model_copy(update={"text": slot.text.replace(SLOT, TRAY)})],
        [tray, slot, row(MODELS[1], SLOT, "아래", 3)],
    ]
    for sources in mismatches:
        assert loading.certify(PAIRS, sources, ()) is None
