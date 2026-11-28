"""The troubleshooting link must resolve to one complete procedure for the requested model."""
import pytest

from src.common.schemas import Chunk
from src.generation.platen_cleaning import certify, requested


MODEL = "DCP-T830DW"
DOC = "MAN-INKJET-CVT830"
HEADING = "제품의 프린터 평압 청소"
QUESTION = (f"{MODEL}의 하단에 얼룩이 남습니다. 지지 플랩을 펼쳤고 공급 롤러를 닦았습니다. "
            "다음 청소 절차와 접촉 금지 부위는 무엇입니까?")


def row(page, kind, section, text, models=(MODEL,)):
    return Chunk(chunk_id=f"{DOC}#p{page}#01", document_id=DOC, document_type="pdf", pdf_page=page,
                 chunk_type=kind, section=section, text=text, applicable_models=list(models),
                 source_url="https://example.invalid/manual", title="공개 설명서", version="1", collected_at="2026-01-01")


SYMPTOM = row(1,"table_row","문제 해결 > 인쇄 품질 문제",
              "페이지 하단에 얼룩이 나타납니다.: 프린터 평압에 잉크가 묻지 않았는지 확인하십시오. "
              f"→ 관련 정보: {HEADING} 지지 플랩을 확인하십시오. 공급 롤러를 확인하십시오.")
WARNING = row(21,"text",f"유지보수 > {HEADING}","[경고] 프린터 평판을 청소하기 전에 플러그를 뽑아야 감전되지 않습니다.")
STEPS = row(22,"procedure",f"유지보수 > {HEADING} › {MODEL}/DCP-T835DW",
            "1. 플러그를 뽑습니다.\n2. 양손으로 스캐너 커버를 들어올립니다.\n"
            "3. 보풀이 없는 마른 천으로 프린터 플래튼과 주변을 청소합니다.\n"
            "[중요] 얇은 플라스틱 인코더 스트립을 만지지 마십시오.\n"
            "4. 스캐너 커버를 서서히 닫습니다.\n5. 전원 코드를 다시 연결합니다.")
REFUSAL = {"INSUFFICIENT_EVIDENCE"}


def test_uses_all_three_pages_preserves_order_and_correct_answer():
    assert requested(QUESTION, [MODEL])
    plan = certify(MODEL, [SYMPTOM], [STEPS,WARNING,SYMPTOM])
    text = plan.repair("INSUFFICIENT_EVIDENCE", REFUSAL)
    assert text.count(f"[{STEPS.chunk_id}]") == 6
    assert text.index("플러그") < text.index("양손") < text.index("마른 천") < text.index("스트립") < text.index("다시 연결")
    assert f"[{SYMPTOM.chunk_id}]" in text and f"[{WARNING.chunk_id}]" in text
    assert plan.repair(text, REFUSAL) == text


def test_replaces_unfounded_head_warning_without_erasing_valid_diagnosis():
    plan = certify(MODEL, [SYMPTOM], [STEPS,WARNING])
    diagnosis = f"평압의 잉크 오염부터 확인하십시오. [{SYMPTOM.chunk_id}]"
    partial = diagnosis + "\n평압 청소 방법은 확인할 근거가 없습니다.\n프린트 헤드를 만지지 마십시오."
    text = plan.repair(partial, REFUSAL)
    assert text.splitlines()[0] == diagnosis and "헤드" not in text and "인코더" in text
    different = partial + "\n추가로 종이 조정대를 점검하십시오."
    assert plan.repair(different, REFUSAL) == different


@pytest.mark.parametrize("source,changes", [
    (SYMPTOM, {"text":SYMPTOM.text.replace(HEADING, "용지 공급 롤러 청소")}),
    (SYMPTOM, {"text":SYMPTOM.text.replace("하단", "상단")}),
    (SYMPTOM, {"text":SYMPTOM.text.replace("하단", "자동 양면 인쇄 시 페이지 하단")}),
    (WARNING, {"text":WARNING.text.replace("뽑아야 감전되지 않", "연결합니다. 감전됩")}),
    (STEPS, {"applicable_models":["DCP-T530DW"]}), (STEPS, {"section":STEPS.section.replace(MODEL, "DCP-T530DW")}),
    (STEPS, {"text":STEPS.text.replace("5.", "6.")}), (STEPS, {"pdf_page_end":99}),
    (STEPS, {"text":STEPS.text.replace("만지지 마십시오", "만지십시오")}),
    (STEPS, {"text":STEPS.text.replace("마른 천", "젖은 천")}),
])
def test_bad_links_scope_missing_safety_and_discontinuous_steps_are_rejected(source, changes):
    changed = source.model_copy(update=changes)
    rows = [changed if c is source else c for c in (SYMPTOM,WARNING,STEPS)]
    assert certify(MODEL, rows[:1], rows) is None


def test_missing_or_duplicate_evidence_is_rejected():
    assert certify(MODEL, [], [SYMPTOM,WARNING,STEPS]) is None
    assert certify(MODEL, [SYMPTOM], [STEPS]) is None
    assert certify(MODEL, [SYMPTOM], [WARNING,STEPS,STEPS.model_copy(update={"chunk_id":f"{DOC}#p22#02"})]) is None


@pytest.mark.parametrize("other", [QUESTION.replace("닦았습니다", "청소하지 않았습니다"), QUESTION.replace("하단", "양면 하단"),
                                   QUESTION + " 프린트 헤드 청소 방법도 알려주세요.", QUESTION + " MFC-T930DW도 같은가요?"])
def test_other_conditions_do_not_replace_generations(other):
    assert not requested(other, [MODEL])
