"""One-sheet input and output handling must come from the same applicable manual."""
import pytest

from src.common.schemas import Chunk
from src.generation.label_feeding import certify, requested


MODEL = "DCP-L2605DW"
PROCEDURE = "용지 적재 > 수동 공급 슬롯을 사용하여 두꺼운 용지와 라벨 적재 및 인쇄"
SPECS = "부록 > 사양 › 인쇄 용지 사양"
QUESTION = f"{MODEL} 라벨을 인쇄할 때 한 번에 몇 장을 넣고, 출력 후 언제 꺼내나요?"


def chunk(page, index, section, kind, text):
    return Chunk(document_id="MAN-LASER-CVL2508", chunk_id=f"MAN-LASER-CVL2508#p{page}#{index:02}",
                 pdf_page=page, applicable_models=[MODEL], title="레이저 설명서", section=section,
                 source_url="https://example.invalid/printers/manual", version="1", collected_at="2026-01-01",
                 chunk_type=kind, text=text)


LOAD = chunk(44, 1, PROCEDURE, "procedure",
             "1. 제품의 후면 커버를 엽니다(페이스업 배지용지함).\n2. 제품 앞면에서 수동 공급 슬롯 커버를 엽니다.\n"
             "4. 양손을 사용하여 한 장의 용지를 넣습니다. 용지의 인쇄면이 위로 향하도록 수동 공급 슬롯에 적재합니다.\n"
             "수동 공급 슬롯에 한 번에 2매 이상 용지를 넣지 마십시오.")
SEQUENCE = chunk(45, 1, PROCEDURE, "procedure",
                 "6. 인쇄된 페이지가 제품 뒤쪽으로 출력된 후에 수동 공급 슬롯에 다음 용지를 넣습니다.")
TABLE = chunk(625, 1, SPECS, "table_row",
              "용지 입력 › 용지함 (표준) › 최대 용지 용량: 250매\n"
              "용지 입력 › 수동 급지 슬롯 › 용지 유형: 일반 용지, 라벨 용지, 봉투용지\n"
              "용지 입력 › 수동 급지 슬롯 › 최대 용지 용량: 한 번에 한 장씩")
NOTE = chunk(625, 2, SPECS, "text",
             "2 라벨의 경우 얼룩이 지는 것을 방지하려면 인쇄된 페이지가 제품에서 배출된 즉시 배지용지함에서 꺼내는 것이 좋습니다.")
SOURCES = [LOAD, SEQUENCE, TABLE, NOTE]
FACE = f"라벨의 인쇄면을 위로 하여 수동 공급 슬롯에 넣습니다. [{LOAD.chunk_id}]"
REMOVAL = f"얼룩을 방지하려면 출력물을 배지용지함에서 즉시 꺼내세요. [{NOTE.chunk_id}]"


def test_augments_only_unanswered_steps_and_binds_three_physical_pages():
    assert requested(QUESTION, [MODEL])
    plan = certify(MODEL, [LOAD], reversed(SOURCES))
    draft = FACE + "\n" + REMOVAL
    result = plan.repair(draft)
    assert draft in result
    assert f"수동 급지 슬롯에 한 번에 한 장씩 넣습니다. [{LOAD.chunk_id}] [{TABLE.chunk_id}]" in result
    assert f"제품 뒤쪽으로 출력된 후에 수동 공급 슬롯에 다음 용지를 넣습니다. [{SEQUENCE.chunk_id}]" in result
    assert result.count(f"[{NOTE.chunk_id}]") == 1
    assert plan.repair(result) == result
    from_face = plan.repair(FACE)
    assert f"배출된 즉시 배지용지함에서 꺼내는 것이 좋습니다. [{NOTE.chunk_id}]" in from_face
    assert plan.repair(from_face) == from_face


def test_already_complete_answer_is_byte_identical():
    draft = (f"수동 급지 슬롯에 라벨 용지를 한 장씩 넣으세요. [{LOAD.chunk_id}]\r\n"
             f"{FACE}\r\n뒤쪽으로 배출되면 다음 장을 넣으세요. [{SEQUENCE.chunk_id}]\r\n{REMOVAL}\r\n")
    assert certify(MODEL, [LOAD], SOURCES).repair(draft) == draft


@pytest.mark.parametrize(("index", "updates"), [
    (0, {"applicable_models":["DCP-T830DW"]}),
    (1, {"version":"2"}),
    (1, {"text": SEQUENCE.text.replace("출력된 후에", "출력되기 전에")}),
    (2, {"text": TABLE.text.replace("라벨 용지, ", "")}),
    (2, {"text": TABLE.text.replace("한 번에 한 장씩", "최대 20매")}),
    (2, {"text": TABLE.text + "\n용지 입력 › 수동 급지 슬롯 › 최대 용지 용량: 5매"}),
    (3, {"text": NOTE.text.replace("라벨의 경우", "봉투의 경우")}),
    (3, {"source_url":"https://example.invalid/another-manual"}),
])
def test_conflicting_or_foreign_sources_disable_completion(index, updates):
    changed = SOURCES.copy()
    changed[index] = changed[index].model_copy(update=updates)
    assert certify(MODEL, changed[:1], changed) is None


@pytest.mark.parametrize("extra", [
    "수동 급지 슬롯에 한 장씩 넣지 말고 넣을 용지를 모으세요.",
    "용지 두 장을 수동 급지 슬롯에 넣습니다.",
    "이 라벨은 일반 용지함에 넣습니다.",
    "라벨이 배출되기 전에 다음 장을 넣습니다.",
    "다음 장은 배출되기 전에 넣습니다.",
    "얼룩이 생길 수 있으니 즉시 꺼내면 안 됩니다.",
    "봉투를 함께 넣습니다.",
    "DCP-T830DW의 후면 슬롯을 사용합니다.",
])
def test_does_not_stack_advice_on_conflicting_instructions(extra):
    draft = FACE + f"\n{extra} [{LOAD.chunk_id}]"
    assert certify(MODEL, [LOAD], SOURCES).repair(draft) == draft


@pytest.mark.parametrize("question", [
    QUESTION.replace("라벨", "봉투"), QUESTION + " 잉크젯 DCP-T830DW와 비교해 주세요.",
    QUESTION.replace("라벨", "라벨과 엽서"), QUESTION.replace("라벨", "라벨 말고 일반 용지"),
    QUESTION.replace(MODEL, "MFC-L2805DW"), QUESTION.replace("출력 후 언제 꺼내나요?", "평량은 얼마인가요?"),
])
def test_scope_respects_media_model_and_requested_operation(question):
    assert not requested(question, [MODEL])
