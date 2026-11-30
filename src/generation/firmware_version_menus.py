"""Read each panel's firmware-version option and its matching settings-table entry."""
import re

from src.common.model_codes import recognition
from src.generation.derived_reasoning import _eligible


_MODEL = re.compile(r"(?:HL|MFC|DCP)-[A-Z0-9]+")
_LABEL = r"\[[^\[\]\n]+\]"
_INSPECT = r"제품의 펌웨어 버전을 검사합니다\."
_OPTION = re.compile(rf"(?P<item>{_LABEL})\s+{_INSPECT}")
_ROW = re.compile(rf"^(?P<item>{_LABEL})\s*›\s*(?P<child>{_LABEL}):\s*{_INSPECT}$", re.MULTILINE)
_MENU = re.compile(r"(?:\[[^\[\]\n]+\]\s*>\s*)*\[기기 정보\]")
# A menu lookup can be certified locally. Leave a request for an installed or
# latest version number, updates, or any second task to the normal pipeline.
_TERMS = re.compile(
    r"펌웨어|버전|확인(?:하려면|하는|할|하려고|하려|하려는|하고)?|보려면|보기|"
    r"기기|장치|정보|메뉴|제어판|제품|모델|각각|두|어떤|어느|어떻게|항목|옵션|"
    r"경로|어디(?:에서|서|로)?|선택(?:해야|하는지|하나요|합니까|할까요|하면|해)?|"
    r"들어가(?:야|나요)?|골라야|고르(?:나요|면)|누르(?:면|나요)|"
    r"알려\s*(?:주세요|줘)|하나요|할까요|됩니까|인가요|입니다|예요|"
    r"에서|에는|으로|와|과|및|은|는|에|의|을|를|이|가|로|도|[\s?？.·,/\[\]()]+"
)


def requested(question, models):
    if not (1 <= len(models) <= 2 and re.search(r"펌웨어\s*버전", question)
            and re.search(r"메뉴|제어판|기기\s*정보|장치\s*정보", question)
            and re.search(r"항목|옵션|경로|선택|들어가|골라|고르|누르|어디|(?:어느|어떤)\s*메뉴", question)):
        return False
    scope = recognition(question)
    if not scope.safe_to_apply or scope.targets != tuple(models):
        return False
    rest = _MODEL.sub("", scope.normalized_query or question)
    return not _TERMS.sub("", rest)


def certify(question, models, ranked, corpus):
    if not requested(question, models):
        return None
    lines, sources = [], []
    for model in models:
        steps = [(c, m, path) for c in ranked
                 if _eligible(c, model) and c.document_id.startswith("MAN-") and c.chunk_type == "procedure"
                 and model in _MODEL.findall((c.section or "").partition(" › ")[2])
                 for m in _OPTION.finditer(c.text) for path in _MENU.finditer(c.text)]
        if len(steps) != 1:
            return None
        step, option, menu = steps[0]
        edition = (step.document_id, step.version, step.source_url)
        if not all(edition):
            return None
        sources.append(step)
        if "펌웨어" in option["item"]:
            # This panel names the requested reading directly. Its settings
            # table can offer different types (main, security) afterwards.
            lines.append(f"{model}는 {menu[0]}에서 {option['item']}을 선택합니다. [{step.chunk_id}]")
            continue
        entries = [(c, row) for c in corpus if _eligible(c, model) and c.chunk_type == "table_row"
                   and (c.document_id, c.version, c.source_url) == edition
                   and (c.section or "").endswith("[기기 정보]")
                   for row in _ROW.finditer(c.text) if row["item"] == option["item"]]
        if len(entries) != 1:
            return None
        entry, row = entries[0]
        lines.append(f"{model}는 {menu[0]}에서 {row['item']}을 선택한 뒤 {row['child']}을 확인합니다. "
                     f"[{step.chunk_id}] [{entry.chunk_id}]")
        sources.append(entry)
    return "\n".join(lines), tuple(sources)


def covers_draft(draft, models, sources):
    """Keep an already cited, model-bound menu answer on the normal answer path."""
    mentions = list(_MODEL.finditer(draft))
    if [m[0] for m in mentions] != list(models) or re.search(r"아니|않|없|대신|미지원|업데이트", draft):
        return False
    for i, mention in enumerate(mentions):
        end = mentions[i + 1].start() if i + 1 < len(mentions) else len(draft)
        clause = draft[mention.end():end]
        step = next(c for c in sources if c.chunk_type == "procedure"
                    and mention[0] in _MODEL.findall(c.section.partition(" › ")[2]))
        parent = _OPTION.search(step.text)["item"]
        # Some panels explicitly name the firmware option in the procedure.
        # On panels with just [버전], the child is needed to identify the reading.
        labels = [m for m in re.findall(_LABEL, clause) if "#p" not in m]
        path = re.findall(_LABEL, _MENU.search(step.text)[0]) + [parent]
        if "펌웨어" not in parent:
            entry = next(c for c in sources if c.chunk_type == "table_row" and _eligible(c, mention[0]))
            path.append(next(m["child"] for m in _ROW.finditer(entry.text) if m["item"] == parent))
            if f"[{entry.chunk_id}]" not in clause:
                return False
        if labels != path or f"[{step.chunk_id}]" not in clause:
            return False
    return True
