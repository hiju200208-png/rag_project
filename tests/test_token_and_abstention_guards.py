"""토큰 절감(절 경로 축약·재확인 생략)과 수치 미제공 답의 거부 처리."""
from types import SimpleNamespace as NS

import pytest

from src.generation import answer as A


def test_short_section_keeps_last_two_levels_and_brochure_marker():
    assert A._short_section("제품 설정 > 제어판에서 제품 설정 변경 > 일반 설정 > 절전 모드") == "일반 설정 > 절전 모드"
    assert A._short_section("팩스 > 수신") == "팩스 > 수신"
    assert A._short_section("제품 브로슈어 사양표 > 사양 > 복사 > 속도") == "제품 브로슈어 사양표 > 복사 > 속도"


def test_context_uses_short_section_only_with_compact_header(monkeypatch):
    c = NS(chunk_id="DOC#p3#01", document_id="DOC", pdf_page=3, section="가 > 나 > 다 > 라 › M1",
           applicable_models=["M1"], text="본문")
    monkeypatch.setitem(A.GENERATION, "rev6_compact_header", True)
    monkeypatch.setitem(A.GENERATION, "short_section_header", True)
    assert "절: 다 > 라\n" in A._context([c], requested_models=("M1",))
    monkeypatch.setitem(A.GENERATION, "short_section_header", False)
    assert "절: 가 > 나 > 다 > 라\n" in A._context([c], requested_models=("M1",))


def chunk(text):
    return NS(text=text)


@pytest.mark.parametrize("question, added, expected", [
    ("M1 부품 X의 수명은 몇 페이지입니까?", [chunk("부품 X: 약 9,000페이지")], True),
    ("M1 부품 Y의 무게는 몇 g인가요?", [chunk("부품 Y 교체 절차")], False),
    ("M1 저장 장치 Z는 최대 몇 GB까지 쓸 수 있나요?", [chunk("파일 시스템 A, B 지원")], False),
    ("M1 저장 장치 Z는 최대 몇 GB까지 쓸 수 있나요?", [chunk("최대 16GB")], True),
    ("M1 중량은 얼마인가요?", [chunk("설치 방법")], True),          # 단위를 묻지 않으면 거르지 않는다
    ("M1에서 어떤 메뉴를 고르나요?", [], False),                     # 새 근거가 없으면 재확인하지 않는다
    ("M1에서 몇 분, 몇 초 걸리나요?", [chunk("설치")], True),        # 여러 수치를 묻는 질문은 거르지 않는다
])
def test_recheck_requires_new_source_with_asked_unit(question, added, expected):
    assert A._recheck_worthwhile(question, added) is expected


@pytest.mark.parametrize("question, text, expected", [
    ("M1에서 모드 Q를 켜면 A4 처리 속도가 분당 몇 페이지가 되나요?",
     "모드 Q에서는 속도가 느려지지만, A4 기준 분당 속도는 설명서에 제시되어 있지 않습니다. [X#p1#01]", True),
    ("M1 화면에 [경고 W]가 나왔습니다. 이후 몇 페이지를 더 처리할 수 있나요?",
     "처리 가능한 페이지 수가 안내되어 있지 않습니다. 작업은 계속할 수 있습니다. [X#p1#01]", True),
    ("A4 용지 60페이지를 인쇄하면 몇 분 걸리나요?", "A4 60페이지 기준 약 2분이 걸립니다. [X#p1#01]", False),
    ("M1 절전 대기 시간은 최대 몇 분인가요?", "최대 50분입니다. [X#p1#01]", False),
])
def test_unreported_single_measure_is_a_refusal(question, text, expected):
    assert A._declines_only_requested_measure(question, text) is expected


@pytest.mark.parametrize("question, text, expected", [
    # 한 가지를 묻는데 결론이 "확인되지 않음/제시되어 있지 않음"인 짧은 답 → 보류
    ("M1을 운영체제 K에서 쓰기 위한 드라이버 설치 절차는 무엇입니까?",
     "운영체제 K용 설치 절차는 확인되지 않습니다. [X#p1#01]", True),
    ("M1 소모품 V는 미개봉 상태로 최대 몇 개월(몇 년)까지 보관할 수 있나요?",
     "- 최대 보관 기간은 설명서에 제시되어 있지 않습니다. [X#p1#01]\n- 사용 전까지 개봉하지 마십시오. [X#p1#01]", True),
    # 아는 내용을 여러 줄로 함께 답했으면 그대로 둔다
    ("M1에서 도구 T로 관리할 수 있나요? 안 된다면 방법을 알려 주세요.",
     "도구 T 지원 여부는 확인되지 않습니다. [X#p1#01]\n관리 화면 U를 씁니다. [X#p1#01]\n접속 주소는 화면 U에 표시됩니다. [X#p1#01]", False),
    # 실제 값을 답한 경우
    ("M1 절전 대기 시간은 최대 몇 분인가요?", "최대 50분입니다. [X#p1#01]", False),
    # 여러 가지를 묻는 질문은 그대로 둔다
    ("M1의 최대 매수와 무게를 각각 알려 주세요?", "무게는 확인되지 않습니다. [X#p1#01]", False),
])
def test_short_indeterminate_reply_is_a_refusal(question, text, expected):
    assert A._short_indeterminate_reply(question, text, ["M1"]) is expected
