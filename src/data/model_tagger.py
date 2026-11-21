"""청크의 applicable_models(적용 모델)를 정한다.

설명서가 적용 모델을 알려 주는 방법은 두 가지다 (2026-11-21 조사).
1. 쪽 제목 바로 아래 "관련 모델: DCP-T830DW/DCP-T835DW/…" 줄 → 그 주제 전체에 적용
   (잉크젯 126곳, 레이저 226곳)
2. 주제 안의 모델군 제목(글자 크기 12.5, 예: 잉크젯 320쪽 하단 "DCP-T830DW/DCP-T835DW")
   → 다음 모델군 제목이나 다음 주제 전까지 적용

규칙 (v1)
- 두 정보가 모두 있으면 둘 다에 들어 있는 모델만, 하나만 있으면 그것만, 둘 다 없으면 문서의 지정 모델 5개 전부.
- 지정 10개 모델만 남긴다. 남는 모델이 없으면(범위 밖 모델 전용 구간) 빈 목록 → 청크를 만들지 않는다.

아직 반영하지 않은 것 (Day 3): 본문 중간의 "(DCP-T830DW/DCP-T835DW)" 같은 괄호 범위,
사양표 칸 안의 모델 목록, 각주의 "~모델만" 문구. 지금은 본문에 그대로 남겨 둔다.
"""
from __future__ import annotations

import re

from src.common.config import metadata

MODEL_CODE = re.compile(r"(?:DCP|MFC|HL)-[A-Z0-9]+")


def models_in(text: str) -> list[str]:
    """문자열에 나온 모델 코드 (MFC-L2880DWXL은 MFC-L2880DW와 따로 잡힌다)."""
    return MODEL_CODE.findall(text)


def document_targets(document_id: str) -> list[str]:
    doc = next(d for d in metadata()["documents"] if d["document_id"] == document_id)
    return doc["target_models"]


def applicable_models(document_id: str, related: str | None, model_heading: str | None) -> list[str]:
    """related: "관련 모델:" 줄, model_heading: 모델군 제목. 없으면 None."""
    allowed = set(document_targets(document_id))
    for scope in (related, model_heading):
        if scope is not None:
            allowed &= set(models_in(scope))
    return [code for code in document_targets(document_id) if code in allowed]  # 문서의 모델 순서 유지