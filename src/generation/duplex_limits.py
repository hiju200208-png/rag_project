"""Derive a duplex paper-weight verdict from the cited manual's sibling rows."""
import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal

from src.common.config import metadata
from src.common.model_codes import recognition
from src.generation import paper_weight_inputs as weights
from src.generation.derived_reasoning import _eligible

_PATH = r"자동\s*양면\s*인쇄"
_SIZE = re.compile(r"(?<![A-Za-z0-9])(?:A[3-6]|B[45]|Letter|Legal)(?![A-Za-z0-9])", re.IGNORECASE)
_ROW = re.compile(rf"양면\s*›\s*{_PATH}\s*›\s*용지\s*(유형|크기|무게)\s*:\s*(.+)")
_MANUAL = re.compile(r"(?:사용\s*)?설명서\s*(?:기준(?:으로는|으로)?|상(?:으로는|으로)?|"
                     r"에\s*(?:따르면|따라|따른|기재된|나온)|에서|의)")
_PAPER_WEIGHT = re.compile(r"(?:허용\s*)?(?:평량|용지\s*무게|용지\s*중량)")
_DUPLEX_FEATURE = r"(?:자동\s*)?양면(?:\s*인쇄)?(?:을|를|이|가|은|는)?"
_AFFIRMATIVE = r"(?:지원(?:한다고|한다고는|된다고|이라고|함)|가능(?:하다고|하다고는|함))"
_BROCHURE_PREMISE = re.compile(
    rf"브로슈어\s*(?:에서는|에는|에서|에|는|상|에\s*따르면)?\s*{_DUPLEX_FEATURE}\s*{_AFFIRMATIVE}\s*"
    r"(?:하는데|하지만|안내(?:합니다|되어\s*있습니다)|적혀\s*있습니다|표시(?:되어\s*있습니다|됩니다)|되어\s*있습니다)?"
)
_BROCHURE_SIZE = re.compile(r"양면\s*인쇄:\s*자동\s*양면\s*인쇄\s*지원\s*\(\s*(\S+)\s+전용\s*\)")
_REQUEST_WORDS = re.compile(
    r"사용하려|하려고|하려|인쇄할|사용할|사용해도|쓸|가능한가요|가능한지|가능|합니다|여부|실제|"
    r"무엇인가요|얼마인가요|알려\s*주세요|어떻습니까|인가요|되나요|있는지|있나요|허용|수|"
    r"과|와|은|는|을|를|의|에서|에|으로|로|이|가|도|[()？?.,\s]+"
)


@dataclass(frozen=True)
class Verdict:
    owner: str
    source: str
    size: str
    medium: str
    amount: Decimal
    low: Decimal
    high: Decimal
    single_size: bool

    @property
    def line(self):
        if self.amount > self.high:
            result = f"상한 {self.high} g/m²를 초과하므로 자동 양면 인쇄에 사용할 수 없습니다"
        elif self.amount < self.low:
            result = f"하한 {self.low} g/m²에 미달하므로 자동 양면 인쇄에 사용할 수 없습니다"
        else:
            result = f"자동 양면 인쇄의 허용 평량 {self.low}–{self.high} g/m² 범위 안입니다"
        return f"- {self.owner}에서 질문의 {self.amount} g/m² {self.size} {self.medium}는 {result}. [{self.source}]"


def certify(question, models, chunks):
    if not question or len(models or ()) != 1 or not re.search(_PATH, question):
        return None
    q = unicodedata.normalize("NFKC", question)
    if len(_MANUAL.findall(q)) != 1 or not _PAPER_WEIGHT.search(q) or weights._EXCLUSION.search(q):
        return None
    # Only a clearly attributed brochure premise may accompany a request for
    # the manual's weight limit. Never infer which document wins a conflict.
    q = _BROCHURE_PREMISE.sub("", q)
    if not re.search(_PATH, q):
        return None
    rec = recognition(q)
    if not rec.safe_to_apply or list(rec.targets) != list(models):
        return None
    media = weights._hits(weights._MEDIA, q)
    sizes = _SIZE.findall(q)
    amounts = list(weights._WEIGHT.finditer(q))
    if len(media) != 1 or len(sizes) != 1 or len(amounts) != 1 or weights._RANGE.search(q):
        return None
    medium = re.search(weights._MEDIA[next(iter(media))], q, re.IGNORECASE)[0]
    size, amount = sizes[0], Decimal(amounts[0][1])
    remaining = weights._MODEL.sub("", _SIZE.sub("", weights._WEIGHT.sub("", q)))
    remaining = re.sub(_PATH, "", _MANUAL.sub("", _PAPER_WEIGHT.sub("", remaining))).replace(medium, "")
    if amount <= 0 or _REQUEST_WORDS.sub("", remaining):
        return None
    matches = set()
    for chunk in chunks:
        if (not chunk.document_id.startswith("MAN-") or getattr(chunk, "chunk_type", "") != "table_row"
                or getattr(chunk, "document_type", None) != "pdf" or models[0] not in chunk.applicable_models
                or chunk.pdf_page_end not in (None, chunk.pdf_page)
                or not chunk.chunk_id.startswith(f"{chunk.document_id}#p{chunk.pdf_page}#")):
            continue
        rows = {}
        for line in unicodedata.normalize("NFKC", chunk.text).splitlines():
            found = _ROW.fullmatch(line.strip())
            if found:
                rows.setdefault(found[1], []).append(found[2])
        if not rows:
            continue
        if set(rows) != {"유형", "크기", "무게"} or any(len(v) != 1 for v in rows.values()):
            return None
        types, sizes_row, weight = (rows[key][0] for key in ("유형", "크기", "무게"))
        if weights._MODEL.search(types) or weights._EXCLUSION.search(types) or not any(
                re.fullmatch(weights._MEDIA[next(iter(media))], part.strip(), re.IGNORECASE) for part in types.split(",")):
            return None
        if size.casefold() not in {part.strip().casefold() for part in sizes_row.split(",")}:
            return None
        interval = weights._RANGE.fullmatch(weight.strip())
        if not interval:
            return None
        low, high = map(Decimal, interval.groups())
        if not 0 < low <= high:
            return None
        matches.add(Verdict(models[0], chunk.chunk_id, size, medium, amount, low, high,
                            size.casefold() == sizes_row.strip().casefold()))
    return matches.pop() if len(matches) == 1 else None


def brochure_answer(question, models, chunks):
    """Join a brochure's exclusive size and the same model's manual paper limits."""
    if not question or "브로슈어" not in question or not _BROCHURE_PREMISE.search(question):
        return None
    verdict = certify(question, models, chunks)
    if not verdict or not verdict.single_size:
        return None
    brochures = [c for c in chunks if c.document_id.startswith("BRO-") and _eligible(c, verdict.owner)
                 and c.chunk_type == "table_row" and (c.section or "").endswith(" > 양면 인쇄")]
    if len(brochures) != 1:
        return None
    brochure = brochures[0]
    size = _BROCHURE_SIZE.fullmatch(brochure.text.strip())
    if not size or size[1].casefold() != verdict.size.casefold():
        return None
    documents = {d["document_id"]: d for d in metadata()["documents"] if verdict.owner in d["target_models"]}
    manual = next(c for c in chunks if c.chunk_id == verdict.source)
    for row in (manual, brochure):
        doc = documents.get(row.document_id)
        if not doc or (row.source_url, row.version) != (doc["source_url"], doc["version"]):
            return None
    if verdict.low <= verdict.amount <= verdict.high:
        conclusion = f"질문의 {verdict.amount} g/m² 용지는 이 조건에서 자동 양면 인쇄에 사용할 수 있습니다. [{verdict.source}]"
    else:
        conclusion = verdict.line.removeprefix("- ")
    return "\n".join((
        f"{verdict.owner}의 자동 양면 인쇄는 {size[1]} 전용입니다. [{brochure.chunk_id}]",
        f"{verdict.size} {verdict.medium}의 자동 양면 인쇄 허용 평량은 {verdict.low}–{verdict.high} g/m²입니다. [{verdict.source}]",
        conclusion,
    ))


def complete(verdict, draft):
    """Append only to a previously grounded answer that already cites the limit."""
    if not verdict or verdict.line in draft:
        return draft
    # A verdict already present may contain other facts. Avoid appending a
    # duplicate or conflicting judgment to the verified reply.
    for line in draft.splitlines():
        plain = unicodedata.normalize("NFKC", weights._CITE.sub("", line))
        for value in weights._WEIGHT.finditer(weights._RANGE.sub("", plain)):
            if Decimal(value[1]) == verdict.amount:
                return draft
    for line in draft.splitlines():
        plain = unicodedata.normalize("NFKC", weights._CITE.sub("", line))
        if set(weights._CITE.findall(line)) != {verdict.source} or not re.search(_PATH, plain):
            continue
        limits = list(weights._RANGE.finditer(plain))
        if len(limits) == 1 and tuple(map(Decimal, limits[0].groups())) == (verdict.low, verdict.high):
            return draft + "\n" + verdict.line
    return draft
