"""Bounded, opt-in recovery of explicitly scoped manual evidence.

No question IDs, page/answer constants, extra embeddings, or generated facts.
Ambiguous source links and incomplete groups leave the baseline unchanged.
"""
from __future__ import annotations

import re

from src.retrieval.tokenizer import tokenize

_ACTION = re.compile(r"변경|바꾸|재설정|초기화|리셋|교체|청소|설정|조작|절차|방법|어떻게")
_CAUSE = re.compile(r"원인|이유|왜|때문|무엇이 문제")
_REFERENCE = re.compile(
    r"관련\s*(?:정보|내용)\s*[:：]\s*(.+?)(?=\s*(?:uu\s*)?관련\s*(?:정보|내용)\s*[:：]|[\r\n•]|$)")
_NEGATIVE = re.compile(r"아니라|아닌|말고|대신|제외|하지\s*않|없이")
_ORIENTATION = re.compile(r"인쇄\s*(?:면|할\s*면)|어느\s*면|어떤\s*면")
_TRAY = re.compile(r"용지함")
_OTHER_FEED = re.compile(r"수동\s*(?:공급|급지)|다용도\s*용지함|후면\s*급지")
_OTHER_MEDIA = re.compile(r"봉투|라벨|엽서|투명|인화지|사진|포토|photo|A3|Legal", re.I)
_PLAIN_MEDIA = re.compile(r"낱장\s*용지|일반\s*(?:용지|종이)|보통\s*용지")
_TRAY_VARIANT = re.compile(r"(?:제?\s*[2-9]\s*번?\s*용지함|용지함\s*[2-9]|상단\s*용지함|하단\s*용지함)")
_TRAY_ORIENTATION = re.compile(r"인쇄(?:할)?\s*면[^.\n]{0,45}(?:향하|향하도록|방향)")
_RECEIVER_LABEL = re.compile(r"(?:송수화기|수화기)를?\s*드는\s*(?:다른\s*)?방법")
_TONE_LABEL = re.compile(r"팩스(?:를)?\s*수신하려면")
_MANUAL_MODE = re.compile(r"수동\s*모드|\[수동\]")
_OTHER_MODE = re.compile(r"팩스\s*전용|팩스/전화|외부\s*TAD|자동\s*응답")
_REMOTE_CODE = re.compile(r"원격\s*(?:(?:활성화|비활성화)\s*)?코드")
_REMOTE_ACCESS = re.compile(r"원격\s*(?:액세스|접근|검색)\s*코드")
_CHANGE = re.compile(r"변경|바꾸|바꿀|수정|새\s*코드")
_TABLE_REF = re.compile(r"(?:테이블|표)(?:의|에\s*있는|에서)\s*(?:버튼|키)")
_RECEIVER = re.compile(r"송수화기|수화기")
_TONE = re.compile(r"팩스\s*톤|비프음")
_GENERIC = {"설정", "방법", "절차", "원인", "관련", "정보", "내용", "제품", "모델", "사용", "교체",
            "변경", "재설정", "초기화", "드라이버", "확인", "오류", "단계", "다음"}


def classify(question: str) -> str | None:
    """Trigger only explicit concepts; never infer a device or operating mode."""
    # "Instead of lifting the handset" is an explicit alternative action,
    # not an exclusion of the requested operation.
    polarity = re.sub(r"(?:송수화기|수화기)(?:를)?\s*(?:드는\s*것\s*)?대신", "송수화기", question)
    if _NEGATIVE.search(polarity):
        return None
    if (_TRAY.search(question) and _ORIENTATION.search(question)
            and not _OTHER_FEED.search(question) and not _OTHER_MEDIA.search(question)
            and not _TRAY_VARIANT.search(question)):
        return "tray_orientation"
    if _REMOTE_CODE.search(question) and _CHANGE.search(question) and not _REMOTE_ACCESS.search(question):
        return "code_change"
    if re.search(r"버튼|누르|눌러|키(?:를|는|가|로|\s|$)", question) and bool(_RECEIVER.search(question)) != bool(_TONE.search(question)):
        return "table_reference"
    if _CAUSE.search(question) and _ACTION.search(question):
        return "cause_procedure"
    return None


def _scope(c, model):
    return c.document_type == "pdf" and model in c.applicable_models


def _leaf(c):
    # Model headings and local subheadings follow the main breadcrumb.
    return (c.section or "").split("›", 1)[0].split(">")[-1].strip()


def _norm(s):
    return re.sub(r"\s+", "", s).casefold()


def _unique(chunks):
    items = {c.chunk_id: c for c in chunks}
    return tuple(items.values()) if len(items) == 1 else ()


def _ordered(chunks):
    def key(c):
        suffix = c.chunk_id.rsplit("#", 1)[-1]
        return c.pdf_page, int(suffix) if suffix.isdigit() else 0, c.chunk_id
    return sorted(chunks, key=key)


def _same_page_next(a, b):
    """Canonical consecutive IDs; synthetic/noncanonical IDs are not proof."""
    first = re.fullmatch(r"(.+)#p(\d+)#(\d+)", a.chunk_id)
    second = re.fullmatch(r"(.+)#p(\d+)#(\d+)", b.chunk_id)
    return bool(first and second and first.groups()[:2] == second.groups()[:2]
                and int(second[3]) == int(first[3]) + 1)


def _plain_tray(c):
    leaf = _leaf(c)
    # A combined plain-sheet / photo heading is allowed only when it
    # explicitly includes plain sheets; a photo-only heading is not.
    special = _OTHER_MEDIA.search(leaf)
    return (_TRAY.search(leaf) and re.search(r"넣기|적재", leaf)
            and not _OTHER_FEED.search(c.section or "")
            and not _TRAY_VARIANT.search(c.section or "")
            and (not special or (_PLAIN_MEDIA.search(leaf)
                                 and not re.search(r"봉투|라벨|엽서|투명|인화지|A3|Legal", leaf, re.I))))


def _label_matches(c, label, opposite):
    # table_rows serializes the label before the first colon. Require it;
    # an unlabeled cell or a neighboring operation is not evidence of a link.
    head, sep, body = c.text.partition(":")
    return bool(sep and body.strip() and label.search(head) and not opposite.search(head))


def _terms(text):
    return {t for t in tokenize(text) if len(t) >= 2 and t not in _GENERIC}


def _procedure_group(pool, document_id, title):
    found = [c for c in pool if c.document_id == document_id
             and _norm(_leaf(c)) == _norm(title) and c.chunk_type == "procedure"]
    # Multiple fragments are kept together, but never guess among distinct
    # model-local procedures or unbounded groups.
    if not found or len(found) > 3 or len({c.section for c in found}) != 1:
        return ()
    ordered = _ordered(found)
    if any(b.pdf_page - (a.pdf_page_end or a.pdf_page) > 1 for a, b in zip(ordered, ordered[1:])):
        return ()
    numbers = [int(n) for c in ordered
               for n in re.findall(r"(?:^|\s)(\d{1,2})\.\s", c.text)]
    if not numbers or numbers != list(range(1, len(numbers) + 1)):
        return ()
    return tuple(ordered)


def required(question, model, ranked, corpus):
    """Find a complete, bounded group in the original model-scoped corpus."""
    kind = classify(question)
    if not kind or not ranked:
        return ()
    pool = [c for c in corpus if _scope(c, model)]
    anchors = [c for c in ranked[:5] if _scope(c, model)]
    if kind == "tray_orientation":
        return _unique(c for c in pool
                       if c.chunk_type in {"procedure", "text"}
                       and _plain_tray(c) and _TRAY_ORIENTATION.search(c.text))
    if kind == "code_change":
        # The operation heading, not the unrelated remote-access code.
        sections = {(c.document_id, _leaf(c)) for c in pool
                    if _REMOTE_CODE.search(_leaf(c)) and _CHANGE.search(_leaf(c))
                    and not _REMOTE_ACCESS.search(_leaf(c))}
        if len(sections) != 1:
            return ()
        doc, title = next(iter(sections))
        steps = _procedure_group(pool, doc, title)
        if not steps:
            return ()
        info = [c for c in pool if c.document_id == doc and _norm(_leaf(c)) == _norm(title)
                and _REMOTE_CODE.search(c.text) and re.search(r"자리|숫자|문자|사전\s*설정", c.text)
                and c.chunk_id not in {s.chunk_id for s in steps}
                and c.chunk_type == "text"]
        if len(info) > 1:
            return ()
        if (re.search(r"자리|형식|문자|숫자|구성", question)
                and not any(re.search(r"자리|숫자|문자", c.text) for c in (*info, *steps))):
            return ()
        return tuple(_ordered([*info, *steps]))
    if kind == "table_reference":
        cue = _RECEIVER if _RECEIVER.search(question) else _TONE
        label, other_label = ((_RECEIVER_LABEL, _TONE_LABEL) if cue is _RECEIVER
                              else (_TONE_LABEL, _RECEIVER_LABEL))
        # These table labels occur in manual-reception instructions. Other
        # modes cannot borrow a manual-mode action.
        if _OTHER_MODE.search(question):
            return ()
        groups = []
        for anchor in anchors:
            if anchor.chunk_type not in {"text", "procedure"} or not cue.search(anchor.text):
                continue
            refs = list(_TABLE_REF.finditer(anchor.text))
            if len(refs) != 1:
                continue
            before = re.split(r"[.!?]\s+", anchor.text[:refs[0].start()])[-1]
            opposite = _TONE if cue is _RECEIVER else _RECEIVER
            if not cue.search(before) or opposite.search(before):
                continue
            if not _MANUAL_MODE.search((anchor.section or "") + " " + anchor.text):
                continue
            # Follow only the contiguous table immediately after this text.
            # Keep other-model rows for boundary detection, never for packing.
            siblings = _ordered(c for c in corpus if c.document_id == anchor.document_id
                                and c.pdf_page == anchor.pdf_page)
            pos = next((i for i, c in enumerate(siblings) if c.chunk_id == anchor.chunk_id), None)
            if pos is None:
                continue
            rows = []
            previous = anchor
            for c in siblings[pos + 1:pos + 6]:
                if (c.chunk_type != "table_row" or c.section != anchor.section
                        or not _same_page_next(previous, c)):
                    break
                if not _label_matches(c, label, other_label):
                    break
                if _scope(c, model):
                    rows.append(c)
                previous = c
            # Require exactly one explicitly model-scoped row; a whole
            # unscoped table or two possible rows is not a reliable link.
            if len(rows) == 1 and set(rows[0].applicable_models) < set(anchor.applicable_models):
                groups.append((anchor, rows[0]))
        unique = {tuple(c.chunk_id for c in g): g for g in groups}
        return next(iter(unique.values())) if len(unique) == 1 else ()

    # A cause+procedure question may resolve a literal cross-reference on
    # a retrieved cause row. The target must be a real section heading and
    # share a non-generic question term. No guessed neighbouring pages.
    qterms = _terms(question)
    after_event = re.search(r"(교체|설치|보충)\s*(?:한|했|하였|하고|해|된)?\s*(?:후|뒤|는데|지만|도|더라도)", question)
    requested_actions = set(re.findall(
        r"(재설정|초기화|리셋|교체|청소)\s*(?:하는\s*)?(?:방법|절차|하려면|하는\s*법)", question))
    groups = {}
    for anchor in anchors:
        if anchor.chunk_type not in {"table_row", "text"}:
            continue
        if not re.search(r"원인|경우|때문|않|실패|문제", anchor.text):
            continue
        previous_end = 0
        for match in _REFERENCE.finditer(anchor.text):
            ref = match.group(1)
            # Limit to the clause block immediately preceding THIS reference,
            # never inherit an earlier reference's condition.
            preceding = anchor.text[previous_end:match.start()]
            previous_end = match.end()
            if after_event:
                event = re.escape(after_event.group(1))
                if not re.search(event + r"\s*(?:한|했|하였|하고|해|된)?\s*(?:후|뒤|는데|지만|도|더라도)", preceding):
                    continue
                # A merged row can contain separate conditions. Require an
                # explicit remaining symptom and an operation in this block.
                if not re.search(r"계속|여전히|표시|발생|경우|오류|문제", preceding):
                    continue
            targets = {(c.document_id, _leaf(c)) for c in pool
                       if c.document_id == anchor.document_id and c.chunk_type == "procedure"
                       and _leaf(c) and _norm(ref).rstrip(".。") == _norm(_leaf(c)).rstrip(".。")
                       and qterms & _terms(_leaf(c))}
            # Only a uniquely matching heading; a literal reference is not
            # permission to merge an unrelated procedure.
            if len(targets) != 1:
                continue
            doc, title = next(iter(targets))
            if requested_actions and not any(action in title for action in requested_actions):
                continue
            # A completed replacement and a reset are distinct operations.
            # Never select a reset from a generic symptom without explicit
            # replacement context when the source imposes that condition.
            if re.search(r"재설정|초기화|리셋", title):
                if not re.search(r"재설정|초기화|리셋", preceding):
                    continue
                if not after_event and re.search(r"교체.{0,15}(?:후|뒤|경우)", preceding):
                    continue
            steps = _procedure_group(pool, doc, title)
            if not steps or anchor.chunk_id in {s.chunk_id for s in steps}:
                continue
            # Keep an original prerequisite/warning if it lives in a
            # separate chunk in the same operation section.
            guards = [c for c in pool if c.document_id == doc
                      and _norm(_leaf(c)) == _norm(title)
                      and c.chunk_type == "text"
                      and re.search(r"하지\s*마십시오|하지\s*마세요|하지\s*않을\s*경우|하지\s*않으면", c.text)]
            if len(guards) > 1:
                continue
            if guards and not after_event and re.search(r"교체", guards[0].text):
                continue
            group = (anchor, *guards, *steps)
            groups[tuple(c.chunk_id for c in group)] = group
    return next(iter(groups.values())) if len(groups) == 1 else ()


def pack(group, ranked, baseline, *, limit, render):
    """Keep original source chunks, existing count and rendered byte budget."""
    ids = {c.chunk_id for c in group}
    rank = {c.chunk_id: i for i, c in enumerate(ranked)}
    limit = min(limit, len(baseline))
    outside = [c for c in group if c.chunk_id not in rank]
    if not ids or len(ids) != len(group) or len(group) > limit or len(outside) > 3:
        return ()
    # These are pinned-corpus sources, not ranked hits. Append them only
    # to the local ordering used to render Context; never mutate retrieval.
    offset = len(rank)
    rank.update((c.chunk_id, offset + i) for i, c in enumerate(outside))
    if ids <= {c.chunk_id for c in baseline}:
        return ()
    size = lambda cs: len(render(cs).encode("utf-8"))
    order = lambda cs: tuple(sorted(cs, key=lambda c: rank[c.chunk_id]))
    if any(c.chunk_id not in rank for c in baseline):
        return ()
    budget = size(baseline)
    chosen = order(group)
    if size(chosen) > budget:
        return ()
    for c in baseline:
        if len(chosen) >= limit:
            break
        if c.chunk_id in {x.chunk_id for x in chosen}:
            continue
        if any(c.text == x.text and set(c.applicable_models) == set(x.applicable_models) for x in chosen):
            continue
        trial = order((*chosen, c))
        if size(trial) <= budget:
            chosen = trial
    return chosen
