"""Compare driver and copier N-up limits using their distinct menu options."""
import re

from src.common.model_codes import recognition
from src.generation.derived_reasoning import _eligible


_MODEL = re.compile(r"(?:MFC|DCP|HL)-[A-Z0-9]+")
_LAYOUT = r"N\s*in\s*1"
_TERMS = re.compile(
    rf"(?:\s|[?？.,·()]|{_LAYOUT}|Windows|윈도우|컴퓨터|PC|프린터|드라이버|"
    r"멀티\s*페이지|다중\s*페이지|레이아웃|인쇄|출력|복사|모아|모아서|모으기|"
    r"강의|자료|원고|문서|여러|제품|기기|종이|용지|기능|설정|옵션|"
    r"각각|한|장|몇|페이지|쪽|까지|최대|상한|비교|넣을|있고|있나요|수|"
    r"하려|합니다|알려\s*주세요|인가요|입니까|얼마|되나요|"
    r"으로|에서|로|의|에|을|를|은|는|이|가|와|과|및|할)+", re.I
)
_ITEM = r"[1-9]\d*\s*in\s*1"
_DRIVER = re.compile(
    rf"멀티페이지 드롭다운 목록을 클릭한 다음 (?P<options>{_ITEM}(?:(?:,\s*| 또는 ){_ITEM})+)"
    r" 옵션을 선택합니다\.", re.I
)
_COUNTS = {"두": 2, "세": 3, "네": 4, "다섯": 5, "여섯": 6, "여덟": 8}
_NUMBER = r"(?:\d+|" + "|".join(_COUNTS) + ")"
_SUMMARY = re.compile(
    rf"N\s*in\s*1 복사 기능을 사용하면 ({_NUMBER}) 페이지나 ({_NUMBER}) 페이지를 하나의 페이지에 복사"
)
_PANEL = re.compile(r"\[(\d+)\s*in\s*1\s*\((?:P|L|세로|가로)\)\]", re.I)


def requested(question, models):
    if (len(models) != 1 or not re.search("Windows|윈도우", question, re.I)
            or "드라이버" not in question or "복사" not in question or "최대" not in question
            or not re.search(r"멀티\s*페이지|다중\s*페이지", question)
            or not re.search(rf"레이아웃|{_LAYOUT}", question, re.I)):
        return False
    scope = recognition(question)
    remaining = (scope.normalized_query or question).replace(models[0], "", 1)
    return scope.safe_to_apply and scope.targets == tuple(models) and bool(_TERMS.fullmatch(remaining))


def certify(question, models, ranked, corpus):
    if not requested(question, models):
        return None
    model = models[0]
    candidates = [c for c in ranked if c.document_id.startswith("MAN-") and _eligible(c, model)]
    drivers = [(c, m) for c in candidates if "Windows" in (c.section or "") and "N in 1" in c.section
               for m in _DRIVER.finditer(c.text)]
    summaries = [(c, m) for c in candidates if (c.section or "").startswith("복사 >")
                 and " › " not in c.section for m in _SUMMARY.finditer(c.text)]
    if len(drivers) != 1 or len(summaries) != 1:
        return None
    driver, options = drivers[0]
    intro, overview = summaries[0]
    edition = (intro.document_id, intro.version, intro.source_url)
    if not all(edition) or (driver.document_id, driver.version, driver.source_url) != edition:
        return None
    driver_max = max(int(n) for n in re.findall(r"(\d+)\s*in\s*1", options["options"], re.I))
    copy_count = max(overview.groups(), key=lambda n: int(_COUNTS.get(n, n)))
    copy_max = int(_COUNTS.get(copy_count, copy_count))
    panels = []
    for c in corpus:
        if (c.document_id, c.version, c.source_url) != edition or not _eligible(c, model):
            continue
        heading, _, owners = (c.section or "").partition(" › ")
        if heading == intro.section and model in _MODEL.findall(owners):
            options = list(_PANEL.finditer(c.text))
            if any(int(m[1]) > copy_max for m in options):
                return None
            largest = [m[0].strip("[]") for m in options if int(m[1]) == copy_max]
            if largest:
                panels.append((c, largest[0]))
    if len(panels) != 1:
        return None
    panel, option = panels[0]
    body = (f"Windows 프린터 드라이버의 멀티페이지 인쇄는 한 장에 최대 {driver_max}페이지"
            f"({driver_max} in 1)를 인쇄합니다. [{driver.chunk_id}]\n"
            f"제품의 N in 1 복사는 한 장에 최대 {copy_count} 페이지를 복사할 수 있습니다. [{intro.chunk_id}]\n"
            f"조작부의 {option} 복사 레이아웃 옵션이 이 매수에 해당합니다. [{panel.chunk_id}]")
    return body, (driver, intro, panel)
