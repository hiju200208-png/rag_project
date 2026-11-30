"""Recognize a request for an observed print count when the device records are unavailable."""

import re
import unicodedata

from src.common.model_codes import recognition

_RECORD = r"(?:작업\s*(?:기록|로그|일지)|(?:인쇄|출력)\s*(?:기록|로그|이력)|(?:전후|시작|종료)?\s*카운터(?:\s*(?:값|수치|기록))?)"
_MISSING_RECORDS = re.compile(
    rf"(?:{_RECORD}\s*(?:이나|나|와|과|및|또는|도|,)?\s*)+(?:이|가|은|는|도)?\s*"
    r"(?:남아\s*있지\s*않|남지\s*않|없)(?:았습니다|습니다|아요|어요|다|는데|어서|으니)"
)
_CLOCK = r"(?<!\d)(?:[01]?\d|2[0-3]):[0-5]\d(?!\d)"
_HISTORY = re.compile(rf"어제|그제|오늘|지난|이번|누적|\d+\s*(?:시|월|일)|{_CLOCK}")
_PRINT_COUNT = re.compile(r"(?:출력|인쇄)\s*(?:한|했|됐|된|하였|되었|매수|장수|량|페이지|쪽수)")
_HOW_MANY = re.compile(r"몇\s*(?:장|매|쪽|페이지)|(?:매수|장수|쪽수|페이지\s*수|출력량|인쇄량).{0,12}얼마")
# Match the entire remaining request. A counter reading, a print-job operand, or a
# second question about the manual must go through the normal answering path.
_COUNT_REQUEST = re.compile(
    rf"(?:{_CLOCK}|\d+\s*(?:년|월|일|시|분)|[월화수목금토일]요일|어제|그제|오늘|지난|이번|오전|오후|"
    r"지금까지|누적|사이에?|동안|부터|까지|주|달|우리|저희|사무실|회사|현장|기기|장비|프린터|"
    r"실제로?|정확(?:히|한)|흑백|컬러|칼라|페이지|매수|장수|출력량|인쇄량|"
    r"인쇄|출력|했(?:었)?|하였|되었|됐|한|된|몇|장|매|쪽|수|얼마|인지|였|었|인가요|나요|는지|"
    r"알려|주십시오|주세요|줘|숫자|총|모두|전부|으로|로|에서|에|의|은|는|이|가|을|를|"
    r"[\s.?？!,。~–-])+"
)


def unobserved_count(question: str) -> bool:
    question = unicodedata.normalize("NFKC", question)
    if not (_PRINT_COUNT.search(question) and _HOW_MANY.search(question) and _HISTORY.search(question)):
        return False
    remaining, records = _MISSING_RECORDS.subn(" ", question)
    if not records:
        return False
    scope = recognition(remaining)
    if scope.outside or (scope.targets and not scope.safe_to_apply):
        return False
    remaining = scope.normalized_query
    for model in scope.targets:
        remaining = remaining.replace(model, "")
    return _COUNT_REQUEST.fullmatch(remaining) is not None
