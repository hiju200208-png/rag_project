import pytest

from src.common.config import DOC_INKJET, metadata
from src.common.model_codes import extract
from src.common.schemas import Chunk
from src.generation import answer, manual_limits

INK, FIRST, SECOND = "DCP-T830DW", "MFC-L2805DW", "MFC-L2885DW"
GROUP = f"동보 전송 그룹당 최대 번호 한도는 {SECOND}와 {FIRST}에서 같은가요?"
MARGIN = f"{INK}로 봉투 인쇄 시 왼쪽의 인쇄 불가 영역은 몇 mm인가요?"
MEMO = f"{FIRST}에서 팩스 표지 메모는 몇 개까지 만들 수 있고 어느 번호에 저장하나요?"


def row(page, part, owners, text, kind, section):
    return Chunk(chunk_id=f"MAN-TEST#p{page}#{part:02}", document_id="MAN-TEST", pdf_page=page,
                 title="설명서", source_url="manual", version="2", collected_at="2026-11-26",
                 applicable_models=owners, section=section, text=text, chunk_type=kind)


EDGE_ROW = row(3, 1, [INK], "낱장 › 상단 1mm · 왼쪽 1mm\n봉투용지 › 상단 8mm · 왼쪽 4mm",
               "table_row", "용지 적재 > 인쇄 불가능 영역")
GROUP_ROWS = [row(7, i, [m], f"적용 가능한 모델 {m} › 최대 그룹 수 4 › 그룹 내 최대 개수: {count}",
                  "table_row", "팩스 번호 > 동보 전송 그룹 설정")
              for i, (m, count) in enumerate([(FIRST, 77), (SECOND, 88)], 1)]
MEMO_HEADING = "팩스 > 커버 페이지 메시지 생성"
INTRO = row(8, 1, [FIRST, SECOND], "송신 팩스에 추가할 사용자 지정 커버 페이지 메시지를 최대 2개까지 생성합니다.",
            "text", MEMO_HEADING)
PANEL = row(8, 2, [FIRST], "3. a 또는 b를 눌러 메모를 저장할 [7.] 또는 [8.] 옵션을 표시한 다음 OK를 누릅니다.",
            "procedure", MEMO_HEADING + " › " + FIRST)


def prove(question, ranked, corpus=()):
    return manual_limits.certify(question, extract(question), ranked, corpus)


def test_envelope_cell_is_bound_to_media_edge_unit_and_model():
    body, sources = prove(MARGIN, [EDGE_ROW])
    assert "4mm" in body and answer._claims_are_grounded(body, [INK], sources, question=MARGIN)
    assert prove(MARGIN, [EDGE_ROW.model_copy(update={"text": EDGE_ROW.text.replace("4mm", "4cm")})]) is None
    assert prove(MARGIN, [EDGE_ROW.model_copy(update={"applicable_models": [FIRST]})]) is None
    assert prove(MARGIN.replace("왼쪽", "상단과 왼쪽"), [EDGE_ROW]) is None
    assert prove(MARGIN, [EDGE_ROW.model_copy(update={"text": "낱장 › 왼쪽 4mm"})]) is None


def test_group_capacity_reads_the_number_column_for_each_model():
    body, sources = prove(GROUP, GROUP_ROWS)
    assert "88개" in body.splitlines()[0] and SECOND in body.splitlines()[0]
    assert "77개" in body.splitlines()[1] and FIRST in body.splitlines()[1]
    assert "다릅니다" in body and answer._claims_are_grounded(body, extract(GROUP), sources, question=GROUP)
    wrong_label = GROUP_ROWS[1].model_copy(update={"text": GROUP_ROWS[1].text.replace(SECOND, FIRST)})
    unlabeled = GROUP_ROWS[1].model_copy(update={"text": "적용 가능한 모델 › 4: 88"})
    for wrong in (wrong_label, unlabeled, GROUP_ROWS[1].model_copy(update={"version": "1"})):
        assert prove(GROUP, [GROUP_ROWS[0], wrong]) is None
    assert prove(GROUP, GROUP_ROWS[:1]) is None


def test_cover_memo_requires_both_the_explicit_limit_and_correct_panel():
    body, sources = prove(MEMO, [PANEL], [INTRO, PANEL])
    assert "최대 2개" in body and "[7.] 또는 [8.]" in body
    assert answer._claims_are_grounded(body, [FIRST], sources, question=MEMO)
    assert prove(MEMO, [PANEL], [INTRO.model_copy(update={"version": "1"})]) is None
    assert prove(MEMO, [PANEL], [INTRO.model_copy(update={"text": INTRO.text.replace("2개", "3개")})]) is None
    assert prove(MEMO, [PANEL.model_copy(update={"section": MEMO_HEADING + " › " + SECOND})], [INTRO]) is None


def test_memo_maximum_is_appended_only_to_a_matching_slot_answer():
    original = f"표지 메모 저장 위치는 [7.]와 [8.] 두 개입니다. [{PANEL.chunk_id}]"
    body, sources = manual_limits.repair(MEMO, [FIRST], original, [PANEL], [INTRO, PANEL])
    assert body.startswith(original + "\n") and "최대 2개" in body
    assert answer._claims_are_grounded(body, [FIRST], sources, question=MEMO)
    for wrong in (body, original.replace("[8.]", "[9.]"), original.replace("두 개", "3개"),
                  original.replace(PANEL.chunk_id, INTRO.chunk_id), original + " 다른 주장은 근거가 없습니다."):
        assert manual_limits.repair(MEMO, [FIRST], wrong, [PANEL], [PANEL, INTRO]) is None


@pytest.mark.parametrize("question", [MARGIN + " 그리고 용지는 몇 장 넣나요?", GROUP + " 그룹 수는 몇 개인가요?",
                                      MEMO + " 설정 경로도 알려주세요.", MARGIN.replace("봉투", "양면 봉투")])
def test_independent_questions_and_other_conditions_stay_out_of_scope(question):
    assert not manual_limits.requested(question, extract(question))


SCAN = f"{INK}의 일반적인 스캔 불가능 영역에서 상하·좌우 여백은 각각 몇 mm인가요?"


@pytest.fixture
def scan_sources():
    doc = next(d for d in metadata()["documents"] if d["document_id"] == DOC_INKJET)
    text = ("복사 › 상단·하단 9mm · 왼쪽·오른쪽 8mm\n스캔 › 상단·하단 1.5mm · 왼쪽·오른쪽 2mm\n"
            "팩스 › Letter › 왼쪽·오른쪽 7mm")
    intro = "응용 프로그램의 설정에 따라 다릅니다. 그림은 일반적인 스캔 불가능 영역을 보여줍니다."
    section = "문서 공급 > 스캔 불가능 영역"
    return tuple(row(12, i, [INK], content, kind, section).model_copy(update={
        "document_id": DOC_INKJET, "chunk_id": f"{DOC_INKJET}#p12#{i:02}",
        "version": doc["version"], "source_url": doc["source_url"],
    }) for i, (content, kind) in enumerate(((text, "table_row"), (intro, "text")), 1))


def test_scan_margins_read_only_scan_row_and_keep_general_qualification(scan_sources):
    body, proof = prove(SCAN, [], scan_sources)
    assert "상단·하단 각각 1.5mm, 왼쪽·오른쪽 각각 2mm" in body
    assert "응용 프로그램의 설정에 따라 다릅니다" in body
    assert proof == scan_sources and all(f"[{c.chunk_id}]" in body for c in proof)
    assert answer._claims_are_grounded(body, [INK], proof, question=SCAN)


def test_scan_margins_recognize_all_four_directions_as_one_word(scan_sources):
    question = f"{INK}로 문서를 스캔할 때 상하좌우 여백은 각각 얼마인가요?"
    assert prove(question, [], scan_sources) == prove(SCAN, [], scan_sources)


def test_scan_margins_require_both_axes_correct_units_and_same_qualified_edition(scan_sources):
    table, note = scan_sources
    for invalid in ("복사 › 상단·하단 3mm · 왼쪽·오른쪽 4mm", "스캔 › 왼쪽·오른쪽 2mm",
                    table.text.replace("1.5mm", "미상"), table.text.replace("2mm", "2cm"),
                    table.text + "\n스캔 › 상단·하단 3mm · 왼쪽·오른쪽 7mm"):
        assert prove(SCAN, [], [table.model_copy(update={"text": invalid}), note]) is None
    for update in ({"text": "특정 앱의 여백입니다."}, {"applicable_models": [FIRST]}, {"version": "other"},
                   {"pdf_page": 13, "chunk_id": f"{DOC_INKJET}#p13#03"}, {"source_url": "other"}):
        assert prove(SCAN, [], [table, note.model_copy(update=update)]) is None
    assert prove(SCAN, [], [c.model_copy(update={"version": "old"}) for c in scan_sources]) is None
    assert prove(SCAN.replace(INK, FIRST), [], [c.model_copy(update={"applicable_models": [FIRST]}) for c in scan_sources]) is None


@pytest.mark.parametrize("question", [
    SCAN.replace("일반적인", "A4 원고의"), SCAN.replace("일반적인", "Photoshop에서"),
    SCAN.replace("일반적인", "ADF로"), SCAN.replace("일반적인", "봉투 용지의"),
    SCAN + " 복사 여백도 알려주세요.", SCAN + " 저장 방법도 알려주세요.",
    SCAN.replace("상하·좌우", "상단"), SCAN.replace("좌우", "왼쪽"),
])
def test_scan_margins_exclude_qualified_media_apps_other_modes_and_incomplete_axes(question):
    assert not manual_limits.requested(question, extract(question))
