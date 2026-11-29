"""Check the handset instruction at the LCD's fax-receiving signal against the cited step."""
import re

from src.common.model_codes import recognition


_RECEIVING = re.compile(r"\[수신\s*중\]|수신\s*중(?=.{0,15}(?:메시지|표시|뜨|나타|문구|LCD|화면))", re.I)
_BEFORE = re.compile(r"(?:표시|나타|뜨)[^.,!?\n]{0,12}(?:기\s*전|지\s*않|지\s*안|때까지(?!\s*기다))")
_OTHER_SIGNAL = re.compile(r"F/T|벨소리|벨울림|벨이\s*울")
_ACTION = re.compile(
    r"(?:송)?수화기(?:를|는|도)?\s*(?:(?:계속|그대로|다시|바로|즉시|아직|먼저)\s*)*"
    r"(?P<verb>내려\s*(?:놓|두)|놓(?=지)|들(?=고|어|지|면)|드세|드십|듭니|든\s+(?:채|상태)|쥐고)"
)
_NEGATED = re.compile(r"^(?:지\s*(?:않|말|마)|(?:으)?면\s*안)")
_ENDING = re.compile(r"(?:으십시오|으세요|습니다|세요)[.!。]?\s*$")
_CITE = re.compile(r"\[(?:MAN|QSG|BRO)-[^\[\]\n]+#p\d+#\d+\]")
_BREAK = re.compile(rf"[.!?。;；](?:[ \t]*{_CITE.pattern})*(?=[ \t]+(?!{_CITE.pattern})\S)")
_AFTER = re.compile(r"(?:표시|나타|뜨|뜬)[^.!?()]{0,9}(?:뒤|후|다음)")


def _direction(action, text):
    direction = "down" if action["verb"].startswith(("내려", "놓")) else "up"
    return f"not-{direction}" if _NEGATED.match(text[action.end():]) else direction


def _at_signal(text):
    return _RECEIVING.search(text) and not _BEFORE.search(text)


def _correct_instruction(plain, question, models, cited):
    # A handset can be lifted to answer a ring and put down once the LCD changes.
    # Do not apply the later instruction to a different stage of a procedure.
    if _BEFORE.search(plain) or (_OTHER_SIGNAL.search(plain) and not _at_signal(plain)):
        return None
    if not (_at_signal(plain) or _at_signal(question or "")):
        return None
    actions = list(_ACTION.finditer(plain))
    signal = _RECEIVING.search(plain)
    if signal:
        # A trailing parenthetical can qualify the preceding directive. In a
        # sequence of steps, only actions after the displayed signal belong to it.
        follows_action = (len(actions) == 1 and actions[0].end() < signal.start()
                          and "(" in plain[actions[0].end():signal.start()]
                          and _AFTER.search(plain[signal.end():]))
        if not follows_action:
            actions = [action for action in actions if action.start() >= signal.end()]
    if not actions:
        return None
    scope = recognition(plain)
    owners = scope.targets or models
    if not owners or (scope.targets and not set(owners).issubset(models)) or scope.outside:
        return ""
    sources = []
    for chunk in cited:
        if (chunk.document_type != "pdf" or not chunk.document_id.startswith("MAN-")
                or not set(owners).issubset(chunk.applicable_models)):
            continue
        for sentence in re.split(r"(?<=[.!?。])\s+|\n+", chunk.text):
            if not _at_signal(sentence):
                continue
            after = sentence[_RECEIVING.search(sentence).end():]
            steps = list(_ACTION.finditer(after))
            if len(steps) == 1:
                step = steps[0]
                command = after[step.start():].strip() if _ENDING.fullmatch(after[step.end():]) else None
                sources.append((_direction(step, after), command, chunk.chunk_id))
    directions = {direction for direction, _, _ in sources}
    if len(directions) != 1:
        return ""
    if all(_direction(action, plain) in directions for action in actions):
        return None
    # Never choose between several source procedures when repairing a wrong step.
    if len(sources) != 1 or not sources[0][1]:
        return ""
    _, command, chunk_id = sources[0]
    return f"{command} [{chunk_id}]"


def correction(line, question, models, cited):
    """None keeps the line; otherwise retain independent sentences and their own citations."""
    if "수화기" not in line:
        return None
    starts = [0, *(match.end() for match in _BREAK.finditer(line)), len(line)]
    parts = [line[a:b].strip() for a, b in zip(starts, starts[1:])]
    parts = [part for part in parts if part]
    changed = False
    kept = []
    # Only a shared trailing citation may carry back to a preceding sentence.
    shared = cited if not any(_CITE.search(part) for part in parts[:-1]) else []
    for part in parts:
        refs = _CITE.findall(part)
        evidence = [c for c in cited if f"[{c.chunk_id}]" in refs] if refs else shared
        revised = _correct_instruction(_CITE.sub("", part), question, models, evidence)
        changed |= revised is not None
        if revised is None:
            suffix = "" if refs else "".join(f" [{c.chunk_id}]" for c in evidence)
            kept.append(part + suffix)
        elif revised:
            kept.append(revised)
    return "\n".join(kept) if changed else None


def filter_reply(text, question, models, chunks):
    if "수화기" not in text:
        return text
    by_id = {c.chunk_id: c for c in chunks}
    kept = []
    changed = False
    for line in text.splitlines():
        ids = dict.fromkeys(ref[1:-1] for ref in _CITE.findall(line))
        replacement = correction(line, question, models, [by_id[i] for i in ids if i in by_id])
        changed |= replacement is not None
        if replacement != "":
            kept.append(line if replacement is None else replacement)
    return "\n".join(kept).strip() if changed else text
