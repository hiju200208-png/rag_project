"""화면 문구 한 곳 (팀 Code Convention: 화면 문구는 src/app_text.py에 모아 기획안 상태 문구와 맞춘다).

근거: 서비스 기획안 v1.4 5장(화면)·6장(상태 문구)·12장(확정 문구). 오류 문구는 사과하지 않고
무엇이 실패했고 무엇을 하면 되는지를 말한다. 기술 용어(임베딩·Re-ranking)는 S7에만 쓴다.
"""
from __future__ import annotations

APP_TITLE = "Brother 기술지원 도우미"

# --- S1 상담 시작 ---
S1_HEADLINE = "프린터 사용 중 어떤 도움이 필요하세요?"
S1_SUB = "공식 설명서를 바탕으로 문제 해결 방법을 안내해 드려요."
S1_PLACEHOLDER = "예: 프린터에 용지가 걸렸어요. 어떻게 해야 하나요?"
S1_SUBMIT = "질문하기"
S1_EMPTY = "질문을 입력해 주세요."
S1_EXAMPLES = {
    "인쇄 문제": "인쇄를 눌러도 아무것도 출력되지 않아요. 무엇부터 확인해야 하나요?",
    "용지 걸림": "프린터에 용지가 걸렸어요. 어떻게 해야 하나요?",
    "연결 및 설정": "프린터를 Wi-Fi에 연결하려면 어떻게 해야 하나요?",
    "스캔 및 복사": "문서를 스캔해서 컴퓨터에 저장하려면 어떻게 해야 하나요?",
    "잉크 및 토너": "잉크나 토너 잔량은 어디에서 확인하나요?",
    "기능 및 사양": "이 프린터는 자동 양면 인쇄를 지원하나요?",
}
S1_TASK_DESC = {
    "인쇄 문제": "인쇄가 안 되거나 결과가 이상할 때",
    "용지 걸림": "용지가 걸렸거나 급지가 안 될 때",
    "연결 및 설정": "Wi-Fi·USB 연결과 초기 설정",
    "스캔 및 복사": "스캔해서 저장하거나 복사할 때",
    "잉크 및 토너": "잔량 확인과 교체·보충 방법",
    "기능 및 사양": "지원 기능과 제품 사양 확인",
}
S1_COMPARE = "두 모델 비교"
S1_COMPARE_DESC = "지원 모델 두 대를 골라 화면·인쇄 기능 등을 나란히 비교해요."
NEW_CONSULT = "새 상담"

# --- S2 모델 선택 (12장 1번 확정 문구) ---
S2_TITLE = "사용 중인 프린터를 선택해 주세요"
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
CONFLICT_TITLE = "어떤 프린터에 대해 물어보셨나요?"
CONFLICT_BODY = "질문에 적힌 모델과 선택한 모델이 달라요. 안내받을 제품을 확인해 주세요."
CONFLICT_EDIT = "질문 수정"

# --- S3 추가 확인 ---
S3_CONFIRM = "이 조건으로 확인"
S3_OTHER_INPUT = "화면에 보이는 메시지를 그대로 적어 주세요"

# --- S4 답변 준비 중 ---
S4_TITLE = "답변을 준비하고 있어요"
S4_DETAIL = "질문에 맞는 공식 설명서를 확인 중이에요."
# 로컬 /agent/invoke 한 번 호출이라 서버 안의 검색·확인·작성은 한 단계로 보여준다 (진행을 꾸며내지 않음)
S4_STEPS = ("질문 보내기", "설명서에서 찾고 {model}에 해당하는지 확인하며 답변 작성", "답변 정리하기")
API_DOWN = "기술지원 서비스에 연결하지 못했어요."
S4_SLOW = "설명서를 확인하는 데 시간이 조금 더 걸리고 있어요."

# --- S5 답변 결과 ---
S5_APPLIED = "✓ 적용 확인"
S5_CHANGE_CONDITION = "조건 바꾸기"
S5_CONFIRMED_CONDITIONS = "확인한 조건 보기"
S5_PROCEDURE_MODE = "안내 읽는 방식"
S5_ALL_STEPS = "전체 절차"
S5_GUIDED_STEPS = "단계별 따라 하기"
S5_GUIDED_CAUTION = "함께 확인할 주의사항"
S5_RESOLUTION_QUESTION = "문제가 해결됐나요?"
S5_LEAD = {"troubleshooting": "먼저 할 일", "how_to": "먼저 할 일", "spec": "결론",
           "comparison": "모델별 결과", None: "답변"}
S5_MORE_STEPS = "이어지는 내용 {n}개 보기"
S5_SOURCES = "근거"
S5_OPEN_PANEL = "공식 설명서 보기"
S5_SOLVED = "해결됐어요"
S5_NOT_SOLVED = "아직 안 돼요"
S5_THANKS = "문제가 해결되었어요. 다른 질문도 이어서 물어볼 수 있어요."
S5_FOLLOWUP = "{model}에 대해 더 물어보세요"
S5_PARTIAL = "이 항목은 {found} 설명서 근거에서만 확인했어요. {missing}는 확인하지 못했어요."

# --- S5′ 아직 안 돼요 ---
S5P_TITLE = "어떤 부분에서 해결되지 않았나요?"
S5P_OPTIONS = ("같은 오류 메시지가 계속 표시돼요", "해결 단계 중 막힌 부분이 있어요", "처음에 선택한 조건이 달라요")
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
    "insufficient_evidence": ("warning", "현재 제공된 공식 자료에서는 이 정보를 확인할 수 없어요.",
                              "질문 수정 · 확인한 자료 범위 보기"),
    "retrieval_error": ("error", "공식 설명서를 불러오는 데 문제가 발생했어요.", "다시 시도"),
    "generation_error": ("error", "답변을 준비하지 못했어요.", "다시 시도"),
    "timeout": ("error", "답변을 불러오는 데 시간이 너무 오래 걸렸어요.", "다시 시도"),
}
RETRY = "다시 시도"
