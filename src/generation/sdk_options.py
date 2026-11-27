"""Options sent to the generation SDK. An unset effort uses the provider default."""
from __future__ import annotations


def generation_options(settings: dict, phase: str | None) -> dict:
    options = {}
    if settings.get("temperature") is not None:
        options["temperature"] = settings["temperature"]
    if settings.get("max_completion_tokens"):
        options["max_completion_tokens"] = int(settings["max_completion_tokens"])
    effort = settings.get("rev51_reasoning_effort")
    if phase == "initial" and effort not in (None, ""):
        if effort not in ("none", "low", "medium", "high"):
            raise ValueError("Unsupported RAG_REV51_REASONING_EFFORT")
        options["reasoning_effort"] = effort
    return options
