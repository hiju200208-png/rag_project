"""Complete a cited device instruction using its linked procedure or model specification."""
import re
from decimal import Decimal

from src.common.model_codes import recognition
from src.generation.derived_reasoning import _eligible
from src.generation.duplex_limits import _ROW as _DUPLEX_ROW
from src.generation.duplex_limits import _SIZE as _PAPER_SIZE

_MAC = re.compile(r"(?<![A-Za-z])Mac(?:OS)?(?![A-Za-z])|맥", re.IGNORECASE)

def _topic(q):
    if (re.findall(r"\[([^\[\]]+)\]", q) == ["분리됨"] and re.search(r"VoIP|인터넷\s*전화", q, re.I)
            and "반복" in q and "팩스" in q and "모뎀" in q and re.search(r"ECM|오류\s*정정", q, re.I)
            and not re.search(r"아닌|아니라|대신|제외", q)):
        return "disconnected_fax"
    if "팩스" in q and re.search(r"맥|mac", q, re.IGNORECASE) and re.search(r"리눅스|Linux", q, re.IGNORECASE) and re.search(r"수신|송수신", q):
        return "pc_fax"
    if ("팩스" in q and re.search(r"(?<![a-z])legal\b|리걸", q, re.IGNORECASE) and "ADF" in q.upper()
            and not re.search(r"Mexico|India|멕시코|인도|Folio|Letter", q, re.IGNORECASE)
            and re.search(r"한\s*번|한꺼번|동시", q)):
        return "long_document"
    if "광택" in q and re.search(r"번지|번짐|축축|얼룩", q) and re.search(r"설정|메뉴", q):
        return "photo"
    if re.search(r"인쇄|출력", q) and "속도" in q and re.search(r"저소음|정숙|조용|소리.{0,8}줄", q) and re.search(r"끄|해제", q):
        return "quiet"
    if re.search(r"Windows|윈도우", q, re.IGNORECASE) and re.search(r"자동\s*양면\s*인쇄", q) and _PAPER_SIZE.search(q):
        return "duplex_size"
    return None


def requested(question, models):
    if len(models) != 1 or not _topic(question):
        return False
    scope = recognition(question)
    return scope.safe_to_apply and tuple(models) == scope.targets


def _one(items):
    items = list(items)
    return items[0] if len(items) == 1 else None


def _edition(c):
    return c.document_id, c.version, c.source_url


def _ref(c):
    return f"[{c.chunk_id}]"


def _disconnected_fax(text, chunks, anchors, corpus, owner):
    setting_effect = re.compile(r"\[기본\(VoIP 경우\)\]을 선택하면 모뎀 속도가 ([\d,]+)bps로 줄고 "
                                r"ECM\(오류 정정 모드\)이 해제됩니다\.")
    settings = _one(c for c in anchors if c.document_id.startswith("MAN-") and c.chunk_type == "procedure"
                    and (c.section or "").endswith("> 전화선 간섭/VoIP")
                    and setting_effect.search(c.text))
    if not settings:
        return None
    # Require the message, the recurring VoIP condition, and the link to this procedure on one table row.
    row = _one(c for c in corpus if _edition(c) == _edition(settings) and c.chunk_type == "table_row"
               and " > 오류 및 유지보수 메시지" in (c.section or "")
               and re.search(r"(?m)^\[분리됨\]:[^\n]*반복적으로 호출이 중지되고 VoIP[^\n]*"
                             r"호환성을 기본\(VoIP용\)으로 변경해보십시오\. → 관련 정보: 전화선 간섭/VoIP(?:\n|$)", c.text))
    if not row or _ref(row) in text or any(c.chunk_id == row.chunk_id and _edition(c) != _edition(row) for c in chunks):
        return None
    # Attribute only an affirmative setting recommendation and require its rated effects to be intact.
    plain = text.replace("**", "")
    scope = recognition(re.sub(r"\[(?:MAN|BRO|QSG)-[^\]]+\]", "", plain))
    if scope.status != "unspecified" and not (scope.safe_to_apply and scope.targets == (owner,)):
        return None
    expected = setting_effect.search(settings.text)[1].replace(",", "")
    contrary = re.compile(r"않|아니|아닌|말고|말아|마세요|마십시오|대신|제외|금지|필요 없|하지 말")
    sentences = list(re.finditer(r"[^.!?\n/]+[.!?]", text))
    effects = [match[0].replace("**", "") for match in sentences
               if text[match.end():].lstrip().startswith(_ref(settings))]
    if not any(not contrary.search(s) and "모뎀" in s and "속도" in s
               and [v.replace(",", "") for v in re.findall(r"([\d,]+)\s*bps", s, re.I)] == [expected]
               and re.search(r"ECM(?:\(오류 정정 모드\))?(?:은|는|이|가|을|를)?\s*(?:해제|비활성화)(?:됩|합|됩니|합니|하고|되고|된)", s)
               for s in effects):
        return None
    claim = _one(m for m in sentences if not contrary.search(m[0]) and "VoIP" in m[0] and "호환성" in m[0]
                 and re.search(r"\[기본\(VoIP 경우\)\](?:\*\*)?(?:으)?로\s*(?:변경|설정)"
                               r"(?:하세요|하십시오|합니다|하도록 권합니다|하는 것이 좋습니다)\.", m[0]))
    if not claim:
        return None
    tail = text[claim.end():]
    # Remove a generic receiving-problem reference only when it belongs to this same recommendation.
    prefix = _one(_ref(c) for c in anchors if _edition(c) == _edition(settings) and c.chunk_type == "table_row"
                  and (c.section or "").endswith("› 팩스 수신") and tail.lstrip().startswith(_ref(c)))
    if prefix:
        tail = tail.lstrip()[len(prefix):]
    revised = text[:claim.end()] + " " + _ref(row) + tail
    return revised, list({c.chunk_id: c for c in [*chunks, row]}.values())


def _duplex_size(text, chunks, anchors, corpus, owner):
    """Corroborate a Windows driver's existing paper-size claim with its manual's specification."""
    driver = _one(c for c in anchors if c.document_id.startswith("MAN-") and c.chunk_type == "procedure"
                  and (c.section or "").endswith("> 용지 양면에 인쇄(Windows)"))
    if not driver:
        return None
    selection = _one(re.findall(r"(?m)^자동 양면 인쇄 기능 사용 시 (\S+) 크기 용지를 선택합니다\.$", driver.text))
    if not selection or not _PAPER_SIZE.fullmatch(selection):
        return None
    # The same table can list other sizes for the tray and the manual feed slot.
    # Retain every automatic-duplex size cell, including conflicting ones.
    cell = _one((c, row[2]) for c in corpus if _edition(c) == _edition(driver) and c.chunk_type == "table_row"
                and (c.section or "").endswith("› 인쇄 용지 사양")
                for line in c.text.splitlines() if (row := _DUPLEX_ROW.fullmatch(line.strip())) and row[1] == "크기")
    if not cell or cell[1] != selection or _ref(cell[0]) in text:
        return None
    claim = re.compile(rf"자동\s*양면\s*인쇄(?:는|에는|에)\s*{re.escape(selection)}\s*(?:크기\s*)?(?:용지)?[를을]\s*"
                       r"선택(?:해야\s*(?:하므로|합니다\.)|하도록\s*(?:하며,|합니다\.)|합니다\.)")
    driver_ref = _ref(driver)
    target = _one((line, match) for line in text.splitlines() if driver_ref in line
                  and (match := claim.search(line)))
    if not target:
        return None
    line, match = target
    statement, _, tail = line.partition(driver_ref)
    scope = recognition(statement)
    if (scope.status != "unspecified" and not (scope.safe_to_apply and scope.targets == (owner,))
            or not re.fullmatch(r"(?:\s*\[(?:MAN|BRO|QSG)-[^\[\]]+#p\d+#\d+\])*\s*", tail)
            or match.end() > len(statement) or _PAPER_SIZE.search(statement[:match.start()])):
        return None
    # When the same line discusses another size, it must explicitly exclude that size.
    remainder = statement[match.end():]
    alternatives = [size for size in _PAPER_SIZE.findall(remainder) if size != selection]
    if remainder.strip() and (len(alternatives) != 1 or not re.fullmatch(
            r"[^.!?]*(?:되지 않습니다|할 수 없습니다|설정이 아닙니다)\.\s*", remainder)):
        return None
    spec = cell[0]
    rendered = [c for c in chunks if c.chunk_id == spec.chunk_id]
    if any(c != spec for c in rendered):
        return None
    cited = line.replace(driver_ref, f"{driver_ref} {_ref(spec)}", 1)
    return text.replace(line, cited, 1), chunks if rendered else [*chunks, spec]


def _pc_fax(lines, anchors, corpus):
    row = _one(c for c in anchors if c.document_id.startswith("BRO-") and c.chunk_type == "table_row"
               and (c.section or "").endswith("› PC 팩스") and
               re.fullmatch(r"PC 팩스:\s*수신\s*:\s*Windows 전용\s+송신\s*:\s*Windows, Linux\s*\(LPR/CUPS PC-FAX Send Driver\)", c.text))
    air = _one(c for c in corpus if c.document_id.startswith("MAN-") and c.chunk_type == "procedure"
               and (c.section or "").endswith("AirPrint를 사용하여 팩스 송신(macOS)")
               and "AirPrint는 흑백 팩스 문서만 지원합니다." in c.text and "이름에 - Fax가 있는 모델을 선택" in c.text)
    if not row or not air or air.product_line != row.product_line:
        return None
    # Keep all Windows/Linux and any separate Mac receive guidance from the draft.
    missing = [i for i,line in enumerate(lines) if _MAC.search(line)
               and "송신" in line and _ref(row) in line and "AirPrint" not in line
               and re.search(r"기재되어 있지|기재되지|기재되어 있지 않|미지원|지원되지 않|미기재|지원하지 않|없습니다", line)]
    if len(missing) != 1:
        return None
    index = missing[0]
    # A Mac-only clause may mention the brochure's Windows-only receive column.
    # A combined statement about the other platforms must survive unchanged.
    other_platforms = re.sub(r"Windows\s*전용\s*수신(?:\s*범위)?", "", lines[index], flags=re.IGNORECASE)
    if re.search(r"Windows|Linux|윈도우|리눅스", other_platforms, re.IGNORECASE):
        return None
    lines[index] = (f"Mac에서는 AirPrint로 흑백 팩스를 송신할 수 있습니다. 인쇄 대화상자에서 이름에 "
                         f"‘- Fax’가 있는 모델을 선택하고 수신자를 지정해 보냅니다. {_ref(air)}")
    if not any(_MAC.search(s) and re.search(r"팩스\s*수신.{0,16}(?:불가|지원되지|지원하지|전용)", s) for s in lines):
        lines.append(f"Mac에서 PC 팩스 수신은 지원하지 않습니다. 수신은 Windows 전용입니다. {_ref(row)}")
    return [row, air]


def _long_document(lines, anchors, corpus):
    fax = _one(c for c in anchors if c.document_id.startswith("BRO-") and c.chunk_type == "table_row"
               and (c.section or "").endswith("› 최대 팩스 크기") and "LEGAL(ADF 사용 시)" in c.text.upper())
    feed = _one(c for c in anchors if c.document_id.startswith("MAN-") and c.chunk_type == "text"
                and (c.section or "").endswith("자동 문서 공급장치(ADF)에 문서를 넣습니다.")
                and "ADF는 여러 페이지를 보관할 수 있으며" in c.text)
    if not fax or not feed or fax.product_line != feed.product_line:
        return None
    manual = [c for c in corpus if _edition(c) == _edition(feed)]
    step = _one(c for c in manual if c.section == feed.section and c.pdf_page == feed.pdf_page
                and "한 번에 한 페이지만 급지해야 합니다." in c.text)
    size = _one(c for c in manual if c.chunk_type == "table_row" and (c.section or "").endswith("각 작업에 맞는 용지 종류 및 용지 크기")
                and re.search(r"(?m)^낱장 › Legal ›", c.text))
    if not step or not size or not all(s in step.text for s in (
            "문서 지지대(1)를 들어 펼칩니다.", "용지 가이드(1)를 문서 크기에 맞춰 조정",
            "공급 롤러에 닿는 느낌이 들고 LCD에 [ADF Ready (ADF 준비)]가 표시될 때까지",
            "인쇄 면이 아래를 향하도록 하여 상단 가장자리부터")):
        return None
    limit = re.search(r"(?m)^\d+ (\d+(?:\.\d+)?)mm보다 큰 문서는 한 번에 한 페이지만 급지해야 합니다\.", step.text)
    legal = re.search(r"(?m)^낱장 › Legal › [\d.]+ x (\d+(?:\.\d+)?)mm ›", size.text)
    if not limit or not legal or Decimal(legal[1]) <= Decimal(limit[1]):
        return None
    if any("한 장씩" in s or "한 번에 한" in s or re.search(r"(?:한꺼번에|동시에|모두).{0,12}(?:넣을 수 있|넣으|넣어도|급지할 수 있)", s) for s in lines):
        return None
    lines.append(f"Legal은 길이가 {legal[1]}mm로 {limit[1]}mm를 초과하므로 여러 장을 한꺼번에 넣지 말고 "
                 f"한 번에 한 장씩 급지하십시오. {_ref(size)} {_ref(step)}")
    lines.append(f"ADF 문서 지지대를 펴고 용지 가이드를 문서 폭에 맞춥니다. 인쇄면이 아래로 향하게 하여 "
                 f"상단 가장자리부터 롤러가 잡고 LCD에 ADF Ready가 표시될 때까지 넣습니다. {_ref(step)}")
    return [fax, feed, step, size]


def _photo(lines, anchors, corpus, owner):
    trouble = _one(c for c in anchors if c.document_id.startswith("MAN-") and c.chunk_type == "table_row"
                   and "광택 사진 용지 사용 시 잉크가 얼룩지거나 축축" in c.text and "광택면(인쇄면)이 아래로" in c.text)
    if not trouble:
        return None
    menu = _one(c for c in corpus if _edition(c) == _edition(trouble) and c.chunk_type == "procedure"
                and "용지 크기 및 용지 유형 변경 ›" in (c.section or "") and c.text.startswith("1. 메뉴을 누릅니다.")
                and all(s in c.text for s in ("[General Setup (일반 설정)]", "[Paper Type (용지 종류)]",
                    "[Brother BP71] 또는 [Other Glossy (기타 광택)]를 선택합니다. OK", "각 용지를 즉시 꺼내어")))
    if not menu or "Other Glossy" in "\n".join(lines):
        return None
    steps = re.search(r"\(([^()]+)\) \[Tray Setting \(용지함 설정\)\]", menu.text)
    if not steps and "용지함 설정" in menu.text:
        return None
    tray = " > Tray Setting > 해당 용지함" if steps and owner in steps[1].split("/") else ""
    bad = [i for i,s in enumerate(lines) if ("설정" in s or "선택" in s) and ("Paper Type" in s or "제어판" in s)]
    if len(bad) != 1:
        return None
    lines[bad[0]] = (f"제어판에서 메뉴 > General Setup{tray} > Paper Type으로 이동합니다. "
                     f"Brother BP71 용지는 Brother BP71, 다른 광택지는 Other Glossy를 선택하고 각 단계에서 OK로 확인합니다. {_ref(menu)}")
    lines.append(f"배출된 광택지는 번짐이나 용지 걸림을 막기 위해 한 장씩 즉시 꺼냅니다. {_ref(menu)}")
    return [trouble, menu]


def _quiet(lines, anchors, corpus, question):
    intro = _one(c for c in anchors if c.document_id.startswith("MAN-") and (c.section or "").endswith("> 인쇄 소음 감소")
                 and "정숙 모드를 켜면 인쇄 속도가 느려집니다." in c.text)
    if not intro:
        return None
    step = _one(c for c in corpus if _edition(c) == _edition(intro) and c.chunk_type == "procedure"
                and (c.section or "").startswith(intro.section + " › ") and c.text.startswith("1. 메뉴을 누릅니다.")
                and "중지/나가기을 누릅니다." in c.text)
    if not step:
        return None
    options = re.findall(r"\[([^\[\]]+)\]", step.text)
    if len(options) != 5 or not all(ko in option for option,ko in zip(options, ("일반 설정","환경보호","저소음 모드","설정","해제"))) or step.text.count("OK를 누릅니다.") != 4:
        return None
    incorrect = [i for i,s in enumerate(lines) if ">" in s and ("끄" in s or "해제" in s or "Off" in s)]
    if len(incorrect) != 1 or ("중지/나가기" in lines[incorrect[0]] and "OK" in lines[incorrect[0]]):
        return None
    lines[incorrect[0]] = ("메뉴 > " + " > ".join(options[:3]+options[-1:]) + f" 순서로 선택합니다. "
                           f"각 단계에서 OK를 누르고 마지막에 중지/나가기를 누릅니다. {_ref(step)}")
    extra = [intro, step]
    if "디스플레이" in question or "화면" in question:
        speed = _one(c for c in anchors if c.document_id.startswith("BRO-") and (c.section or "").endswith("› 인쇄 속도(ESAT)"))
        display = _one(c for c in corpus if speed and _edition(c) == _edition(speed) and (c.section or "").endswith("› 디스플레이"))
        if not display or not re.fullmatch(r"디스플레이: 한 줄 LCD\(영문 \d+자\)",display.text) or not options[0].startswith("General Setup"):
            return None
        idx = [i for i,s in enumerate(lines) if "디스플레이" in s or "1열 LCD" in s]
        if len(idx)!=1 or re.search(r"\b(?:ipm|ppm)\b|속도|기본값|출고|OK|중지/나가기|전력|소비|해상도",
                                     lines[idx[0]], re.IGNORECASE):
            return None
        lines[idx[0]] = f"{display.text.removeprefix('디스플레이: ')}이므로 메뉴 이름은 영어로 표시됩니다. {_ref(display)}"
        extra.append(display)
    return extra


def repair(question, models, text, chunks, corpus):
    if not text or not requested(question, models):
        return None
    owner = models[0]
    anchors = [c for c in chunks if _eligible(c, owner) and _ref(c) in text]
    corpus = [c for c in corpus if _eligible(c, owner)]
    topic = _topic(question)
    if topic == "disconnected_fax":
        return _disconnected_fax(text, chunks, anchors, corpus, owner)
    if topic == "duplex_size":
        return _duplex_size(text, chunks, anchors, corpus, owner)
    lines = text.splitlines()
    if topic == "quiet":
        extra = _quiet(lines, anchors, corpus, question)
    elif topic == "photo":
        extra = _photo(lines, anchors, corpus, owner)
    elif topic == "long_document":
        extra = _long_document(lines, anchors, corpus)
    else:
        extra = _pc_fax(lines, anchors, corpus)
    if not extra:
        return None
    evidence = list({c.chunk_id: c for c in [*chunks,*extra]}.values())
    return "\n".join(lines), evidence
