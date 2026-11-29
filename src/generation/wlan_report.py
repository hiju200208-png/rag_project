"""Pair wireless setup recovery with the report instructions for the named control panel."""
import re

from src.common.config import ROOT, metadata
from src.common.model_codes import recognition
from src.data.verify_sources import sha256
from src.generation.derived_reasoning import _eligible


def requested(question, models):
    if (len(models) != 1 or "무선" not in question or "설정" not in question
            or not re.search(r"설정.{0,10}실패", question) or not re.search(r"다시\s*시도|재시도", question)
            or not re.search(r"WLAN\s*보고서", question, re.IGNORECASE) or not re.search(r"메뉴|경로", question)
            or not re.search(r"(?:인쇄|출력)(?:가|이|되지|하지)?\s*(?:않|안)|미출력", question)):
        return False
    if re.search(r"Wi[-‑ ]?Fi Direct|TS-\d|오류\s*코드.{0,9}(?:의미|뜻)|비밀번호|암호|주파수|"
                 r"주소|유선|해상도|보증|비용", question, re.IGNORECASE):
        return False
    # The two-source answer covers failed setup and the report procedure only.
    clauses = re.split(r"[.?!。？！]+|(?:추가로|그리고|또한)\s+", question)
    if any(c.strip() and not re.search(r"설정|보고서|메뉴|인쇄|출력|재시도|다시\s*시도", c) for c in clauses):
        return False
    scope = recognition(question)
    return scope.safe_to_apply and scope.targets == tuple(models)


_RESTART = re.compile(r"설정에 실패한 경우 (Brother 제품과 무선 액세스 포인트 또는 라우터)를 "
                      r"재시작하고 [^.\n]*반복합니다\.")
_PANEL = re.compile(r"1\. 메뉴[을를] 누릅니다\.\s*"
                    r"2\. a 또는 b를 눌러 \[보고서 인쇄\] 옵션을 표시한 다음 OK를 누릅니다\.\s*"
                    r"3\. a 또는 b를 눌러 \[WLAN 보고서\] 옵션을 선택한 다음 OK를 누릅니다\.\s*"
                    r"4\. 시작을 누릅니다\.\s*제품에서 WLAN 보고서를 인쇄합니다\.")


def certify(question, models, ranked, corpus):
    if not requested(question, models):
        return None
    model = models[0]
    eligible = [c for c in ranked if _eligible(c, model)]
    guides = [(c, m) for c in eligible if c.document_id.startswith("QSG-") and c.chunk_type == "text"
              and "수동 무선 설정" in (c.section or "") if (m := _RESTART.search(c.text))]
    panels = [c for c in eligible if c.document_id.startswith("MAN-") and c.chunk_type == "procedure"
              and " > WLAN 보고서 인쇄 › " in (c.section or "") and model in c.section.split(" › ")[-1].split("/")
              and _PANEL.fullmatch(c.text.strip())]
    if len(guides) != 1 or len(panels) != 1:
        return None
    guide, restart = guides[0]
    panel = panels[0]
    parent = panel.section.split(" › ")[0] + " › "
    # Verify the extent of the applicable procedure. A note printed under a
    # neighboring panel's heading must not be folded into this model's steps.
    procedures = [c for c in corpus if c.chunk_type == "procedure"
                  and (c.document_id, c.version, c.source_url) == (panel.document_id, panel.version, panel.source_url)
                  and (c.section or "").startswith(parent)]
    own = [c for c in procedures if model in c.section.split(" › ")[-1].split("/") or model in c.applicable_models]
    if len(own) != 1 or own[0] != panel:
        return None
    other_panel_has_note = any(c.pdf_page == panel.pdf_page and c.section != panel.section
                               and "WLAN 보고서가 인쇄되지 않으면" in c.text for c in procedures)
    if not other_panel_has_note:
        return None
    body = (f"무선 설정에 실패하면 {restart[1]}를 재시작한 뒤 무선 설정을 다시 시도합니다. [{guide.chunk_id}]\n"
            f"{model}에서는 메뉴를 누르고 a 또는 b로 [보고서 인쇄]를 선택해 OK, [WLAN 보고서]를 선택해 OK를 누릅니다. "
            f"시작을 눌러 보고서를 인쇄합니다. [{panel.chunk_id}]\n"
            f"보고서가 인쇄되지 않을 때의 추가 조치는 이 설명서의 {model}용 WLAN 보고서 인쇄 절차에 "
            f"기재되어 있지 않습니다. [{panel.chunk_id}]")
    return body, (guide, panel)


# Limit the recovery to the two panel operations and an optional unobserved error code.
_TOUCH_WORDS = re.compile(
    r"터치스크린|터치\s*화면|모델|설치|중|무선|연결|실패|했습니|했|됐|했을|경우|빠른|설정|가이드|"
    r"사용자|설명서|수동|으로|네트워크|찾을|찾기|찾는|누르는|눌러|선택|항목|메뉴|버튼|조작|"
    r"WLAN|보고서|인쇄|출력|뽑는|경로|절차|방법|확인할|확인|오류|에러|코드|화면|"
    r"보여드리지|보여주지|보여|제공|제시|첨부|보지|제시하지|보내지|하지|않았는데|않았|않은|"
    r"않고|없는데|없는|없이|없|제|저|내|우리|이|기기|기계|장치|장비|제품|실제|어떤|어느|"
    r"찍혔는지|찍힌|표시된|표시됐는지|알\s*수|있나요|있을까요|알려|주세요|주십시오|"
    r"어떻게|무엇|뭐|인가요|하나요|합니까|해야|하|한|할|합니|같이|함께|그리고|각각|"
    r"거나|이나|에서|에도|에는|은|는|가|에|의|를|을|와|과|도|만|때|로|요|다|나|[\s.?,·/]+",
    re.IGNORECASE,
)
_NO_READING = re.compile(r"(?:화면|보고서|코드).{0,24}(?:없|(?:보여드리|보여주|보내|제시하|첨부하|제공하|보)지\s*않)")
_FIND_NETWORK = re.compile(r"\s*>?\s*(\[Wi-Fi 네트워크 찾기\])를 누릅니다\. 터치스크린 지침을 따르십시오\.")
_TOUCH_REPORT = re.compile(
    r"1\. (\[설정\] > \[모든 설정\] > \[보고서 인쇄\] > \[WLAN 보고서\])를 누릅니다\.\s*"
    r"2\. (\[예\])[을를] 누릅니다\. 제품에서 WLAN 보고서를 인쇄합니다\."
)

# The control before '>' is a picture omitted from PDF text extraction.
# Page 2 of this reviewed edition depicts the Wi-Fi status icon at that position.
_STATUS_ICON_PAGE = ("46ae3f930e39901434c11ebaf7dd18d31102f2bff567b783cf2aa074eb1ee43b", 2)


def touchscreen_setup(question, models, ranked):
    """Bind the QSG entry, device menu and error-code instruction to the same model."""
    if (len(models) != 1 or not re.search(r"터치스크린|터치\s*화면", question)
            or "수동" not in question or not re.search(r"네트워크.{0,8}찾", question)
            or not re.search(r"WLAN\s*보고서", question, re.IGNORECASE)
            or not re.search(r"(?:인쇄|출력).{0,8}(?:경로|메뉴|절차|방법)", question)):
        return None
    scope = recognition(question)
    if not scope.safe_to_apply or scope.targets != tuple(models):
        return None
    model = models[0]
    if _TOUCH_WORDS.sub("", scope.normalized_query.replace(model, "")):
        return None
    unknown = bool(_NO_READING.search(question))
    if re.search(r"(?:어떤|찍힌|찍혔|표시된|표시됐)", question) and "코드" in question and not unknown:
        return None

    docs = {d["document_id"]: d for d in metadata()["documents"] if model in d["target_models"]}
    guides, panels, diagnostics = [], [], []
    for chunk in ranked:
        doc = docs.get(chunk.document_id)
        if (not doc or not _eligible(chunk, model)
                or (chunk.version, chunk.source_url) != (doc["version"], doc["source_url"])):
            continue
        section = chunk.section or ""
        if (doc.get("kind") == "qsg" and chunk.chunk_type == "text" and "수동 무선 설정" in section
                and section.endswith(" › 터치스크린 모델의 경우") and (m := _FIND_NETWORK.fullmatch(chunk.text))):
            guides.append((chunk, m[1]))
        if not chunk.document_id.startswith("MAN-"):
            continue
        if (chunk.chunk_type == "procedure" and " > WLAN 보고서 인쇄 › " in section
                and model in section.rsplit(" › ", 1)[-1].split("/") and (m := _TOUCH_REPORT.match(chunk.text))):
            panels.append((chunk, m[1], m[2]))
        if (chunk.chunk_type == "text" and section.endswith(" > WLAN 보고서 인쇄")
                and "무선 연결이 실패하면 인쇄된 보고서에서 오류 코드를 확인하십시오." in chunk.text):
            diagnostics.append(chunk)
    if len(guides) != 1 or len(panels) != 1 or len(diagnostics) != 1:
        return None
    guide, menu = guides[0]
    panel, path, confirmation = panels[0]
    code = diagnostics[0]
    if ((panel.document_id, panel.pdf_page, panel.section.rsplit(" › ", 1)[0])
            != (code.document_id, code.pdf_page, code.section)):
        return None
    doc = docs[guide.document_id]
    pdf = ROOT / doc["local_file"]
    if (doc["sha256"], guide.pdf_page) == _STATUS_ICON_PAGE:
        try:
            if sha256(pdf) == doc["sha256"]:
                menu = "Wi-Fi 상태 아이콘 > " + menu
        except OSError:
            pass  # Slim deployments still have the button label in the indexed text.
    body = (f"수동 무선 설정에서 터치스크린의 {menu}를 누르고 화면 지침을 따릅니다. [{guide.chunk_id}]\n"
            f"WLAN 보고서를 인쇄하려면 {path}를 누른 뒤 {confirmation}를 누릅니다. [{panel.chunk_id}]\n"
            "무선 연결에 실패한 경우 인쇄된 WLAN 보고서에서 오류 코드를 확인합니다.")
    if unknown:
        body += " 화면이나 실제 보고서를 확인하지 않고는 이 기기의 오류 코드를 특정할 수 없습니다."
    return f"{body} [{code.chunk_id}]", (guide, panel, code), unknown
