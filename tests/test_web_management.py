import pytest

from src.common.schemas import Chunk
from src.generation.web_management import certify, requested

MODEL = "MFC-T930DW"
Q = f"{MODEL}의 Mac용 BRAdmin Light와 EWS, 권장 브라우저 및 주소, 기본 암호를 확인하는 위치를 알려주세요."
SECTION = "제품 설정 > 웹 기반 관리 액세스"
BROWSER = "다음 웹 브라우저의 최신 버전을 사용하는 것이 좋습니다.\n- Mac의 경우 Firefox, Safari"
PASSWORD = "기본 암호는 제품 뒷면에 있으며 “Pwd”로 표시되어 있습니다. 네트워크 구성 보고서에서 기본 암호를 확인할 수 있습니다."
ADDRESS = ("브라우저의 주소 표시줄에 “https://machine’s IP address”(여기서 “machine’s IP address”는 제품의 IP 주소)를 입력합니다. "
           "제품의 IP 주소는 네트워크 구성 보고서에서 확인할 수 있습니다.")


def source(doc, page, section, kind, text):
    return Chunk(chunk_id=f"{doc}#p{page}#01", document_id=doc, document_type="pdf", pdf_page=page,
                 applicable_models=[MODEL], text=text, section=section, title="기술 자료", source_url=f"https://example.invalid/{doc}",
                 version="1", collected_at="2026-01-01", chunk_type=kind)


NOTE = source("BRO-TEST", 2, "제품 브로슈어 각주 (v)", "footnote", "(v) Mac과 Linux에서는 미지원.")
ROW = source("BRO-TEST", 3, "사양표 › 관리 도구", "table_row",
             f"관리 도구: BRAdmin Light , EWS\n[각주 v: 같은 브로슈어 PDF 2쪽, {NOTE.chunk_id}]")
INFO = source("MAN-TEST", 19, SECTION, "text", f"{BROWSER}\n{PASSWORD}")
STEPS = source("MAN-TEST", 20, SECTION + " › 웹 브라우저에서 시작", "procedure", ADDRESS)


def test_extends_ranked_web_access_instructions_with_the_exact_printed_note():
    text, cited = certify(Q, [MODEL], [STEPS, INFO, ROW], [NOTE])
    assert cited == [ROW, NOTE, INFO, STEPS]
    first, browsers, address, password = text.splitlines()
    assert "BRAdmin Light" in first and "지원되지 않습니다" in first
    assert ROW.chunk_id in first and NOTE.chunk_id in first
    assert "Firefox, Safari" in browsers and "EWS" in browsers and INFO.chunk_id in browsers
    assert "https://" in address and STEPS.chunk_id in address and "구성 보고서" in address
    assert "Pwd" in password and "구성 보고서" in password and INFO.chunk_id in password


def test_same_page_inline_note_can_prove_the_platform_scope():
    row = ROW.model_copy(update={"text": "관리 도구: BRAdmin Light , EWS\n[각주 iii] Mac과 Linux에서는 미지원."})
    assert certify(Q, [MODEL], [STEPS, INFO, row], [])[1] == [row, INFO, STEPS]


@pytest.mark.parametrize("change", [
    {"text": "(vi) Mac과 Linux에서는 미지원."}, {"text": "(v) Linux에서는 미지원."},
    {"document_type": "html"}, {"applicable_models": ["DCP-T830DW"]},
    {"source_url": "https://example.invalid/another"}, {"version": "old"},
])
def test_a_note_must_be_linked_to_the_correct_edition_model_and_platform(change):
    assert certify(Q, [MODEL], [STEPS, INFO, ROW], [NOTE.model_copy(update=change)]) is None


@pytest.mark.parametrize("fields", [
    {"section": "클라우드 서비스 › 웹 브라우저에서 시작"}, {"document_id": "MAN-SIBLING"},
    {"version": "another"}, {"text": ADDRESS.replace("https://", "http://")},
    {"text": ADDRESS.replace("구성 보고서", "설정 메뉴")},
])
def test_the_model_manual_must_prove_the_address_and_ip_lookup(fields):
    assert certify(Q, [MODEL], [STEPS.model_copy(update=fields), INFO, ROW], [NOTE]) is None


def test_missing_browser_recommendations_cannot_certify_the_alternative():
    info = INFO.model_copy(update={"text": INFO.text.replace("- Mac의 경우", "- Linux의 경우")})
    assert certify(Q, [MODEL], [STEPS, info, ROW], [NOTE]) is None


@pytest.mark.parametrize("question", [
    Q.replace("Mac", "Windows"), Q + " 펌웨어 업데이트도 안내해 주세요.",
    Q + " DCP-T830DW와 비교해 주세요.", Q.replace("확인하는 위치", "재설정하는 방법"),
    Q.replace("기본 암호를 확인하는 위치", "기본 암호 값"), Q + " 접속 비용은 얼마인가요?",
    Q + " 제품 무게도요.", Q + " 10대가 접속할 수 있나요?", Q + " 비밀번호가 무엇인가요?",
])
def test_extra_or_other_management_tasks_fall_back(question):
    assert not requested(question, [MODEL])
