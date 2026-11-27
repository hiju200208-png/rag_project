"""Offline Day-5 fact audit. The legacy scoreboard and agent never import this module.

Run: python -m src.evaluation.fact_audit --rubric RUBRIC.json --responses RUN.jsonl
The rubric is versioned and frozen separately from the evaluated public answers.
See docs/day5_fact_audit.md for the schema, local denominators and review limits.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from decimal import Decimal
from pathlib import Path

from src.common.config import EVIDENCE_SCORED
from src.evaluation import metrics

VERSION = "day5-facts-v2"
PASS = {"CORRECT", "SEMANTIC_MATCH"}
MODEL = re.compile(r"\b(?:MFC|DCP|HL)-[A-Z0-9]+\b", re.IGNORECASE | re.ASCII)
CITE = re.compile(r"\[([A-Z][A-Z0-9-]*#p\d+#[\w-]+)\]", re.ASCII | re.IGNORECASE)
PARTS = re.compile(r"\n+|;|(?<=[.!?。])\s+")
NEG = re.compile(
    r"지원하지\s*않|되지\s*않|하지\s*않|아니(?:다|라|며|고|었)|아닙|아님|미지원|불가|할\s*수\s*없|\bnot\b",
    re.IGNORECASE,
)
REFUSE = re.compile(r"(?:확인|답변|판단|알|결정|특정)\s*(?:할\s*)?수\s*없|근거가\s*없|정보가\s*없|확인되지")
PREDICATE = re.compile(
    r"습니다|입니다|합니다|됩니다|세요|시오|하십시오|한다|이다|된다|없다|있다|않다|임\b|함\b|음\b|(?<![a-z])(?:is|are|supports?|uses?)\b",
    re.IGNORECASE,
)
NUMBER = r"[+-]?(?:\d+(?:\.\d+)?)"
EDGES = r"[\dA-Za-z.,+\-]"


def _strings(values):
    return isinstance(values, list) and bool(values) and all(isinstance(s, str) and s.strip() for s in values)


def _validate(fact):
    """Catch rubric typos before processing the first response."""
    allowed = {
        "id",
        "model",
        "subjects",
        "requires",
        "accept",
        "reject",
        "quantity",
        "source_ids",
        "review_reason",
    }
    if (
        not isinstance(fact, dict)
        or set(fact) - allowed
        or not isinstance(fact.get("id"), str)
        or not fact["id"].strip()
    ):
        raise ValueError("invalid fact or unknown fact field")
    if "review_reason" in fact and (
        not isinstance(fact["review_reason"], str) or not fact["review_reason"].strip()
    ):
        raise ValueError("review_reason must be nonempty")
    if "model" in fact and (not isinstance(fact["model"], str) or not MODEL.fullmatch(fact["model"])):
        raise ValueError("invalid model scope")
    for key in ("subjects", "accept", "reject", "source_ids"):
        if key in fact and not _strings(fact[key]):
            raise ValueError(f"invalid {key}")
    if "source_ids" in fact and not all(CITE.fullmatch(f"[{cid}]") for cid in fact["source_ids"]):
        raise ValueError("expected reviewed chunk IDs")
    if not isinstance(fact.get("requires", []), list) or not all(
        _strings(v) for v in fact.get("requires", [])
    ):
        raise ValueError("requires must be a list of alternative groups")
    if "review_reason" in fact:
        return
    if ("accept" in fact) == ("quantity" in fact):
        raise ValueError("provide exactly one of accept or quantity")
    if "quantity" in fact:
        q = fact["quantity"]
        if (
            not isinstance(q, dict)
            or not {"values", "units"} <= set(q) <= {"values", "units", "allowed_choices"}
            or not _strings(q["units"])
        ):
            raise ValueError("quantity needs values and equivalent units")
        vals = q["values"]
        if not _strings(vals) or len(vals) not in (1, 2) or not all(re.fullmatch(NUMBER, v) for v in vals):
            raise ValueError("invalid numeric fact")
        if len(vals) == 2 and Decimal(vals[0]) >= Decimal(vals[1]):
            raise ValueError("range must increase")
        if "allowed_choices" in q:
            choices = q["allowed_choices"]
            if (
                len(vals) != 1
                or not _strings(choices)
                or not all(re.fullmatch(NUMBER, x) for x in choices)
                or Decimal(vals[0]) not in set(map(Decimal, choices))
            ):
                raise ValueError("allowed_choices must include the expected scalar")


def _normal(text):
    text = metrics._equivalent_text(text).replace("**", "")
    return re.sub(r"\b(MFC|DCP|HL)[‐‑‒–—−](?=[A-Z0-9])", r"\1-", text, flags=re.IGNORECASE).strip()


def _any(text, alternatives):
    return any(metrics._fact_matches(text.lower(), _normal(term).lower()) for term in alternatives)


def _quantity(text, spec):
    """Check complete scalars/ranges and their unit; never use a range endpoint as a scalar."""
    units = "|".join(re.escape(_normal(u)) for u in sorted(spec["units"], key=len, reverse=True))
    u = rf"(?:{units})(?![A-Za-z0-9/²³])"
    # Other dimensions and powers cannot be read as the expected unit. Preserve case for SI prefixes.
    start = rf"(?<!{EDGES})(?P<a>{NUMBER})(?![\d.]|,\d)"
    tail = rf"(?P<b>{NUMBER})(?![\d.]|,\d)"
    sep = r"(?:~|∼|–|—|-|부터|에서)"
    interval = re.compile(rf"{start}\s*(?:{u})?\s*{sep}\s*{tail}\s*{u}")
    ranges = [tuple(Decimal(m[k]) for k in ("a", "b")) for m in interval.finditer(text)]
    remaining = interval.sub(" ", text)
    if re.search(rf"{NUMBER}\s*(?:[A-Za-z°²³/]+|[가-힣]{{1,4}})?\s*{sep}\s*{NUMBER}", remaining):
        return "REVIEW_REQUIRED"  # mixed/unknown units within a range
    scalar_matches = list(re.finditer(rf"{start}\s*{u}", remaining))
    # A one-sided or open interval cannot establish equality. More complex
    # bounds require an explicit reviewed textual fact or manual adjudication.
    for m in scalar_matches:
        pre = remaining[: m.start()].rstrip()
        post = remaining[m.end() :].lstrip()
        if re.search(r"(?:최대|최소|적어도|많아도|[<>≤≥])$", pre) or re.match(
            r"(?:이상|이하|초과|미만|이내)", post
        ):
            return "REVIEW_REQUIRED"
    scalars = [Decimal(m["a"]) for m in scalar_matches]
    target = tuple(Decimal(v) for v in spec["values"])
    observed = set(ranges) | {(v,) for v in scalars}
    if observed == {target}:
        return "CORRECT"
    if "allowed_choices" in spec and not ranges and target in observed:
        allowed = set(map(Decimal, spec["allowed_choices"]))
        if set(scalars) <= allowed:
            return "CORRECT"
    if target in observed:
        return "REVIEW_REQUIRED"  # may be two quantities with different roles in this clause
    return "WRONG_VALUE" if re.search(NUMBER, MODEL.sub("", text)) else "MISSING"


def _sentences(answer, question):
    """Associate trailing citations with their own sentence, not with every claim on that line."""
    # Strip a complete echoed prompt before splitting its declarative premise from its question.
    # Keep a genuine answer after an echoed question, including short labeled measurements.
    echoed = r"\s+".join(re.escape(word) for word in question.split())
    answer = re.sub(r"^\s*(?:질문\s*[:：]\s*)?" + echoed, "", answer, count=1, flags=re.IGNORECASE)
    plain = CITE.sub("", answer).strip()
    parts = [p.strip() for p in re.split(r"\s+/\s+|\s*\|\s*|(?<!\d)[,，]\s*|\n+", plain) if p.strip()]
    if len(parts) > 1 and not any(
        re.search(r"[=:：]|니다|세요|시오|한다|된다|이다|없다|있다|않다|[은는을를]\s+\S|\b(?:is|are|supports?|uses?)\b", p, re.I)
        for p in parts
    ):
        # Short noun endings such as -음/임 also occur in menu names. A list of them is not an assertion.
        return []
    result = []
    for line in answer.splitlines():
        cid = r"\[[A-Z][A-Z0-9-]*#p\d+#[\w-]+\]"
        # Common SDK form: "First sentence. [row1] Second sentence. [row2]".
        line = re.sub(rf"([.!?。])\s*((?:{cid}[ \t]*)+)", lambda m: " " + m[2].strip() + m[1] + " ", line)
        for part in PARTS.split(line):
            text = re.sub(r"^[-*•]\s+", "", _normal(CITE.sub("", part)))
            if not text or text.endswith(("?", "？")) or text.rstrip(".") == _normal(question).rstrip("?."):
                continue
            result.append((text, CITE.findall(part)))
    return result


def _judge(fact, sentences, question_models):
    scoped_model = fact.get("model", "").upper()
    positives, findings, sources = [], [], set()
    for text, cited in sentences:
        explicit = {m.upper() for m in MODEL.findall(text)}
        scope = explicit or question_models
        subjects = fact.get("subjects")
        if subjects and not _any(text, subjects):
            continue
        if "quantity" in fact:
            verdict = _quantity(text, fact["quantity"])
            if verdict in PASS and NEG.search(text):
                verdict = (
                    "CONTRADICTED" if re.search(r"(?:아닙|아니라|not\b)", text, re.IGNORECASE) else "REVIEW_REQUIRED"
                )
        else:
            aliases = fact["accept"]
            verdict = "MISSING"
            matched = [a for a in aliases if _any(text, [a])]
            if matched:
                verdict = "CORRECT" if aliases[0] in matched else "SEMANTIC_MATCH"
                # A negative Gold is allowed; a bare positive hit in a negation is not sufficient.
                if NEG.search(text) and not any(NEG.search(a) for a in matched):
                    verdict = "REVIEW_REQUIRED"
        if fact.get("reject") and _any(text, fact["reject"]):
            verdict = "CONTRADICTED"
        if scoped_model and scope != {scoped_model}:
            if verdict in PASS:
                findings.append("WRONG_MODEL" if len(scope) == 1 else "REVIEW_REQUIRED")
            continue
        # A numeral on an unrelated line is not an assertion of this fact.
        if not subjects and verdict == "WRONG_VALUE":
            continue
        if REFUSE.search(text):
            if subjects or verdict in PASS:
                findings.append("OVER_ABSTENTION")
            continue
        if verdict in PASS:
            if (
                re.search(r"또는|혹은|아니면|\bor\b", text, re.IGNORECASE)
                and "quantity" in fact
                and not fact["quantity"].get("allowed_choices")
            ):
                findings.append("REVIEW_REQUIRED")
                continue
            if not all(_any(text, group) for group in fact.get("requires", [])):
                findings.append("REVIEW_REQUIRED")
                continue
            # A labeled measurement with a parenthetical test condition is a meaningful statement.
            measurement_with_conditions = re.match(r"^[^:]{2,64}:\s*[^()]*\d[^()]*\([^)]+\)", text)
            if not (
                PREDICATE.search(text)
                or "=" in text
                or (subjects and ":" in text)
                or measurement_with_conditions
            ):
                simple_list = (
                    "/" in text or "," in text or any(text.strip(" .") == a for a in fact.get("accept", []))
                )
                findings.append("INVALID_RESPONSE" if simple_list else "REVIEW_REQUIRED")
                continue
            positives.append(verdict)
            sources.update(cited)
        elif verdict != "MISSING":
            findings.append(verdict)
    if positives:
        if any(state in {"WRONG_VALUE", "CONTRADICTED", "OVER_ABSTENTION"} for state in findings):
            return "CONTRADICTED", sources
        if "REVIEW_REQUIRED" in findings:
            return "REVIEW_REQUIRED", sources
        return ("CORRECT" if "CORRECT" in positives else "SEMANTIC_MATCH"), sources
    for state in (
        "CONTRADICTED",
        "REVIEW_REQUIRED",
        "OVER_ABSTENTION",
        "WRONG_VALUE",
        "WRONG_MODEL",
        "INVALID_RESPONSE",
    ):
        if state in findings:
            return state, sources
    return "MISSING", sources


def _citation(fact, state, supplied, response):
    required = set(fact.get("source_ids", []))
    if not required:
        return "UNANNOTATED"
    if state not in PASS:
        return "NO_ACCEPTED_CLAIM"
    pages = {
        (e.get("document_id"), e.get("pdf_page"))
        for e in (response.get("evidence") or [])[:EVIDENCE_SCORED]
        if isinstance(e, dict)
    }
    expected = [metrics.CHUNK_ID_PAGE.match(c) for c in required]
    if not all((m["doc"], int(m["page"])) in pages for m in expected):
        return "MISSING_PAGE"
    if not supplied:
        return "REVIEW_REQUIRED"  # page-level API evidence alone cannot identify the supporting row
    if not required <= supplied:
        return "WRONG_OR_MISSING_ROW"
    return "MATCHED_REVIEWED_ROWS" if required == supplied else "REVIEW_REQUIRED"


def _band(states):
    good = sum(s in PASS for s in states)
    review = states.count("REVIEW_REQUIRED")
    n = len(states)
    return {
        "accepted": good,
        "total": n,
        "review_required": review,
        "decided": n - review,
        "decided_only": good / (n - review) if n > review else None,
        "lower": good / n if n else None,
        "upper": (good + review) / n if n else None,
    }


def evaluate(rubric: dict, responses: list[dict]) -> dict:
    """Evaluate all scheduled IDs. Absent responses count as failures, duplicates/extra IDs are errors."""
    if rubric.get("version") not in {"day5-facts-v1", VERSION} or not rubric.get("items"):
        raise ValueError("unsupported or empty fact rubric")
    questions = rubric["items"]
    ids = [q["query_id"] for q in questions]
    log = {r["query_id"]: r for r in responses}
    if len(set(ids)) != len(ids) or len(log) != len(responses) or set(log) - set(ids):
        raise ValueError("duplicate or unexpected question IDs")
    outcomes, all_states, evidence_results = [], [], []
    for q in questions:
        facts = q.get("facts", [])
        if type(q["answerable"]) is not bool or q["answerable"] != bool(facts) or not q.get("question"):
            raise ValueError("answerable questions need explicit reviewed facts")
        for fact in facts:
            _validate(fact)
        if len({f["id"] for f in facts}) != len(facts):
            raise ValueError("duplicate fact IDs")
        row = log.get(q["query_id"], {"kind": "missing"})
        completed = (
            row.get("kind") == "ok"
            and not row.get("contract_fail")
            and type(row.get("abstained")) is bool
            and isinstance(row.get("answer"), str)
            and isinstance(row.get("evidence", []), list)
        )
        abstained = row.get("abstained") is True
        answer = row.get("answer") or ""
        clauses = _sentences(answer, q["question"]) if completed and not abstained else []
        models = {m.upper() for m in MODEL.findall(_normal(q["question"]))}
        judgments = []
        for f in facts:
            supplied = set()
            if not completed:
                state = "INVALID_RESPONSE"
            elif abstained:
                state = "OVER_ABSTENTION"
            elif not clauses:
                state = "INVALID_RESPONSE"
            elif "review_reason" in f:
                state = "REVIEW_REQUIRED"
            else:
                state, supplied = _judge(f, clauses, models)
            judgments.append({"id": f["id"], "state": state, "citation": _citation(f, state, supplied, row)})
        states = [j["state"] for j in judgments]
        all_states.extend(states)
        gold = q.get("gold_evidence")
        if facts and gold:
            evidence_results.append(
                metrics.evidence_score(row.get("evidence") or [], gold, q.get("evidence_match") == "all")
                if completed and not abstained
                else 0.0
            )
        outcomes.append(
            {
                "query_id": q["query_id"],
                "completed": completed,
                "facts": judgments,
                "fact_accuracy": _band(states),
                "unjust_refusal": bool(facts and completed and abstained),
                "correct_abstention": (completed and abstained and not row.get("evidence"))
                if not facts
                else None,
                "false_answer": not facts and completed and not abstained,
            }
        )
    n_answerable = sum(q["answerable"] for q in questions)
    return {
        "version": VERSION,
        "rubric_version": rubric["version"],
        "questions": len(ids),
        "responses": len(log),
        "answerable": n_answerable,
        "fact_accuracy": _band(all_states),
        "page_evidence_n": len(evidence_results),
        "page_evidence_accuracy": sum(evidence_results) / n_answerable
        if n_answerable and len(evidence_results) == n_answerable
        else None,
        "unjust_refusals": sum(r["unjust_refusal"] for r in outcomes),
        "false_answers": sum(r["false_answer"] for r in outcomes),
        "proper_abstentions": sum(r["correct_abstention"] is True for r in outcomes),
        "items": outcomes,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rubric", type=Path, required=True)
    parser.add_argument("--responses", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    rubric, log = args.rubric.read_bytes(), args.responses.read_bytes()
    result = evaluate(json.loads(rubric), [json.loads(line) for line in log.splitlines() if line.strip()])
    result.update(
        rubric_sha256=hashlib.sha256(rubric).hexdigest(), responses_sha256=hashlib.sha256(log).hexdigest()
    )
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
