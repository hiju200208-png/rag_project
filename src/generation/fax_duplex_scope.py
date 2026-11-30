"""Compare duplex fax reception and ADF transmission using their separate printed row scopes."""
import hashlib
import json
import re

from src.common.config import metadata
from src.common.model_codes import recognition

_MODEL = r"(?:MFC|DCP|HL)-[A-Z0-9]+"
_MODELS = rf"\s*({_MODEL}(?:\s*[,/]\s*{_MODEL})*)\s*"
_RECEIVE = re.compile(rf"양면 인쇄 수신(?:\s*\({_MODELS}\))?:\s*Yes\s*\(예\)")
_SEND = re.compile(rf"자동 양면 송신(?:\s*\({_MODELS}\))?:\s*가능\s*\(ADF에서\)")

# The legacy table parser moves a parenthesized model list out of the row text
# into applicable_models and keeps only the models in the corpus. This receipt
# binds the original PDF revision and both projected rows after checking their
# printed headings. A partial model list, other page or revised PDF cannot use it.
_REVIEWED_PROJECTION = "bfafed9c96dc5af36cb56420fd768b32a3c31285a4150d8d7222e8f779281a06"
_RECEIVE_INTENT = re.compile(
    r"(?:수신(?:한|된)?\s*팩스|받은\s*팩스|팩스(?:를)?\s*수신(?:할\s*때)?)"
    r"(?:를|의|한)?\s*(?:자동\s*)?양면(?:으로)?\s*(?:인쇄|출력)"
)
_SEND_INTENT = re.compile(
    r"(?:ADF|자동\s*문서\s*공급기)(?:에서|를\s*통해)?\s*"
    r"(?:(?:양면|앞뒤)\s*(?:원고|문서)(?:를)?\s*자동(?:으로)?|자동\s*양면(?:\s*(?:원고|문서))?)"
    r"\s*(?:팩스(?:로|를)?\s*)?(?:송신|전송)", re.IGNORECASE
)
_CONNECTORS = re.compile(
    r"지원(?:하는지|하나요|합니까|하나|하는|할까요|여부)?|가능(?:한가요|합니까|한지|여부)?|"
    r"기능|여부|각각|두\s*모델|비교해\s*주세요|알려\s*주세요|되는지|인가요|하는지|하는가|하는|"
    r"할\s*수\s*있나요|및|그리고|의|와|과|에서|는|은|을|를|도|[\s,.?？]"
)


def _requested(question, models):
    if not question or len(models) < 2 or "팩스" not in question or "양면" not in question:
        return False
    scope = recognition(question)
    if not scope.safe_to_apply or scope.targets != tuple(models):
        return False
    remaining = re.sub(_MODEL, " ", scope.normalized_query)
    for intent in (_RECEIVE_INTENT, _SEND_INTENT):
        remaining, count = intent.subn(" ", remaining)
        if count != 1:
            return False
    return not _CONNECTORS.sub("", remaining)


def _closed_scopes(doc, rows, headings):
    if all(headings):
        for row, heading in zip(rows, headings, strict=True):
            listed = set(re.findall(_MODEL, heading))
            if set(row.applicable_models) != listed.intersection(doc["target_models"]):
                return False
        return True
    if any(headings):
        return False
    projection = [doc["sha256"], [[row.chunk_id, row.text, sorted(row.applicable_models)] for row in rows]]
    raw = json.dumps(projection, ensure_ascii=False, separators=(",", ":")).encode()
    return hashlib.sha256(raw).hexdigest() == _REVIEWED_PROJECTION


def certify(question, models, chunks):
    if not _requested(question, models):
        return None
    docs = [d for d in metadata()["documents"] if d["document_id"].startswith("MAN-")
            and set(models).issubset(d["target_models"])]
    if len(docs) != 1:
        return None
    doc = docs[0]
    table = [c for c in chunks if c.document_id == doc["document_id"] and c.chunk_type == "table_row"
             and (c.section or "").endswith("› 팩스 사양")]
    rows, headings = [], []
    for label, pattern in (("양면 인쇄 수신", _RECEIVE), ("자동 양면 송신", _SEND)):
        candidates = [c for c in table if c.text.startswith(label)]
        if len(candidates) != 1:
            return None
        row = candidates[0]
        m = pattern.fullmatch(row.text.strip())
        if (not m or row.document_type != "pdf" or row.pdf_page_end not in (None, row.pdf_page)
                or not row.chunk_id.startswith(f"{row.document_id}#p{row.pdf_page}#")
                or (row.source_url, row.version) != (doc["source_url"], doc["version"])):
            return None
        rows.append(row)
        headings.append(m[1])
    receive, send = rows
    if ((receive.pdf_page, receive.section) != (send.pdf_page, send.section)
            or not set(models).issubset(receive.applicable_models) or not _closed_scopes(doc, rows, headings)):
        return None
    lines = []
    for model in models:
        lines.append(f"{model} 모델은 수신한 팩스의 자동 양면 인쇄를 지원합니다. [{receive.chunk_id}]")
        if model in send.applicable_models:
            capability = "ADF 원고의 자동 양면 팩스 송신을 지원합니다"
        else:
            capability = "설명서의 ADF 자동 양면 팩스 송신 적용 모델 목록에서 제외됩니다"
        lines.append(f"{model} 모델은 {capability}. [{send.chunk_id}]")
    return "\n".join(lines)
