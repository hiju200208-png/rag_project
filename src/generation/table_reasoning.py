"""Source-extractive reasoning on explicit, normalized multi-column table rows.

No question bank, page IDs, values, extra inference or embedding calls. A fully
consumed query and unambiguous, model-scoped rows are required. Free-form or
incomplete source rows are intentionally left to the ordinary answer path.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
import re

from src.common.model_codes import recognition

_MODEL = r'(?:DCP|MFC|HL)-[A-Z0-9]+'
_TRAY = r'(?:기본\s*용지함|표준\s*용지함|다용도\s*용지함|수동\s*급지\s*슬롯|용지함)'
_MEDIA = r'(?:일반\s*광택\s*인화지|일반\s*광택지|광택\s*인화지|광택지|인화지|인덱스\s*카드|일반\s*용지|재생\s*용지|잉크젯\s*용지|봉투\s*용지|Photo)'
_FIELD = r'(?:평량|무게|중량|두께|매수|장수|수량|용량)'
_JOIN = r'\s*(?:와|과|및|,|·)\s*'
_DIM = r'\d+(?:\.\d+)?\s*[xX×]\s*\d+(?:\.\d+)?\s*(?:cm|mm)'
_ASK = r'(?:얼마(?:인가요|입니까|인지|예요)?|몇\s*(?:장|매)(?:까지)?\s*(?:넣을\s*수\s*있나요|인가요|입니까)?|알려\s*(?:주세요|줘|주십시오)|무엇(?:인가요|입니까))'
# Grammar admits two orderings for any of the table's row/column combinations.
# It does not ignore unknown conditions or unconsumed question text.
_PREFIX = rf'(?P<model>{_MODEL})\s*(?:에서|에|의|은|는)?\s*'
_PAPER = rf'(?:(?P<size>{_DIM})\s*)?(?P<media>{_MEDIA})\s*(?:를|을|의)?\s*'
_TRAYS = rf'(?P<trays>{_TRAY}(?:{_JOIN}{_TRAY})*)\s*'
_END = r'\s*[?.？。]?\s*'
_COUNT = re.compile(_PREFIX + _PAPER + _TRAYS + r'(?:에|으로|에서)\s*(?:넣으면|넣을\s*때|적재하면|공급하면|공급할\s*때)\s*(?:최대\s*)?' + _ASK + _END, re.I)
_FIELDS = re.compile(_PREFIX + _PAPER + _TRAYS + r'(?:에|으로|에서)\s*(?:공급할\s*때|급지할\s*때|넣을\s*때|사용할\s*때)\s*(?:각각\s*)?(?:허용되는\s*)?(?P<maximum>최대\s*)?' + rf'(?P<fields>{_FIELD}(?:{_JOIN}{_FIELD})*)\s*(?:은|는|이|가|을|를)?\s*' + _ASK + _END, re.I)
_REVERSED = re.compile(_PREFIX + _TRAYS + r'(?:에|으로|에서)\s*' + _PAPER + r'(?:넣을\s*때|공급할\s*때|급지할\s*때|사용할\s*때)\s*(?:각각\s*)?(?:허용되는\s*)?(?P<maximum>최대\s*)?' + rf'(?P<fields>{_FIELD}(?:{_JOIN}{_FIELD})*)\s*(?:은|는|이|가|을|를)?\s*' + _ASK + _END, re.I)
_EXCEPT = re.compile(r'\s*\(\s*(?:특수\s*)?(?P<code>[A-Z]{1,6}\d{1,5})\s*(?:용지\s*)?(?:예외\s*)?제외\s*\)\s*$', re.I)
_HEADER = re.compile(rf'(?P<tray>{_TRAY})\s*\(적용 모델:\s*(?P<models>{_MODEL}(?:\s*,\s*{_MODEL})*)\s*\)', re.I)
_REF = re.compile(r'\(각주\s*(\d+)\)')
_NOTE = re.compile(r'각주\s*(\d+)\s*:\s*(.+)')
_NUMBER = r'\d+(?:\.\d+)?'
_VALUE = {'매수': re.compile(rf'{_NUMBER}(?:\s*\(각주\s*\d+\))?'),
          '무게': re.compile(rf'(?:최대\s*)?{_NUMBER}(?:\s*[-–]\s*{_NUMBER})?\s*(?:gsm|g/m²|g/m2)', re.I),
          '두께': re.compile(rf'(?:최대\s*)?{_NUMBER}(?:\s*[-–]\s*{_NUMBER})?\s*mm', re.I)}


def _norm(s: str) -> str:
    return re.sub(r'\s+', '', s).casefold().replace('×', 'x')


def _tray(s):
    n = _norm(s)
    return {'기본용지함': '용지함', '표준용지함': '용지함', '용지함': '용지함',
            '다용도용지함': '다용도 용지함', '수동급지슬롯': '수동 급지 슬롯'}.get(n)


def _media(s):
    n = _norm(_REF.sub('', s))
    if n in {'일반광택인화지', '일반광택지', '광택인화지', '광택지'}:
        return '광택지'
    if n in {'인화지', 'photo'}:
        return 'photo'
    return n


def _field(s):
    return {'평량': '무게', '무게': '무게', '중량': '무게', '두께': '두께',
            '매수': '매수', '장수': '매수', '수량': '매수', '용량': '매수'}[_norm(s)]


@dataclass(frozen=True)
class Request:
    model: str
    trays: tuple[str, ...]
    media: str
    size: str | None
    fields: tuple[str, ...]
    exception: str | None
    maximum: bool


def parse_request(question, models):
    rec = recognition(question)
    if len(models) != 1 or tuple(rec.targets) != tuple(models) or not rec.safe_to_apply:
        return None
    q = (rec.normalized_query or question).strip()
    exclusion = _EXCEPT.search(q)
    code = exclusion['code'].upper() if exclusion else None
    if exclusion:
        q = q[:exclusion.start()].strip()
    match = _COUNT.fullmatch(q)
    count = match is not None
    if not match:
        match = _FIELDS.fullmatch(q) or _REVERSED.fullmatch(q)
    if not match or match['model'].upper() != models[0]:
        return None
    # Count grammar must explicitly ask for a number of sheets.
    if count and not re.search(r'몇\s*(?:장|매)', q):
        return None
    trays = tuple(_tray(x) for x in re.split(_JOIN, match['trays']))
    fields = ('매수',) if count else tuple(_field(x) for x in re.split(_JOIN, match['fields']))
    if None in trays or len(set(trays)) != len(trays) or len(set(fields)) != len(fields) or len(trays) * len(fields) > 5:
        return None
    return Request(models[0], trays, _media(match['media']), _norm(match['size']) if match['size'] else None,
                   fields, code, count or bool(match.groupdict().get('maximum')))


@dataclass(frozen=True)
class SourceRow:
    chunk_id: str
    tray: str
    media: str
    fields: tuple[tuple[str, str], ...]
    notes: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class Plan:
    request: Request
    rows: tuple[SourceRow, ...]
    text: str

    @property
    def ids(self):
        return tuple(dict.fromkeys(r.chunk_id for r in self.rows))


def _rows(chunk, request):
    if (chunk.document_type != 'pdf' or chunk.chunk_type != 'table_row' or request.model not in chunk.applicable_models
            or chunk.pdf_page_end not in (None, chunk.pdf_page)):
        return ()
    lines = [x.strip() for x in chunk.text.splitlines() if x.strip()]
    if len(lines) < 3 or not (header := _HEADER.fullmatch(lines[0])):
        return ()
    tray = _tray(header['tray'])
    if tray not in request.trays or set(re.split(r'\s*,\s*', header['models'])) != set(chunk.applicable_models):
        return ()
    if not lines[1].startswith('용지 크기:'):
        return ()
    if request.size:
        # Size must belong to this media, not another media in the same list.
        sizes = re.findall(r'([^,()]+)\(([^()]+)\)', lines[1][len('용지 크기:'):])
        if not any(_media(label.strip()) == request.media and _norm(value) == request.size
                   for label, value in sizes):
            return ()
    notes = {}
    raw = []
    for line in lines[2:]:
        note = _NOTE.fullmatch(line)
        if note:
            if note[1] in notes:
                return ()
            notes[note[1]] = note[2]
            continue
        parts = [p.strip() for p in line.split('›')]
        if len(parts) != 5 or _tray(parts[0]) != tray or not parts[1].startswith('용지 종류 '):
            return ()
        attrs = {}
        for field, part in zip(('매수', '무게', '두께'), parts[2:], strict=True):
            if not part.startswith(field + ' '):
                return ()
            attrs[field] = part[len(field):].strip()
        raw.append((parts[1][len('용지 종류 '):], attrs))
    out = []
    for media, attrs in raw:
        if request.media not in {_media(m) for m in media.split(',')}:
            continue
        if any(not _VALUE[f].fullmatch(attrs[f]) for f in request.fields):
            continue
        # A maximum request returns the exact source range (with maximum
        # identified), not an invented single-value measurement.
        refs = set(_REF.findall(media)) | {r for f in request.fields for r in _REF.findall(attrs[f])}
        if not refs <= notes.keys():
            continue
        related = tuple((r, notes[r]) for r in sorted(refs))
        # Exception codes must be in a related note somewhere in the complete
        # multi-tray plan; never infer an exception from unrelated rows.
        out.append(SourceRow(chunk.chunk_id, tray, media, tuple((f, attrs[f]) for f in request.fields), related))
    return tuple(out)


def certify(question, models, corpus, *, ranked_ids=()):
    request = parse_request(question, models)
    if request is None:
        return None
    # At most one unambiguous row signature for every tray. Search actual source
    # rows, not labels, and retain original ranking as a deterministic tie break.
    ranks = {cid: i for i, cid in enumerate(ranked_ids)}
    candidates = [r for c in corpus for r in _rows(c, request)]
    chosen = []
    for tray in request.trays:
        rows = [r for r in candidates if r.tray == tray]
        signatures = {(r.media, r.fields, r.notes) for r in rows}
        if len(signatures) != 1:
            return None
        chosen.append(min(rows, key=lambda r: (ranks.get(r.chunk_id, 1000000), r.chunk_id)))
    if request.exception and not any(re.search(rf'(?<![A-Z0-9]){re.escape(request.exception)}(?![A-Z0-9])', note, re.I)
                                     for r in chosen for _, note in r.notes):
        return None
    lines = []
    for row in chosen:
        fields = ' / '.join(f'{f}: {_REF.sub("", v).strip()}' + ('매' if f == '매수' else '') for f, v in row.fields)
        lines.append(f'{row.tray} — {row.media}: {fields} [{row.chunk_id}]')
        for _, note in row.notes:
            # Keep the exact source qualification, even for a question which
            # explicitly excludes the special case: it explains the exclusion.
            if request.exception and re.search(rf'(?<![A-Z0-9]){re.escape(request.exception)}(?![A-Z0-9])', note, re.I):
                lines.append(f'{request.exception} 특수 용지 예외 제외. [{row.chunk_id}]')
            else:
                lines.append(f'참고 조건: {note} [{row.chunk_id}]')
    return Plan(request, tuple(chosen), '\n'.join(lines))
