"""Resolve panel questions from the applicable model's procedure or linked table row."""
import re

from src.common.model_codes import recognition
from src.generation.derived_reasoning import _eligible
from src.retrieval import scoped_evidence


def _intent(question):
    if re.search(r"가격|비용|암호|비밀번호|보증|몇\s*(?:초|분|장|매)|메시지\s*(?:작성|내용)", question):
        return None
    if ("팩스" in question and "표지" in question and re.search(r"먼저|미리|사전|선행", question)
            and "설정" in question and re.search(r"터치\s*스크린|터치\s*패널", question)
            and re.search(r"경로|메뉴", question)):
        kind, topics = "cover", r"표지|기능.{0,24}작동|터치\s*(?:스크린|패널)|메뉴\s*경로"
    elif (re.search(r"수동\s*(?:수신\s*)?모드", question) and "외선" in question
          and re.search(r"(?:송)?수화기(?:를)?\s*(?:드는\s*(?:것\s*)?대신|들지\s*않고)", question)
          and re.search(r"어떤\s*(?:버튼|키)|무엇을\s*누르", question)):
        if re.search(r"자동\s*(?:수신|응답)|팩스\s*(?:전용|/전화)|수동\s*(?:수신\s*)?모드(?:가|를)?\s*(?:아니|해제)", question):
            return None
        kind, topics = "handset", r"수동\s*(?:수신\s*)?모드|수화기|어떤\s*(?:버튼|키)"
    elif (re.search(r"드럼(?:\s*(?:유니트|유닛))?(?:을|를|은|는)?\s*(?:새\s*것(?:으?로)?\s*)?교체(?:했|한|하였|하고|해도)", question)
          and re.search(r"\[드럼\s*교체\]", question) and re.search(r"원인|이유", question)
          and re.search(r"(?:처음|먼저|첫).{0,20}(?:버튼|키)", question)):
        if re.search(r"아직|교체\s*(?:하기\s*)?전|(?:교체|바꾸)\s*(?:하지|지)\s*(?:않|못)|"
                     r"(?:안|못)\s*(?:교체|바꿨)|교체한\s*줄|교체했는지|토너[^.?!]{0,16}만\s*(?:교체|바꿨)", question):
            return None
        kind, topics = "drum", r"드럼|오류\s*메시지|원인|그\s*조치|제어판.{0,25}(?:버튼|키)"
    else:
        return None
    clauses = re.split(r"[.?!。？！]+|(?:그리고|아울러|추가로|또한?)\s+", question)
    return kind if all(re.search(topics, c) for c in clauses if c.strip()) else None


def requested(question, models):
    if len(models) != 1 or not _intent(question):
        return False
    scope = recognition(question)
    return scope.safe_to_apply and scope.targets == tuple(models)


def _only(rows):
    rows = list(rows)
    return rows[0] if len(rows) == 1 else None


def _edition(row):
    return row.document_id, row.version, row.source_url


def _panel_for(row, model):
    return model in (row.section or "").rsplit(" › ", 1)[-1].split("/")


def _cover_path(model, ranked, corpus):
    prerequisite = _only(c for c in ranked if c.chunk_type == "text"
                         and (c.section or "").endswith("> 팩스에 표지 추가")
                         and "기지국 ID를 설정하지 않으면 이 기능은 작동되지 않습니다." in c.text)
    if not prerequisite:
        return None
    step = _only(c for c in corpus if _edition(c) == _edition(prerequisite) and _eligible(c, model)
                 and c.chunk_type == "procedure" and "> 기지국 ID 설정 › " in (c.section or "")
                 and _panel_for(c, model))
    if not step:
        return None
    menu = re.match(r"1\. (\[[^\[\]\n]+\](?: > \[[^\[\]\n]+\])+)[을를] 누릅니다\.(?:\n|$)", step.text)
    if not menu or "[스테이션 ID]" not in menu[1]:
        return None
    text = (f"팩스 표지 기능을 사용하려면 먼저 기지국 ID를 설정해야 합니다. [{prerequisite.chunk_id}]\n"
            f"터치스크린에서 {menu[1]} 순서로 누릅니다. [{step.chunk_id}]")
    return text, (prerequisite, step)


def _handset_button(group, model):
    if len(group) != 2:
        return None
    lead, row = group
    if (_edition(lead) != _edition(row) or lead.pdf_page != row.pdf_page or lead.section != row.section
            or not re.search(r"팩스를 수동 모드에서 수신하려면[^.]*외선 전화의 송수화기를 들거나 테이블의 버튼", lead.text)):
        return None
    value = re.fullmatch(r"적용 가능한 모델 (.+?) › 송수화기를 드는 다른 방법: (\[[가-힣]+\]|[가-힣]+)", row.text.strip())
    if not value or model not in re.split(r"\s*/\s*", value[1]):
        return None
    return (f"수동 수신 모드에서 외선 전화의 송수화기를 드는 대신 제품의 {value[2]} 버튼을 누릅니다. "
            f"[{row.chunk_id}] [{lead.chunk_id}]"), (row, lead)


def _drum_buttons(group, model):
    if len(group) != 3 or len({_edition(c) for c in group}) != 1:
        return None
    error, warning, panel = group
    if ("오류 및 유지보수 메시지" not in (error.section or "") or not _panel_for(error, model)
            or not _panel_for(panel, model) or not (warning.section or "").endswith("> 드럼 카운터 재설정")
            or panel.section.rsplit(" › ", 1)[0] != warning.section
            or "드럼 유니트를 교체하지 않을 경우 드럼 카운터를 재설정하지 마십시오." not in warning.text):
        return None
    condition = r"^\[드럼 교체\] › 드럼 유니트를 새 것으로 교체한 후에도 이 메시지가 표시될 경우 "
    cause = re.search(condition + r"드럼 유\s*니트 카운터가 재설정되지 않은 것입니다\.: 드럼 유니트 카운터를 재설정", error.text, re.M)
    # In this physical-panel procedure a/b are the manual's up/down arrow glyphs.
    buttons = re.match(r"1\. 제품이 켜져 있는지 확인하십시오\.\n2\. 제품의 커버가 닫혔는지 확인합니다\.\n"
                       r"3\. (OK) 및 ([ab])[을를] 동시에 누릅니다\.", panel.text)
    if not cause or not buttons:
        return None
    arrow = {"a": "위쪽", "b": "아래쪽"}[buttons[2]]
    text = (f"새 드럼으로 교체한 뒤에도 메시지가 남는 원인은 드럼 유니트 카운터가 재설정되지 않았기 때문입니다. "
            f"[{error.chunk_id}]\n제품이 켜져 있고 커버가 닫혀 있는지 확인한 뒤, 카운터 재설정의 첫 버튼 조작으로 "
            f"{buttons[1]}와 {arrow}({buttons[2]}) 버튼을 동시에 누릅니다. [{panel.chunk_id}]")
    return text, (error, panel)


def certify(question, models, ranked, corpus):
    if not requested(question, models):
        return None
    kind, model = _intent(question), models[0]
    ranked = [c for c in ranked if c.document_id.startswith("MAN-") and _eligible(c, model)]
    if kind == "cover":
        return _cover_path(model, ranked, corpus)
    group = scoped_evidence.required(question, model, ranked, corpus)
    if not all(c.document_id.startswith("MAN-") and _eligible(c, model) for c in group):
        return None
    return _handset_button(group, model) if kind == "handset" else _drum_buttons(group, model)
