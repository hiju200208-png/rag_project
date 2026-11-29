"""Restore a supported maintenance warning or call-blocking limit after a refusal."""
import re

from src.common.model_codes import recognition
from src.generation.derived_reasoning import _eligible


def _intent(question):
    if re.search(r"가격|비용|보증|드럼|부품\s*번호|제품\s*번호|주문\s*(?:방법|경로)|"
                 r"몇\s*(?:장|매|쪽|분|일)|보낼|발신\s*차단|차단\s*해제|주소록|설정\s*경로", question):
        return None
    if re.search(r"토너\s*부족", question):
        if (not re.search(r"인쇄.{0,10}(?:계속|중단|멈|가능|중지)", question)
                or not re.search(r"무엇|지금|미리|준비|조치|어떻게", question)
                or re.search(r"토너\s*(?:없음|교체)|계속\s*모드|부족.{0,4}(?:아닌|아니)", question)):
            return None
        topic, relevant = "toner", r"토너\s*부족|인쇄|지금|미리|준비|조치"
    elif (re.search(r"차단\s*(?:목록|리스트)", question)
          and re.search(r"번호", question) and re.search(r"등록|저장", question)
          and re.search(r"최대|한도|몇\s*개", question)):
        if re.search(r"방법|절차|순서|삭제|지우|해제|메뉴|어디|무슨|원인|왜|지원\s*국가|아닌|아니라", question):
            return None
        topic, relevant = "blocked_numbers", r"차단\s*(?:목록|리스트)|몇\s*개|한도"
    else:
        return None
    parts = re.split(r"[.?!。？！;]+|그리고|추가로|또한|아울러", question)
    if any(c.strip() and not re.search(relevant, c) for c in parts):
        return None
    return topic


def requested(question, models):
    if len(models) != 1 or not _intent(question):
        return False
    scope = recognition(question)
    return scope.safe_to_apply and scope.targets == tuple(models)


def _low_toner(row, model):
    title, _, panel = (row.section or "").partition(" › ")
    if (row.chunk_type != "table_row" or not title.endswith("> 오류 및 유지보수 메시지")
            or model not in panel.split("/")):
        return None
    message = re.search(r"^\[토너 부족\] › LCD에 이 메시지가 표시되면 인쇄를 계속할 수 있습니다\. "
                        r"토너 카트리지의 수명이 거의 다 되었습니다\.: LCD에 \[토너 교체\]가 표시될 경우 "
                        r"교체용 토너 카트리지를 사용할 수 있도록 지금 새 토너 카트리지를 주문하십시오\.$", row.text, re.MULTILINE)
    if message:
        return (f"[토너 부족]이 표시돼도 인쇄를 계속할 수 있습니다. "
                f"[토너 교체]가 표시될 때 사용할 새 토너 카트리지를 지금 주문하십시오. [{row.chunk_id}]")


def _blocked_numbers(row):
    if row.chunk_type != "text" or not (row.section or "").endswith("> 차단 목록에 번호 등록"):
        return None
    linked = re.search(r"특정 번호의 팩스 또는 전화를 수신하지 않으려면 차단 목록에 해당 번호를 등록합니다\. "
                       r"본 제품은 호출자 ID 메모리에 최대 (\d+)개의 팩스 또는 전화 번호를 등록할 수 있습니다\.", row.text)
    if linked and "등록하려는 번호는 호출자 ID 메모리에 저장해야 합니다." in row.text:
        return (f"차단 목록에 등록할 팩스 또는 전화 번호는 호출자 ID 메모리에 저장하며, "
                f"최대 {linked[1]}개까지 등록할 수 있습니다. [{row.chunk_id}]")


def certify(question, models, ranked, corpus):
    if not requested(question, models):
        return None
    model = models[0]
    intent = _intent(question)
    matches = []
    for row in ranked:
        if not row.document_id.startswith("MAN-") or not _eligible(row, model):
            continue
        body = _low_toner(row, model) if intent == "toner" else _blocked_numbers(row)
        if body:
            matches.append((body, (row,)))
    return matches[0] if len(matches) == 1 else None
