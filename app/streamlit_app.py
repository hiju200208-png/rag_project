"""질문 · 모델별 답변 · 출처(제목/URL/페이지·절) · 상태 표시.

실행: streamlit run app/streamlit_app.py
"""
import streamlit as st

from brother_rag.config import target_model_codes
from brother_rag.model_codes import extract

st.set_page_config(page_title="Brother 기술지원 RAG", layout="wide")
st.title("Brother 프린터 기술지원")

model = st.selectbox("모델", ["(질문에서 자동 인식)"] + target_model_codes())
config = st.radio("검색 구성", ["A_vector", "B_hybrid", "C_rerank"], index=2, horizontal=True)
question = st.text_area("질문", placeholder="예: MFC-L2805DW에서 종이가 걸렸어요. 뭐부터 확인하나요?")

if st.button("질문하기") and question:
    codes = extract(question) if model.startswith("(") else [model]
    st.caption(f"인식한 모델: {', '.join(codes) or '없음'} · 검색 구성: {config}")
    st.info("3일차에 pipeline.answer() 연결 예정")
