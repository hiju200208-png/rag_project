"""Restore the numbered slider action after a cited Windows driver checkbox."""

import re

from src.common.model_codes import recognition
from src.generation.derived_reasoning import _eligible


_CHECKBOX = r"(?:체크\s*(?:박스|상자)|확인란)"
_STEPS = re.compile(
    rf"^(\d+)\. ([가-힣A-Za-z ]+?) {_CHECKBOX}[을를] 선택합니다\.\r?\n"
    r"(\d+)\. (([가-힣A-Za-z ]+?) 슬라이더를 사용하여 원하는 레벨을 선택합니다\.)",
    re.MULTILINE,
)
_CITATION = re.compile(r"\[(?:MAN|BRO|QSG)-[^\[\]\s]+#p\d+#\d+\]")


def complete(question, models, draft, chunks):
    if (len(models) != 1 or not re.search(r"Windows|윈도우", question, re.I)
            or re.search(r"macOS|Mac\b|맥|리눅스|Linux|Android|iOS", question, re.I)
            or not re.search(r"옵션|설정|조작|경로|켜|선택|조정", question)
            or re.search(r"해제|끄는|하지\s*않|하지\s*말|제외", question)
            or re.search(r"슬라이더|슬라이드\s*바|조절\s*막대", draft)):
        return draft
    scope = recognition(question)
    draft_scope = recognition(_CITATION.sub("", draft))
    if (not scope.safe_to_apply or scope.targets != tuple(models)
            or draft_scope.status != "unspecified" and not (
                draft_scope.safe_to_apply and draft_scope.targets == tuple(models))):
        return draft
    steps = [(c, m) for c in chunks if c.document_id.startswith("MAN-") and c.chunk_type == "procedure"
             and "(Windows)" in (c.section or "") and _eligible(c, models[0])
             for m in _STEPS.finditer(c.text) if int(m[3]) == int(m[1]) + 1 and (m[2] in question or m[5] in question)]
    if len(steps) != 1:
        return draft
    source, action = steps[0]
    ref = f"[{source.chunk_id}]"
    check = re.compile(rf"{re.escape(action[2])}(?:\s*{_CHECKBOX}[을를]?\s*(?:선택|체크|켭|켜|활성화)"
                       r"|[을를]\s*(?:체크|켭|켜|활성화))")
    lines = draft.splitlines(keepends=True)
    matches = []
    for i, line in enumerate(lines):
        if set(_CITATION.findall(line)) != {ref}:
            continue
        body = re.sub(r"[\[\]*`]", "", _CITATION.sub("", line))
        if check.search(body) and not re.search(r"해제|않|취소|말고|대신|하지|없|안\s*(?:켭|켜|체크|선택)", body):
            matches.append(i)
    if len(matches) != 1:
        return draft
    i = matches[0]
    original = lines[i].rstrip("\r\n")
    ending = lines[i][len(original):]
    lines[i] = original + (ending or "\n") + f"{action[4]} {ref}" + ending
    return "".join(lines)
