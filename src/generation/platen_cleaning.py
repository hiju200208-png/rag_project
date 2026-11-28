"""Follow an ink-smear troubleshooting entry to its model-specific maintenance procedure."""
from dataclasses import dataclass
import re

from src.common.model_codes import recognition
from src.generation.derived_reasoning import _eligible


_PLATEN = r"(?:평압|평판|플래튼)"
_COMPONENT_TITLE = re.compile(rf"→ 관련 정보:\s*([^.:→]*?프린터\s*{_PLATEN}\s*청소)(?=\s|$)")
_DIAGNOSIS_WORDS = re.compile(rf"프린터|{_PLATEN}|잉크|오염|묻(?:지|었는지|어)|않았는지|확인(?:하는|합니다|하십시오)?|"
                              r"점검|대상|다음|먼저|부터|남은|것입니다|하세요|해야|합니다|은|는|에|의|가|이|을|를|[-*\s.,:]")


def requested(question, models):
    if not question or len(models) != 1 or "플랩" not in question or "롤러" not in question:
        return False
    scope = recognition(question)
    return bool(scope.safe_to_apply and scope.targets == tuple(models)
                and re.search(r"뒷면|뒤쪽|아래쪽|하단", question) and re.search(r"얼룩|번짐|잉크\s*자국", question)
                and re.search(r"플랩.{0,12}(?:펴|펼|열어|사용\s*중)", question)
                and re.search(r"롤러.{0,12}(?:닦았|청소했|청소를\s*(?:마쳤|했))", question)
                and re.search(r"만지|접촉", question) and re.search(r"방법|절차|순서", question)
                and not re.search(r"양면|광택|인화지|헤드|토너|드럼|비용|시간|속도|수리|교체|보증|추가로|"
                                  r"열지|사용하지|펴지|펼치지|청소하지|닦지|청소했지만.{0,8}못|하지\s*못", question))


@dataclass(frozen=True)
class Procedure:
    chunks: tuple
    diagnosis: str
    instructions: str

    def repair(self, draft, refusals):
        if draft.strip() in refusals:
            return self.diagnosis + "\n" + self.instructions
        lines = [line.strip() for line in draft.splitlines() if line.strip()]
        direct_ref = f"[{self.chunks[0].chunk_id}]"
        def direct(line):
            return (direct_ref in line and re.search(_PLATEN, line) and "잉크" in line and "확인" in line
                    and not _DIAGNOSIS_WORDS.sub("", line.replace(direct_ref, "")))
        def wrong_part(line):
            return bool(re.search(r"(?:프린트|인쇄)\s*헤드", line) and re.search(r"만지|접촉", line)
                        and not re.search(r"아니|별도|인코더|스트립", line))
        def declined(line):
            return bool(re.search(_PLATEN, line) and "청소" in line and re.search(r"없|미확인|확인되지", line))
        if (any(declined(l) for l in lines)
                and all(direct(l) or wrong_part(l) or declined(l) for l in lines)):
            kept = [l for l in lines if direct(l)]
            return "\n".join([*(kept or [self.diagnosis]), self.instructions])
        return draft


def certify(model, ranked, corpus):
    matches = []
    for c in ranked:
        if not (_eligible(c, model) and c.document_id.startswith("MAN-") and c.chunk_type == "table_row"
                and "인쇄 품질" in (c.section or "")):
            continue
        for line in c.text.splitlines():
            symptom, sep, advice = line.partition(":")
            title = _COMPONENT_TITLE.search(advice)
            if (sep and re.search(r"뒷면|하단", symptom) and "얼룩" in symptom and "양면" not in symptom
                    and re.search(rf"프린터\s*{_PLATEN}에 잉크가 묻지 않았는지 확인", advice)
                    and "지지 플랩" in advice and "공급 롤러" in advice and title):
                matches.append((c, title[1].strip(), advice.split("→", 1)[0].strip()))
    if len(matches) != 1:
        return None
    symptom, heading, advice = matches[0]
    warning, procedure = [], []
    for c in corpus:
        if c.document_id != symptom.document_id or not _eligible(c, model):
            continue
        common, _, group = (c.section or "").partition("›")
        if common.split(">")[-1].strip() != heading:
            continue
        if c.chunk_type == "text" and not group and c.text.startswith("[경고]"):
            warning.append(c)
        if c.chunk_type == "procedure" and model in group.strip().split("/"):
            procedure.append(c)
    if len(warning) != 1 or len(procedure) != 1:
        return None
    caution, steps = warning[0], procedure[0]
    if (not re.search(r"플러그를 뽑아야 감전되지 않", caution.text)
            or not (0 <= steps.pdf_page - caution.pdf_page <= 1)):
        return None
    lines = steps.text.strip().splitlines()
    starts = [re.match(r"(\d+)\. (.*)", l) for l in lines]
    if [int(m[1]) for m in starts if m] != [1, 2, 3, 4, 5] or len(lines) != 6:
        return None
    checks = (r"플러그를 뽑", r"양손.*스캐너 커버.*들어올", rf"보풀이 없는 마른 천.*{_PLATEN}.*주변.*청소",
              r"\[중요\].*얇은 플라스틱.*인코더 스트립을 만지지 마십시오", r"스캐너 커버를 서서히 닫", r"전원 코드를 다시 연결")
    if not all(re.search(check, line) for check, line in zip(checks, lines)):
        return None
    # Strip only figure key numbers and list markers; retain the warning between steps 3 and 4.
    clean = [re.sub(r"\s*\([0-9]+\)", "", re.sub(r"^(?:\d+\. |\[중요\]\s*)", "", l)) for l in lines]
    instructions = [f"{caution.text.removeprefix('[경고]').strip()} [{caution.chunk_id}]"]
    instructions.extend(f"{line} [{steps.chunk_id}]" for line in clean)
    return Procedure((symptom, caution, steps), f"{model}에서는 {advice} [{symptom.chunk_id}]", "\n".join(instructions))
