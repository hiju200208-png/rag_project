import pytest

from src.common.schemas import Chunk
from src.generation.zoom_setting import certify


MODEL = "DCP-T835DW"
ROW = Chunk(chunk_id="MAN-SAMPLE#p4#03", document_id="MAN-SAMPLE", pdf_page=4,
            applicable_models=[MODEL], source_url="https://example.invalid", title="사양",
            section="부록 › 복사 사양", version="1", collected_at="2026-01-01",
            chunk_type="table_row", text="확대/축소: 30% - 210%(증분 단위 3%)")
ASK = f"{MODEL}의 원고 2 cm를 31 mm로 복사하려면 필요한 배율을 정확히 설정할 수 있나요?"


def test_fractional_target_bracket_is_anchored_to_supported_minimum_and_step():
    proof = certify(ASK, [MODEL], [ROW])
    assert proof and len(proof.lines) == 1
    line, = proof.lines
    assert "155%" in line and "30~210% 범위에서 3% 단위" in line
    assert "아래 설정은 153%" in line and "위 설정은 156%" in line
    assert line.endswith(f"[{ROW.chunk_id}]")


@pytest.mark.parametrize(("src", "dst", "target"), [
    ("2 cm", "18 mm", "90"), ("2 cm", "6 mm", "30"), ("1인치", "5.334cm", "210"),
])
def test_exact_setting_can_be_used_including_both_ends(src, dst, target):
    q = ASK.replace("2 cm", src).replace("31 mm", dst)
    proof = certify(q, [MODEL], [ROW])
    assert proof and f"= {target}%" in proof.lines[0] and "정확히 설정할 수 있습니다" in proof.lines[0]


def test_source_specific_request_and_consistent_sources():
    bro = ROW.model_copy(update={"chunk_id": "BRO-SAMPLE#p4#01", "document_id": "BRO-SAMPLE",
                                 "section": "사양표 › 복사 기능",
                                 "text": "확대/축소 비율: 30% ~ 210%(3% 단위 조정)"})
    assert certify(ASK.replace("필요한", "브로셔 기준 필요한"), [MODEL], [ROW]) is None
    proof = certify(ASK, [MODEL], [ROW, bro])
    assert proof and proof.lines[0].endswith(f"[{bro.chunk_id}]")
    assert certify(ASK, [MODEL], [ROW, bro.model_copy(update={"text": bro.text.replace("3% 단위", "5% 단위")})]) is None


@pytest.mark.parametrize(("before", "after"), [
    ("31 mm", "0 mm"), ("31 mm", "50 mm"), ("31 mm", "4 mm"), ("2 cm", "-2 cm"),
    ("2 cm", "3 cm"), ("31 mm", "31 mm²"), ("31 mm", "31 dpi"), ("2 cm", "2 cm 또는 4 cm"),
    ("31 mm", "약 31 mm"), ("원고", "원고 두 장의 합산"), ("복사", "실제로 오차 없이 복사"),
    ("복사", "ADF로 복사"), ("원고", "원고의 면적"), ("배율을", "배율과 여백 크기를"),
    ("설정할 수 있나요", "설정하는 절차와 메뉴를 알려 주세요"), ("필요한", "브로셔 및 설명서 기준 필요한"),
])
def test_partial_or_uncertain_questions_remain_for_normal_generation(before, after):
    assert certify(ASK.replace(before, after), [MODEL], [ROW]) is None


@pytest.mark.parametrize("changed", [
    {"applicable_models": ["MFC-T930DW"]}, {"chunk_type": "footnote"}, {"section": "인쇄 사양"},
    {"chunk_id": "MAN-SAMPLE#p3#03"}, {"pdf_page_end": 5}, {"text": "확대/축소: 30% - 210%"},
    {"text": ROW.text + " (평판 전용)"}, {"text": "ADF 사용 시\n" + ROW.text},
    {"text": ROW.text.replace("3%", "0%")},
])
def test_setting_requires_valid_unqualified_range_step_and_document(changed):
    assert certify(ASK, [MODEL], [ROW.model_copy(update=changed)]) is None
