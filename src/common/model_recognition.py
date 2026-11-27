"""질문 속 모델명 인식 (경계 인식 + 축약형 + 상태). model_codes.extract/extract_out_of_scope의 본체.

experiment/retrieval-v2(0618b4a)의 후보를 가져와 아래를 고쳐 정식 경로에 연결했다 (B03).
- 정식 코드(DCP-T830DW), 대소문자·공백·하이픈 변형(dcp t830dw, DCP - T830DW)을 같은 코드로 본다.
- 모델군 접두어 없는 축약형(T830DW, L2885DW)은 지정 10종 + 범위 밖 카탈로그 전체에서 **유일한 완전 접미부**일 때만 확정.
- 더 긴/접두사 붙은 식별자(DCP-T830DWXL, XDCP-T830DW, DCP-T830DW-XL) 안의 짧은 정식 코드는 인식하지 않는다.
  (기존 model_codes는 질문 전체에서 기호를 지운 뒤 부분 문자열로 찾아 이것들을 DCP-T830DW로 잘못 인식했다.)
- 불완전(T830, DCP-T830)·존재 불명(DCP-T999DW, MFC-T830DW)·모호(카탈로그 접미부 충돌)는 추측하지 않고 상태로만 남긴다.
- 접두어 없는 축약형은 시리즈 글자와 숫자가 붙어 있어야 한다 ("용지 T 100매" 같은 문장을 모델로 보지 않음).

카탈로그는 data/metadata.json(config.target_model_codes·out_of_scope_model_codes)에서만 읽는다. 모델 특성은 하드코딩하지 않는다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

# ASCII 경계: 한국어 조사가 바로 붙어도 잡고("T830DW는"), 더 긴 식별자 안의 일부는 잡지 않는다.
_MENTION = re.compile(
    r"(?<![A-Za-z0-9_-])(?:(?P<family>DCP|MFC|HL)[ \t-]*)?"
    r"(?P<series>[A-Z])(?P<gap>[ \t-]*)(?P<number>[0-9]{3,4})(?P<suffix>[A-Z0-9]*(?:[-_][A-Z0-9]+)*)"
    r"(?![A-Za-z0-9_-])",
    re.IGNORECASE | re.ASCII,
)

# 상태 (B03-06). 생성·화면은 targets/outside만 확정값으로 쓰고, 나머지는 '확인되지 않은 언급'으로만 다룬다.
STATUS_NONE = "unspecified"          # 모델 언급 없음
STATUS_SINGLE = "single"             # 지정 모델 정확히 1개
STATUS_MULTIPLE = "multiple"         # 지정 모델 2개 이상 (비교)
STATUS_OUT_OF_SCOPE = "out_of_scope"  # 범위 밖 카탈로그 모델만
STATUS_INCOMPLETE = "incomplete"     # T830, DCP-T830 (접미부 없음)
STATUS_AMBIGUOUS = "ambiguous"       # 축약형이 둘 이상 카탈로그 코드에 해당
STATUS_UNKNOWN = "unknown"           # 모델명 형태지만 카탈로그에 없음 (존재 불명)
STATUS_MIXED = "mixed"               # 위 상태가 둘 이상 섞임 (예: 지정 모델 + 존재 불명 모델)


def _unique(items: list[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(items))


@dataclass(frozen=True)
class ModelRecognition:
    targets: tuple[str, ...]      # 확정된 지정 모델 (질문 순서, 중복 제거)
    outside: tuple[str, ...]      # 확정된 범위 밖 카탈로그 모델
    unknown: tuple[str, ...]      # 카탈로그에 없는 모델명 (원문 정규화 표기)
    ambiguous: tuple[str, ...]
    incomplete: tuple[str, ...]
    normalized_query: str         # 미해결 언급이 없을 때만 확정 모델을 정식 코드로 바꾼 질문. 아니면 원문 그대로
    short_forms: tuple[str, ...] = ()  # 축약형·비정식 표기로 확정된 코드 (로그·진단용)

    @property
    def unresolved(self) -> bool:
        return bool(self.unknown or self.ambiguous or self.incomplete)

    @property
    def status(self) -> str:
        kinds = [name for name, items in (
            (STATUS_SINGLE if len(self.targets) == 1 else STATUS_MULTIPLE, self.targets),
            (STATUS_OUT_OF_SCOPE, self.outside), (STATUS_UNKNOWN, self.unknown),
            (STATUS_AMBIGUOUS, self.ambiguous), (STATUS_INCOMPLETE, self.incomplete)) if items]
        if not kinds:
            return STATUS_NONE
        return kinds[0] if len(kinds) == 1 else STATUS_MIXED

    @property
    def safe_to_apply(self) -> bool:
        """확정 지정 모델만 있고 범위 밖·미해결 언급이 없음."""
        return bool(self.targets) and not (self.outside or self.unresolved)

    @property
    def rerank_eligible(self) -> bool:
        """후보 정책 (참고용). 실제 C 라우팅은 retrieval.base의 filter_models 개수로 정한다."""
        return self.safe_to_apply and len(self.targets) == 1


def recognize(question: str, *, target_codes: list[str] | None = None, outside_codes: list[str] | None = None,
              allow_short: bool = True) -> ModelRecognition:
    """정식 코드 또는 (지정+범위 밖) 전체 카탈로그에서 유일한 완전 축약 코드만 확정한다. 유사 매칭·추측 없음."""
    if target_codes is None or outside_codes is None:
        from .config import out_of_scope_model_codes, target_model_codes

        if target_codes is None:
            target_codes = target_model_codes()
        if outside_codes is None:
            outside_codes = out_of_scope_model_codes()

    target_set, outside_set = set(target_codes), set(outside_codes)
    codes = _unique(list(target_codes) + list(outside_codes))
    full = {code.upper(): code for code in codes}
    by_suffix: dict[str, list[str]] = {}
    for code in codes:
        by_suffix.setdefault(code.split("-", 1)[1].upper(), []).append(code)

    targets: list[str] = []
    outside: list[str] = []
    unknown: list[str] = []
    ambiguous: list[str] = []
    incomplete: list[str] = []
    short: list[str] = []
    edits: list[tuple[int, int, str]] = []
    for match in _MENTION.finditer(question or ""):
        family, series, gap, number, suffix = match.groups()
        series, suffix = series.upper(), suffix.upper()
        if family is None and (series not in {"T", "L"} or gap):
            # 접두어 없는 축약형은 T/L 시리즈이고 글자·숫자가 붙어 있을 때만 (A400·"T 100매"는 모델명이 아님)
            continue
        tail = f"{series}{number}{suffix}"
        key = f"{family.upper()}-{tail}" if family else tail
        if not suffix and not (family and key in full):
            incomplete.append(key)
            continue
        if family:
            choices = [full[key]] if key in full else []
        elif allow_short:
            choices = by_suffix.get(tail, [])
        else:
            incomplete.append(key)
            continue
        if not choices:
            unknown.append(key)
            continue
        if len(choices) != 1 or choices[0] in target_set & outside_set:
            ambiguous.append(key)
            continue
        code = choices[0]
        (outside if code in outside_set else targets).append(code)
        if match.group(0) != code:
            short.append(code)
        edits.append((match.start(), match.end(), code))

    # 범위 밖·미해결 언급이 섞인 질문은 일부만 고쳐 쓰지 않는다 (원문 유지)
    normalized = question
    if targets and not (outside or unknown or ambiguous or incomplete):
        for start, end, code in reversed(edits):
            normalized = normalized[:start] + code + normalized[end:]
    return ModelRecognition(_unique(targets), _unique(outside), _unique(unknown), _unique(ambiguous),
                            _unique(incomplete), normalized, _unique(short))
