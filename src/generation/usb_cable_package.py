"""Resolve a model's packaged USB cable separately from the quick guide's regional and cable guidance."""

import re

from src.common.config import metadata
from src.common.model_codes import recognition
from src.generation.derived_reasoning import _eligible

_BROCHURE = re.compile(r"브로슈어|브로셔|카탈로그", re.IGNORECASE)
_GUIDE = re.compile(r"빠른\s*(?:설정|설치)\s*가이드|QSG", re.IGNORECASE)
_TOPIC = re.compile(
    r"USB|케이블|커넥터|동봉|포함|표시|되어|됩니까|됩니다|되|돼|됐|적혀|유형|타입|종류|길이|규격|최대|"
    r"상자|박스|내용물|구성품|국가별|국가|나라별|지역별|따라|차이|다른지|다른|다를|"
    r"안내|권장|권고|어떻게|무엇|어떤|얼마|각각|여부|기준|비교|설명|알려|주세요|주십시오|"
    r"합니까|하나요|인가요|하는지|하|해|있나요|있습니다|입니까|나요|까요|인지요|인지|이라고|라고|"
    r"에서|에는|으로|대로|제품|모델|는|은|이|가|에|의|와|과|을|를|로|도|및|한|된|\s|[?.!,:·/()]",
    re.IGNORECASE,
)
_BUNDLE = re.compile(r"\bUSB\s*\(\s*(?:Hi-Speed\s+)?\d+(?:\.\d+)+\s*,\s*케이블\s*(?:포함|동봉)\s*\)", re.IGNORECASE)
_REGION = re.compile(r"(?:상자에 포함된 )?구성품은 국가에 따라 다를 수 있습니다\.")
_CABLE = re.compile(r"USB 케이블 (?P<advice>\d+(?:\.\d+)?\s*m 이하의 USB \d+(?:\.\d+)* 케이블"
                    r"\(유형 [A-Z]/[A-Z]\)을 사용하는 것이 좋습니다\.)")
_WIRED = "유선 연결을 사용할 경우, 사용하려는 인터페이스에 맞는 케이블을 구입해야 합니다."


def certify(question, models, chunks):
    if len(models) != 1 or not question or "USB" not in question.upper() or "케이블" not in question:
        return None
    scope = recognition(question)
    if not scope.safe_to_apply or scope.targets != tuple(models):
        return None
    model = models[0]
    query = scope.normalized_query.replace(model, "")
    if (not _BROCHURE.search(query) or not _GUIDE.search(query) or not re.search(r"포함|동봉", query)
            or not re.search(r"국가|나라|지역", query) or not re.search(r"길이|규격|유형|종류|타입", query)
            or _TOPIC.sub("", _GUIDE.sub("", _BROCHURE.sub("", query)))):
        return None

    docs = {d["document_id"]: d for d in metadata()["documents"] if model in d["target_models"]}
    rows, guides = [], []
    for c in chunks:
        doc = docs.get(c.document_id)
        if not (doc and _eligible(c, model) and c.version == doc["version"] and c.source_url == doc["source_url"]):
            continue
        if (doc.get("kind") == "brochure" and c.chunk_type == "table_row"
                and (c.section or "").endswith("› 인터페이스") and c.text.startswith("인터페이스:")):
            rows.append(c)
        if (doc.get("kind") == "qsg" and c.chunk_type == "text"
                and (c.section or "").endswith("제품 포장 풀기 및 구성품 점검")):
            lines = [line.strip(" •\t") for line in c.text.splitlines()]
            regions = [line for line in lines if _REGION.fullmatch(line)]
            cables = [m["advice"] for line in lines if (m := _CABLE.fullmatch(line))]
            if len(regions) == len(cables) == 1:
                guides.append((c, regions[0], cables[0], any(line.endswith(_WIRED) for line in lines)))
    if len(rows) != 1 or len(guides) != 1:
        return None
    row = rows[0]
    # The cable must be included in the USB cell itself, not in another interface's description.
    if (len(_BUNDLE.findall(row.text)) != 1 or row.text.count("케이블") != 1
            or re.search(r"(?:DCP|MFC|HL)-|\n", row.text, re.IGNORECASE)):
        return None
    guide, region, cable, wired = guides[0]
    ref = f"[{guide.chunk_id}]"
    parts = [f"{model} 브로슈어의 USB 인터페이스 사양에는 케이블 포함으로 표시되어 있습니다. [{row.chunk_id}]",
             f"빠른 설정 가이드에 따르면 {region} {ref}",
             f"USB 연결에는 {cable} {ref}"]
    if wired:
        parts.append(f"빠른 설정 가이드의 유선 연결 일반 안내에는 다음과 같이 적혀 있습니다. {_WIRED} {ref}")
    return "\n".join(parts)
