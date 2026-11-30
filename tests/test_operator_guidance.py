"""Connect the troubleshooting finding to the applicable detailed manual procedure."""
import pytest

from src.common.schemas import Chunk
from src.generation.operator_guidance import repair, requested

M = "MFC-L2805DW"


def chunk(page, section, text, kind="text", model=M, doc="MAN-EXAMPLE"):
    return Chunk(chunk_id=f"{doc}#p{page}#01", document_id=doc, pdf_page=page,
                 applicable_models=[model], product_line="laser_mono", title="장치 설명서",
                 version="2", source_url="https://example.invalid/source", collected_at="2026-01-01",
                 text=text, chunk_type=kind, section=section)


def ref(c):
    return f"[{c.chunk_id}]"


FAX = chunk(22,"사양 › PC 팩스","PC 팩스: 수신 : Windows 전용 송신 : Windows, Linux (LPR/CUPS PC-FAX Send Driver)",
            "table_row",doc="BRO-EXAMPLE")
AIR = chunk(33,"AirPrint > AirPrint를 사용하여 팩스 송신(macOS)",
            "AirPrint는 흑백 팩스 문서만 지원합니다. 프린터 목록에서 이름에 - Fax가 있는 모델을 선택합니다.",
            "procedure")
FQ = f"{M} 맥과 Linux의 팩스 송수신 방법은?"
FD = f"Windows에서 수신할 수 있습니다. {ref(FAX)}\nMac에서는 송신이 지원되지 않습니다. {ref(FAX)}"


def test_mac_send_and_receive_are_distinct_and_other_platforms_are_preserved():
    text, sources = repair(FQ,[M],FD,[FAX],[FAX,AIR])
    assert text.splitlines()[0] == FD.splitlines()[0] and "Mac에서는 AirPrint로 흑백 팩스" in text
    assert "Mac에서 PC 팩스 수신은 지원하지 않습니다." in text and ref(AIR) in text
    assert sources == [FAX,AIR]


def test_a_mixed_platform_sentence_cannot_lose_other_platforms_findings():
    draft = f"Windows와 Linux에서는 송신할 수 있지만 Mac은 송신이 지원되지 않습니다. {ref(FAX)}"
    assert repair(FQ,[M],draft,[FAX],[FAX,AIR]) is None


def test_replacing_an_incomplete_display_line_cannot_drop_its_rated_print_speed():
    setting = chunk(12,QUIET.section+" › "+M,
                    "1. 메뉴을 누릅니다. [General Setup (일반 설정)] OK를 누릅니다. "
                    "[Ecology (환경보호)] OK를 누릅니다. [Quiet Mode (저소음 모드)] OK를 누릅니다. "
                    "[On (설정)] 또는 [Off (해제)] OK를 누릅니다. 중지/나가기을 누릅니다.","procedure")
    speed = chunk(6,"인쇄 기능 › 인쇄 속도(ESAT)","인쇄 속도(ESAT): 최대 18 ipm(흑백)","table_row",doc="BRO-SAMPLE")
    display = chunk(5,"일반 › 디스플레이","디스플레이: 한 줄 LCD(영문 12자)","table_row",doc="BRO-SAMPLE")
    question = f"{M}의 조용한 인쇄 속도에 대한 설정을 끄는 방법과 디스플레이 사양은?"
    draft = (f"디스플레이는 1열 LCD이고 인쇄 속도는 18 ipm입니다. {ref(speed)}\n"
             f"설정 > 일반 설정에서 해제합니다. {ref(QUIET)}")
    assert repair(question,[M],draft,[QUIET,speed],[QUIET,setting,speed,display]) is None


@pytest.mark.parametrize("air", [AIR.model_copy(update={"applicable_models":["DCP-L2640DW"]}),
                                 AIR.model_copy(update={"section":"AirPrint 인쇄"}),
                                 AIR.model_copy(update={"text":"Mac에서 인쇄합니다."})])
def test_an_airprint_printing_or_sibling_model_chunk_cannot_prove_fax_sending(air):
    assert repair(FQ,[M],FD,[FAX],[FAX,air]) is None


QUIET = chunk(22, "설정 > 인쇄 소음 감소","정숙 모드를 켜면 인쇄 속도가 느려집니다. 출고 시 해제입니다.")
PATH = chunk(22, QUIET.section+" › "+M,
             "1. 메뉴을 누릅니다.\n2. [일반 설정] OK를 누릅니다.\n3. [환경보호] OK를 누릅니다.\n"
             "4. [저소음 모드] OK를 누릅니다.\n5. [설정] 또는 [해제] OK를 누릅니다.\n6. 중지/나가기을 누릅니다.",
             "procedure").model_copy(update={"chunk_id":"MAN-EXAMPLE#p22#02"})


def test_quiet_mode_path_must_match_the_menu_and_its_edition():
    q,d = f"{M} 조용해진 인쇄 속도를 위해 모드를 끄려면?", f"설정 > 일반 설정에서 해제하십시오. {ref(QUIET)}"
    result,_ = repair(q,[M],d,[QUIET],[QUIET,PATH])
    assert "메뉴 > 일반 설정 > 환경보호 > 저소음 모드 > 해제" in result and ref(PATH) in result
    assert repair(q,[M],d,[QUIET],[QUIET,PATH.model_copy(update={"version":"이전 판"})]) is None
    assert repair(q,[M],d,[QUIET],[QUIET,PATH.model_copy(update={"text":PATH.text.replace("환경보호","전송")})]) is None


FEED = chunk(52,"문서 공급 > 자동 문서 공급장치(ADF)에 문서를 넣습니다.","ADF는 여러 페이지를 보관할 수 있으며 각 페이지를 개별 급지합니다.")
FAXSIZE = chunk(3,"사양 › 최대 팩스 크기","최대 팩스 크기: A4, LTR, LEGAL(ADF 사용 시)","table_row",doc="BRO-EXAMPLE")
LIMIT = chunk(52,FEED.section,"1 300mm보다 큰 문서는 한 번에 한 페이지만 급지해야 합니다.\n"
              "1. ADF 문서 지지대(1)를 들어 펼칩니다.\n2. 용지 가이드(1)를 문서 크기에 맞춰 조정합니다.\n"
              "3. 공급 롤러에 닿는 느낌이 들고 LCD에 [ADF Ready (ADF 준비)]가 표시될 때까지 "
              "인쇄 면이 아래를 향하도록 하여 상단 가장자리부터 ADF에 문서를 넣습니다.").model_copy(update={"chunk_id":"MAN-EXAMPLE#p52#02"})
LEGAL = chunk(44,"용지 사양 > 각 작업에 맞는 용지 종류 및 용지 크기","낱장 › Legal › 215.9 x 355.6mm › 예","table_row")


def test_document_length_is_compared_to_the_footnote_before_advising_one_sheet():
    q = f"{M}의 ADF에 Legal 팩스 문서를 한꺼번에 넣습니까?"
    d = f"Legal은 ADF를 사용하십시오. {ref(FAXSIZE)} {ref(FEED)}"
    chosen = [FEED, FAXSIZE]
    text,_ = repair(q,[M],d,chosen,[*chosen,LEGAL,LIMIT])
    assert "300mm" in text and "355.6mm" in text and "한 장씩" in text and "인쇄면이 아래" in text
    limit = LIMIT.model_copy(update={"text":LIMIT.text.replace("300mm","360mm")})
    assert repair(q,[M],d,chosen,[*chosen,LEGAL,limit]) is None
    assert not requested(q.replace("Legal","Mexico Legal"),[M])


ISSUE = chunk(41,"문제 해결 > 인쇄 품질 문제","광택 사진 용지 사용 시 잉크가 얼룩지거나 축축합니다. 광택면(인쇄면)이 아래로 향하도록 합니다.","table_row")
PAPER = chunk(10,"용지 크기 및 용지 유형 변경 › "+M,
              "1. 메뉴을 누릅니다. [General Setup (일반 설정)] [Paper Type (용지 종류)] "
              "[Brother BP71] 또는 [Other Glossy (기타 광택)]를 선택합니다. OK를 누릅니다. 각 용지를 즉시 꺼내어 번짐을 막습니다.","procedure")


def test_glossy_control_uses_the_supported_paper_options_and_immediate_removal():
    q,d = f"{M}에서 광택지의 축축한 잉크를 막으려면 어떤 메뉴 설정을 써야 하나요?", f"제어판에서 광택지를 설정하세요. {ref(ISSUE)}"
    text,_ = repair(q,[M],d,[ISSUE],[ISSUE,PAPER])
    assert "General Setup > Paper Type" in text and "Other Glossy" in text and "즉시 꺼냅니다" in text
    assert repair(q,[M],d,[ISSUE],[ISSUE,PAPER.model_copy(update={"text":PAPER.text.replace("Other Glossy","표준")})]) is None


DRIVER = chunk(32, "인쇄 > 용지 양면에 인쇄(Windows)",
               "자동 양면 인쇄 기능 사용 시 A4 크기 용지를 선택합니다.", "procedure")
MEDIA = chunk(186, "부록 > 사양 › 인쇄 용지 사양",
             "용지 입력 › 용지함 › 용지 크기: A4, Letter\n양면 › 자동 양면 인쇄 › 용지 크기: A4", "table_row")
DUPLEX_Q = f"{M} Windows 드라이버에서 Letter 용지의 자동 양면 인쇄 옵션을 고르면 어떻게 되나요?"
SIZE_LINE = f"- 자동 양면 인쇄는 A4 용지를 선택해야 하므로 Letter에는 사용할 수 없습니다. {ref(DRIVER)}"


def test_duplex_adds_only_the_size_reference_preserving_the_manual_driver_procedure():
    manual_mode = f"- 수동 양면은 짝수 페이지를 먼저 인쇄하고 용지를 다시 넣습니다. {ref(DRIVER)}"
    draft = SIZE_LINE + "\r\n" + manual_mode + "\r\n"
    body, sources = repair(DUPLEX_Q, [M], draft, [DRIVER], [DRIVER, MEDIA])
    assert body == draft.replace(ref(DRIVER), ref(DRIVER) + " " + ref(MEDIA), 1)
    assert sources == [DRIVER, MEDIA]
    assert repair(DUPLEX_Q, [M], body, sources, sources) is None


@pytest.mark.parametrize("bad_spec", [
    MEDIA.model_copy(update={"version": "이전 판"}),
    MEDIA.model_copy(update={"applicable_models": ["MFC-L2885DW"]}),
    MEDIA.model_copy(update={"text": "용지 입력 › 용지함 › 용지 크기: A4"}),
    MEDIA.model_copy(update={"text": MEDIA.text + ", Letter"}),
    MEDIA.model_copy(update={"text": MEDIA.text + "\n양면 › 자동 양면 인쇄 › 용지 크기: Legal"}),
])
def test_duplex_driver_requires_one_matching_model_and_edition_size_cell(bad_spec):
    assert repair(DUPLEX_Q, [M], SIZE_LINE, [DRIVER], [DRIVER, bad_spec]) is None


def test_duplex_size_cannot_cite_different_content_with_the_same_chunk_id():
    stale = MEDIA.model_copy(update={"text": MEDIA.text.replace("크기: A4", "크기: A5")})
    assert repair(DUPLEX_Q, [M], SIZE_LINE, [DRIVER, stale], [DRIVER, MEDIA]) is None


@pytest.mark.parametrize("draft", [
    SIZE_LINE.replace("자동 양면 인쇄", "수동 양면 인쇄"),
    SIZE_LINE.replace("A4 용지를 선택해야 하므로", "A4를 선택할 필요가 없으므로"),
    SIZE_LINE.replace("사용할 수 없습니다", "사용할 수 있습니다"),
    "MFC-L2885DW의 " + SIZE_LINE,
])
def test_duplex_size_reference_cannot_support_a_different_claim_or_owner(draft):
    assert repair(DUPLEX_Q, [M], draft, [DRIVER], [DRIVER, MEDIA]) is None


FAX_OWNER = "MFC-T930DW"
VOIP_Q = f"{FAX_OWNER}에서 팩스 [분리됨]이 반복됩니다. VoIP 설정과 모뎀 속도, ECM은?"
ERROR_ROW = chunk(27, "문제 해결 > 오류 및 유지보수 메시지 › " + FAX_OWNER,
                  "[분리됨]: 반복적으로 호출이 중지되고 VoIP 회선을 사용할 때는 호환성을 기본(VoIP용)으로 변경해보십시오. → 관련 정보: 전화선 간섭/VoIP",
                  "table_row", FAX_OWNER)
VOIP_SETUP = chunk(34, "문제 해결 > 전화선 간섭/VoIP",
                   "[기본(VoIP 경우)]을 선택하면 모뎀 속도가 9,600bps로 줄고 ECM(오류 정정 모드)이 해제됩니다.",
                   "procedure", FAX_OWNER)
VOIP_CLAIM = "VoIP 통화가 계속 끊기면 호환성을 [기본(VoIP 경우)]으로 설정하세요."
VOIP_EFFECT = "ECM은 해제되고 모뎀 속도는 9600bps로 낮아집니다. " + ref(VOIP_SETUP)
VOIP_DRAFT = VOIP_CLAIM + "\n" + VOIP_EFFECT


def test_disconnected_row_and_setting_effect_cover_separate_facts():
    sources = [VOIP_SETUP, ERROR_ROW]
    result, _ = repair(VOIP_Q, [FAX_OWNER], VOIP_DRAFT, [VOIP_SETUP], sources)
    assert result == VOIP_CLAIM + " " + ref(ERROR_ROW) + "\n" + VOIP_EFFECT
    assert repair(VOIP_Q, [FAX_OWNER], result, sources, sources) is None


@pytest.mark.parametrize("q,d,row", [
    (VOIP_Q.replace("[분리됨]", "[통화 중]"), VOIP_DRAFT, ERROR_ROW),
    (VOIP_Q, VOIP_DRAFT.replace("설정하세요", "설정하지 마세요"), ERROR_ROW),
    (VOIP_Q, VOIP_DRAFT.replace("9600bps", "14400bps"), ERROR_ROW),
    (VOIP_Q, VOIP_DRAFT.replace("해제되고", "활성화되고"), ERROR_ROW),
    (VOIP_Q, "MFC-L2805DW에서는 " + VOIP_DRAFT, ERROR_ROW),
    (VOIP_Q, VOIP_DRAFT, ERROR_ROW.model_copy(update={"applicable_models": ["MFC-L2805DW"]})),
    (VOIP_Q, VOIP_DRAFT, ERROR_ROW.model_copy(update={"version": "구판"})),
    (VOIP_Q, VOIP_DRAFT, ERROR_ROW.model_copy(update={"text": ERROR_ROW.text.replace("반복적으로", "\n[다른 오류]: 반복적으로")})),
])
def test_disconnected_evidence_requires_a_matching_setting_effect_model_and_row(q, d, row):
    assert repair(q, [FAX_OWNER], d, [VOIP_SETUP], [VOIP_SETUP, row]) is None
