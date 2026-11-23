"""BM25용 토크나이저. 질문과 청크에 같은 함수를 쓴다.

Kiwi는 "DCP-T830DW"를 DCP / - / T / 830 / DW로 쪼갠다. 그러면 DCP·DW가 모든 모델 청크에 걸리고
T830과 T835를 구분하는 신호가 숫자 하나만 남는다. 그래서 모델 코드를 먼저 정규식으로 떼어
"dcpt830dw" 한 토큰으로 보존하고, 나머지 글만 Kiwi에 넣는다.
"""
from __future__ import annotations

import re
from functools import lru_cache

# DCP-T830DW, dcp t830dw, MFC-L2880DWXL, HL-L2464DW. 한글이 바로 붙어도 잡는다 (\b는 한글을 단어 글자로 봐서 못 씀)
MODEL_CODE = re.compile(r"(?<![A-Za-z0-9])(DCP|MFC|HL)[\s\-]?([A-Z])[\s\-]?(\d{3,4})([A-Z]{0,4})(?![A-Za-z0-9])",
                        re.IGNORECASE)

# 내용어만: 명사·수사·동사/형용사 어간·어근·영문·숫자·한자
KEEP_TAGS = {"NNG", "NNP", "NR", "VV", "VA", "XR", "SL", "SN", "SH", "VV-I", "VA-I", "VV-R", "VA-R"}


_PLACEHOLDER = "MODELCODE"


@lru_cache(maxsize=1)
def _kiwi():
    from kiwipiepy import Kiwi

    return Kiwi()


def model_token(match: re.Match) -> str:
    return "".join(match.groups()).lower()


def family_tokens(models: list[str]) -> list[str]:
    """모델 코드의 모델군 토큰: DCP-T830DW → 'dcp'. 설명서의 "DCP 모델은 …" 같은 문장과 맞추기 위해."""
    return sorted({m.split("-")[0].lower() for m in models})


def remove_model_codes(text: str, codes: list[str]) -> str:
    """text에서 codes에 해당하는 모델 코드만 지운다 (표기 변형 'dcp t830dw' 등도 같은 코드로 본다). 다른 코드는 남긴다."""
    drop = {re.sub(r"[^A-Z0-9]", "", c.upper()).lower() for c in codes}
    if not drop:
        return text
    return re.sub(r"\s+", " ", MODEL_CODE.sub(lambda m: " " if model_token(m) in drop else m.group(0), text)).strip()


def strip_model_codes(text: str) -> str:
    """모델 코드를 뺀 질문 (벡터 검색용). 코드만 있던 질문이면 원문 그대로."""
    rest = re.sub(r"\s+", " ", MODEL_CODE.sub(" ", text)).strip()
    return rest or text


def tokenize(text: str) -> list[str]:
    if not text or not text.strip():
        return []
    tokens = [model_token(m) for m in MODEL_CODE.finditer(text)]
    # 빈칸으로 지우면 "DCP-T830DW는"의 "는"이 동사 "늘다"로 분석된다. 영문 자리표시로 바꿔 조사가 제대로 붙게 한다.
    rest = MODEL_CODE.sub(f" {_PLACEHOLDER}", text)
    for t in _kiwi().tokenize(rest):
        if t.tag not in KEEP_TAGS or t.form == _PLACEHOLDER:
            continue
        form = t.form.lower()
        if t.tag == "SN":
            form = form.replace(",", "")  # 33,600 = 33600
        tokens.append(form)
    return tokens
