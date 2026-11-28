"""Complete a count-setting answer from an obligation paired with its cited recommendation."""
import re

from src.common.model_codes import recognition
from src.retrieval.tokenizer import tokenize


_NUMBER = r"[0-9]+|한|두|세|네|다섯|여섯|일곱|여덟|아홉|열"
_COUNT = re.compile(rf"(?<![\d.−+\-가-힣])({_NUMBER})\s*(?:번|회)"
                    r"(?=$|[\s.,()!?]|(?:이내|이상|이하|미만|까지|로|의|씩|만|을|를|에)(?![가-힣]))")
_KOREAN = dict(zip("한 두 세 네 다섯 여섯 일곱 여덟 아홉 열".split(), range(1, 11)))
_PAIR = re.compile(r"(?:^|(?<=[.!?\n]))[ \t]*(?P<rule>[^.!?\n()]{1,160}해야\s*(?:합니다|됩니다))\s*"
                   r"\((?P<advice>[^()\n]{1,60}(?:권장|추천))\)\.?")
_CITATION = re.compile(r"\[([^\[\]\n]+)\]")
_LIMIT = re.compile(r"전에|이전에|이내|내에|이상|이하|미만|초과")
_SETTING = re.compile(r"설정|맞추|조정")
_COUNT_ASK = re.compile(r"횟수|몇\s*(?:회|번)")
_LIMIT_ASK = re.compile(r"최대|최소|상한|하한|의무|한도|허용|범위|반드시|제한")
_GENERIC = {"권장", "추천", "설정", "사용", "횟수", "회", "번", "맞추", "정도", "이내"}


def _counts(text):
    return [str(_KOREAN.get(n, n)).lstrip("0") or "0" for n in _COUNT.findall(text)]


def complete(question, models, chunks, answer):
    if (len(models) != 1 or not _COUNT_ASK.search(question)
            or not re.search(r"권장|추천", answer)):
        return answer
    requests = [part for part in re.split(r"[?？.!。\n]", question)
                if _SETTING.search(part) and _COUNT_ASK.search(part)]
    if len(requests) != 1 or re.search(r"아니라|제외|말고|임시|진단|고장|실패", requests[0]):
        return answer
    if re.search(r"권장|추천", requests[0]) and not _LIMIT_ASK.search(requests[0]):
        return answer
    scope = recognition(question)
    if (list(scope.targets) != list(models) or scope.outside or scope.unknown
            or scope.ambiguous or scope.incomplete):
        return answer
    evidence = {c.chunk_id: c for c in chunks if c.document_id.startswith("MAN-")
                and c.chunk_type == "text" and models[0] in c.applicable_models}
    candidates = set()
    for line in answer.splitlines():
        if not re.search(r"권장|추천", line):
            continue
        plain = _CITATION.sub("", line)
        if re.search(r"않|아니|말고|금지|불가|대신|무제한|(?:제한|상한|하한).{0,8}없", plain):
            continue
        for cid in _CITATION.findall(line):
            source = evidence.get(cid)
            if source is None:
                continue
            for match in _PAIR.finditer(source.text):
                rule, advice = match["rule"].strip(), match["advice"]
                boundary, recommendation = _counts(rule), _counts(advice)
                named = recognition(rule + " " + advice)
                if (len(boundary) != 1 or len(recommendation) != 1 or boundary == recommendation
                        or set(_counts(plain)) != set(recommendation) or not _LIMIT.search(rule)
                        or re.search(r"\d", _COUNT.sub("", rule + " " + advice))
                        or named.outside or named.unknown or named.ambiguous or named.incomplete
                        or set(named.targets) - set(models)
                        or boundary[0] in _counts(_CITATION.sub("", answer))):
                    continue
                terms = set(tokenize(advice)) - _GENERIC
                if terms & set(tokenize(rule)) & set(tokenize(requests[0])) & set(tokenize(plain)):
                    candidates.add((cid, rule))
    if len(candidates) != 1:
        return answer
    cid, rule = candidates.pop()
    return f"{answer}\n{rule}. [{cid}]"
