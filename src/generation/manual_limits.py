"""Read a requested edge, model column, or storage slot from an explicit manual entry."""
import re

from src.common.config import document_for_model, metadata
from src.common.model_codes import recognition
from src.generation.derived_reasoning import _eligible

_EDGES = {"상단": r"상단|위쪽|윗쪽", "하단": r"하단|아래쪽", "왼쪽": r"왼쪽|좌측", "오른쪽": r"오른쪽|우측"}
_MODEL = r"(?:MFC|DCP|HL)-[A-Z0-9]+"
_GROUP = re.compile(rf"적용 가능한 모델 (?P<owners>{_MODEL}(?:\s*/\s*{_MODEL})*) › "
                    r"최대 그룹 수 \d+ › 그룹 내 최대 개수: (?P<count>[1-9]\d*)")
_SLOTS = re.compile(r"메모를 저장할 (\[(\d+)\.\]) 또는 (\[(\d+)\.\]) 옵션을 표시한 다음 OK를 누릅니다\.")
_SCAN_CELL = re.compile(r"스캔\s*›\s*상단·하단\s+(\d+(?:\.\d+)?\s*mm)\s*·\s*왼쪽·오른쪽\s+(\d+(?:\.\d+)?\s*mm)")
_SCAN_WORD = re.compile(
    r"(?:(?:문서|원고|종이|용지|페이지|스캔|여백|가장자리|영역|상하좌우|상하|좌우|위아래|위쪽|아래쪽|"
    r"위|아래|상단|하단|왼쪽|오른쪽|좌측|우측|양쪽|기준|일반|미판독|불가능|부분|mm|밀리미터)"
    r"(?:은|는|이|가|에|의|을|를|에서|과|와|으로|로|도|씩|만큼|인가요|입니까|인지는)?"
    r"|스캔(?:하면|할|하는|시|했을|할때)|얼마(?:나|만큼|인가요|입니까)?|몇|빠진|빠지는|잘리는|"
    r"채로|읽히나요|읽지|못하는|않는|되지|않나요|때|각각|일반적인|일반적으로|통상|보통|및|"
    r"알려|주세요|알려주세요|어떻게|되나요|됩니까)", re.IGNORECASE)


def _scan_intent(q):
    words = re.findall(r"[가-힣a-zA-Z0-9]+", re.sub(_MODEL + r"(?:으로|에서|의|로|는|은)?", "", q, flags=re.IGNORECASE))
    return ("스캔" in q and re.search(r"여백|가장자리|불가능\s*영역", q)
            and (re.search(r"위아래|상하", q) or (re.search(r"상단|위", q) and re.search(r"하단|아래", q)))
            and (re.search(r"좌우", q) or (re.search(r"왼쪽|좌측", q) and re.search(r"오른쪽|우측", q)))
            and all(_SCAN_WORD.fullmatch(word) for word in words))


def _intent(q, models):
    if len(models) == 1 and _scan_intent(q):
        return "scan_margins"
    if re.search(r"비용|가격|해상도|속도|크기|무게|시간|글자|길이|암호|비밀번호|고장|원인|이유|오류", q):
        return None
    if (len(models) == 1 and "봉투" in q and re.search(r"인쇄.{0,5}(?:불가|않는|안\s*되)", q)
            and re.search(r"몇\s*(?:mm|밀리미터)|여백.{0,8}얼마", q, re.IGNORECASE)
            and not re.search(r"낱장|일반\s*용지|사진|양면|여백\s*없이|테두리\s*없이|용지함", q)):
        fields = [edge for edge, pattern in _EDGES.items() if re.search(pattern, q)]
        if len(fields) != 1:
            return None
        intent, topic = fields[0], r"봉투|인쇄.{0,5}(?:불가|않는)|여백"
    elif (len(models) in (1, 2) and "동보" in q and "그룹" in q and "번호" in q
          and re.search(r"그룹\s*(?:당|한\s*개|내|하나)|한\s*그룹", q)
          and re.search(r"한도|최대|몇\s*개", q)
          and not re.search(r"그룹\s*(?:수|개수|자체|이름|삭제)|자리|단계|절차|메뉴|어떻게|PC[- ]?FAX|인터넷\s*팩스", q, re.IGNORECASE)):
        intent, topic = "group", r"주소록|동보|그룹|번호|한도|모델"
    elif (len(models) == 1 and "팩스" in q and "표지" in q and "메모" in q
          and re.search(r"몇\s*개|최대|개수", q) and re.search(r"번호|자리|위치", q) and "저장" in q
          and not re.search(r"경로|절차|단계|기지국|어떻게|어떤\s*버튼|수신", q)):
        intent, topic = "memo", r"메모|표지|저장|자리"
    else:
        return None
    clauses = re.split(r"[.!?。？！]+|(?:그리고|아울러|추가로|또한)\s+", q)
    return intent if all(re.search(topic, c) for c in clauses if c.strip()) else None


def requested(question, models):
    if not _intent(question, models):
        return False
    scope = recognition(question)
    return scope.safe_to_apply and scope.targets == tuple(models)


def _envelope(edge, rows):
    values = [(c, m[1]) for c in rows if c.chunk_type == "table_row" and (c.section or "").endswith("> 인쇄 불가능 영역")
              for line in c.text.splitlines() if line.startswith("봉투용지 › ")
              for field in line.removeprefix("봉투용지 › ").split(" · ")
              if (m := re.fullmatch(rf"{edge} (\d+(?:\.\d+)?\s*mm)", field))]
    if len(values) == 1:
        c, value = values[0]
        return f"봉투용지의 {edge} 가장자리에서 인쇄되지 않는 영역은 {value}입니다. [{c.chunk_id}]", (c,)


def _scan_margins(model, corpus):
    doc_id = document_for_model(model)
    doc = next((d for d in metadata()["documents"] if d["document_id"] == doc_id), None)
    if not doc:
        return None
    area = [c for c in corpus if c.document_id == doc_id and _eligible(c, model)
            and (c.section or "").endswith("> 스캔 불가능 영역")
            and (c.version, c.source_url) == (doc["version"], doc["source_url"])]
    rows = [(c, line.strip()) for c in area if c.chunk_type == "table_row"
            for line in c.text.splitlines() if re.match(r"스캔\s*›", line.strip())]
    if len(rows) != 1:
        return None
    table, line = rows[0]
    values = _SCAN_CELL.fullmatch(line)
    notes = [c for c in area if c.chunk_type == "text" and c.pdf_page == table.pdf_page and c.section == table.section
             and "응용 프로그램의 설정에 따라 다릅니다" in c.text and "일반적인 스캔 불가능 영역" in c.text]
    if not values or len(notes) != 1:
        return None
    note = notes[0]
    return (f"일반적인 스캔 불가능 영역은 상단·하단 각각 {values[1]}, 왼쪽·오른쪽 각각 {values[2]}입니다. [{table.chunk_id}]\n"
            f"실제 영역은 사용 중인 응용 프로그램의 설정에 따라 다릅니다. [{note.chunk_id}]"), (table, note)


def _group_limits(models, rows):
    entries = []
    for model in models:
        cells = [(c, m["count"]) for c in rows if c.chunk_type == "table_row" and _eligible(c, model)
                 and (c.section or "").endswith("> 동보 전송 그룹 설정") and (m := _GROUP.fullmatch(c.text.strip()))
                 and model in re.split(r"\s*/\s*", m["owners"])]
        if len(cells) != 1:
            return None
        entries.append(cells[0])
    if len({(c.document_id, c.version, c.source_url, c.section, c.pdf_page) for c, _ in entries}) != 1:
        return None
    lines = [f"{model}의 동보 전송 그룹 하나에 등록할 수 있는 번호는 최대 {count}개입니다. [{c.chunk_id}]"
             for model, (c, count) in zip(models, entries, strict=True)]
    sources = {c.chunk_id: c for c, _ in entries}
    if len(models) > 1:
        comparison = "같습니다" if entries[0][1] == entries[1][1] else "다릅니다"
        refs = " ".join(f"[{cid}]" for cid in sources)
        lines.append(f"따라서 두 모델의 그룹당 번호 한도는 {comparison}. {refs}")
    return "\n".join(lines), tuple(sources.values())


def _memo_sources(model, rows, corpus):
    panels = [c for c in rows if c.chunk_type == "procedure" and "> 커버 페이지 메시지 생성 › " in (c.section or "")
              and model in c.section.rsplit(" › ", 1)[-1].split("/")]
    if len(panels) != 1:
        return None
    panel = panels[0]
    slots = _SLOTS.findall(panel.text)
    if len(slots) != 1:
        return None
    first, first_num, second, second_num = slots[0]
    if first_num == second_num:
        return None
    limits = [(c, m[1]) for c in corpus if c.chunk_type == "text" and _eligible(c, model)
              and (c.document_id, c.version, c.source_url, c.pdf_page) ==
              (panel.document_id, panel.version, panel.source_url, panel.pdf_page)
              and c.section == panel.section.rsplit(" › ", 1)[0]
              and (m := re.fullmatch(r"송신 팩스에 추가할 사용자 지정 커버 페이지 메시지를 최대 (\d+)개까지 생성합니다\.", c.text.strip()))]
    if len(limits) != 1 or int(limits[0][1]) != len({first_num, second_num}):
        return None
    limit, count = limits[0]
    return limit, count, panel, first, second


def _memo_slots(model, rows, corpus):
    proof = _memo_sources(model, rows, corpus)
    if not proof:
        return None
    limit, count, panel, first, second = proof
    return (f"사용자 지정 팩스 표지 메모는 최대 {count}개까지 만들 수 있습니다. [{limit.chunk_id}]\n"
            f"메모를 저장할 때 {first} 또는 {second} 자리를 선택합니다. [{panel.chunk_id}]"), (limit, panel)


def certify(question, models, ranked, corpus):
    if not requested(question, models):
        return None
    intent = _intent(question, models)
    if intent == "scan_margins":
        return _scan_margins(models[0], corpus)
    rows = [c for c in ranked if c.document_id.startswith("MAN-") and any(_eligible(c, m) for m in models)]
    if intent == "group":
        return _group_limits(models, rows)
    if intent == "memo":
        return _memo_slots(models[0], rows, corpus)
    return _envelope(intent, rows)


def repair(question, models, text, chunks, corpus):
    """Keep a correctly cited slot-only answer and add the verified count of custom messages."""
    if not requested(question, models) or _intent(question, models) != "memo":
        return None
    cited = [c for c in chunks if c.document_id.startswith("MAN-") and _eligible(c, models[0])
             and f"[{c.chunk_id}]" in text]
    proof = _memo_sources(models[0], cited, corpus)
    if not proof:
        return None
    limit, count, panel, first, second = proof
    slots = re.fullmatch(r"(?:팩스\s*)?표지 메모(?:의)? 저장 (?:위치|자리)는 (\[\d+\.\])(?:와|과| 또는) "
                         r"(\[\d+\.\])(?: (두|\d+)\s*개)?입니다\.\s*" + re.escape(f"[{panel.chunk_id}]"), text.strip())
    if not slots or {slots[1], slots[2]} != {first, second} or slots[3] not in (None, "두", count):
        return None
    body = f"{text}\n사용자 지정 팩스 표지 메모는 최대 {count}개까지 만들 수 있습니다. [{limit.chunk_id}]"
    return body, (panel, limit)
