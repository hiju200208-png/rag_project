"""답변 로그(③) 기록. 실패·타임아웃도 지우지 않고 줄을 추가한다."""
from __future__ import annotations

from src.common.config import RESULTS_DIR
from src.common.schemas import AnswerLog


def append(log: AnswerLog) -> None:
    path = RESULTS_DIR / f"{log.run_id}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(log.model_dump_json() + "\n")
