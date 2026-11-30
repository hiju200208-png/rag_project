"""Bind the password reset option to the manual's model-specific cable precaution."""

import re

from src.common.model_codes import recognition
from src.generation.derived_reasoning import _eligible


_RESET = r"(?:재설정|초기화|리셋)"
_BEFORE_RESET = re.compile(_RESET + r"(?:을|를)?\s*(?:하(?:기|는)\s*)?전|사전\s*준비|미리\s*해")
_PASSWORD_SUBJECT = re.compile(r"관리자\s*(?:암호|비밀번호|패스워드)|네트워크|모든\s*설정|인터페이스\s*케이블")
_CONFIRM = re.compile(r"(?:그렇게\s*(?:하|해도|하면)\s*)?(?:되나요|됩니까|되는\s*건가요)|맞나요|맞습니까")
_NETWORK_OPTION = re.compile(
    r"(?m)^\d+\. \[네트워크\]\s*인쇄 서버를 출하 시 기본 설정으로 재설정합니다"
    r"\(관리자 암호를 제외한 모든 IP 주소 정보 포함\)\.\s*"
    r"\[모든 설정\] 재설정 옵션을 사용하여 관리자 암호를 재설정할 수 있습니다\.(?=\s|$)"
)
_CABLE = re.compile(
    r"\((?P<models>[A-Z0-9/-]+)\)\s*"
    r"(?P<step>\[네트워크\] 또는 \[모든 설정\]을 선택하기 전에 인터페이스 케이블을 분리합니다\.)"
)
_PASSWORD = re.compile(
    r"(?P<step>암호를 잊어버린 경우 제품을 출하 시 기본 설정으로 재설정합니다\.\s*"
    r"암호도 기본 암호로 재설정됩니다\.)(?:\s+추가 정보\s*→\s*관련 정보)?"
)
_FAX = re.compile(
    r"\[중요\]\s*\((?P<models>[A-Z0-9/-]+)\)\s*"
    r"(?P<step>제품을 재설정하는 경우 제품 메모리에 저장된 팩스가 삭제될 수 있습니다\.\s*"
    r"제품을 재설정하기 전에 팩스를 사용자 컴퓨터 또는 다른 팩스 기기로 전송하면 "
    r"중요한 메시지를 분실하지 않을 수 있습니다\.)(?:\s*다음 재설정 기능을 사용할 수 있습니다\.)?"
)


def requested(question, models):
    if len(models) != 1 or not re.search(r"관리자\s*(?:암호|비밀번호|패스워드)", question):
        return False
    scope = recognition(question)
    if not scope.safe_to_apply or scope.targets != tuple(models):
        return False
    if not (re.search(r"잊|분실|잃어|기억.{0,5}(?:안|않)", question)
            and re.search(r"네트워크", question) and re.search(_RESET, question)
            and _BEFORE_RESET.search(question)):
        return False
    # A certificate for loss of the administrator password does not cover a second task.
    clauses = re.split(r"[.!?;]+|(?:그리고|아울러|추가로|또한)\s+", question)
    if any(not (_PASSWORD_SUBJECT.search(part) or _BEFORE_RESET.search(part)
                or _CONFIRM.fullmatch(part.strip())) for part in clauses if part.strip()):
        return False
    return not re.search(r"SSID|Wi-?Fi|WLAN|무선|주소록|PIN|기본\s*(?:암호|비밀번호)\s*(?:위치|찾|확인)|"
                         r"라벨|스티커|어디|몇|얼마|순서|단계별|버튼|금액|비용|복사|스캔|인쇄|펌웨어|언어|용지함|"
                         r"IP\s*주소|복원|되돌리|백업|복구|전원\s*(?:선|케이블|코드)|"
                         r"팩스|팩시밀리|웹\s*(?:관리|기반)|무엇이\s*삭제|어떤\s*설정이",
                         question, re.IGNORECASE)


def certify(question, models, ranked, corpus):
    if not requested(question, models):
        return None
    model = models[0]
    options = [c for c in ranked if _eligible(c, model) and c.document_id.startswith("MAN-")
               and (c.section or "").endswith("재설정 기능 개요") and _NETWORK_OPTION.search(c.text)]
    if len(options) != 1:
        return None
    overview = options[0]
    same = [c for c in corpus if (c.document_id, c.version, c.source_url)
            == (overview.document_id, overview.version, overview.source_url) and _eligible(c, model)]
    notes = [c for c in same if c.section == overview.section and c.pdf_page == overview.pdf_page]
    cable = [(c, m['step']) for c in notes if (m := _CABLE.fullmatch(c.text.strip()))
             and model in m['models'].split('/')]
    password = [(c, m['step']) for c in same if (c.section or "").endswith("› 암호 재설정")
                and (m := _PASSWORD.fullmatch(c.text.strip()))]
    if len(cable) != 1 or len(password) != 1:
        return None
    password_row, recovery = password[0]
    cable_row, preparation = cable[0]
    lines = [
        f"[네트워크] 초기화는 관리자 암호를 제외합니다. 관리자 암호를 재설정하려면 "
        f"[모든 설정]을 선택합니다. [{overview.chunk_id}]",
        f"{recovery} [{password_row.chunk_id}]",
        f"{preparation} [{cable_row.chunk_id}]",
    ]
    sources = [overview, password_row, cable_row]
    if model.startswith("MFC-"):
        notices = [(c, m['step']) for c in notes if (m := _FAX.fullmatch(c.text.strip()))
                   and model in m['models'].split('/')]
        if len(notices) != 1:
            return None
        notice, warning = notices[0]
        lines.append(f"{warning} [{notice.chunk_id}]")
        sources.append(notice)
    return "\n".join(lines), sources
