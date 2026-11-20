"""configs/*.yaml 로더."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
CONFIG_DIR = ROOT / "configs"


@lru_cache
def load(name: str) -> dict:
    """load("models") -> configs/models.yaml 내용."""
    with open(CONFIG_DIR / f"{name}.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)


def target_model_codes() -> list[str]:
    return [m["code"] for m in load("models")["models"]]
