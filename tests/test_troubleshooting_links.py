from dataclasses import dataclass, replace

import pytest

from src.generation.troubleshooting_links import extend
from src.retrieval.corpus import ChunkStore


@dataclass
class Source:
    chunk_id: str
    pdf_page: int
    section: str
    text: str
    document_id: str = "MAN-SAMPLE"
    applicable_models: tuple = ("MODEL-A",)
    chunk_type: str = "table_row"


QUESTION = "화면에 [절단기 3 경고]가 뜹니다. 원인과 점검 방법은?"
HEADER = "[Cutter 3 (절단기 3)] [Blade 3 (칼날 3)]: "
SECTION = "문제 해결 > 제어부 메시지 › 모델 A"


@pytest.fixture
def rows():
    anchor = Source("diagnosis", 15, "문제 해결 > 자재 처리",
                    "회전이 멈춤: → 관련 정보: 제어부 메시지 설명을 확인합니다. → 관련 정보: 칼날 닦기")
    seed = Source("first", 20, SECTION, HEADER + "덮개가 열렸습니다.")
    continuation = Source("next", 21, SECTION, HEADER + "분진을 제거합니다. → 관련 정보: 칼날 닦기")
    action = Source("remedy", 40, "정비 > 칼날 닦기", "마른 천을 사용합니다.", chunk_type="procedure")
    return anchor, seed, continuation, action


def select(rows, *, extra=(), cap=2, question=QUESTION, models=("MODEL-A",)):
    store = ChunkStore([*rows, *extra])
    return extend(question, models, [rows[1]], [rows[0]], store, cap)


def test_selects_unique_adjacent_lcd_row_linked_by_the_diagnosis(rows):
    assert select(rows) == [rows[0], rows[2]]
    assert select(rows, cap=1) == [rows[0]]
    assert select(rows, models=("MODEL-A", "MODEL-B")) == [rows[0]]
    assert select(rows, question=QUESTION.replace("절단기 3", "절단기 4")) == [rows[0]]
    assert select(rows, question=QUESTION.replace("절단기 3", "팬 3")) == [rows[0]]


@pytest.mark.parametrize("index,changes", [
    (0, {"text": "회전이 멈춤: → 관련 정보: 제어부 메시지\n다른 문제: → 관련 정보: 칼날 닦기"}),
    (0, {"text": "회전이 멈춤: → 관련 정보: 제어부 메시지 → 관련 정보: 창 닦기"}),
    (1, {"applicable_models": ("MODEL-B",)}),
    (2, {"applicable_models": ("MODEL-B",)}),
    (2, {"document_id": "MAN-OTHER"}),
    (2, {"section": "별도 절 > 제어부 메시지 › 모델 A"}),
    (2, {"pdf_page": 22}),
    (2, {"text": "[Cutter 3 (절단기 3)]: 분진을 제거합니다. → 관련 정보: 칼날 닦기"}),
    (2, {"text": HEADER + "발열을 확인합니다. → 관련 정보: 칼날 닦기 도구"}),
    (3, {"section": "정비 > 별도 장치 청소"}),
])
def test_requires_model_header_both_links_and_page_continuation(rows, index, changes):
    changed = list(rows)
    changed[index] = replace(changed[index], **changes)
    assert select(changed) == [changed[0]]


def test_ambiguous_continuation_and_longer_reference_title(rows):
    assert select(rows, extra=[replace(rows[2], chunk_id="duplicate")]) == [rows[0]]
    anchor = replace(rows[0], text=rows[0].text + " 도구")
    longer_title = replace(rows[3], chunk_id="tools", section="정비 > 칼날 닦기 도구")
    assert select([anchor, *rows[1:]], extra=[longer_title]) == [anchor]
