"""Join the eco preset's timer values to the backlight menu for the same device."""
import re

from src.common.model_codes import recognition
from src.generation.derived_reasoning import _eligible


_ECO_ROW = r"^\[환경보호\]\s*›\s*\[에코 모드\]\s*-:\s*"
_SIMULTANEOUS = re.compile(_ECO_ROW + r"다음 제품 설정을 동시에 켭니다\.$", re.MULTILINE)
_TIMERS = re.compile(_ECO_ROW + r"\[(절전 시간|조명타이머):\s*(\d+)\s*(분|초)\]$", re.MULTILINE)
_DURATION = r"\[\d+\s*(?:초|분)\]"
_CHOICES = re.compile(
    r"(?m)^\d+\.\s+(?P<menu>(?:\[[^\]\n]+\]\s*>\s*)+\[조명타이머\])를 누릅니다\.\s*"
    r"\d+\.\s+(?P<values>" + _DURATION + r"(?:\s*(?:,|또는)\s*" + _DURATION + r")+)"
    r"\s+옵션을 누릅니다\.$"
)


def requested(question, models):
    if len(models) != 1 or not re.search(r"에코\s*모드", question):
        return False
    scope = recognition(question)
    timer = r"(?:조명\s*타이머|백라이트(?:\s*(?:점등|유지))?\s*시간)"
    clauses = re.split(r"[.!?;]+|(?:그리고|아울러|추가로|또한)\s+", question)
    if any(not re.search(r"에코\s*모드|절전\s*(?:시간|타이머)|" + timer, part)
           for part in clauses if part.strip()):
        return False
    return bool(scope.safe_to_apply and scope.targets == tuple(models)
                and re.search(r"절전\s*(?:시간|타이머)", question)
                and re.search(timer, question)
                and re.search(r"켜|켰|켠|키면|활성|사용하면|설정하면", question)
                and re.search(timer + r"[^.!?\n]{0,50}(?:선택|고를|고르|옵션|선택지)", question)
                and not re.search(r"해제|비활성|끄면|토너|속도|양면|밝기|저소음|소모|전력|전기|"
                                  r"자동\s*(?:종료|전원)|초기화|팩스|스캔|몇\s*번|암호|언어|용지함", question))


def certify(question, models, ranked, corpus):
    if not requested(question, models):
        return None
    model = models[0]
    tables = [c for c in ranked if _eligible(c, model) and c.document_id.startswith("MAN-")
              and c.chunk_type == "table_row" and _SIMULTANEOUS.search(c.text)]
    if len(tables) != 1:
        return None
    table = tables[0]
    timers = _TIMERS.findall(table.text)
    if len(timers) != 2 or {label for label, _, _ in timers} != {"절전 시간", "조명타이머"}:
        return None
    values = {label: number + unit for label, number, unit in timers}
    options = [(c, m) for c in corpus if c.chunk_type == "procedure" and _eligible(c, model)
               and (c.document_id, c.version, c.source_url) == (table.document_id, table.version, table.source_url)
               and (c.section or "").endswith("LCD 백라이트 On 유지 시간 변경")
               for m in _CHOICES.finditer(c.text)]
    if len(options) != 1:
        return None
    procedure, match = options[0]
    choices = [re.sub(r"\s+", "", opt[1:-1]) for opt in re.findall(_DURATION, match["values"])]
    if len(set(choices)) != len(choices) or values["조명타이머"] not in choices:
        return None
    body = (f"에코 모드를 켜면 절전 시간은 {values['절전 시간']}, LCD 조명 타이머는 "
            f"{values['조명타이머']}로 함께 설정됩니다. [{table.chunk_id}]\n"
            f"조명 타이머만 변경하려면 {match['menu']}를 누르고 "
            f"{', '.join(choices)} 중에서 선택합니다. [{procedure.chunk_id}]")
    return body, [table, procedure]
