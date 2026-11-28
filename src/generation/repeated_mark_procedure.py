"""Follow a measured print-defect symptom to the manual's model-specific cleaning steps."""
import re
from dataclasses import dataclass

from src.common.model_codes import recognition
from src.common.schemas import Chunk


_PITCH = re.compile(r"(?<![\d.,-])(\d+(?:\.\d+)?)\s*mm\s*간격", re.I)
_DEFECT = re.compile(r"점|표식|자국|무늬")
_STEP = re.compile(r"^(\d+)\.\s+(.+)$")
_REF = re.compile(r"\[(?:MAN|BRO|QSG)-[^\[\]\s]+#p\d+#\d+\]")
_DECLINE = re.compile(r"(?:확인|알|찾|명시|기재|제공).{0,12}(?:없|않)|없습니다")
_PROCEDURE_WORDS = ("제어판", "메뉴", "경로", "인쇄", "출력", "내용", "항목", "용지", "실제", "닦", "청소",
                    "드럼", "유니트", "부품", "방법", "단계", "절차", "시작", "구체", "근거", "제공", "자료",
                    "문서", "설명서", "기재", "명시", "확인", "찾", "알", "없", "않", "및", "준비")


def requested_pitch(question, models):
    matches = _PITCH.findall(question)
    if (len(models) != 1 or len(matches) != 1 or not _DEFECT.search(question)
            or "반복" not in question or not re.search(r"청소|닦", question)
            or not re.search(r"인쇄|출력", question) or not re.search(r"제어판|메뉴", question)):
        return None
    scope = recognition(question)
    return matches[0] if scope.safe_to_apply and scope.targets == tuple(models) else None


def _physical_row(chunk):
    return (chunk.document_type == "pdf" and chunk.document_id.startswith("MAN-")
            and chunk.pdf_page_end in (None, chunk.pdf_page)
            and re.fullmatch(rf"{re.escape(chunk.document_id)}#p{chunk.pdf_page}#\d+", chunk.chunk_id))


@dataclass(frozen=True)
class Procedure:
    anchor: Chunk
    steps: tuple[Chunk, ...]

    @property
    def chunks(self):
        return [self.anchor, *self.steps]

    def complete(self, text):
        """Replace only a denial of the panel and cleaning instructions for this defect."""
        missing = [line for line in text.splitlines() if _DECLINE.search(_REF.sub("", line))]
        if len(missing) != 1 or set(_REF.findall(text)) != {f"[{self.anchor.chunk_id}]"}:
            return text
        claim = _REF.sub("", missing[0])
        tokens = re.findall(r"[가-힣a-zA-Z0-9]+", claim)
        if (not re.search(r"제어판|메뉴", claim) or not re.search(r"청소|닦", claim)
                or not re.search(r"인쇄|출력", claim) or not all(t.startswith(_PROCEDURE_WORDS) for t in tokens)):
            return text
        kept = [line for line in text.splitlines() if line != missing[0] and line.strip()]
        if not kept or not all(f"[{self.anchor.chunk_id}]" in line for line in kept):
            return text
        for chunk in self.steps:
            sentences = []
            for line in chunk.text.splitlines():
                step = _STEP.match(line)
                body = step[2] if step else re.sub(r"^\[(?:중요|참고|주의)\]\s*", "", line)
                # Printed key icons have no text in the source. Keep identifiable
                # power actions, and never guess a missing key's name.
                body = re.sub(r"^[을를]\s+(?:(?:길게\s+)?눌러\s+)?", "", body)
                if body == "누릅니다.":
                    continue
                sentences.append(body)
            kept.append(" ".join(sentences) + f" [{chunk.chunk_id}]")
        return "\n".join(kept)


def certify(pitch, model, ranked, corpus):
    anchors = [c for c in ranked if _physical_row(c) and c.chunk_type == "text"
               and model in c.applicable_models and "청소" in (c.section or "")
               and _PITCH.findall(c.text) == [pitch] and _DEFECT.search(c.text) and "반복" in c.text]
    if len(anchors) != 1:
        return None
    anchor = anchors[0]
    prefix = anchor.section + " › "
    steps = sorted((c for c in corpus if c.document_id == anchor.document_id
                    and model in c.applicable_models and (c.section or "").startswith(prefix)),
                   key=lambda c: (c.pdf_page, c.chunk_id))
    if (not steps or len({c.section for c in steps}) != 1
            or model not in re.findall(r"(?:MFC|DCP|HL)-[A-Z0-9]+", steps[0].section[len(prefix):])
            or any(not _physical_row(c) or c.chunk_type != "procedure" or c.source_url != anchor.source_url
                   or c.version != anchor.version or c.pdf_page < anchor.pdf_page for c in steps)):
        return None
    pages = sorted({c.pdf_page for c in steps})
    if pages != list(range(pages[0], pages[-1] + 1)):
        return None
    lines = [line for c in steps for line in c.text.splitlines()]
    numbers = [int(step[1]) for line in lines if (step := _STEP.match(line))]
    if (not numbers or numbers != list(range(1, numbers[-1] + 1))
            or any(not _STEP.match(line) and not re.match(r"^\[(?:중요|참고|주의)\]", line) for line in lines)):
        return None
    # Without both ends, actual panel output, and the surface-care instructions
    # the selected branch is not a complete maintenance procedure.
    body = "\n".join(lines)
    if ("대기 모드" not in lines[0] or "제품을 켭니다" not in lines[-1]
            or not all(s in body for s in ("확인 용지", "인쇄됩니다", "제품을 끕니다", "커버를 닫", "마른 면봉",
                                           "휠을 제외", "만지지 마십시오", "뾰족한 물체", "액체", "닦지 마십시오"))
            or not re.search(r"\[[^\]\n]+\]\s*>\s*\[|메뉴.{0,5}누릅니다", body)):
        return None
    return Procedure(anchor, tuple(steps))
