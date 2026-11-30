"""Fill verifiable manual or brochure omissions in already cited support answers."""
import re
from decimal import Decimal

from src.common.model_codes import recognition
from src.generation.copy_batches import multiple_copy_limit
from src.generation.derived_reasoning import _eligible, _fmt

_REF = re.compile(r"\[(?:MAN|BRO|QSG)-[^\[\]\s]+#p\d+#\d+\]")
_SCAN_MENU = re.compile(r"[-•]?\s*\[PC로\]를 선택한 다음 \[파일로\]를 선택(?:하세요|합니다)\.\s*"
                        r"\[(MAN-[^\[\]\s]+#p\d+#\d+)\]")
_SCAN_FORMAT = re.compile(r"[-•]?\s*(?:여러\s*페이지를\s*(?:하나의|한|단일)\s*PDF\s*파일로\s*"
                          r"(?:저장하려면|묶으려면)\s*)?(?:파일\s*(?:형식|유형)을\s*)?"
                          r"\[PDF 다중 페이지\]로 설정(?:하세요|합니다)\.\s*\[(MAN-[^\[\]\s]+#p\d+#\d+)\]")
_MANUAL_REF = r"\[MAN-[^\[\]\s]+#p\d+#\d+\]"
_REDIAL_LIMIT = r"(?P<minutes>[1-9]\d*)분 간격으로 최대 (?P<attempts>[1-9]\d*)회"
_REDIAL_DRAFT = re.compile(
    r"(?:네\. )?팩스 자동 재다이얼이 \[설정\]이면 (?:상대방 )?회선이 (?:사용|통화) 중일 때 "
    + _REDIAL_LIMIT + r" (?:다시 겁니다|재다이얼합니다)\."
    r"(?: 기본 설정은 (?P<default>\[설정\]|\[해제\])입니다\.)? " + rf"(?P<ref>{_MANUAL_REF})"
)
_REDIAL_PROCEDURE = re.compile(
    r"자동으로 팩스 송신 시 회선이 사용 중이고 팩스 자동 재다이얼이 \[설정\]으로 설정된 경우 제품이 "
    + _REDIAL_LIMIT + r" 재다이얼됩니다\. 팩스 자동 재다이얼의 기본 설정은 (?P<default>\[설정\]|\[해제\])입니다\."
)
_COPY_COUNT_ANSWER = re.compile(
    r"(?:문서를 (?:넣고|로드하고) )?\(복사\)를 (?:누른 (?:다음|후)|누르고),? "
    r"다이얼 패드(?:로|를 사용하여) (?:원하는 )?(?:복사 )?매수를 입력(?:하세요|합니다)\."
    rf"(?: (?P<step>{_MANUAL_REF}))? "
    r"(?:(?P<model>[A-Z]+-[A-Z0-9]+)[은는] |다중 복사는 )?최대 (?P<copies>[1-9]\d*)매까지 "
    r"(?:스택/정렬할 수 있습니다|다중 복사를 지원합니다)\."
    rf"(?P<refs>(?: {_MANUAL_REF}){{1,2}})"
)
_NOISE = re.compile(r"소음 수준\s*\(\s*인쇄\s*/\s*저소음 인쇄\s*\):\s*LpAm\s*=\s*"
                    r"(\d{1,3}(?:\.\d+)?) dB\(A\)\s*/\s*(\d{1,3}(?:\.\d+)?) dB\(A\)")
_FAX = re.compile(r"전송 속도:\s*약\s*(\d{1,3}(?:\.\d+)?)\s*초\s*\(\s*ITU-T 테스트 차트\s*,\s*표준 해상도\s*,\s*JBIG\s*\)")
_MAC = re.compile(r"macOS\s*v?(\d{1,2})(?![\d.])", re.IGNORECASE)
_DENIAL = re.compile(r"없|않|아닙|아니|못|불가|불명|미기재|어렵|알 수 없|같습니다|동일합니다|차이\s*없")


def _intent(q):
    if (re.search(r"양면\s*복사", q) and re.search(r"순서|절차|단계", q)
            and not re.search(r"(?:매수|부수)[^.!?]{0,15}(?:빼|제외|생략|말고)", q)):
        return "duplex_copy_steps"
    if (re.search(r"AirPrint|iPrint\s*&\s*Scan", q, re.IGNORECASE) and _MAC.search(q)
            and re.search(r"\bdocx\b|워드\s*문서", q, re.IGNORECASE)):
        return "mac_print"
    if "인쇄" in q and re.search(r"말려|말림|말립니다|말리고", q) and "용지" in q:
        return "curl"
    if "봉투" in q and re.search(r"구김|구겨", q) and "레버" in q:
        return "envelope"
    if "특수 청소" in q and "잉크" in q and re.search(r"바로|잔량|부족|안전|괜찮|채우", q):
        return "head"
    if "소음" in q and "인쇄" in q and re.search(r"차이|줄어|감소", q) and not re.search(r"%|퍼센트|음압비|몇 배", q):
        return "noise"
    if "팩스" in q and "전송" in q and re.search(r"몇\s*초|시간|걸리", q):
        return "fax"
    if (re.search(r"Wi[-‑ ]?Fi\s*Direct", q, re.I) and "보안" in q
            and re.search(r"규격|표준|IEEE", q, re.I)):
        return "wireless_standard"
    if ("자동 전원 끄기" in q and re.search(r"전화선(?:에|을)?\s*연결(?:해|하여|했|된|한|되어)", q)
            and re.search(r"Off|해제", q, re.I) and not re.search(r"분리|뽑|연결을 끊", q)):
        return "phone_power"
    if "스캔" in q and "PDF" in q.upper() and "PC" in q.upper() and re.search(r"파일\s*(?:형식|유형)", q):
        return "scan_to_file"
    return None


def requested(question, models):
    if len(models) != 1 or not _intent(question):
        return False
    scope = recognition(question)
    return scope.safe_to_apply and scope.targets == tuple(models)


def _only(rows):
    rows = list(rows)
    return rows[0] if len(rows) == 1 else None


def _same_manual(row, anchor, model):
    return (_eligible(row, model) and row.document_id == anchor.document_id
            and row.source_url == anchor.source_url and row.version == anchor.version)


def _wireless_standard(q, text, cited):
    bands = re.findall(r"(?<![\d.])(\d+(?:\.\d+)?)\s*GHz", q, re.I)
    if len(bands) != 1 or re.search(r"인프라|제외|말고|아닌|미지원|지원(?:하지|되지)\s*않|지원\s*불가", q):
        return None
    # Only complete an affirmative, source-backed Direct security answer.
    claim = _REF.sub("", text).replace("**", "")
    if (not re.search(r"Wi[-‑ ]?Fi\s*Direct", claim, re.I)
            or not re.search(r"WPA2-PSK\s*\(AES\)\s*만\s*(?:지원|사용)(?:합니다|됩니다|할 수 있)", claim, re.I)
            or re.search(r"802\.11|IEEE|GHz|WPA3|WPA-PSK|WEP|TKIP|않|없|제외", claim, re.I)):
        return None
    spec = _only(c for c in cited if c.document_id.startswith("MAN-")
                 and "지원되는 프로토콜 및 보안 기능" in (c.section or "")
                 and "Wi-Fi Direct는 WPA2-PSK (AES)만 지원" in c.text)
    if not spec:
        return None
    # Restrict the lookup to the requested band's row; infrastructure and
    # the next band's Direct standard can both occur on the same PDF line.
    rows = re.findall(r"무선 LAN\s*\(([\d.]+)GHz\)\s*IEEE 802\.11[a-z/]+\(인프라 모드\),\s*"
                      r"(IEEE 802\.11[a-z/]+)\(Wi-Fi Direct\)", spec.text)
    direct = _only(standard for band, standard in rows if band == bands[0])
    if direct:
        return f"{text}\n{bands[0]}GHz 대역에서 Wi-Fi Direct의 무선 규격은 {direct}입니다. [{spec.chunk_id}]"


def _phone_power(text, model, cited, chunks):
    description = _only(c for c in cited if c.document_id.startswith("MAN-") and c.chunk_type == "text"
                        and "제품이 자동으로 꺼지도록 설정" in (c.section or "")
                        and re.search(r"전화선에 연결된 경우[^.]*제품은 전원 Off 모드로 전환되지 않습니다", c.text))
    if not description or "전화선" in text:
        return None
    setting = re.search(r"자동 전원 끄기[^.\n]*?Off로\s*(?:하면|설정하면|설정할 경우)[^.\n]*?"
                        r"(?:해제(?:됩니다|되어)|비활성화됩니다|자동으로 꺼지지 않습니다)[^.\n]*\.\s*"
                        + re.escape(f"[{description.chunk_id}]"), text.replace("**", ""), re.I)
    if not setting or text.count(f"[{description.chunk_id}]") != 1:
        return None
    row = _only(c for c in chunks if _same_manual(c, description, model) and c.chunk_type == "table_row"
                and re.search(r"\[자동 전원 끄기\]:[^\n]+Off로 설정할 경우 전원이 자동으로 꺼지지 않습니다", c.text))
    if row is None:
        return None
    # Attribute the Off setting to its table and the connection exception to the description.
    return (text.replace(f"[{description.chunk_id}]", f"[{row.chunk_id}]")
            + f"\n전화선이 연결되어 있으면 지정한 대기 시간이 지나도 전원 Off 모드로 전환되지 않습니다. [{description.chunk_id}]")


def _scan_menu_step(text, model, chunks, candidates, *, verify_draft):
    menu = re.search(r"(?:^|\n| / )\s*" + _SCAN_MENU.pattern, text)
    menu_ref = menu[1] if menu else None
    if not menu_ref or text.count(f"[{menu_ref}]") != 1 or any(c.chunk_id == menu_ref for c in chunks):
        return None
    overview = _only(c for c in chunks if _eligible(c, model) and c.document_id.startswith("MAN-")
                     and c.chunk_type == "text" and "문서를 단일 PDF 파일로 스캔" in (c.section or "")
                     and "[PDF 다중 페이지]" in c.text and f"[{c.chunk_id}]" in text)
    if not overview:
        return None
    if verify_draft:
        # Before grounding, certify both distinct, affirmative claims. A draft
        # already accepted by grounding only needs its missing menu citation.
        lines = [line.strip() for line in re.split(r"\r?\n| / ", text) if line.strip()]
        if (len(lines) != 2 or not any(_SCAN_MENU.fullmatch(line) for line in lines)
                or "[PDF 다중 페이지]로 설정합니다" not in overview.text
                or not any((ref := _SCAN_FORMAT.fullmatch(line)) and ref[1] == overview.chunk_id for line in lines)):
            return None
    # The draft may cite a real page from a different model or edition. Only
    # accept the exact referenced row under the overview's procedure heading.
    return _only(c for c in candidates if c.chunk_id == menu_ref and _same_manual(c, overview, model)
                 and c.chunk_type == "procedure" and (c.section or "").startswith(overview.section + " ›")
                 and re.search(r"\[PC로\] 옵션을 선택한 다음 OK를 누릅니다\.\s*\d+\. [^\n]*"
                               r"\[파일로\] 옵션을 선택한 다음 OK를 누릅니다\.", c.text))


def scan_menu_source(question, models, text, chunks, candidates):
    """Recover an explicitly cited scan procedure from the already ranked results."""
    if _intent(question) != "scan_to_file" or not requested(question, models):
        return None
    return _scan_menu_step(text, models[0], chunks, candidates, verify_draft=True)


def copy_count_source(question, models, text, chunks, candidates):
    """Verify an omitted, already cited multiple-copy specification against the panel procedure."""
    if (len(models) != 1 or re.search(r"[?？]\s*\S", question)
            or not re.search(r"복사\s*(?:매수|부수)(?:는|를)?\s*(?:어떻게\s*)?(?:지정|설정|입력)"
                             r"(?:하나요|합니까|하죠|할까요|해야\s*하나요)[?？.]?\s*$", question)):
        return None
    scope = recognition(question)
    if not scope.safe_to_apply or scope.targets != tuple(models):
        return None
    model = models[0]
    claim = _COPY_COUNT_ANSWER.fullmatch(" ".join(text.replace("**", "").split()))
    if not claim or claim["model"] not in (None, model):
        return None
    # Preserve both per-sentence and paragraph-end citation layouts.
    refs = _REF.findall(claim[0])
    if len(refs) != 2 or len(set(refs)) != 2:
        return None
    step = _only(c for c in chunks if f"[{c.chunk_id}]" in refs and _eligible(c, model)
                 and c.chunk_type == "procedure" and (c.section or "").startswith("복사 > ")
                 and re.search(r"\d+\. 문서를 로드합니다\.\s+\d+\. \(복사\)를 누릅니다\."
                               r"(?: LCD에 다음이 표시됩니다\.)?\s+\d+\. 다이얼 패드를 사용하여 매수를 입력합니다\.", c.text))
    if not step or claim["step"] not in (None, f"[{step.chunk_id}]"):
        return None
    spec_ref = next(ref for ref in refs if ref != f"[{step.chunk_id}]")
    if any(spec_ref == f"[{c.chunk_id}]" for c in chunks):
        return None
    return _only(c for c in candidates if f"[{c.chunk_id}]" == spec_ref and _same_manual(c, step, model)
                 and c.chunk_type == "table_row" and (c.section or "").endswith("› 복사 사양")
                 and multiple_copy_limit(c) == int(claim["copies"]))


def redial_source(question, models, text, chunks, candidates):
    """Recover a cited busy-line redial procedure after comparing all claimed settings."""
    if (len(models) != 1 or "팩스" not in question or "자동" not in question
            or not re.search(r"(?:사용|통화)\s*중", question)
            or not re.search(r"재다이얼|다시\s*(?:거|걸|건)", question)
            or re.search(r"수동|수신|해제|비활성|꺼진|끄면|(?:사용|통화)\s*중(?:이|은)?\s*(?:아니|아닌|아닐)", question)):
        return None
    scope = recognition(question)
    claim = _REDIAL_DRAFT.fullmatch(" ".join(text.replace("**", "").split()))
    if not claim or not scope.safe_to_apply or scope.targets != tuple(models):
        return None
    ref = claim["ref"][1:-1]
    if any(c.chunk_id == ref for c in chunks):
        return None
    procedure = _only(c for c in candidates if c.chunk_id == ref and c.document_id.startswith("MAN-")
                      and _eligible(c, models[0]) and c.chunk_type == "procedure"
                      and (c.section or "").endswith("팩스 송신 > 팩스 자동 재다이얼 설정 변경"))
    if not procedure or not any(_same_manual(c, procedure, models[0]) for c in chunks):
        return None
    rule = _REDIAL_PROCEDURE.match(" ".join(procedure.text.split()))
    if (rule and claim["minutes"] == rule["minutes"] and claim["attempts"] == rule["attempts"]
            and claim["default"] in (None, rule["default"])):
        return procedure
    return None


def _mac_print(q, model, text, cited, corpus):
    # The app's format limit and macOS AirPrint are different print paths.
    note = _only(c for c in cited if c.chunk_type == "footnote" and c.document_id.startswith("BRO-")
                 and "애플리케이션 인쇄는 PDF/JPG/BMP/PNG 파일 형식만 지원합니다" in c.text)
    setup = _only(c for c in cited if c.chunk_type == "procedure" and "AirPrint(macOS)를 사용하기 전에" in (c.section or "")
                  and "사용 팝업 메뉴" in c.text)
    if not note or not setup or ".docx" not in text.lower() or not re.search(r"Word|워드", text, re.IGNORECASE):
        return None
    version = _MAC.search(q)[1]
    os_row = _only(c for c in corpus if _eligible(c, model) and c.document_id == note.document_id
                   and c.version == note.version and c.source_url == note.source_url and c.chunk_type == "table_row"
                   and c.text.startswith("지원되는 운영 체제:") and note.chunk_id + "]" in c.text
                   and any(version in match.split("/") for match in re.findall(r"macOS v(\d+(?:/\d+)*)", c.text)))
    print_steps = _only(c for c in corpus if _eligible(c, model) and c.document_id == setup.document_id
                        and c.version == setup.version and c.source_url == setup.source_url
                        and c.chunk_type == "procedure" and (c.section or "").endswith("AirPrint(macOS)를 사용하여 인쇄")
                        and all(s in c.text for s in ("인쇄 절차는 응용 프로그램별로 다를 수", "파일 메뉴",
                                                      "프린터 팝업", "원하는 옵션을 선택", "프린트을 클릭")))
    if not os_row or not print_steps:
        return None
    lines = text.splitlines()
    declined = [idx for idx,line in enumerate(lines) if re.search(r"Word|워드",line,re.IGNORECASE)
                and re.search(r"나와 있지|확인할 수 없|기재되지|명시되지",line)
                and re.search(r"메뉴|조작|순서|단계",line)]
    if len(declined) != 1:
        return None
    lines[declined[0]] = (f"이 제품의 지원 운영 체제에는 macOS {version}도 포함됩니다. [{os_row.chunk_id}] "
                          f"Word 등 문서를 열 수 있는 앱에서 파일 > 프린트를 선택하고, AirPrint 프린터 목록에서 "
                          f"제품을 선택한 뒤 인쇄 옵션을 지정하고 프린트를 누릅니다. 설명서의 예시는 Safari이며 "
                          f"메뉴 표시는 앱에 따라 다를 수 있습니다. [{print_steps.chunk_id}]")
    return "\n".join(lines), [os_row, print_steps]


def _curl(text, cited):
    row = _only(c for c in cited if c.chunk_type == "table_row" and "인쇄 품질 개선" in (c.section or "")
                and re.search(r"후면 커버\(페이스업 배지용지함\)를 열고 인쇄된 용지가 배지용지함으로 배출되도록 합니다\.\s*"
                              r"(?:말리거나 구겨진 이미지: )?권장 인쇄 용지를 사용하지 않을 때는 프린터 드라이버에서 용지 말림 감소", c.text))
    if not row or "용지 말림 감소" not in text or re.search(r"후면 커버|페이스업",text):
        return None
    lines = text.splitlines()
    # In the two-column symptom table the parser can attach the following
    # crease row's loading check to the preceding paper-curl row.
    for i,line in enumerate(lines):
        if re.fullmatch(r"\s*[-•]?\s*용지가?\s*(?:용지함에\s*)?올바르게 적재되었는지 확인합니다\.\s*",
                        _REF.sub("",line).replace("**","")) and f"[{row.chunk_id}]" in line:
            lines[i] = f"후면 커버(페이스업 배지용지함)를 열고 인쇄물이 그쪽으로 나오도록 합니다. [{row.chunk_id}]"
            return "\n".join(lines)
    return None


def _envelope(text, cited):
    row = _only(c for c in cited if c.chunk_type == "table_row" and "인쇄 품질 개선" in (c.section or "")
                and re.search(r"토너 정착 향상 모드[^\n]+두꺼운 봉투를 선택합니다",c.text)
                and "봉투 구김:" in c.text and "봉투 위치로 내려져" in c.text)
    if not row or "내립" not in text and "내리" not in text:
        return None
    lines = text.splitlines()
    kept = [line for line in lines if not (f"[{row.chunk_id}]" in line and "두꺼운 봉투" in line
            and not re.search(r"정착|때에만|개선되지|조건|레버|후면|급지|올리|내리",line)
            and re.search(r"선택|설정",line))]
    return "\n".join(kept) if len(kept)!=len(lines) and kept else None


def _cleaning(text, cited):
    step = _only(c for c in cited if c.chunk_type == "procedure" and "프린트 헤드 청소" in (c.section or "")
                 and "많은 양의 잉크를 소모" in c.text and "잉크 양이 부족한 상태에서 청소를 시작하면 제품이 손상될 수 있습니다" in c.text)
    if not step or "절반" not in text or "여러 번" not in text:
        return None
    missing = []
    if not re.search(r"잉크.{0,8}(?:많이|많은 양|다량)|많은 양의 잉크", text):
        missing.append("특수 청소는 많은 양의 잉크를 소모합니다.")
    if not re.search(r"손상|고장", text):
        missing.append("잉크가 부족한 상태에서 시작하면 제품이 손상될 수 있습니다.")
    return f"{text}\n{' '.join(missing)} [{step.chunk_id}]" if missing else None


def _noise(text, cited):
    matched = [(c, m) for c in cited if c.chunk_type == "table_row" and c.document_id.startswith("BRO-")
               and "소음 수준" in (c.section or "") if (m := _NOISE.fullmatch(c.text.splitlines()[0]))]
    if len(matched) != 1 or not ("저소음" in text and "일반" in text):
        return None
    row, values = matched[0]
    normal, quiet = map(Decimal,values.groups())
    if quiet >= normal:
        return None
    # Only add a missing difference. Keep correction of an already disputed
    # measurement or a contradictory conclusion in the normal review path.
    rest = _REF.sub("",text)
    if _DENIAL.search(rest) or re.search(r"차이|감소량|감소폭|더\s*(?:큽|크다|큰)|증가", rest):
        return None
    for label, value in (("일반",normal),("저소음",quiet)):
        rest, count = re.subn(rf"{label}\s*인쇄[^\n,;\d]{{0,28}}{re.escape(_fmt(value))}\s*dB(?:\(A\))?", "", rest,
                              flags=re.IGNORECASE)
        if count != 1:
            return None
    if re.search(r"\d\s*(?:dB|데시벨)|[+-]?\d+(?:\.\d+)?\s*(?:만큼|정도)\s*(?:줄|낮)",rest,re.IGNORECASE):
        return None
    difference = _fmt(normal-quiet)
    return f"{text}\n저소음 인쇄의 소음 수준은 {_fmt(normal)} − {_fmt(quiet)} = {difference} dB만큼 낮습니다. [{row.chunk_id}]"


def _fax(q, model, text, cited):
    matched = [(c,m) for c in cited if c.chunk_type == "table_row" and c.document_id.startswith("BRO-")
               and "팩스 기능" in (c.section or "") if (m := _FAX.fullmatch(c.text.strip()))]
    rest = q.replace(model, "")
    quantities = re.findall(r"(?<![\d.,~+−-])([1-9]\d{0,4})\s*(?:쪽|페이지)",rest)
    # A nominal brochure time applies only to its measured test conditions.
    # Allow the named standard conditions, but not a different or negated one.
    conditions = re.sub(r"표준\s*해상도|ITU[- ]?T\s*테스트\s*차트|JBIG", "", q, flags=re.IGNORECASE)
    if (len(matched)!=1 or len(quantities)!=1 or re.search(r"\d",re.sub(r"[1-9]\d{0,4}\s*(?:쪽|페이지)","",rest))
            or not all(t in text for t in ("ITU-T","표준 해상도","JBIG"))
            or re.search(r"해상도|화질|정밀|컬러|사진|스캔|코덱|코딩|압축|MH|MR|JPEG|ECM|bps|dpi|"
                         r"제외|말고|아닌|아니|않|없이|이외|다른|대신|미사용|해제|비표준|실측|보장|"
                         r"접속|준비\s*시간|재전송|속도가?\s*(?:다른|변)|통신\s*시간.*포함",
                         conditions, re.IGNORECASE)):
        return None
    row, match = matched[0]
    rate, pages = Decimal(match[1]), int(quantities[0])
    total = _fmt(rate*pages)
    plain = _REF.sub("",text)
    if _DENIAL.search(plain) or re.search(r"총|합계|전체|모두|모든\s*페이지|\d+\s*(?:쪽|페이지)\s*(?:의|는|에|전송)", plain):
        return None
    times = re.findall(r"(?<![\d.])(\d+(?:\.\d+)?)\s*(초|분|시간)",plain)
    if times and (len(times) != 1 or times[0][1] != "초" or Decimal(times[0][0]) != rate
                  or not re.search(r"(?:전송\s*속도|페이지당|쪽당|한\s*(?:쪽|페이지))[^.!?\n]{0,45}\d",plain)):
        return None
    return (f"{text}\n사양의 페이지당 약 {_fmt(rate)}초를 적용하면 {pages}쪽의 페이지 전송 시간은 "
            f"약 {total}초입니다. [{row.chunk_id}]")


def _duplex_copy_steps(text, model, cited):
    """Restore the count entry between two cited menu actions in their original order."""
    if re.search(r"매수|몇\s*부|부수", text):
        return None
    path = re.compile(r"\[복사\]\s*(?:→|>)\s*(?=\[양면 복사\]\s*(?:→|>)\s*\[양면(?:⇒|→)양면\])")
    lines = text.splitlines(keepends=True)
    indices = [i for i, line in enumerate(lines) if path.search(line)]
    if len(indices) != 1:
        return None
    i = indices[0]
    line = lines[i]
    if len(path.findall(line)) != 1 or re.search(r"대신|아닌|아니|않|제외|생략|건너뛰|금지|없", line):
        return None
    step = _only(c for c in cited if c.document_id.startswith("MAN-") and c.chunk_type == "procedure"
                 and model in (c.section or "").rsplit(" › ", 1)[-1].split("/")
                 and f"[{c.chunk_id}]" in line and "[양면⇒양면]" in c.text
                 and re.search(r"(?m)^\d+\. \(복사\)를 누릅니다\.\s*"
                               r"\d+\. 다이얼 패드를 사용하여 매수를 입력합니다\.", c.text)
                 and re.search(r"매수를 입력합니다\.(?s:.*?)\[양면 복사\] 옵션을 선택합니다", c.text))
    if step is None:
        return None
    # Only the two layout menus are confirmed with OK. Keep the keypad step
    # separate so that a draft's “confirm each option” still refers to them.
    count_step = f"복사 버튼을 누른 뒤 다이얼 패드로 복사 매수를 입력합니다. [{step.chunk_id}]"
    lines[i] = count_step + "\n" + path.sub("", line)
    return "".join(lines)


def repair(question, models, text, chunks, corpus):
    if not requested(question, models) or not text:
        return None
    model = models[0]
    cited = [c for c in chunks if _eligible(c, model) and f"[{c.chunk_id}]" in text]
    if not cited:
        return None
    intent = _intent(question)
    if intent == "scan_to_file":
        step = _scan_menu_step(text, model, chunks, corpus, verify_draft=False)
        return (text, [*chunks, step]) if step else None
    if intent == "mac_print":
        result = _mac_print(question, model, text, cited, corpus)
        if not result:
            return None
        body, additional = result
        return body, list({c.chunk_id:c for c in [*chunks,*additional]}.values())
    if intent == "duplex_copy_steps":
        body = _duplex_copy_steps(text, model, cited)
    elif intent == "wireless_standard":
        body = _wireless_standard(question, text, cited)
    elif intent == "phone_power":
        body = _phone_power(text, model, cited, chunks)
    elif intent == "curl":
        body = _curl(text,cited)
    elif intent == "envelope":
        body = _envelope(text,cited)
    elif intent == "head":
        body = _cleaning(text,cited)
    elif intent == "noise":
        body = _noise(text,cited)
    else:
        body = _fax(question,model,text,cited)
    return (body,chunks) if body else None
