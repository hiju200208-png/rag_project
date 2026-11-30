import pytest

from src.common.schemas import Chunk
from src.generation.pickup_roller import certify, requested


MODEL = "DCP-T830DW"
DOC = "MAN-INKJET-CVT830"
QUESTION = (f"{MODEL} 용지함 1 급지 불량 메시지가 뜹니다. 종이를 다시 채웠고 덮개도 닫았습니다. "
            "남은 원인과 어떤 천으로 닦아야 하는지 알려주세요.")
TITLE = "용지 픽업 롤러 청소"


def chunk(page, kind, heading, text):
    return Chunk(chunk_id=f"{DOC}#p{page}#01", document_id=DOC, document_type="pdf", pdf_page=page,
                 applicable_models=[MODEL], chunk_type=kind, section=heading, text=text, version="1",
                 source_url="https://example.invalid/manual", collected_at="2026-01-01", title="설명서")


ROW = chunk(8, "table_row", f"문제 해결 > 오류 및 유지보수 메시지 › {MODEL}",
            "[용지함1 급지 불량]: 용지가 부족하거나 용지 걸림 해제 커버가 열려 있습니다. "
            f"용지 픽업 롤러 표면에 종이 가루가 쌓였습니다. 용지 픽업 롤러를 청소하십시오. → 관련 정보: {TITLE}")
STEP = chunk(19, "procedure", f"일반 유지보수 > {TITLE}",
             "3. 물을 적신 부드럽고 보풀이 없는 천으로 용지 픽업 롤러 (2)를 청소합니다. "
             "전체 표면이 청소되도록 롤러를 서서히 돌립니다. 청소 후 부드럽고 보풀이 없는 마른 천으로 "
             "롤러를 닦아서 습기를 모두 제거합니다.")


def test_cites_both_the_error_condition_and_its_linked_cleaning_step():
    text, citations = certify(QUESTION, [MODEL], [ROW], [ROW, STEP])
    assert citations == (ROW, STEP)
    diagnosis, procedure = text.splitlines()
    assert "종이 가루" in diagnosis and diagnosis.endswith(f"[{ROW.chunk_id}]")
    assert all(part in procedure for part in ("물을 적신", "보풀이 없는", "서서히 돌립니다", "마른 천", "습기"))
    assert "(2)" not in procedure and procedure.endswith(f"[{STEP.chunk_id}]")


@pytest.mark.parametrize("other", [
    QUESTION.replace("닫았습니다", "닫지 못했습니다"),
    QUESTION.replace("다시 채웠고", "그대로 두었고"),
    QUESTION.replace("급지 불량", "급지 불량 또는 용지함2 급지 불량"),
    QUESTION + " MFC-T930DW에도 해당하나요?",
    QUESTION + " 보증 기간도 알려주세요.",
    QUESTION + " 그리고 일반 용지는 용지함에 최대 몇 장 들어가나요?",
    QUESTION + " 청소 주기도 알려주세요.",
])
def test_does_not_replace_other_faults_or_additional_questions(other):
    assert not requested(other, [MODEL])


@pytest.mark.parametrize("row,step", [
    (ROW.model_copy(update={"text": ROW.text.replace("관련 정보:", "참고:")}), STEP),
    (ROW.model_copy(update={"text": ROW.text.replace("용지함1", "용지함2")}), STEP),
    (ROW.model_copy(update={"section": ROW.section.replace(MODEL, "MFC-T930DW")}), STEP),
    (ROW, STEP.model_copy(update={"version": "other"})),
    (ROW, STEP.model_copy(update={"applicable_models": ["MFC-T930DW"]})),
    (ROW, STEP.model_copy(update={"section": "일반 유지보수 > 용지 공급 롤러 청소"})),
    (ROW, STEP.model_copy(update={"text": STEP.text.replace("마른 천", "젖은 천")})),
])
def test_refuses_crossed_missing_or_contradictory_sources(row, step):
    assert certify(QUESTION, [MODEL], [row], [row, step]) is None
