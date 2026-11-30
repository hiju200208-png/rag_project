"""Resolve a feed-error table's named cleaning link to its scoped maintenance step."""
import re

from src.common.model_codes import recognition
from src.generation.derived_reasoning import _eligible


_DISPLAY = re.compile(r"용지함\s*\d+\s*급지\s*불량")
_MATERIAL = re.compile(r"무엇으로|뭘로|어떤\s*(?:천|도구|재료)|청소\s*(?:도구|재료)")
_RELOADED = re.compile(r"(?:용지|종이)[^.?!]{0,24}(?:다시\s*넣|제대로\s*넣|바르게\s*넣|"
                       r"다시\s*채|다시\s*장착|재장착)")
_CLOSED = re.compile(r"(?:커버|덮개)[^.?!]{0,12}(?:닫혀|닫았|닫힌|닫아)")
_CAUSE = re.compile(r"원인|이유")
_JAM_DUST = re.compile(
    r"^\[(?:Paper Jam \(용지 걸림\)|용지 걸림)\]\s*\((?P<models>[A-Z0-9, /-]+)\):\s*"
    r"용지 픽업 롤러 표면에 종이 가루가 쌓였(?:습니다\.)?\s+"
    r"(?P<action>용지 픽업 롤러를 청소하십시오\.)", re.MULTILINE)
_DUST_CLAIM = re.compile(r"(?:용지\s*)?픽업\s*롤러(?:의)?\s*(?:표면)?에(?:는)?\s*종이\s*가루가\s*쌓")
_NO_VISIBLE_JAM = re.compile(r"(?:종이|용지)[가을를는]?\s*(?:보이지\s*않|안\s*보|없)")


def repair_cited_action(question, models, text, evidence):
    """Keep a manual-feed diagnosis and add its own error-row action once."""
    if (len(models) != 1 or not re.search(r"수동\s*급지\s*슬롯", question)
            or not re.search(r"Paper\s*Jam|용지\s*걸림", question, re.I)
            or not re.search(r"원인|이유|의심", question)
            or not _NO_VISIBLE_JAM.search(question)
            or re.search(r"(?:원인|이유)만|청소.{0,10}(?:제외|말|않)|조치.{0,7}(?:제외|말|않)", question)
            or re.search(r"청소|닦|세척", text)):
        return None
    scope = recognition(question)
    mentioned = recognition(re.sub(r"\[(?:MAN|QSG|BRO)-[^\[\]]+#p\d+#\d+\]", "", text))
    if (not scope.safe_to_apply or scope.targets != tuple(models)
            or mentioned.status != "unspecified" and not (mentioned.safe_to_apply and mentioned.targets == tuple(models))):
        return None
    matches = []
    for row in evidence:
        heading, _, panel_models = (row.section or "").partition(" › ")
        if (not _eligible(row, models[0]) or row.chunk_type != "table_row" or not row.document_id.startswith("MAN-")
                or not heading.endswith("오류 및 유지보수 메시지")
                or (panel_models and models[0] not in panel_models.split("/"))):
            continue
        for match in _JAM_DUST.finditer(row.text):
            if models[0] not in re.split(r"[,/ ]+", match["models"]):
                continue
            ref = f"[{row.chunk_id}]"
            for line in text.splitlines():
                if ref not in line or not _DUST_CLAIM.search(line):
                    continue
                if re.search(r"쌓이지|않|없|아니|아닙|무관|제외|불명|미확인", line):
                    return None
                matches.append(f"{match['action']} {ref}")
    if len(matches) == 1:
        return text + "\n" + matches[0]
    return None


def requested(question, models):
    if len(models) != 1 or len({"".join(m.split()) for m in _DISPLAY.findall(question)}) != 1:
        return False
    scope = recognition(question)
    if not scope.safe_to_apply or scope.targets != tuple(models):
        return False
    clauses = re.split(r"[,.?!。？！;]+|그리고|추가로|또한|아울러", question)
    covered = (_DISPLAY, _MATERIAL, _RELOADED, _CLOSED, _CAUSE)
    return (all(not c.strip() or any(term.search(c) for term in covered) for c in clauses)
            and bool(_CAUSE.search(question))
            and bool(re.search(r"청소|닦", question))
            and bool(_MATERIAL.search(question) and _RELOADED.search(question) and _CLOSED.search(question))
            and not re.search(r"(?:넣|닫)[가-힣\s]{0,6}(?:않|못)|몇\s*(?:장|매|회)|가격|비용|교체|"
                              r"전체\s*(?:절차|순서)", question))


def certify(question, models, ranked, corpus):
    if not requested(question, models):
        return None
    model = models[0]
    display = "".join(_DISPLAY.search(question)[0].split())
    anchors = []
    for row in ranked:
        heading, _, panel_models = (row.section or "").partition(" › ")
        if (not _eligible(row, model) or not row.document_id.startswith("MAN-") or row.chunk_type != "table_row"
                or not heading.endswith("오류 및 유지보수 메시지")
                or (panel_models and model not in panel_models.split("/"))):
            continue
        for line in row.text.splitlines():
            header = re.match(r"^\[([^\]]+)\]:", line)
            if not header or "".join(header[1].split()) != display:
                continue
            title = re.search(r"→\s*관련 정보:\s*(용지 픽업 롤러 청소)\s*$", line)
            if (title and "용지가 부족하거나" in line and "용지 걸림 해제 커버" in line
                    and "용지 픽업 롤러 표면에 종이 가루가 쌓" in line
                    and "용지 픽업 롤러를 청소하십시오" in line):
                anchors.append((row, title[1]))
    if len(anchors) != 1:
        return None
    row, title = anchors[0]
    steps = []
    for candidate in corpus:
        if (not _eligible(candidate, model) or candidate.chunk_type != "procedure"
                or (candidate.document_id, candidate.version, candidate.source_url)
                != (row.document_id, row.version, row.source_url)
                or (candidate.section or "").rsplit(">", 1)[-1].strip() != title):
            continue
        for line in candidate.text.splitlines():
            step = re.fullmatch(r"\d+\. (물을 적신 부드럽고 보풀이 없는 천으로 용지 픽업 롤러"
                                r"(?:\s*\(\d+\))?[을를] 청소합니다\. 전체 표면이 청소되도록 롤러를 서서히 돌립니다\. "
                                r"청소 후 부드럽고 보풀이 없는 마른 천으로 롤러를 닦아서 습기를 모두 제거합니다\.)", line)
            if step:
                steps.append((candidate, re.sub(r"\s*\(\d+\)[을를]", "를", step[1])))
    if len(steps) != 1:
        return None
    procedure, instruction = steps[0]
    return (f"용지 픽업 롤러 표면에 종이 가루가 쌓인 것이 남은 원인입니다. [{row.chunk_id}]\n"
            f"{instruction} [{procedure.chunk_id}]", (row, procedure))
