import pytest

from src.common.schemas import Chunk, runner_citations
from src.generation.admin_password_reset import certify, requested
from src.generation.answer import _claims_are_grounded


MODEL = "DCP-T835DW"
FAX_MODEL = "MFC-T930DW"
QUESTION = f"{MODEL} 관리자 비밀번호를 분실했습니다. 네트워크 재설정만 해도 되나요? 초기화하기 전 준비 사항은요?"
OVERVIEW = "문제 해결 > 제품 재설정 > 재설정 기능 개요"


def source(page, number, section, text):
    return Chunk(chunk_id=f"MAN-SAMPLE#p{page}#{number}", document_id="MAN-SAMPLE", document_type="pdf",
                 applicable_models=[MODEL, FAX_MODEL], source_url="https://example.invalid/manual",
                 title="설명서", section=section, pdf_page=page, version="1", collected_at="2026-01-01", text=text)


OPTIONS = source(18, 1, OVERVIEW,
                 "2. [네트워크] 인쇄 서버를 출하 시 기본 설정으로 재설정합니다(관리자 암호를 제외한 모든 IP 주소 정보 포함). "
                 "[모든 설정] 재설정 옵션을 사용하여 관리자 암호를 재설정할 수 있습니다.")
CABLE = source(18, 2, OVERVIEW, f"({MODEL}/{FAX_MODEL}) [네트워크] 또는 [모든 설정]을 선택하기 전에 인터페이스 케이블을 분리합니다.")
PASSWORD = source(24, 1, "제품 암호 확인 › 암호 재설정",
                  "암호를 잊어버린 경우 제품을 출하 시 기본 설정으로 재설정합니다. 암호도 기본 암호로 재설정됩니다.")
FAX_NOTE = source(18, 3, OVERVIEW,
                  f"[중요] ({FAX_MODEL}) 제품을 재설정하는 경우 제품 메모리에 저장된 팩스가 삭제될 수 있습니다. "
                  "제품을 재설정하기 전에 팩스를 사용자 컴퓨터 또는 다른 팩스 기기로 전송하면 중요한 메시지를 분실하지 않을 수 있습니다.")


def test_network_exclusion_password_recovery_and_scoped_cable_use_both_manual_pages():
    body, sources = certify(QUESTION, [MODEL], [OPTIONS], [OPTIONS, CABLE, PASSWORD, FAX_NOTE])
    assert "[네트워크] 초기화는 관리자 암호를 제외" in body and "[모든 설정]을 선택합니다" in body
    assert "기본 암호로 재설정" in body and "선택하기 전에 인터페이스 케이블을 분리" in body
    assert "팩스" not in body
    assert [c.pdf_page for c in runner_citations(sources)] == [OPTIONS.pdf_page, PASSWORD.pdf_page]
    assert _claims_are_grounded(body, [MODEL], sources, question=QUESTION)


@pytest.mark.parametrize("other", ["펌웨어 버전도 알려 주세요.", "기본 암호 위치는 어디인가요?", "팩스 복구도 가능한가요?",
                                   "그리고 디스플레이 언어를 바꾸는 방법도 알려 주세요.", "용지함의 용량은?",
                                   "열린 작업 목록도 확인할 수 있을까요?"])
def test_additional_request_does_not_trigger_complete_password_certificate(other):
    assert not requested(QUESTION + " " + other, [MODEL])


@pytest.mark.parametrize("cable", [
    CABLE.model_copy(update={"applicable_models": [FAX_MODEL]}),
    CABLE.model_copy(update={"text": CABLE.text.replace(MODEL + "/", "")}),
    CABLE.model_copy(update={"text": CABLE.text.replace("선택하기 전에", "선택한 후에")}),
    CABLE.model_copy(update={"version": "다른 판"}),
])
def test_precaution_must_match_model_edition_and_direction(cable):
    assert certify(QUESTION, [MODEL], [OPTIONS], [OPTIONS, cable, PASSWORD]) is None


def test_requires_the_ranked_menu_and_the_explicit_password_effect():
    assert certify(QUESTION, [MODEL], [PASSWORD], [OPTIONS, CABLE, PASSWORD]) is None
    assert certify(QUESTION, [MODEL], [OPTIONS], [OPTIONS, CABLE]) is None


def test_model_specific_fax_precaution_required_for_fax_model():
    q = QUESTION.replace(MODEL, FAX_MODEL)
    assert certify(q, [FAX_MODEL], [OPTIONS], [OPTIONS, CABLE, PASSWORD]) is None
    body, sources = certify(q, [FAX_MODEL], [OPTIONS], [OPTIONS, CABLE, PASSWORD, FAX_NOTE])
    assert "삭제될 수 있습니다" in body and FAX_NOTE in sources
