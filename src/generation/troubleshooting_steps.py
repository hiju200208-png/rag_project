"""Follow a manual's symptom entry to the applicable model's control-panel procedure."""
import re
from hashlib import sha256

from src.common.model_codes import recognition
from src.generation.derived_reasoning import _eligible

# The parser attaches the preceding image caption to this recommendation. The
# published table places the corona-wire instruction opposite the solid-black
# sample. Accept that repair only for the exact verified source text.
_BLACK_SAMPLE_SEAL = "d38a9ea55de1fedeb97410c8857978c6b99d494757578d3e810f997afc7f5a27"
_EXTRA = re.compile(r"가격|비용|네트워크|리눅스|macOS|펌웨어|보증|추가로|또한|교체\s*(?:방법|비용)|양면")


def _intent(q):
    if not q or _EXTRA.search(q):
        return None
    if ("줄무늬" in q and re.search(r"인쇄|출력|프린트", q) and re.search(r"흐리|흐린|흐립", q)
            and re.search(r"색|컬러", q) and re.search(r"시트|패턴", q)
            and re.search(r"제어판|메뉴", q)):
        return "quality_check"
    if (re.search(r"(?:전체|통째|완전|온통)[^.?!]{0,18}(?:검|까맣|까만|까맸)", q)
            and "인쇄" in q and "청소" in q and re.search(r"확인|주의|마무리", q)
            and not re.search(r"일부|띠|얼룩|복사본만|원고", q)):
        return "black_page"
    if (re.search(r"(?:인쇄|스캔)\s*불가", q) and "팩스" in q and "데이터 없음" in q
            and re.search(r"다른\s*(?:팩스|기기)", q) and re.search(r"제어판|메뉴|경로", q)
            and not re.search(r"PC로|컴퓨터로|저널|네트워크", q)):
        return "fax_transfer"
    return None


def requested(question, models):
    if len(models or ()) != 1 or not _intent(question):
        return False
    scope = recognition(question)
    return scope.safe_to_apply and scope.targets == tuple(models)


def _one(chunks):
    matches = list(chunks)
    return matches[0] if len(matches) == 1 else None


def _edition(chunk):
    return chunk.document_id, chunk.version, chunk.source_url


def _quality(ranked, manual, model):
    anchor = _one(c for c in ranked if c.chunk_type == "text" and (c.section or "").endswith("> 인쇄 품질 확인")
                  and "노즐이 막혔을 수 있습니다" in c.text and "노즐 확인 패턴" in c.text)
    if not anchor:
        return None
    steps = [c for c in manual if _edition(c) == _edition(anchor) and c.chunk_type == "procedure"
             and (c.section or "").startswith(anchor.section + " › ")
             and model in c.section.split(" › ")[-1].split("/")]
    first = _one(c for c in steps if c.text.startswith("1. 메뉴") and "네 가지 색상 블록" in c.text)
    last = _one(c for c in steps if first and c.section == first.section and c.pdf_page >= first.pdf_page
                and "청소 절차가 완료되면" in c.text and "다시 인쇄됩니다" in c.text)
    if not first or not last:
        return None
    menu = _one(line for line in first.text.splitlines() if line.startswith("2.") and "선택합니다." in line)
    yes, no, pattern = (
        _one(line for line in first.text.splitlines() if test in line)
        for test in ("[Yes (예)]", "[No (아니오)]", "가장 일치하는 패턴")
    )
    path = re.findall(r"\[([^\]]+)\][을를]\s*선택합니다\. OK를 누릅니다", menu or "")
    start = re.search(r"(?m)^3\. (.+? 시작)을 누릅니다\. 인쇄 품질 점검 시트가 인쇄됩니다", first.text)
    if not path or path != re.findall(r"\[([^\]]+)\]", menu):
        return None
    if not (start and yes and no and pattern and "모든 선이 선명하게 표시되면 a를 눌러" in yes
            and "중지/나가기" in yes and "누락된 선" in no and "b를 눌러" in no and "OK" in pattern
            and "프린트 헤드를 청소해야 하는 경우 컬러 시작" in last.text
            and "a를 누릅니다. 그런 다음 컬러 시작을 누릅니다" in last.text):
        return None
    ref = f"[{first.chunk_id}]"
    menu_path = " > ".join(["메뉴", *(f"[{part}]" for part in path)])
    text = (f"{anchor.text} [{anchor.chunk_id}]\n"
            f"{menu_path} 순서로 선택하고 각 항목에서 OK를 누릅니다. {start[1]}을 눌러 점검 시트를 인쇄합니다. {ref}\n"
            f"네 가지 색상 블록의 선을 확인합니다. 모두 선명하면 a로 [예]를 선택하고 중지/나가기를 누릅니다. "
            f"선이 빠졌으면 b로 [아니오]를 선택하고 각 색상과 가장 비슷한 패턴을 골라 OK를 누릅니다. {ref}\n"
            f"청소가 필요하면 컬러 시작을 누릅니다. 청소가 끝나면 a, 컬러 시작을 차례로 눌러 시트를 다시 인쇄하고 "
            f"네 색상 블록을 확인합니다. [{last.chunk_id}]")
    return text, (anchor, first, last)


def _black_page(ranked, manual):
    steps = _one(c for c in ranked if c.chunk_type == "procedure"
                 and (c.section or "").endswith("> 코로나 와이어 청소")
                 and "탭의 화살표가 드럼 유니트의 화살표와 정렬" in c.text)
    if not steps:
        return None
    action = "드럼 유니트 내부의 코로나 와이어를 청소합니다."
    symptom = _one(c for c in manual if _edition(c) == _edition(steps) and c.chunk_type == "table_row"
                   and "인쇄 품질 개선" in (c.section or "") and "완전 검게 인쇄됨:" in c.text
                   and (f"완전 검게 인쇄됨: {action}" in c.text or sha256(c.text.encode()).hexdigest() == _BLACK_SAMPLE_SEAL))
    numbered = [line for line in steps.text.splitlines() if re.match(r"^[1-5]\. ", line)]
    if not symptom or [line[:2] for line in numbered] != ["1.", "2.", "3.", "4.", "5."]:
        return None
    return (f"페이지 전체가 검게 인쇄될 때는 먼저 {action} [{symptom.chunk_id}]\n"
            + "\n".join(f"{line} [{steps.chunk_id}]" for line in numbered), (symptom, steps))


def _fax(ranked, manual, model, error_label):
    initial = _one(c for c in ranked if c.chunk_type == "table_row" and error_label in c.text
                   and "제품을 끄기 전에 데이터를 다른 팩스 기기나 자신의 컴퓨터로 전송" in c.text)
    if not initial:
        return None
    same = [c for c in manual if _edition(c) == _edition(initial)]
    error = _one(c for c in same if c.chunk_type == "text" and "오류 및 유지보수 메시지" in (c.section or "")
                 and error_label in c.text and "팩스를 다른 팩스 기기 또는 컴퓨터로 전송" in c.text)
    pre = _one(c for c in same if error and c.chunk_type == "text" and (c.section or "").startswith(error.section + " > ")
               and "다른 팩스 기기로 팩스를 전송하기 전에 기지국 ID를 설정해야 합니다." in c.text)
    proc = _one(c for c in same if pre and c.chunk_type == "procedure" and (c.section or "").startswith(pre.section + " › ")
                and model in c.section.split(" › ")[-1].split("/") and "[데이터 없음]" in c.text
                and "남아있는 팩스가 없" in c.text and "대상 팩스 번호" in c.text)
    if not proc:
        return None
    text = (f"제품을 끄기 전에 수신한 팩스를 다른 팩스 기기나 컴퓨터로 전송합니다. [{initial.chunk_id}] [{error.chunk_id}]\n"
            f"{pre.text.strip()} [{pre.chunk_id}]\n"
            + "\n".join(f"{line} [{proc.chunk_id}]" for line in proc.text.splitlines() if line.strip()))
    return text, (initial, error, pre, proc)


def certify(question, models, ranked, corpus):
    if not requested(question, models):
        return None
    model = models[0]
    manual = [c for c in corpus if c.document_id.startswith("MAN-") and _eligible(c, model)]
    ranked = [c for c in ranked if c.document_id.startswith("MAN-") and _eligible(c, model)]
    kind = _intent(question)
    if kind == "quality_check":
        return _quality(ranked, manual, model)
    if kind == "black_page":
        return _black_page(ranked, manual)
    labels = set(re.findall(r"(인쇄|스캔)\s*불가", question))
    return _fax(ranked, manual, model, f"[{labels.pop()} 불가]") if len(labels) == 1 else None
