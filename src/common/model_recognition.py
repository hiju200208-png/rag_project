"""Experimental, boundary-aware model recognition. No production routing changes."""
from __future__ import annotations

import re
from dataclasses import dataclass

# ASCII boundaries allow Korean particles immediately after a model code.
# Never recognize a shorter suffix inside a longer or hyphenated identifier.
_MENTION = re.compile(
    r"(?<![A-Za-z0-9_-])(?:(?P<family>DCP|MFC|HL)[ \t-]*)?"
    r"(?P<series>[A-Z])[ \t-]*(?P<number>[0-9]{3,4})(?P<suffix>[A-Z0-9]*(?:[-_][A-Z0-9]+)*)"
    r"(?![A-Za-z0-9_-])",
    re.IGNORECASE | re.ASCII,
)


def _unique(items: list[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(items))


@dataclass(frozen=True)
class ModelRecognition:
    targets: tuple[str, ...]
    outside: tuple[str, ...]
    unknown: tuple[str, ...]
    ambiguous: tuple[str, ...]
    incomplete: tuple[str, ...]
    normalized_query: str

    @property
    def safe_to_apply(self) -> bool:
        return bool(self.targets) and not (
            self.outside or self.unknown or self.ambiguous or self.incomplete
        )

    @property
    def rerank_eligible(self) -> bool:
        """Candidate policy only; actual C routing remains unchanged."""
        return self.safe_to_apply and len(self.targets) == 1


def recognize(
    question: str,
    *,
    target_codes: list[str] | None = None,
    outside_codes: list[str] | None = None,
    allow_short: bool = True,
) -> ModelRecognition:
    """Resolve exact full codes or unique complete suffixes across BOTH catalogs.

    Unknown, incomplete or ambiguous mentions never produce an experimental
    routing decision. No fuzzy matching, inferred model or index changes.
    """
    if target_codes is None or outside_codes is None:
        from .config import out_of_scope_model_codes, target_model_codes

        if target_codes is None:
            target_codes = target_model_codes()
        if outside_codes is None:
            outside_codes = out_of_scope_model_codes()

    target_set, outside_set = set(target_codes), set(outside_codes)
    codes = _unique(target_codes + outside_codes)
    full = {code.upper(): code for code in codes}
    by_suffix: dict[str, list[str]] = {}
    for code in codes:
        by_suffix.setdefault(code.split("-", 1)[1].upper(), []).append(code)

    targets: list[str] = []
    outside: list[str] = []
    unknown: list[str] = []
    ambiguous: list[str] = []
    incomplete: list[str] = []
    edits: list[tuple[int, int, str]] = []
    for match in _MENTION.finditer(question):
        family, series, number, suffix = match.groups()
        series, suffix = series.upper(), suffix.upper()
        # Bare unrelated identifiers such as A400 are not model mentions.
        if family is None and series not in {"T", "L"}:
            continue
        tail = f"{series}{number}{suffix}"
        key = f"{family.upper()}-{tail}" if family else tail
        if not suffix:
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
        if code in outside_set:
            outside.append(code)
        else:
            targets.append(code)
        edits.append((match.start(), match.end(), code))

    # Never partially rewrite a question with an unresolved/out-of-scope mention.
    normalized = question
    if targets and not (outside or unknown or ambiguous or incomplete):
        for start, end, code in reversed(edits):
            normalized = normalized[:start] + code + normalized[end:]
    return ModelRecognition(
        _unique(targets), _unique(outside), _unique(unknown),
        _unique(ambiguous), _unique(incomplete), normalized,
    )
