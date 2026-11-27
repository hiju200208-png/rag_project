"""Read parallel acoustic measurements for numerical validation of a cited brochure row."""
import re


_ROW = re.compile(
    r"(?P<field>[^:\n()]+)\s*\(\s*(?P<mode>[가-힣]+)\s*/\s*저소음\s+(?P=mode)\s*\)"
    r"\s*:\s*LpAm\s*=\s*(?P<ordinary>\d+(?:\.\d+)?)\s*dB\(A\)\s*/\s*"
    r"(?P<quiet>\d+(?:\.\d+)?)\s*dB\(A\)\s*\n"
    r"\[각주 [^\]\n]+\]\s*ISO\s*(?P<standard>\d{4,5})\s*기준[.]?"
)
_STANDARD = re.compile(r"(?<![A-Za-z0-9])ISO\s*(?=\d{4,5}(?!\d))", re.I)


def project(chunk, model):
    if (not model or not getattr(chunk, "document_id", "").startswith("BRO-")
            or getattr(chunk, "chunk_type", "") != "table_row" or model not in chunk.applicable_models):
        return None
    row = _ROW.fullmatch(chunk.text.strip())
    if not row:
        return None
    field, mode = row["field"].strip(), row["mode"]
    return (f"{field} 일반 {mode}: LpAm = {row['ordinary']} dB(A)\n"
            f"{field} 저소음 {mode}: LpAm = {row['quiet']} dB(A)\n"
            f"ISO {row['standard']} 기준")


def normalize_standard(text):
    return _STANDARD.sub("ISO ", text)
