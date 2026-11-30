"""Complete a duplex borderless claim from the restriction on the cited printable-area page."""

import re

from src.common.config import metadata
from src.common.model_codes import recognition
from src.generation.derived_reasoning import _eligible

_BORDERLESS = re.compile(r"보더리스|여백\s*(?:없이|없는)|가장자리까지")
_DUPLEX = re.compile(r"양면|앞뒤")
_CITATION = re.compile(r"\[(?:BRO|MAN|QSG)-[^\]\s]+#p\d+#\d+\]")
_LIMIT = re.compile(r"여백 없이 인쇄 기능은 (?:봉투용지 및 )?양면 인쇄에 사용할 수 없습니다\.")
_CLAIM_WORDS = re.compile(
    r"양면|앞뒤|안내지도|안내지|지도|용지|보더리스|여백\s*(?:없이|없는)|가장자리까지|"
    r"인쇄|지원|가능|불가|기능|사용|함께|여부|제공된|설명서|공식|근거|문서|자료|"
    r"확인|명시|기재|판단|단정|적용|불명확|어렵|부족|자동|되지|되어|되|할|하|있|없|않|습니다|합니다|됩니다|입니다|"
    r"수|인지|는지|한지|적인|지|았|에서|에는|에도|만으로|으로|에|의|이|가|은|는|을|를|와|과|로|"
    r"[\s*‘’“”\[\]「」:.,\-]"
)


def requested(question, models):
    if len(models) != 1 or not _DUPLEX.search(question) or not _BORDERLESS.search(question):
        return False
    scope = recognition(question)
    return scope.safe_to_apply and scope.targets == tuple(models)


def _source(model, anchors, store):
    guides = {d["document_id"]: d for d in metadata()["documents"]
              if d["document_id"].startswith("MAN-") and model in d["target_models"]}
    pages = set()
    for c in anchors:
        guide = guides.get(c.document_id)
        if (guide and _eligible(c, model) and (c.section or "").endswith(" > 인쇄 불가능 영역")
                and (c.version, c.source_url) == (guide["version"], guide["source_url"])):
            pages.add((c.document_id, c.pdf_page, c.section, c.version, c.source_url))
    if len(pages) != 1:
        return None
    candidates = [c for c in store.all() if _eligible(c, model)
                  and (c.document_id, c.pdf_page, c.section, c.version, c.source_url) in pages
                  and _DUPLEX.search(c.text) and _BORDERLESS.search(c.text)]
    if len(candidates) == 1 and candidates[0].chunk_type == "text" and _LIMIT.fullmatch(candidates[0].text):
        return candidates[0]
    return None


def _duplex_claim(text, model):
    claim = _CITATION.sub("", text).replace(model, "")
    return bool(_DUPLEX.search(claim) and _BORDERLESS.search(claim) and not _CLAIM_WORDS.sub("", claim))


def include_restriction(question, models, chunks, store, cap):
    if len(chunks) >= cap or not requested(question, models):
        return chunks
    note = _source(models[0], chunks, store)
    if note is None or any(c.chunk_id == note.chunk_id for c in chunks):
        return chunks
    return [*chunks, note]


def _mixed_line(line, model, note, evidence, corrected):
    # A draft may cite one paragraph at the end for both a cut-sheet statement
    # and an unsupported conclusion about duplex. Attach that citation to the
    # original cut-sheet clause before replacing the duplex clause.
    refs = set(_CITATION.findall(line))
    anchors = [c for c in evidence if f"[{c.chunk_id}]" in refs and _eligible(c, model)
               and (c.document_id, c.pdf_page, c.section, c.version, c.source_url)
               == (note.document_id, note.pdf_page, note.section, note.version, note.source_url)
               and "낱장" in c.text.replace(" ", "") and _BORDERLESS.search(c.text)]
    if len(refs) != 1 or len(anchors) != 1:
        return None
    ref = f"[{anchors[0].chunk_id}]"
    for boundary in re.finditer(r"[,，;；。]|\.(?=\s)|(?<=지만)(?=\s)", line):
        prefix = line[:boundary.start()].rstrip()
        tail = line[boundary.end():].strip()
        if ("낱장" in tail and not _DUPLEX.search(tail) and _BORDERLESS.search(tail)
                and _duplex_claim(prefix, model)):
            # Separate sentences can put the doubtful claim first and the
            # correctly cited cut-sheet explanation second.
            if boundary.group() in {".", "。"} and ref in tail:
                return f"{corrected} {tail}"
        if "낱장" not in prefix:
            continue
        # Ignore a leading Markdown subject label such as “양면 인쇄:”. A second
        # duplex assertion in the surviving clause would still be contradictory.
        plain_prefix = re.sub(r"^\s*[-* ]*(?:양면|앞뒤)\s*[가-힣 ]{0,15}:\**\s*", "", prefix)
        if _DUPLEX.search(plain_prefix):
            continue
        # The second clause can omit the shared subject ("borderless") when
        # the preceding cut-sheet clause already names it. Only resolve that
        # ellipsis for an uncertainty statement about duplex support.
        shared = (_BORDERLESS.search(plain_prefix) and re.search(r"지원\s*여부", tail)
                  and re.search(r"확인|명시|판단|불명확", tail))
        if not _duplex_claim(tail, model) and not (shared and _duplex_claim("보더리스 " + tail, model)):
            continue
        sep = boundary.group()
        if ref in prefix:
            return f"{prefix}{sep} {corrected}"
        if sep in {".", "。"}:
            return f"{prefix}{sep} {ref} {corrected}"
        return f"{prefix} {ref}{sep} {corrected}"
    return None


def repair(question, models, text, evidence, store):
    if not requested(question, models):
        return None
    note = _source(models[0], [c for c in evidence if f"[{c.chunk_id}]" in text], store)
    if note is None:
        return None
    lines = text.splitlines()
    corrected = f"{note.text} [{note.chunk_id}]"
    affected = [i for i, line in enumerate(lines) if _DUPLEX.search(line)]
    if not affected:
        return "\n".join([*lines, corrected]), [*evidence, note]
    if len(affected) != 1:
        return None
    i = affected[0]
    claim = _CITATION.sub("", lines[i]).replace(models[0], "")
    if (f"[{note.chunk_id}]" in lines[i] and re.search(r"사용할 수 없|인쇄할 수 없|불가", claim)
            and not re.search(r"확인|불명|미확인|근거|명시|여부", claim)):
        return None
    if _duplex_claim(lines[i], models[0]):
        lines[i] = ("- " if lines[i].startswith("- ") else "") + corrected
    else:
        replacement = _mixed_line(lines[i], models[0], note, evidence, corrected)
        if replacement is None:
            return None
        lines[i] = replacement
    return "\n".join(lines), [*evidence, note]
