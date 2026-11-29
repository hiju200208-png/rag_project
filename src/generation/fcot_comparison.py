"""Keep both rated first-copy times for an explicitly requested two-model comparison."""
from dataclasses import dataclass
from decimal import Decimal
import re
import unicodedata

from src.common.model_codes import recognition


_MODEL = r"(?:DCP|MFC|HL)-[A-Z0-9]+"
_REF = re.compile(r"\[((?:BRO|MAN|QSG)-[^\[\]\s]+#p\d+#\d+)\]")
_NUMBER = r"\d+(?:\.\d+)?"
_SECONDS = re.compile(rf"(?<![\d.,+-])({_NUMBER})\s*초")
_ROW = re.compile(rf"복사\s*속도\s*\(\s*FCOT\s*\)\s*:\s*최대\s*"
                  rf"({_NUMBER})\s*초\s*\((흑백|컬러)\)\s*(?:및|/)\s*({_NUMBER})\s*초\s*\((흑백|컬러)\)", re.I)
_INLINE_NOTE = re.compile(r"\[각주 ([a-z]+)\]\s*(ISO/IEC\s*[\d-]+(?:\s*부록\s*[A-Z])?)\s*기준[.]?", re.I)
_LINK_NOTE = re.compile(r"\[각주 ([a-z]+): 같은 브로슈어 PDF (\d+)쪽, (BRO-[^#\s]+)#p(\d+)#\d+\]", re.I)
_UPPER = re.compile(r"최대\s*$|상한(?:은|이|이\s*|\s*[:,：])?\s*$")
_UPPER_TAIL = re.compile(r"\s*(?:이내|이하)")
_ASK = re.compile(r"브로슈어|브로셔|카탈로그|사양표?|공시|기재된|기준|복사본|복사|FCOT|첫\s*장|첫\s*페이지|"
                  r"컬러|흑백|시간|속도|빠르|빠른지|빠른|빠를|빨리|먼저|짧은|나오는|나오|걸리는|걸리|출력되는|출력|"
                  r"차이|얼마나|얼마|어느|어떤|쪽|모델|제품|기종|몇|초|비교|두|각각|최대|서로|같은지|같나요|같은가요|동일한지|"
                  r"인가요|입니까|인가|나나요|나는지|알려\s*주세요|알려줘|해\s*주세요|이고|이며|하고|중에서|에서|"
                  r"으로|로는|과|와|중|더|은|는|이|가|의|를|을|로|고|요|[\s,.:?·()]+", re.I)


def requested_mode(question, models):
    if not question or len(models) != 2:
        return None
    q = unicodedata.normalize("NFKC", question)
    modes = set(re.findall(r"흑백|컬러", q))
    if (len(modes) != 1 or not re.search(r"FCOT|첫\s*(?:장|페이지)", q, re.I)
            or not re.search(r"브로슈어|브로셔|카탈로그", q)
            or not re.search(r"복사|FCOT", q, re.I)
            or not re.search(r"차이|비교|같은지|같나요|같은가요|동일한지", q)
            or _ASK.sub("", re.sub(_MODEL, "", q, flags=re.I))):
        return None
    scope = recognition(q)
    return modes.pop() if scope.safe_to_apply and scope.targets == tuple(models) else None


@dataclass(frozen=True)
class Cell:
    owner: str
    value: Decimal
    chunk_id: str


@dataclass(frozen=True)
class Comparison:
    mode: str
    cells: tuple[Cell, Cell]

    def _complete_ratings_only(self, text):
        """Complete a fully recognized list of cited ratings with any missing model and the comparison."""
        present = set()
        for line in text.splitlines():
            line = line.strip().removeprefix("- ").replace("**", "")
            if not line:
                continue
            cell = next((c for c in self.cells if c.owner in line), None)
            if cell is None or cell.owner in present:
                return None
            rating = re.fullmatch(
                rf"{re.escape(cell.owner)}(?:의)?\s+{self.mode}\s+(?:첫\s*(?:장|페이지)\s*복사\s*시간(?:\(FCOT\))?|FCOT)"
                rf"(?:\s*상한)?(?:은|는|이)?\s*(?:최대\s*)?({_NUMBER})\s*초(?:입니다)?\.?\s*"
                + re.escape(f"[{cell.chunk_id}]"), line, re.IGNORECASE)
            if not rating or Decimal(rating[1]) != cell.value:
                return None
            present.add(cell.owner)
        if present:
            return self._rated_comparison()

    def _rated_comparison(self):
        lines = [f"{c.owner}의 {self.mode} 첫 장 복사 시간(FCOT)은 최대 {c.value:f}초입니다. [{c.chunk_id}]"
                 for c in self.cells]
        faster, slower = sorted(self.cells, key=lambda c: c.value)
        diff = slower.value - faster.value
        conclusion = (f"공시 최대 시간은 {faster.owner}가 {slower.owner}보다 {diff.normalize():f}초 짧습니다."
                      if diff else "두 모델의 공시 최대 시간은 같습니다.")
        return "\n".join([*lines, conclusion + f" [{faster.chunk_id}] [{slower.chunk_id}]"])

    def repair(self, text):
        """Only review a numeric draft for this measurement; preserve an attested comparison."""
        if partial := self._complete_ratings_only(text):
            return partial
        if (not _SECONDS.search(text) or not re.search(r"FCOT|첫\s*(?:장|페이지)", text, re.I)
                or not _REF.search(text)):
            return text
        refs = _REF.findall(text)
        without_refs = _REF.sub("", text)
        times = list(_SECONDS.finditer(without_refs))
        owners = list(re.finditer(_MODEL, without_refs, re.I))
        faster, slower = sorted(self.cells, key=lambda c: c.value)
        diff = slower.value - faster.value
        modes = set(re.findall(r"흑백|컬러", without_refs))
        by_owner = {c.owner: c for c in self.cells}
        if (len(times) != 3 or not diff or len(owners) not in (2, 3) or len(modes) != 1
                or {c.chunk_id for c in self.cells} != set(refs)
                or set(by_owner) != {m[0].upper() for m in owners[:2]}
                or not (owners[0].end() <= times[0].start() < owners[1].start()
                        and owners[1].end() <= times[1].start())
                or re.search(r"아니|아닌|않|없|제외|별도|다만|인쇄|스캔|ESAT|[~±<>]", without_refs, re.I)):
            return text
        if len(owners) == 2 and (direction := re.match(r"\s*보다\s*(?:더\s*)?(빠르|빠른|짧|느리|느린|느립|늦|길)",
                                                       without_refs[times[1].end():])):
            subject = owners[0][0].upper()
        elif (len(owners) == 3 and times[1].end() <= owners[2].start() < times[-1].start()
              and (direction := re.match(r"\s*(?:더\s*)?(빠릅|빠르|빠른|짧|느리|느린|느립|늦|길)",
                                         without_refs[times[-1].end():]))):
            subject = owners[2][0].upper()
        else:
            return text
        if subject not in by_owner:
            return text
        expected_subject = faster.owner if direction[1].startswith(("빠","짧")) else slower.owner
        uncertain_qualifier = re.search(r"평균|최소|보장|실측|실제|항상|언제나|매번|초과|미만", without_refs)
        contradicted_limit = any(
            re.search(r"(?:평균|최소|실측|항상|매번|실제(?:\s*(?:시간|값))?)\s*$", without_refs[:t.start()])
            or re.match(r"\s*(?:초과|미만|보장)", without_refs[t.end():]) for t in times[:2])
        if uncertain_qualifier and not contradicted_limit:
            return text
        # If the two cited readings are the requested upper bounds, insert only
        # the missing qualifiers. Unrecognized paraphrases remain in normal review.
        values_match = all(Decimal(t[1]) == by_owner[m[0].upper()].value for t, m in zip(times[:2], owners))
        line_bound = all(len(set(_REF.findall(line))) == 2 or all(
            c.chunk_id in _REF.findall(line) for c in self.cells if c.owner in line)
            for line in text.splitlines() if _SECONDS.search(line))
        if (values_match and line_bound and subject == expected_subject and Decimal(times[-1][1]) == diff
                and modes == {self.mode} and not contradicted_limit):
            for t in reversed(list(_SECONDS.finditer(text))[:2]):
                if not _UPPER.search(text[:t.start()]) and not _UPPER_TAIL.match(text[t.end():]):
                    text = text[:t.start()] + "최대 " + text[t.start():]
            return text
        # These are explicit contradictions in a fully recognized comparison.
        # Every replacement still goes through the service's grounding verifier.
        return self._rated_comparison()


def certify(question, models, chunks):
    mode = requested_mode(question, models)
    if not mode:
        return None
    return from_rows(models, mode, chunks)


def from_rows(models, mode, chunks):
    cells = {}
    standards = set()
    direct_notes = set()
    links = set()
    notes = set()
    for c in chunks:
        covered = set(models).intersection(c.applicable_models)
        lines = unicodedata.normalize("NFKC", c.text).strip().splitlines()
        if (not covered or not c.document_id.startswith("BRO-") or not lines
                or not re.match(r"복사\s*속도\s*\(\s*FCOT\b", lines[0], re.I)):
            continue
        cell = _ROW.fullmatch(lines[0].strip())
        if (not cell or cell[2] == cell[4] or c.document_type != "pdf" or c.chunk_type != "table_row"
                or "복사" not in (c.section or "") or not c.pdf_page or c.pdf_page_end not in (None,c.pdf_page)
                or not re.fullmatch(rf"{re.escape(c.document_id)}#p{c.pdf_page}#\d+", c.chunk_id)
                or len(covered) != 1 or covered.intersection(cells)):
            return None
        if min(Decimal(cell[1]), Decimal(cell[3])) <= 0 or len(lines) > 2:
            return None
        if len(lines) == 2:
            note = lines[1].strip()
            if inline := _INLINE_NOTE.fullmatch(note):
                standards.add("".join(inline[2].upper().split()))
                direct_notes.add((c.document_id, c.pdf_page, inline[1]))
            elif (link := _LINK_NOTE.fullmatch(note)) and link[2] == link[4] and link[3] == c.document_id:
                links.add((c.document_id, int(link[2]), link[1]))
            else:
                return None
        notes.add((c.document_id, len(lines) == 2))
        owner = covered.pop()
        cells[owner] = Cell(owner, Decimal(cell[1] if cell[2] == mode else cell[3]), c.chunk_id)
    if len(cells) == 2 and len(notes) == 1 and len(standards) <= 1 and links <= direct_notes:
        return Comparison(mode, tuple(cells[m] for m in models))
    return None
