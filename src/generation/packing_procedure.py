"""Link a model's consecutive packing steps to its documented power-off clock condition."""
from dataclasses import dataclass
import re

from src.common.model_codes import recognition
from src.generation.derived_reasoning import _eligible


_STEP = re.compile(r"^(\d+)\.\s+(?:\(((?:(?:DCP|MFC|HL)-[A-Z0-9]+/?)+)\)\s*)?(.+)$")
_CITE = re.compile(r"\[(?:MAN|BRO|QSG)-[^\s\[\]]+#p\d+#\d+\]")
_DECLINED = re.compile(r"확인(?:되지 않|할 수 없)|알 수 없|근거.{0,10}없")
_CLAUSE_BREAK = re.compile(r"(?<=[.!?])\s+|[,;]|하지만|다만|그리고|또한")
_UNSAFE_UNPLUG = re.compile(r"즉시|곧바로|바로\s*(?:뽑|분리)|무시|상관없이|필요\s*없|기다리지|멈추지|"
                            r"확인하지|멈추기\s*전|끝나기\s*전|완료되기\s*전|진행\s*중|소음.{0,8}있어도")
_NONFAX = re.compile(r"\(팩시밀리 기능이 없는 모델의 경우\)\s*(제품 전원을 끈 경우 날짜 및 시간이 "
                     r"현재 시점이 아닐 수 있습니다\. 다시 입력하십시오\.)\s*$")


def requested(question, models):
    if not question or len(models) != 1 or "포장" not in question:
        return False
    scope = recognition(question)
    return bool(scope.safe_to_apply and scope.targets == tuple(models)
                and re.search(r"인쇄|출력", question)
                and re.search(r"플러그.{0,5}뽑", question) and re.search(r"케이블.{0,5}분리", question)
                and re.search(r"잉크\s*탱크\s*캡", question) and re.search(r"순서|먼저", question)
                and "상자" in question and re.search(r"다시\s*연결|재연결", question)
                and re.search(r"다시\s*설정|재설정", question)
                and not re.search(r"네트워크|암호|공장|초기화|항상|반드시\s*(?:초기|지워)|"
                                  r"시간대|보증|비용|보험|배터리|해외|추가로|별도로|이외|제외|대신|말고|"
                                  r"가정|각도|전압|펌웨어|케이블.{0,9}분리하지|전원.{0,9}끄지", question))


@dataclass(frozen=True)
class Packing:
    chunks: tuple
    unplug: str
    sequence: str
    clock: str

    def repair(self, text):
        # Only replace a declined sequence or a declined post-move setting.
        # Keep independently answered requirements, including correct cautions.
        ids = {f"[{c.chunk_id}]" for c in self.chunks}
        prerequisite_ref = f"[{self.chunks[0].chunk_id}]"
        lines = text.splitlines()
        if any(_UNSAFE_UNPLUG.search(s) and re.search(r"플러그|전원|홈포지셔닝|기계 소음", s) for s in lines):
            return text
        repaired = []
        ready = False
        for line in lines:
            claims = _CITE.sub("", line)
            refs = set(_CITE.findall(line))
            if (prerequisite_ref in refs and "홈포지셔닝" in claims and "기계 소음" in claims
                    and re.search(r"멈췄|중지되었|멈춘|멈출 때까지", claims)
                    and re.search(r"확인|기다|끝나", claims) and not _DECLINED.search(claims)
                    and not re.search(r"뽑고|뽑은\s*(?:뒤|후|다음)|먼저\s*뽑", claims)):
                ready = True
            if (refs and refs <= ids and _DECLINED.search(claims)
                    and re.search(r"(?:없습니다|않습니다)\.[\s]*$", claims)):
                clauses = [s for s in _CLAUSE_BREAK.split(claims.strip()) if s.strip()]
                if (ready and "케이블" in claims and "분리" in claims and "순서" in claims
                        and all(("케이블" in s and "분리" in s) or
                                ("잉크 탱크" in s and "캡" in s and "커버" in s) for s in clauses)
                        and not re.search(r"설정|홈포지셔닝|잉크병|보증|안전|전압", claims)):
                    already_unplugged = any("플러그를 뽑습니다." in prev and f"[{self.chunks[0].chunk_id}]" in prev
                                           for prev in repaired)
                    line = self.sequence if already_unplugged else self.unplug + "\n" + self.sequence
                elif (re.search(r"전원.{0,12}다시\s*연결|전원.{0,8}재연결", claims)
                      and len(clauses) == 1 and re.search(r"다시\s*설정|재설정", claims)
                      and not re.search(r"케이블|잉크|날짜|시각|시간|네트워크|암호|공장", claims)):
                    line = self.clock
            repaired.append(line)
        return "\n".join(repaired) if repaired != text.splitlines() else text


def certify(model, ranked, corpus):
    section_keys = {(c.document_id, c.section) for c in ranked
                    if _eligible(c, model) and c.document_id.startswith("MAN-")
                    and c.chunk_type == "procedure" and (c.section or "").endswith("제품 포장 및 배송")
                    and "홈포지셔닝" in c.text and "기계 소음" in c.text and "플러그를 뽑습니다" in c.text}
    if len(section_keys) != 1:
        return None
    doc, section = section_keys.pop()
    eligible = [c for c in corpus if c.document_id == doc and _eligible(c, model)]
    rows = sorted((c for c in eligible if c.section == section and c.chunk_type == "procedure"),
                  key=lambda c: (c.pdf_page, c.chunk_id))
    prefix = model.partition("-")[0]
    negative = f"{prefix} 모델은 팩스 기능을 지원하지 않습니다."
    scope = [c for c in eligible if "제품을 사용하기 전에" in (c.section or "") and c.text.endswith(negative)]
    clocks = [(c, match[1]) for c in eligible if c.chunk_type == "text"
              and (c.section or "").endswith("날짜 및 시간 설정") and (match := _NONFAX.search(c.text))]
    if len(scope) != 1 or len(clocks) != 1:
        return None
    clock_row, condition = clocks[0]
    steps = []
    for c in rows:
        for line in c.text.splitlines():
            if step := _STEP.fullmatch(line):
                if step[2] and model not in step[2].split("/"):
                    return None
                steps.append((int(step[1]), step[3], c))
    numbers = [i for i, _, _ in steps]
    if numbers != sorted(set(numbers)) or not any("사용한 잉크병을 상자에 넣지 마십시오" in c.text for c in rows):
        return None
    patterns = (r"(?:양손으로 제품의 각 면에 있는 잡는 부위를 잡고 )?스캐너 커버를 열린 위치로 들어올립니다\.",
                r"인터페이스 케이블이 제품에 연결되어 있으면 분리합니다\.",
                r"(?:각 면에 있는 잡는 부위를 잡고 )?스캐너 커버를 서서히 닫습니다\.", r"잉크 탱크 커버를 엽니다\.",
                r"잉크 탱크 캡이 올바르게 설치되었는지 확인합니다\. 잉크 탱크 캡을 눌러 단단히 고정한 다음 잉크 탱크 커버를 닫습니다\.")
    groups = [steps[i:i+len(patterns)] for i in range(len(steps)-len(patterns)+1)
              if all(re.fullmatch(rx, step[1]) for rx, step in zip(patterns, steps[i:]))
              and steps[i+len(patterns)-1][0] == steps[i][0]+len(patterns)-1]
    if len(groups) != 1 or not steps or "플러그를 뽑습니다" not in steps[0][1]:
        return None
    group = groups[0]
    if group[0] != steps[1] or any(row.source_url != clock_row.source_url or row.version != clock_row.version
                                    for row in [*rows, scope[0]]):
        return None
    sequence = "\n".join(f"{sentence} [{row.chunk_id}]" for _, sentence, row in group)
    clock = f"{negative} [{scope[0].chunk_id}]\n{condition} [{clock_row.chunk_id}]"
    unplug = f"{steps[0][1]} [{steps[0][2].chunk_id}]"
    return Packing(tuple([*rows, scope[0], clock_row]), unplug, sequence, clock)
