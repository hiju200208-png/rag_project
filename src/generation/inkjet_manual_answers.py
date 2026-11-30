"""Resolve an ink warning or a model-limited Scan To destination from linked PDF entries."""
import re

from src.common.model_codes import recognition

_MODEL = r"(?:MFC|DCP|HL)-[A-Z0-9]+"
_USB_OWNERS = re.compile(rf"이 기능은 ({_MODEL}(?:\s*/\s*{_MODEL})*)에(?:서)? 사용할 수 있습니다\.")
_OTHER_TOPIC = re.compile(r"용량|속도|해상도|파일\s*(?:형식|포맷)|포맷|비용|가격|보증|오류\s*코드|드라이버\s*설치|"
                          r"대안|대체\s*(?:방법|기능)|대신|추가로|무게|몇\s*(?:매|장|쪽|분|시간|밀리리터)|"
                          r"네트워크|무선|와이파이|양면|복사|팩스|정전|소비\s*전력|macOS|리눅스|GB\b|FAT\d*|dpi", re.IGNORECASE)


def _intent(question):
    if _OTHER_TOPIC.search(question):
        return None
    if (re.search(r"흑백\s*인쇄만", question) and re.search(r"윈도우|windows", question, re.IGNORECASE)
            and "드라이버" in question and "탭" in question and re.search(r"플러그|전원\s*코드", question)
            and not re.search(r"검정\s*잉크.{0,5}(?:도\s*부족|없|소진)|청소|헤드|카운터", question)):
        return "black_only"
    if (re.search(r"미디어로\s*스캔", question) and re.search(r"USB\s*(?:메모리|플래시|저장\s*장치)", question, re.IGNORECASE)
            and re.search(r"(?:PC|컴퓨터)\s*(?:를\s*)?(?:없이|사용하지\s*않고)|직접\s*저장|바로\s*저장", question, re.IGNORECASE)
            and not re.search(r"케이블|인쇄|사진|카드|설치|앱|드라이버|클라우드|업데이트|인식되지|고장", question)):
        return "media_scan"
    return None


def requested(question, models):
    if not question or len(models or ()) != 1 or not _intent(question):
        return False
    scope = recognition(question)
    return scope.safe_to_apply and scope.targets == tuple(models)


def _only(items):
    values = list(items)
    return values[0] if len(values) == 1 else None


def _pdf(c):
    return (c.document_type == "pdf" and c.pdf_page is not None and c.pdf_page > 0 and c.pdf_page_end in (None, c.pdf_page)
            and re.fullmatch(rf"{re.escape(c.document_id)}#p{c.pdf_page}#\d+", c.chunk_id))


def _edition(c):
    return c.document_id, c.version, c.source_url


def _black_only(owner, ranked, corpus):
    warning = _only(c for c in ranked if c.chunk_type == "table_row" and "오류 및 유지보수 메시지" in (c.section or "")
                    and "[흑백 인쇄만]:" in c.text and owner in c.applicable_models)
    if not warning:
        return None
    # The extracted two-column row interleaves the adjacent instruction to refill the ink.
    row = warning.text.rsplit("[흑백 인쇄만]:", 1)[1]
    if not re.search(r"\(Windows\).*?용지 종류를 일반 용지로 설정하고.*?회색조를 선택한.*?"
                     r"경우 제품을 흑백 프린터로 사용할 수 있습니다\.", row, re.DOTALL):
        return None
    manual = [c for c in corpus if _edition(c) == _edition(warning) and owner in c.applicable_models and _pdf(c)]
    continuation = _only(c for c in manual if c.chunk_type == "table_row" and c.section == warning.section
                         and c.pdf_page == warning.pdf_page + 1 and re.search(
                             r"다음 경우에는 잉크 탱크를 다시 채울 때까지 제품에서 모든 인쇄 작업이 중지되고"
                             r"[^.]*제품을 사용하지 못할 수도 있습니다\.[^\n]*제품 플러그를 뽑은 경우\.", c.text))
    settings = [c for c in manual if c.chunk_type == "procedure"
                and (c.section or "").endswith("프린터 드라이버 설정(Windows) › 기본 탭")]
    media = _only(c for c in settings if re.search(r"(?m)^\d+\. 용지타입 사용할 용지 종류를 선택합니다\.", c.text))
    color = _only(c for c in settings if re.search(r"(?m)^\d+\. 컬러/회색조 컬러 또는 회색조 인쇄를 선택합니다\.", c.text))
    if not (continuation and media and color):
        return None
    w, m, g, p = (f"[{c.chunk_id}]" for c in (warning, media, color, continuation))
    text = (f"{owner}에 [흑백 인쇄만]이 표시된 동안 일반 용지 이외의 용지를 선택하거나 컬러로 설정하면 "
            f"흑백 인쇄 조건을 충족하지 않습니다. {w}\n"
            f"Windows 프린터 드라이버의 [기본] 탭에서 [용지타입]을 [일반 용지]로 설정합니다. {w} {m}\n"
            f"같은 [기본] 탭의 [컬러/회색조]를 [회색조]로 선택하면 흑백 프린터로 사용할 수 있습니다. {w} {g}\n"
            f"이 상태에서 제품 플러그를 뽑으면 잉크 탱크를 다시 채울 때까지 모든 인쇄 작업이 중지되어 "
            f"제품을 사용하지 못할 수도 있습니다. {p}")
    return text, (warning, media, color, continuation)


def _media_scan(owner, ranked, corpus):
    anchor = _only(c for c in ranked if c.chunk_type == "table_row" and owner in c.applicable_models
                   and (c.section or "").endswith("› USB 플래시 드라이브 사양")
                   and re.search(r"(?m)^미디어로 스캔 파일 형식:", c.text))
    if not anchor:
        return None
    manual = [c for c in corpus if _edition(c) == _edition(anchor) and _pdf(c)]
    scope = _only(c for c in manual if c.pdf_page == anchor.pdf_page and c.section == anchor.section
                  and c.chunk_type == "text" and c.text.startswith("이 기능은 "))
    names = _USB_OWNERS.fullmatch(scope.text.strip()) if scope else None
    if not names:
        return None
    owners = re.split(r"\s*/\s*", names[1])
    if owner in owners or owner not in scope.applicable_models:
        return None
    known = set(owners).intersection(scope.applicable_models)
    procedure = _only(c for c in manual if c.chunk_type == "procedure"
                      and (c.section or "").endswith("스캔한 데이터를 USB 플래시 드라이브에 저장")
                      and c.text.startswith("문서를 스캔한 다음 컴퓨터를 사용하지 않고 USB 플래시 드라이브에 직접 저장합니다.")
                      and "[미디어로 스캔]" in c.text)
    if not known or not procedure or set(procedure.applicable_models) != known:
        return None
    brochure = _only(c for c in corpus if c.document_id.startswith("BRO-") and c.chunk_type == "table_row"
                     and c.product_line == anchor.product_line and c.applicable_models == [owner]
                     and (c.section or "").endswith("› Scan To 기능") and _pdf(c))
    if (not brochure or not re.fullmatch(r"Scan To 기능: (?:[\w ]+, )+[\w ]+", brochure.text.strip())
            or "파일" not in brochure.text or "USB" in brochure.text.upper()):
        return None
    text = (f"{owner}는 컴퓨터 없이 USB 메모리에 직접 저장하는 [미디어로 스캔]을 지원하지 않습니다. [{scope.chunk_id}] "
            f"이 모델의 브로슈어에도 USB 메모리는 스캔 대상으로 기재되어 있지 않습니다. [{brochure.chunk_id}]\n"
            f"설명서의 USB 플래시 드라이브 사양은 {'/'.join(owners)}에 적용되며, 제어판에서 [미디어로 스캔]을 "
            f"선택하는 절차도 해당 지원 모델용입니다. [{scope.chunk_id}] [{procedure.chunk_id}]")
    return text, (brochure, scope, procedure)


def certify(question, models, ranked, corpus):
    if not requested(question, models):
        return None
    anchors = [c for c in ranked if c.document_id.startswith("MAN-") and _pdf(c)]
    if _intent(question) == "black_only":
        return _black_only(models[0], anchors, corpus)
    return _media_scan(models[0], anchors, corpus)
