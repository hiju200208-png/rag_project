"""Bind the duplex-only scanner maintenance step to the model's ADF specification."""
from dataclasses import dataclass
import re

from src.common.model_codes import recognition
from src.generation.derived_reasoning import _eligible


_CAPABILITY = re.compile(r"^자동 양면 스캔 \(([^()]+)\): (.+)$")
_CONDITION = re.compile(r"자동\s*양면\s*스(?:캔|캐닝)\s*(?:지원\s*)?(?:모델|기종)(?:(?:인|의)\s*경우(?:에는)?|이라면|이면)")
_MAIN_PARTS = re.compile(r"스캐너\s*유리\s*커버[^.\n]{0,16}(?:열|연)[^.\n]{0,36}(?:다른|추가)\s*흰색\s*막대[^.\n]{0,24}유리\s*스트립")
_CLEAN = re.compile(r"[을를도]?\s*(?:(같은\s*천으로\s*닦습니다)|청소(?:합니다|하십시오|하세요|한다)|닦(?:습니다|으십시오|으세요))\.")
_CONFLICT = re.compile(r"열지|청소하지|닦지|않아도|아닌|열면\s*안|알코올|세제|마른\s*천|브러시|솔로|"
                       r"지원하지|알\s*수\s*없|미확인|여부|확인할\s*수\s*없")
_CITE = re.compile(r"\[(?:MAN|QSG|BRO)-[^\]]+\]")


def requested(question, models):
    if not question or len(models) != 1 or "팩스" not in question:
        return False
    scope = recognition(question)
    return bool(scope.safe_to_apply and scope.targets == tuple(models)
                and re.search(r"송신|보낸|보내|보낼|발신|전송", question)
                and re.search(r"(?:검은색?|검정색?|흑색|까만)\s*세로\s*(?:줄|선)", question)
                and re.search(r"스캐너|스캔\s*유리|ADF", question, re.I) and re.search(r"청소|닦", question)
                and not re.search(r"드럼|토너|코로나|수신\s*(?:시|전용)|잉크|보증|비용|교체|속도|설치|분해|청소하지", question))


@dataclass(frozen=True)
class ScannerCleaning:
    chunks: tuple
    model: str

    def repair(self, draft):
        _, procedure, spec = self.chunks
        scope = recognition(draft)
        if scope.status != "unspecified" and not (scope.safe_to_apply and scope.targets == (self.model,)):
            return draft
        lines = draft.splitlines(keepends=True)
        procedure_ref, spec_ref = f"[{procedure.chunk_id}]", f"[{spec.chunk_id}]"
        matches = [i for i, line in enumerate(lines) if _CONDITION.search(line) and procedure_ref in line]
        if len(matches) != 1:
            return draft
        index = matches[0]
        line = lines[index]
        # Keep the original action and any separate note about unspecified materials.
        if _CONFLICT.search(line) or set(_CITE.findall(line)) - {procedure_ref, spec_ref}:
            return draft
        condition = _CONDITION.search(line)
        parts = _MAIN_PARTS.search(line, condition.end())
        action = _CLEAN.match(line, parts.end()) if parts else None
        if not action or line[condition.end():parts.start()].strip(" ,") or len(_CONDITION.findall(line)) != 1:
            return draft
        if action[1]:
            line = line[:action.start(1)] + "청소합니다" + line[action.end(1):]
        line = line[:condition.start()] + f"{self.model}는 ADF에서 자동 양면 스캔이 가능하므로" + line[condition.end():]
        if spec_ref not in line:
            line = line.replace(procedure_ref, f"{procedure_ref} {spec_ref}", 1)
        lines[index] = line
        return "".join(lines)


def certify(model, ranked, corpus):
    ranked = [c for c in ranked if _eligible(c, model) and c.document_id.startswith("MAN-")]
    procedures = [c for c in ranked if c.chunk_type == "procedure" and (c.section or "").endswith("> 스캐너 청소")
                  and any(re.fullmatch(r"\d+\. \(자동 양면 스캐닝 모델의 경우\) 스캐너 유리 커버\(\d+\)를 연 다음 "
                                       r"다른 흰색 막대\(\d+\)와 스캐너 유리 스트립\(\d+\)\s*을 청소합니다\.", line)
                          for line in c.text.splitlines())]
    if len(procedures) != 1:
        return None
    procedure = procedures[0]
    def edition(chunk):
        return (chunk.document_id, chunk.source_url, chunk.version)

    symptoms = [c for c in ranked if edition(c) == edition(procedure) and c.chunk_type == "table_row"
                and any("팩스 송신 시 검은색 세로줄" in line and "유리 면에 먼지 또는 수정액" in line
                        for line in c.text.splitlines())]
    if len(symptoms) != 1:
        return None
    specs = [(c, row[2]) for c in corpus
             if _eligible(c, model) and edition(c) == edition(procedure) and c.chunk_type == "table_row"
             and (c.section or "").endswith("› 스캐너 사양")
             for line in c.text.splitlines() if (row := _CAPABILITY.fullmatch(line))
             and model in re.split(r"\s*[,/]\s*", row[1])]
    if len(specs) != 1 or specs[0][1] != "가능 (ADF에서)":
        return None
    return ScannerCleaning((symptoms[0], procedure, specs[0][0]), model)
