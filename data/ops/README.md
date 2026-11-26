# S7 운영 데이터 (data/ops)

| 파일 | 내용 |
|---|---|
| `plans/<날짜>.json` | 그날 공지 분석: 요구사항 비교(`change`) · Git 판정(`git_status` + `evidence`) · 해결 방안 · 업무 배분(`tasks`) · 추천 문항 구성(`recommended_mix`) · 다음 작업 |
| `question_profiles.json` | 출제 프로필(BASELINE·SCALE·STRUCTURE·REASONING·MIXED) · 추론 유형 R01~R12 · 난이도 하한 · 예전 Integrated/Advanced 의미 |
| `documents.json` | 공식 자료 등록부 (원문 없이 ID·파일·URL·SHA-256·쪽수·적용 모델·추가일·평가 적용일·색인 상태) |
| `pricing.json` | 모델 단가 (확인된 값만, null = 미확인) |

- 날짜별 허용 자료의 기준은 `data/notices/<날짜>.json`의 `documents`다. 새 자료는 새 날짜 공지에만 추가하고 이전 날짜는 고치지 않는다.
- 비공개 문항·PDF 원문·청크는 넣지 않는다. 생성 문항·스냅샷은 `results/scratch/`(git 제외).
- 처리 절차는 `docs/S7_OPERATIONS.md`.
