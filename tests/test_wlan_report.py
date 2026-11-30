import pytest

from src.common.config import metadata
from src.common.schemas import Candidate, Chunk, RetrievalResult, Status
from src.generation import answer, wlan_report
from src.retrieval import base
from tests.chunk_index import patch_chunk_index
from tests.test_generation_number_forms import scripted

MODEL = "HL-L2464DW"
OTHER = "MFC-L2885DW"
QUESTION = (f"{MODEL}에서 무선 설정이 실패하면 어떻게 다시 시도하나요? "
            "WLAN 보고서 인쇄 메뉴 경로와 인쇄되지 않을 때의 조치는 무엇인가요?")
HEADING = "네트워크 > WLAN 보고서 인쇄 › "


def row(doc, page, part, section, text, model, kind):
    return Chunk(chunk_id=f"{doc}#p{page}#{part:02}", document_id=doc, pdf_page=page,
                 title="테스트 문서", source_url=doc, version="1", collected_at="2026-11-26",
                 applicable_models=[model], section=section, text=text, chunk_type=kind)


GUIDE = row("QSG-TEST", 5, 1, "수동 무선 설정", "설정에 실패한 경우 Brother 제품과 무선 액세스 포인트 또는 "
            "라우터를 재시작하고 설정을 반복합니다.", MODEL, "text")
PANEL = row("MAN-TEST", 8, 1, HEADING + MODEL,
            "1. 메뉴를 누릅니다.\n2. a 또는 b를 눌러 [보고서 인쇄] 옵션을 표시한 다음 OK를 누릅니다.\n"
            "3. a 또는 b를 눌러 [WLAN 보고서] 옵션을 선택한 다음 OK를 누릅니다.\n"
            "4. 시작을 누릅니다. 제품에서 WLAN 보고서를 인쇄합니다.", MODEL, "procedure")
OTHER_PANEL = row("MAN-TEST", 8, 2, HEADING + OTHER, "WLAN 보고서가 인쇄되지 않으면 제품 오류를 확인하십시오. "
                  "오류가 없으면 1분 기다립니다.", OTHER, "procedure")


def test_wlan_answer_uses_the_requested_panel_and_keeps_its_scope():
    sources = [GUIDE, PANEL, OTHER_PANEL]
    text, evidence = wlan_report.certify(QUESTION, [MODEL], sources[:2], sources)
    assert evidence == (GUIDE, PANEL) and answer._claims_are_grounded(text, [MODEL], evidence, question=QUESTION)
    assert "재시작한 뒤 무선 설정을 다시 시도" in text and "[WLAN 보고서]" in text and "시작을 눌러" in text
    assert MODEL + "용" in text and OTHER not in text and "1분" not in text and "오류를 확인" not in text


def test_scope_note_requires_a_complete_target_section_and_separate_model_heading():
    more = OTHER_PANEL.model_copy(update={"applicable_models": [MODEL], "section": HEADING + MODEL})
    assert wlan_report.certify(QUESTION, [MODEL], [GUIDE, PANEL], [GUIDE, PANEL, more]) is None
    prior_edition = OTHER_PANEL.model_copy(update={"version": "0"})
    assert wlan_report.certify(QUESTION, [MODEL], [GUIDE, PANEL], [GUIDE, PANEL, prior_edition]) is None
    assert wlan_report.certify(QUESTION, [MODEL], [GUIDE, OTHER_PANEL], [GUIDE, PANEL, OTHER_PANEL]) is None


@pytest.mark.parametrize("extra", [" 그리고 토너의 무게는 얼마인가요?", " TS-01 오류 코드 의미는?", f" {OTHER}와 비교하세요."])
def test_unrelated_requests_and_other_models_do_not_receive_just_the_two_steps(extra):
    assert not wlan_report.requested(QUESTION + extra, [MODEL])


TOUCH = (f"{OTHER} 터치스크린에서 수동으로 네트워크를 찾는 메뉴와 WLAN 보고서 인쇄 경로를 알려주세요. "
         "화면이나 보고서가 없는데 실제 오류 코드를 알 수 있나요?")
MANUAL = next(d for d in metadata()["documents"] if d["document_id"] == "MAN-LASER-CVL2508")
QSG = next(d for d in metadata()["documents"] if d["document_id"] == "QSG-LASER-CVL2480")


def verified(doc, page, part, section, text, kind):
    return row(doc["document_id"], page, part, section, text, OTHER, kind).model_copy(
        update={"source_url": doc["source_url"], "version": doc["version"]})


ENTRY = verified(QSG, 8, 2, "설정 > 수동 무선 설정 › 터치스크린 모델의 경우",
                 "> [Wi-Fi 네트워크 찾기]를 누릅니다. 터치스크린 지침을 따르십시오.", "text")
PRINT = verified(MANUAL, 60, 3, "네트워크 > WLAN 보고서 인쇄 › " + OTHER,
                 "1. [설정] > [모든 설정] > [보고서 인쇄] > [WLAN 보고서]를 누릅니다.\n"
                 "2. [예]을 누릅니다. 제품에서 WLAN 보고서를 인쇄합니다.", "procedure")
CODE = verified(MANUAL, 60, 1, "네트워크 > WLAN 보고서 인쇄",
                "무선 연결이 실패하면 인쇄된 보고서에서 오류 코드를 확인하십시오.", "text")


@pytest.mark.parametrize("draft", ["INSUFFICIENT_EVIDENCE", f"네트워크 > WLAN 보고서 인쇄입니다. [{CODE.chunk_id}]"])
def test_touchscreen_setup_returns_the_model_specific_device_controls(monkeypatch, draft):
    sources = [CODE, ENTRY, PRINT]
    patch_chunk_index(monkeypatch, sources)
    monkeypatch.setattr(base, "retrieve", lambda *a, **kw: RetrievalResult(
        method="B_hybrid", query=TOUCH, filter_models=[OTHER],
        candidates=[Candidate(chunk_id=c.chunk_id, rank=i, score=1/i) for i, c in enumerate(sources, 1)]))
    monkeypatch.setattr(base, "get_chunks", lambda ids: [c for c in sources if c.chunk_id in ids])
    calls = scripted(monkeypatch, answer.LlmReply(draft, 13, 7))
    result = answer.answer(TOUCH)
    assert len(calls) == 1 and result.metrics.retry_count == 0 and result.status == Status.PARTIAL
    assert "[Wi-Fi 네트워크 찾기]를 누르고 화면 지침" in result.answer
    assert "[설정] > [모든 설정] > [보고서 인쇄] > [WLAN 보고서]를 누른 뒤 [예]" in result.answer
    assert "인쇄된 WLAN 보고서에서 오류 코드" in result.answer and "특정할 수 없습니다" in result.answer
    assert "Wi-Fi 상태 아이콘" not in result.answer  # Unknown layout on this synthetic page.
    assert all(f"[{c.chunk_id}]" in result.answer for c in sources)
    assert {(c.document_id, c.pdf_page) for c in result.citations} == {
        (ENTRY.document_id, ENTRY.pdf_page), (PRINT.document_id, PRINT.pdf_page)}


@pytest.mark.parametrize("change", [
    {"section": "수동 무선 설정 › LCD 모델의 경우"}, {"applicable_models": [MODEL]},
    {"source_url": "https://example.invalid"}, {"version": "other"}, {"pdf_page_end": 10},
])
def test_touchscreen_cannot_use_a_different_panel_or_edition(change):
    assert wlan_report.touchscreen_setup(TOUCH, [OTHER], [ENTRY.model_copy(update=change), PRINT, CODE]) is None


def test_touchscreen_requires_the_right_procedure_and_does_not_diagnose_supplied_codes():
    for rows in ([ENTRY, CODE], [ENTRY, PRINT, CODE, PRINT],
                 [ENTRY, PRINT.model_copy(update={"section": PRINT.section.replace(OTHER, MODEL)}), CODE],
                 [ENTRY, PRINT.model_copy(update={"text": PRINT.text.replace("[예]", "[아니요]")}), CODE]):
        assert wlan_report.touchscreen_setup(TOUCH, [OTHER], rows) is None
    for q in [TOUCH + " TS-07은 무슨 뜻인가요?", TOUCH + " 연결 암호도 알려 주세요.",
              TOUCH.replace("화면이나 보고서가 없는데", "화면에 표시된 TS-08이"),
              TOUCH.replace(OTHER, MODEL)]:
        assert wlan_report.touchscreen_setup(q, [OTHER], [ENTRY, PRINT, CODE]) is None
