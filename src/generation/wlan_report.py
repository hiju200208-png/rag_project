"""Pair wireless setup recovery with the report instructions for the named control panel."""
import re

from src.common.model_codes import recognition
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
