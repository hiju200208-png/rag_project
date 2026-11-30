"""Compare brochure dimensions and the model arrows in a setup guide's paper-loading diagram."""
import hashlib
import re
from decimal import Decimal
from functools import lru_cache

from src.common.config import ROOT, metadata
from src.common.model_codes import recognition
from src.generation.brochure_dimensions import _AXES
from src.generation.derived_reasoning import _eligible

_TRAY = re.compile(r"용지함에\s*일반\s*A4\s*용지(?:를)?\s*(?:넣는|넣기)")
_BRANCH = re.compile(r"(?:분기|도해)\s*(?:번호|기호)")
_CONNECTORS = re.compile(
    r"빠른\s*설정\s*가이드|(?:초기|최초)\s*(?:설치|설정)|브로슈어|두\s*(?:제품|모델)|"
    r"같은가요|같나요|같습니까|동일한가요|동일합니까|비교해\s*주세요|에서|의|와|과|및|"
    r"은|는|이|가|도|시|때|[\s?？.,·]"
)
_DIMENSIONS = re.compile(
    r"제품 크기:\s*(\d+(?:\.\d+)?)\s*mm\s*[×x]\s*(\d+(?:\.\d+)?)\s*mm\s*[×x]\s*"
    r"(\d+(?:\.\d+)?)\s*mm(?:\s*\(\d+(?:\.\d+)?\s*kg\))?", re.IGNORECASE,
)


@lru_cache(maxsize=4)
def _arrows(path, modified, digest, target_models):
    # Parse and hash the same bytes. The file timestamp invalidates a stale parse.
    import pymupdf

    from src.data.chunk_candidates import diagram_branches

    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != digest:
        return ()
    with pymupdf.open(stream=raw, filetype="pdf") as pdf:
        return tuple(diagram_branches({"target_models": target_models}, pdf))


def compare(question, models, chunks):
    if len(models) != 2 or not _BRANCH.search(question) or not _TRAY.search(question):
        return None
    scope = recognition(question)
    if not scope.safe_to_apply or scope.targets != tuple(models):
        return None
    query = scope.normalized_query
    for model in models:
        query = query.replace(model, "")
    # Only consume a size comparison plus this paper-loading branch. Other
    # requested facts (weight, feed limits, etc.) need the ordinary answer path.
    if not _AXES.search(query) or "브로슈어" not in query or not re.search(r"같|동일|비교", query):
        return None
    if _CONNECTORS.sub("", _BRANCH.sub("", _TRAY.sub("", _AXES.sub("", query)))):
        return None

    documents = {d["document_id"]: d for d in metadata()["documents"]}
    eligible = [c for c in chunks if (d := documents.get(c.document_id))
                and set(c.applicable_models) <= set(d["target_models"])
                and (c.source_url, c.version) == (d["source_url"], d["version"])]
    anchors = [c for c in eligible if documents[c.document_id].get("layout") == "columns"
               and c.document_id.startswith("QSG-") and _TRAY.search(c.section or "")
               and all(_eligible(c, m) and m in c.text for m in models)]
    if len(anchors) != 1:
        return None
    anchor = anchors[0]
    doc = documents[anchor.document_id]
    path = ROOT / doc["local_file"]
    try:
        arrows = _arrows(path, path.stat().st_mtime_ns, doc["sha256"], tuple(doc["target_models"]))
    except OSError:
        return None
    dim_rows = []
    assignments = []
    for model in models:
        selected = [c for c in eligible if c.document_id.startswith("BRO-") and _eligible(c, model)
                    and c.chunk_type == "table_row" and (c.section or "").endswith("› 제품 크기")]
        labels = [a["label"] for a in arrows if model in a["models"] and a["reference_page"] == anchor.pdf_page
                  and anchor.section == f"빠른 설정 가이드 > {a['step']}"]
        if len(selected) != 1 or len(labels) != 1 or not (size := _DIMENSIONS.fullmatch(selected[0].text.strip())):
            return None
        dim_rows.append((model, size.groups(), selected[0].chunk_id))
        assignments.append(labels[0])
    same_size = tuple(map(Decimal, dim_rows[0][1])) == tuple(map(Decimal, dim_rows[1][1]))
    sizes = ", ".join(f"{m} {' × '.join(vals)} mm" for m, vals, _ in dim_rows)
    refs = " ".join(dict.fromkeys(f"[{cid}]" for _, _, cid in dim_rows))
    branch = (f"두 모델 모두 {assignments[0]} 분기를 따릅니다." if assignments[0] == assignments[1]
              else f"{models[0]}는 {assignments[0]}, {models[1]}는 {assignments[1]} 분기를 따릅니다.")
    return (f"제품 크기(폭 × 깊이 × 높이)는 {sizes}로 두 모델이 {'같습니다' if same_size else '다릅니다'}. {refs}\n"
            f"초기 설치 시 용지함에 일반 A4 용지를 넣을 때 {branch} [{anchor.chunk_id}]")
