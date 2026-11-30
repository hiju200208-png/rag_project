"""Check the handset instruction at the LCD's fax-receiving signal against the cited step."""
import re

from src.common.model_codes import recognition
from src.generation.derived_reasoning import _eligible
from src.retrieval import scoped_evidence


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


def _receiving_and_code_change(question):
    if not (_at_signal(question) and "수화기" in question
            and re.search(r"팩스\s*감지(?:를|가|는)?\s*(?:켜|켠|On(?![a-z])|활성화)", question, re.I)
            and re.search(r"몇\s*자리|자릿수|자리\s*수", question)
            and re.search(r"메뉴|경로", question)
            and scoped_evidence.classify(question) == "code_change"):
        return False
    if re.search(r"Off|끄|꺼|해제|않|아니|못|기본값|초기값|외부 TAD의 설정|가격|비용|시간|횟수|비교", question, re.I):
        return False
    # Account for every question in the compound request before returning a full answer.
    for clause in re.split(r"[.!?。？！]+|(?:그리고|아울러|추가로|또한?)\s+", question):
        if (clause.strip() and not re.search(r"팩스\s*감지|수화기|수신\s*중|원격\s*코드", clause)
                and not re.fullmatch(r"\s*(?:이때|그때)?\s*(?:어떻게|무엇을)\s*(?:해야\s*)?(?:하나요|합니까|할까요)\s*", clause)):
            return False
    return True


def reception_with_remote_codes(question, models, ranked):
    """Recover both the displayed-signal action and the matching panel's code menu."""
    if len(models) != 1 or not _receiving_and_code_change(question):
        return None
    scope = recognition(question)
    if not scope.safe_to_apply or scope.targets != tuple(models):
        return None
    manual = [c for c in ranked if c.document_id.startswith("MAN-") and _eligible(c, models[0])]
    group = scoped_evidence.required(question, models[0], manual, manual)
    if len(group) != 2 or [c.chunk_type for c in group] != ["text", "procedure"]:
        return None
    code, panel = group
    if models[0] not in (panel.section or "").split(" › ")[-1].split("/"):
        return None
    rule = re.search(r"(?:^|\.\s+)([^.\n]*?숫자 [0-9]-[0-9], \* 또는 #을 사용하여 "
                     r"(?:[가-힣]+|\d+) 자리 원격 코드로 변경해 보십시오\.)", code.text)
    # The first two buttons and every subsequent selection/confirmation must
    # belong to a single physical-panel procedure, never its touchscreen neighbor.
    select = r"\d+\. a 또는 b를 눌러 \[([^\]]+)\] 옵션을 표시한 다음 OK를 누릅니다\."
    steps = panel.text.strip().splitlines()
    path = [m[1] for s in steps if (m := re.match(select, s))]
    final = ["새 원격 활성화 코드를 입력한 다음 OK를 누릅니다.", "새 원격 비활성화 코드를 입력한 다음 OK를 누릅니다.",
             "중지/나가기을 누릅니다."]
    if (not rule or steps[:2] != ["1. (팩스)을 누릅니다.", "2. 메뉴을 누릅니다."]
            or path[-2:] != ["원격 코드", "설정"] or len(steps) != len(path) + 5
            or [re.sub(r"^\d+\. ", "", s) for s in steps[-3:]] != final):
        return None
    receiving = [c for c in manual if c.chunk_type == "text" and (c.section or "").endswith("> 팩스 감지 설정")
                 and c.text.startswith("팩스 감지가 On인 경우:") and "팩스 감지가 Off인 경우:" in c.text]
    if len(receiving) != 1 or len({(c.document_id, c.source_url, c.version) for c in (*group, *receiving)}) != 1:
        return None
    signal = receiving[0]
    on = signal.text.partition("팩스 감지가 Off인 경우:")[0]
    command = re.search(r"LCD에 \[수신 중\](?:이\(가\)|이|가) 표시되거나,[^.\n]*? 경우 "
                        r"(송수화기를 (?:다시 )?내려\s*놓습니다\.)", on)
    if not command:
        return None
    menu = " → ".join(["팩스 버튼", "메뉴", *(f"[{label}]" for label in path)])
    reply = (f"팩스 감지가 켜져 있을 때 LCD에 [수신 중]이 표시되면 {command[1]} [{signal.chunk_id}]\n"
             f"{rule[1]} [{code.chunk_id}]\n"
             f"{menu} 순서로 선택하고 각 메뉴 항목에서 OK를 누릅니다. 새 원격 활성화 코드와 원격 비활성화 코드를 "
             f"차례로 입력해 각각 OK로 확인한 뒤 중지/나가기를 누릅니다. [{panel.chunk_id}]")
    return reply, (signal, code, panel)
