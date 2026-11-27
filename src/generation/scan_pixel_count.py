"""Certify a theoretical raster size from physical dimensions and a brochure's optical DPI."""
from dataclasses import dataclass
from fractions import Fraction
import re
import unicodedata

from src.common.model_codes import recognition


_LENGTH = re.compile(r"(가로|너비|폭|세로|높이)\s*(?:가|이|는|은)?\s*"
                     r"(\d{1,5}(?:\.\d{1,6})?)\s*(mm|cm|인치|inch(?:es)?)", re.I)
_MM = {"mm": Fraction(1), "cm": Fraction(10), "인치": Fraction("25.4"),
       "inch": Fraction("25.4"), "inches": Fraction("25.4")}
_SPEC = re.compile(r"최대\s*광학\s*해상도|광학\s*(?:최대\s*해상도|해상도(?:의)?\s*최[대댓]값)")
_TOTAL = re.compile(r"(?:전체|총합|총)\s*(?:(?:픽셀|화소)\s*수|몇\s*(?:픽셀|화소))")
_BROCHURE = re.compile(r"브로슈어|브로셔|카탈로그")
_ADJUSTMENT = r"(?:보간|여백|크기\s*조절|리샘플링)"
_NO_ADJUSTMENT = re.compile(rf"{_ADJUSTMENT}(?:\s*[·,]\s*{_ADJUSTMENT})*"
                            r"\s*(?:이|가|은|는)?\s*(?:없이|없다고\s*가정(?:합니다|하세요))")
_INCH_DEF = re.compile(r"(?<![\d.])1\s*(?:인치|inch)\s*(?:는|가|=)\s*25\.4\s*mm(?:이고|이며|입니다)?", re.I)
_WORDS = re.compile(
    r"이론(?:상|적(?:인|으로)?)?|계산(?:상|하면|한|해\s*주세요|하세요)|알려\s*주세요|구해\s*주세요|"
    r"에\s*(?:있는|나온|적힌|기재된)|가정(?:한|하면|합니다)|적용한|설정한|광학\s*해상도|"
    r"스캔(?:합니다|하면|하는|할\s*때|할|한)?|"
    r"가로|세로|너비|높이|영역|원고|직사각형|부분|크기|각각|픽셀|화소|수|얼마(?:인가요|입니까)|"
    r"에서|으로|입니다|인가요|입니까|이고|이며|인|의|은|는|이|가|만|을|를|로|와|과|도|및|[\s·,.:?()]+"
)
_DPI_INT = r"(?:[1-9]\d{0,2}(?:,\d{3}){1,2}|[1-9]\d{0,6})"
_PAIR = rf"({_DPI_INT})\s*[x×]\s*({_DPI_INT})\s*dpi"
_ROW = re.compile(rf"(?:스캔\s*)?해상도\s*:\s*(?:\[\s*광학\s*\]|광학\s*:)\s*최대\s*{_PAIR}"
                  rf"(?:\s*/\s*(?:\[\s*확장\s*\]|확장\s*:)\s*최대\s*{_PAIR})?", re.I)


@dataclass(frozen=True)
class PixelCount:
    lines: tuple[str, ...]


def certify(question, models, chunks):
    if not question or len(models or ()) != 1 or not _TOTAL.search(question):
        return None
    rec = recognition(unicodedata.normalize("NFKC", question))
    if not rec.safe_to_apply or list(rec.targets) != list(models):
        return None
    model = models[0]
    q = rec.normalized_query.replace(model, "")
    if not (_BROCHURE.search(q) and _SPEC.search(q) and "스캔" in q
            and re.search(r"이론|계산", q)):
        return None
    q = _INCH_DEF.sub("", _NO_ADJUSTMENT.sub("", q))
    dims = _LENGTH.findall(q)
    remaining = _TOTAL.sub("", _SPEC.sub("", _BROCHURE.sub("", _LENGTH.sub("", q))))
    if len(dims) != 2 or _WORDS.sub("", remaining):
        return None
    axes = {"가로" if axis in {"가로", "너비", "폭"} else "세로": Fraction(n) * _MM[unit.lower()]
            for axis, n, unit in dims}
    if set(axes) != {"가로", "세로"} or min(axes.values()) <= 0:
        return None
    # Conditional rows (e.g. an ADF with a different limit), contradictory or
    # unscoped data do not establish a single optical resolution for the task.
    rows = [c for c in chunks if c.document_id.startswith("BRO-") and model in c.applicable_models
            and c.chunk_type == "table_row" and "스캔" in (c.section or "") and "광학" in c.text]
    if len(rows) != 1:
        return None
    row = rows[0]
    if (row.document_type != "pdf" or row.pdf_page_end not in (None, row.pdf_page)
            or not row.chunk_id.startswith(f"{row.document_id}#p{row.pdf_page}#")):
        return None
    match = _ROW.fullmatch(unicodedata.normalize("NFKC", row.text).strip())
    if not match:
        return None
    dx, dy = (int(n.replace(",", "")) for n in match.groups()[:2])
    width = axes["가로"] * dx / _MM["인치"]
    height = axes["세로"] * dy / _MM["인치"]
    if width.denominator != 1 or height.denominator != 1:
        return None
    x, y = int(width), int(height)
    return PixelCount((f"- {model}의 최대 광학 해상도 {dx:,} × {dy:,} dpi에서 질문의 영역은 "
                       f"이론상 가로 {x:,}픽셀 × 세로 {y:,}픽셀, 총 {x * y:,}픽셀입니다. [{row.chunk_id}]",))
