"""질문별 원본 로그 기록. 실패·타임아웃도 지우지 않고 남긴다."""
from __future__ import annotations

from pathlib import Path

from .schemas import RunLog


def append(log: RunLog, log_dir: str | Path = "experiments/logs") -> None:
    path = Path(log_dir) / f"{log.run_id}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(log.model_dump_json() + "\n")
