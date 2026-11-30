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
:root {{
  --consult-blue: #306080;
  --consult-action: #284f6b;
  --consult-ink: #292b2e;
  --consult-muted: #515459;
  --consult-border: #b7c2ca;
  --consult-line: #dedfe1;
  --consult-tint: #e5eef5;
  --consult-card: #f2f5f7;
  --consult-surface: #f7f9fb;
}}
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
.st-key-topbar {{ border-bottom:1px solid var(--consult-line); padding:6px 0; margin-bottom:6px; }}
.ts-top {{ display:flex; align-items:center; gap:10px; padding:6px 0; }}
.ts-logo {{ width:16px; height:16px; border-radius:4px;
  background: conic-gradient(#e94b3c 0 25%, #f2b632 0 50%, #2fa36b 0 75%, #2f6fd6 0); }}
.ts-brand {{ font-weight:700; font-size:15px; }}
.st-key-topnav button {{ border:none !important; background:transparent !important; color:var(--consult-muted) !important;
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
.ts-model-context {{ background:var(--consult-card); color:var(--consult-ink); border-radius:8px; padding:8px 12px; margin:0; font-size:14px; }}
[class*="st-key-model_list_"] {{ gap:2px !important; }}
.st-key-model_actions {{ padding-top:8px; }}
[class*="st-key-mrow_"] button:hover {{ background:var(--consult-surface) !important; }}
[class*="st-key-mrow_"][class*="_sel"] button {{ background:var(--consult-tint) !important; color:var(--consult-ink) !important; }}
[class*="st-key-mrow_"][class*="_current"] button {{ background:var(--consult-surface) !important; color:var(--consult-blue) !important; }}
[class*="st-key-mrow_"][class*="_sel"] button p {{ width:100%; text-align:left; }}
.st-key-askcard .stFormSubmitButton button[kind="secondaryFormSubmit"] {{ border-radius:999px; font-size:13px;
  font-weight:700; }}
.ts-label {{ color:#666; font-size:13px; margin-top:6px; }}
.st-key-examples {{ gap:8px !important; flex-wrap:wrap; align-items:center; }}
.st-key-examples button {{ border-radius:999px !important; font-weight:700; font-size:13px; padding:2px 12px !important;
  min-height:0 !important; }}
.ts-foot {{ color:#595959; font-size:14px; margin-top:22px; }}
.ts-error {{ color:#c62828; font-size:13px; margin-top:4px; }}

/* 대화 */
.ts-user {{ display:flex; justify-content:flex-end; margin:18px 0 10px; }}
.ts-user span {{ background:var(--consult-ink); color:#fff; border-radius:12px; padding:10px 16px; max-width:85%; }}
.ts-ask {{ border-left:3px solid var(--consult-border); padding:2px 12px; color:var(--consult-muted); margin:10px 0 0 4px; font-size:14px; }}
.ts-choices {{ text-align:right; color:#777; font-size:12px; margin-top:-4px; }}
.ts-chips {{ margin: 2px 0 8px; }}
.ts-chip {{ display:inline-block; background:var(--consult-card); border-radius:6px; padding:3px 9px; margin:0 6px 4px 0;
  font-size:13px; color:var(--consult-ink); }}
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
.ts-wait {{ padding:8px 0; color:#555; }}

/* S5 */
.st-key-result_question .ts-user {{ margin:12px 0 0; }}
.st-key-s5head {{ padding:2px 0; gap:8px !important; }}
.st-key-s5head button {{ border:none !important; background:transparent !important; color:var(--consult-blue) !important;
  font-weight:700; padding:0 !important; min-height:0 !important; }}
.ts-ok {{ color:var(--consult-blue); font-weight:600; font-size:13px; margin-right:8px; }}
.ts-line {{ font-weight:700; }}
.st-key-card_6 {{ border:0; padding:0; gap:10px !important; }}
[class*="st-key-answer_"] {{ column-gap:12px !important; row-gap:6px !important; padding:4px 0; }}
.st-key-answer_lead {{ background:var(--consult-card); border-radius:10px; padding:12px 14px; }}
.ts-answer-line {{ font-size:16px; line-height:1.6; overflow-wrap:anywhere; }}
.ts-answer-line h3 {{ font-size:18px; margin:0 0 4px; padding:0; }}
.ts-comparison-head h2 {{ font-size:22px; line-height:1.35; margin:0 0 8px; padding:0; }}
.ts-comparison-chips {{ display:flex; flex-wrap:wrap; gap:6px; }}
.ts-comparison-chips span {{ background:var(--consult-tint); color:var(--consult-blue); border-radius:6px;
  padding:3px 9px; font-size:13px; line-height:1.5; font-weight:650; }}
.ts-comparison-summary {{ margin-top:4px; background:var(--consult-surface); border:1px solid var(--consult-line);
  border-radius:8px; padding:12px; font-size:15px; line-height:1.55; overflow-wrap:anywhere; }}
.ts-comparison-summary h3 {{ font-size:15px; line-height:1.4; margin:0 0 8px; padding:0; }}
.ts-comparison-summary-row {{ display:grid; grid-template-columns:minmax(7.5rem,max-content) minmax(0,1fr);
  gap:8px; align-items:baseline; }}
.ts-comparison-summary-row + .ts-comparison-summary-row {{ margin-top:4px; }}
.ts-comparison-summary-row strong {{ font-size:13px; color:var(--consult-blue); font-weight:650; }}
@media (max-width:460px) {{
  .ts-comparison-summary-row {{ grid-template-columns:minmax(0,1fr); gap:2px; }}
  .ts-comparison-summary-row + .ts-comparison-summary-row {{ margin-top:8px; }}
}}
[class*="st-key-comparison_group_"] {{ margin-top:10px; gap:8px !important; }}
[class*="st-key-comparison_group_"] [data-testid="stMarkdownContainer"]:has(h3) {{ margin-bottom:0; }}
[class*="st-key-comparison_group_"] h3 {{ font-size:18px; line-height:1.35; margin:0; padding:0; }}
[class*="st-key-comparison_model_"] {{ border:1px solid var(--consult-line); border-radius:8px;
  padding:12px; gap:8px !important; box-sizing:border-box; }}
.ts-comparison-model {{ color:var(--consult-blue); font-size:14px; line-height:1.4; font-weight:650; }}
[class*="st-key-comparison_model_"] [class*="st-key-ref_"] button {{ border-radius:6px; }}
[class*="st-key-comparison_model_"] > [data-testid="stLayoutWrapper"]:last-child:has(button) {{ margin-top:auto; }}
@media (min-width: 641px) {{
  [class*="st-key-comparison_group_"] [data-testid="stHorizontalBlock"]:has(> [data-testid="stColumn"]) {{
    align-items:stretch; column-gap:12px;
  }}
  [class*="st-key-comparison_group_"] [data-testid="stColumn"],
  [class*="st-key-comparison_group_"] [data-testid="stColumn"] > [data-testid="stVerticalBlock"],
  [class*="st-key-comparison_group_"] [data-testid="stColumn"] > [data-testid="stVerticalBlock"] > [data-testid="stLayoutWrapper"] {{
    display:flex; flex-direction:column; flex-grow:1;
  }}
  [class*="st-key-comparison_group_"] [data-testid="stColumn"] [class*="st-key-comparison_model_"] {{
    flex:1; min-width:0;
  }}
}}
.ts-answer-marker {{ display:table; margin-bottom:4px; border-radius:5px; padding:1px 7px;
  font-size:13px; font-weight:650; color:var(--consult-blue); background:var(--consult-tint); }}
.ts-answer-marker.warning {{ color:#764818; background:#fbf0e2; }}
.ts-menu-path {{ display:block; margin:3px 0; }}
.ts-menu-token {{ color:#184c64; font-weight:600; }}
[class*="st-key-ref_"] button {{ color:var(--consult-blue); background:#fff; border:1px solid var(--consult-border); padding:4px 10px; }}
[class*="st-key-ref_"] button p {{ font-size:13px; white-space:nowrap; }}
[class*="st-key-ref_"] button:hover {{ background:var(--consult-surface); text-decoration:underline; }}
[class*="st-key-ref_"] button:focus-visible,
.st-key-topnav button:focus-visible {{ outline:2px solid #15536e; outline-offset:2px; }}
.ts-ref {{ display:inline-block; background:#236482; color:#fff; border-radius:4px; font-size:13px; padding:0 5px; }}
.ts-src {{ font-size:14px; color:#444; margin:4px 0; overflow-wrap:anywhere; }}
.ts-src ul {{ margin:4px 0 12px; padding-inline-start:1.25em; }}
.ts-src b {{ color:{DARK}; }}
.ts-src .p {{ color:#595959; }}
.ts-notice {{ border-radius:8px; padding:12px 14px; margin:8px 0; }}
.ts-notice.warn {{ background:#fff7e6; color:#7a4b00; }}
.ts-notice.err {{ background:#fdecea; color:#8a1c1c; }}
.ts-notice small {{ display:block; color:#777; margin-top:4px; }}
.st-key-followbar {{ margin-top:16px; }}
[data-testid="stMain"]:has(.st-key-topbar) [data-baseweb="input"],
[data-testid="stMain"]:has(.st-key-topbar) [data-baseweb="input"] > div,
[data-testid="stMain"]:has(.st-key-topbar) [data-testid="stTextInputRootElement"],
[data-testid="stMain"]:has(.st-key-topbar) input,
[role="dialog"]:has(.st-key-model_search) [data-baseweb="input"],
[role="dialog"]:has(.st-key-model_search) [data-baseweb="input"] > div,
.st-key-model_search [data-testid="stTextInputRootElement"],
.st-key-model_search input {{ background:#fff !important; }}
.st-key-followbar [data-baseweb="input"], .st-key-followbar [data-testid="stTextInputRootElement"],
.st-key-followbar button {{ height:44px; min-height:44px; box-sizing:border-box; }}
.st-key-followbar input {{ font-size:16px; }}
@media (max-width: 640px) {{
  .st-key-topnav button, .st-key-examples button, .st-key-s5head button,
  [class*="st-key-mrow_"] button, [class*="st-key-ref_"] button,
  .st-key-card_6 button, [role="dialog"] button, .st-key-askcard button {{ min-height:44px !important; }}
}}

/* S6 */
.ts-panel-h {{ font-size:18px; font-weight:700; margin:4px 0 2px; }}
.ts-user span {{ font-size:15px; }}
.ts-panel-sub {{ color:#666; font-size:13px; margin-bottom:10px; }}
.ts-mpill {{ display:inline-block; border:1px solid {LINE}; border-radius:6px; padding:3px 10px; margin:0 6px 6px 0;
  font-weight:700; font-size:13px; }}
.ts-mpill.me {{ border:1.5px solid var(--consult-border); background:var(--consult-card); color:var(--consult-ink); }}
.ts-excerpt {{ border-radius:8px; padding:10px 12px; font-size:15px; line-height:1.6; color:#333;
  border-left:3px solid {BLUE}; background:#f5fafd; white-space:pre-wrap; overflow-wrap:anywhere; }}
.ts-evidence-context {{ font-size:14px; line-height:1.55; color:#4c5359; overflow-wrap:anywhere; }}
.ts-evidence-context h3 {{ font-size:17px; padding:0; margin:0 0 4px; }}
.ts-evidence-context p {{ margin:4px 0; }}
.ts-evidence-meta {{ display:grid; gap:10px; }}
.ts-evidence-meta-label {{ color:#4c5359; font-size:13px; font-weight:600; margin-bottom:4px; }}
.ts-evidence-models {{ display:flex; flex-wrap:wrap; gap:6px; }}
.ts-evidence-models .ts-mpill {{ margin:0; }}
.ts-evidence-copy {{ font-size:16px; line-height:1.65; color:#24292e; overflow-wrap:anywhere; word-break:keep-all;
  padding:4px 0; max-width:65ch; }}
.ts-evidence-copy p {{ margin:0; }}
.ts-evidence-copy p + p {{ margin-top:8px; }}
.ts-evidence-copy details {{ margin:8px 0; }}
.ts-evidence-copy details > summary {{ color:var(--consult-blue); font-size:14px; cursor:pointer; margin-bottom:6px; }}
.ts-evidence-copy .ts-evidence-current {{ color:#234761; background:#e7f0f7; padding:2px 3px;
  border-radius:3px; box-decoration-break:clone; -webkit-box-decoration-break:clone; }}
.ts-evidence-copy .ts-evidence-note {{ color:#724b25; }}
.st-key-evidence .stLinkButton a {{ color:#244f6b; background:#fff; border-color:#a9bfce; }}
.st-key-evidence .stLinkButton a:hover {{ background:#eef4f8; }}
:is(.st-key-askcard, .st-key-followbar, .st-key-evidence, [data-testid="stMain"]:has(.st-key-topbar),
  [role="dialog"]:has(.st-key-compare_topic))
  :is(button[data-testid="stBaseButton-primary"], button[data-testid="stBaseButton-primaryFormSubmit"]) {{
  background:var(--consult-action); border-color:var(--consult-action); color:#fff;
}}
:is(.st-key-askcard, .st-key-followbar, [data-testid="stMain"]:has(.st-key-topbar),
  [role="dialog"]:has(.st-key-compare_topic)) button:disabled {{ opacity:.55; }}
:is(.st-key-card_6, .st-key-evidence) details {{ border-color:var(--consult-line); }}
:is(.st-key-card_6, .st-key-evidence) summary:hover,
:is(.st-key-card_6, .st-key-evidence) details[open] > summary {{ background:var(--consult-surface); }}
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


CONSULT_REDESIGN_CSS = """
<style>
:root {
  --color-primary:#0056A6; --color-primary-hover:#004584; --color-primary-soft:#EAF2FB;
  --color-background:#FFFFFF; --color-surface:#F5F7FA; --color-border:#E2E7ED; --color-control-border:#7a8998;
  --color-text-primary:#17212E; --color-text-secondary:#526071; --color-text-muted:#697586;
  --color-success:#18794E; --color-success-soft:#EDF7F0;
  --color-warning:#925400; --color-warning-soft:#FFF5E5;
  --color-error:#B42318; --color-error-soft:#FEF0F0;
  --consult-blue:var(--color-primary); --consult-action:var(--color-primary);
  --consult-ink:var(--color-text-primary); --consult-muted:var(--color-text-secondary);
  --consult-border:#9db6ce; --consult-line:var(--color-border);
  --consult-tint:var(--color-primary-soft); --consult-card:var(--color-surface);
  --consult-surface:var(--color-surface);
}
:is([data-testid="stMain"], [role="dialog"]) {
  color:var(--color-text-primary);
  font-family:"Noto Sans KR","Malgun Gothic","Apple SD Gothic Neo",system-ui,sans-serif;
}
[data-testid="stMain"]:has(.st-key-topbar) .block-container {max-width:880px; padding:16px 24px 48px;}
[data-testid="stMain"]:has(.st-key-askcard) .block-container {max-width:960px;}
[data-testid="stMain"]:has(:is(.ts-comparison-head,.ts-comparison-table-title)) .block-container {max-width:1120px;}
body:has(.st-key-answer_and_evidence) .block-container {max-width:1280px !important;}
.st-key-topbar {min-height:64px; padding:8px 0; margin:0 0 16px;}
.st-key-topbar [data-testid="stMarkdownContainer"] p {margin:0; font-size:16px;}
.st-key-topbar [data-testid="stMarkdownContainer"] {margin-bottom:0;}
.ts-h1 {font-size:32px; line-height:1.4; font-weight:700; margin:24px 0 8px;}
.ts-sub {font-size:16px; line-height:1.65; color:var(--color-text-secondary); margin:0 0 16px;}
.ts-task-heading,.ts-comparison-head h2 {font-size:28px; line-height:1.4; font-weight:700; margin:0 0 8px; padding:0;}
.ts-task-heading {font-size:20px; line-height:1.5; margin:8px 0 0;}
.st-key-askcard {border:1px solid var(--color-control-border); border-radius:8px; padding:16px;}
.st-key-askcard textarea:focus-visible {outline:2px solid var(--color-primary); outline-offset:-2px;}
.st-key-followbar [data-testid="stTextInputRootElement"],
.st-key-model_search [data-testid="stTextInputRootElement"] {border-color:var(--color-control-border);}
.st-key-examples {gap:8px !important;}
.st-key-examples button {border-radius:8px !important;}
.ts-foot,.ts-hint {color:var(--color-text-secondary); font-size:14px; line-height:1.55;}
.ts-answer-line,.ts-evidence-copy {font-size:16px; line-height:1.65;}
.ts-wait-status {display:flex; align-items:flex-start; gap:12px; padding:12px 16px; border-radius:8px;
  background:var(--color-primary-soft); color:var(--color-text-primary);}
.ts-wait-status strong {font-size:16px; line-height:1.5;}
.ts-wait-status p {margin:4px 0 0; color:var(--color-text-secondary); font-size:14px;}
.ts-wait-spinner {width:20px; height:20px; flex:0 0 20px; margin-top:2px; border-radius:50%;
  border:2px solid var(--color-primary); border-right-color:transparent; animation:consult-wait-spin .8s linear infinite;}
[data-testid="stMain"]:has(.ts-wait-status) [data-stale="true"] {display:none !important;}
.st-key-card_3 :is([data-testid="stHorizontalBlock"],[data-testid="stVerticalBlock"]):has([data-stale="true"]):not(:has([data-stale="false"])) {
  display:none;
}
@keyframes consult-wait-spin {to {transform:rotate(360deg);}}
@media (prefers-reduced-motion:reduce) {.ts-wait-spinner {animation:none;}}
.ts-answer-line h3,.ts-q {font-size:20px; line-height:1.5; font-weight:600;}
.ts-notice.err {background:var(--color-error-soft); color:var(--color-error);}
.ts-notice.warn,.ts-answer-marker.warning {background:var(--color-warning-soft); color:var(--color-warning);}
.ts-notice.fact {background:var(--color-surface);}
.ts-resolved {background:var(--color-success-soft); color:var(--color-success); border-radius:8px; padding:12px;}
.st-key-guided_procedure,.st-key-evidence {border:1px solid var(--color-border); border-radius:8px; padding:16px;}
.st-key-evidence {background:var(--color-background);}
.ts-evidence-title {font-size:20px; font-weight:700; line-height:1.5; margin:0; padding:0;}
.st-key-answer_and_evidence > [data-testid="stLayoutWrapper"] > [data-testid="stHorizontalBlock"] > [data-testid="stColumn"] {
  min-width:0;
}
@media (min-width:1000px) {
  .st-key-answer_and_evidence > [data-testid="stLayoutWrapper"] > [data-testid="stHorizontalBlock"] > [data-testid="stColumn"]:last-child {
    position:sticky; top:12px; max-height:calc(100dvh - 24px); overflow:auto;
  }
}
@media (max-width:999px) {
  .st-key-answer_and_evidence > [data-testid="stLayoutWrapper"] > [data-testid="stHorizontalBlock"] {flex-direction:column-reverse;}
  .st-key-answer_and_evidence > [data-testid="stLayoutWrapper"] > [data-testid="stHorizontalBlock"] > [data-testid="stColumn"] {
    width:100% !important; flex:1 1 auto;
  }
}
:is([data-testid="stMain"]:has(.st-key-topbar), [role="dialog"]) :is(.stButton button,.stFormSubmitButton button,.stLinkButton a) {
  min-height:44px !important; border-radius:8px; transition:background-color 150ms,border-color 150ms,color 150ms;
}
:is([data-testid="stMain"]:has(.st-key-topbar), [role="dialog"]) :is(.stButton button,.stFormSubmitButton button,.stLinkButton a) p {
  font-size:14px; font-weight:600;
}
:is([data-testid="stMain"]:has(.st-key-topbar), [role="dialog"]) :is(button,a,input,textarea,summary):focus-visible {
  outline:2px solid var(--color-primary); outline-offset:2px;
}
:is([data-testid="stMain"]:has(.st-key-topbar), [role="dialog"]) label:has(input:focus-visible) {
  outline:2px solid var(--color-primary); outline-offset:2px;
}
:is([data-testid="stMain"]:has(.st-key-topbar), [role="dialog"]) button:disabled {opacity:.55; cursor:not-allowed;}
:is([data-testid="stMain"]:has(.st-key-topbar), [role="dialog"]) button:not(:disabled):active {filter:brightness(.94);}
:is([data-testid="stMain"]:has(.st-key-topbar), [role="dialog"])
  :is(button[data-testid="stBaseButton-primary"],button[data-testid="stBaseButton-primaryFormSubmit"]) {
  background:var(--color-primary); border-color:var(--color-primary); color:#fff;
}
:is([data-testid="stMain"]:has(.st-key-topbar), [role="dialog"])
  :is(button[data-testid="stBaseButton-primary"],button[data-testid="stBaseButton-primaryFormSubmit"]):hover:not(:disabled) {
  background:var(--color-primary-hover); border-color:var(--color-primary-hover);
}
[role="dialog"]:has(.st-key-model_dialog_body) {
  max-height:85dvh; overflow:auto; scrollbar-width:thin;
  scrollbar-color:#a7b5c0 transparent; scroll-padding-bottom:76px;
}
[role="dialog"]:has(.st-key-evidence) {border-radius:12px; max-height:85dvh; overflow:auto;}
.st-key-model_dialog_body {gap:8px !important;}
:is(.st-key-model_actions,.st-key-compare_actions) {
  border-top:1px solid var(--color-border); padding:12px 0 0;
  background:var(--color-background);
}
.st-key-model_dialog_body > [data-testid="stLayoutWrapper"]:has(> :is(.st-key-model_actions,.st-key-compare_actions)) {
  position:sticky; bottom:0; z-index:1; background:var(--color-background);
}
:is(.st-key-card_7, .st-key-model_dialog_body) [data-testid="stSelectbox"] :is(
  [role="combobox"], [data-baseweb="select"] > div, div:has(> button[aria-haspopup="listbox"])
) {background-color:#fff !important;}
:is(.st-key-card_7, .st-key-model_dialog_body) [data-testid="stSelectbox"] [role="combobox"] {
  cursor:pointer; caret-color:transparent;
}
:is(.st-key-card_7, .st-key-model_dialog_body) [data-testid="stSelectbox"]
  div:has(> input[role="combobox"]):has(:focus-visible) {
  outline:2px solid var(--color-primary); outline-offset:2px; border-radius:8px;
}
:is(.st-key-card_7, .st-key-model_dialog_body) [data-testid="stSelectbox"] :is(input,button):focus-visible {
  outline:0; box-shadow:none;
}
.st-key-procedure_mode [role="radiogroup"] {gap:0 !important;}
[data-testid="stMain"]:has(.st-key-topbar) .st-key-procedure_mode button {
  min-height:44px; padding-inline:12px; background:#fff; color:var(--color-text-secondary);
  margin:0; border:1px solid var(--color-border); box-shadow:none;
}
[data-testid="stMain"]:has(.st-key-topbar) .st-key-procedure_mode button + button {
  margin-inline-start:-1px;
}
[data-testid="stMain"]:has(.st-key-topbar) .st-key-procedure_mode button[aria-checked="true"] {
  background:var(--color-primary-soft) !important; border-color:var(--color-primary) !important;
  color:var(--color-primary); position:relative; z-index:1;
}
[data-testid="stMain"]:has(.st-key-topbar) .st-key-procedure_mode button[aria-checked="true"] p {
  color:var(--color-primary) !important;
}
[data-testid="stMain"]:has(.st-key-topbar) .st-key-procedure_mode button:focus-visible {
  outline:2px solid var(--color-primary); outline-offset:-3px; position:relative; z-index:2;
}
:is(.st-key-card_7, .st-key-model_dialog_body) [data-testid="stSelectbox"] button[aria-haspopup="listbox"] svg {
  transition:transform 150ms ease;
}
:is(.st-key-card_7, .st-key-model_dialog_body) [data-testid="stSelectbox"]:has([role="combobox"][aria-expanded="true"])
  button[aria-haspopup="listbox"] svg {transform:rotate(180deg);}
@media (prefers-reduced-motion:reduce) {
  :is(.st-key-card_7, .st-key-model_dialog_body) [data-testid="stSelectbox"] button[aria-haspopup="listbox"] svg {transition:none;}
}
.st-key-model_search [data-testid="stTextInputRootElement"] {min-height:44px;}
.st-key-model_grid [data-testid="stHorizontalBlock"] {gap:8px;}
.st-key-model_grid [class*="st-key-mrow_"] button {border:1px solid var(--color-border) !important; min-height:44px !important;}
.st-key-model_grid [class*="_sel"] button {border-color:var(--color-primary) !important; background:var(--color-primary-soft) !important;}
.st-key-card_2 [role="radiogroup"] label:has(input:checked) {
  background:var(--color-primary-soft); border:1px solid var(--color-primary);
}
.st-key-compare_table {border:1px solid var(--color-border); border-radius:8px; overflow:hidden;}
.ts-comparison-table-title {padding:16px 16px 12px;}
.ts-comparison-table-title p {margin:0 0 4px; font-size:13px; color:var(--color-text-secondary);}
.ts-comparison-table-title h2 {font-size:24px; line-height:1.4; margin:0; padding:0;}
.ts-comparison-table-title .ts-comparison-chips {margin-top:8px;}
.ts-product-comparison {width:100%; table-layout:fixed; border-collapse:collapse; text-align:left;}
.ts-product-comparison :is(th,td) {padding:12px 16px; vertical-align:top; overflow-wrap:anywhere;}
.ts-product-comparison thead th:first-child {width:20%;}
.ts-product-comparison thead th:not(:first-child) {text-align:center;}
.ts-product-comparison thead span {display:block; font-size:13px; font-weight:400; color:var(--color-text-secondary);}
.ts-product-comparison img {display:block; width:min(104px,100%); height:auto; margin:0 auto 8px;}
.ts-product-comparison tbody tr {border-top:1px solid var(--color-border);}
.ts-product-comparison .ts-comparison-section {background:var(--color-surface);}
.ts-product-comparison .ts-comparison-section th {padding-block:8px; font-size:14px;}
.ts-product-comparison p {margin:0; font-size:15px; line-height:1.65;}
.ts-comparison-citations {display:flex; flex-wrap:wrap; gap:4px 8px; margin:4px 0;}
.ts-comparison-citations a {color:var(--color-primary); font-size:13px; padding:4px 0; text-decoration:underline;}
.st-key-comparison_result_actions {border-top:1px solid var(--color-border); padding:8px 12px;}
@media(min-width:641px) {
  .st-key-card_6:has(.st-key-compare_table) .ts-comparison-chips {display:none;}
}
@media(max-width:640px) {
  [data-testid="stMain"]:has(.st-key-topbar) .block-container {padding:12px 16px 32px;}
  .ts-h1 {font-size:28px;}
  .ts-comparison-head h2 {font-size:24px;}
  .ts-comparison-table-title h2 {font-size:21px;}
  .ts-product-comparison :is(th,td) {padding:8px; font-size:13px;}
  .ts-product-comparison p {font-size:14px;}
  .st-key-model_grid [data-testid="stHorizontalBlock"] {flex-direction:column;}
  .st-key-model_grid [data-testid="stColumn"] {width:100% !important; flex:1 1 auto;}
}
</style>
"""


# 단색 프린터 아이콘 (4색 심볼 대신 — 브랜드 자산 사용 권한이 확인되지 않아 일반 아이콘만 쓴다)
_LOGO_SVG = ('<svg xmlns="http://www.w3.org/2000/svg" width="20" height="20" viewBox="0 0 24 24">'
             '<path fill="#0056A6" d="M7 3h10v4H7zM5 8h14a2 2 0 0 1 2 2v6h-3v4H6v-4H3v-6a2 2 0 0 1 2-2zm3 7v3h8v-3z'
             'M17 10.5a1 1 0 1 0 0 2 1 1 0 0 0 0-2z"/></svg>')
# st.html은 인라인 SVG를 걸러내므로 data URI 이미지로 넣는다
LOGO = ('<img class="ts-logo-icon" alt="" width="20" height="20" src="data:image/svg+xml;base64,'
        + __import__("base64").b64encode(_LOGO_SVG.encode()).decode() + '">')


def e(s: object) -> str:
    return escape(str(s), quote=True)


def md(s: str) -> str:
    """원문을 이스케이프하고 강조와 메뉴 경로를 표시한다."""
    import re

    escaped = re.sub(r"`[^`]+`(?:\s*(?:&gt;|→)\s*`[^`]+`)+",
                     r'<span class="ts-menu-path">\g<0></span>', e(s))
    escaped = re.sub(r"`([^`]+)`", r'<span class="ts-menu-token">\1</span>', escaped)
    escaped = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", escaped)
    # 짝이 맞지 않아 남은 강조 기호·제목 기호는 화면에 그대로 보이지 않게 지운다
    escaped = re.sub(r"^#{1,6}\s+", "", escaped.replace("**", ""))
    return escaped


def excerpt_paragraphs(source: str) -> list[str]:
    """설명서의 기존 줄바꿈, 단계 번호와 글머리표를 읽기 단위로 복원한다."""
    import re

    boundaries = r"\n+|\s+(?=[•●▪]\s*|\[(?:중요|참고|주의|경고)\])|(?<=[.!?。])\s+(?=\d{1,3}[.)]\s)|(?<=[.!?。:])\s+(?=-\s)"
    paragraphs = []
    for part in re.split(boundaries, source):
        part = part.strip()
        if len(part) > 160:
            paragraphs.extend(excerpt_sentences(part))
        elif part:
            paragraphs.append(part)
    return paragraphs


def excerpt_sentences(text: str) -> list[str]:
    import re

    return re.split(r"(?<!\d\.)(?<=[.!?。])\s+", text)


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



# S7 6개 메뉴 (2026-11-26): 기존 S7 톤 유지 — 카드·라운드·그라데이션 최소, 좁은 폭(700px~)에서도 줄바꿈으로 버티는 레이아웃
S7_CSS += f"""
<style>
/* 상단 설정 한 줄 · 메뉴 */
.st-key-s7head {{ gap:12px; margin-top:6px; flex-wrap:wrap; }}
.st-key-s7menu {{ margin:8px 0 14px; }}
.st-key-s7menu [data-testid="stButtonGroup"] button {{ min-height:42px; }}
.st-key-s7menu [data-testid="stButtonGroup"] button p {{ font-size:15px; font-weight:600; }}
.ts-cond {{ white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }}
/* 버튼형 선택은 단일·복수 모두 같은 사각형 (pill 모양 쓰지 않음) */
[data-testid="stButtonGroup"] button {{ border-radius:0; }}
[data-testid="stButtonGroup"] button:first-child {{ border-radius:6px 0 0 6px; }}
[data-testid="stButtonGroup"] button:last-child {{ border-radius:0 6px 6px 0; }}
[data-testid="stButtonGroup"] button p {{ font-size:14px; }}
.stButton button, .stDownloadButton button {{ min-height:40px; border-radius:6px; }}
.stButton button:disabled {{ background:#f3f3f0 !important; color:#9a9a94 !important; border-color:{LINE} !important; cursor:not-allowed; }}
/* 섹션 제목 */
.ts-sec {{ font-size:16px; font-weight:700; margin:22px 0 8px; }}
.ts-sec small {{ font-size:13px; font-weight:400; margin-left:6px; }}
.s7-muted {{ color:#80807a; font-size:13px; font-weight:400; }}
.s7-note {{ color:#6d6d67; font-size:13px; margin-top:10px; line-height:1.55; }}
/* 오늘 요약 */
.s7-today {{ border:1px solid {LINE}; border-left:4px solid {DARK}; border-radius:6px; padding:14px 18px; margin:0 0 6px; }}
.s7-today-h {{ font-size:19px; font-weight:700; display:flex; align-items:center; gap:8px; flex-wrap:wrap; }}
.s7-today-h small {{ font-size:13px; color:#777; font-weight:400; }}
/* 지표 그리드: 칸 폭이 모자라면 다음 줄로 (값이 잘리지 않음) */
.s7-stats {{ display:grid; grid-template-columns:repeat(auto-fill, minmax(160px, 1fr)); border:1px solid {LINE};
  border-radius:6px; overflow:hidden; margin:4px 0 10px; }}
.s7-stats.flat {{ border:none; border-top:1px solid #ecece7; border-radius:0; margin:12px 0 0; }}
.s7-stat {{ padding:10px 14px; border-right:1px solid #ecece7; border-bottom:1px solid #ecece7; min-width:0; }}
.s7-stats.flat .s7-stat {{ padding:10px 14px 2px 0; border:none; }}
.s7-stat span {{ display:block; color:#80807a; font-size:12px; margin-bottom:3px; }}
.s7-stat b {{ display:block; font-size:16px; font-weight:700; font-variant-numeric:tabular-nums; overflow-wrap:anywhere; }}
.s7-stat small {{ display:block; color:#80807a; font-size:12px; margin-top:2px; overflow-wrap:anywhere; line-height:1.45; }}
/* 목록 · 문서 */
.s7-list {{ margin:0 0 4px 18px; padding:0; font-size:14px; line-height:1.75; }}
.s7-doc {{ display:flex; justify-content:space-between; gap:10px; font-size:14px; padding:7px 0; border-bottom:1px solid #f0f0ec; }}
.s7-doc span {{ color:#777; font-size:13px; white-space:nowrap; }}
.s7-doc.del b {{ color:#9a9a94; text-decoration:line-through; }}
/* 텍스트 표 (칸 안에서 줄바꿈) */
.s7-tablewrap {{ border:1px solid {LINE}; border-radius:6px; overflow-x:auto; margin:4px 0 6px; }}
.s7-table {{ width:100%; border-collapse:collapse; table-layout:fixed; font-size:13px; line-height:1.5; }}
.s7-table th {{ background:#f7f7f4; color:#55554f; font-weight:600; text-align:left; padding:8px 10px;
  border-bottom:1px solid {LINE}; font-size:12px; }}
.s7-table td {{ padding:9px 10px; border-bottom:1px solid #f0f0ec; vertical-align:top; overflow-wrap:anywhere; }}
.s7-table tr:last-child td {{ border-bottom:none; }}
.s7-table .num {{ text-align:right; font-variant-numeric:tabular-nums; }}
.s7-table td .s7-muted {{ font-size:12px; margin-top:2px; }}
.s7-ev {{ font-family:ui-monospace, Consolas, monospace; font-size:12px; color:#44443f; line-height:1.5; }}
.s7-ev + .s7-ev {{ margin-top:2px; }}
.s7-chips {{ display:flex; flex-wrap:wrap; gap:4px 10px; margin-top:4px; }}
.s7-chips span {{ font-size:12px; color:#66665f; }}
/* 상태 태그: 모양 하나, 색만 의미별 */
.s7-tag {{ display:inline-block; font-size:12px; font-weight:600; padding:1px 7px; border-radius:4px; line-height:1.6;
  white-space:nowrap; background:#f0f0ec; color:#55554f; }}
.s7-tag.new {{ background:#e8f1fb; color:#1b5d99; }}
.s7-tag.up {{ background:#fff4e0; color:#8a5300; }}
.s7-tag.down, .s7-tag.keep {{ background:#f0f0ec; color:#66665f; }}
.s7-tag.del {{ background:#f6e9e9; color:#8a2b2b; }}
.s7-tag.unk {{ background:#efedf6; color:#574a85; }}
.s7-tag.ok {{ background:#e6f4ea; color:#1e6b30; }}
.s7-tag.warn {{ background:#fff4e0; color:#8a5300; }}
.s7-tag.part {{ background:#fdeee3; color:#9a4a12; }}
.s7-tag.bad {{ background:#fdecea; color:#8a1c1c; }}
/* 역할 배분: 사람별 한 줄 (좁은 카드 5개 대신) */
.s7-roles {{ border:1px solid {LINE}; border-radius:6px; }}
.s7-role {{ display:grid; grid-template-columns:96px 1fr; gap:12px; padding:10px 14px; border-top:1px solid #f0f0ec; font-size:14px; }}
.s7-role:first-child {{ border-top:none; }}
.s7-role.me {{ background:#fafaf7; box-shadow:inset 3px 0 0 {DARK}; }}
.s7-role > b {{ font-size:14px; padding-top:1px; }}
.s7-role-t {{ display:flex; gap:8px; line-height:1.5; }}
.s7-role-t + .s7-role-t {{ margin-top:6px; }}
.s7-role-t small {{ display:block; color:#80807a; font-size:12px; }}
.s7-pri {{ flex:none; display:inline-block; min-width:26px; font-size:12px; font-weight:700; color:{DARK}; padding-top:1px; }}
/* 키-값 */
.s7-kv {{ display:grid; grid-template-columns:auto 1fr; gap:6px 16px; font-size:14px; margin:6px 0 4px; line-height:1.5; }}
.s7-kv.col {{ grid-template-columns:112px 1fr; }}
.s7-kv > span {{ color:#80807a; font-size:13px; }}
.s7-kv > div, .s7-kv > b {{ overflow-wrap:anywhere; font-weight:500; }}
/* 다음 작업 */
.s7-steps {{ margin:0; padding:0 0 0 0; list-style:none; counter-reset:s; border:1px solid {LINE}; border-radius:6px; }}
.s7-steps li {{ counter-increment:s; display:flex; gap:10px; padding:9px 14px; font-size:14px; border-top:1px solid #f0f0ec; line-height:1.5; }}
.s7-steps li:first-child {{ border-top:none; }}
.s7-steps li::before {{ content:counter(s); flex:none; width:20px; height:20px; border-radius:4px; background:{SOFT};
  font-size:12px; font-weight:700; text-align:center; line-height:20px; }}
/* 공식 성적 제출 상세 · 업무 카드 */
.s7-sub {{ display:flex; justify-content:space-between; align-items:baseline; font-size:14px; padding:7px 0;
  border-bottom:1px solid #f0f0ec; font-variant-numeric:tabular-nums; }}
.s7-sub small {{ color:#999; margin-left:8px; }}
.s7-sub.total {{ font-weight:700; font-size:16px; border-bottom:none; }}
.s7-task-h {{ display:flex; gap:8px; align-items:baseline; font-size:15px; margin-bottom:6px; flex-wrap:wrap; }}
.ts-badge.warn {{ background:#fff7e6; color:#7a4b00; }}
.ts-excerpt mark {{ background:#fff1b8; padding:0 1px; }}
[data-testid="stMetricValue"] {{ font-variant-numeric:tabular-nums; }}
/* 표 위 필터 칸이 좁아 칩이 잘리지 않게 */
[data-testid="stMultiSelect"] [data-baseweb="tag"] {{ max-width:none; }}
</style>
"""
S7_CSS += """
<style>
.s7-plan { display:flex; flex-wrap:wrap; gap:6px 14px; }
.s7-plan span { font-size:13px; white-space:nowrap; }
.s7-plan em { font-style:normal; display:inline-block; min-width:22px; text-align:right; margin-right:5px; font-weight:700;
  font-variant-numeric:tabular-nums; }
.s7-plan small { color:#9a9a94; font-size:11px; }
</style>
"""
S7_CSS += """
<style>
.s7-stats { grid-template-columns:repeat(auto-fit, minmax(200px, 1fr)); }
.s7-stats.flat { grid-template-columns:repeat(auto-fit, minmax(150px, 1fr)); }
.s7-ev { font-family:inherit; font-size:12.5px; color:#4a4a45; }
</style>
"""
S7_CSS += """
<style>
.s7-empty { border:1px dashed #d4d4cd; border-radius:6px; padding:18px; text-align:center; color:#80807a; font-size:14px; margin:4px 0 8px; }
</style>
"""
S7_CSS += """
<style>
.s7-sub span small { color:#9a9a94; font-size:12px; margin:0 10px 0 0; font-weight:400; }
</style>
"""
S7_CSS += """
<style>
.ts-task, .ts-plan, .s7-kv, .s7-role-t { overflow-wrap:anywhere; }
</style>
"""
S7_CSS += """
<style>
@media (max-width: 760px) {
  .s7-stats { grid-template-columns:repeat(2, minmax(0, 1fr)) !important; }
  .s7-role { grid-template-columns:1fr; gap:4px; }
}
</style>
"""
S7_CSS += """
<style>
.ts-step { color:#1f2023; font-size:15px; font-weight:700; margin:22px 0 6px; }
.ts-step small { color:#80807a; }
</style>
"""


# ---------------------------------------------------------------- 디자인 시스템 v2 (상담 · S7 공통 토큰)
# 색은 프로젝트용 제안값이다 (Brother 공식 브랜드 인증값 아님). 블루 = 주요 행동·링크·선택·활성 상태.
TOKENS_CSS = """
<style>
:root {
  --color-primary:#0056A6; --color-primary-hover:#004584; --color-primary-soft:#EAF2FB;
  --color-background:#FFFFFF; --color-surface:#F5F7FA; --color-border:#E2E7ED; --color-control-border:#A5B2C1;
  --color-text-primary:#17212E; --color-text-secondary:#526071; --color-text-muted:#697586;
  --color-success:#18794E; --color-success-soft:#EDF7F0; --color-warning:#925400; --color-warning-soft:#FFF5E5;
  --color-error:#B42318; --color-error-soft:#FEF0F0;
}
html, body, [data-testid="stAppViewContainer"], button, input, textarea, [role="dialog"] {
  font-family:"Noto Sans KR","Malgun Gothic","Apple SD Gothic Neo",system-ui,sans-serif;
}
.ts-top {gap:8px;}
.ts-logo-icon {color:var(--color-primary); flex:0 0 20px;}
.ts-brand {font-size:16px; font-weight:700; color:var(--color-text-primary);}
</style>
"""

DESIGN_V2_CSS = TOKENS_CSS + """
<style>
/* S1 과업 카드 3×2 + 두 모델 비교 진입점 */
[class*="st-key-task_"] {border:1px solid var(--color-border); border-radius:8px; padding:12px 14px 14px;
  background:var(--color-background); transition:border-color 150ms, background-color 150ms;}
[class*="st-key-task_"]:hover, [class*="st-key-task_"]:has(button:focus-visible) {
  border-color:var(--color-primary); background:var(--color-primary-soft);}
[class*="st-key-task_"] button {border:0 !important; background:transparent !important; box-shadow:none !important;
  justify-content:flex-start !important; padding:0 !important; min-height:32px !important; color:var(--color-text-primary);}
[class*="st-key-task_"] button > div {justify-content:flex-start !important;}
[class*="st-key-task_"] button p {font-size:16px !important; font-weight:600 !important;}
[class*="st-key-task_"] button [data-testid="stIconMaterial"] {color:var(--color-primary); font-size:20px;}
.ts-task-desc {margin:2px 0 0 28px; font-size:14px; line-height:1.5; color:var(--color-text-secondary);}
.st-key-compare_entry {background:var(--color-surface); border-radius:8px; padding:12px 16px; margin-top:8px;}
.ts-compare-desc {margin:0; font-size:14px; line-height:1.55; color:var(--color-text-secondary);}
.ts-compare-desc strong {color:var(--color-text-primary); margin-right:6px; font-weight:600;}
@media (max-width:640px) {.ts-task-desc {margin-left:0;}}

/* 대화 말풍선: 검정 대신 연한 블루 (사용자 발화) */
.ts-user span {background:var(--color-primary-soft); color:var(--color-text-primary); border:1px solid #CFE0F3;
  border-radius:12px;}
.ts-ask {border-left-color:var(--color-control-border); color:var(--color-text-secondary);}

/* S3 선택지: 선택 = 블루 테두리 + 연한 배경 + 체크 상태 */
[class*="st-key-card"] div[role="radiogroup"] label {border-color:var(--color-border); min-height:44px;
  transition:border-color 150ms, background-color 150ms;}
[class*="st-key-card"] div[role="radiogroup"] label:hover {border-color:var(--color-control-border);}
[class*="st-key-card"] div[role="radiogroup"] label:has(input:checked) {
  border:1px solid var(--color-primary) !important; background:var(--color-primary-soft);}
.ts-chip {background:var(--color-surface); color:var(--color-text-primary);}

/* S2 모델 목록: 선택 = 블루 */
[class*="st-key-mrow_"][class*="_sel"] button {color:var(--color-primary) !important;}
[class*="st-key-mrow_"][class*="_sel"] button p {font-weight:700;}

/* S5 답변: 근거 버튼은 작은 보조 버튼 (36px). 글 길이와 상관없이 항상 오른쪽 같은 열에 둔다 */
[class*="st-key-answer_"] {align-items:flex-start; flex-wrap:nowrap !important;}
[class*="st-key-answer_"] > :first-child {flex:1 1 auto !important; min-width:0;}
[class*="st-key-answer_"] > :not(:first-child) {flex:0 0 auto !important; padding-top:2px;}
@media (max-width:640px) {[class*="st-key-answer_"] {flex-wrap:wrap !important;}}
[data-testid="stMain"]:has(.st-key-topbar) [class*="st-key-ref_"] button {min-height:36px !important;
  padding:4px 10px; border-color:var(--color-control-border); color:var(--color-primary);}
.st-key-answer_lead {background:var(--color-surface);}
.ts-answer-marker {color:var(--color-primary); background:var(--color-primary-soft);}
.ts-guided-count {font-size:14px; font-weight:600; color:var(--color-text-secondary); margin:0;}

/* 버튼형 탭(단일/비교 · 제품 유형 · 안내 읽는 방식): 선택 = 연한 블루 + 블루 글자, 회색 쓰지 않음 */
:is([data-testid="stMain"]:has(.st-key-topbar), [role="dialog"]) [data-testid="stButtonGroup"] button {
  background:#fff; color:var(--color-text-secondary); border-color:var(--color-border); box-shadow:none;}
:is([data-testid="stMain"]:has(.st-key-topbar), [role="dialog"]) [data-testid="stButtonGroup"] button:hover {
  background:var(--color-surface);}
:is([data-testid="stMain"]:has(.st-key-topbar), [role="dialog"]) [data-testid="stButtonGroup"] button[aria-checked="true"] {
  background:var(--color-primary-soft) !important; border-color:var(--color-primary) !important; position:relative; z-index:1;}
:is([data-testid="stMain"]:has(.st-key-topbar), [role="dialog"]) [data-testid="stButtonGroup"] button[aria-checked="true"] p {
  color:var(--color-primary) !important; font-weight:600;}

/* 예시 바꾸기 확인: 한 줄 안내 + 가로 버튼 */
.st-key-replace_example {background:var(--color-warning-soft); border-radius:8px; padding:8px 12px; margin-top:8px;}
.ts-replace-q {margin:0; font-size:14px; color:var(--color-warning);}

/* 미해결 후속: 다시 물을 질문은 인용 박스로, 버튼은 짧게 */
.ts-requery {margin:8px 0; padding:10px 14px; border-left:3px solid var(--color-primary); background:var(--color-surface);
  border-radius:0 8px 8px 0; font-size:15px; line-height:1.6; color:var(--color-text-primary); text-align:left;}

/* 답변 준비 중: 이전 화면(홈 카드·입력창)의 빈 틀이 남지 않게 숨긴다 */
[data-testid="stMain"]:has(.ts-wait-status) :is(.st-key-examples, .st-key-compare_entry, .st-key-askcard,
  .st-key-replace_example, [class*="st-key-task_"], .ts-foot, .ts-h1, .ts-sub, .ts-task-heading) {display:none !important;}
[data-testid="stMain"]:has(.ts-wait-status) [data-testid="stElementContainer"]:has(> [data-stale="true"]) {display:none !important;}

/* S6 근거 패널 */
.ts-evidence-context h3 {font-size:17px; line-height:1.45;}
.ts-evidence-section {font-size:14px; line-height:1.5; color:var(--color-text-secondary); margin:2px 0 0 !important;}
.ts-evidence-page {font-size:14px; color:var(--color-text-primary); font-weight:600; margin:4px 0 0 !important;}
.ts-mpill {border-color:var(--color-border);}
.ts-mpill.me {border:1px solid var(--color-primary); background:var(--color-primary-soft); color:var(--color-primary);}
.ts-evidence-verdict {font-size:13px; color:var(--color-text-secondary); margin:6px 0 0;}
.ts-evidence-verdict.ok {color:var(--color-success);}
.ts-evidence-verdict.ok::before {content:"✓ ";}
</style>
"""

S7_V2_CSS = TOKENS_CSS + """
<style>
/* S7: 고객 화면과 같은 블루·글꼴. 활성 메뉴·선택은 검정 대신 블루 */
.ts-pill.s7-internal {margin-left:8px; border:1px solid var(--color-primary); color:var(--color-primary);
  font-weight:600; border-radius:6px;}
.ts-pill.s7-internal small {color:var(--color-text-secondary);}
[data-testid="stButtonGroup"] button[aria-checked="true"] {background:var(--color-primary) !important;
  border-color:var(--color-primary) !important;}
[data-testid="stButtonGroup"] button:not([aria-checked="true"]):hover {background:var(--color-primary-soft);}
.st-key-s7menu [data-testid="stButtonGroup"] button {min-height:44px;}
.stButton button[data-testid="stBaseButton-primary"] {background:var(--color-primary); border-color:var(--color-primary);}
.stButton button[data-testid="stBaseButton-primary"]:hover:not(:disabled) {background:var(--color-primary-hover);
  border-color:var(--color-primary-hover);}
:is(button,a,input,textarea,summary):focus-visible {outline:2px solid var(--color-primary); outline-offset:2px;}
.ts-cond {background:var(--color-surface);}
.s7-today {border-left-color:var(--color-primary);}
.s7-table th {background:var(--color-surface); color:var(--color-text-secondary); border-bottom-color:var(--color-border);}
.s7-table td {border-bottom-color:var(--color-border);}
.s7-tablewrap, .s7-stats, .s7-roles, .s7-steps, .ts-todos {border-color:var(--color-border);}
.s7-stat {border-color:var(--color-border);}
.s7-muted, .s7-stat span, .s7-stat small, .s7-kv > span {color:var(--color-text-muted);}
.s7-note {color:var(--color-text-secondary);}
.s7-role.me {background:var(--color-primary-soft); box-shadow:inset 3px 0 0 var(--color-primary);}
.s7-tag.new {background:var(--color-primary-soft); color:var(--color-primary);}
.s7-tag.ok, .ts-badge.done, .ts-verdict.pass {background:var(--color-success-soft); color:var(--color-success);}
.s7-tag.bad, .ts-badge.todo, .ts-verdict.fail {background:var(--color-error-soft); color:var(--color-error);}
.s7-tag.warn, .s7-tag.up, .ts-verdict.warn {background:var(--color-warning-soft); color:var(--color-warning);}
.s7-empty {border-color:var(--color-control-border); color:var(--color-text-muted);}
.ts-sec small {font-size:13px;}
</style>
"""
