"""Manual source provenance and document-section controls; no archived questions or responses."""
import pytest

from src.common.schemas import Chunk
from src.generation.copy_adf_time import glass_source, weight_range


MODEL = "MFC-T930DW"
SOURCE = "MAN-INKJET-CVT830"


def row(page, kind, section, text):
    return Chunk(chunk_id=f"{SOURCE}#p{page}#01", document_id=SOURCE, document_type="pdf",
                 pdf_page=page, source_url="https://example.invalid", title="공개 설명서",
                 version="1", collected_at="2026-01-01", applicable_models=[MODEL],
                 chunk_type=kind, section=section, text=text)


ADF = row(64, "table_row", "자동 문서 공급장치(ADF)에 문서를 넣습니다.",
          "문서 크기 및 중량 › 너비:: 139.7 - 215.9mm\n문서 크기 및 중량 › 용지 무게:: 64 - 90gsm")
GLASS = row(66, "text", "스캐너 유리에 문서 적재",
            "스캐너 유리를 사용하여 한 번에 한 페이지씩 팩스 전송, 복사 또는 스캔합니다. 지원되는 문서 크기")


def test_adf_uses_only_weight_line_under_same_manual_section():
    assert weight_range(ADF, MODEL) == (64, 90)


@pytest.mark.parametrize("changed", [
    {"applicable_models": ["DCP-T430W"]},
    {"section": "용지함"},
    {"text": ADF.text.replace("gsm", "mm")},
    {"text": ADF.text + "\n용지 무게: 70 - 105gsm"},
    {"text": ADF.text.replace("64 - 90", "90 - 64")},
    {"pdf_page": 65},
])
def test_ambiguous_or_unrelated_row_cannot_certify_the_interval(changed):
    assert weight_range(ADF.model_copy(update=changed), MODEL) is None


def test_glass_one_page_rule_is_bound_to_copier_manual():
    assert glass_source(GLASS, MODEL)


@pytest.mark.parametrize("changed", [
    {"applicable_models": ["DCP-T430W"]},
    {"text": GLASS.text.replace("복사", "인쇄")},
    {"text": GLASS.text + " 이 모델은 제외됩니다."},
    {"section": "자동 문서 공급장치(ADF)"},
])
def test_glass_rule_requires_explicit_applicable_copier_instruction(changed):
    assert not glass_source(GLASS.model_copy(update=changed), MODEL)
