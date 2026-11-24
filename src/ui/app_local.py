"""나경 1차 기능형 UI (로컬 전용). 기존 src/app.py는 건드리지 않는다.

실행 (팀 저장소 루트에서):
    uv run streamlit run src/ui/app_local.py

- 상담 (S1~S6): 로컬 /agent/invoke 호출 (공식 평가와 같은 경로). 로컬 API를 먼저 띄워야 한다.
  S6의 절·인쇄 쪽·원문 발췌는 이 PC의 청크 파일에서 채운다.
- 팀 검증 (S7): 로컬 API(기본 http://127.0.0.1:8000)와 results/eval_runs/를 읽는다. 일반 사용자 화면 아님.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # streamlit은 src를 패키지로 모름

import streamlit as st

from src import app_text as T
from src.ui import page_consult, page_workspace

st.set_page_config(page_title=T.APP_TITLE, layout="wide")
# 기획안: 시연 패널(S7)은 일반 사용자 화면에 노출하지 않는다 → 메뉴를 숨기고 /s7 주소로만 연다
consult = st.Page(page_consult.render, title="기술지원 상담", url_path="consult", default=True)
# S7 → 상담 링크는 앱 안 이동(page_link)이어야 세션(로컬 API 주소 등)이 이어진다. 주소창 이동은 새 세션
page_workspace.CONSULT_PAGE = consult
nav = st.navigation([consult, st.Page(page_workspace.render, title="S7 팀 검증", url_path="s7")], position="hidden")
nav.run()
