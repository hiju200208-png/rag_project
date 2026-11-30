"""Packing evidence must certify the same device, ordered steps, and conditional power-off note."""
import pytest

from src.common.schemas import Chunk
from src.generation.packing_procedure import certify, requested


MODEL = "DCP-T835DW"
DOC = "MAN-PUBLIC"
PACK = "일반 유지보수 > 제품 포장 및 배송"
QUESTION = f"{MODEL} 인쇄 후 포장합니다. 플러그를 뽑고 케이블 분리와 잉크 탱크 캡 순서, 상자와 다시 연결한 뒤 다시 설정할 내용은?"


def source(page, idx, text, *, section=PACK, kind="procedure", model=MODEL):
    return Chunk(chunk_id=f"{DOC}#p{page}#{idx}", document_id=DOC, document_type="pdf", pdf_page=page,
                 source_url="https://example.invalid/manual", title="공개 설명서", section=section,
                 applicable_models=[model], chunk_type=kind, version="1", collected_at="2026-01-01", text=text)


ROWS = [
    source(5, 1, "[중요] 홈포지셔닝 후 기계 소음이 멈췄는지 확인하십시오.\n1. 전기 소켓에서 제품의 플러그를 뽑습니다."),
    source(5, 2, f"3. ({MODEL}) 스캐너 커버를 열린 위치로 들어올립니다."),
    source(5, 3, "4. 인터페이스 케이블이 제품에 연결되어 있으면 분리합니다."),
    source(5, 4, f"5. ({MODEL}) 스캐너 커버를 서서히 닫습니다."),
    source(5, 5, "6. 잉크 탱크 커버를 엽니다.\n7. 잉크 탱크 캡이 올바르게 설치되었는지 확인합니다. "
           "잉크 탱크 캡을 눌러 단단히 고정한 다음 잉크 탱크 커버를 닫습니다."),
    source(6, 1, "8. 사용한 잉크병을 상자에 넣지 마십시오."),
    source(1, 1, "DCP 모델은 팩스 기능을 지원하지 않습니다.", section="제품을 사용하기 전에", kind="text"),
    source(7, 1, "(팩시밀리 기능이 없는 모델의 경우) 제품 전원을 끈 경우 날짜 및 시간이 현재 시점이 아닐 수 있습니다. 다시 입력하십시오.",
           section="일반 설정 > 날짜 및 시간 설정", kind="text"),
]


def test_retains_the_conditional_actions_and_the_other_correct_claims():
    assert requested(QUESTION, [MODEL])
    plan = certify(MODEL, [ROWS[0]], reversed(ROWS))
    correct = f"사용한 잉크병을 상자에 넣지 마십시오. [{ROWS[5].chunk_id}]"
    seq = f"케이블 분리 순서를 확인할 수 없습니다. [{ROWS[0].chunk_id}]"
    clock = f"전원을 다시 연결한 뒤 다시 설정할 항목은 확인되지 않습니다. [{ROWS[0].chunk_id}]"
    safe = f"홈포지셔닝이 끝나고 기계 소음이 멈췄는지 확인한 뒤 진행합니다. [{ROWS[0].chunk_id}]"
    answer = plan.repair("\n".join((safe, seq, correct, clock)))
    assert "연결되어 있으면 분리합니다" in answer and "날짜 및 시간이 현재 시점이 아닐 수" in answer
    assert answer.index("서서히 닫습니다") < answer.index("잉크 탱크 커버를 엽니다")
    assert answer.index("플러그를 뽑습니다") < answer.index("스캐너 커버")
    assert plan.repair("\n".join((safe, plan.unplug, seq))).count("플러그를 뽑습니다.") == 1
    assert plan.repair(seq) == seq
    unsafe = safe + "\n기계 소음이 멈추지 않아도 기다리지 말고 즉시 플러그를 뽑으세요.\n" + seq
    assert plan.repair(unsafe) == unsafe
    reversed_order = "플러그를 뽑은 뒤 " + safe + "\n" + seq
    assert plan.repair(reversed_order) == reversed_order
    assert correct in answer and plan.repair(answer)==answer
    unknown = clock.replace("항목", "네트워크 암호")
    assert plan.repair(unknown) == unknown
    caveat = clock.replace("확인되지 않습니다.", "확인할 수 없지만 전압은 별도로 확인합니다.")
    assert plan.repair(caveat)==caveat
    for denied in (seq, clock):
        compound = safe + "\n" + correct + " " + denied
        assert plan.repair(compound) == compound


@pytest.mark.parametrize("i", [1, 2, 3, 4, 6, 7])
def test_does_not_fill_in_missing_manual_evidence(i):
    assert certify(MODEL, [ROWS[0]], ROWS[:i]+ROWS[i+1:]) is None


@pytest.mark.parametrize("idx,edit", [
    (1, {"applicable_models":["MFC-T930DW"]}),
    (1, {"text":ROWS[1].text.replace(MODEL,"MFC-T930DW")}),
    (2, {"text":ROWS[2].text.replace("연결되어 있으면", "언제나")}),
    (3, {"text":ROWS[3].text.replace("5.", "9.")}),
    (4, {"section":"인쇄 > 잉크 탱크 채우기"}),
    (7, {"text":ROWS[7].text.replace("없는 모델", "있는 모델")}),
    (7, {"text":ROWS[7].text.replace("아닐 수", "반드시 틀리게 되어")}),
    (7, {"version":"2"}),
])
def test_rejects_wrong_model_sequence_source_or_clock_qualification(idx, edit):
    changed=ROWS.copy()
    changed[idx]=changed[idx].model_copy(update=edit)
    assert certify(MODEL,[ROWS[0]],changed) is None


@pytest.mark.parametrize("extra", [" 추가로 전압 범위도?", " 네트워크 암호도 알려 주세요.", " 공장 초기화도 하나요?"])
def test_extra_requests_take_the_normal_route(extra):
    assert not requested(QUESTION + extra,[MODEL])
