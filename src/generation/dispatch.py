"""Opt-in integration helper for bounded, audited generation. Not wired into answer.py.

An SDK timeout is a transport phase limit, not a hard wall-clock deadline.
No new retry is introduced. Callers decide whether an optional call should be
skipped or whether an initial budget failure becomes a timeout response.
"""
from __future__ import annotations

import math

from src.common import request_budget, usage_audit
from src.common.config import GENERATION


class GenerationBudgetExhausted(TimeoutError):
    """No SDK call was dispatched because the remaining local budget was too small."""


def dispatch_chat(client, *, phase: str, chunk_ids, rendered_context: str,
                  rendered_prompt: str, policy: str, compressed: bool | None,
                  reserve_s: float, minimum_s: float, **kwargs):
    """Send exactly the measured prompt using a request-local SDK option override.

    reserve_s and minimum_s are explicit caller policy, not hidden defaults.
    The existing cached client is not mutated. In a request budget, SDK retries
    are disabled so they cannot silently consume the reserved time.
    """
    if not all(type(v) in (int, float) and math.isfinite(v) and v >= 0 for v in (reserve_s, minimum_s)):
        raise ValueError("invalid dispatch budget")
    if "timeout" in kwargs or "messages" in kwargs or "max_retries" in kwargs:
        raise ValueError("transport and prompt options are owned by dispatch_chat")
    budget = request_budget.current()
    if budget is not None:
        timeout = budget.timeout_for(float(GENERATION["timeout_s"]),
                                     reserve_s=reserve_s, minimum_s=minimum_s)
        if timeout is None:
            raise GenerationBudgetExhausted(f"generation budget exhausted: {phase}")
        client = client.with_options(timeout=timeout, max_retries=0)
    return usage_audit.generation_call(
        client.chat.completions.create, rendered_context=rendered_context,
        rendered_prompt=rendered_prompt, chunk_ids=chunk_ids, policy=policy,
        compressed=compressed, phase_name=phase, **kwargs,
    )
