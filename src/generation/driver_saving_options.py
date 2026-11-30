"""Bind each Windows driver's consumable-saving option to its own manual entry."""
import hashlib
import re
from functools import lru_cache

from src.common.config import DOC_INKJET, DOC_LASER, ROOT, document_for_model, metadata
from src.common.model_codes import recognition
from src.generation.derived_reasoning import _eligible
from src.retrieval.corpus import evidence_fingerprint


_MODEL = re.compile(r"(?:DCP|MFC|HL)-[A-Z0-9]+")
_QUESTION_TERMS = re.compile(
    r"(?:\s|[?？.,·/()]|Windows|윈도우|사무실|잉크젯|레이저|잉크|토너|소모품|프린터|드라이버|"
    r"인쇄|출력|제품|모델|기기|두|각각|각|모두|함께|옵션|기능|설정|모드|이름|명칭|명|"
    r"아끼(?:며|는|고|려면)|절약(?:하(?:는|며|고|려면))?|연하게|밝게|옅게|"
    r"켜려고|사용하려고|하려고|하려면|하는데|하는|합니다|있습니다|무엇(?:인가요|입니까)|"
    r"알려\s*(?:줘|주세요)|뭔가요|인가요|입니까|그리고|그|은|는|을|를|의|에서|에|와|과|및|로|가|이)+", re.I
)
_INK = re.compile(r"(잉크 농도 감소)\s+(잉크를 절약하려면 이 기능을 선택합니다\.)")
_TONER = re.compile(r"(?m)^\d+\. (토너 절약 모드)\s+문서를 인쇄할 때 토너를 적게 사용하려면 이 기능을 선택합니다\.")
_OPTIONS = re.compile(r"(?m)^(\d+\. 다른 인쇄 옵션 버튼) (고급 색 설정) ")
# Reviewed on the inkjet manual's Windows advanced-driver page: the model
# qualifier is inline on one sibling; the saving option has its own heading.
# Geometry digest covers every sorted PDF block's (x0 in tenths of a point,
# whitespace-normalized text), serialized as compact UTF-8 JSON arrays.
_REVIEWED_LAYOUT = "1a94af2124356ea04980b8229d482603aadfdc9bebb4c7d1069315e6d0896b59"
_REVIEWED_ROWS = "f49b100f18d7e3dc8c77ca1be29242d7638675d636084b1fae2a7d7cb87b9c89"


def requested(question, models):
    if (len(models) != 2 or not re.search(r"Windows|윈도우", question, re.I) or "드라이버" not in question
            or not re.search(r"아끼|절약", question) or not re.search(r"이름|명칭|옵션명|설정명|기능명", question)):
        return False
    scope = recognition(question)
    return (scope.safe_to_apply and scope.targets == tuple(models)
            and {document_for_model(m) for m in models} == {DOC_INKJET, DOC_LASER}
            and bool(_QUESTION_TERMS.fullmatch(_MODEL.sub("", scope.normalized_query or question))))


@lru_cache(maxsize=8)
def _page_blocks(path, expected_hash, page_number, mtime_ns, file_size):
    """Cache verified page text and indentation without retaining the PDF itself."""
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != expected_hash:
        return ()
    import pymupdf

    with pymupdf.open(stream=data, filetype="pdf") as pdf:
        blocks = pdf[page_number - 1].get_text("blocks", sort=True)
    return tuple((x0, " ".join(text.split())) for x0, _, _, _, text, _, kind in blocks if kind == 0)


def _sibling_excerpt(anchor, row, option, definition, model):
    """A scoped heading and its unqualified siblings can share an indexed chunk.

    Confirm the numbered parent and the two option headings on the original
    PDF. A bare model-group caption can change ownership of all following rows.
    """
    doc = next((d for d in metadata()["documents"] if d["document_id"] == row.document_id), None)
    if not doc or (doc["version"], doc["source_url"]) != (row.version, row.source_url):
        return None
    path = ROOT / doc["local_file"]
    try:
        stat = path.stat()
        blocks = _page_blocks(path, doc["sha256"], row.pdf_page, stat.st_mtime_ns, stat.st_size)
    except (FileNotFoundError, ImportError):
        # Deployments without source PDFs or a renderer may use this exact,
        # previously checked projection. Do not fall back on a hash mismatch.
        receipt = evidence_fingerprint([anchor, row], {row.document_id: doc["sha256"]},
                                       structure={"driver_option_page_layout": _REVIEWED_LAYOUT})
        if receipt != _REVIEWED_ROWS:
            return None
    except (OSError, RuntimeError, IndexError, ValueError):
        return None
    else:
        if not _common_option(blocks, option, definition):
            return None
    label, description = definition.groups()
    # Preserve the real source ID, edition and page; only the certified option
    # is common to the model, not the surrounding narrow-model option list.
    return row.model_copy(update={"text": f"{label} {description}", "applicable_models": [model]})


def _common_option(blocks, option, definition):
    if not blocks:
        return False
    parent, first_option = option.groups()
    label, description = definition.groups()
    positions = {value: [i for i, (_, text) in enumerate(blocks) if text == value]
                 for value in (parent, first_option, label)}
    if any(len(v) != 1 for v in positions.values()):
        return False
    parent_index, first_index, index = (positions[name][0] for name in (parent, first_option, label))
    if not (parent_index + 1 == first_index < index < len(blocks) - 1):
        return False
    x = blocks[first_index][0]
    if (abs(blocks[index][0] - x) > 1 or blocks[index + 1][0] <= x + 1
            or not blocks[index + 1][1].startswith(description)):
        return False
    for indent, text in blocks[first_index:index]:
        if indent < x - 1 or "관련 모델" in text or "적용 모델" in text:
            return False
        if _MODEL.search(text) and not (
            abs(indent - x) <= 1 and re.fullmatch(r"\([A-Z0-9/-]+\)\s+[^()]+", text)
        ):
            return False
    return True


def certify(question, models, ranked, corpus):
    if not requested(question, models):
        return None
    drivers = {document_for_model(m): m for m in models}
    driver_rows = [c for c in ranked if c.chunk_type == "procedure" and "인쇄(Windows)" in (c.section or "")
                   and c.section.endswith("› 고급 탭")]
    anchor = [(c, match) for c in driver_rows if c.document_id == DOC_INKJET and _eligible(c, drivers[DOC_INKJET])
              if (match := _OPTIONS.search(c.text))]
    toner = [(c, match[1]) for c in driver_rows if c.document_id == DOC_LASER and _eligible(c, drivers[DOC_LASER])
             for match in _TONER.finditer(c.text)]
    if len(anchor) != 1 or len(toner) != 1:
        return None
    header, options = anchor[0]
    ink = [(c, match) for c in corpus if (c.document_id, c.pdf_page, c.section, c.version, c.source_url)
           == (header.document_id, header.pdf_page, header.section, header.version, header.source_url)
           and c.document_type == "pdf" and c.pdf_page_end in (None, c.pdf_page)
           and re.fullmatch(rf"{re.escape(c.document_id)}#p{c.pdf_page}#\d+", c.chunk_id)
           for match in _INK.finditer(c.text)]
    if len(ink) != 1:
        return None
    row, entry = ink[0]
    ink_source = _sibling_excerpt(header, row, options, entry, drivers[DOC_INKJET])
    if ink_source is None:
        return None
    choices = {drivers[DOC_INKJET]: (ink_source, entry[1]), drivers[DOC_LASER]: toner[0]}
    body = "\n".join(f"{m}의 Windows 드라이버 절약 옵션은 [{choices[m][1]}]입니다. [{choices[m][0].chunk_id}]"
                     for m in models)
    return body, [choices[m][0] for m in models]
