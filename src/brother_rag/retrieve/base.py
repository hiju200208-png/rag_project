"""검색기 공통 인터페이스. A/B/C 모두 같은 형식으로 후보를 돌려준다."""
from __future__ import annotations

from typing import Protocol

from ..schemas import Candidate


class Retriever(Protocol):
    name: str

    def search(self, query: str, model_codes: list[str], top_k: int) -> list[Candidate]: ...
