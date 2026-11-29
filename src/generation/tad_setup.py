"""Use the installation chapter when a draft quotes fault-specific TAD ring settings."""
import re

from src.common.model_codes import recognition
from src.generation.derived_reasoning import _eligible
from src.retrieval import scoped_evidence


_INSTALL_RING = re.compile(r"외부 TAD는 [^.!?()\n]{1,56}응답해야 합니다\([^()\n]{1,36}권장\)\.")
_DEVICE_DELAY = re.compile(r"제품의 벨소리 지연 설정은 적용되지 않습니다\.")
_REF = re.compile(r"\[((?:MAN|QSG|BRO)-[^\[\]\s]+#p\d+#\d+)\]")
_PARTS = re.compile(r"(\n+| / )")
_RING = re.compile(
    r"(?:자동\s*응답기(?:\s*쪽)?의\s*(?:응답\s*)?벨\s*횟수는\s*"
    r"\**\d+회\**로\s*설정(?:하세요|합니다)|"
    r"(?:안내된\s*설정은\s*)?\**\d+\s*[~–-]\s*\d+회\s*울리기\s*전에\s*응답\**하도록\**\s*"
    r"(?:하는\s*것입니다|설정하세요|설정합니다))\."
)
_UNSPECIFIED_DELAY = re.compile(
    r"외부\s*TAD\s*모드(?:의|에서(?:는)?)\s*(?:별도\s*설정값은|이\s*설정을\s*어떻게\s*조정할지는)"
    r"\s*(?:근거에\s*)?(?:제시|안내|명시)되어\s*있지\s*않습니다\."
)
# These companion instructions also have direct support in the cited TAD
# connection procedure. Preserve a shared fault citation for any other text.
_CONNECTION_INSTRUCTION = re.compile(
    r"(?:외부\s*자동\s*응답기는\s*)?허용(?:된|되는)\s*최소\s*벨울림\s*횟수로\s*설정하고|"
    r"(?:전화\s*공급자에게\s*최소\s*횟수를\s*확인|최소\s*허용\s*횟수는\s*전화\s*공급자에게\s*문의)하세요|"
    r"제품의\s*벨소리\s*지연\s*설정은\s*외부\s*자동\s*응답기에는\s*적용되지\s*않습니다"
)


def requested(question, models):
    if len(models) != 1 or scoped_evidence.classify(question) != "tad_setup":
        return False
    scope = recognition(question)
    return scope.safe_to_apply and scope.targets == tuple(models)


def repair(question, models, text, chunks, corpus):
    if not requested(question, models) or not (_RING.search(text) or _UNSPECIFIED_DELAY.search(text)):
        return None
    model = models[0]
    # Only use the sources already provided to the generator. The parent
    # section supplies the ring count; its connection procedure supplies delay.
    manual = [c for c in chunks if c.document_id.startswith("MAN-") and _eligible(c, model)]
    group = scoped_evidence.required(question, model, manual, manual)
    if not group:
        return None
    setup = group[0]
    owner = (setup.document_id, setup.version, setup.source_url)
    if any((c.document_id, c.version, c.source_url) != owner for c in group):
        return None
    rings = _INSTALL_RING.findall(setup.text)
    if len(rings) != 1:
        return None
    delay = _DEVICE_DELAY.search(group[1].text) if len(group) == 2 else None
    same_manual = {c.chunk_id: c for c in manual if (c.document_id, c.version, c.source_url) == owner}
    parts = _PARTS.split(text)
    for i in range(0, len(parts), 2):
        block = parts[i]
        refs = _REF.findall(block)
        if not refs or not all(ref in same_manual for ref in refs):
            continue
        faults = [ref for ref in refs if "문제 해결" in (same_manual[ref].section or "")
                  and "팩스를 수신할 수 없습니다" in same_manual[ref].text and "응답기" in same_manual[ref].text]
        if faults and _RING.search(block):
            # Leave the rest of a compound answer, including its independent
            # LINE connection, minimum-ring instruction and sources, in place.
            remaining = _RING.sub("", _REF.sub("", block), count=1)
            if any((same_manual[ref].section or "").endswith("외부 TAD 연결") for ref in refs):
                remaining = _CONNECTION_INSTRUCTION.sub("", remaining)
            block = _RING.sub(f"{rings[0]} [{setup.chunk_id}]", block, count=1)
            block = block.replace("최소 벨울림 횟수로 설정하고, 외부 TAD는", "최소 벨울림 횟수로 설정합니다. 외부 TAD는")
            # Remove the fault citation when this block only used it for the
            # wrong ring recommendation. Mixed, independent claims keep it.
            if not remaining.strip(" \t.,*–-"):
                for ref in faults:
                    block = block.replace(f" [{ref}]", "")
        if delay:
            block = _UNSPECIFIED_DELAY.sub(f"외부 TAD를 연결한 경우 {delay[0]} [{group[1].chunk_id}]", block, count=1)
        parts[i] = block
    updated = "".join(parts)
    return (updated, chunks) if updated != text else None
