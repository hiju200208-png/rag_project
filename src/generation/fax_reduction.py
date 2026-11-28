"""Recover an oversized received-fax procedure from a model's linked manual pages."""
import re

from src.common.model_codes import recognition
from src.generation.derived_reasoning import _eligible


# The troubleshooting entry links a specific symptom and action to its procedure.
_LINK = re.compile(
    r"수신 팩스가 나뉘어 두 페이지에 인쇄되거나 빈 페이지가 추가로 수신된 경우"
    r"[^\n]*?자동 축소를 설정합니다\.\s*→ 관련 정보:\s*([^\n]+)$"
)
_CHOICE = re.compile(r"[a-z]\.\s*\[([^\]]+)\](?:\(또는 \[[^\]]+\]\))?[을를] 선택합니다\.\s*OK를 누릅니다\.")
_SETTING = re.compile(r"^\[자동 축소\] 기능이 \[([^\]]+)\]인 경우")
_OTHER = re.compile(r"송신|발신|전송|스캔|해상도|품질|복사|토너|잉크|전력|요금|비용|가격|속도|시간|"
                    r"%|퍼센트|숫자|고정\s*비율|수동|해제|끄는|끌 때|끄려|비활성|초기화|"
                    r"검은|검정|잡음|줄무늬|누락|보증|별도로|추가로|이외|말고|대신|않|아니|아닌|다른\s*증상")


def _requested(question, models):
    if len(models) != 1 or not question or _OTHER.search(question):
        return False
    scope = recognition(question)
    return bool(scope.safe_to_apply and scope.targets == tuple(models)
                and re.search(r"수신\s*(?:된|한)?\s*팩스|받은\s*팩스|팩스.{0,9}수신", question)
                and re.search(r"잘리|잘려|나뉘|나눠|분할|빈\s*페이지", question)
                and re.search(r"용지.{0,14}크기|용지.{0,6}사이즈", question)
                and re.search(r"설정.{0,24}(?:맞|일치|올바|정확).{0,15}확인|설정.{0,12}확인.{0,8}(?:맞|일치)", question)
                and re.search(r"메뉴|경로", question)
                and re.search(r"축소율|축소\s*비율|얼마나\s*줄|줄이.{0,8}기준", question))


def _enabled_menu(body, enabled):
    """Read a complete button menu, taking the affirmative branch from its own explanatory text."""
    lines = body.splitlines()
    if len(lines) != 3:
        return None
    first = re.fullmatch(r"1\.\s*(.+?)[을를] 누릅니다\.", lines[0])
    last = re.fullmatch(r"3\.\s*(.+?)[을를] 누릅니다\.", lines[2])
    heading, sep, options = lines[1].partition("다음을 선택합니다.")
    if not first or not last or not sep or not heading.startswith("2."):
        return None
    steps = list(_CHOICE.finditer(options))
    if (_CHOICE.sub("", options).strip() or len(steps) < 2
            or [s[1] for s in steps[-2:]] != ["자동 축소", enabled]
            or [s[0][0] for s in steps] != list("abcdefghijklmnopqrstuvwxyz"[:len(steps)])):
        return None
    path = " > ".join(f"[{key}]" for key in [first[1], *(step[1] for step in steps)])
    return f"{path} 순서로 선택합니다. 각 항목에서 OK를 누르고 마지막에 [{last[1]}]를 누릅니다."


def recover(question, models, chunks, rendered):
    if not _requested(question, models):
        return None
    model = models[0]
    selected = [c for c in chunks if c.document_id.startswith("MAN-") and _eligible(c, model)]
    links = []
    for c in selected:
        if c.chunk_type == "table_row" and "수신 팩스" in (c.section or ""):
            match = _LINK.search(c.text)
            if match and c.text in rendered:
                links.append((c, match[1].strip()))
    if len(links) != 1:
        return None
    symptom, heading = links[0]
    procedures = [c for c in selected if c.document_id == symptom.document_id
                  and c.chunk_type == "procedure" and (c.section or "").split(">")[-1].strip() == heading]
    if len(procedures) != 1 or procedures[0].text not in rendered:
        return None
    procedure = procedures[0]
    explanation, _, body = procedure.text.partition("\n")
    setting = _SETTING.match(explanation)
    if (not setting or setting[1] not in {"설정", "켜기"}
            or not re.search(r"용지에 맞추어.*?수신 팩스 페이지를 줄입니다", explanation)
            or not re.search(r"팩스의 페이지 크기와 용지 크기 설정을 사용하여 축소율을 계산합니다", explanation)):
        return None
    menu = _enabled_menu(body, setting[1])
    if not menu:
        return None
    return (f"{model}에서 수신 팩스가 나뉘어 인쇄되고 용지 크기 설정이 이미 맞다면 자동 축소를 설정합니다. [{symptom.chunk_id}]\n"
            f"{menu} [{procedure.chunk_id}]\n{explanation} [{procedure.chunk_id}]")
