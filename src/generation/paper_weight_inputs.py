"""Compare user-supplied paper weight with an explicitly cited tray and medium."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
import re
import unicodedata

_N = r"\d+(?:\.\d+)?"
_U = r"g\s*/\s*m2"
_WEIGHT = re.compile(rf"(?<![\w.+-])({_N})\s*{_U}(?![A-Za-z0-9])", re.I)
_RANGE = re.compile(rf"(?<![\w.+-])({_N})\s*(?:{_U})?\s*[-~–]\s*({_N})\s*{_U}(?![A-Za-z0-9])", re.I)
_MODEL = re.compile(r"(?:DCP|MFC|HL)-[A-Z0-9]+", re.I)
_CITE = re.compile(r"\[((?:BRO|MAN|QSG)-[^\[\]\s]+#p\d+#\d+)\]")
_PATHS = (r"수동\s*(?:급지|공급)\s*(?:슬롯|대)", r"다[목용]적?\s*용지함",
          r"(?:표준|기본)\s*용지함|용지함\s*\(표준\)", r"자동\s*양면\s*인쇄")
_MEDIA = (r"광택지|광택\s*용지|glossy", r"일반\s*(?:용지|종이)|plain\s*paper|일반(?=\s*[,，])",
          r"재생지|재생\s*(?:용지|종이)", r"얇은\s*(?:용지|종이)", r"봉투")
_EXCLUSION = re.compile(r"불가|금지|미지원|부적합|불가능|제외|없|않|안\s*되|마십시오|말고|아닌|아니라")


def _hits(patterns, text):
    return {i for i, pattern in enumerate(patterns) if re.search(pattern, text, re.I)}


@dataclass(frozen=True)
class Comparison:
    owner: str
    source: str
    path: str
    medium: str
    amount: Decimal
    low: Decimal
    high: Decimal

    @property
    def line(self):
        outcome = "범위 안입니다" if self.low <= self.amount <= self.high else "범위 밖입니다"
        return (f"- {self.owner}: {self.path}의 {self.medium} 허용 평량은 {self.low}–{self.high} g/m²입니다. "
                f"질문의 {self.amount} g/m²는 이 평량 {outcome}. [{self.source}]")


def _entries(chunk, media, paths, owner):
    rows = unicodedata.normalize("NFKC", chunk.text).splitlines()
    for row in rows:
        source_paths = _hits(_PATHS, row)
        limits = list(_RANGE.finditer(row))
        if len(source_paths) != 1 or not source_paths <= paths or len(limits) != 1 or _EXCLUSION.search(row):
            continue
        owners = set(_MODEL.findall(row.upper()))
        if owners and owner not in owners:
            continue
        weights = limits[0]
        path = re.search(_PATHS[next(iter(source_paths))], row).group()
        if re.match(r"사용\s*가능\s*용지\s*종류\s*\(", row):
            heading, separator, items = row[:weights.start()].partition(":")
            if not separator or not _hits(_PATHS, heading) or not re.search(r"용지\s*무게\s*$", items):
                continue
        elif "› 용지 무게:" in row and not row[weights.end():].strip():
            # A separate type row must belong to exactly this same tray. An
            # exception/negative list is not a positive declaration of media.
            parent = row.split("› 용지 무게:", 1)[0]
            siblings = [line for line in rows if line.startswith(parent + "› 용지 유형:")]
            if len(siblings) != 1 or _EXCLUSION.search(siblings[0]):
                continue
            items = siblings[0].split("› 용지 유형:", 1)[1]
        else:
            continue
        if media <= _hits(_MEDIA, items):
            low, high = map(Decimal, weights.groups())
            if 0 < low <= high:
                yield path, low, high


def certify(question, models, chunks):
    if not question or not models or not re.search(r"평량|중량|용지\s*무게", question):
        return ()
    q = unicodedata.normalize("NFKC", question)
    amounts = list(_WEIGHT.finditer(q))
    media = _hits(_MEDIA, q)
    paths = _hits(_PATHS, q) or ({0, 1} if re.search(r"보조\s*(?:급지|용지함)", q) else set())
    if (len(amounts) != 1 or Decimal(amounts[0][1]) <= 0 or len(media) != 1 or not paths
            or _EXCLUSION.search(q) or set(_MODEL.findall(q.upper())) != set(models)):
        return ()
    amount = amounts[0]
    if re.match(r"\s*(?:보다|이상|이하|미만|초과|이내|[~–-]\s*\d)", q[amount.end():]) or _RANGE.search(q):
        return ()
    medium = re.search(_MEDIA[next(iter(media))], q, re.I).group()
    kinds = {prefix for word, prefix in (("브로슈어", "BRO-"), ("설명서", "MAN-"), ("가이드", "QSG-")) if word in q}
    if len(kinds) > 1:
        return ()
    result = []
    for owner in models:
        options = set()
        for chunk in chunks:
            if (getattr(chunk, "chunk_type", "") != "table_row" or owner not in chunk.applicable_models
                    or (kinds and not chunk.document_id.startswith(tuple(kinds)))):
                continue
            for path, low, high in _entries(chunk, media, paths, owner):
                options.add(Comparison(owner, chunk.chunk_id, path, medium, Decimal(amount[1]), low, high))
        if len(options) != 1:
            return ()
        result.append(options.pop())
    return tuple(result)


def repair(proofs, draft):
    """Replace only a model's single-citation comparison. Other source lines remain intact."""
    if not proofs:
        return draft
    lines = draft.splitlines()
    for i, line in enumerate(lines):
        cites = _CITE.findall(line)
        text = unicodedata.normalize("NFKC", _CITE.sub("", line))
        owners = set(_MODEL.findall(text.upper()))
        intervals = list(_RANGE.finditer(text))
        if (len(cites) != 1 or len(owners) != 1 or len(intervals) != 1
                or re.search(r"[.!?]\s+\S", text) or _EXCLUSION.search(text)):
            continue
        interval = intervals[0]
        remaining = text[:interval.start()] + " " + text[interval.end():]
        amounts = list(_WEIGHT.finditer(remaining))
        if len(amounts) != 1 or re.search(r"\d", _MODEL.sub("", _WEIGHT.sub("", remaining))):
            continue
        for proof in proofs:
            if (cites == [proof.source] and owners == {proof.owner}
                    and _hits(_PATHS, text) == _hits(_PATHS, proof.path)
                    and _hits(_MEDIA, text) == _hits(_MEDIA, proof.medium)
                    and tuple(map(Decimal, interval.groups())) == (proof.low, proof.high)
                    and Decimal(amounts[0][1]) == proof.amount):
                lines[i] = proof.line
                break
    return "\n".join(lines)
