# 데이터 설계 (2일차 확정)

- 청킹 단위: 절 / 절차 / 표 행 / 각주
- 메타데이터: `src/brother_rag/schemas.py`의 `Chunk`
- 페이지 인용 기준: (뷰어 쪽 vs 인쇄 쪽 — 1일차 결정)
- 모델 적용 범위 판단 규칙: (절 제목 / 표 헤더 / 각주 "~모델만")
- 범위 밖 모델 처리: `configs/models.yaml`의 `out_of_scope_models`
