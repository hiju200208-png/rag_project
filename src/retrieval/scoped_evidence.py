"""Bounded, opt-in recovery of explicitly scoped manual evidence.

No question IDs, page/answer constants, extra embeddings, or generated facts.
Ambiguous source links and incomplete groups leave the baseline unchanged.
"""
from __future__ import annotations

import re
from itertools import combinations

from src.retrieval.tokenizer import tokenize

_ACTION = re.compile(r"변경|바꾸|재설정|초기화|리셋|교체|청소|설정|조작|절차|방법|어떻게")
_CAUSE = re.compile(r"원인|이유|왜|때문|무엇이 문제")
_REFERENCE = re.compile(
    r"관련\s*(?:정보|내용)\s*[:：]\s*(.+?)(?=\s*(?:(?:uu|→)\s*)?관련\s*(?:정보|내용)\s*[:：]|[\r\n•]|$)")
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
_ACTIVATION = re.compile(r"(?<!비)활성화\s*코드")
_DEACTIVATION = re.compile(r"비활성화\s*코드")
_DEFAULT_CODE = re.compile(r"기본값|기본\s*코드|사전\s*설정|초기\s*(?:값|코드)")
_TAD = re.compile(r"외부\s*(?:TAD|자동\s*(?:전화\s*)?응답기|전화\s*응답기)|자동\s*(?:전화\s*)?응답기|(?<![A-Za-z])TAD(?![A-Za-z])", re.I)
_RING = re.compile(r"벨\s*(?:소리|울림|울리|횟수|은|을|이)|벨\s*몇|링\s*(?:횟수|지연|카운트)|(?:몇\s*(?:번|회)|[0-9]+\s*(?:번|회))\s*울")
_RING_DELAY = re.compile(r"벨\s*(?:소리|울림)?\s*지연|링\s*지연")
_SETUP = re.compile(r"설치|연결|설정|권장|몇\s*(?:회|번)|이내|응답|받도록|받아야|(?:전화선|회선)[^?!.]{0,45}(?:달고|달아|달려|달려고|물리|붙이|붙여)")
_FAULT_CONTEXT = re.compile(r"(?:장애|문제|오류|실패|고장)(?:를|을)?\s*(?:예방|방지|피하|막으)|(?:장애|문제|오류|실패|고장)(?:가|이)?\s*(?:없도록|생기지\s*않도록)")
_FAULT = re.compile(r"장애|문제|오류|실패|고장|테스트|수신\s*(?:불가|안|못)|(?:팩스|전화)[^?!.]{0,15}(?:안\s*되|못\s*받|받지\s*못)|줄이|낮추")
_TAD_HEADING = re.compile(r"외부\s*TAD\s*\(\s*자동\s*응답기\s*\)\s*$", re.I)
_MANUAL_CONTEXT = re.compile(r"(?:[\w-]+(?:를|을|는|은)?\s+)?수동\s*(?:수신\s*)?모드(?:로|를|에서)?(?:\s*(?:쓰고|사용하고)\s*있습니다)?[.。]?")

_TAD_CONNECT_HEADING = re.compile(r"외부\s*TAD\s*연결\s*$", re.I)
_TROUBLE_SECTION = re.compile(r"문제\s*해결|장애\s*대처|전화\s*(?:및|와)\s*팩스\s*문제")
_DELAY_REQUEST = re.compile(r"(?:적용|영향|효력|동작|유효|무시|사용|필요|작동|설정)")
_PREREQUISITE = re.compile(r"하지\s*마십시오|하지\s*마세요|하지\s*않을\s*경우|하지\s*않으면|해야\s*합니다|경우에만|때에만|교체하면|교체한\s*경우|전제|필수|중요")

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
    polarity = re.sub(r"(?:송수화기|수화기)(?:를)?\s*(?:(?:드는\s*(?:것\s*)?)?대신|들지\s*않고)", "송수화기", question)
    # Only explicit prevention is not an actual troubleshooting request.
    polarity = _FAULT_CONTEXT.sub("예방", polarity)
    if _NEGATIVE.search(polarity):
        return None
    kinds = []
    if (_TRAY.search(question) and _ORIENTATION.search(question)
            and not _OTHER_FEED.search(question) and not _OTHER_MEDIA.search(question)
            and not _TRAY_VARIANT.search(question)):
        kinds.append("tray_orientation")
    if _REMOTE_CODE.search(question) and _CHANGE.search(question) and not _REMOTE_ACCESS.search(question):
        kinds.append("code_change")
    if re.search(r"버튼|누르|눌러|키(?:를|는|가|로|\s|$)", question) and bool(_RECEIVER.search(question)) != bool(_TONE.search(question)):
        kinds.append("table_reference")
    if _TAD.search(question) and _RING.search(question) and _SETUP.search(question) and not _FAULT.search(polarity):
        kinds.append("tad_setup")
    if len(kinds) > 1:
        return None  # independent domains are not certified by one group
    if kinds:
        return kinds[0]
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
    # The parser prepends the page title and hierarchical table headers.
    field = head.rsplit("›", 1)[-1].strip()
    return bool(sep and body.strip() and label.search(field) and not opposite.search(field))


def _model_table_header(c, anchor, label, opposite):
    """Recognize only a pure, same-scope column heading; never a value row."""
    if c.chunk_type != "table_row" or set(c.applicable_models) != set(anchor.applicable_models):
        return False
    head, sep, body = c.text.strip().partition(":")
    field = head.rsplit("›", 1)[-1].strip()
    return bool(sep and re.fullmatch(r"적용\s*가능한\s*모델", field)
                and label.fullmatch(body.strip()) and not opposite.search(body))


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
    # Materialize once: callers may pass a generator.
    corpus = tuple(corpus)
    pool = [c for c in corpus if _scope(c, model)]
    anchors = [c for c in ranked[:5] if _scope(c, model)]
    if kind == "tray_orientation":
        return _unique(c for c in pool
                       if c.chunk_type in {"procedure", "text"}
                       and _plain_tray(c) and _TRAY_ORIENTATION.search(c.text))
    if kind == "tad_setup":
        # The installation chapter and troubleshooting tables describe
        # different operating situations. Do not infer the answer value.
        ring = _unique(c for c in pool if _TAD_HEADING.fullmatch(_leaf(c))
                       and c.chunk_type == "text" and not _TROUBLE_SECTION.search(c.section or "")
                       and _RING.search(c.text) and re.search(r"권장", c.text)
                       and re.search(r"응답", c.text))
        if not ring:
            return ()
        # The product's own ring-delay applicability is a separate fact
        # from the external device's recommended ring count.
        if _RING_DELAY.search(question) and _DELAY_REQUEST.search(question):
            connection = _unique(c for c in pool if c.document_id == ring[0].document_id
                                 and _TAD_CONNECT_HEADING.fullmatch(_leaf(c))
                                 and not _TROUBLE_SECTION.search(c.section or "")
                                 and _RING_DELAY.search(c.text)
                                 and re.search(r"적용되지\s*않|적용하지\s*않", c.text))
            if not connection:
                return ()
            return (*ring, *connection)
        return ring
    if kind == "code_change":
        # Defaults are distinct from change procedures. The source itself
        # may disagree; leave default-value requests to the normal policy.
        if _DEFAULT_CODE.search(question):
            return ()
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
        body = " ".join(c.text for c in steps)
        if (_ACTIVATION.search(question) and not _ACTIVATION.search(body)) or (
                _DEACTIVATION.search(question) and not _DEACTIVATION.search(body)):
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
        # Search the existing ranked pool without moving any rank.
        for anchor in ranked[:20]:
            if not _scope(anchor, model) or anchor.chunk_type not in {"text", "procedure"} or not cue.search(anchor.text):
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
                # The parser emits a pure model-column heading before its
                # scoped value rows. Allow it only at the immediate start of
                # this contiguous table, never across the next operation.
                if previous is anchor and _model_table_header(c, anchor, label, other_label):
                    previous = c
                    continue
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
    after_event = _completed_action(question)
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
                      and _PREREQUISITE.search(c.text)]
            if len(guards) > 1:
                continue
            if guards and not after_event and re.search(r"교체", guards[0].text):
                continue
            if re.search(r"재설정|초기화|리셋", title):
                prerequisite_text = " ".join(c.text for c in (*guards, *steps))
                if (re.search(r"교체", prerequisite_text) and _PREREQUISITE.search(prerequisite_text)
                        and not after_event):
                    continue
            group = (anchor, *guards, *steps)
            groups[tuple(c.chunk_id for c in group)] = group
    return next(iter(groups.values())) if len(groups) == 1 else ()


def _question_terms(text):
    # Candidate relevance signal only; never a factual coverage certificate.
    return {t for t in _terms(text) if not re.fullmatch(r"(?:mfc|dcp|hl)[a-z0-9]+", t, re.I)} - {
        "어떤", "무엇", "해야", "알려", "주세요", "경우", "가능", "설명",
        "공식", "매뉴얼", "사용자", "프린터", "여부", "적용", "각각"
    }


def complete_section(question, models, ranked, baseline, *, render):
    """Consider one same-section complementary source within the baseline budget."""
    if len(models) != 1 or not baseline:
        return baseline
    query = _question_terms(question)
    if len(query) < 3:
        return baseline
    budget = len(render(baseline).encode("utf-8"))
    present = {c.chunk_id for c in baseline}
    for anchor in baseline:
        if not anchor.section or len(query & _question_terms(anchor.text + " " + anchor.section)) < 2:
            continue
        for source in ranked:
            if (source.chunk_id in present or source.chunk_type == anchor.chunk_type
                    or source.document_id != anchor.document_id or source.section != anchor.section
                    or abs(source.pdf_page - anchor.pdf_page) > 1 or not _scope(source, models[0])):
                continue
            if len(query & _question_terms(source.text)) < 2:
                continue
            for old in reversed(baseline[1:]):
                if (old == anchor or old.section == anchor.section or old.chunk_type != "text"
                        or not _single_scope_unit(old) or _PREREQUISITE.search(old.text)
                        or query & _question_terms(old.text)):
                    continue
                trial = [source if c == old else c for c in baseline]
                if len(render(trial).encode("utf-8")) <= budget:
                    return trial
    return baseline


def add_linked_continuation(question, models, ranked, baseline, *, render, budget):
    """Add at most one adjacent source with a new, explicit query anchor."""
    if len(models) != 1 or not baseline:
        return baseline
    from src.retrieval.manual_terms import manual_expansion_terms

    query = _question_terms(question)
    named_terms = query | _question_terms(" ".join(manual_expansion_terms(question)))
    anchor_terms = [_question_terms(c.text) for c in baseline]
    missing = query - set().union(*anchor_terms)
    present = {c.chunk_id for c in baseline}
    candidates = []
    for rank, source in enumerate(ranked):
        if source.chunk_id in present or not _scope(source, models[0]) or not source.section:
            continue
        terms = _question_terms(source.text)
        novel = terms & missing
        if len(terms & named_terms) < 2:
            continue
        for i, anchor in enumerate(baseline):
            if source.document_id != anchor.document_id or abs(source.pdf_page - anchor.pdf_page) > 1:
                continue
            sections = (source.section.split(" › ")[0], (anchor.section or "").split(" › ")[0])
            if sections[0] != sections[1] or not (query & (anchor_terms[i] | _question_terms(sections[1]))):
                continue
            title_words = _question_terms(sections[1].rsplit(" > ", 1)[-1])
            named_pair = (source.pdf_page == anchor.pdf_page and anchor.chunk_type == "text"
                          and source.chunk_type == "procedure" and re.match(r"^\s*1\.\s", source.text)
                          and len(title_words) >= 3 and title_words <= named_terms)
            if not (novel or named_pair):
                continue
            position = i + ((source.pdf_page, source.chunk_id) > (anchor.pdf_page, anchor.chunk_id))
            candidates.append((not named_pair, -len(novel), rank, position, source))
            break
    for generic, _, _, position, source in sorted(candidates, key=lambda candidate: candidate[:3]):
        trial = [*baseline[:position], source, *baseline[position:]]
        if len(render(trial).encode("utf-8")) <= budget + (0 if generic else 200):
            return trial
    return baseline


_REPLACED = re.compile(r"(교체)\s*(?:했|하였|됐|되었|완료\s*(?:했|하였|한)|(?:한|된)\s*(?:상태|(?:뒤|후)(?:에도|\s+(?=오류|고장|문제))))")
_REPLACEMENT_PLANNED = re.compile(r"교체\s*(?:할\s*(?:예정|계획|생각|때|경우)|하려|하기\s*전|하게\s*되면|하면)")
_REPLACEMENT_NOT_DONE = re.compile(r"교체\s*(?:하지\s*않|안\s*(?:했|함)|못\s*했)|(?:아직\s*)?(?:안|못)\s*교체")
_REPLACEMENT_UNCERTAIN = re.compile(
    r"교체\s*(?:했는지|됐는지|여부|됐을\s*수|했을\s*수|했다고\s*(?:들었|추정))"
    r"|교체\s*(?:한|된)\s*(?:뒤|후).{0,46}(?:예정|계획|하려고|하면|될까요)"
)


def replacement_state(question: str) -> str:
    """Read the stated premise, preserving uncertainty and mixed premises."""
    states = [state for state, pattern in (("completed", _REPLACED), ("planned", _REPLACEMENT_PLANNED),
                                          ("not_done", _REPLACEMENT_NOT_DONE)) if pattern.search(question)]
    return states[0] if len(states) == 1 and not _REPLACEMENT_UNCERTAIN.search(question) else "unknown"


def _completed_operation(question: str) -> str | None:
    match = _completed_action(question)
    return match.group(1) if match else None


def _completed_action(question):
    """Only an explicitly completed action may justify dropping old instructions."""
    if "교체" in question:
        return _REPLACED.search(question) if replacement_state(question) == "completed" else None
    if re.search(r"예정|하려고|할\s*계획|하지\s*않|아직|한다면|할\s*경우|하면", question):
        return None
    return re.search(r"(교체|설치|보충)\s*(?:했(?:는데|지만|고|습니다|어요)|하였(?:는데|지만|고|습니다)|완료(?:했|한)|한\s*(?:후|뒤)(?:에도|에도 불구하고))", question)


def _error_row_labels(chunk):
    """Read complete error-table blocks only; unlabelled continuations are ambiguous."""
    lines = chunk.text.strip().splitlines()
    if chunk.chunk_type != "table_row" or not lines or not re.fullmatch(
            r"오류\s*메시지\s*›\s*원인\s*:\s*조치", lines[0]):
        return set()
    labels = set()
    for line in lines[1:]:
        match = re.match(r"^\[([^\]]+)\]\s*›", line.strip())
        if not match:
            return set()
        labels.add(_norm(match[1]))
    return labels


def _single_scope_unit(c):
    """Do not discard a merged row, procedure, or multi-condition paragraph.

    This is a conservative shape check, not proof that a sentence is irrelevant.
    """
    text = c.text.strip()
    if c.chunk_type not in {"text", "table_row"} or not text:
        return False
    if re.search(r"[\r\n•;；]|(?:^|\s)\d{1,2}\.\s|[.!?。]\s+\S", text):
        return False
    if text.count(":") + text.count("：") > 1:
        return False
    return not re.search(r"및|또한|그리고|동시에|별도로|이외|다른\s*조건|전화선|수신\s*모드|연결\s*조건|경우|때에는|이후|이전", text)


def _scope_conflict(question, kind, c, group):
    """Only explicit alternate situations, not a generic relevance score."""
    section = c.section or ""
    if not any(c.document_id == x.document_id for x in group):
        return False
    if kind == "tad_setup" and c.chunk_type == "table_row" and _TROUBLE_SECTION.search(section):
        # A newline alone is not a second fact. Accept a single diagnostic
        # row wrapped across lines; reject additional labelled fields/conditions.
        lines = [line.strip() for line in c.text.splitlines() if line.strip()]
        if len(lines) > 1:
            if any(re.search(r"[:：]|[•;；]|^\d+[.)]\s|전화선|수신\s*모드|연결\s*조건|다른\s*조건|주의|경고|(?:및|또한|그리고)\s", line)
                   for line in lines[1:]):
                return False
            flat = " ".join(lines)
            if not _PREREQUISITE.search(flat) and not re.search(r"전화선|수신\s*모드|연결\s*조건|다른\s*조건|주의|경고", flat):
                return bool(_TAD.search(flat) and _RING.search(flat)
                            and re.search(r"조정|줄이|낮추|테스트|장애", flat)
                            and all(_TAD.search(line) or _RING.search(line) or re.fullmatch(r"(?:조정|줄이|낮추|테스트)[^:：]*", line)
                                    for line in lines))
    if not _single_scope_unit(c):
        return False
    if kind == "tray_orientation":
        return bool(_OTHER_FEED.search(section) or _TRAY_VARIANT.search(section)
                    or (_OTHER_MEDIA.search(_leaf(c)) and not _PLAIN_MEDIA.search(_leaf(c))))
    if kind == "tad_setup":
        return bool(c.chunk_type == "table_row" and _TROUBLE_SECTION.search(section)
                    and _TAD.search(c.text) and _RING.search(c.text)
                    and re.search(r"조정|줄이|낮추|테스트|장애", c.text))
    if kind == "code_change":
        # Remote access/retrieval codes are not activation/deactivation codes.
        # Do not remove shared instructions, format facts or requested codes.
        return bool(_REMOTE_ACCESS.search(_leaf(c)) and _REMOTE_ACCESS.search(c.text)
                    and not _ACTIVATION.search(c.text) and not _DEACTIVATION.search(c.text)
                    and not _REMOTE_ACCESS.search(question))
    if kind == "cause_procedure":
        # A completed action is history, not the requested next operation.
        # Only a single-scope explanation of how to perform that old action
        # can be replaced; diagnostic rows and procedures remain protected.
        historical = _completed_action(question)
        if not historical or c.chunk_type != "text":
            return False
        action = historical.group(1)
        leaf = _leaf(c)
        explicit_new = re.search(r"(재설정|초기화|리셋|청소)\s*(?:하는\s*)?(?:방법|절차|하려면|하는\s*법)", question)
        if not explicit_new or not any(explicit_new.group(1) in _leaf(x) for x in group):
            return False
        if re.search(r"원인|오류|문제|경우|조건|주의|금지|재설정|초기화|리셋|청소", c.text):
            return False
        return bool(action in leaf and action in c.text
                    and _question_terms(leaf) & _question_terms(question)
                    and re.search(r"방법|하기|하는\s*법|절차", leaf))
    if kind == "table_reference":
        label, opposite = ((_RECEIVER_LABEL, _TONE_LABEL) if _RECEIVER.search(question)
                           else (_TONE_LABEL, _RECEIVER_LABEL))
        if not any(c.section == x.section and c.pdf_page == x.pdf_page for x in group):
            return False
        target = next((x for x in group if x.chunk_type == "table_row"), None)
        if target is None:
            return False
        if c.chunk_type == "table_row":
            # A flattened multi-row chunk may also contain relevant facts.
            if "\n" in c.text:
                return False
            return bool(_label_matches(c, opposite, label) or (
                _label_matches(c, label, opposite)
                and not set(c.applicable_models) & set(target.applicable_models)))
        # An explicitly different operation's reference can also be replaced,
        # but never a mixed reference or prerequisite.
        if c.chunk_type in {"text", "procedure"}:
            refs = list(_TABLE_REF.finditer(c.text))
            if len(refs) != 1 or _PREREQUISITE.search(c.text):
                return False
            cue = _TONE if opposite is _TONE_LABEL else _RECEIVER
            wanted = _RECEIVER if cue is _TONE else _TONE
            return bool(cue.search(c.text) and not wanted.search(c.text))
    return False


def _identity(c):
    return (c.document_id, c.pdf_page, c.pdf_page_end, c.section,
            tuple(sorted(c.applicable_models)), c.chunk_type, c.text)


def _covers_original(old, new):
    """An exact verbatim source expansion, never a synonym/score judgment."""
    if (old.document_id != new.document_id or old.section != new.section
            or old.document_type != new.document_type or old.chunk_type != new.chunk_type
            or set(old.applicable_models) != set(new.applicable_models)
            or old.pdf_page != new.pdf_page
            or (old.pdf_page_end or old.pdf_page) != (new.pdf_page_end or new.pdf_page)):
        return False
    # Do not treat a short incidental substring as a complete source.
    # Only full original text at a line boundary can be subsumed.
    original = old.text.strip()
    if not original:
        return False
    expanded = new.text.strip()
    return bool(re.search(r"(?:^|\n)" + re.escape(original) + r"(?=\n|$)", expanded))


def _clauses(question, requirements):
    explicit = tuple(dict.fromkeys(r.clause for r in requirements if getattr(r, "clause", "")))
    # Also keep unparsed question segments: an unknown requirement is not
    # permission to evict its evidence. Do not split on Korean particles.
    raw = tuple(t.strip() for t in re.split(r"[?？!]\s*|(?<=[.。])\s+|\s+(?:그리고|또한)\s+", question) if t.strip())
    return tuple(dict.fromkeys((*explicit, *raw))) or (question,)


def pack(group, ranked, baseline, *, limit, render, question="", requirements=()):
    """Bounded swaps; retain existing distinct requirement signals.

    Do not infer factual completeness from token overlap. Unclassified mixed
    clauses, relevant procedures/tables, and conditions remain protected.
    """
    if not question:
        return ()
    kind = classify(question)
    ids = {c.chunk_id for c in group}
    rank = {c.chunk_id: i for i, c in enumerate(ranked)}
    # Keep the configured limit, including any unused slots after the
    # production baseline deduplicator. The byte budget is still unchanged.
    outside = [c for c in group if c.chunk_id not in rank]
    if not kind or not ids or len(ids) != len(group) or len(group) > limit or len(outside) > 3:
        return ()
    if ids <= {c.chunk_id for c in baseline} or any(c.chunk_id not in rank for c in baseline):
        return ()
    offset = len(rank)
    rank.update((c.chunk_id, offset + i) for i, c in enumerate(outside))
    order = lambda cs: tuple(sorted(cs, key=lambda c: rank[c.chunk_id]))
    size = lambda cs: len(render(cs).encode("utf-8"))
    budget = size(baseline)
    if size(group) > budget:
        return ()

    clauses = _clauses(question, requirements)
    terms = [_question_terms(t) for t in clauses]
    if not all(terms):
        return ()
    # Only treat a known conflicting situation as disposable when all
    # meaningful clauses are in the recognized domain. Mixed queries
    # retain their other evidence, even if the current selector can solve one part.
    same_domain = all(classify(t) == kind or (
        kind == "tad_setup" and _RING_DELAY.search(t) and _DELAY_REQUEST.search(t)
    ) for t in clauses)
    candidates = {c.chunk_id: c for c in (*baseline, *group)}
    by_id = {cid: _question_terms(c.text) | _question_terms(c.section or "")
             for cid, c in candidates.items()}
    # Explicit independent typed items prevent scope-based eviction even
    # when the parser kept two questions in one clause.
    item_pattern = {
        "tray_orientation": r"용지함|인쇄면|방향|function:print",
        "code_change": r"원격|코드|function:fax",
        "table_reference": r"송수화기|수화기|버튼|수신|function:fax",
        "tad_setup": r"외부|TAD|응답기|벨울림|벨소리|function:fax",
        "cause_procedure": r"function:(?:fax|print|scan|copy)",
    }[kind]
    same_domain = same_domain and all(
        not getattr(req, "item", None) or re.fullmatch(item_pattern, req.item, re.I)
        for req in requirements
    )
    independent = {
        "tray_orientation": r"무게|중량|평량|크기|사이즈|용량|매수|보증|지원\s*여부|속도",
        "table_reference": r"보증|속도|해상도|무게|용량|벨(?:소리|울림)|메뉴\s*경로|코드|설정\s*방법",
        "tad_setup": r"보증|속도|해상도|무게|용량|메뉴\s*경로|녹음\s*(?:길이|시간|방법)|코드",
        "code_change": r"보증|속도|해상도|무게|용량|벨(?:소리|울림)",
        "cause_procedure": r"$^",
    }[kind]
    same_domain = same_domain and not re.search(independent, question)
    conflicts = {c.chunk_id for c in baseline if same_domain and _scope_conflict(question, kind, c, group)
                 and not _PREREQUISITE.search(c.text)}
    # A manual-reception question cannot use instructions explicitly limited
    # to Fax/Tel mode. Keep mixed sections, guards and independent requests.
    if (kind == "table_reference" and re.search(r"수동\s*(?:수신\s*)?모드", question)
            and not _OTHER_MODE.search(question) and not re.search(independent, question)
            and all(classify(t) == kind or _MANUAL_CONTEXT.fullmatch(t) for t in clauses)
            and not any(getattr(req, "item", None) not in (None, "function:fax") for req in requirements)):
        conflicts.update(c.chunk_id for c in baseline if c.document_id == group[0].document_id
                         and "팩스/전화" in _leaf(c) and c.text.startswith("제품이 팩스/전화 모드일 경우")
                         and not re.search(r"[\r\n•]|수동\s*(?:수신\s*)?모드", c.text)
                         and not _PREREQUISITE.search(c.text))
    relevant = [c for c in baseline if c.chunk_id not in conflicts]
    old_signals = [set().union(*(by_id[c.chunk_id] & ts for c in relevant)) for ts in terms]
    # Preserve original sources unless a complete verbatim expansion at the
    # same source location subsumes them, or the situation is proven different.
    def removable(c, kept):
        if any(_identity(c) == _identity(x) or _covers_original(c, x) for x in kept):
            return True
        if c.chunk_id in conflicts:
            return True
        # Even zero lexical overlap does not establish irrelevance:
        # preserve synonyms, unstated requirements and unique source facts.
        return False

    # A second, bounded candidate policy: rank is only a tie-breaker AFTER
    # the certified group and retained baseline cover the question signals.
    # This is a heuristic, not a proof of semantic coverage; validate on
    # independent cases. Never remove a footnote, procedure or safety guard.
    group_models = set().union(*(set(c.applicable_models) for c in group))
    def candidate_removable(c, kept):
        if removable(c, kept):
            return True
        # For a completed repair, a neighbouring block of the same error
        # table can be displaced if every row is about a different message.
        # Keep the top hit, safety instructions and every clause's lexical
        # coverage (checked by the caller after selecting the replacement).
        if (kind == "cause_procedure" and c is not baseline[0] and _completed_action(question)
                and c.document_id == group[0].document_id and c.section == group[0].section
                and not re.search(r"경고|주의|위험|금지|반드시|마십시오|하지\s*마", c.text)
                and not _PREREQUISITE.search(c.text)):
            requested = re.findall(r"\[([^\]]+)\]", question)
            labels = _error_row_labels(c)
            if (len(requested) == 1 and labels and _norm(requested[0]) in _error_row_labels(group[0])
                    and all(label not in _norm(question) for label in labels)
                    and all(not getattr(req, "item", None) for req in requirements)
                    and not re.search(r"보증|속도|용량|무게|통화|팩스|급지|호환", question)):
                return True
        if not same_domain or c is baseline[0] or c.chunk_type != "text":
            return False
        if kind == "cause_procedure" and not _completed_action(question):
            return False
        if not set(c.applicable_models) <= group_models:
            return False
        if _PREREQUISITE.search(c.text) or re.search(
                r"주의|경고|위험|금지|반드시|필수|조건|제한|예외|(?:전|후)에만|하지\s*않|할\s*수\s*없|(?:최대|최소|이상|이하|이내)|[0-9]", c.text):
            return False
        # Only ordinary explanatory text in a distinct section. Do not
        # remove the same-operation source or a source with unique signals.
        if not _single_scope_unit(c) or not c.section or any(
                c.document_id == x.document_id and _norm(_leaf(c)) == _norm(_leaf(x)) for x in group):
            return False
        retained = set().union(*(by_id[x.chunk_id] for x in kept))
        return bool(by_id[c.chunk_id] & set().union(*terms)) and all(
            (by_id[c.chunk_id] & ts) <= retained for ts in terms)

    optional = [c for c in baseline if c.chunk_id not in ids]
    if len(optional) > 10:  # bound subset enumeration even if settings change
        return ()
    for can_remove in (removable, candidate_removable):
        for n in range(min(len(optional), limit - len(group)), -1, -1):
            # combinations preserves the original high-to-low ranking.
            for fill in combinations(optional, n):
                kept = order((*group, *fill))
                selected = {c.chunk_id for c in kept}
                if any(not can_remove(c, kept) for c in optional if c.chunk_id not in selected):
                    continue
                if any(not old <= set().union(*(by_id[c.chunk_id] & ts for c in kept
                                                if c.chunk_id not in conflicts))
                       for old, ts in zip(old_signals, terms, strict=True)):
                    continue
                if size(kept) <= budget:
                    return kept
    return ()
