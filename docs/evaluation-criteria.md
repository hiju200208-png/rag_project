# 성공 기준 · 상태 정의

상태 11종과 판정 순서는 서비스 기획안 v1.4 6장이 기준이고, 코드는 `src/common/schemas.py`의 `Status`입니다.

## 성공 답변
- [ ] 질문한 모델과 인용 근거의 적용 모델이 일치
- [ ] 질문의 조건(용지함·메시지·연결 방식 등)이 근거와 일치
- [ ] 적용 모델과 결론(또는 첫 조치)이 먼저, 조건·예외·절차가 뒤에
- [ ] `evidence` 앞 5개 안에 핵심 근거, 확인된 근거에는 `pdf_page`

## 상태 → 공식 응답

| 상태 | 평가 처리 | Runner 응답 |
|---|---|---|
| answered / unsupported_confirmed / answered_by_condition / partial | 응답 | `answer` + `evidence` |
| out_of_scope / insufficient_evidence | 거부 | `evidence: []`, `abstained: true` |
| retrieval_error / generation_error / timeout | 오류 (0점, 별도 집계) | 근거 부족으로 기록하지 않음 |
| needs_condition / model_conflict | 화면 전용 | 평가 모드에서는 쓰지 않음 |

## 판정 순서
1. 검색·생성이 기술적으로 성공했는가? 아니면 오류 3종
2. 질문의 모델이 지원 목록에 있는가? 아니면 out_of_scope
3. 해당 모델의 근거를 찾았는가? 아니면 insufficient_evidence
4. 근거가 지원을 말하는가, 미지원을 말하는가? → answered / unsupported_confirmed
5. 근거가 조건에 따라 갈리는가? → 화면은 needs_condition, 평가 모드는 answered_by_condition

## 기준 맞추기 예시
"DCP-T830DW에서 용지가 걸렸어요" → 적용 모델 DCP-T830DW, 첫 조치 "전기 콘센트에서 제품의 플러그를 뽑습니다." (잉크젯 PDF 321쪽), 조건 근거 320쪽 하단, MP 용지함은 337쪽.
실패 예: 같은 쪽 위쪽의 다른 모델군 절차 인용, 레이저 절차 인용, 근거가 있는데 거부.
