"""Compare two equal-duration trials using average power rows and their measurement notes."""
from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction

from src.common.config import target_model_codes
from src.common.model_codes import recognition
from src.generation import claim_recovery, derived_reasoning as derived


_MODE = rf"(?:일반\s*(?:인쇄|복사)|{derived._MODE})"
_TRIALS = re.compile(
    rf"(?P<model>{derived._MODEL})(?:로|에서|의)\s*(?P<first>{_MODE})\s*(?:모드)?\s*"
    rf"(?:와|과|및|,)\s*(?P<second>{_MODE})\s*(?:모드)?(?:를|을)?\s*(?:각각\s*)?"
    rf"(?P<duration>{derived._N})\s*(?P<time>분|시간|초)씩\s*"
    r"(?:시험|테스트|작동|운전)(?:합니다|한다|시킵니다)\s*[.,]\s*")
_ASSUME = re.compile(
    rf"(?P<temp>{derived._N})\s*°\s*C에서\s*(?:(?:설명서|사양표)(?:의|에\s*나온)\s*)?"
    r"평균\s*소비\s*전력(?:이|은)?\s*(?:(?:각\s*)?(?:시험|모드)\s*(?:내내|동안)\s*)?"
    r"일정하다(?:고\s*가정하면|면)\s*[, ]\s*")
_OUTPUT = re.compile(
    r"(?:(?:두|각)\s*(?:시험|모드)(?:의|별)?\s*|각각의\s*)?전력량\s*(?:을|과|및)?\s*"
    r"(?:각각\s*)?(?:구한\s*(?:뒤|후)\s*[,，]?\s*)?"
    r"(?:(?:두\s*)?(?:시험|모드)(?:의)?\s*)?(?:합계|총합)\s*(?:와|과|,|및)\s*"
    r"(?:(?:시험|모드)\s*간\s*)?차이(?:를|는|가)?\s*(?P<unit>kWh|Wh)(?:로|로는|\s*단위로)\s*"
    r"(?:알려|계산해|구해|적어)\s*(?:주세요|줘)\s*[.?!？]?\s*")
_METER = re.compile(
    r"(?:이|그)\s*(?:계산값|추정값)(?:을|이|으로)?\s*"
    r"(?:(?:우리\s*)?(?:사무실|현장)에서\s*)?(?:계량기로\s*측정한\s*)?"
    r"실제\s*(?:사용량|전력량|계량값)(?:이라고|으로)?\s*확정할\s*수\s*(?:있을까요|있나요|있습니까)\s*[?？.]?")
_VARIABLE = r"소비\s*전력은\s*사용\s*환경에\s*따라\s*(?:약간씩\s*)?다릅니다"
_MEASUREMENT = re.compile(
    r"(?:제품이\s*ENERGY STAR\s*Ver\.\s*\d+(?:\.\d+)?\s*테스트\s*방법과\s*동일한\s*"
    r"네트워크\s*연결을\s*사용하여\s*연결된\s*경우\s*측정|"
    r"IEC\s*\d+(?:\s*Edition\s*\d+(?:\.\d+)?)?에\s*따라\s*측정|" + _VARIABLE + r")\.?")


@dataclass(frozen=True)
class Trial:
    model: str
    modes: tuple[str, str]
    duration: Decimal
    time_unit: str
    temperature: Decimal
    energy_unit: str
    meter: bool


@dataclass(frozen=True)
class Operand:
    label: str
    watts: Decimal
    approximate: bool
    source: str
    notes: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class Proof:
    lines: tuple[str, ...]
    ids: tuple[str, ...]


def _parse(question, models):
    if not question or "전력량" not in question or "차이" not in question or len(models or ()) != 1:
        return None
    rec = recognition(question)
    if not rec.safe_to_apply or tuple(models) != rec.targets:
        return None
    q = rec.normalized_query.strip()
    trial = _TRIALS.match(q)
    if trial:
        condition = _ASSUME.match(q, trial.end())
        end = condition.end() if condition else 0
    else:
        condition = _ASSUME.match(q)
        trial = _TRIALS.match(q, condition.end()) if condition else None
        end = trial.end() if trial else 0
    if not trial or not condition or trial["model"] != models[0]:
        return None
    output = _OUTPUT.match(q, end)
    if not output:
        return None
    tail = q[output.end():].strip()
    if tail and not _METER.fullmatch(tail):
        return None
    modes = tuple(derived._mode(re.sub(r"^일반\s*", "", trial[key])) for key in ("first", "second"))
    duration = Decimal(trial["duration"])
    if modes[0] == modes[1] or duration <= 0:
        return None
    return Trial(models[0], modes, duration, trial["time"], Decimal(condition["temp"]), output["unit"], bool(tail))


def _operands(trial, chunks):
    found = {}
    for c in chunks:
        if c.chunk_type != "table_row" or derived._section(c) != "일반 사양" or trial.model not in c.applicable_models:
            continue
        for line in c.text.splitlines():
            h = derived._POWER_HEAD.match(line.strip())
            if not h:
                continue
            tail = line.strip()[h.end():]
            label = re.match(derived._MODE, tail)
            if not label or derived._mode(label[0]) not in trial.modes:
                continue
            m = derived._POWER_VALUE.fullmatch(tail)
            if (not m or "(평균)" not in h[0].replace(" ", "") or not derived._eligible(c, trial.model)
                    or c.pdf_page < 1 or not c.document_id.startswith("MAN-")
                    or not re.fullmatch(claim_recovery._ID, c.chunk_id) or m["unit"] not in {"W", "kW"}):
                return None
            for listing in filter(None, (h["models"], m["models"])):
                listed = set(re.findall(derived._MODEL, listing)) & set(target_model_codes())
                if listed != set(c.applicable_models) or trial.model not in listed:
                    return None
            if not m["condition"] or Decimal(re.match(derived._N, m["condition"])[0]) != trial.temperature:
                return None
            refs = (h["notes"] or "").split() + (m["notes"] or "").split()
            notes = derived._notes(c, refs, trial.model, chunks)
            if notes is None or any(not _MEASUREMENT.fullmatch(note) for note, _ in notes):
                return None
            value = Decimal(m["value"]) * (1000 if m["unit"] == "kW" else 1)
            op = Operand(m["mode"], value, bool(m["approx"]), c.chunk_id, notes)
            mode = derived._mode(op.label)
            if value <= 0 or found.setdefault(mode, op) != op:
                return None
    if set(found) == set(trial.modes):
        return [found[m] for m in trial.modes]
    return None


def _number(value):
    """Show an exact fraction when converting time would otherwise require rounding."""
    rest = value.denominator
    for factor in (2, 5):
        while rest % factor == 0:
            rest //= factor
    return derived._fmt(Decimal(value.numerator) / value.denominator) if rest == 1 else str(value)


def certify(question, models, chunks):
    trial = _parse(question, models)
    if not trial:
        return None
    chunks = tuple(chunks)
    by_id = {c.chunk_id: c for c in chunks}
    if any(by_id[c.chunk_id] != c for c in chunks):
        return None
    ops = _operands(trial, chunks)
    if not ops:
        return None
    if len({by_id[op.source].document_id for op in ops}) != 1:
        return None
    hours = Fraction(trial.duration) / {"시간": 1, "분": 60, "초": 3600}[trial.time_unit]
    divisor = 1000 if trial.energy_unit == "kWh" else 1
    energies = [Fraction(op.watts) * hours / divisor for op in ops]
    ids = tuple(dict.fromkeys(i for op in ops for i in [op.source, *(nid for _, nid in op.notes)]))
    if len(ids) > 5 or any(not re.fullmatch(claim_recovery._ID, i) for i in ids):
        return None
    cites = derived._cites(ids)
    lines = []
    for op, energy in zip(ops, energies):
        approx = "약 " if op.approximate else ""
        lines.append(f"{trial.model}의 {op.label} 시 {trial.temperature} °C 평균 소비 전력 "
                     f"{approx}{op.watts:f} W로 {_number(hours)}시간 작동하면 전력량은 "
                     f"{approx}{_number(energy)} {trial.energy_unit}입니다. [{op.source}]")
    approx = "약 " if any(op.approximate for op in ops) else ""
    smaller = ops[energies.index(min(energies))].label
    diff = abs(energies[0] - energies[1])
    difference = (f"{smaller}의 전력량이 {approx}{_number(diff)} {trial.energy_unit} 적습니다"
                  if diff else f"차이는 0 {trial.energy_unit}입니다")
    lines.append(f"두 시험의 합계는 {approx}{_number(sum(energies))} {trial.energy_unit}이고, {difference}. {cites}")
    for note, nid in dict.fromkeys(n for op in ops for n in op.notes):
        lines.append(f"측정 조건은 다음과 같습니다. {note} [{nid}]")
    if trial.meter:
        note_ids = {nid for op in ops for _, nid in op.notes}
        varies = any(re.search(r"(?<!\S)\d+\s+" + _VARIABLE + r"\.(?=\s|$)", by_id[nid].text)
                     for nid in note_ids)
        reason = "소비 전력은 사용 환경에 따라 달라집니다. " if varies else ""
        lines.append(f"{reason}일정한 평균 소비 전력을 가정한 추정치이므로 "
                     f"실제 사용량은 현장에서 계량기로 측정해야 합니다. {cites}")
    return Proof(tuple(lines), ids)


def extend(question, models, ranked, chunks, store, cap):
    """Append referenced notes only when a complete proof also uses the selected rows."""
    out = list(chunks)
    if len(out) >= cap or not _parse(question, models):
        return out
    pool = tuple(out) + tuple(ranked)
    proof = certify(question, models, pool)
    if not proof:
        return out
    have = {c.chunk_id for c in out}
    lookup = {c.chunk_id: c for c in pool}
    missing = [lookup[i] for i in proof.ids if i not in have]
    if len(out) + len(missing) <= cap and all(c.chunk_type in {"footnote", "text"} for c in missing):
        out.extend(missing)
    return out
