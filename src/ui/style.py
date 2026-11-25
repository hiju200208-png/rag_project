"""상담 화면(S1~S6) 스타일. 서비스 기획안 v1.4 6장 화면 시안의 색·모양을 따른다.

Streamlit 위젯은 st.container(key=...)가 붙이는 `st-key-<key>` 클래스로 범위를 좁혀 꾸민다.
정적인 조각(상단 바, 칩, 말풍선, 근거 줄)은 escape한 HTML로 그린다.
"""
from __future__ import annotations

from html import escape

DARK = "#1f2023"
BLUE = "#1a8fc9"
LINE = "#dcdcd6"
SOFT = "#f3f3f0"

CSS = f"""
<style>
@import url('https://fonts.googleapis.com/css2?family=Noto+Sans+KR:wght@400;500;700&display=swap');
html, body, [data-testid="stAppViewContainer"], .stMarkdown, button, input, textarea {{
  font-family: 'Noto Sans KR', system-ui, sans-serif;
}}
[data-testid="stSidebar"], [data-testid="stSidebarCollapsedControl"], header[data-testid="stHeader"] {{ display: none; }}
.block-container {{ max-width: 780px; padding-top: 0.5rem; }}

/* 글자 크기 체계 (시안 기준, 상담·S7 공통): 제목 30 · 카드 질문/첫 조치 18 · 본문 15 · 보조 13 · 각주 12 */
[data-testid="stAppViewContainer"] .stMarkdown p, [data-testid="stAppViewContainer"] .stMarkdown li,
[data-testid="stWidgetLabel"] p, .stTextInput input, .stTextArea textarea, .stSelectbox div[data-baseweb="select"],
[data-testid="stExpander"] summary p {{ font-size:15px; }}
.stButton button p, .stFormSubmitButton button p, .stLinkButton a p {{ font-size:14px; }}
.stRadio label p, .stCheckbox label p {{ font-size:14px; }}
[data-testid="stCaptionContainer"], [data-testid="stCaptionContainer"] p {{ font-size:13px; }}
[data-testid="stMetricValue"] div {{ font-size:24px; }}
[data-testid="stMetricLabel"] p {{ font-size:13px; color:#666; }}
.stTabs [data-baseweb="tab"] p {{ font-size:14px; font-weight:500; }}
.stTabs [aria-selected="true"] p {{ font-weight:700; color:{DARK}; }}
.stTabs [data-baseweb="tab-highlight"] {{ background:{DARK}; }}

/* 상단 바 */
.st-key-topbar {{ border-bottom:1px solid #ececE8; padding:6px 0; margin-bottom:6px; }}
.ts-top {{ display:flex; align-items:center; gap:10px; padding:6px 0; }}
.ts-logo {{ width:16px; height:16px; border-radius:4px;
  background: conic-gradient(#e94b3c 0 25%, #f2b632 0 50%, #2fa36b 0 75%, #2f6fd6 0); }}
.ts-brand {{ font-weight:700; font-size:15px; }}
.st-key-topnav button {{ border:none !important; background:transparent !important; color:#555 !important;
  padding:2px 6px !important; min-height:0 !important; font-size:14px; }}
.st-key-topnav button:hover {{ color:{DARK} !important; text-decoration:underline; }}
.ts-pill {{ display:inline-block; border:1.5px solid {DARK}; border-radius:999px; padding:3px 12px; font-weight:700;
  font-size:13px; white-space:nowrap; }}
.ts-pill small {{ font-weight:400; color:#666; margin-left:4px; }}

/* S1 */
.ts-h1 {{ font-size:30px; font-weight:700; margin:40px 0 6px; letter-spacing:-0.5px; }}
.ts-sub {{ color:#555; font-size:15px; margin-bottom:18px; }}
.st-key-askcard {{ border:1.5px solid {DARK}; border-radius:12px; padding:10px 14px 12px; background:#fff; }}
.st-key-askcard textarea {{ border:none !important; box-shadow:none !important; font-size:16px; background:#fff !important; }}
.st-key-askcard [data-baseweb="textarea"], .st-key-askcard .stTextArea > div,
.st-key-askcard .stTextArea > div > div {{ border:none !important; background:#fff !important; box-shadow:none !important; }}
@media (max-width: 640px) {{ .ts-h1 {{ font-size:26px; margin-top:24px; }} }}

/* S2 모델 목록 (시안: 행 목록, 선택 행 회색 + 초록 '✓ 선택됨') */
[class*="st-key-mrow_"] button {{ justify-content:flex-start !important; border:none !important; background:#fff !important;
  font-weight:700; min-height:0 !important; padding:7px 10px !important; }}
[class*="st-key-mrow_"] button > div {{ justify-content:flex-start !important; width:100%; }}
[class*="st-key-mrow_"] button p {{ text-align:left; }}
[class*="st-key-mrow_"] {{ margin-bottom:-10px; }}
[class*="st-key-mrow_"] button:hover {{ background:{SOFT} !important; }}
[class*="st-key-mrow_"][class*="_sel"] button {{ background:#eef0f2 !important; color:{DARK} !important; }}
[class*="st-key-mrow_"][class*="_sel"] button p {{ width:100%; text-align:left; }}
.st-key-askcard .stFormSubmitButton button[kind="secondaryFormSubmit"] {{ border-radius:999px; font-size:13px;
  font-weight:700; }}
.ts-label {{ color:#666; font-size:13px; margin-top:6px; }}
.st-key-examples {{ gap:8px !important; flex-wrap:wrap; align-items:center; }}
.st-key-examples button {{ border-radius:999px !important; font-weight:700; font-size:13px; padding:2px 12px !important;
  min-height:0 !important; }}
.ts-foot {{ color:#999; font-size:12px; margin-top:22px; }}
.ts-error {{ color:#c62828; font-size:13px; margin-top:4px; }}

/* 대화 */
.ts-user {{ display:flex; justify-content:flex-end; margin:18px 0 10px; }}
.ts-user span {{ background:{DARK}; color:#fff; border-radius:12px; padding:10px 16px; max-width:85%; }}
.ts-ask {{ border-left:3px solid #c9c9c2; padding:2px 12px; color:#444; margin:10px 0 0 4px; font-size:14px; }}
.ts-choices {{ text-align:right; color:#777; font-size:12px; margin-top:-4px; }}
.ts-chips {{ margin: 2px 0 8px; }}
.ts-chip {{ display:inline-block; background:{SOFT}; border-radius:6px; padding:3px 9px; margin:0 6px 4px 0;
  font-size:13px; color:#333; }}
.ts-chip b {{ margin-left:3px; }}

/* 카드 공통 */
[class*="st-key-card"] {{ border:1px solid {LINE}; border-radius:12px; padding:16px 18px; background:#fff; }}
.ts-q {{ font-size:18px; font-weight:700; margin:6px 0 2px; }}
.ts-hint {{ color:#666; font-size:13px; margin-bottom:8px; }}
/* S3 선택지 타일 */
[class*="st-key-card"] div[role="radiogroup"] {{ gap:10px; flex-wrap:wrap; }}
[class*="st-key-card"] div[role="radiogroup"] label {{ border:1px solid {LINE}; border-radius:8px; padding:12px 14px; flex:1;
  min-width:180px; margin:0; background:#fff; }}
[class*="st-key-card"] div[role="radiogroup"] label:has(input:checked) {{ border:1.5px solid {DARK}; }}

/* S4 */
.ts-steps {{ border:1px solid {LINE}; border-radius:10px; padding:12px 16px; margin:6px 0 10px; }}
.ts-step {{ margin:4px 0; color:#999; }}
.ts-step.done {{ color:#333; }} .ts-step.done::before {{ content:'✓'; color:#2e7d32; margin-right:8px; }}
.ts-step.now {{ color:{DARK}; font-weight:700; }} .ts-step.now::before {{ content:'●'; color:{BLUE}; margin-right:8px; }}
.ts-step.todo::before {{ content:'○'; margin-right:8px; }}
.ts-wait {{ border:1px solid {LINE}; border-radius:10px; padding:10px 14px; color:#999; display:flex;
  justify-content:space-between; }}
.ts-wait b {{ background:#c9c9c2; color:#fff; border-radius:6px; padding:2px 10px; font-weight:500; }}

/* S5 */
.st-key-s5head {{ background:{SOFT}; border-radius:8px; padding:6px 12px; }}
.st-key-s5head button {{ border:none !important; background:transparent !important; color:{BLUE} !important;
  font-weight:700; padding:0 !important; min-height:0 !important; }}
.ts-ok {{ background:#e6f4ea; color:#2e7d32; border-radius:6px; padding:2px 8px; font-size:13px; margin-right:8px; }}
.ts-line {{ font-weight:700; }}
.ts-first {{ border:1.5px solid {DARK}; border-radius:10px; padding:12px 16px; margin:12px 0 10px; }}
.ts-first.sel {{ border-color:{BLUE}; }}
.ts-first small {{ color:#666; display:block; margin-bottom:2px; }}
.ts-first div {{ font-size:18px; font-weight:700; }}
.st-key-rest [data-testid="stExpander"] details {{ border:1.5px dashed {LINE} !important; border-radius:10px; }}
.ts-restline {{ padding:4px 0; border-bottom:1px solid #f0f0ec; }}
.ts-ref {{ display:inline-block; background:{BLUE}; color:#fff; border-radius:4px; font-size:11px; padding:0 5px;
  margin-left:4px; vertical-align:middle; }}
.ts-ref.lite {{ background:#e3f2fa; color:{BLUE}; }}
.ts-src {{ font-size:13px; color:#444; margin:4px 0; }}
.ts-src b {{ color:{DARK}; }}
.ts-src .p {{ color:#888; }}
.ts-notice {{ border-radius:8px; padding:12px 14px; margin:8px 0; }}
.ts-notice.warn {{ background:#fff7e6; color:#7a4b00; }}
.ts-notice.err {{ background:#fdecea; color:#8a1c1c; }}
.ts-notice small {{ display:block; color:#777; margin-top:4px; }}
.st-key-followbar {{ border:1px solid {LINE}; border-radius:10px; padding:4px 8px 4px 12px; margin-top:12px; }}
.st-key-followbar input {{ border:none !important; background:#fff !important; }}
.st-key-followbar [data-baseweb="input"] {{ border:none !important; background:#fff !important; }}

/* S6 */
.ts-panel-h {{ font-family: 'Noto Serif KR', Georgia, serif; font-size:22px; font-weight:700; margin:4px 0 2px; }}
.ts-user span {{ font-size:15px; }}
.ts-panel-sub {{ color:#666; font-size:13px; margin-bottom:10px; }}
.ts-mpill {{ display:inline-block; border:1px solid {LINE}; border-radius:6px; padding:3px 10px; margin:0 6px 6px 0;
  font-weight:700; font-size:13px; }}
.ts-mpill.me {{ border:1.5px solid {DARK}; }}
.ts-excerpt {{ border:1px solid {LINE}; border-radius:8px; padding:10px 12px; font-size:13px; color:#333;
  border-left:4px solid {BLUE}; background:#f5fafd; white-space:pre-wrap; max-height:260px; overflow:auto; }}
.ts-left {{ background:#f7f7f4; border-radius:10px; padding:12px; }}
</style>
"""


# S7 팀 검증: 같은 색·글꼴·글자 크기·카드에, 표가 많아 폭만 넓힌다
S7_CSS = CSS + f"""
<style>
.block-container {{ max-width: 1160px; }}
.ts-h2 {{ font-size:22px; font-weight:700; margin:18px 0 2px; letter-spacing:-0.3px; }}
.ts-eyebrow {{ font-size:12px; color:#888; letter-spacing:1px; font-weight:700; margin-top:14px; }}
.ts-cond {{ background:{SOFT}; border-radius:8px; padding:10px 14px; font-size:14px; margin:8px 0 4px; }}
.ts-cond b {{ color:{DARK}; }}
.ts-cond .warn {{ color:#a15c00; font-weight:700; }}
.ts-sec {{ font-size:16px; font-weight:700; margin:6px 0 6px; }}
.ts-task {{ font-size:14px; padding:6px 0; border-bottom:1px solid #f0f0ec; }}
.ts-task small {{ display:block; color:#777; font-size:12px; }}
.ts-who {{ display:inline-block; background:{SOFT}; border-radius:6px; padding:1px 7px; font-size:12px; font-weight:700;
  margin-right:6px; }}
.ts-verdict {{ border-radius:8px; padding:10px 14px; font-weight:700; font-size:15px; margin:8px 0; }}
.ts-verdict.pass {{ background:#e6f4ea; color:#1e6b30; }}
.ts-verdict.fail {{ background:#fdecea; color:#8a1c1c; }}
.ts-verdict.warn {{ background:#fff7e6; color:#7a4b00; }}
.st-key-s7link a {{ font-size:13px; color:#555; }}
[class*="st-key-card"] [data-testid="stMetric"] {{ padding:2px 0; }}
/* 입력칸·드롭다운: 회색 대신 흰 바탕 + 얇은 테두리 (배경과 구분은 테두리로) */
[data-testid="stSelectbox"] div:has(> input), [data-testid="stTextInput"] div:has(> input),
[data-testid="stNumberInput"] div:has(> input), [data-testid="stNumberInput"] button,
[data-testid="stTextArea"] textarea, [data-testid="stFileUploaderDropzone"] {{ background:#fff !important; }}
[data-testid="stSelectbox"] div:has(> input), [data-testid="stTextInput"] div:has(> input),
[data-testid="stNumberInput"] div:has(> input) {{ border-color:{LINE} !important; }}
/* 드롭다운은 고르기만: 글자 커서 대신 손가락 커서 */
[data-testid="stSelectbox"] div:has(> input), [data-testid="stSelectbox"] input {{ cursor:pointer !important; caret-color:transparent; }}
/* 버튼형 선택(담당자·구분): 입력칸과 같은 높이 40px, 칸 사이 틈 없이 붙여서 */
[data-testid="stButtonGroup"] button {{ min-height:40px; background:#fff; }}
[data-testid="stButtonGroup"] button[aria-checked="true"] {{ background:{DARK} !important; border-color:{DARK} !important; }}
[data-testid="stButtonGroup"] button[aria-checked="true"] p {{ color:#fff !important; font-weight:700; }}
[data-testid="stButtonGroup"] > div {{ column-gap:0 !important; }}
.ts-tokens {{ font-size:14px; background:{SOFT}; border-radius:8px; padding:8px 12px; margin:4px 0 8px; }}
.ts-tokens span {{ color:#888; font-size:12px; }}
.ts-step {{ font-size:15px; font-weight:700; margin:14px 0 4px; }}
.ts-step small {{ font-weight:400; color:#888; font-size:12px; margin-left:6px; }}
.ts-plan {{ border:1px solid {LINE}; border-left:4px solid {DARK}; border-radius:8px; padding:10px 14px; font-size:14px;
            line-height:1.7; margin:4px 0 8px; }}
.ts-hidden {{ font-size:14px; background:#fff4e5; border-radius:8px; padding:8px 12px; margin:4px 0 8px; color:#5a3b00; }}
.ts-hidden span {{ color:#8a6d3b; font-size:12px; }}
/* 오늘 순서 */
.ts-todos {{ border:1px solid {LINE}; border-radius:10px; overflow:hidden; margin:4px 0 6px; }}
.ts-todo {{ display:flex; align-items:center; gap:10px; padding:10px 14px; font-size:14px; border-top:1px solid #f0f0ec; }}
.ts-todo:first-child {{ border-top:none; }}
.ts-todo b {{ white-space:nowrap; }}
.ts-todo-what {{ color:#666; }}
.ts-badge {{ display:inline-block; min-width:46px; text-align:center; border-radius:999px; padding:2px 8px; font-size:12px;
  font-weight:700; }}
.ts-badge.done {{ background:#e6f4ea; color:#1e6b30; }}
.ts-badge.todo {{ background:#fdecea; color:#8a1c1c; }}
.ts-badge.check {{ background:{SOFT}; color:#555; }}
/* 탭 이름·표 가독성 */
[data-testid="stTabs"] [role="tab"] p {{ font-size:15px; font-weight:600; }}
[data-testid="stTabs"] [role="tablist"] {{ gap:18px; }}
[data-testid="stExpander"] summary p {{ font-weight:600; }}
[data-testid="stCaptionContainer"] {{ line-height:1.55; }}
</style>
"""


def e(s: object) -> str:
    return escape(str(s), quote=True)


def md(s: str) -> str:
    """답변 줄: escape 뒤 **굵게**만 살린다 (메뉴명·버튼명 강조)."""
    import re

    return re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", e(s))


def chips(items: list[tuple[str, str]] | list[str]) -> str:
    """[(이름, 값)] 또는 [값] → 회색 칩 줄."""
    out = []
    for it in items:
        if isinstance(it, tuple):
            out.append(f'<span class="ts-chip">{e(it[0])}<b>{e(it[1])}</b></span>')
        else:
            out.append(f'<span class="ts-chip">{e(it)}</span>')
    return f'<div class="ts-chips">{"".join(out)}</div>' if out else ""


def user_bubble(text: str) -> str:
    return f'<div class="ts-user"><span>{e(text)}</span></div>'


def refs(nums: list[int], lite_first: bool = False) -> str:
    return "".join(f'<span class="ts-ref{" lite" if lite_first and n == 1 else ""}">{n}</span>' for n in nums)


def steps(labels: list[str], current: int) -> str:
    """current: 지금 진행 중인 단계 번호(0부터). len(labels)이면 모두 완료."""
    rows = []
    for i, label in enumerate(labels):
        cls = "done" if i < current else ("now" if i == current else "todo")
        rows.append(f'<div class="ts-step {cls}">{e(label)}</div>')
    return f'<div class="ts-steps">{"".join(rows)}</div>'
