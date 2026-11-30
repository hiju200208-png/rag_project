"""Exercise section/step provenance and preservation with small public-procedure fixtures."""
import pytest

from src.common.schemas import Chunk
from src.generation.repeated_mark_procedure import certify


MODEL = "MFC-L2885DW"
OTHER = "DCP-L2640DW"
DOC = "MAN-LASER-TEST"
SECTION = "유지보수 > 제품 청소 > 드럼 유니트 청소"


def chunk(page, models, section, kind, text):
    return Chunk(chunk_id=f"{DOC}#p{page}#01", document_id=DOC, document_type="pdf",
                 applicable_models=models, source_url="https://example.invalid/manual.pdf", title="공개 설명서",
                 section=section, pdf_page=page, version="test", collected_at="2026-01-01",
                 chunk_type=kind, text=text)


ANCHOR = chunk(2, [MODEL, OTHER], SECTION, "text", "점이 12 mm 간격으로 반복되면 표면을 확인합니다.")
START = chunk(6, [MODEL], SECTION + " › " + MODEL, "procedure",
              "1. 대기 모드인지 확인합니다.\n2. [설정] > [보고서]를 누르면 확인 용지가 인쇄됩니다.\n3. 제품을 끕니다.")
FINISH = chunk(7, [MODEL], START.section, "procedure",
               "4. 마른 면봉으로 닦습니다.\n[중요] 휠을 제외한 표면은 만지지 마십시오.\n"
               "[참고] 뾰족한 물체나 액체로 닦지 마십시오.\n5. 커버를 닫습니다.\n6. 제품을 켭니다.")


def test_certified_sources_are_cited_per_page_and_supported_body_is_preserved():
    other = START.model_copy(update={"section": SECTION + " › " + OTHER, "applicable_models": [OTHER]})
    plan = certify("12", MODEL, [ANCHOR], [FINISH, other, START, ANCHOR])
    assert plan.chunks == [ANCHOR, START, FINISH]
    answer = f"표면을 확인합니다. [{ANCHOR.chunk_id}]"
    missing = f"메뉴 경로와 인쇄 항목 및 청소 방법은 확인되지 않습니다. [{ANCHOR.chunk_id}]"
    completed = plan.complete(answer + "\n" + missing)
    assert completed.splitlines()[0] == answer
    assert "마른 면봉" in completed and "닦지 마십시오" in completed and missing not in completed
    assert [line.rsplit(" ", 1)[1] for line in completed.splitlines()] == [f"[{c.chunk_id}]" for c in plan.chunks]
    assert plan.complete(completed) == completed
    extra = answer + "\n" + missing.replace("청소 방법은", "청소 방법과 비용은")
    assert plan.complete(extra) == extra


@pytest.mark.parametrize("changes", [
    {"applicable_models": [OTHER]}, {"section": START.section.replace(MODEL, OTHER)},
    {"text": FINISH.text.replace("4.", "8.")}, {"text": FINISH.text.replace("액체", "헝겊")},
    {"document_type": "faq"}, {"source_url": "https://example.invalid/other.pdf"},
    {"pdf_page_end": 9}, {"pdf_page": 9}, {"version": "other"},
])
def test_damaged_continuation_never_certified(changes):
    assert certify("12", MODEL, [ANCHOR], [START, FINISH.model_copy(update=changes)]) is None


def test_different_pitch_or_ambiguous_diagnosis_does_not_select_steps():
    assert certify("21", MODEL, [ANCHOR], [START, FINISH]) is None
    assert certify("12", MODEL, [ANCHOR, ANCHOR], [START, FINISH]) is None
    assert certify("12", MODEL, [ANCHOR], [START]) is None
