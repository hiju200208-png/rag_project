"""Bind the label-loading steps to the manual-slot capacity and output footnote."""
from dataclasses import dataclass
import re

from src.common.model_codes import recognition
from src.generation.derived_reasoning import _eligible


_SECTION = "수동 공급 슬롯을 사용하여 두꺼운 용지와 라벨 적재 및 인쇄"
_CAPACITY = re.compile(r"(?m)^용지 입력 › 수동 급지 슬롯 › 최대 용지 용량: (.+)$")
_TYPES = re.compile(r"(?m)^용지 입력 › 수동 급지 슬롯 › 용지 유형: (.+)$")
_NEXT = re.compile(r"(?m)^\d+\. (인쇄된 페이지가 제품 뒤쪽으로 출력된 후에 수동 공급 슬롯에 다음 용지를 넣습니다\.)")
_REMOVE = re.compile(r"(라벨의 경우 얼룩이 지는 것을 방지하려면 인쇄된 페이지가 제품에서 배출된 즉시 "
                     r"배지용지함에서 꺼내는 것이 좋습니다\.)")
_SLOT = re.compile(r"수동\s*(?:공급|급지)\s*슬롯")
_ONE = re.compile(r"한\s*장씩|1\s*[장매]씩|한\s*번에\s*(?:한\s*장|1\s*[장매])")
_QUANTITY = re.compile(r"(?:한꺼번에|한\s*번에|동시에|여러\s*장|(?:\d+|두|세)\s*[매장])")
_NEXT_SHEET = re.compile(r"다음\s*(?:라벨|용지|장|페이지)")
_CONFLICT = re.compile(
    r"확인할 수 없|제공되지 않|봉투|엽서|인쇄면.{0,9}아래|꺼내지|꺼낼 필요.{0,3}없|"
    r"(?:꺼내|제거하)(?:면|서는)\s*안|한\s*장씩\s*(?:넣|급지하|적재하)지|"
    r"(?:배출|출력)(?:되기|되기\s*직|이\s*끝나기|을\s*마치기)\s*전|"
    r"(?:일반|표준)\s*용지함에\s*(?:라벨을\s*)?(?:넣습니다|넣으세요|급지합니다)"
)


def requested(question, models):
    if not question or len(models) != 1 or "라벨" not in question or "인쇄" not in question:
        return False
    scope = recognition(question)
    return bool(scope.safe_to_apply and scope.targets == tuple(models)
                and re.search(r"매수|몇\s*[장매]|한\s*번에|한꺼번에|여러\s*장|장씩", question)
                and re.search(r"인쇄된|출력된|출력\s*후|배출|꺼내|얼룩", question)
                and not re.search(r"봉투|엽서|사진|양면|접착제|재사용|말고|제외|비교|복사|스캔", question))


@dataclass(frozen=True)
class LabelPlan:
    chunks: tuple
    model: str
    capacity: str
    next_sheet: str
    remove: str

    def repair(self, draft):
        load, output, specs, note = self.chunks
        lines = draft.splitlines()
        # Extend an actual, cited label-loading answer. Leave refusals and
        # conflicting capacities, directions or sequences to normal review.
        if not any(f"[{load.chunk_id}]" in s and _SLOT.search(s) for s in lines):
            return draft
        if _CONFLICT.search(draft):
            return draft
        scope = recognition(draft)
        if scope.status != "unspecified" and not (scope.safe_to_apply and scope.targets == (self.model,)):
            return draft
        singles = any(_SLOT.search(s) and _ONE.search(s) and
                      (f"[{load.chunk_id}]" in s or f"[{specs.chunk_id}]" in s) for s in lines)
        # A prohibition on a multi-sheet load is compatible with one-at-a-time.
        if any(_QUANTITY.search(s) and not _ONE.search(s) and
               not re.search(r"않|마십|마세|금지|안\s*됩", s) for s in lines):
            return draft
        has_next = any(_NEXT_SHEET.search(s) and re.search(r"뒤쪽|뒤로|후면", s)
                       and re.search(r"(?:배출|출력)(?:된\s*(?:다음|후)|되면)", s)
                       and f"[{output.chunk_id}]" in s for s in lines)
        if not has_next and any(_NEXT_SHEET.search(s) for s in lines):
            return draft
        has_removal = any(re.search(r"즉시|바로|곧바로", s) and re.search(r"꺼내|꺼냅|제거", s)
                          and f"[{note.chunk_id}]" in s for s in lines)
        if not singles:
            lines.insert(0, f"라벨은 용지함에 한꺼번에 넣지 않고 수동 급지 슬롯에 {self.capacity} 넣습니다. "
                            f"[{load.chunk_id}] [{specs.chunk_id}]")
        if not has_next:
            lines.append(f"{self.next_sheet} [{output.chunk_id}]")
        if not has_removal:
            lines.append(f"{self.remove} [{note.chunk_id}]")
        return "\n".join(lines) if lines != draft.splitlines() else draft


def certify(model, ranked, corpus):
    starts = [c for c in ranked if _eligible(c, model) and c.document_id.startswith("MAN-")
              and c.chunk_type == "procedure" and (c.section or "").endswith(_SECTION)
              and "수동 공급 슬롯에 한 번에 2매 이상 용지를 넣지 마십시오." in c.text
              and "한 장의 용지" in c.text and "인쇄면이 위로" in c.text
              and "후면 커버를 엽니다(페이스업 배지용지함)" in c.text and "수동 공급 슬롯 커버를 엽니다" in c.text]
    if len(starts) != 1:
        return None
    load = starts[0]
    same = [c for c in corpus if _eligible(c, model) and c.document_id == load.document_id
            and c.version == load.version and c.source_url == load.source_url]
    outputs = [(c,m[1]) for c in same if c.chunk_type == "procedure" and c.section == load.section
               and c.pdf_page in (load.pdf_page, load.pdf_page + 1) for m in _NEXT.finditer(c.text)]
    tables = [c for c in same if c.chunk_type == "table_row" and (c.section or "").endswith("인쇄 용지 사양")
              and _TYPES.search(c.text)]
    if len(outputs) != 1 or len(tables) != 1:
        return None
    output, next_sheet = outputs[0]
    table = tables[0]
    types = _TYPES.findall(table.text)
    capacities = _CAPACITY.findall(table.text)
    if len(types) != 1 or "라벨 용지" not in types[0].split(", ") or capacities != ["한 번에 한 장씩"]:
        return None
    notes = [(c,m[1]) for c in same if c.chunk_type == "text" and (c.pdf_page, c.section) == (table.pdf_page, table.section)
             for m in _REMOVE.finditer(c.text)]
    if len(notes) != 1:
        return None
    note, remove = notes[0]
    return LabelPlan((load, output, table, note), model, capacities[0], next_sheet, remove)
