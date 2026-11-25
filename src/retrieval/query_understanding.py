"""질문 이해 (B03): 규칙 기반으로 질문을 모델별·항목별 요구사항으로 나눈다. LLM·임베딩 호출 없음.

이 결과는 **질문에서 추출한 정보**이고 공식 문서로 검증된 사실이 아니다 (source="rule_extraction").
모델 특성(팩스 유무, 조작부 유형, 메뉴 경로 등)은 여기서 판단하지 않는다 — 공식 근거·메타데이터로만 확인한다.

현재 사용처: retrieval.base.search_with()가 SearchOutcome.query_analysis에 붙여 돌려준다 (검색 순서·필터는 바꾸지 않음).
후속 B04·B05(모델별 재정렬, Top-K, Model Coverage@K·All-Evidence Recall@K)는 Requirement.coverage_key
(model, item)를 필수 근거 단위로 쓰도록 설계했다. 고정 quota가 아니라 요구사항별 충족 여부를 판정하기 위한 키다.

불확실하면 하나로 확정하지 않는다: 의도가 여럿이면 모두 남기고, 판단이 어려우면 fallback_required=True
(= 기존 검색 동작을 그대로 쓰라는 뜻). 공식 API 응답에는 넣지 않는다 (내부 인터페이스).
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

from src.common.model_codes import recognition
from src.common.model_recognition import (
    STATUS_AMBIGUOUS,
    STATUS_INCOMPLETE,
    STATUS_MIXED,
    STATUS_NONE,
    STATUS_OUT_OF_SCOPE,
    STATUS_UNKNOWN,
)

VERSION = "qu_v1"
MAX_REQUIREMENTS = 12  # 이보다 많이 쪼개지면 분해를 믿지 않고 fallback


# 조건 어미 '-면'. '화면·양면·앞면' 같은 명사와 목적 어미 '-려면'은 빼려고 동사·형용사 어간 끝 글자만 허용
_IF = r"(?:하|되|있|없|으|이|라|우|르|않|았|었|켜|꺼|쓰|나|보|오|가)면(?=\s|,|$)"


def _rx(*parts: str) -> re.Pattern:
    return re.compile("|".join(parts), re.IGNORECASE)


# --- 질문 의도 (B03-07). 여러 개가 동시에 붙을 수 있다 ---
INTENTS: dict[str, re.Pattern] = {
    "spec": _rx(r"사양", r"스펙", r"방식", r"무게", r"중량", r"크기", r"치수", r"높이", r"너비", r"깊이", r"속도", r"해상도",
                r"\bdpi\b", r"\bppm\b", r"용량", r"전압", r"전력", r"소음", r"메모리", r"규격", r"수명", r"온도", r"습도",
                r"몇\s*(?:매|장|kg|mm|초|분|개)", r"\d\s*(?:kg|mm|cm|dpi|ppm)"),
    "support": _rx(r"지원(?:하|되|합|돼|여부|\s*가능)", r"가능(?:한가|합니|해요|한지|여부|할까)", r"할\s*수\s*있",
                   r"쓸\s*수\s*있", r"되나요", r"됩니까", r"있나요", r"있습니까", r"탑재", r"사용\s*가능"),
    "menu_path": _rx(r"메뉴", r"경로", r"어디(?:에서|서|에)", r"설정\s*(?:화면|위치)", r"\[[^\]]{1,30}\]"),
    "how_to": _rx(r"방법", r"어떻게", r"하려면", r"하는\s*법", r"사용법", r"절차", r"순서", r"설정"),
    "setup": _rx(r"설치", r"초기\s*설정", r"처음", r"개봉", r"포장", r"드라이버", r"잉크\s*(?:주입|충전)", r"셋업"),
    "troubleshooting": _rx(r"오류", r"에러", r"걸림", r"걸렸", r"걸려", r"안\s*(?:돼|되|나와|나옵|됩|켜)", r"문제",
                           r"해결", r"메시지", r"깜박", r"번[지짐져]", r"줄무늬", r"흐[리릿려]", r"희미", r"되지\s*않",
                           r"고장", r"원인"),
    "maintenance": _rx(r"청소", r"세척", r"교체", r"클리닝", r"점검", r"보관", r"운반", r"소모품", r"토너", r"드럼",
                       r"보충", r"리필"),
    "comparison": _rx(r"비교", r"차이", r"다른\s*점", r"다르", r"둘\s*다", r"각각", r"어느\s*(?:쪽|모델|것)",
                      r"같은가", r"동일", r"다른가", r"달라", r"다릅"),
    "condition_exception": _rx(r"경우", r"때(?:는|에|만)?\b", _IF, r"조건", r"제외", r"예외", r"제한", r"외에", r"만\s*가능"),
    "numeric_range": _rx(r"범위", r"최대", r"최소", r"이상", r"이하", r"부터", r"까지", r"몇", r"얼마"),
    "feature_relation": _rx(r"동시에", r"함께", r"같이\s*(?:사용|쓰|쓸)", r"병행", r"중\s*하나", r"또는", r"혹은",
                            r"대신", r"없이"),
    # 공식 설명서로 답할 수 없을 가능성 (가격·구매·출시·보증·추천·타사)
    "evidence_risk": _rx(r"가격", r"비용", r"구매", r"출시", r"보증", r"추천", r"수리비", r"서비스\s*센터",
                         r"캐논", r"엡손", r"\bHP\b", r"삼성", r"A/S", r"판매", r"운영\s*시간"),
}

# 의도 → 필요한 근거 유형 (B03-09). 생성·B04가 '어떤 청크가 이 요구를 채우는가'를 판정할 때 쓴다
EVIDENCE_BY_INTENT = {
    "spec": "spec_table", "support": "support_statement", "menu_path": "menu_path", "how_to": "procedure",
    "setup": "procedure", "maintenance": "procedure", "troubleshooting": "troubleshooting",
    "condition_exception": "note_or_restriction", "numeric_range": "spec_table",
}
ANSWER_BY_INTENT = [  # 앞에 있을수록 우선 (질문당 하나의 대표 답변 형태)
    ("support", "yes_no"), ("menu_path", "menu_path"), ("spec", "value"), ("numeric_range", "value"),
    ("troubleshooting", "steps"), ("setup", "steps"), ("maintenance", "steps"), ("how_to", "steps"),
]

# --- 기능·연결 방식 (B03-08). 질문 표현만 분류하고 모델별 지원 여부는 판단하지 않는다 ---
FEATURES: dict[str, dict[str, re.Pattern]] = {
    "function": {"print": _rx(r"인쇄", r"프린트", r"출력"), "copy": _rx(r"복사", r"카피"),
                 "scan": _rx(r"스캔"), "fax": _rx(r"팩스", r"\bfax\b")},
    "connection": {"wired_lan": _rx(r"유선\s*(?:LAN|랜|네트워크)", r"이더넷", r"ethernet", r"LAN\s*케이블", r"랜\s*선"),
                   "wifi_direct": _rx(r"wi-?fi\s*direct", r"와이파이\s*다이렉트"),
                   "wireless_lan": _rx(r"무선", r"(?<![a-z])wi-?fi(?!\s*direct)", r"와이파이(?!\s*다이렉트)", r"\bWLAN\b"),
                   "usb": _rx(r"\bUSB\b(?!\s*(?:메모리|플래시))"), "nfc": _rx(r"\bNFC\b"),
                   "mobile": _rx(r"모바일", r"스마트폰", r"휴대폰", r"\b앱\b", r"iPrint", r"AirPrint", r"Mopria")},
    "os": {"windows": _rx(r"windows", r"윈도우"), "mac": _rx(r"\bmac", r"맥(?:북|OS)?\b"),
           "ios": _rx(r"\biOS\b", r"아이폰", r"iPhone", r"iPad"), "android": _rx(r"android", r"안드로이드"),
           "linux": _rx(r"linux", r"리눅스"), "chromeos": _rx(r"chrome\s*os", r"크롬\s*OS")},
    "device": {"computer": _rx(r"컴퓨터", r"\bPC\b", r"노트북"), "usb_storage": _rx(r"USB\s*(?:메모리|플래시)"),
               "memory_card": _rx(r"메모리\s*카드", r"SD\s*카드")},
    "io": {"duplex": _rx(r"양면"), "color": _rx(r"컬러", r"칼라", r"흑백", r"모노"),
           "paper": _rx(r"용지", r"봉투", r"엽서", r"라벨", r"\bA[3-6]\b", r"\bB5\b", r"레터", r"리갈", r"letter", r"legal"),
           "tray": _rx(r"용지함", r"트레이", r"수동\s*급지", r"다용도", r"급지")},
}

# 사양 항목 이름 (다중 항목 분해용). 일반 명사만 — 정답 값·문항 문구 아님
SPEC_ITEMS = ["무게", "중량", "크기", "치수", "인쇄 속도", "복사 속도", "스캔 속도", "속도", "해상도", "급지 용량",
              "배출 용량", "메모리 용량", "용량", "메모리", "전압", "소비 전력", "전력", "소음", "온도", "습도", "수명", "LCD",
              "인터페이스", "용지 크기", "용지 종류", "용지 무게"]

# 요구 항목 속성 (B03-09): 답에 무엇이 들어가야 하는가
ATTRIBUTES: dict[str, re.Pattern] = {
    "value": _rx(r"몇", r"얼마", r"수치", r"값"),
    "unit": _rx(r"\d\s*(?:kg|g|mm|cm|dpi|ppm|매|장|초|분|W|V|dB|MB|GB|%|℃)"),
    "range": _rx(r"범위", r"부터", r"까지", r"~"),
    "max": _rx(r"최대", r"최고", r"가장\s*많"),
    "min": _rx(r"최소", r"최저", r"가장\s*적"),
    "direction": _rx(r"방향", r"위쪽", r"아래쪽", r"앞면", r"뒷면", r"가로", r"세로", r"면이\s*(?:위|아래)"),
    "menu_name": _rx(r"메뉴", r"\[[^\]]{1,30}\]"),
    "menu_path": _rx(r"경로", r"어디(?:에서|서|에)"),
    "steps": _rx(r"방법", r"어떻게", r"순서", r"절차", r"하려면"),
    "pre_post_step": _rx(r"먼저", r"전에", r"다음(?:에)?", r"후에?", r"이후", r"끝나면"),
    "enable_disable": _rx(r"켜(?:기|려|고|는)?", r"끄(?:기|려|고|는)?", r"활성화", r"비활성화", r"해제", r"사용\s*안\s*함",
                          r"\bon\b", r"\boff\b"),
    "condition": _rx(r"경우", r"조건", _IF, r"때(?!문)"),
    "limitation": _rx(r"제한", r"제외", r"예외", r"불가", r"할\s*수\s*없", r"안\s*되"),
    "support": INTENTS["support"],
}

RELATIONS: dict[str, re.Pattern] = {
    "concurrent_use": _rx(r"동시에", r"함께\s*(?:사용|쓰|쓸)", r"같이\s*(?:사용|쓰|쓸)", r"병행"),
    "mutually_exclusive": _rx(r"동시에\s*(?:사용|쓸|쓰)\S*\s*수\s*없", r"중\s*하나만", r"둘\s*중", r"대신"),
    "alternative": _rx(r"또는", r"혹은", r"아니면"),
    "conditional": _rx(r"경우", _IF, r"때(?:는|에|만)"),
}

# 제품군 공통 범위 표현 (특정 모델 + 공통 사양이 섞인 질문)
COMMON_SCOPE = _rx(r"모든\s*모델", r"전\s*모델", r"공통", r"제품군", r"시리즈", r"잉크젯\s*모델", r"레이저\s*모델",
                   r"모델\s*(?:전부|모두)")
# 문장 끝·접속어·'~하고,' 연결에서 조각을 나눈다
# 모델군 이름으로 비교 대상을 지목 ("DCP 모델과 다른 점"). 특정 모델 코드가 아니라 모델군 접두어 + 모델/제품
_FAMILY_MENTION = re.compile(r"(?<![A-Za-z0-9-])(DCP|MFC|HL)\s*(?:모델|제품|기종|시리즈)", re.IGNORECASE)
_CLAUSE_SPLIT = re.compile(r"[?？!]\s*|(?<=[.。])\s+|(?<=고),\s+|\s(?:그리고|또한|그리고\s*나서|그다음에?|그\s*다음에?)\s")
# "일반 모드와 저소음 모드에서 각각" 같은 한 항목의 조건 변형 두 개
_VARIANT = re.compile(r"(\S+(?:\s\S+)?)(?:와|과)\s+(\S+(?:\s\S+)?)")
_PARTICLE_TAIL = re.compile(r"(?:에서|에|의|은|는|이|가|을|를|으로|로)$")


@dataclass(frozen=True)
class Requirement:
    """하나의 필수 근거 단위. B04의 Model Coverage@K·All-Evidence Recall@K는 coverage_key 기준으로 센다."""

    requirement_id: str               # R1, R2 … (질문 안에서만 유일)
    model: str | None                 # 이 요구가 적용되는 지정 모델 하나. None = 모델 미지정 또는 제품군 공통
    scope_kind: str                   # model_specific | inherited | family_common | unspecified
    item: str | None                  # 사양 항목 또는 기능 라벨 (예: "무게", "connection:wired_lan"). 없으면 None
    features: tuple[str, ...]         # 조각의 기능·연결·OS·장치·입출력 라벨 ("function:fax" 등)
    intents: tuple[str, ...]
    expected_evidence_type: tuple[str, ...]  # spec_table·support_statement·menu_path·procedure·troubleshooting·note_or_restriction
    answer_type: str                  # value | yes_no | menu_path | steps | explanation
    attributes: tuple[str, ...]       # value·unit·range·max·min·direction·menu_name·menu_path·steps·… (B03-09)
    conditions: tuple[str, ...]       # 질문에 적힌 조건·예외 표현 원문 조각
    clause: str                       # 이 요구가 나온 질문 조각 (원문)

    @property
    def coverage_key(self) -> tuple[str | None, str | None]:
        return (self.model, self.item)


@dataclass(frozen=True)
class QueryAnalysis:
    version: str
    normalized_query: str
    requested_models: tuple[str, ...]
    model_recognition_status: str
    unresolved_mentions: dict[str, tuple[str, ...]]   # outside·unknown·ambiguous·incomplete (확정하지 않은 언급)
    question_intents: tuple[str, ...]
    features: dict[str, tuple[str, ...]]               # function·connection·os·device·io
    relation_types: tuple[str, ...]                    # comparison·multi_item·multi_part·concurrent_use·mutually_exclusive·…
    requirements: tuple[Requirement, ...]
    model_dependency_hint: str | None                  # 모델 미지정일 때만: model_dependent_likely | common_possible (추정)
    confidence_status: str                             # high | medium | low
    fallback_required: bool                            # True = 분해 결과를 쓰지 말고 기존 검색 동작 유지
    fallback_reasons: tuple[str, ...] = ()
    # 확정 모델과 다른 모델군을 비교 대상으로 지목 ("MFC-T930DW … DCP 모델과 다른 점" → ("DCP",)). 추출값일 뿐
    compared_families: tuple[str, ...] = ()
    source: str = "rule_extraction"                    # 공식 문서로 검증된 사실이 아님
    extra: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        d = asdict(self)
        for r, req in zip(d["requirements"], self.requirements, strict=True):
            r["coverage_key"] = list(req.coverage_key)
        return d


def _matches(patterns: dict[str, re.Pattern], text: str) -> tuple[str, ...]:
    return tuple(name for name, rx in patterns.items() if rx.search(text))


def _features(text: str) -> dict[str, tuple[str, ...]]:
    out = {}
    for group, items in FEATURES.items():
        found = _matches(items, text)
        if found:
            out[group] = found
    return out


def _spec_items(text: str) -> list[str]:
    """질문에 나온 사양 항목 (등장 순서). 긴 이름부터 찾아 '인쇄 속도' 안의 '속도'를 따로 세지 않는다."""
    spans: list[tuple[int, str]] = []
    taken = [False] * len(text)
    for item in sorted(SPEC_ITEMS, key=len, reverse=True):
        for m in re.finditer(re.escape(item).replace(r"\ ", r"\s*"), text, re.IGNORECASE):
            if not any(taken[m.start():m.end()]):
                spans.append((m.start(), item))
                for i in range(m.start(), m.end()):
                    taken[i] = True
    return list(dict.fromkeys(item for _, item in sorted(spans)))


def _clause_items(text: str) -> list[str | None]:
    """조각 안의 필수 근거 항목. 사양 항목이 우선이고, 기능 범주가 둘 이상이면 각각 항목 (예: "복사와 스캔 해상도")."""
    items: list[str | None] = list(_spec_items(text))
    feats = _features(text)
    funcs = feats.get("function", ())
    if len(funcs) >= 2 or not items:
        items += [f"function:{f}" for f in funcs]
    if not items:
        items += [f"connection:{c}" for c in feats.get("connection", ())]
    if RELATIONS["concurrent_use"].search(text) or RELATIONS["mutually_exclusive"].search(text):
        # 동시 사용·상호 배제 질문은 관련 기능 각각이 필수 근거 (예: 양면 인쇄 + Wi-Fi Direct)
        items += [f"{g}:{f}" for g in ("function", "connection", "io") for f in feats.get(g, ())
                  if f"{g}:{f}" not in items]
    return items or [None]


def _variants(clause: str, items: list[str | None], n_models: int) -> list[str]:
    """한 모델·한 항목을 'A와 B … 각각'으로 묻는 질문의 조건 변형 (원문 조각). 아니면 빈 목록.

    예: "작동 시 습도와 보관 시 습도 범위는 각각" → 항목 하나를 두 필수 근거로 나눈다. 값은 해석하지 않는다.
    """
    if "각각" not in clause or n_models != 1 or len([i for i in items if i]) > 1:
        return []
    m = _VARIANT.search(clause)
    if not m:
        return []
    left = m.group(1).strip()
    right = _PARTICLE_TAIL.sub("", re.sub(r"\s*각각$", "", m.group(2).strip()))
    return [left, right] if left and right and left != right else []


def _answer_type(intents: tuple[str, ...]) -> str:
    for intent, kind in ANSWER_BY_INTENT:
        if intent in intents:
            return kind
    return "explanation"


def _conditions(text: str) -> tuple[str, ...]:
    """조건·예외 표현이 있는 어절 조각 (원문). 해석하지 않고 그대로 넘긴다."""
    out = []
    for m in re.finditer(r"[^\s,]*(?:경우|때(?:는|에|만)?|조건|제외|예외|제한)[^\s,]*|[^\s,]*" + _IF, text):
        out.append(m.group(0))
    return tuple(dict.fromkeys(out))



# B03 STRUCTURE extension: explicit query hints only. Keep the v1 requirements,
# coverage keys, fallback and evidence types unchanged for existing B04/B05.
# Label lists are local to an explicit reference introducer. Reject measurements,
# decimals, ranges and model fragments rather than treating them as labels.
_STRUCTURE_REF_HEAD = re.compile(
    r"(?P<kind>그림|도해|도면|도식|일러스트|각주|주석)\s*(?:번호\s*)?",
    re.IGNORECASE,
)
_STRUCTURE_REF_NUMBER = re.compile(
    r"(?<![A-Za-z0-9-])(?P<label>\d{1,3}(?:\s*[-–]\s*[A-Za-z])?)"
    r"(?![\dA-Za-z-]|\.\d|\s*[-–]|\s*(?:mm|cm|kg|g|dpi|ppm|ipm|매|장|쪽|초|분|%|인치|번부터|부터|이상|이하))",
    re.IGNORECASE,
)
_STRUCTURE_REF_JOIN = re.compile(r"\s*(?:와|과|및|또는|,|·|/|랑)\s*")
_STRUCTURE_NUMBER_HEAD = re.compile(r"(?<![가-힣])번호\s*")
_STRUCTURE_QSG = re.compile(r"\bQSG\b|빠른\s*설정\s*가이드", re.IGNORECASE)
_STRUCTURE_BRANCH = re.compile(r"(?<![A-Za-z0-9-])\d{1,3}\s*[-–]\s*[A-Za-z](?![A-Za-z0-9-])")
_STRUCTURE_FIGURE = _rx(r"그림", r"도해", r"도면", r"도식", r"일러스트")
_STRUCTURE_NOTE = _rx(r"각주", r"주석", r"참고\s*(?:표시|사항)")
_STRUCTURE_PANEL = _rx(r"제어판", r"조작\s*(?:부|패널)", r"컨트롤\s*패널")
_STRUCTURE_ICON = _rx(r"아이콘", r"기호", r"버튼\s*그림", r"표시등")
_STRUCTURE_LOCATION = _rx(r"위치", r"어디", r"어느\s*쪽", r"어느\s*부분")
_STRUCTURE_CAPTION = _rx(r"캡션", r"그림\s*설명", r"도해\s*설명", r"표\s*제목")
_STRUCTURE_TABLE = _rx(r"표\s*(?:의|에서|에|안|속|행|열|머리글|제목)", r"사양표", r"설정표", r"행\s*과\s*열", r"열\s*과\s*행")
# Allow common Korean particles only at a word boundary. In particular,
# do not find a direction within another Korean word.
def _structure_word(*words: str) -> re.Pattern:
    particles = r"(?:에서|으로|부터|까지|와|과|은|는|이|가|을|를|의|로|에|도|만)?"
    return re.compile(r"(?<![가-힣A-Za-z])(?:" + "|".join(words) + ")" + particles + r"(?![가-힣A-Za-z])")


_STRUCTURE_DIMENSION = _rx(r"치수", r"크기", r"길이", r"(?<![A-Za-z])(?:mm|cm)(?![A-Za-z])", r"밀리미터", r"센티미터")
_STRUCTURE_PHYSICAL = _structure_word("너비", "폭", "높이", "깊이")
_STRUCTURE_RESOLUTION = _rx(r"해상도", r"(?<![A-Za-z])dpi(?![A-Za-z])")
_STRUCTURE_ARTIFACT = _rx(r"줄무늬", r"줄\s*이\s*생", r"줄\s*이\s*나", r"띠\s*모양", r"밴딩")
_STRUCTURE_AXES = {
    "width": _structure_word("너비", "폭", "가로"),
    "height": _structure_word("높이"),
    "depth": _structure_word("깊이"),
    "vertical": _structure_word("세로"),
}
_STRUCTURE_RESOLUTION_AXES = {
    "horizontal": _structure_word("가로", "수평"),
    "vertical": _structure_word("세로", "수직"),
}
_STRUCTURE_DIRECTIONS = {
    "front": _structure_word("앞면", "앞쪽"), "rear": _structure_word("뒷면", "뒤쪽"),
    "left": _structure_word("왼쪽", "좌측"), "right": _structure_word("오른쪽", "우측"),
    "up": _structure_word("위쪽", "위로"), "down": _structure_word("아래쪽", "아래로"),
}
# Explicit region expressions found in the public manual corpus. No inference
# from language, location or model code, and no country-group membership mapping.
_STRUCTURE_REGION_NAME = r"(?:홍콩|대만|대한민국|한국|뉴질랜드|호주|인도|필리핀|기타\s*국가)"
_STRUCTURE_REGION = re.compile(
    r"(?<![가-힣A-Za-z])" + _STRUCTURE_REGION_NAME
    + r"(?:\s*(?:및|와|과|,|·)\s*" + _STRUCTURE_REGION_NAME + r")*"
    + r"\s*(?:의\s*경우|에서|용|제외)(?:는|의|만|도|을|를)?(?![가-힣A-Za-z])"
)


_STRUCTURE_CONDITION = re.compile(
    r"(?:[^\s,;:?!()\[\]{}]+\s+){0,4}[^\s,;:?!()\[\]{}]*(?:의\s*경우|인\s*경우|일\s*때|만\s*해당|전용|제외|예외|조건|제한)"
)
_STRUCTURE_UNITS = re.compile(
    r"(?<![A-Za-z])(?:g\s*/\s*m[²2]|g\s*/\s*m\^2|kg|mm|cm|dpi|ppm|ipm|dB|MB|GB|kW|W|V|℃|%|인치|매|페이지)(?![A-Za-z])",
    re.IGNORECASE,
)
_STRUCTURE_PATH = re.compile(r"\[([^\[\]\r\n]{1,40})\]")
_STRUCTURE_SYMBOL = re.compile(r"(?<!\*)\*{1,3}(?!\*)")


def _structure_refs(clause: str, figure: bool, note: bool) -> list[dict]:
    refs: list[dict] = []
    seen: set[tuple[str, str]] = set()

    def add(kind: str, label: str) -> None:
        label = re.sub(r"\s+", "", label).replace("–", "-").upper()
        if (kind, label) not in seen:
            seen.add((kind, label))
            refs.append({"kind": kind, "label": label})

    def read_list(pos: int, kind: str) -> None:
        # Limit a single list to eight explicit labels; never scan ahead for
        # unrelated numbers, and do not consume another reference introducer.
        for _ in range(8):
            prefix = re.match(r"\s*\(?\s*", clause[pos:])
            pos += prefix.end()
            match = _STRUCTURE_REF_NUMBER.match(clause, pos)
            if not match:
                break
            end = match.end()
            closing = re.match(r"\s*\)", clause[end:])
            if closing:
                end += closing.end()
                if re.match(r"\s*(?:mm|cm|kg|g|dpi|ppm|ipm|매|장|쪽|초|분|%|인치)", clause[end:], re.IGNORECASE):
                    break
            add(kind, match["label"])
            join = _STRUCTURE_REF_JOIN.match(clause, end)
            if not join:
                break
            pos = join.end()

    for m in _STRUCTURE_REF_HEAD.finditer(clause):
        read_list(m.end(), "footnote" if m["kind"] in {"각주", "주석"} else "figure")
    # An unqualified 'number' in a clause with both a figure and note is
    # ambiguous. Do not bind it to either one.
    if figure != note:
        for m in _STRUCTURE_NUMBER_HEAD.finditer(clause):
            read_list(m.end(), "figure" if figure else "footnote")
    # Only explicit guide context can introduce unqualified branch labels.
    # They are step labels, not an inferred figure or a step dependency.
    if (figure or _STRUCTURE_QSG.search(clause)) and not note:
        for m in _STRUCTURE_BRANCH.finditer(clause):
            if _STRUCTURE_REF_NUMBER.match(clause, m.start()):
                label = re.sub(r"\s+", "", m.group()).replace("–", "-").upper()
                if ("figure", label) not in seen:
                    add("figure" if figure else "step", label)
    return refs


def _structure_hints(clause: str, requirements: list[Requirement]) -> dict | None:
    """Extract explicit structure needs; never assert document/model facts.

    One hint per clause preserves co-occurrence without inventing a model/value
    or symbol/direction mapping. A consumer must independently validate the
    complete evidence group. No current search policy consumes these hints.
    """
    figure = bool(_STRUCTURE_FIGURE.search(clause))
    note = bool(_STRUCTURE_NOTE.search(clause))
    panel = bool(_STRUCTURE_PANEL.search(clause))
    icon = bool(_STRUCTURE_ICON.search(clause))
    location = bool(_STRUCTURE_LOCATION.search(clause))
    caption = bool(_STRUCTURE_CAPTION.search(clause))
    table = bool(_STRUCTURE_TABLE.search(clause))
    resolution = bool(_STRUCTURE_RESOLUTION.search(clause))
    physical = bool(_STRUCTURE_DIMENSION.search(clause) or _STRUCTURE_PHYSICAL.search(clause))
    artifact = bool(_STRUCTURE_ARTIFACT.search(clause))
    # Mixed contexts stay conservative; an axis must not be treated as a
    # physical dimension merely because it occurs in a resolution/symptom.
    dimension = physical and not resolution and not artifact
    axes = _matches(_STRUCTURE_AXES, clause) if dimension else ()
    resolution_axes = _matches(_STRUCTURE_RESOLUTION_AXES, clause) if resolution and not artifact else ()
    directions = (*axes, *(_matches(_STRUCTURE_DIRECTIONS, clause) if figure or panel else ()))
    refs = _structure_refs(clause, figure, note)
    regions = tuple(dict.fromkeys(m.group() for m in _STRUCTURE_REGION.finditer(clause)))
    menu = bool(re.search(r"메뉴|경로|하위\s*메뉴", clause))
    path_parts = tuple(_STRUCTURE_PATH.findall(clause)) if menu else ()
    hierarchy = menu and (len(path_parts) >= 2 or bool(re.search(r"→|›|하위\s*메뉴|상위\s*메뉴", clause)))
    conditions = tuple(dict.fromkeys([*(m.group(0).strip() for m in _STRUCTURE_CONDITION.finditer(clause)), *regions]))
    # A lone condition word is not a concrete condition value.
    condition = bool(conditions) or any("condition_exception" in r.intents for r in requirements)
    kinds = []
    evidence = []
    for applies, kind, types in (
        (figure, "figure_reference", ("figure", "figure_label")),
        (figure and dimension, "diagram_dimensions", ("figure_label", "spec_table")),
        (panel and icon, "panel_symbol", ("figure", "figure_label")),
        ((figure or panel) and location, "component_location", ("figure", "figure_label")),
        (caption, "caption", ("caption",)),
        (note, "footnote_reference", ("footnote", "note_or_restriction")),
        (table, "table_structure", ("spec_table",)),
        (hierarchy, "menu_hierarchy", ("menu_path",)),
        (dimension and bool(axes), "dimension_direction", ("spec_table",)),
        (bool(resolution_axes), "resolution_direction", ("spec_table",)),
        (bool(regions), "regional_condition", ("spec_table", "note_or_restriction")),
        (any(r["kind"] == "step" for r in refs), "guide_step_reference", ("procedure",)),
    ):
        if applies:
            kinds.append(kind)
            evidence.extend(types)
    # A condition on an explicit specification also needs scoped evidence.
    if condition and any("spec" in r.intents for r in requirements) and not kinds:
        kinds.append("conditional_spec")
        evidence.append("spec_table")
    # Ordinary numeric, procedure, support and menu questions stay unchanged.
    if not kinds:
        return None
    if condition:
        kinds.append("condition_exception")
        evidence.append("note_or_restriction")
    # Explicit symbol context only; remove paired markdown emphasis markers.
    symbol_text = re.sub(r"(?<!\*)\*\*(?![\s*])[^*\n]*?[^\s*]\*\*(?!\*)", " ", clause)
    symbols = tuple(dict.fromkeys(_STRUCTURE_SYMBOL.findall(symbol_text))) if (figure or note or icon) else ()
    units = tuple(dict.fromkeys(m.group(0) for m in _STRUCTURE_UNITS.finditer(clause)))
    numeric_attributes = tuple(dict.fromkeys(a for r in requirements for a in r.attributes
                                             if a in {"value", "unit", "range", "min", "max"}))
    if numeric_attributes and (table or dimension or note or condition):
        kinds.append("numeric_constraint")
    models = tuple(dict.fromkeys(r.model for r in requirements if r.model))
    items = tuple(dict.fromkeys(r.item for r in requirements if r.item))
    # Multiple model names in one clause are not enough to bind each item,
    # symbol or condition to a particular model. Keep all, signal ambiguity.
    ambiguous = (len(models) > 1 and (len(items) > 1 or bool(refs or symbols or conditions)))
    if (physical and resolution and resolution_axes) or any(r.scope_kind == "family_common" for r in requirements):
        ambiguous = True
    return {
        "requirement_ids": [r.requirement_id for r in requirements],
        "models": list(models), "items": list(items), "clause": clause,
        "intents": kinds, "expected_evidence_type": list(dict.fromkeys(evidence)),
        "references": refs, "symbols": list(symbols), "directions": list(directions),
        "conditions": list(conditions), "units": list(units),
        "resolution_axes": list(resolution_axes), "region_conditions": list(regions),
        "numeric_attributes": list(numeric_attributes),
        "menu_segments": list(path_parts), "ambiguous_binding": ambiguous,
        "source": "rule_extraction",
    }


def _structure_extra(requirements: list[Requirement], *, safe_models: bool,
                     reasons: list[str]) -> dict:
    by_clause: dict[str, list[Requirement]] = {}
    for req in requirements:
        by_clause.setdefault(req.clause, []).append(req)
    hints = [hint for clause, reqs in by_clause.items()
             if (hint := _structure_hints(clause, reqs)) is not None]
    if not hints:
        return {}
    # Only the legacy no-intent flag may be bypassed for *offline* structure
    # analysis. Existing fallback_required is never changed. Ambiguity, model
    # uncertainty, or capped requirements block downstream structure use.
    blocked = (not safe_models or any(r != "no_intent_matched" for r in reasons)
               or any(h["ambiguous_binding"] for h in hints))
    return {"structure": {"version": "structure_query_v1", "hints": hints,
                          "eligible_for_matching": not blocked,
                          "production_enabled": False}}


def analyze(question: str) -> QueryAnalysis:
    rec = recognition(question)
    text = rec.normalized_query or ""
    targets = rec.targets
    intents = list(_matches(INTENTS, text))
    if len(targets) >= 2 and "comparison" not in intents:
        intents.append("comparison")  # 지정 모델 2개 이상이면 비교 질문으로 본다 (기존 검색의 비교 분기와 같은 기준)
    reasons: list[str] = []
    status = rec.status
    if status in (STATUS_UNKNOWN, STATUS_AMBIGUOUS, STATUS_INCOMPLETE, STATUS_MIXED):
        reasons.append(f"model_{status}")
    if status == STATUS_OUT_OF_SCOPE:
        reasons.append("model_out_of_scope")

    common_scope = bool(COMMON_SCOPE.search(text))
    clauses = [c.strip() for c in _CLAUSE_SPLIT.split(text) if c and c.strip()] or [text]
    requirements: list[Requirement] = []
    clause_scopes: list[tuple[str, ...]] = []
    for clause in clauses:
        own = recognition(clause).targets
        clause_common = bool(COMMON_SCOPE.search(clause))
        if own:
            scope, kind = list(own), "model_specific"
        elif clause_common:
            scope, kind = [None], "family_common"
        elif targets:
            scope, kind = list(targets), "inherited"  # 모델 없는 조각은 질문 전체의 모델을 따른다
        else:
            scope, kind = [None], "unspecified"
        clause_scopes.append(tuple(own))
        c_intents = _matches(INTENTS, clause) or tuple(intents)
        evidence = tuple(dict.fromkeys(EVIDENCE_BY_INTENT[i] for i in c_intents if i in EVIDENCE_BY_INTENT))
        if own and clause_common:
            scope = scope + [None]  # 특정 모델 + 제품군 공통 사양이 한 조각에 섞임 → 공통 요구를 따로 둔다
        items = _clause_items(clause)
        variants = _variants(clause, items, len(scope))
        for model in scope:
            for item in items:
                # 조건 변형이 있으면 항목 하나를 변형마다 별도 필수 근거로 ("습도|작동 시 습도", "습도|보관 시")
                for variant in variants or [None]:
                    requirements.append(Requirement(
                        requirement_id=f"R{len(requirements) + 1}", model=model,
                        scope_kind="family_common" if model is None and own else kind,
                        item=f"{item or 'value'}|{variant}" if variant else item,
                        features=tuple(f"{g}:{f}" for g, fs in _features(clause).items() for f in fs),
                        intents=c_intents, expected_evidence_type=evidence, answer_type=_answer_type(c_intents),
                        attributes=_matches(ATTRIBUTES, clause),
                        conditions=_conditions(clause) + ((variant,) if variant else ()), clause=clause))

    relations = list(_matches(RELATIONS, text))
    if "mutually_exclusive" in relations and "concurrent_use" in relations and not re.search(r"동시에\s*\S*\s*수\s*있", text):
        relations.remove("concurrent_use")  # "동시에 사용할 수 없" = 상호 배제
    if len(targets) >= 2:
        relations.insert(0, "comparison")
    if any("|" in (r.item or "") for r in requirements):
        relations.append("condition_variants")
    if len({r.item for r in requirements if r.item}) >= 2:
        relations.append("multi_item")
        if "multi_item" not in intents:
            intents.append("multi_item")
    if len({s for s in clause_scopes if s}) >= 2:
        relations.append("multi_part")  # 조각마다 적용 모델이 다름 → 질문 전체에 같은 필터를 걸면 안 되는 질문
    if common_scope and targets:
        relations.append("model_plus_family_common")
    own_families = {t.split("-")[0] for t in targets}
    compared = tuple(dict.fromkeys(m.group(1).upper() for m in _FAMILY_MENTION.finditer(text)
                                   if m.group(1).upper() not in own_families)) if targets and "comparison" in intents else ()
    if compared:
        relations.append("family_comparison")

    dependency = None
    if status == STATUS_NONE:
        # 추정일 뿐: 사양·지원 여부·메뉴는 모델마다 다를 수 있어 생성이 '모델별로 다름'을 밝힐지 판단할 재료로만 준다
        dependent = {"spec", "support", "menu_path"} & set(intents) or {"fax", "wired_lan"} & {
            f for fs in _features(text).values() for f in fs}
        dependency = "model_dependent_likely" if dependent else "common_possible"

    if not intents:
        reasons.append("no_intent_matched")
    if len(requirements) > MAX_REQUIREMENTS:
        reasons.append("too_many_requirements")
        requirements = requirements[:MAX_REQUIREMENTS]
    if reasons:
        confidence = "low"
    elif len(intents) >= 4 or "multi_part" in relations or dependency == "model_dependent_likely":
        confidence = "medium"
    else:
        confidence = "high"
    unresolved = {k: v for k, v in (("outside", rec.outside), ("unknown", rec.unknown),
                                     ("ambiguous", rec.ambiguous), ("incomplete", rec.incomplete)) if v}
    return QueryAnalysis(
        version=VERSION, normalized_query=text, requested_models=targets, model_recognition_status=status,
        unresolved_mentions=unresolved, question_intents=tuple(intents), features=_features(text),
        relation_types=tuple(dict.fromkeys(relations)), requirements=tuple(requirements),
        model_dependency_hint=dependency, confidence_status=confidence, fallback_required=bool(reasons),
        fallback_reasons=tuple(reasons), compared_families=compared,
        extra={"short_forms": rec.short_forms, **_structure_extra(
            requirements, safe_models=rec.safe_to_apply, reasons=reasons)})
