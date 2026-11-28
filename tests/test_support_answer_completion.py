from types import SimpleNamespace

import pytest

from src.generation.support_answer_completion import repair

MODEL = "MFC-L2805DW"
OTHER = "DCP-L2640DW"


def chunk(section, text, page=3, kind="table_row", doc="BRO-FIXTURE", model=MODEL):
    return SimpleNamespace(chunk_id=f"{doc}#p{page}#01", text=text, section=section, document_id=doc,
                           document_type="pdf", pdf_page=page, pdf_page_end=None, version="en1",
                           applicable_models=[model], source_url="https://example.invalid/fixture", chunk_type=kind)


def test_computes_difference_from_cited_sound_pressure_pair():
    c = chunk("일반 › 소음 수준", "소음 수준 ( 인쇄 / 저소음 인쇄 ): LpAm = 53 dB(A) / 48 dB(A)")
    q = f"{MODEL}의 저소음 인쇄 소음은 일반 인쇄에 비해 얼마나 감소합니까?"
    draft = f"일반 인쇄 53 dB(A), 저소음 인쇄 48 dB(A)입니다. [{c.chunk_id}]"
    reply, _ = repair(q, [MODEL], draft, [c], [c])
    assert "53 − 48 = 5 dB" in reply
    assert repair(q, [MODEL], reply, [c], [c]) is None
    assert repair(q, [MODEL], draft.replace("48 dB", "53 dB"), [c], [c]) is None
    assert repair(q.replace(MODEL, OTHER), [OTHER], draft, [c], [c]) is None
    assert repair(q, [MODEL], draft+" 감소량은 12 dB입니다.", [c], [c]) is None
    assert repair(q, [MODEL], draft+" 두 모드의 소음은 차이가 없습니다.", [c], [c]) is None


def test_page_total_uses_the_measured_fax_rate_and_document_length():
    c = chunk("사양 › 팩스 기능 › 전송 속도", "전송 속도: 약 3.5 초 (ITU-T 테스트 차트 , 표준 해상도 , JBIG)")
    q = f"{MODEL}에서 14페이지 팩스 전송은 몇 초인가요?"
    draft = f"ITU-T 테스트 차트, 표준 해상도, JBIG 조건입니다. [{c.chunk_id}]"
    result, _ = repair(q, [MODEL], draft, [c], [c])
    assert "약 49초" in result and "페이지당 약 3.5초" in result
    assert repair(q, [MODEL], result, [c], [c]) is None
    assert repair(q + " 27쪽이면?", [MODEL], draft, [c], [c]) is None
    assert repair(q.replace("14페이지", "14장"), [MODEL], draft, [c], [c]) is None
    assert repair(q + " 준비 시간도 포함하세요.", [MODEL], draft, [c], [c]) is None
    assert repair(q + " 고해상도로 보냅니다.", [MODEL], draft, [c], [c]) is None
    assert repair(q + " JBIG가 아닌 MMR로 보냅니다.", [MODEL], draft, [c], [c]) is None
    assert repair(q + " 컬러 팩스의 경우입니다.", [MODEL], draft, [c], [c]) is None
    for disputed in (" 총 6초입니다.", " 17초가 걸립니다.", " 3.5분이 걸립니다.", " 시간을 계산할 수 없습니다."):
        assert repair(q, [MODEL], draft+disputed, [c], [c]) is None


def test_curl_uses_the_face_up_outlet_and_preserves_the_condition_on_the_stack():
    c = chunk("인쇄 품질 개선", "후면 커버(페이스업 배지용지함)를 열고 인쇄된 용지가 배지용지함으로 배출되도록 합니다.\n"
              "말리거나 구겨진 이미지: 권장 인쇄 용지를 사용하지 않을 때는 프린터 드라이버에서 용지 말림 감소 모드를 선택합니다.",
              doc="MAN-FIXTURE")
    q = f"{MODEL}에서 용지가 말려 나오는 인쇄 문제는 어떻게 해결해요?"
    draft = f"용지 말림 감소 모드를 선택합니다. [{c.chunk_id}]\n용지가 올바르게 적재되었는지 확인합니다. [{c.chunk_id}]"
    result, _ = repair(q, [MODEL], draft, [c], [c])
    assert "올바르게 적재" not in result and "페이스업" in result
    c.text = c.text.replace("권장 인쇄 용지", "봉투")
    assert repair(q, [MODEL], draft, [c], [c]) is None


def test_envelope_keeps_toner_fixing_recommendation_only_with_its_own_condition():
    c = chunk("인쇄 품질 개선", "토너 정착 향상 모드를 선택해도 개선되지 않으면 두꺼운 봉투를 선택합니다.\n"
              "봉투 구김: 두 레버가 봉투 위치로 내려져 있는지 확인합니다.", doc="MAN-FIXTURE")
    q = f"{MODEL}에서 봉투 구김이 있으면 어떤 레버를 조정하나요?"
    correct = f"봉투 레버를 내립니다. [{c.chunk_id}]"
    unrelated = f"두꺼운 봉투를 선택하세요. [{c.chunk_id}]"
    result, _ = repair(q, [MODEL], correct+"\n"+unrelated, [c], [c])
    assert result == correct
    assert repair(q, [MODEL], correct+"\n토너 정착이 개선되지 않을 때에만 "+unrelated, [c], [c]) is None


def test_low_ink_warning_requires_both_cautions_in_the_cited_cleaning_procedure():
    c = chunk("프린트 헤드 청소", "이 방법은 많은 양의 잉크를 소모합니다. 잉크 양이 부족한 상태에서 청소를 시작하면 제품이 손상될 수 있습니다.",
              kind="procedure", doc="MAN-FIXTURE")
    q = f"{MODEL}에서 잉크 부족 상태로 특수 청소를 해도 안전한가요?"
    draft = f"일반 청소를 여러 번 해도 개선되지 않고 모든 탱크가 절반 이상일 때 사용합니다. [{c.chunk_id}]"
    result, _ = repair(q, [MODEL], draft, [c], [c])
    assert "많은 양의 잉크" in result and "손상" in result
    assert repair(q, [MODEL], result, [c], [c]) is None


@pytest.mark.parametrize("matches_edition", [True, False])
def test_airprint_procedure_requires_the_same_manual_and_linked_os_support(matches_edition):
    model = "DCP-T730DW"
    note = chunk("각주", "애플리케이션 인쇄는 PDF/JPG/BMP/PNG 파일 형식만 지원합니다", model=model, kind="footnote")
    os_row = chunk("지원되는 운영 체제", f"지원되는 운영 체제: macOS v12/13/14\n[각주 j: 같은 브로슈어 PDF 3쪽, {note.chunk_id}]",page=8,model=model)
    setup = chunk("AirPrint(macOS)를 사용하기 전에", "사용 팝업 메뉴",page=15,kind="procedure",doc="MAN-FIXTURE",model=model)
    steps = chunk("AirPrint(macOS)를 사용하여 인쇄", "인쇄 절차는 응용 프로그램별로 다를 수 있습니다. 파일 메뉴 / 프린터 팝업 / 원하는 옵션을 선택합니다. 프린트을 클릭합니다.",
                  page=20,kind="procedure",doc="MAN-FIXTURE",model=model)
    if not matches_edition:
        steps.version = "other"
    q = f"{model} macOS 13에서 AirPrint로 워드 문서를 인쇄하려면?"
    draft = f"앱에서는 .docx 파일을 직접 인쇄할 수 없습니다. [{note.chunk_id}]\n먼저 프린터를 추가합니다. [{setup.chunk_id}]\nWord 인쇄 메뉴는 나와 있지 않습니다. [{setup.chunk_id}]"
    answer = repair(q,[model],draft,[note,setup],[steps,note,os_row,setup])
    if matches_edition:
        assert f"[{steps.chunk_id}]" in answer[0] and "macOS 13" in answer[0] and "Safari" in answer[0]
    else:
        assert answer is None
