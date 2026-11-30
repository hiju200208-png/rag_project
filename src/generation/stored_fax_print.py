"""Keep the per-menu confirmations and monochrome scope of stored fax printing."""
from dataclasses import dataclass
import re

from src.common.model_codes import recognition
from src.generation.derived_reasoning import _eligible


_PC_FAX = re.compile(r"PC\s*[- ]?\s*(?:FAX|팩스)", re.I)
_STORED = "제품의 메모리에 저장된 팩스 인쇄"
_BW = "이 기능은 흑백 팩스에서만 사용할 수 있습니다."
_DELETE = "팩스를 인쇄한 후 제품 메모리에서 삭제됩니다."
_STEPS = re.compile(
    r"(?m)^1\. (설정)을 누릅니다\.\n"
    r"2\. a 또는 b을 눌러 다음을 선택합니다\. "
    r"a\. \[(팩스)\][을를] 선택합니다\. (OK)를 누릅니다\. "
    r"b\. \[(팩스 인쇄)\][을를] 선택합니다\. (OK)를 누릅니다\.\n"
    r"3\. c[을를] 누릅니다\.$"
)
_MENU_START = re.compile(r"(?:\*\*|`)?(?:\[(설정|팩스|팩스 인쇄)\]|팩스 인쇄 메뉴)")
_CONTROL = re.compile(r"\[(설정|팩스|팩스 인쇄)\]|(팩스 인쇄 메뉴)|(OK)|(오른쪽(?:\s*(?:화살표|방향키))?"
                      r"(?:\s*\(▶\))?|▶|\bc\b|c(?=[을를]))", re.I)
_ACTION = re.compile(r"(?:메뉴|버튼|키|방향키|화살표|그[ ]?다음|다음|마지막으로|각각|차례로|"
                     r"선택|확인|누르|누른|누릅|눌러|들어|이동|하세요|세요|니다|합니다|십시오|한|해|하|"
                     r"여|서|에서|에|을|를|로|으로|고|뒤|후|\s|[\[\](),.>›→:`*])+")
_NEGATIVE = re.compile(r"아니|아닌|없습|없다|말고|취소|중지|않|왼쪽|반대|지원하지|대신|컬러|모든\s*팩스")
_GENERIC_DELETE = re.compile(
    r"(?:(?<=\. )|^)(?:인쇄한 팩스는|인쇄 후 (?:해당|그) 팩스는) 제품 메모리에서 삭제됩니다\."
)


def requested(question, models):
    if not question or len(models) != 1 or ("팩스" not in question and not _PC_FAX.search(question)):
        return False
    scope = recognition(question)
    if not scope.safe_to_apply or scope.targets != tuple(models):
        return False
    # The grouped evidence covers PC-FAX memory diagnosis, stored print and
    # PC-off reception. Leave other troubleshooting and destructive actions alone.
    if re.search(r"강제\s*삭제|초기화|재전송|동보|백업\s*복원|취소|네트워크\s*포트|비밀번호|"
                 r"인쇄하지|인쇄\s*말고|컬러|모든\s*팩스", question):
        return False
    if _PC_FAX.search(question) and re.search(r"RESULT\s*:\s*NG", question, re.I):
        return bool(re.search(r"제어판|인쇄\s*(?:절차|경로|방법|메뉴)", question)
                    and re.search(r"메모리|저장|팩스\s*수신", question))
    return bool(re.search(r"(?:메모리|저장된|저장한).{0,18}팩스", question)
                and re.search(r"인쇄.{0,12}(?:절차|방법|메뉴|조작|버튼|하려|어떻게)|어떻게.{0,12}인쇄", question)
                and not re.search(r"송신|전송|수신\s*설정|백업|오류|고장|복사|스캔|연결|네트워크|"
                                  r"wi-?fi|이메일|추가로|이외|말고", question, re.I))


def _complete_route(line, steps):
    """Expand an ordered subset of the documented controls, preserving all other sentences."""
    first = _MENU_START.search(line)
    if not first or _NEGATIVE.search(line) or re.search(r"\]|[>›→]\s*$|설정\s*버튼", line[:first.start()]):
        return line
    tail = line[first.start():]
    # Consecutive sentences can split menu selection from its final button.
    # Stop before any non-control prose or an inline source citation.
    end = 0
    controls = []
    for clause in re.finditer(r"[^.\n]+(?:\.|$)", tail):
        plain = clause[0].split("[MAN-", 1)[0].rstrip()
        if any(label not in {"설정","팩스","팩스 인쇄","OK","▶","c"} for label in re.findall(r"\[([^\]]+)\]", plain)):
            return line
        found = list(_CONTROL.finditer(plain))
        if not found or not _ACTION.fullmatch(_CONTROL.sub("", plain)):
            if re.search(r"\[[^\]]+\]|버튼|누르|누른|누릅|눌러", plain):
                return line
            break
        for item in found:
            controls.append(item[1] or ("팩스 인쇄" if item[2] else "OK" if item[3] else "▶"))
        end = clause.start()+len(plain)
    if "팩스 인쇄" not in controls or not re.search(r"선택|누르|누른|누릅|눌러|이동",tail[:end]):
        return line
    full = ["설정", "팩스", "OK", "팩스 인쇄", "OK", "▶"]
    remaining = iter(full)
    if (controls == full or not all(control in remaining for control in controls)
            or any(value == "OK" and (i == 0 or controls[i-1] not in ("팩스", "팩스 인쇄"))
                   for i, value in enumerate(controls))):
        return line
    return line[:first.start()] + steps + tail[end:]


@dataclass(frozen=True)
class StoredFaxPrint:
    chunks: tuple
    steps: str

    def repair(self, draft):
        ref = f"[{self.chunks[0].chunk_id}]"
        result = []
        for line in draft.splitlines(keepends=True):
            # Only expand an affirmative, source-cited compressed route. Leave
            # other claims, including the independently cited diagnosis, intact.
            if ref in line and not _NEGATIVE.search(line) and not any(
                    cid != ref for cid in re.findall(r"\[(?:MAN|BRO|QSG)-[^\]]+\]", line)):
                line = _complete_route(line, self.steps)
                line = _GENERIC_DELETE.sub("이 기능은 흑백 팩스에만 적용되며, 인쇄한 팩스는 제품 메모리에서 삭제됩니다.", line)
            result.append(line)
        return "".join(result)


def certify(model, ranked, corpus, *, question=None):
    rows = [c for c in ranked if _eligible(c, model) and c.document_id.startswith("MAN-")]
    procedures = [c for c in rows if c.chunk_type == "procedure" and (c.section or "").endswith("> " + _STORED)
                  and any(line == "• " + _BW for line in c.text.splitlines()) and _DELETE in c.text]
    if len(procedures) != 1:
        return None
    stored = procedures[0]
    steps = _STEPS.findall(stored.text)
    if len(steps) != 1:
        return None
    same = [c for c in rows if (c.document_id, c.source_url, c.version) ==
            (stored.document_id, stored.source_url, stored.version)]
    diagnosis = [c for c in same if c.chunk_type == "table_row" and (c.section or "").endswith(" › 팩스 송신")
                 and re.search(r"PC-\s*FAX 메시지를 송신하고 송신 확인 리포트에 RESULT:NG가 표시되면 "
                               r"제품의 메모리가 부족한 것일 수 있습니다\.", c.text)
                 and _STORED in c.text]
    receiver = [c for c in same if c.chunk_type == "procedure" and "PC-FAX 수신 기능" in (c.section or "")
                and "컴퓨터를 꺼도 제품은 팩스를 수신하고 메모리에 저장합니다." in c.text]
    companion = ()
    if question is None or re.search(r"RESULT\s*:\s*NG", question, re.I):
        if len(diagnosis) != 1 or len(receiver) != 1:
            return None
        companion = (diagnosis[0], receiver[0])
    elif not requested(question, [model]):
        return None
    setting, fax, confirm_fax, menu, confirm_print = steps[0]
    # In the source's BSymbolFont, the extracted a/b/c render as ▲/▼/▶.
    instruction = (f"[{setting}]을 누릅니다. 위·아래 화살표(▲/▼)로 [{fax}]를 선택해 {confirm_fax}를 누르고, "
                   f"[{menu}]를 선택해 {confirm_print}를 누른 뒤 오른쪽 화살표(▶)를 누릅니다.")
    return StoredFaxPrint((stored, *companion), instruction)
