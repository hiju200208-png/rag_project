"""화면 문구 한 곳 (팀 Code Convention: 화면 문구는 src/app_text.py에 모아 기획안 상태 문구와 맞춘다).

근거: 서비스 기획안 v1.4 5장(화면)·6장(상태 문구)·12장(확정 문구). 오류 문구는 사과하지 않고
무엇이 실패했고 무엇을 하면 되는지를 말한다. 기술 용어(임베딩·Re-ranking)는 S7에만 쓴다.
"""
from __future__ import annotations

APP_TITLE = "Brother 기술지원 도우미"

# --- S1 상담 시작 ---
S1_HEADLINE = "프린터 사용 중 무엇이 궁금하세요?"
S1_SUB = "문제 해결, 설정 방법, 기능·사양, 모델 비교 모두 물어볼 수 있어요. 모델명을 몰라도 시작할 수 있어요."
S1_PLACEHOLDER = "예: DCP-T830DW 프린터에서 용지가 걸렸어요. 어떻게 해야 하나요?"
S1_SUBMIT = "질문하기"
S1_EMPTY = "질문을 입력해 주세요."
S1_SCOPE = "지원 모델 10종의 한국어 공식 사용자 설명서 2종을 기준으로 답해요."
S1_EXAMPLES = {
    "용지가 걸렸어요": "DCP-T830DW 프린터에서 용지가 걸렸어요. 어떻게 해야 하나요?",
    "무선 연결은 어떻게 설정해요?": "MFC-L2805DW 무선 연결은 어떻게 설정해요?",
    "팩스 기능이 있나요?": "DCP-T830DW는 팩스가 되나요?",
    "두 모델 화면 비교": "MFC-L2805DW랑 MFC-L2885DW 화면이 어떻게 달라요?",
}
NEW_CONSULT = "새 상담"

# --- S2 모델 선택 (12장 1번 확정 문구) ---
S2_TITLE = "모델 선택"
S2_SELECT_BUTTON = "＋ 모델 선택"
S2_OPTIONAL = "선택 사항"
S2_SEARCH = "모델명 검색"
S2_GUIDE = ("프린터 본체나 구매 상자에서 DCP-T830DW처럼 영문과 숫자가 섞인 모델 코드를 찾아주세요. "
            "모델명을 모르시면 질문부터 하셔도 돼요.")
S2_NO_MATCH = "‘{q}’와 일치하는 지원 모델이 없어요. 기기의 모델명을 다시 확인하거나 아래 목록에서 골라 주세요."
S2_DONE = "모델 선택 완료"
S2_UNKNOWN = "모델을 모르겠어요"
S2_CURRENT = "현재 모델"
S2_NONE = "선택 안 함"

# --- 모델 충돌 (화면 전용) ---
CONFLICT_TITLE = "어느 모델을 기준으로 확인할까요?"
CONFLICT_BODY = "질문에는 {q_models}, 화면에서는 {selected}를 골랐어요."
CONFLICT_EDIT = "질문 수정"

# --- S3 추가 확인 ---
S3_CONFIRM = "이 조건으로 확인"
S3_OTHER_INPUT = "화면에 보이는 메시지를 그대로 적어 주세요"

# --- S4 답변 준비 중 ---
S4_TITLE = "답변을 준비하는 동안 기다려 주세요"
# 로컬 /agent/invoke 한 번 호출이라 서버 안의 검색·확인·작성은 한 단계로 보여준다 (진행을 꾸며내지 않음)
S4_STEPS = ("질문 보내기", "설명서에서 찾고 {model}에 해당하는지 확인하며 답변 작성", "답변 정리하기")
API_DOWN = "로컬 API에 연결하지 못했어요. 터미널에서 `uv run uvicorn src.api:app --host 127.0.0.1 --port 8000`을 실행한 뒤 다시 시도해 주세요."
S4_SLOW = "설명서를 확인하는 데 시간이 조금 더 걸리고 있어요."

# --- S5 답변 결과 ---
S5_APPLIED = "✓ 적용 확인"
S5_CHANGE_CONDITION = "조건 바꾸기"
S5_LEAD = {"troubleshooting": "먼저 할 일", "how_to": "먼저 할 일", "spec": "결론",
           "comparison": "모델별 결과", None: "답변"}
S5_MORE_STEPS = "이어지는 내용 {n}개 보기"
S5_SOURCES = "근거"
S5_OPEN_PANEL = "공식 설명서 보기"
S5_SOLVED = "해결됐어요"
S5_NOT_SOLVED = "아직 안 돼요"
S5_THANKS = "해결됐다니 다행이에요. 다른 질문이 있으면 이어서 물어보세요."
S5_FOLLOWUP = "{model}에 대해 더 물어보세요"
S5_PARTIAL = "이 항목은 {found} 설명서 근거에서만 확인했어요. {missing}는 확인하지 못했어요."

# --- S5′ 아직 안 돼요 ---
S5P_TITLE = "어떤 상황인가요?"
S5P_OPTIONS = ("메시지가 계속 떠요", "어느 단계에서 막혔어요", "조건이 달라요")
S5P_MESSAGE_Q = "{model}에서 {message} 메시지가 조치 후에도 계속 표시돼요. 어떻게 해야 하나요?"
S5P_STEP_PICK = "막힌 부분을 골라 주세요"
S5P_STEP_Q = "{model}에서 다음 단계가 잘 안 돼요: {step}"
S5P_RERUN = "이 조건으로 다시 답변"
S5P_NO_GUESS = "설명서에 있는 절차만 안내해요. 설명서 밖의 해결책은 만들지 않아요."

# --- S6 공식 설명서 패널 ---
S6_TITLE = "공식 설명서"
S6_ROLE_FIRST = {"troubleshooting": "첫 조치의 근거", "how_to": "첫 단계의 근거", "spec": "결론의 근거",
                 "comparison": "비교 결과의 근거", None: "답변의 근거"}
S6_ROLE_N = "근거 {n}"
S6_PRINTED = "설명서 인쇄 쪽수 {p}쪽"
S6_MODELS = "적용 모델"
S6_OPEN_PDF = "공식 PDF 열기 ↗"
S6_EXCERPT = "검색된 원문 (답변 생성에 전달된 부분)"
S6_SWITCH = "{role} 보기"

# --- 상태 (기획안 6장). (표시 종류, 제목, 다음 행동) ---
STATUS = {
    "answered": ("success", "{model} 안내", "결과 읽기 · 근거 보기"),
    "unsupported_confirmed": ("success", "{model} 안내", "지원 여부 근거 보기"),
    "answered_by_condition": ("info", "조건에 따라 절차가 달라요. 경로별로 안내할게요.", "내 조건 선택해 좁히기"),
    "partial": ("warning", "일부만 확인했어요", "확인된 근거 보기"),
    "out_of_scope": ("warning", "현재 이 모델은 지원 목록에 없어요.", "지원 모델 보기 · 질문 수정"),
    "insufficient_evidence": ("warning", "제공된 설명서에서 이 정보를 확인할 수 없어요.",
                              "질문 수정 · 확인한 자료 범위 보기"),
    "retrieval_error": ("error", "설명서를 검색하지 못했어요. 질문은 그대로 두었으니 다시 시도해 주세요.", "다시 시도"),
    "generation_error": ("error", "답변을 만들지 못했어요. 다시 시도해 주세요.", "다시 시도"),
    "timeout": ("error", "답변 시간이 초과됐어요. 다시 시도해 주세요.", "다시 시도"),
}
RETRY = "다시 시도"
SCOPE_INFO = "확인한 자료 범위: 잉크젯 공통 온라인 사용자 설명서, 흑백 레이저 공통 온라인 사용자 설명서 (지원 모델 10종)"
