import pytest

from src.common.schemas import Chunk
from src.generation.scan_pixel_count import certify


MODEL = "DCP-T835DW"
OTHER = "DCP-T730DW"
ROW = Chunk(chunk_id="BRO-TEST#p11#03", document_id="BRO-TEST", pdf_page=11,
            applicable_models=[MODEL], document_type="pdf", source_url="https://example.invalid",
            title="가상 사양표", section="사양 › 스캔 기능", chunk_type="table_row",
            version="1", collected_at="2026-01-01",
            text="해상도: [광학] 최대 300 × 800 dpi / [확장] 최대 9,600 × 2,400 dpi")
ASK = f"{MODEL}의 카탈로그에 있는 최대 광학 해상도로 세로 2.54 cm, 가로 2인치 영역을 스캔하면 총 화소 수를 계산해 주세요."


def test_distinct_optical_axes_with_mixed_units_and_reversed_input():
    proof = certify(ASK, [MODEL], [ROW])
    assert proof and len(proof.lines) == 1
    assert "300 × 800 dpi" in proof.lines[0]
    assert "가로 600픽셀 × 세로 800픽셀, 총 480,000픽셀" in proof.lines[0]
    assert proof.lines[0].endswith(f"[{ROW.chunk_id}]")


def test_grounding_recomputes_total_and_requires_current_evidence(monkeypatch):
    from src.generation import answer

    monkeypatch.setitem(answer.GENERATION, "rev6_coverage_context", True)
    line = certify(ASK, [MODEL], [ROW]).lines[0]
    assert answer._claims_are_grounded(line, [MODEL], [ROW], question=ASK)
    assert not answer._claims_are_grounded(line.replace("480,000", "480,001"), [MODEL], [ROW], question=ASK)
    assert not answer._claims_are_grounded(line, [MODEL], [], question=ASK)
    monkeypatch.setitem(answer.GENERATION, "rev6_coverage_context", False)
    assert answer._measured_quantity_answer(ASK, [MODEL], [ROW]) is None


def test_optical_brochure_variant_and_explicit_physical_constant():
    row = ROW.model_copy(update={"text": "스캔 해상도: 광학: 최대 1,100 x 200 dpi"})
    question = (f"1 inch = 25.4 mm. {MODEL} 브로셔의 광학 해상도 최댓값으로 "
                "폭 50.8 mm, 높이 12.7 mm인 영역만 보간 없이 스캔합니다. "
                "이론상 총 몇 픽셀인가요?")
    proof = certify(question, [MODEL], [row])
    assert proof and "가로 2,200픽셀 × 세로 100픽셀, 총 220,000픽셀" in proof.lines[0]


@pytest.mark.parametrize(("before", "after"), [
    ("2.54 cm", "2.54%"), ("2.54 cm", "-2.54 cm"), ("2.54 cm", "2.541 cm"),
    ("가로 2인치", "가로 0인치"), ("가로 2인치", "세로 2인치"),
    ("가로 2인치", "가로 2인치 또는 3인치"), ("가로 2인치", "가로 최대 2인치"),
    ("광학 해상도", "보간 해상도"), ("최대 광학", "최대가 아닌 광학"),
    ("영역", "영역을 20% 축소한 후 그 부분"), ("스캔하면", "ADF로 스캔하면"),
    ("카탈로그", "사용 설명서"), ("총 화소 수", "실제 파일의 총 화소 수"),
    ("총 화소 수", "총 화소 수와 용량"), (MODEL, MODEL + "와 " + OTHER),
    ("세로", "1인치는 26.4 mm이고 세로"),
])
def test_uncertified_inputs_leave_the_normal_answer_path(before, after):
    question = ASK.replace(before, after)
    assert certify(question, [MODEL], [ROW]) is None


@pytest.mark.parametrize("changed", [
    {"applicable_models": [OTHER]}, {"pdf_page_end": 12}, {"document_type": "faq"},
    {"chunk_id": "BRO-TEST#p99#01"}, {"chunk_type": "text"}, {"section": "프린터 사양"},
    {"text": ROW.text.replace("800 dpi /", "800 dpi (자동 급지 시 100 × 50 dpi) /")},
    {"text": ROW.text.replace("300 ×", "3,0 ×")}, {"text": ROW.text + "\n기타 제약"},
])
def test_row_identity_units_and_conditions_are_required(changed):
    assert certify(ASK, [MODEL], [ROW.model_copy(update=changed)]) is None


def test_competing_optical_rows_for_the_same_model_are_not_selected():
    conflict = ROW.model_copy(update={"chunk_id": "BRO-TEST#p11#04",
                                      "text": ROW.text.replace("300 ×", "400 ×")})
    assert certify(ASK, [MODEL], [ROW, conflict]) is None
