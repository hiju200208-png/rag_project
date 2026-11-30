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
_LANGUAGE = re.compile(
    r"1\. 메뉴\s*\(Menu\)를 누릅니다\.\s*"
    r"2\. ▼ 또는 ▲를 눌러 \[([^\[\]\n]+)\][을를] 표시한 다음 OK를 누릅니다\.\s*"
    r"3\. ▼ 또는 ▲를 눌러 \[([^\[\]\n]+)\][을를] 표시한 다음 OK를 누릅니다\.\s*"
    r"4\. ▼ 또는 ▲를 눌러 언어를 선택한 다음 OK를 누릅니다\.\s*"
    r"5\. 중지/나가기\s*\(Stop/Exit\)를 누릅니다\."
)
_TOKEN = re.compile(r"\[([^\[\]]+)\]|(OK)(?![A-Za-z])|"
                    r"((?:응답\s*(?:전|하기\s*전(?:에)?)\s*)?(?:(?:벨울림|벨소리(?:를?\s*울릴)?)\s*)?횟수(?:를?\s*선택)?)")
_CONNECTORS = re.compile(r"(?:\s|[>›→,.*`]|[을를]|로|에서|선택(?:하고|하여|해|한\s*(?:뒤|후)|합니다)?|"
                         r"누른\s*(?:후|뒤)|누르(?:고|면)|눌러|다음|마지막으로)*")
_CITE = re.compile(r"\[(?:MAN|BRO|QSG)-[^\]]+\]")


def _language_confirmations(draft, model, chunks):
    candidates = [(c, route.groups()) for c in chunks
                  if c.document_id.startswith("QSG-") and c.chunk_type == "procedure" and _eligible(c, model)
                  and "언어" in (c.section or "") and c.section.endswith(" › LCD 모델의 경우")
                  and (route := _LANGUAGE.fullmatch(c.text.strip()))]
    if len(candidates) != 1:
        return draft
    row, labels = candidates[0]
    ref = f"[{row.chunk_id}]"
    refs = set(_CITE.findall(draft))
    if refs == {ref}:
        return _restore_language_oks(draft, labels, ref)
    # A separate, cited country-availability caveat can accompany the route.
    # Only edit the line attested by the numbered LCD procedure itself.
    if ref not in refs or not refs <= {f"[{c.chunk_id}]" for c in chunks if _eligible(c, model)}:
        return draft
    lines = draft.splitlines(keepends=True)
    routes = [i for i, line in enumerate(lines) if ref in line]
    if len(routes) != 1:
        return draft
    i = routes[0]
    if set(_CITE.findall(lines[i])) != {ref}:
        return draft
    for j, line in enumerate(lines):
        if j != i and line.strip() and (not _CITE.search(line) or re.search(
                r"OK|확인\s*(?:버튼|키)|누르|누른|눌러|메뉴|중지/나가기", _CITE.sub("", line), re.IGNORECASE)
                or any(label in line for label in labels)):
            return draft
    body = lines[i].rstrip("\r\n")
    lines[i] = _restore_language_oks(body, labels, ref) + lines[i][len(body):]
    return "".join(lines)


def _restore_language_oks(draft, labels, ref):
    plain = _CITE.sub("", draft)
    if (re.search(r"않|취소|누르지|필요\s*없|생략|대신|말고|아니|터치|건너뛰|안\s*누", plain)
            or re.search(r"(?:각\s*단계|단계마다|항목마다|각각).{0,18}(?:OK|확인\s*(?:버튼|키))", plain)):
        return draft
    # An OK after choosing a language does not confirm either preceding menu.
    # Compare the text between successive choices to retain any OK already present.
    if any(plain.count(label) != 1 for label in labels):
        return draft
    first, second = (plain.index(label) for label in labels)
    last = re.search(r"(?:원하는|사용할|사용하는)\s*언어|언어(?:를)?\s*(?:선택|고르|고른)",
                     plain[second + len(labels[1]):])
    if not last or first >= second or not re.search(r"메뉴|Menu", plain[:first]):
        return draft
    end = second + len(labels[1]) + last.start()
    route = plain[first:end]
    if any(item not in (*labels, "OK") for item in re.findall(r"\[([^\]]+)\]", route)):
        return draft
    missing = [label for label, gap in zip(labels, (plain[first:second], plain[second:end]), strict=True)
               if not re.search(r"\bOK(?![A-Za-z])|확인\s*(?:버튼|키)", gap, re.IGNORECASE)]
    if not missing:
        return draft
    # Keep compact arrow routes chronological, including the final language OK.
    arrows = [re.search(rf"\[{re.escape(label)}\]([ \t]*[>›→][ \t]*)", draft) for label in missing]
    if all(arrows):
        for match in reversed(arrows):
            draft = draft[:match.end()] + "OK" + match[1] + draft[match.end():]
        return draft
    note = ", ".join(f"[{label}] 선택 후 OK" for label in missing)
    newline = "" if draft.endswith("\n") else "\n"
    return f"{draft}{newline}중간 메뉴에서는 {note}를 누릅니다. {ref}"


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
    if not question or len(models) != 1 or not any(word in question for word in ("벨", "토너", "언어")):
        return draft
    if not re.search(r"경로|메뉴|조작|절차|어떻게.{0,10}(?:설정|켜|바꾸|변경)|켜는\s*방법", question):
        return draft
    scope = recognition(question)
    if not scope.safe_to_apply or scope.targets != tuple(models):
        return draft
    draft_scope = recognition(draft)
    if draft_scope.status != "unspecified" and not (draft_scope.safe_to_apply and draft_scope.targets == tuple(models)):
        return draft
    if ("언어" in question and not re.search(r"터치|드라이버|앱|웹|PC|Windows|macOS|벨|토너", question, re.IGNORECASE)):
        return _language_confirmations(draft, models[0], chunks)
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
