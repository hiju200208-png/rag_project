"""Bind a print-side direction to each explicitly named model and paper input."""
import re
from dataclasses import dataclass

from src.common.model_codes import recognition
from src.common.schemas import Chunk
from src.generation.derived_reasoning import _eligible

_MODEL = r"(?:DCP|MFC|HL)-[A-Z0-9]+"
_INPUT = r"수동\s*(?:급지|공급)\s*슬롯|(?:표준\s*)?용지함"
_PAIR = re.compile(rf"({_MODEL})\s*(?:에서는|에는|에서|은|는|의)?\s*({_INPUT})(?:에는|에|에서)?", re.IGNORECASE)
_COMMON_WORDS = re.compile(
    r"레이저|잉크젯|각각|인쇄면|인쇄할\s*면|인쇄|출력|일반\s*용지|용지|종이|"
    r"어느|어떤|어떻게|방향|향하게|향하도록|향해야|넣어야|넣어서|넣어|넣고|넣을|넣는|놓을|적재|"
    r"하려\s*합니다|하려고\s*합니다|할\s*때|하나요|하죠|합니까|인가요|알려\s*주세요|"
    r"위로|아래로|또는|그리고|때|와|과|및|각|두|모델|의|은|는|이|가|을|를|으로|로|[\s,.?!·]+")
_DIRECTION = re.compile(r"용지의\s*인쇄면이\s*(위|아래)로\s*향하도록\s*(?:용지를\s*)?"
                        rf"({_INPUT})에\s*(?:부드럽게\s*)?적재합니다\.")
_DRAFT_DIRECTION = re.compile(
    rf"\s*[-•]?\s*({_MODEL})(?:의|에서|는|은)?\s*({_INPUT})\s*(?:[:：]|에는|에|은|는)\s*"
    r"(?:(일반\s*용지|사진\s*용지|인화지|용지)(?:는|은|의|를)?\s*)?"
    r"인쇄\s*면[이을은]?\s*(위|아래)(?:쪽)?(?:로|를)\s*향하(?:도록|게)\s*"
    r"(?:넣습니다|넣으세요|넣으십시오|놓습니다|놓으세요|적재합니다|적재하세요)\.?"
    r"\s+\[(MAN-[^\[\]\s]+#p\d+#\d+)\]\s*")


@dataclass(frozen=True)
class LoadingDirection:
    model: str
    path: str
    face: str
    source: Chunk


@dataclass(frozen=True)
class Instructions:
    facts: tuple[LoadingDirection, ...]

    @property
    def chunks(self):
        return tuple({f.source.chunk_id: f.source for f in self.facts}.values())

    @property
    def text(self):
        return "\n".join(f"{f.model}의 {f.path}에는 용지의 인쇄면이 {f.face}로 향하도록 넣습니다. [{f.source.chunk_id}]"
                         for f in self.facts)

    def repair(self, draft):
        # Retain independently cited affirmative instructions in their original wording.
        lines = [s for s in draft.splitlines() if s.strip()]
        if len(lines) == len(self.facts) and all(any(
                f.model in line and f.path in line and f"[{f.source.chunk_id}]" in line
                and re.search(rf"인쇄\s*면[^.\n]{{0,12}}{f.face}(?:쪽|로|를)", line)
                and not re.search(r"아니|아닌|않|없|반대|제외|" + ("위로|위쪽" if f.face == "아래" else "아래"), line)
                for line in lines) for f in self.facts):
            return draft
        return self.text

    def lacks_general_direction(self, draft, context):
        """Recognize an incomplete set of source-backed direction statements without discarding other claims."""
        facts = {(f.model, f.path): f for f in self.facts}
        sources = {c.chunk_id: c for c in context}
        covered = set()
        seen = set()
        for line in draft.strip().splitlines():
            claim = _DRAFT_DIRECTION.fullmatch(line)
            if not claim:
                return False
            model, feed, medium, face, ref = claim.groups()
            key = (model, _input_name(feed))
            fact, source = facts.get(key), sources.get(ref)
            if (not fact or key in seen or face != fact.face or not source or not _eligible(source, model)
                    or source.chunk_type != "procedure" or "용지 적재" not in (source.section or "")
                    or (source.document_id, source.version, source.source_url) !=
                       (fact.source.document_id, fact.source.version, fact.source.source_url)
                    or fact.path not in source.section or not re.search(rf"인쇄\s*면이\s*{face}로\s*향하도록", source.text)):
                return False
            seen.add(key)
            if not re.search(r"사진|인화지", medium or "") and re.search(r"일반\s*용지|낱장\s*용지", source.section):
                covered.add(key)
        return bool(seen) and covered != facts.keys()

    def corroborate(self, question, draft, corpus):
        """For an unspecified paper type, also cite the slot procedure for thicker stock."""
        if re.search(r"일반\s*용지", question) or self.repair(draft) != draft:
            return None
        slots = [fact for fact in self.facts if fact.path == "수동 공급 슬롯"]
        if len(slots) != 1:
            return None
        fact = slots[0]
        source = fact.source
        candidates = [(c, face) for c in corpus if _eligible(c, fact.model) and c.chunk_type == "procedure"
                      and (c.document_id, c.version, c.source_url) == (source.document_id, source.version, source.source_url)
                      and c.pdf_page != source.pdf_page and "용지 적재" in (c.section or "")
                      and fact.path in c.section and "두꺼운 용지" in c.section
                      for face in _directions(c, fact.path, standalone=True)]
        if len(candidates) != 1:
            return None
        extra, face = candidates[0]
        ref = f"[{source.chunk_id}]"
        if face != fact.face or draft.count(ref) != 1 or f"[{extra.chunk_id}]" in draft:
            return None
        return draft.replace(ref, f"{ref} [{extra.chunk_id}]"), extra


def _input_name(text):
    return "용지함" if "용지함" in text else "수동 공급 슬롯"


def _directions(chunk, path, *, standalone=False):
    for line in chunk.text.splitlines():
        step = re.sub(r"^\s*(?:\d+\.|[•·-])\s*", "", line)
        hit = _DIRECTION.fullmatch(step.rstrip()) if standalone else _DIRECTION.match(step)
        if hit and _input_name(hit[2]) == path:
            yield hit[1]


def bindings(question, models):
    if len(models) != 2 or not re.search(r"인쇄\s*면|인쇄할\s*면", question):
        return ()
    parsed = recognition(question)
    if not parsed.safe_to_apply or set(parsed.targets) != set(models):
        return ()
    q = parsed.normalized_query or question
    pairs = tuple((m[1].upper(), _input_name(m[2])) for m in _PAIR.finditer(q))
    if (len(pairs) != 2 or {m for m, _ in pairs} != set(models)
            or not re.search(r"어느|어떤|어떻게", q) or _COMMON_WORDS.sub("", _PAIR.sub("", q))):
        return ()
    return pairs


def certify(pairs, corpus, ranked_ids):
    if not pairs:
        return None
    rank = {cid: i for i, cid in enumerate(ranked_ids)}
    facts = []
    for model, path in pairs:
        candidates = []
        for c in corpus:
            section = c.section or ""
            if (not _eligible(c, model) or not c.document_id.startswith("MAN-")
                    or c.chunk_type != "procedure" or not c.pdf_page
                    or "용지 적재" not in section or not re.search(r"일반\s*용지|낱장\s*용지", section)
                    or path not in section):
                continue
            candidates.extend((direction, c) for direction in _directions(c, path))
        if len({v for v, _ in candidates}) != 1:
            return None
        face, source = min(candidates, key=lambda pair: (rank.get(pair[1].chunk_id, len(rank)), pair[1].chunk_id))
        facts.append(LoadingDirection(model, path, face, source))
    return Instructions(tuple(facts))
