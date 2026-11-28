"""Recover the poor-fixing table row and the Windows option's enclosing tab."""
from dataclasses import dataclass
from hashlib import sha256
import re

from src.common.model_codes import recognition
from src.generation.derived_reasoning import _eligible


# In this edition the PDF table parser interleaves its print sample with the
# recommendation and assigns the preceding row's title. PDF p478, printed p471,
# right column: three consecutive lines at y=593–616, opposite '정착 상태가 나쁨'.
_ROW_SEAL = "697bfbc24703cfb6c701a9a3b5673fb10f206cbe046658a00c363f9d66f73fa5"
_WINDOWS = re.compile(r"Windows|윈도(?:우)?", re.I)
_OTHER_PLATFORM = re.compile(r"\bmac(?:\s*OS)?|맥(?:용|북|OS|에서|과|도)|리눅스|Linux|AirPrint|안드로이드|iOS", re.I)
_MENU = re.compile(r"\[?다른 인쇄 옵션\]?\s*[>›→]\s*\[?출력물의 품질향상\]?")
_TAB = re.compile(r"\[?고급\]?(?:\s*탭)?\s*[>›→]\s*$")
_DRIVER_ENTRY = re.compile(r"\[?(?:인쇄\s*)?기본\s*설정(?:\s*\(또는\s*기본설정\))?\]?\s*[>›→]\s*$")
_CITE = re.compile(r"\[(?:MAN|BRO|QSG)-[^\s\[\]]+#p\d+#\d+\]")
_LABELED_LEVERS = re.compile(r"정착 상태가 나쁨: (후면 커버 안에 있는 2개의 녹색 레버가 위로 향해\s*있는지 확인합니다\. "
                             r"2개의 녹색 레버를 멈출 때까지 위로 올립니다\.)")
_OPTION = re.compile(r"(?m)^\d+\. (다른 인쇄 옵션) [^\n]*?(출력물의 품질향상) 용지 말림 정도를 줄이고 "
                     r"토너 정착을 개선하려면 이 옵션을 선택합니다\.")


def requested(question, models):
    if not question or len(models) != 1 or not _WINDOWS.search(question) or _OTHER_PLATFORM.search(question):
        return False
    if "토너" not in question or "드라이버" not in question or "봉투" in question:
        return False
    scope = recognition(question)
    return bool(scope.safe_to_apply and scope.targets == tuple(models)
                and re.search(r"정착\s*(?:불량|불완전|상태가\s*나|되지\s*않|이\s*나쁘)|"
                              r"(?:문지르|문질|비비).{0,22}(?:묻어|묻어나|번지|지워|떨어)", question)
                and re.search(r"(?:기기|기계|제품|장치|프린터\s*본체|하드웨어|후면).{0,15}(?:점검|확인|조작)", question)
                and re.search(r"설정|옵션|메뉴|항목|경로", question)
                and not re.search(r"정착\s*불량.{0,5}(?:아니|아닌|아닙)|드럼|분해|교체|전압|비용|펌웨어|속도|네트워크|"
                                  r"스캔|복사|말고|제외", question))


def _lever_row(chunks, remedies):
    """Rejoin only the verified edition's three fragments, keeping the physical page citation."""
    # A corrected extraction can use the labeled row directly. For legacy
    # fragments the page and content seal bind the label to its reviewed edition.
    labeled = [c for c in chunks if 0 <= remedies.pdf_page - c.pdf_page <= 1 and c.chunk_type == "table_row"
               and "인쇄 품질 개선" in (c.section or "")
               and _LABELED_LEVERS.fullmatch(c.text)]
    if labeled:
        if len(labeled) == 1:
            return labeled[0].model_copy(update={"text": labeled[0].text.split(": ", 1)[1]})
        return None
    if (remedies.document_id, remedies.version, remedies.pdf_page) != ("MAN-LASER-CVL2508", "KOR 버전 0", 479):
        return None
    siblings = sorted((c for c in chunks if c.pdf_page == remedies.pdf_page - 1 and c.section == remedies.section),
                      key=lambda c: c.chunk_id)
    for start in range(len(siblings) - 2):
        fragments = siblings[start:start + 3]
        if sha256("\n".join(c.text for c in fragments).encode()).hexdigest() != _ROW_SEAL:
            continue
        head, middle, end = fragments
        sample = re.sub(r"(?:[A-Z]{26}|[a-z]{26}|[0-9]{10})\.\s*", "", middle.text).strip()
        text = head.text.rsplit(": ", 1)[1] + sample + end.text
        return head.model_copy(update={"text": text,
                                       "section": "문제 해결 > 인쇄 품질 개선 › 정착 상태가 나쁨"})
    return None


@dataclass(frozen=True)
class FixingPlan:
    chunks: tuple
    path: str

    def repair(self, draft):
        remedies, levers, heading, option, *_ = self.chunks
        lines = draft.splitlines()
        if _OTHER_PLATFORM.search(draft) or not any(f"[{remedies.chunk_id}]" in s and "토너 정착" in s
                                                   and not re.search(r"선택하지|사용하지|지원하지|선택하면 안", s)
                                                   for s in lines):
            return draft
        hardware = [s for s in lines if "레버" in s and "봉투" not in s]
        if any(re.search(r"내려|내립|내리|아래|올리지|올리면 안", s) for s in hardware):
            return draft
        # Keep driver entry instructions, media settings and any separately
        # qualified envelope advice. Never turn an unknown tab into a known one.
        menu_lines = [i for i, line in enumerate(lines) if _MENU.search(line) and f"[{option.chunk_id}]" in line]
        if len(menu_lines) > 1:
            return draft
        if menu_lines:
            index = menu_lines[0]
            line = lines[index]
            match = _MENU.search(line)
            before = line[:match.start()]
            if re.search(r"[>›→]\s*$", before) and not (_TAB.search(before) or _DRIVER_ENTRY.search(before)):
                return draft
            if re.search(r"없습|없다|아니|말고|선택하지|지원하지|들어가지|찾을 수 없", _CITE.sub("", line)):
                return draft
            if not _TAB.search(before):
                lines[index] = before + self.path + line[match.end():]
            if f"[{heading.chunk_id}]" not in lines[index]:
                lines[index] += f" [{heading.chunk_id}]"
        elif not re.search(r"다른 인쇄 옵션|품질향상|고급|기본 탭", draft):
            lines.append(f"Windows 드라이버에서 {self.path}으로 들어갑니다. [{heading.chunk_id}] [{option.chunk_id}]")

        # An envelope-specific return-to-position instruction does not answer
        # the machine check for poor fixing on paper.
        if not any("후면" in s and "녹색" in s and re.search(r"2개|두\s*개", s)
                   and "위로" in s and "멈출 때까지" in s and f"[{levers.chunk_id}]" in s for s in hardware):
            lines.insert(0, f"{levers.text} [{levers.chunk_id}]")
        return "\n".join(lines) if lines != draft.splitlines() else draft


def certify(model, ranked, corpus):
    matches = [c for c in ranked if _eligible(c, model) and c.document_id.startswith("MAN-")
               and c.chunk_type == "table_row" and "인쇄 품질 개선" in (c.section or "")
               and "프린터 드라이버에서 토너 정착 향상 모드를 선택합니다." in c.text]
    if len(matches) != 1:
        return None
    remedies = matches[0]
    sources = [c for c in corpus if _eligible(c, model) and c.document_id == remedies.document_id
               and c.source_url == remedies.source_url and c.version == remedies.version]
    levers = _lever_row(sources, remedies)
    options = [(c, menu) for c in sources if c.chunk_type == "procedure" and "인쇄 설정(Windows)" in (c.section or "")
               and c.section.endswith(" › 고급 탭") for menu in _OPTION.finditer(c.text)]
    if levers is None or len(options) != 1:
        return None
    option, menu = options[0]
    headings = [c for c in sources if c.pdf_page == option.pdf_page - 1 and c.section == option.section
                and c.chunk_type == "procedure" and c.text.startswith("1. ")]
    if len(headings) != 1:
        return None
    tab = option.section.rsplit(" › ", 1)[1]
    heading = headings[0].model_copy(update={"text": tab + "\n" + headings[0].text})
    # Retain the independently cited route to open the driver when retrieved.
    ranked_ids = {c.chunk_id for c in ranked}
    entry = [c for c in sources if c.chunk_id in ranked_ids and "모든 Windows 응용 프로그램" in c.text
             and "일반 탭을 클릭한 다음 인쇄 기본 설정 또는 기본설정" in c.text]
    path = f"[{tab.removesuffix(' 탭')}] > [{menu[1]}] > [{menu[2]}]"
    parent, separator, leaf = remedies.section.rpartition(" › ")
    if separator and leaf and not any(char.isprintable() and not char.isspace() for char in leaf):
        remedies = remedies.model_copy(update={"section": parent})
    return FixingPlan((remedies, levers, heading, option, *entry), path)
