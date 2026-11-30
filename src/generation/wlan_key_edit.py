"""Resolve the wireless guide's text-entry reference for the named control panel."""
import re

from src.common.model_codes import recognition
from src.generation.derived_reasoning import _eligible


_WLAN = r"(?:WLAN|Wi[-‑ ]?Fi|와이파이|무선)"
_ENABLE = re.compile(_WLAN + r".{0,24}(?:활성|켜|켤|키면|On\b)", re.I)
_PASSWORD = re.compile(r"네트워크\s*키|암호|비밀\s*번호|비번")
_TYPO = re.compile(r"오타|잘못|틀린|틀렸|틀리게|오입력")
# Only the enable prompt and in-place correction of a character are covered.
# An additional question must stay on the ordinary generation path.
_WORDS = re.compile(
    r"빠른|설정|가이드|설명서|보고|보며|따라|수동|WLAN|Wi[-‑ ]?Fi|와이파이|무선|네트워크|"
    r"활성화|활성|Enable|On|켜야|켜기|켜는|켜|켤지|키면|묻는|물으면|메시지|문구|화면|"
    r"나오면|나왔|뜨면|떴|표시|무엇|뭐|어떤|어느|걸|골라야|고르|선택|버튼|눌러야|누르|"
    r"키|비밀번호|암호|비번|입력|작성|글자|문자|한\s*자|숫자|잘못|오타|오입력|틀린|"
    r"넣었|넣|쳤|쓴|썼|고치|고쳐|수정|정정|바꾸|바꿔|다시|방법|조작|알려|주세요|"
    r"그리고|각각|어떻게|어떡|있는|있습니다|있어요|되면|되나요|나요|까요|습니까|합니까|"
    r"할지|하는|하면|할|해야|하고|하다|하|때|중|시|에서|에는|으로|로|을|를|이|가|의|"
    r"은|는|에|와|과|도|면|고|요|다|\s|[?？.!(),·/\[\]]", re.I
)
_PROMPT = "[WLAN Enable? (WLAN 활성화?)]"
_OPTION = "[On (설정)]"
_GUIDE_ENABLE = re.compile(re.escape(_PROMPT) + r" 메시지가 LCD에 나타납니다\.\s*\d+\.\s*"
                           r"(?P<button>[ab])?\s*[을를] 눌러 " + re.escape(_OPTION) + r"을 선택합니다\.")
_LINK = re.compile(r"온라인 사용자 설명서의 (?P<title>Brother 제품에서 텍스트 입력)을 참조하십시오\.")
_CONFIRM = re.compile(re.escape(_PROMPT) + r" 메시지가 나타나면 (?P<button>[ab])를 눌러 "
                      + re.escape(_OPTION) + r"을 선택합니다\.")
_EDIT = re.compile(r"잘못 입력한 숫자 또는 문자를 변경하려면 (?P<buttons>확대/축소 또는 복사\s*/\s*스캔 옵션)을 "
                   r"여러 번 눌러 잘못된 문자로 강조 표시를 이동합니다\. "
                   r"그런 다음 (?P<reenter>[ab] 또는 [ab])를 반복적으로 눌러 올바른 문자를 다시 입력합니다\.")


def requested(question, models):
    if (len(models) != 1 or not _ENABLE.search(question) or not _PASSWORD.search(question)
            or not _TYPO.search(question) or not re.search(r"오타|문자|글자|숫자|한\s*자", question)
            or not re.search(r"수정|정정|고[치쳐]|바[꾸꿔]", question)):
        return False
    scope = recognition(question)
    return (scope.safe_to_apply and scope.targets == tuple(models)
            and not _WORDS.sub("", (scope.normalized_query or question).replace(models[0], "", 1)))


def _model_section(chunk, model):
    section, _, owners = (chunk.section or "").partition(" › ")
    if _eligible(chunk, model) and model in {name.strip() for name in owners.split("/")}:
        return section
    return ""


def certify(question, models, ranked, corpus):
    if not requested(question, models):
        return None
    model = models[0]
    guides = [(c, link, enable) for c in ranked if c.document_id.startswith("QSG-")
              and _model_section(c, model).endswith("수동 무선 설정") and "네트워크 키" in c.text
              if (enable := _GUIDE_ENABLE.search(c.text)) and (link := _LINK.search(c.text))]
    # The guide's up-arrow is an image. Bind the button to the same [On] option
    # in the written manual wizard; a button in the WPS or hidden-SSID menu is insufficient.
    wizards = [(c, action) for c in ranked if c.document_id.startswith("MAN-")
               and _model_section(c, model).endswith("제품의 제어판 설정 마법사를 사용하여 제품의 무선 네트워크 구성")
               if (action := _CONFIRM.search(c.text))]
    if len(guides) != 1 or len(wizards) != 1:
        return None
    guide, link, enable = guides[0]
    wizard, action = wizards[0]
    if enable["button"] and enable["button"] != action["button"]:
        return None
    edits = [(c, step) for c in corpus
             if (c.document_id, c.source_url, c.version) == (wizard.document_id, wizard.source_url, wizard.version)
             and _model_section(c, model).rsplit(" > ", 1)[-1] == link["title"]
             if (step := _EDIT.search(c.text))]
    if len(edits) != 1:
        return None
    manual, step = edits[0]
    buttons = re.sub(r"\s*/\s*", "/", step["buttons"])
    body = (f"{_PROMPT} 메시지가 나타나면 {action['button']}를 눌러 {_OPTION}을 선택합니다. "
            f"[{guide.chunk_id}] [{wizard.chunk_id}]\n"
            f"네트워크 키의 문자를 잘못 입력했으면 {buttons}을 여러 번 눌러 잘못된 문자로 강조 표시(커서)를 이동합니다. "
            f"그런 다음 {step['reenter']}를 반복적으로 눌러 올바른 문자를 다시 입력합니다. [{manual.chunk_id}]")
    return body, (guide, wizard, manual)
