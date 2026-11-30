"""Complete a cited out-of-paper fax reception capacity with its printed test-page definition."""

import re

from src.common.model_codes import recognition
from src.generation import manual_footnotes
from src.generation.derived_reasoning import _eligible

_PAPER_OUT = re.compile(r"용지.{0,7}(?:부족|떨어|없|소진)|종이.{0,7}(?:떨어|없)")
_TEST = re.compile(r"시험|테스트|측정|각주|기준|조건")
_ACTUAL = re.compile(r"실제|반드시|보장|고해상도|고화질|도면|사진")
_LIMIT = re.compile(
    r"용지 부족 수신(?: \((?P<owners>[^)]+)\))?: 최대 (?P<count>[1-9]\d*)\s*(?:매|페이지) [1-9]\d*"
)
_DEFINITION = re.compile(
    r"['‘]페이지['’]는 ['‘](?P<chart>ITU-T 테스트 차트(?: 문서)? (?:#|No\.)\d+)['’]"
    r"\((?P<conditions>일반적인 비즈니스 레터, 표준 해상도, (?P<code>[A-Z]+) 코드)\)을 말합니다\."
)
_CITATION = re.compile(r"\[MAN-[^\[\]\s]+#p\d+#\d+\]")
_UNKNOWN = re.compile(r"(?:확정|보장|산정|단정|결정|특정|판단|정할|알|확인).{0,12}(?:없|않|어렵|못)")
_PAGE_COUNT = re.compile(r"(\d+)\s*(?:매|장|페이지)")
_ADDITIONAL_ASSERTION = re.compile(
    r"\b(?:MH|MR|MMR|JBIG|JPEG|ITU-T)\b|[A-Z]+\s*코드|(?:보장|보관|저장)(?:됩니다|합니다|할 수 있)"
)
_LIMIT_REFERENCE = re.compile(
    r"최대\s*(\d+)\s*(?:매|장|페이지)(?:이?라는\s*(?:수치|값|사양|시험 결과))?만으로"
)
_MISSING_TEST = re.compile(
    r"(?:시험|테스트|측정)\s*조건(?:은|이)\s*(?:(?:인용된\s*)?(?:사양|설명서|표)(?:에|에는|에서)\s*)?"
    r"(?:각주 번호만 있고 조건 내용이 없어\s*)?"
    r"(?:확인할 수 없|알 수 없|(?:명시|제시)(?:되어 있지 않|되지 않))습니다[.]?"
)


def requested(question, models):
    if (
        len(models) != 1
        or "팩스" not in question
        or not _PAPER_OUT.search(question)
        or not re.search(r"수신|받[는을아으]|메모리.{0,6}저장", question)
        or not re.search(r"매수|장수|몇\s*(?:장|매|페이지)|페이지|최대", question)
        or not (_TEST.search(question) or _ACTUAL.search(question))
        or re.search(
            r"송신|메모리\s*전송|PC[- ]?FAX|복사|모뎀|속도|요금|전력|토너|보증|설정\s*경로",
            question,
            re.IGNORECASE,
        )
    ):
        return False
    scope = recognition(question)
    return scope.safe_to_apply and scope.targets == tuple(models)


def _specification(model, text, evidence, store):
    matches = []
    for row in evidence:
        if (
            row.chunk_type != "table_row"
            or not row.document_id.startswith("MAN-")
            or not _eligible(row, model)
            or not (row.section or "").endswith("› 팩스 사양")
            or f"[{row.chunk_id}]" not in text
        ):
            continue
        for line in row.text.splitlines():
            cell = _LIMIT.fullmatch(line)
            if not cell or (cell["owners"] and model not in re.split(r"\s*[,/]\s*", cell["owners"])):
                continue
            proof = manual_footnotes.note_for_line(store, model, row, line)
            if proof and (definition := _DEFINITION.fullmatch(proof[1])):
                matches.append((row, proof[0], cell["count"], definition))
    return matches[0] if len(matches) == 1 else None


def repair(question, models, text, evidence, store):
    if not requested(question, models):
        return None
    spec = _specification(models[0], text, evidence, store)
    if not spec:
        return None
    row, note, count, definition = spec
    cap_ref, note_ref = f"[{row.chunk_id}]", f"[{note.chunk_id}]"
    has_cap = has_note = has_caveat = False
    kept = []
    for raw in text.splitlines():
        claim = _CITATION.sub("", raw).replace("**", "").strip(" \t-*•")
        if not claim:
            kept.append(raw)
            continue
        refs = set(_CITATION.findall(raw))
        scope = recognition(claim)
        if (
            not refs
            or not refs <= {cap_ref, note_ref}
            or scope.outside
            or (scope.targets and scope.targets != tuple(models))
        ):
            return None
        if refs == {cap_ref} and _MISSING_TEST.fullmatch(claim):
            # The row can show just the marker. Its verified footnote supplies the missing definition.
            continue
        kept.append(raw)
        # Exclude only explicit references to the *rated* maximum when screening an actual-use caveat.
        # Other counts, including a contradictory guarantee later in the same line, stay visible.
        caveat = _LIMIT_REFERENCE.sub(
            lambda m: "이 수치만으로" if m[1] == count else m[0], claim
        )
        if (
            _ACTUAL.search(claim)
            and _UNKNOWN.search(claim)
            and not _PAGE_COUNT.search(caveat)
            and not _ADDITIONAL_ASSERTION.search(caveat)
        ):
            has_caveat = True
        elif (
            definition["chart"] in claim
            and "표준 해상도" in claim
            and note_ref in refs
            and re.findall(r"\b([A-Z]+)\s*코드", claim) == [definition["code"]]
            and not re.search(r"아니|아닌|않|없|미확인|확정", claim)
        ):
            has_note = True
        elif (
            cap_ref in refs
            and re.search(r"최대", claim)
            and _PAGE_COUNT.findall(claim) == [count]
            and not re.search(
                r"아니|않|아닌|없|모르|불명|미확인|보장|반드시|실제|고해상도|도면|전송|송신|복사|"
                r"테스트|시험|해상도",
                claim,
            )
        ):
            has_cap = True
        else:
            # Do not endorse a conflicting actual count, encoding, or uncited extra claim.
            return None
    if not has_cap:
        return None
    additions = []
    if not has_note:
        additions.append(
            f"여기서 한 페이지의 기준은 {definition['chart']}({definition['conditions']})입니다. {note_ref}"
        )
    if _ACTUAL.search(question) and not has_caveat:
        additions.append(
            f"이 시험 조건의 최대치만으로는 조건이 다른 실제 문서의 보관 장수를 확정할 수 없습니다. {note_ref}"
        )
    if not additions and len(kept) == len(text.splitlines()):
        return None
    return "\n".join([*kept, *additions]), (row, note)
