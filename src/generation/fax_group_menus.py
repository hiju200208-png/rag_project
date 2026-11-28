"""Resolve the address-entry and send menus for a group of unsaved fax recipients."""
from dataclasses import dataclass
import re

from src.common.model_codes import recognition
from src.generation.derived_reasoning import _eligible


_CITE = re.compile(r"\[(?:MAN|BRO|QSG)-[^\[\]]+#p\d+#\d+\]")
_END_CITES = re.compile(rf"\s*(?:{_CITE.pattern}\s*)+$")
_PREFIX = re.compile(r"(?:\s*-\s*)?(?:\*{0,2}\d+단계:\*{0,2}\s*)?")
_GROUP_CLAUSE = re.compile(r"(그룹으로\s*팩스를\s*동보\s*전송할\s*수)(?:는)?\s*있지만,\s*")
_EVIDENCE = r"(?:(?:제공된\s*)?(?:근거|설명서|자료)(?:에는|에서|에|로는)\s*)?"
_MISSING = r"(?:나와\s*있지\s*않습니다|확인되지\s*않습니다|확인할\s*수\s*없습니다|없습니다)\.?"
_ENTRY_MISSING = re.compile(_EVIDENCE + r"(?:개별\s*)?(?:주소록\s*)?번호\s*(?:저장|등록)(?:의)?\s*"
                            r"(?:메뉴\s*)?(?:순서|경로|메뉴)(?:는|가|을|를)?\s*" + _EVIDENCE + _MISSING)
_SEND_MISSING = re.compile(_EVIDENCE + r"(?:팩스\s*화면(?:의|에서)?\s*)?\[옵션\]에서\s*"
                           r"(?:고르는|선택할|선택하는)\s*메뉴(?:명)?(?:은|는|을|를)?\s*" + _EVIDENCE + _MISSING)
_DATA = re.compile(r"([a-g])\. (.*?)(?= [a-g]\. |\n|$)")
_PRESS = r"\[([^\[\]]+)\][을를] 누릅니다\."
_UNRELATED = re.compile(r"최대|한도|용량|몇\s*(?:개|명)|삭제|수정|변경|취소|실패|오류|요금|비용|"
                        r"인터넷|전자\s*메일|이메일|수신\s*모드|속도|보안|암호|잠금|예약|추가로|날짜|시간|"
                        r"오프라인|해외|다이얼\s*제한|예외|복원|백업|가져오|내보내|저장\s*공간")


def requested(question, models):
    if (len(models) != 1 or not question or "그룹" not in question or "팩스" not in question
            or "옵션" not in question or _UNRELATED.search(question)):
        return False
    scope = recognition(question)
    return bool(scope.safe_to_apply and scope.targets == tuple(models)
                and re.search(r"동보\s*전송|브로드캐스팅", question)
                and re.search(r"번호.{0,35}(?:미등록|등록.{0,9}않|저장.{0,9}않|저장.{0,9}없)", question)
                and re.search(r"옵션\]?\s*에서\s*(?:고르는|누를|선택할|선택하는)\s*(?:메뉴|항목)(?:명)?"
                              r"(?:도|를|을|는|은)?\s*(?:알려\s*주(?:세요|십시오)|설명해\s*주세요|무엇인가요)"
                              r"[\s.?!]*$", question))


def _address_route(text):
    """Read the numbered contact procedure, including the final OK and repeat instruction."""
    first = re.match(r"1\. \[\((팩스)\)\] > \[(주소록)\][을를] 누릅니다\.\n", text)
    # Substeps e/f/g wrap around optional notes in the extracted PDF text.
    steps = _DATA.findall(text)
    if not first or [letter for letter, _ in steps] != list("abcdefg"):
        return None
    values = [s for _, s in steps]
    buttons = [re.fullmatch(_PRESS, values[i]) for i in (0, 1, 2, 4)]
    if any(b is None for b in buttons):
        return None
    edit, new, name, address = (b[1] for b in buttons)
    if ([edit, new, name, address] != ["편집", "새 주소 추가", "이름", "주소"]
            or not re.fullmatch(r"LCD를 사용하여 이름(?:\(최대 \d+자\))?을 입력한 다음 \[OK\]를 누릅니다\.", values[3])
            or not re.fullmatch(r"LCD를 사용하여 번호(?:\(최대 \d+자\))?를 입력한 다음 \[OK\]를 누릅니다\.", values[5])
            or not re.fullmatch(r"\[OK\][을를] 누릅니다\. 다른 주소록 번호를 저장하려면 다음 단계를 반복합니다\.", values[6])):
        return None
    path = " > ".join(f"[{label}]" for label in (*first.groups(), edit, new))
    return (f"{path}에서 [{name}]을 선택해 이름을 입력하고 [OK]를 누릅니다. "
            f"[{address}]에서 번호를 입력하고 [OK]를 누른 뒤 다시 [OK]로 저장합니다. "
            "다른 번호에도 같은 과정을 반복합니다.")


@dataclass(frozen=True)
class MenuPlan:
    chunks: tuple
    address: str
    broadcast: str

    def repair(self, draft):
        """Replace only explicit menu refusals; keep independently supported group instructions."""
        lines = draft.splitlines(keepends=True)
        for i, line in enumerate(lines):
            # Match the entire final clause so an unknown condition cannot be erased.
            prefix = _PREFIX.match(line)[0]
            plain = _END_CITES.sub("", line[len(prefix):]).strip()
            lead, dot, tail = plain.rpartition(". ")
            prefix += lead + dot
            group = _GROUP_CLAUSE.match(tail)
            if group:
                tail = tail[group.end():]
            if _SEND_MISSING.fullmatch(tail):
                if group:
                    prefix += f"{group[1]} 있습니다. [{self.chunks[0].chunk_id}] "
                replacement = self.broadcast
            elif not group and _ENTRY_MISSING.fullmatch(tail):
                replacement = self.address
            else:
                continue
            lines[i] = prefix + replacement + line[len(line.rstrip("\r\n")):]
        return "".join(lines)


def certify(model, ranked, corpus):
    anchors = [c for c in ranked if _eligible(c, model) and c.document_id.startswith("MAN-")
               and c.chunk_type == "text" and (c.section or "").endswith("동보 전송 그룹 설정")
               and "먼저 주소록에 각 팩스 번호를 저장해야 합니다." in c.text
               and "동시에 보내려면 동보 전송 그룹을 만듭니다." in c.text]
    if len(anchors) != 1:
        return None
    anchor = anchors[0]
    def same_manual(c):
        return (_eligible(c, model) and c.document_id == anchor.document_id
                and c.source_url == anchor.source_url and c.version == anchor.version)
    group = [c for c in ranked if same_manual(c) and c.chunk_type == "procedure"
             and (c.section or "").startswith(anchor.section + " › ")
             and model in c.section.split(" › ")[-1].split("/") and "[그룹 설정]" in c.text and "[추가/삭제]" in c.text]
    addresses = [c for c in corpus if same_manual(c) and c.chunk_type == "procedure"
                 and (c.section or "").endswith("> 주소록 번호 저장")]
    send = [c for c in ranked if same_manual(c) and c.chunk_type == "procedure" and "(동보 전송) › " in (c.section or "")
            and model in c.section.split(" › ")[-1].split("/")]
    if len(group) != 1 or len(addresses) != 1 or len(send) != 1:
        return None
    entry, sender = addresses[0], send[0]
    route = _address_route(entry.text)
    menus = re.findall(r"(?m)^\d+\. (\[옵션\] > \[브로드캐스팅\])[을를] 누릅니다\.$", sender.text)
    if not route or len(menus) != 1:
        return None
    return MenuPlan((anchor, group[0], entry, sender), f"{route} [{entry.chunk_id}]",
                    f"팩스 화면에서 {menus[0]}을 선택합니다. [{sender.chunk_id}]")
