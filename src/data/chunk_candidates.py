"""Build separate source-derived chunk candidates without modifying the active corpus."""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

import pymupdf

from src.common.config import METADATA_PATH, ROOT
from src.common.schemas import Chunk
from src.data.chunk_qsg import MODEL_ONLY, _scope_of_title, _steps_columns
from src.data.model_tagger import models_in
from src.data.verify_sources import sha256
from src.retrieval.corpus import chunks_fingerprint, index_text, load_chunks
from src.retrieval.embedding import EmbeddingCache, _key

_BRANCH = re.compile(r"\d{1,2}-[A-Z]")
_ERROR_SECTION = re.compile(r"(?:^|[>›])\s*(?:오류 및 유지보수 메시지|[^>›]*오류 메시지)\s*(?=$|[>›])")
_ERROR_ROW = re.compile(r"^((?:\[[^\]\n]+\]\s*)+(?:#+\s*)?)(?:›\s|:\s)")
_CHUNK_SEQUENCE = re.compile(r"#(\d+)$")


def error_groups(chunk: Chunk) -> list[str]:
    """Partition adjacent labeled message rows, preserving every source line."""
    if (chunk.chunk_type != "table_row" or chunk.pdf_page_end is not None
            or not _ERROR_SECTION.search(chunk.section or "")):
        return [chunk.text]
    groups = [[]]
    active = None
    for line in chunk.text.split("\n"):
        label = _ERROR_ROW.match(line)
        if label:
            key = label[1].rstrip()
            if active is not None and key != active:
                groups.append([])
            active = key
        groups[-1].append(line)
    return ["\n".join(lines) for lines in groups]


def diagram_branches(document: dict, pdf) -> list[dict]:
    """Pair model-list reference labels with a unique subsequent diagram label in the same step."""
    steps, printed = _steps_columns(pdf)
    output = []
    for step in steps:
        rows = step["rows"]
        labels = [(i, row) for i, row in enumerate(rows) if _BRANCH.fullmatch(row["text"])]
        scopes = defaultdict(list)
        definitions = defaultdict(list)
        model_rows = [(i, row) for i, row in enumerate(rows) if MODEL_ONLY.fullmatch(row["text"])]
        attached = defaultdict(list)
        for _, model in model_rows:
            nearby = [(abs(row["y0"] - model["y0"]), i) for i, row in labels
                      if row["pdf_page"] == model["pdf_page"] and row["col"] == model["col"]
                      and row["x0"] >= model["x1"] and abs(row["y0"] - model["y0"]) <= 15]
            nearby.sort()
            if nearby and (len(nearby) == 1 or nearby[0][0] < nearby[1][0]):
                attached[nearby[0][1]].extend(models_in(model["text"]))
        for i, row in labels:
            if i in attached:
                scopes[row["text"]].append((i, set(attached[i])))
            else:
                definitions[row["text"]].append((i, row))
        for label, references in scopes.items():
            candidates = definitions[label]
            if len(candidates) != 1 or len(references) != 1 or references[0][0] >= candidates[0][0]:
                continue
            row = candidates[0][1]
            scope = _scope_of_title(step["title"] or "", document["target_models"])
            models = [m for m in document["target_models"] if m in references[0][1]
                      and (scope is None or m in scope)]
            if models and step["title"]:
                output.append({"label": label, "pdf_page": row["pdf_page"],
                               "reference_page": rows[references[0][0]]["pdf_page"],
                               "printed_page": printed.get(row["pdf_page"]),
                               "models": models, "step": step["title"]})
    return output


def build_candidate(chunks: list[Chunk], documents: list[dict]) -> tuple[list[Chunk], dict]:
    next_id = defaultdict(int)
    for chunk in chunks:
        match = _CHUNK_SEQUENCE.search(chunk.chunk_id)
        if match:
            key = (chunk.document_id, chunk.pdf_page)
            next_id[key] = max(next_id[key], int(match[1]))

    def allocate(doc_id: str, page: int) -> str:
        key = (doc_id, page)
        next_id[key] += 1
        return f"{doc_id}#p{page}#{next_id[key]:02d}"

    changed = []
    output = []
    for chunk in chunks:
        groups = error_groups(chunk)
        output.append(chunk if len(groups) == 1 else chunk.model_copy(update={"text": groups[0]}))
        if len(groups) > 1:
            changed.append(chunk.chunk_id)
            for text in groups[1:]:
                output.append(chunk.model_copy(update={"text": text,
                                                      "chunk_id": allocate(chunk.document_id, chunk.pdf_page)}))
    diagrams = []
    for doc in documents:
        if not doc["document_id"].startswith("QSG-") or doc.get("layout") != "columns":
            continue
        path = ROOT / doc["local_file"]
        if sha256(path) != doc["sha256"]:
            raise ValueError("diagram source PDF digest mismatch")
        with pymupdf.open(path) as pdf:
            branches = diagram_branches(doc, pdf)
        for item in branches:
            cid = allocate(doc["document_id"], item["pdf_page"])
            output.append(Chunk(
                chunk_id=cid, document_id=doc["document_id"], applicable_models=item["models"],
                source_url=doc["source_url"], title=doc["title"], version=doc["version"],
                collected_at=doc["collected_at"], product_line=doc["product_line"],
                section=f"빠른 설정 가이드 > {item['step']}", pdf_page=item["pdf_page"],
                printed_page=item["printed_page"], text=f"{item['label']} 도해 ({', '.join(item['models'])})",
            ))
            diagrams.append({"chunk_id": cid, **item})
    return output, {"changed_error_parents": changed, "diagram_labels": diagrams}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    chunks = load_chunks()
    docs = json.loads(METADATA_PATH.read_text(encoding="utf-8"))["documents"]
    candidate, detail = build_candidate(chunks, docs)
    cache = EmbeddingCache()
    before = {_key(index_text(c)) for c in chunks}
    keys = {_key(index_text(c)) for c in candidate} - before
    original_ids = {c.chunk_id for c in chunks}
    summary = {
        "active_count": len(chunks), "active_fingerprint": chunks_fingerprint(chunks),
        "candidate_count": len(candidate), "candidate_fingerprint": chunks_fingerprint(candidate),
        "new_chunk_ids": [c.chunk_id for c in candidate if c.chunk_id not in original_ids],
        "new_embedding_texts": len(keys),
        "uncached_embedding_texts": sum(cache.get(key) is None for key in keys),
        **detail,
    }
    args.output_dir.mkdir(parents=True, exist_ok=False)
    with (args.output_dir / "chunks.jsonl").open("x", encoding="utf-8") as out:
        out.writelines(c.model_dump_json() + "\n" for c in candidate)
    (args.output_dir / "impact.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({**{k: v for k, v in summary.items() if isinstance(v, (int, str))},
                      "split_parents": len(detail["changed_error_parents"]),
                      "diagram_labels": Counter(row["label"] for row in detail["diagram_labels"])}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
