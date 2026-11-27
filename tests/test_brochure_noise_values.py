import pytest

from src.common.schemas import Chunk
from src.generation import brochure_noise_values as noise
from src.generation.answer import _claims_are_grounded


MODEL = "DCP-T530DW"
ROW = Chunk(chunk_id="BRO-SYN#p8#01", document_id="BRO-SYN", pdf_page=8,
            source_url="https://example.invalid", title="합성", section="음압 측정",
            version="1", collected_at="2026-01-01", applicable_models=[MODEL],
            chunk_type="table_row", text="소음 수준 ( 절단 / 저소음 절단 ): LpAm = 67 dB(A) / 32 dB(A)\n[각주 x] ISO12345 기준")


@pytest.mark.parametrize("claim,expected", [
    ("일반 절단 소음은 67 dB(A)입니다.", True),
    ("저소음 절단 소음은 32 dB(A)입니다.", True),
    ("일반 절단 소음은 32 dB(A)입니다.", False),
    ("저소음 절단 소음은 67 dB(A)입니다.", False),
    ("ISO 12345 기준입니다.", True), ("ISO12345 기준입니다.", True),
    ("ISO 22345 기준입니다.", False), ("ISO22345 기준입니다.", False),
])
def test_validation_preserves_mode_and_standard_identity(claim, expected):
    assert _claims_are_grounded(f"{claim} [{ROW.chunk_id}]", [MODEL], [ROW],
                                question=f"{MODEL} 브로슈어의 절단 소음과 표준은?") is expected


@pytest.mark.parametrize("text", [ROW.text.replace("저소음 절단", "절단"),
                                  ROW.text.replace("32 dB(A)", "32 B(A)"),
                                  ROW.text.replace("32 dB(A)", "32 dB(A) / 31 dB(A)")])
def test_projection_requires_matching_units_labels_and_cardinality(text):
    assert noise.project(ROW.model_copy(update={"text": text}), MODEL) is None
    assert noise.project(ROW, "MFC-T930DW") is None
