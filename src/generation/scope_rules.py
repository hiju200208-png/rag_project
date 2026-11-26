"""설명서에 원리상 있을 수 없는 정보를 묻는 질문을 LLM 호출 없이 보류한다 (토큰 0).

대상은 "설명서 밖" 정보 네 갈래뿐이다.
- 시세·외부 데이터: 현재 판매가·가격, 특정 날짜 기준 최신 펌웨어 버전 번호
- 사용자 기기 한 대의 실시간 상태: 실제 잔여량·누적 매수·출고 암호 실제 문자열
- 내부 부품 정보: 회로도·메인보드·CPU 제조사·부품 번호·퓨즈 정격
- 제3자 환경: 특정 기업이 지정한 서버 IP·인증 계정

설명서에 있는 "방법"(토너 잔량 확인 방법, 펌웨어 업데이트 방법, 기본 암호가 적힌 위치 등)은
막지 않도록 패턴마다 '실제 값'을 요구하는 단서를 함께 건다. 오탐 점검: tests/test_scope_rules.py.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("price", re.compile(r"(?:판매\s*가|판매\s*가격|최저\s*가|소비자\s*가|가격(?:은|이|을)?\s*(?:얼마|알려))")),
    ("latest_firmware", re.compile(
        r"(?:\d{4}\s*년.{0,20}기준|현재|지금).{0,30}최신\s*(?:펌웨어\s*)?버전|최신\s*펌웨어\s*버전\s*번호")),
    ("device_state", re.compile(
        r"(?:실제\s*(?:잔여|남은)\s*(?:토너|잉크)?\s*량?.{0,20}(?:그램|g\b|ml|mL)|"
        r"지금까지\s*(?:인쇄|출력)한\s*누적.{0,20}실제\s*수치|"
        r"(?:관리자\s*)?(?:암호|비밀번호).{0,20}실제\s*문자열|"
        r"(?:한\s*대|이\s*기기|제\s*기기)의\s*(?:출고\s*당시\s*)?(?:기본\s*)?(?:관리자\s*)?(?:암호|비밀번호).{0,20}(?:실제|문자열))")),
    ("internal_hardware", re.compile(
        r"회로도|메인\s*보드.{0,20}(?:CPU|칩|부품)|CPU.{0,20}(?:제조사|부품\s*번호|모델명)|퓨즈.{0,10}정격")),
    # 설명서에 '출시'·'판매량'·'보증 기간'은 한 번도 나오지 않는다 ('공장'은 공장 재설정 문맥만 있어 생산지만 막는다)
    ("market_info", re.compile(
        r"판매량|출시\s*(?:일|날짜|가격)|(?:처음|언제)\s*출시|출시\s*됐|출시된\s*날짜|무상\s*보증\s*기간|"
        r"어느\s*나라.{0,10}생산|공장에서\s*생산")),
    ("third_party_env", re.compile(
        r"(?:특정|그)\s*(?:기업|회사).{0,40}(?:지정한|사내).{0,30}(?:IP|주소|계정)")),
)


@dataclass(frozen=True)
class ScopeDecision:
    rule: str
    message: str


_MESSAGE = "제공된 공식 설명서에는 이 질문에 답할 정보가 없습니다 ({reason})."
_REASONS = {
    "price": "가격·판매 정보는 설명서 범위 밖",
    "latest_firmware": "특정 시점의 최신 펌웨어 버전은 설명서 범위 밖",
    "device_state": "사용 중인 기기 한 대의 실제 상태·값은 설명서로 알 수 없음",
    "internal_hardware": "내부 회로·부품 정보는 설명서에 없음",
    "market_info": "출시·판매·보증 정보는 설명서 범위 밖",
    "third_party_env": "특정 조직의 내부 설정 값은 설명서에 없음",
}


def check(question: str) -> ScopeDecision | None:
    """설명서 밖 정보를 묻는 질문이면 판정을, 아니면 None을 돌려준다."""
    text = question or ""
    # A scope match is not proof that an entire compound request is out of scope.
    if re.search(r"그리고|동시에|각각|함께|비교|(?:방법|절차|위치|어디|어떻게)|(?:및|또는)\s", text):
        return None
    for rule, pattern in _RULES:
        if pattern.search(text):
            return ScopeDecision(rule=rule, message=_MESSAGE.format(reason=_REASONS[rule]))
    return None
