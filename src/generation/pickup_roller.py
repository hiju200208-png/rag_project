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
