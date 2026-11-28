"""Source-linked panel actions for fax groups use the applicable manual and UI branch."""
import pytest

from src.common.schemas import Chunk
from src.generation import fax_group_menus as menus


MODEL = "MFC-L2885DW"
OTHER = "MFC-L2805DW"
GROUP = "팩스 > 동보 전송 그룹 설정"
SEND = "팩스 > 동일한 팩스 송신(동보 전송)"


def row(i, section, text, kind="procedure"):
    return Chunk(chunk_id=f"MAN-TEST#p{i}#01", document_id="MAN-TEST", document_type="pdf",
                 pdf_page=i, section=section, text=text, title="온라인 설명서", applicable_models=[MODEL],
                 chunk_type=kind, source_url="https://example.invalid/guide", version="1", collected_at="2026-01-01")


ANCHOR = row(1, GROUP, "하나의 팩스 메시지를 여러 팩스 번호로 동시에 보내려면 동보 전송 그룹을 만듭니다. "
             "먼저 주소록에 각 팩스 번호를 저장해야 합니다.", "text")
GROUP_STEPS = row(2, f"{GROUP} › {MODEL}", "1. [그룹 설정]을 누릅니다.\n2. [추가/삭제]를 누릅니다.")
ENTRY = row(3, "팩스 > 주소록 번호 저장",
            "1. [(팩스)] > [주소록]를 누릅니다.\n2. 다음 단계를 수행합니다:\n"
            "a. [편집]을 누릅니다. b. [새 주소 추가]을 누릅니다. c. [이름]을 누릅니다. "
            "d. LCD를 사용하여 이름을 입력한 다음 [OK]를 누릅니다. e. [주소]을 누릅니다. "
            "f. LCD를 사용하여 번호를 입력한 다음 [OK]를 누릅니다. "
            "g. [OK]을 누릅니다. 다른 주소록 번호를 저장하려면 다음 단계를 반복합니다.")
SENDER = row(4, f"{SEND} › {MODEL}", "1. [옵션] > [브로드캐스팅]을 누릅니다.")
SOURCES = [ANCHOR, GROUP_STEPS, ENTRY, SENDER]
REQUEST = f"{MODEL}에 저장할 번호가 등록되지 않았습니다. 팩스 동보 전송 그룹 설정과 옵션에서 선택할 항목을 알려주세요."


def test_matches_one_workflow_and_leaves_other_questions_to_normal_retrieval():
    assert menus.requested(REQUEST, [MODEL])
    for extra in (" 저장 공간은 충분한가요?", " 수신 날짜도 알려주세요.", " 그 후 어떤 기능이 더 있나요?"):
        assert not menus.requested(REQUEST + extra, [MODEL])
    assert not menus.requested(REQUEST, [OTHER])
    assert not menus.requested(REQUEST.replace("등록되지 않았습니다", "이미 등록됐습니다"), [MODEL])


def test_recovers_the_two_menu_refusals_and_keeps_the_prior_claims():
    plan = menus.certify(MODEL, [ANCHOR, GROUP_STEPS, SENDER], SOURCES)
    supported = f"선택한 번호를 체크합니다. [{GROUP_STEPS.chunk_id}]"
    draft = (f"{supported}\n- 각 번호를 저장합니다. 번호 등록 메뉴 순서는 근거에서 확인되지 않습니다. [{ANCHOR.chunk_id}]\n"
             f"그룹으로 팩스를 동보 전송할 수 있지만, [옵션]에서 선택하는 메뉴는 근거에서 확인할 수 없습니다. [{SENDER.chunk_id}]")
    result = plan.repair(draft)
    assert result.startswith(supported + "\n- 각 번호를 저장합니다. ")
    assert "[편집] > [새 주소 추가]" in result and result.count("[OK]") == 3
    assert f"반복합니다. [{ENTRY.chunk_id}]" in result
    assert f"그룹으로 팩스를 동보 전송할 수 있습니다. [{ANCHOR.chunk_id}]" in result
    assert f"[옵션] > [브로드캐스팅]을 선택합니다. [{SENDER.chunk_id}]" in result
    assert plan.repair(result) == result
    caveat = "날짜 설정과 [옵션]에서 고르는 메뉴는 근거에서 확인되지 않습니다."
    assert plan.repair(caveat) == caveat


@pytest.mark.parametrize("idx,updates", [
    (1, {"section": f"{GROUP} › {OTHER}"}), (2, {"applicable_models": [OTHER]}),
    (2, {"version": "different edition"}), (2, {"source_url": "https://example.invalid/other"}),
    (2, {"text": ENTRY.text.replace("g. [OK]", "g. [취소]")}),
    (2, {"text": ENTRY.text.replace("이름을 입력한 다음", "다른 용지함을 선택한 다음")}),
    (3, {"text": "6. [옵션] > [브로드캐스팅]을 누르지 마십시오."}),
    (3, {"section": f"{SEND} › {OTHER}"}), (3, {"pdf_page_end": 5}),
])
def test_does_not_certify_damaged_or_mismatched_evidence(idx, updates):
    rows = list(SOURCES)
    rows[idx] = rows[idx].model_copy(update=updates)
    assert menus.certify(MODEL, rows, rows) is None


def test_rejects_missing_or_ambiguous_sources():
    for i in range(len(SOURCES)):
        rows = SOURCES[:i] + SOURCES[i+1:]
        assert menus.certify(MODEL, rows, rows) is None
    duplicate = ENTRY.model_copy(update={"chunk_id": "MAN-TEST#p3#02"})
    assert menus.certify(MODEL, SOURCES, [*SOURCES, duplicate]) is None
