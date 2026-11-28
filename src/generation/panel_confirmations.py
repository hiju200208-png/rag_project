"""Restore omitted OK presses in cited, ordered LCD panel routes."""
import re

from src.common.model_codes import recognition
from src.generation.derived_reasoning import _eligible


# The menu items and their confirmations must belong to one complete numbered
# procedure. Other control-panel variants on the same page can use touch input.
_RINGS = re.compile(
    r"(?m)^1\. (설정)을 누릅니다\.\n2\. a 또는 b[을를] 눌러 다음을 선택합니다\. "
    r"a\. \[(팩스)\][을를] 선택합니다\. OK를 누릅니다\. "
    r"b\. \[(수신 설정)\][을를] 선택합니다\. OK를 누릅니다\. "
    r"c\. \[(벨소리 지연)\][을를] 선택합니다\. OK를 누릅니다\. "
    r"d\. 응답하기 전에 벨소리를 울릴 횟수를 누릅니다\. OK를 누릅니다\."
    r"(?: \[0\]을 선택하면 제품이 즉시 응답하고 회선에서 벨소리가 울리지 않습니다\. "
    r"\(일부 국가에서만 사용 가능\))?\n3\. (중지/나가기)[을를] 누릅니다\.$"
)
_TONER = re.compile(
    r"(?m)^1\. (메뉴)[을를] 누릅니다\.\n"
    r"2\. a 또는 b를 눌러 \[(일반 설정)\] 옵션을 표시한 다음 OK를 누릅니다\.\n"
    r"3\. a 또는 b를 눌러 \[(토너 교체)\] 옵션을 표시한 다음 OK를 누릅니다\.\n"
    r"4\. a 또는 b를 눌러 \[(계속)\] 또는 \[중지\] 옵션을 표시한 다음 OK를 누릅니다\.\n"
    r"5\. (중지/나가기)[을를] 누릅니다\.$"
)
_TOKEN = re.compile(r"\[([^\[\]]+)\]|(OK)(?![A-Za-z])|"
                    r"((?:응답\s*(?:전|하기\s*전(?:에)?)\s*)?(?:(?:벨울림|벨소리(?:를?\s*울릴)?)\s*)?횟수(?:를?\s*선택)?)")
_CONNECTORS = re.compile(r"(?:\s|[>›→,.*`]|[을를]|로|에서|선택(?:하고|하여|해|한\s*(?:뒤|후)|합니다)?|"
                         r"누른\s*(?:후|뒤)|누르(?:고|면)|눌러|다음|마지막으로)*")
_CITE = re.compile(r"\[(?:MAN|BRO|QSG)-[^\]]+\]")


def _confirm(line, expected):
    start = f"[{expected[0]}]"
    finish = f"[{expected[-1]}]"
    if line.count(start) != 1 or line.count(finish) != 1:
        return line
    begin = line.index(start)
    end = line.index(finish) + len(finish)
    route = line[begin:end]
    surrounding = line[:begin].rsplit(".", 1)[-1] + line[end:].split(".", 1)[0]
    if (not route or re.search(r"[>›→]\s*$", line[:begin]) or "OK" in line[:begin] + line[end:]
            or re.search(r"않|금지|취소|없|하지\s*마|안\s*됩|잘못|선택하지|누르지|대신|말고", surrounding)):
        return line
    matches = list(_TOKEN.finditer(route))
    if not _CONNECTORS.fullmatch(_TOKEN.sub("", route)):
        return line
    controls = [m[1] or m[2] or "횟수" for m in matches]
    if [c for c in controls if c != "OK"] != expected:
        return line
    if any(c == "OK" and controls[i-1] not in expected[1:-1] for i, c in enumerate(controls)):
        return line
    if controls.count("OK") == len(expected) - 2:
        return line
    # Insert into the original string so complete steps, labels, explanations
    # and their citations survive even when only one confirmation was missing.
    insertions = []
    for i, control in enumerate(controls[:-1]):
        if control not in expected[1:-1] or controls[i+1] == "OK":
            continue
        gap = route[matches[i].end():matches[i+1].start()]
        if re.fullmatch(r"\s*[>›→]\s*", gap):
            insertions.append((begin + matches[i].end(), gap + "OK"))
        elif re.fullmatch(r"[을를]?\s*선택(?:하고|한\s*(?:뒤|후))\s+", gap):
            insertions.append((begin + matches[i+1].start(), "OK를 누른 뒤 "))
        elif re.fullmatch(r"[을를]?\s*선택합니다\.\s+", gap):
            insertions.append((begin + matches[i+1].start(), "OK를 누릅니다. "))
        else:
            return line
    for position, addition in reversed(insertions):
        line = line[:position] + addition + line[position:]
    return line


def repair(draft, question, models, chunks):
    if not question or len(models) != 1 or not ("벨" in question or "토너" in question):
        return draft
    if not re.search(r"경로|메뉴|조작|절차|어떻게.{0,10}(?:설정|켜)|켜는\s*방법", question):
        return draft
    scope = recognition(question)
    if not scope.safe_to_apply or scope.targets != tuple(models):
        return draft
    draft_scope = recognition(draft)
    if draft_scope.status != "unspecified" and not (draft_scope.safe_to_apply and draft_scope.targets == tuple(models)):
        return draft
    ring = bool(re.search(r"벨(?:울림|소리)\s*지연", question))
    toner = "토너" in question and "계속" in question
    if ring == toner:
        return draft
    model = models[0]
    candidates = []
    for row in chunks:
        if row.chunk_type != "procedure" or not _eligible(row, model) or not row.document_id.startswith("MAN-"):
            continue
        section = row.section or ""
        if ring and "벨울림 지연" in section:
            found = _RINGS.search(row.text)
        elif toner and "계속 모드 설정" in section and model in section.rsplit(" › ", 1)[-1].split("/"):
            found = _TONER.search(row.text)
        else:
            continue
        if found:
            steps = list(found.groups())
            if ring:
                steps.insert(-1, "횟수")
            candidates.append((row, steps))
    if len(candidates) != 1:
        return draft
    row, steps = candidates[0]
    wanted_ref = f"[{row.chunk_id}]"
    same_page_refs = {f"[{c.chunk_id}]" for c in chunks if _eligible(c, model)
                      and (c.document_id, c.pdf_page, c.source_url, c.version) ==
                      (row.document_id, row.pdf_page, row.source_url, row.version)}
    lines = draft.splitlines(keepends=True)
    for i, line in enumerate(lines):
        if wanted_ref in line and set(_CITE.findall(line)) <= same_page_refs:
            lines[i] = _confirm(line, steps)
    return "".join(lines)
