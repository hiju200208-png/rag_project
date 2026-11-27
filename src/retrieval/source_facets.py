"""Conservative explicit-constraint guards for the offline Day-5 adapter.

Not a general semantic parser or an answerability classifier. Unknown or
unreviewed constraints remain unresolved, not confirmed unsupported.
"""
from __future__ import annotations

import re
import unicodedata

_RISK = (
    ("guarantee", r"보증|보장|확약|guarantee(?:d)?|warranty"),
    ("distance", r"(?<![\w.])\d+(?:\.\d+)?\s*(?:km|cm|mm|m|킬로미터|센티미터|미터)(?![A-Za-z])\s*(?:거리|떨어|이격|밖|앞|뒤|에서|지점)"),
    ("distance", r"(?:거리|이격)\s*(?:가|는|에서|약|정확히)?\s*\d+(?:\.\d+)?\s*(?:m|mm|cm|km|미터)(?![A-Za-z])"),
    ("environment", r"회의실|사무실|실외|야외|현장|실사용|사용자\s*환경|실제\s*환경"),
    ("media", r"광택지|코팅지|인화지|사진\s*용지|재생지|봉투|라벨\s*용지"),
    ("policy", r"운송비|배송비|반납비|수리비|출장비|비용|보전|배상|기사\s*배정|서비스\s*센터|처리\s*기한"),
    ("custom_measurement", r"마찰\s*계수|마찰력|(?:뚜껑|커버|덮개)\s*(?:자체의?\s*)?(?:질량|무게)"),
    ("network_timing", r"이메일.{0,40}(?:출력|인쇄).{0,20}(?:시간|초|분)|(?:네트워크|인터넷)\s*(?:속도|지연)"),
)
_QUALIFIERS = (
    ("maximum", r"최대|최고|maximum|\bmax\b|up to"),
    ("minimum", r"최소|최저|minimum|\bmin\b"),
    ("approximate", r"약(?=\s|\d)|대략|approximately|\bapprox\.?"),
    ("recommended", r"권장|추천|recommended"),
)
_EXACT = re.compile(r"정확히|정확한|확정값|exact(?:ly)?", re.I)


def unreviewed_facets(text: str) -> tuple[str, ...]:
    """Return literal matched spans, retaining the original clause separately."""
    return tuple(dict.fromkeys(f"{kind}:{m.group().strip()}"
        for kind, pattern in _RISK for m in re.finditer(pattern, text, re.I)))


def qualifier_facets(text: str) -> tuple[str, ...]:
    return tuple(kind for kind, pat in _QUALIFIERS if re.search(pat, text, re.I))


def qualifier_gaps(question: str, value_and_condition: str) -> tuple[str, ...]:
    """Do not widen a qualified value; require literal qualifier agreement.

    This intentionally does not derive max/min from numeric ranges or infer a
    manufacturer guarantee from a marketing claim. Ordinary unqualified
    questions may receive a qualified fact with its original qualifier intact.
    """
    needed = set(qualifier_facets(question))
    supplied = set(qualifier_facets(value_and_condition))
    gaps = [f"qualifier:{x}" for x in sorted(needed - supplied)]
    if _EXACT.search(question) and supplied.intersection({"maximum","minimum","approximate","recommended"}):
        gaps.append("qualifier:exact_not_estimate_or_bound")
    return tuple(gaps)


def explicit_support(value: str | None) -> str | None:
    """Only explicit unambiguous cell labels; blank, dash, tick and symbols
    require an independently reviewed legend and are not inferred here."""
    normalized = " ".join(unicodedata.normalize("NFC", value or "").split()).casefold()
    if normalized in {"지원", "지원함", "지원됨", "가능", "예", "yes", "supported", "available"}:
        return "supported"
    if normalized in {"미지원", "지원 안 함", "지원하지 않음", "지원 안 됨", "불가", "아니요", "no",
                      "not supported", "unsupported", "not available"}:
        return "unsupported"
    return None


def normalized_condition(value: str | None) -> tuple[str, ...]:
    return tuple(sorted(unicodedata.normalize("NFC", value or "").casefold().split()))
