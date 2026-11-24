"""질문에서 모델 코드 추출 (DCP-T830DW, dcp t830dw, T830DW 등). 한 질문에 여러 모델이 나올 수 있다.

검색(retrieval.base)·생성(generation.answer)·화면(ui.consult)이 모두 이 두 함수를 써서 같은 인식 정책을 공유한다.
본체는 model_recognition.recognize() — 경계 인식, 유일한 축약형만 확정, 불완전·모호·존재 불명은 확정하지 않음.
"""
from __future__ import annotations

from .model_recognition import ModelRecognition, recognize


def recognition(question: str) -> ModelRecognition:
    """상태까지 포함한 인식 결과 (unspecified·single·multiple·out_of_scope·incomplete·ambiguous·unknown·mixed)."""
    return recognize(question or "")


def extract(question: str) -> list[str]:
    """지정 10개 모델 중 질문에 확정적으로 나온 것 (질문 순서)."""
    return list(recognition(question).targets)


def extract_out_of_scope(question: str) -> list[str]:
    """설명서에는 있지만 범위 밖인 모델 → out_of_scope 상태 판정용."""
    return list(recognition(question).outside)
