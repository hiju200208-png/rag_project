"""Resolve a model-exclusive setup screen from its own Quick Setup Guide step."""
import re
from dataclasses import dataclass

from src.common.config import metadata
from src.common.model_codes import recognition
from src.generation.derived_reasoning import _eligible

_CODE = r"(?:MFC|DCP|HL)-[A-Z0-9]+"
_STEP = re.compile(
    rf"(?P<owners>{_CODE}(?:\s*/\s*{_CODE})*) 모델만 이 단계를 따르십시오\. "
    r"(?P<instruction>펌웨어 업데이트 정보 화면이 나타나면 펌웨어 설정을 (?P<verb>구성|조정)하십시오\.)"
)
# Only an action at this screen and the scope of that action can be resolved by this step.
_REQUEST_WORDS = re.compile(
    r"펌웨어|업데이트|초기|처음|빠른|설치|안내|정보|알림|화면|과정|설정|표시|나타나|나올|뜨면|"
    r"모델|기종|대상|단계|절차|조작|방법|작업|적용|해당|대해서|비교|여부|필요|대응|동일|같|"
    r"어떻게|무엇|어떤|어디|뭘|해야|하면|하는|할|해요|입니까|습니까|나요|가요|니까|됩니다|되|"
    r"하|한|인지|있는지|지|알려|주세요|주십시오|설명|해|두|둘|다|다른|각각|모두|에도|에서|"
    r"에는|에|의|이|그|가|은|는|을|를|와|과|도|만|때|면|중|및|서|지요|요|[\s.,?!·/()\[\]:]"
)
_CITATION = re.compile(r"\[((?:QSG|BRO|MAN)-[^\]\s]+#p\d+#\d+)\]")


@dataclass(frozen=True)
class SetupAlert:
    source: str
    instruction: str
    verb: str
    included: tuple[str, ...]
    excluded: tuple[str, ...]

    def render(self):
        citation = f"[{self.source}]"
        lines = [f"{model}: {self.instruction} {citation}" for model in self.included]
        lines.extend(f"{model}: 이 펌웨어 알림 설정 단계는 적용되지 않습니다. {citation}"
                     for model in self.excluded)
        return "\n".join(lines)

    def complete(self, text):
        if set(_CITATION.findall(text)) != {self.source}:
            return False
        plain = _CITATION.sub("", text).replace("**", "")
        if re.search(r"다운로드|재시작|재부팅|전원|최신\s*버전|버튼|주기|자동\s*(?:설치|업데이트)|"
                     r"미지원|지원하지|지원되지|할\s*수\s*없|기능|두\s*모델\s*모두", plain):
            return False
        actions, exclusions = set(), set()
        for line in re.split(r"[.\n]", plain):
            action = re.search(rf"펌웨어\s*설정[을를]?\s*{self.verb}(?:하십시오|하세요|합니다|해야\s*합니다)", line)
            if action:
                subjects = re.findall(_CODE, line[:action.start()])
                if subjects and not set(subjects) <= set(self.included):
                    return False
                actions.update(subjects or (self.included if len(self.included) == 1 else ()))
            for negative in re.finditer(r"(?:적용되지|해당되지|해당하지)\s*않", line):
                prefix = line[:negative.start()]
                subjects = re.findall(_CODE, prefix)
                if not subjects or subjects[-1] not in self.excluded or "단계" not in prefix:
                    return False
                exclusions.add(subjects[-1])
        return actions == set(self.included) and exclusions == set(self.excluded)


def certify(question, models, chunks):
    if (not question or not models or "펌웨어" not in question or "업데이트" not in question
            or not re.search(r"(?:정보|알림|안내)\s*화면", question)):
        return None
    scope = recognition(question)
    if not scope.safe_to_apply or scope.targets != tuple(models):
        return None
    remainder = scope.normalized_query
    for model in models:
        remainder = remainder.replace(model, "")
    if _REQUEST_WORDS.sub("", remainder):
        return None
    guides = {doc["document_id"]: doc for doc in metadata()["documents"]
              if doc.get("kind") == "qsg" and set(models) <= set(doc["target_models"])}
    matches = []
    for chunk in chunks:
        guide = guides.get(chunk.document_id)
        if (not guide or chunk.version != guide["version"] or chunk.source_url != guide["source_url"]
                or not (chunk.section or "").endswith("펌웨어 업데이트 알림 설정")
                or chunk.chunk_type not in ("text", "procedure")):
            continue
        match = _STEP.fullmatch(" ".join(chunk.text.split()))
        if not match:
            return None
        owners = set(re.findall(_CODE, match["owners"]))
        if owners.intersection(guide["target_models"]) != set(chunk.applicable_models):
            return None
        included = tuple(m for m in models if m in owners)
        if not included or not all(_eligible(chunk, m) for m in included):
            return None
        matches.append(SetupAlert(chunk.chunk_id, match["instruction"], match["verb"], included,
                                  tuple(m for m in models if m not in owners)))
    return matches[0] if len(matches) == 1 else None
