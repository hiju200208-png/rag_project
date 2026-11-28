"""Resolve a Mac management-tool restriction together with the manual's browser access instructions."""
import re

from src.common.model_codes import recognition
from src.generation.derived_reasoning import _eligible

_TOOLS = re.compile(r"관리 도구:\s*BRAdmin Light\s*,\s*EWS", re.IGNORECASE)
_LINK = re.compile(r"\[각주 ([a-z]+): 같은 브로슈어 PDF (\d+)쪽, ([^\s\]]+)\]")
_INLINE = re.compile(r"\[각주 ([a-z]+)\] (.+)")
_RESTRICTION = re.compile(r"Mac과 Linux에서는 미지원\.(?: https?://\S+에서 다운로드 가능)?")
_PASSWORD_LOCATION = re.compile(
    r"기본\s*(?:암호|비밀번호)(?:를|는|의|가|은|이)?\s*"
    r"(?:어디|어느\s*(?:쪽|곳|위치)|어떤\s*위치|(?:찾|확인)[가-힣\s]{0,12}(?:곳|위치)|표시\s*위치|위치)")
_OTHER_TASK = re.compile(
    r"Windows|윈도우|Linux|리눅스|Android|안드로이드|iOS|아이폰|BRAdmin\s*Pro|"
    r"인증서|포트|고정\s*IP|SSID|암호화|[Ww]i-?[Ff]i|초기화|재설정|복구|분실|잊어|"
    r"비밀번호\s*변경|암호\s*변경|펌웨어|원격\s*접속|외부망|추가로|또한|설치|다운로드|"
    r"스캔|인쇄|팩스|복사|USB|SNMP|LDAP|VPN|쿠키|자바스크립트|버전\s*번호|"
    r"요금|금액|비용|가격|전력|무게|평량|용량|치수|얼마|몇\s*(?:대|개|자|자리|분|초|원)|"
    r"(?:암호|비밀번호)\s*(?:값|자체|문자열|길이)|(?:암호|비밀번호)(?:는|가|로)?\s*(?:무엇|뭐|뭔)|"
    r"(?:맥|macOS?)\s*(?:대신|말고|아닌|이외)|(?:https?://|\bIP[vV][46])", re.IGNORECASE)


def requested(question, models):
    scope = recognition(question)
    return bool(len(models) == 1 and scope.safe_to_apply and scope.targets == tuple(models)
                and not _OTHER_TASK.search(question)
                and not re.search(r"\d", re.sub(r"(?:DCP|MFC|HL)-[A-Z0-9]+", "", question, flags=re.IGNORECASE))
                and re.search(r"(?<![A-Z0-9])BRAdmin\s+Light(?![A-Z0-9])", question, re.IGNORECASE)
                and re.search(r"맥|매킨토시|mac(?:OS)?", question, re.IGNORECASE)
                and re.search(r"EWS|웹\s*기반\s*관리", question, re.IGNORECASE)
                and "브라우저" in question and re.search(r"주소|URL", question, re.IGNORECASE)
                and _PASSWORD_LOCATION.search(question))


def _edition(c):
    return c.document_id, c.version, c.source_url


def _restriction(row, corpus, model):
    lines = row.text.strip().splitlines()
    if len(lines) != 2 or not _TOOLS.fullmatch(lines[0]):
        return None
    inline = _INLINE.fullmatch(lines[1])
    if inline and _RESTRICTION.fullmatch(inline[2]):
        return [row]
    link = _LINK.fullmatch(lines[1])
    if not link:
        return None
    notes = [c for c in corpus if c.chunk_id == link[3] and c.chunk_type == "footnote"
             and _eligible(c, model) and _edition(c) == _edition(row)
             and c.pdf_page == int(link[2]) and set(c.applicable_models) == set(row.applicable_models)]
    if len(notes) != 1:
        return None
    label, separator, body = notes[0].text.strip().partition(" ")
    if label != f"({link[1]})" or not separator or not _RESTRICTION.fullmatch(body):
        return None
    return [row, notes[0]]


def certify(question, models, ranked, corpus):
    if not requested(question, models):
        return None
    model = models[0]
    candidates = [c for c in ranked if _eligible(c, model)]
    rows = [c for c in candidates if c.document_id.startswith("BRO-") and c.chunk_type == "table_row"
            and (c.section or "").endswith("› 관리 도구")]
    if len(rows) != 1 or not (tools := _restriction(rows[0], corpus, model)):
        return None
    manual = [c for c in candidates if c.document_id.startswith("MAN-") and "웹 기반 관리 액세스" in (c.section or "")]
    overviews = [c for c in manual if c.chunk_type == "text" and c.section.endswith("웹 기반 관리 액세스")]
    if len(overviews) != 1:
        return None
    overview = overviews[0]
    procedures = [c for c in manual if _edition(c) == _edition(overview) and c.chunk_type == "procedure"
                  and c.section == overview.section + " › 웹 브라우저에서 시작"]
    if len(procedures) != 1:
        return None
    procedure = procedures[0]
    browsers = re.findall(r"(?m)^- Mac의 경우 ([A-Za-z ,™]+)$", overview.text)
    if (len(browsers) != 1 or not re.fullmatch(r"[A-Za-z]+(?: [A-Za-z]+)*(?:, [A-Za-z]+(?: [A-Za-z]+)*™?)*", browsers[0])
            or "다음 웹 브라우저의 최신 버전을 사용하는 것이 좋습니다." not in overview.text
            or "기본 암호는 제품 뒷면에 있으며 “Pwd”로 표시되어 있습니다." not in overview.text
            or "네트워크 구성 보고서에서 기본 암호를 확인할 수 있습니다." not in overview.text
            or "주소 표시줄에 “https://machine’s IP address”(여기서 “machine’s IP address”는 제품의 IP 주소)를 입력합니다." not in procedure.text
            or "제품의 IP 주소는 네트워크 구성 보고서에서 확인할 수 있습니다." not in procedure.text):
        return None
    # The brochure links the exception to the tools row. The other listed tool (EWS)
    # is independently documented in the model's Mac browser instructions.
    tool_refs = " ".join(f"[{c.chunk_id}]" for c in tools)
    web_ref = f"[{overview.chunk_id}]"
    text = "\n".join((
        f"브로슈어의 관리 도구 중 BRAdmin Light는 Mac과 Linux에서 지원되지 않습니다. {tool_refs}",
        (f"Mac에서는 EWS(웹 기반 관리)를 사용합니다. 권장 브라우저는 {browsers[0].replace('™', '')}의 최신 버전입니다. "
         f"[{rows[0].chunk_id}] {web_ref}"),
        f"브라우저 주소 표시줄에 `https://제품의 IP 주소`를 입력합니다. IP 주소는 네트워크 구성 보고서에서 확인할 수 있습니다. [{procedure.chunk_id}]",
        f"초기 로그인에 필요한 기본 암호는 제품 뒷면의 ‘Pwd’ 표시 또는 네트워크 구성 보고서에서 확인할 수 있습니다. {web_ref}",
    ))
    return text, [*tools, overview, procedure]
