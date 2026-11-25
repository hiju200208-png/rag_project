"""#65 구조 레코드(각주 연결) → G03 STRUCTURE 데이터 계약 v0.2 번들(schema 0.1-draft) 어댑터.

입구: python -m src.data.structure_g03            → data/structure/g03_footnote_bundle.json
      python -m src.data.structure_g03 --check    → 저장된 번들을 현재 청크 · 원본 정보로 다시 검사 (실패 시 exit 1)

바꾸는 것 (새 사실을 만들지 않는다)
- 표 행 레코드 → content_type "table_cell". evidence_text = 청크 표 행 한 줄(원문 그대로), required_relations = 원문 위첨자 번호.
- 각주 레코드 → content_type "footnote". evidence_text = PDF 각주 본문, footnote_label = 번호.
- 행 → 각주 연결 → relation_type "has_footnote" edge. 모델 범위 = 양 끝 교집합.
- value_text · unit · condition_text는 #65가 원문에서 따로 뽑지 않으므로 넣지 않는다 (계약: 없으면 생략).
- bbox_pt는 좌표를 정밀 추출하지 않았으므로 null.

검증 상태
- verified = 항상 False: 계약상 verified는 독립 검토(review_status="reviewed")를 뜻한다 (#74 로더도 같은 해석).
- review_status = "auto_checked": 자동 원문 대조만 했고 팀원 독립 검토 전. production_enabled는 항상 False.
- #65의 자동 원문 대조 결과(위첨자 플래그 · 같은 표 영역 · 청크 줄 유일 대응 · 각주 본문 청크 하나)는
  audit.producer_verified에 남긴다.
- #65 검증 실패 사유는 audit.problems에 그대로 남긴다 (B08은 verified=False 레코드 · edge를 쓰지 않는다).
- 칸 대응이 불확실한 행(ATTRIBUTION_UNCERTAIN)의 연결은 edge로 만들지 않고 review_candidates에만 남긴다.
  위첨자가 다른 행에 붙었을 수 있어서다 (예: 레이저 622쪽 '인쇄 방법' ↔ 실제 '소비 전력 › 인쇄'의 ENERGY STAR 각주).

커밋 표기
- base_commit: 청크(데이터)를 만든 main 커밋 = manifest의 base_commit과 같은 뜻.
- producer_commit: 이 번들을 만든 레코드 · 어댑터 코드 커밋.

validate()는 계약 §"확인한 구조 검사"를 그대로 검사한다: 레코드 ID 유일, anchor 실재 · 문서 일치,
모델 범위 ⊆ 공식 대상 모델 ∩ anchor 적용 모델, 페이지 범위 유효, edge 양 끝 존재 · 문서 · scope 일치,
edge 모델 범위 ⊆ 양 끝 교집합, 번들 fingerprint = 현재 청크 fingerprint.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

from src.common.config import CHUNKS_PATH, ROOT, metadata, target_model_codes
from src.data.structure_records import OUT_PATH as RECORDS_PATH
from src.data.structure_records import current_fingerprint

SCHEMA_VERSION = "0.1-draft"
OUT_PATH = ROOT / "data" / "structure" / "g03_footnote_bundle.json"
REVIEW_STATUS = "auto_checked"
# #65가 "PDF 칸 ↔ 청크 줄 대응이 하나로 정해지지 않음"으로 표시한 문제: 이 행의 연결은 edge로 내보내지 않는다
ATTRIBUTION_UNCERTAIN = {"cell_count_differs_between_pdf_and_chunk", "generic_cell_text"}


def _documents() -> dict[str, dict]:
    return {d["document_id"]: {"sha256": d["sha256"], "pages": d["pages"]} for d in metadata()["documents"]}


def _span(page: int, role: str, locator: str) -> dict:
    return {"pdf_page": page, "role": role, "locator": locator, "bbox_pt": None}


def _cell(r: dict) -> dict:
    a = r["audit"]
    page = r["source_pages"][0]
    return {
        "record_id": r["record_id"], "document_id": r["document_id"], "scope_id": r["scope_id"],
        "applicable_models": list(r["applicable_models"]), "content_type": "table_cell",
        "item_path": list(r["item_path"]), "evidence_text": a["chunk_line"],
        "anchor_chunk_ids": [r["parent_chunk_id"]],
        "source_spans": [_span(page, "value", f"표 칸 '{a['pdf_cell']}' (위첨자 {', '.join(map(str, a['markers']))})")],
        "source_pages": [page], "evidence_origin": "existing_text",
        "required_relations": [f"has_footnote:{n}" for n in a["markers"]],
        "review_status": REVIEW_STATUS, "verified": False,
        "audit": {"producer_verified": bool(r["verified"]), "problems": list(a.get("problems", [])), "y": a.get("y")},
    }


def _footnote(r: dict) -> dict:
    a = r["audit"]
    page = r["source_pages"][0]
    return {
        "record_id": r["record_id"], "document_id": r["document_id"], "scope_id": r["scope_id"],
        "applicable_models": list(r["applicable_models"]), "content_type": "footnote",
        "item_path": list(r["item_path"]), "evidence_text": a["footnote_text"],
        "anchor_chunk_ids": [r["parent_chunk_id"]],
        "source_spans": [_span(page, "condition", f"각주 {a['footnote_no']}")],
        "source_pages": [page], "footnote_label": str(a["footnote_no"]), "evidence_origin": "existing_text",
        "review_status": REVIEW_STATUS, "verified": False,
        "audit": {"producer_verified": bool(r["verified"]), "problems": [], "y": a.get("y")},
    }


def convert(source: dict, *, chunks_sha256: str | None = None, base_commit: str | None = None,
            producer_commit: str | None = None) -> dict:
    """#65 footnote_records.json(version 2) → G03 번들. 레코드에 없는 사실은 만들지 않는다."""
    if source.get("version") != 2:
        raise ValueError(f"지원하지 않는 #65 레코드 버전: {source.get('version')}")
    by_id = {r["record_id"]: r for r in source["records"]}
    records: list[dict] = []
    edges: list[dict] = []
    review: list[dict] = []
    for r in source["records"]:
        if r["content_type"] == "footnote":
            records.append(_footnote(r))
            continue
        if r["content_type"] != "table_row":
            raise ValueError(f"모르는 content_type: {r['content_type']}")
        cell = _cell(r)
        records.append(cell)
        uncertain = sorted(ATTRIBUTION_UNCERTAIN & set(r["audit"].get("problems", [])))
        for fid in r["linked_record_ids"]:
            fn = by_id[fid]
            if uncertain:
                review.append({"from_record_id": r["record_id"], "to_record_id": fid, "relation_type": "has_footnote",
                               "reason": "row_cell_attribution_uncertain", "problems": uncertain,
                               "pdf_cell": r["audit"]["pdf_cell"], "footnote_label": str(fn["audit"]["footnote_no"])})
                continue
            models = [m for m in r["applicable_models"] if m in set(fn["applicable_models"])]
            edges.append({
                "from_record_id": r["record_id"], "to_record_id": fid, "relation_type": "has_footnote",
                "applicable_models": models,
                "source_spans": [cell["source_spans"][0] | {"role": "reference"},
                                 _span(fn["source_pages"][0], "condition", f"각주 {fn['audit']['footnote_no']}")],
                "review_status": REVIEW_STATUS, "verified": False,
                "producer_verified": bool(r["verified"] and fn["verified"]),
            })
    return {
        "schema_version": SCHEMA_VERSION, "purpose": "footnote_relations_from_pr65",
        "production_enabled": False, "base_commit": base_commit, "producer_commit": producer_commit,
        "corpus_fingerprint": source["chunks_fingerprint"], "chunks_sha256": chunks_sha256,
        "documents": _documents(), "records": records, "edges": edges,
        "review_candidates": review,
    }


def validate(bundle: dict, chunks: list[dict], *, fingerprint: str | None = None) -> list[str]:
    """계약 §'확인한 구조 검사'. 문제 목록 (비어 있으면 통과)."""
    problems: list[str] = []
    if bundle.get("schema_version") != SCHEMA_VERSION:
        problems.append(f"schema_version {bundle.get('schema_version')} != {SCHEMA_VERSION}")
    if bundle.get("production_enabled") is not False:
        problems.append("production_enabled must be False (draft)")
    if fingerprint is not None and bundle.get("corpus_fingerprint") != fingerprint:
        problems.append(f"corpus_fingerprint {str(bundle.get('corpus_fingerprint'))[:12]} != current {fingerprint[:12]}")
    docs = bundle.get("documents", {})
    official = set(target_model_codes())
    chunk_by_id = {c["chunk_id"]: c for c in chunks}
    recs: dict[str, dict] = {}
    for r in bundle.get("records", []):
        rid = r["record_id"]
        if rid in recs:
            problems.append(f"{rid}: duplicate record_id")
        recs[rid] = r
        doc = docs.get(r["document_id"])
        if doc is None:
            problems.append(f"{rid}: unknown document {r['document_id']}")
            continue
        models = set(r["applicable_models"])
        if not models:
            problems.append(f"{rid}: empty applicable_models")
        if models - official:
            problems.append(f"{rid}: non-official models {sorted(models - official)}")
        for cid in r.get("anchor_chunk_ids", []):
            c = chunk_by_id.get(cid)
            if c is None:
                problems.append(f"{rid}: anchor {cid} not in chunks")
            elif c["document_id"] != r["document_id"]:
                problems.append(f"{rid}: anchor {cid} document mismatch")
            elif models - set(c["applicable_models"]):
                problems.append(f"{rid}: models {sorted(models - set(c['applicable_models']))} not in anchor {cid}")
        if r.get("verified") is True and r.get("review_status") != "reviewed":
            # #74 로더와 같은 계약: 하나라도 있으면 번들 전체 invalid (부분 사용 금지, 기존 검색으로 fallback)
            problems.append(f"{rid}: verified=true requires review_status=reviewed")
        pages = [s["pdf_page"] for s in r.get("source_spans", [])]
        if any(not 1 <= p <= doc["pages"] for p in pages):
            problems.append(f"{rid}: page out of range {pages}")
        if sorted(set(pages)) != list(r.get("source_pages", [])):
            problems.append(f"{rid}: source_pages != pages of source_spans")
    for e in bundle.get("edges", []):
        key = f"{e['from_record_id']} -> {e['to_record_id']}"
        a, b = recs.get(e["from_record_id"]), recs.get(e["to_record_id"])
        if a is None or b is None:
            problems.append(f"{key}: missing end record")
            continue
        if a["document_id"] != b["document_id"] or a["scope_id"] != b["scope_id"]:
            problems.append(f"{key}: document/scope mismatch")
        if set(e["applicable_models"]) - (set(a["applicable_models"]) & set(b["applicable_models"])):
            problems.append(f"{key}: edge models outside intersection")
        if not e["applicable_models"]:
            problems.append(f"{key}: empty edge models")
        if e["verified"] is True and e.get("review_status") != "reviewed":
            problems.append(f"{key}: verified=true requires review_status=reviewed")
        if e["verified"] and not (a["verified"] and b["verified"]):
            problems.append(f"{key}: verified edge with unverified end")
    return problems


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _load_chunks(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def _head() -> str | None:
    import subprocess
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True,
                              check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true", help="저장된 번들을 현재 청크로 다시 검사")
    ap.add_argument("--records", type=Path, default=RECORDS_PATH)
    ap.add_argument("--out", type=Path, default=OUT_PATH)
    ap.add_argument("--base-commit", help="청크를 만든 main 커밋 (기본: 현재 HEAD)")
    args = ap.parse_args()
    chunks = _load_chunks(CHUNKS_PATH)
    fp = current_fingerprint(CHUNKS_PATH)
    if args.check:
        bundle = json.loads(args.out.read_text(encoding="utf-8"))
    else:
        source = json.loads(args.records.read_text(encoding="utf-8"))
        bundle = convert(source, chunks_sha256=_sha256(CHUNKS_PATH), base_commit=args.base_commit or _head(),
                         producer_commit=_head())
    problems = validate(bundle, chunks, fingerprint=fp)
    if bundle.get("chunks_sha256") and bundle["chunks_sha256"] != _sha256(CHUNKS_PATH):
        problems.append("chunks_sha256 != current chunks file")
    n_v = sum(r["audit"].get("producer_verified", r["verified"]) for r in bundle["records"])
    e_v = sum(e.get("producer_verified", e["verified"]) for e in bundle["edges"])
    print(f"레코드 {len(bundle['records'])} (자동 대조 통과 {n_v}) · has_footnote edge {len(bundle['edges'])} (자동 대조 통과 {e_v}) · "
          f"fingerprint {bundle['corpus_fingerprint'][:12]}")
    if problems:
        print(f"[FAIL] 구조 검사 {len(problems)}건", *problems[:20], sep="\n  ")
        return 1
    if not args.check:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(bundle, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print(f"[OK] 저장 {args.out.relative_to(ROOT)}")
    else:
        print("[OK] 구조 검사 통과")
    return 0


if __name__ == "__main__":
    sys.exit(main())
