"""Restore a skipped model-specific submenu in a cited LCD settings-lock route."""
import re

from src.common.model_codes import recognition
from src.generation.derived_reasoning import _eligible

_MODEL = r"(?:MFC|DCP|HL)-[A-Z0-9]+"
_STEP = re.compile(rf"([234])\. (?:\(({_MODEL}(?:/{_MODEL})*)\) )?"
                   r"a 또는 b를 눌러 \[([^\[\]]+)\] 옵션을 표시한 다음 OK를 누릅니다\.")
_CITE = re.compile(r"\[((?:MAN|BRO|QSG)-[^\[\]\s]+#p\d+#\d+)\]")


def requested(question, models):
    if len(models or ()) != 1 or "설정 잠금" not in question or not re.search("암호|비밀번호", question):
        return False
    scope = recognition(question)
    return scope.safe_to_apply and scope.targets == tuple(models) and bool(re.search("메뉴|경로|순서|절차", question))


def _route(model, chunks):
    groups = {}
    for c in chunks:
        if not (_eligible(c, model) and c.document_id.startswith("MAN-") and c.chunk_type == "procedure"
                and "설정 잠금 암호 설정" in (c.section or "") and model in c.section.rsplit(" › ", 1)[-1].split("/")):
            continue
        key = (c.section, c.document_id, c.version, c.source_url, c.pdf_page)
        for line in c.text.splitlines():
            match = _STEP.fullmatch(line.strip())
            if match:
                if match[2] and model not in match[2].split("/"):
                    return None
                groups.setdefault(key, []).append((int(match[1]), match[3], c, bool(match[2])))
            elif re.match(r"^[1-4]\. ", line):
                if not re.fullmatch(r"1\. 메뉴[을를] 누릅니다\.", line):
                    return None
                groups.setdefault(key, []).append((1, "메뉴", c, False))
    routes = [sorted(steps, key=lambda x: x[0]) for steps in groups.values()]
    if len(routes) == 1:
        steps = routes[0]
        if ([s[0] for s in steps] == [1, 2, 3, 4] and steps[2][3]
                and steps[3][1] == "설정 잠금" and len({s[1] for s in steps}) == 4):
            return steps
    return None


def repair(question, models, text, chunks, corpus=None):
    if not requested(question, models):
        return None
    scope = recognition(_CITE.sub("", text))
    if scope.status != "unspecified" and not (scope.safe_to_apply and scope.targets == tuple(models)):
        return None
    steps = _route(models[0], chunks)
    if not steps:
        return None
    first, parent, missing, last = (s[1] for s in steps)
    missing_ref = f"[{steps[2][2].chunk_id}]"
    validated_refs = {s[2].chunk_id for s in steps}
    omitted = re.compile(rf"\[{re.escape(first)}\]\s*[>→›]\s*\[{re.escape(parent)}\]"
                         rf"(?P<join>\s*[>→›]\s*)\[{re.escape(last)}\](?!\s*[>→›])")
    lines = text.splitlines(keepends=True)
    matches = [i for i,line in enumerate(lines) if omitted.search(line)]
    if len(matches) != 1 or f"[{missing}]" in text:
        return None
    route_line = lines[matches[0]]
    if not set(_CITE.findall(route_line)).intersection(validated_refs):
        return None
    # The abbreviated path may be followed by the same sequence in prose.
    # Only amend affirmative navigation lines with the original menu sources.
    for i,line in enumerate(lines):
        if not set(_CITE.findall(line)).intersection(validated_refs):
            continue
        if re.search(r"않|아닌|금지|대신|취소|말고|잘못|불가|생략|건너뛰|누르지|선택하지|다른\s*모델", line):
            return None
        updated = omitted.sub(lambda m: m[0].replace(f"[{last}]", f"[{missing}]{m['join']}[{last}]"), line)
        updated = re.sub(rf"((?:a\s*또는\s*b|▲\s*또는\s*▼)로 )(?=\[{re.escape(last)}\][을를] 표시)",
                         rf"\g<1>[{missing}] 옵션을 선택해 OK를 누른 다음 \g<1>", updated)
        if updated != line:
            lines[i] = updated.rstrip("\r\n") + " " + missing_ref + updated[len(updated.rstrip("\r\n")):]
    return "".join(lines), chunks
