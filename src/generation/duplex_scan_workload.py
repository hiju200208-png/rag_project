"""Bind a two-sided original scanned to a PC to the scanner's own paper/mode rating."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
import re
import unicodedata

from src.common.model_codes import recognition


_MODEL = r"(?:DCP|MFC|HL)-[A-Z0-9]+"
_ADF = re.compile(r"\bADF\b|자동\s*문서\s*공급기", re.I | re.ASCII)
_FEEDER_EXCLUDED = re.compile(r"\s*(?:를|을|는|은|가|이)?\s*(?:없이|대신|말고|아닌|아니라|제외|"
                              r"(?:사용|이용)하지\s*(?:않|말)|쓰지\s*(?:않|말))")
_SHEETS = re.compile(r"(?<![\d.,+−-])([1-9]\d{0,4})\s*(?:장|매)")
_SIDES = re.compile(r"(?<![\d.,+−-])([1-9]\d{0,5})\s*면")
_BOTH_SIDES_OF_SHEETS = re.compile(
    r"\s*(?:의|각각(?:의)?|모두(?:의)?)?\s*\(?\s*(?:앞뒤|앞뒷면|앞면\s*(?:과|및|·|/)\s*뒷면)"
)
_PARTIAL_WORKLOAD = re.compile(
    r"일부|절반|반만|나머지|혼합|섞|(?:앞면|뒷면|뒤쪽|앞쪽|단면|한\s*(?:면|쪽)|한\s*장)(?:으로)?\s*만"
    r"|(?:앞면|뒷면|앞뒤|양면|단면|빈\s*(?:면|쪽|페이지)|(?:첫|마지막|한)\s*장)(?:은|는|을|를|이|이거나)?\s*"
    r"(?:제외|생략|빼고|빼면|건너|말고|대신|없이|스캔하지|단면)"
    r"|(?:앞뒤|양면)\s*(?:중|가운데)|단면\s*(?:원고|문서|인쇄된)|(?:만|만을)\s*양면"
)
_SIZE = re.compile(r"(?<![A-Z0-9])(?:A[0-9]|B[0-9]|Letter|레터|Legal|리걸|LTR|Executive|엽서)(?![A-Z0-9])", re.I)
_BROCHURE_RATE = re.compile(r"(?:브로슈어|브로셔|카탈로그)[^.!?]{0,35}?(?:흑백|컬러)?\s*스캔\s*속도")
_EXTRA = re.compile(r"실측|보장|실제\s*(?:소요|시간)|비용|전력|가격|해상도|네트워크|FTP|USB|OCR|평판|유리|수동\s*급지대|"
                    r"캐리어|코팅|두께|평량|용량|자동\s*양면\s*인쇄|양면\s*복사|"
                    r"(?:재급지|손|사람|조작|뒤집|다시\s*넣)[^.!?]{0,30}(?:포함|더해|합산|고려)|"
                    r"추가로|또한|아울러|보증|설치|사용자\s*(?:지정|정의)|포토|사진|photo|엽서|명함|봉투|Tabloid|dpi|[~%+;；]", re.I)
_RATE = re.compile(r"스캔\s*속도\s*\(\s*(흑백|컬러)\s*/\s*(흑백|컬러)\s*\)\s*:\s*"
                   r"\[(A4|Letter)\]\s*(\d+(?:\.\d+)?)\s*/\s*(\d+(?:\.\d+)?)\s*ipm", re.I)
_ISO = re.compile(r"\[각주\s+[a-z]+\]\s*(ISO/IEC\s*\d+(?:-\d+)?)\s*기준[.]?", re.I)
_DUPLEX_OPTION = re.compile(rf"(?:\d+\.\s*)?양면\s*스캔\s*\(\s*({_MODEL}(?:\s*[/,]\s*{_MODEL})+)\s*\)\s*"
                            r"문서의\s*양면을\s*스캔합니다\.\s*자동\s*양면\s*스캔\s*기능을\s*사용하는\s*경우\s*"
                            r"긴쪽 바인딩 또는 짧은쪽 바인딩 옵션을 양면 스캔 드롭다운 목록에서 선택해서 "
                            r"페이지를 뒤집으면 페이지가 원하는 방향으로 됩니다\.")
_ADF_SPEC = re.compile(rf"자동\s+양면\s+스캔\s*\(\s*({_MODEL}(?:\s*[/,]\s*{_MODEL})*)\s*\)\s*:\s*가능\s*\(ADF에서\)")
_REF = re.compile(r"\[((?:MAN|BRO|QSG)-[^\[\]\s]+#p\d+#\d+)\]")
_DIRECT_VALUE = re.compile(r"(?<![\d.,])([0-9]+(?:\.\d+)?)\s*(ipm|ppm|cpm)(?![a-z])", re.I)
_PAIR_VALUE = re.compile(r"(?<![\d.,])([0-9]+(?:\.\d+)?)\s*/\s*([0-9]+(?:\.\d+)?)\s*(ipm|ppm|cpm)(?![a-z])", re.I)
_CLAUSE = re.compile(r"(?<=[.!?])\s+|[,;；]|(?:이고|이며|이지만|지만|반면|이고요|입니다만)\s*")


def _paper(value):
    return {"ltr": "letter", "레터": "letter", "리걸": "legal"}.get(value.lower(), value.lower())


def rate_claim_supported(claim, cited, models, question):
    """Validate an affirmative scan-throughput claim against its cited brochure cells."""
    if not _DIRECT_VALUE.search(claim):
        return True
    rows = []
    for c in {c.chunk_id: c for c in cited}.values():
        if (not c.document_id.startswith("BRO-") or c.chunk_type != "table_row" or c.document_type != "pdf"
                or "스캔" not in (c.section or "")):
            continue
        first = unicodedata.normalize("NFKC", c.text).partition("\n")[0].strip()
        cell = _RATE.fullmatch(first)
        if cell and cell[1] != cell[2]:
            rows.append((c, _paper(cell[3]), {cell[1]: Decimal(cell[4]), cell[2]: Decimal(cell[5])}))
    if not rows:
        return True
    # Keep an unquantified caveat ("Letter 미기재") in its own clause. A
    # correct reading for A4 neither proves nor disproves a Letter rate.
    query_papers = {_paper(m[0]) for m in _SIZE.finditer(question or "")}
    query_modes = set(re.findall("흑백|컬러", question or ""))
    last_papers = set()
    for sentence in _CLAUSE.split(_REF.sub("", claim)):
        readings = list(_DIRECT_VALUE.finditer(sentence))
        if not readings or re.search(r"(?:인쇄|복사)\s*속도", sentence) and "스캔" not in sentence:
            continue
        papers = {_paper(m[0]) for m in _SIZE.finditer(sentence)} or last_papers or query_papers
        owners = set(re.findall(_MODEL, sentence.upper())) or set(models or ())
        modes = set(re.findall(r"흑백|컬러", sentence)) or query_modes
        if len(papers) != 1 or not owners:
            return False
        cells = [values for c, size, values in rows if size in papers and owners <= set(c.applicable_models)]
        if len(cells) != 1 or any(read[2].lower() != "ipm" for read in readings):
            return False
        last_papers = papers
        values = cells[0]
        pair = _PAIR_VALUE.search(sentence)
        if pair:
            labels = re.findall("흑백|컬러", sentence)
            if (len(labels) != 2 or set(labels) != set(values) or len(readings) != 1
                    or [values[mode] for mode in labels] != [Decimal(v) for v in pair.groups()[:2]]):
                return False
            continue
        for read in readings:
            # For a pair in one clause bind each number to its nearest mode
            # label. Respect "22.5 ipm(흑백)" when the mode follows the cell.
            left, right = sentence[:read.start()], sentence[read.end():]
            after = re.match(r"\s*\(\s*(흑백|컬러)\s*\)", right)
            before = re.findall(r"흑백|컬러", left)
            mode = after[1] if after else before[-1] if before else None
            if mode is None and len(modes) == 1:
                mode = next(iter(modes))
            if not mode or values[mode] != Decimal(read[1]):
                return False
    return True


@dataclass(frozen=True)
class Job:
    owner: str
    mode: str
    paper: str | None
    sides: int


def _workload_sides(q):
    # Remove model and paper identifiers before counting. Every other numeric
    # input must be accounted for; otherwise it could change the workload.
    workload = re.sub(_MODEL, " ", _SIZE.sub(" ", q), flags=re.I)
    sheets = list(_SHEETS.finditer(workload))
    sides = _SIDES.findall(workload)
    if len(sheets) != 1 or len(sides) > 1 or _PARTIAL_WORKLOAD.search(workload):
        return None
    batch = sheets[0]
    if (re.search(r"(?:최대|최소|적어도|많아야|대략|약|[<>≤≥≈])\s*$", workload[:batch.start()])
            or re.match(r"\s*(?:이하|이상|초과|미만|이내|가량|정도|내외|남짓|쯤)", workload[batch.end():])):
        return None
    if (re.search(r"\d", _SIDES.sub(" ", _SHEETS.sub(" ", workload)))
            or re.search(r"[+−-]\s*\d+\s*(?:장|매|면)", workload)):
        return None
    expected = 2 * int(batch[1])
    if sides:
        return expected if int(sides[0]) == expected else None
    # When the number of images was omitted, both faces must belong to this
    # very batch. A duplex capability question elsewhere is not proof.
    if (_BOTH_SIDES_OF_SHEETS.match(workload, batch.end())
            and not re.search(r"(?:총|합계|도합)\s*[가-힣]+\s*(?:면|쪽|페이지)", workload)):
        return expected
    return None


def request(question, models):
    if not question or len(models or ()) != 1:
        return None
    q = unicodedata.normalize("NFKC", question)
    feeders = list(_ADF.finditer(q))
    if "스캔" not in q or not feeders or any(_FEEDER_EXCLUDED.match(q, m.end()) for m in feeders):
        return None
    info = recognition(q)
    if (not info.safe_to_apply or info.targets != tuple(models) or _EXTRA.search(q)
            or not re.search(r"매뉴얼|설명서", q) or not _BROCHURE_RATE.search(q)
            or not re.search(r"자동\s*양면\s*스캔", q) or not re.search(r"PC|컴퓨터", q, re.I)
            or not re.search(r"앞뒤|앞뒷면|앞면.{0,16}뒷면", q) or not re.search(r"계산|환산", q)
            or not re.search(r"(?:시간|걸리|걸립|걸릴)", q) or q.count("?") > 2):
        return None
    modes = set(re.findall(r"흑백|컬러", q))
    sizes = list(_SIZE.finditer(q))
    papers = {_paper(m[0]) for m in sizes}
    if (not papers and re.search(r"용지|판형|규격|크기", q)
            or any(re.search(r"(?:제외|아닌|아니|이외|대신|말고|빼고|다른)", q[m.end():m.end()+12])
                   for m in sizes)):
        return None
    sides = _workload_sides(q)
    if len(modes) != 1 or len(papers) > 1 or sides is None:
        return None
    return Job(models[0], modes.pop(), next(iter(papers), None), sides)


def _pdf_source(chunk, family):
    return (chunk.document_id.startswith(family) and chunk.document_type == "pdf"
            and chunk.pdf_page and chunk.pdf_page > 0
            and chunk.pdf_page_end in (None, chunk.pdf_page)
            and re.fullmatch(rf"{re.escape(chunk.document_id)}#p{chunk.pdf_page}#\d+", chunk.chunk_id))


def _driver_models(job, chunk):
    """None for unrelated text, an empty set for an ambiguous or inapplicable option."""
    section = chunk.section or ""
    if (not _pdf_source(chunk, "MAN-") or job.owner not in chunk.applicable_models
            or chunk.chunk_type != "procedure" or "스캔" not in section
            or "TWAIN" not in section.upper() or "컴퓨터" not in section):
        return None
    lines = [line.strip() for line in chunk.text.splitlines()
             if re.match(r"\s*(?:\d+\.\s*)?양면\s*스캔\s*\(", line)]
    if not lines:
        return None
    option = _DUPLEX_OPTION.fullmatch(lines[0]) if len(lines) == 1 else None
    owners = set(re.findall(_MODEL, option[1])) if option else set()
    if job.owner in owners or not owners.intersection(chunk.applicable_models):
        return set()
    return owners


def adf_specification(job, driver, corpus):
    """Corroborate the driver's exclusion against its manual's closed hardware list."""
    owners = _driver_models(job, driver)
    if not owners:
        return None
    specs = [c for c in corpus if c.document_id == driver.document_id
             and c.version == driver.version and c.source_url == driver.source_url
             and c.chunk_type == "table_row" and (c.section or "").endswith("› 스캐너 사양")
             and re.search(r"(?m)^자동\s*양면\s*스캔", c.text)]
    if len(specs) != 1 or not _pdf_source(specs[0], "MAN-"):
        return None
    spec = specs[0]
    row = _ADF_SPEC.fullmatch(spec.text.strip())
    # The row metadata includes only the listed models tracked in this corpus.
    # The complete printed list must independently match the driver's list.
    if (row and set(re.findall(_MODEL, row[1])) == owners
            and set(spec.applicable_models) == owners.intersection(driver.applicable_models)):
        return spec
    return None


@dataclass(frozen=True)
class Plan:
    job: Job
    paper: str
    rate: Decimal
    standard: str
    rate_id: str
    manual_id: str

    def rate_only(self, prior):
        """Recognize a scalar and an optional source-local paper availability caveat."""
        if not prior:
            return False
        lines = prior.strip().splitlines()
        if len(lines) not in {1, 2} or any(_REF.findall(line) != [self.rate_id] for line in lines):
            return False
        if len(lines) == 2:
            caveat = re.fullmatch(r"(?:이|해당|인용한)\s*(?:표|행)(?:에는|에서는|에)\s*"
                                  r"(A4|Letter|레터|Legal)\s*(?:용지)?(?:의)?\s*(?:흑백|컬러)?\s*스캔\s*속도(?:가|는)?\s*"
                                  r"(?:따로\s*)?(?:기재|표시)(?:되어\s*있지|되지)\s*않습니다[.]?",
                                  _REF.sub("", lines[1]).strip(), re.I)
            if not caveat or _paper(caveat[1]) == _paper(self.paper):
                return False
        body = _REF.sub("", lines[0]).strip().rstrip(".")
        labels = re.findall(_MODEL, body, re.I)
        if labels and set(label.upper() for label in labels) != {self.job.owner}:
            return False
        if ("\n" in body or len(_DIRECT_VALUE.findall(body)) != 1 or not re.search(r"스캔\s*속도", body)
                or re.search(r"아니|아닌|않|없|못|미기재|미지원|거짓|제외|참고|반면|그러나|다른|최대|최소|[?!;]", body)):
            return False
        bare = _SIZE.sub(" ", re.sub(_MODEL, " ", body, flags=re.I))
        bare = _DIRECT_VALUE.sub(" ", bare)
        return not re.sub(r"스캔\s*속도|브로슈어|브로셔|카탈로그|흑백|컬러|단면|용지|기준|"
                          r"조건|에서는|에서|입니다|이다|으로|\s|[의은는일때에로:()]", "", bare)

    def answer(self, prior="", rate_line="", *, adf_spec=None):
        j = self.job
        manual = f"[{self.manual_id}]"
        brochure = f"[{self.rate_id}]"
        if prior:
            # Keep an already cited finding of exclusion. Its absence from the
            # named driver-option list is verified below against that same row.
            body = _REF.sub("", prior)
            if (_REF.findall(prior) != [self.manual_id] or set(re.findall(_MODEL, body, re.I)) != {j.owner}
                    or not re.search(r"(?:모델|기종)\s*목록에.{0,18}없|양면\s*스캔.{0,18}(?:지원하지\s*않|미지원)", body)
                    or len(body.splitlines()) != 1 or len(re.findall(r"[.!?]", body.strip(" .!?"))) != 0
                    or not re.search(r"(?:(?:지원|안내|표시|제공|기재)되지\s*않습니다|지원하지\s*않습니다|"
                                     r"할\s*수\s*없습니다|미지원입니다)[.\s]*$", body)
                    or re.search(r"ipm|ppm|cpm|속도|반면|그러나|하지만|이지만|있지만|않는\s*것|없지|"
                                 r"가능(?:합니다|한|하며)|[;；]|\d", re.sub(_MODEL, "", body), re.I)):
                return None
            capability = prior
        else:
            capability = (f"매뉴얼의 PC용 TWAIN 자동 양면 스캔 옵션은 적용 모델이 한정되며 {j.owner}는 그 목록에 없습니다. "
                          f"이 PC 스캔 설정에서는 대상 모델의 ADF로 앞뒤를 한 번에 자동 스캔할 수 없습니다. {manual}")
        if adf_spec is not None:
            spec_ref = f"[{adf_spec.chunk_id}]"
            capability += f" 스캐너 사양의 ADF 자동 양면 스캔 지원 모델 목록에도 이 모델은 없습니다. {spec_ref}"
            manual = f"{manual} {spec_ref}"
        handling = f"앞면을 먼저 단면 스캔하고 원고를 뒤집어 다시 넣은 뒤 뒷면을 스캔하는 두 번의 작업이 필요합니다. {manual}"
        standard = f"({self.standard} 기준)" if self.standard else ""
        rated = rate_line or (f"{j.owner}의 브로슈어에 기재된 {self.paper} 기준 {j.mode} 스캔 속도{standard}는 "
                              f"{self.rate:f} ipm입니다. {brochure}")
        seconds = (j.sides * Decimal(60) / self.rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        seconds = format(seconds.normalize(), "f")
        assumption = "질문에 용지 크기가 명시되지 않았습니다. " if j.paper is None else ""
        estimate = (f"{assumption}용지가 {self.paper}이고 앞뒤를 각각 스캔하면 총 {j.sides}면 ÷ {self.rate:f}면/분 × 60초/분 "
                    f"= 약 {seconds}초입니다. 사람이 원고를 뒤집고 다시 넣는 시간은 제외한 이론값입니다. {manual} {brochure}")
        return "\n".join((capability, handling, rated, estimate))


def certify(job, chunks, *, manual_fallback=None):
    """Require a unique rate cell and an explicit, restricted duplex *scan* option."""
    if job is None:
        return None
    rates, manuals = [], []
    for c in chunks:
        section = c.section or ""
        if (_pdf_source(c, "BRO-") and job.owner in c.applicable_models
                and c.chunk_type == "table_row" and "스캔" in section):
            lines = unicodedata.normalize("NFKC", c.text).strip().splitlines()
            if not lines or not re.match(r"스캔\s*속도\s*\(\s*(?:흑백|컬러)", lines[0]):
                continue
            cell = _RATE.fullmatch(lines[0].strip())
            note = _ISO.fullmatch(lines[1].strip()) if len(lines) == 2 else None
            if not cell or cell[1] == cell[2] or (len(lines) != 1 and not note):
                return None
            if job.paper and _paper(cell[3]) != job.paper:
                continue
            value = Decimal(cell[4] if cell[1] == job.mode else cell[5])
            if min(Decimal(cell[4]), Decimal(cell[5])) <= 0:
                return None
            standard = re.sub(r"(ISO/IEC)\s*", r"\1 ", note[1]) if note else ""
            rates.append((cell[3], value, standard, c.chunk_id))
        owners = _driver_models(job, c)
        if owners is not None:
            if not owners:
                return None
            manuals.append(c.chunk_id)
    # If retrieval found the unique brochure cell but missed the driver
    # option, use the manual only if its sole candidate also agrees with the
    # same edition's hardware specification. Never manufacture a missing rate.
    if len(rates) == 1 and not manuals and manual_fallback is not None:
        corpus = manual_fallback()
        candidates = [c for c in corpus if _driver_models(job, c) is not None]
        if len(candidates) == 1 and adf_specification(job, candidates[0], corpus) is not None:
            manuals.append(candidates[0].chunk_id)
    if len(rates) == len(manuals) == 1:
        return Plan(job, *rates[0], manuals[0])
    return None
