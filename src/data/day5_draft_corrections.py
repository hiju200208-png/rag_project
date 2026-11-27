"""Apply pinned, unapproved reviewer corrections without rewriting source atoms."""
from __future__ import annotations

import hashlib
import json


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _canonical(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True).encode()


def apply_draft_corrections(sidecar, records, edges):
    """Only presentation fixes and explicit footnote scope; never approve facts."""
    if "draft_corrections" not in sidecar:
        return
    patch = sidecar["draft_corrections"]
    original = {k: v for k, v in sidecar.items() if k != "draft_corrections"}
    if (patch.get("schema") != "day5-draft-corrections-v1"
            or patch.get("semantic_approval") is not False
            or patch.get("production_enabled") is not False
            or patch.get("original_bindings_sha256") != _sha(_canonical(original))
            or not isinstance(patch.get("review_reference"), str)
            or not patch["review_reference"].strip()):
        raise ValueError("invalid draft correction provenance")
    roots = {r["record_id"]: r for r in records if r["content_type"] == "table_cell"}
    atoms = {b["atom_id"]: b["atom"] for b in original["atom_bindings"]}
    notes = {r["record_id"]: r for r in records if r["content_type"] == "footnote"}
    links = {(e["from_record_id"], e["to_record_id"]): e for e in edges}
    fields = {"value_text", "unit", "condition_text", "item_path"}
    seen = set()
    for edit in patch["record_edits"]:
        rid = edit["record_id"]
        before, after = edit["before"], edit["after"]
        if (rid in seen or rid not in roots or rid not in atoms
                or not before or before.keys() != after.keys() or not set(before) <= fields):
            raise ValueError("invalid draft record correction")
        seen.add(rid)
        root, atom = roots[rid], atoms[rid]
        if any(root[k] != v or after[k] == v for k, v in before.items()):
            raise ValueError("draft correction precondition mismatch")
        if "value_text" in after:
            qualifier, source = atom["qualifier"].strip(), atom["value"].strip()
            if (not qualifier or before["value_text"] != qualifier + " " + source
                    or after["value_text"] != source or qualifier not in source):
                raise ValueError("draft correction must preserve source value")
        if "unit" in after:
            if (after["unit"] is not None or not isinstance(before["unit"], str)
                    or not before["unit"] or before["unit"] not in root["value_text"]):
                raise ValueError("draft correction must preserve embedded unit")
        if "condition_text" in after:
            a, b = before["condition_text"], after["condition_text"]
            if (not isinstance(a, str) or not isinstance(b, str) or not b.strip()
                    or "".join(a.split()) != "".join(b.split())):
                raise ValueError("draft correction must preserve condition")
        if "item_path" in after:
            a, b = before["item_path"], after["item_path"]
            if (not isinstance(a, list) or not isinstance(b, list) or not a
                    or len(a) != len(b) or any(not isinstance(x, str) or not isinstance(y, str)
                    or not y.strip() or "".join(x.split()) != "".join(y.split())
                    for x, y in zip(a, b, strict=True))):
                raise ValueError("draft correction must preserve item path")
            for (src, dst), link in links.items():
                if src == rid and link["relation_type"] == "has_footnote":
                    if dst not in notes or notes[dst]["item_path"] != a:
                        raise ValueError("draft correction note item path mismatch")
                    notes[dst]["item_path"] = list(b)
        root.update(after)
    seen = set()
    for scope in patch["note_scopes"]:
        key = (scope["from_record_id"], scope["to_record_id"])
        target = scope["applies_to"]
        if (key in seen or key not in links or key[0] not in roots or key[1] not in notes
                or links[key]["relation_type"] != "has_footnote"
                or scope["footnote_label"] != notes[key[1]]["footnote_label"]
                or (target is not None and (not isinstance(target, str) or not target.strip()
                    or target not in roots[key[0]]["value_text"]))):
            raise ValueError("invalid draft footnote scope")
        seen.add(key)
        links[key]["applies_to"] = target
