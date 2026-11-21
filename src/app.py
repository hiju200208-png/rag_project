"""Streamlit 화면 S1~S7 (서비스 기획안 v1.4 5장). 3일차에 answer() 연결.

실행: streamlit run src/app.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # streamlit은 src를 패키지로 모름

import streamlit as st  # noqa: E402

from src.common.config import metadata  # noqa: E402
from src.common.model_codes import extract  # noqa: E402

st.set_page_config(page_title="Brother 기술지원", layout="wide")
st.title("프린터 사용 중 무엇이 궁금하세요?")

docs = metadata()["documents"]
options = ["모델을 모르겠어요"] + [f"{d['title']} · {c}" for d in docs for c in d["target_models"]]
choice = st.sidebar.selectbox("모델", options)
question = st.chat_input("예: DCP-T830DW에서 용지가 걸렸어요. 어떻게 해야 하나요?")

if question:
    selected = None if choice == options[0] else choice.split(" · ")[-1]
    in_question = extract(question)
    st.chat_message("user").write(question)
    st.caption(f"화면 선택: {selected or '없음'} · 질문 속 모델: {', '.join(in_question) or '없음'}")
    st.info("3일차에 src.generation.answer.answer() 연결 예정")
