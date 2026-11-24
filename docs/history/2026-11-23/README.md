# 2026-11-23 Day-1 공개 DEV 실험 기록 (고나경)

이 폴더는 [PR #13](https://github.com/hiju200208-png/rag_project/pull/13)·[#14](https://github.com/hiju200208-png/rag_project/pull/14)·[#15](https://github.com/hiju200208-png/rag_project/pull/15)의 **역사적 실험·근거 판정·로컬 API QA 기록**을 최신 `main`에서 분리하여 보존한다. 변경 이력 비교용으로만 사용하며, 현재 성능 또는 공식 평가 기준선으로 간주하지 않는다.

| 보존 자료 | 원본 PR | 시점과 용도 |
|---|---|---|
| [retrieval-baseline.md](retrieval-baseline.md) | #13 | 공개 DEV 초기 A/B 검색 6/8 vs 5/8, 미스 원인과 당시 결정 |
| [dev-evidence-review.md](dev-evidence-review.md) | #14 | 공개 DEV 10문항 원문 근거·혼동 행·수동 판정표 |
| [integration-qa.md](integration-qa.md) | #15 | 로컬 `84b65ad` API 10문항 QA 및 후속 개선 이력 |

**원본 실험 로그 보존:**
- [초기 A/B 검색 공개 DEV 로그](../../../results/history/2026-11-23/retrieval_results.jsonl) — 10개 공개 DEV 질문 × 2개 검색 구성, 청크 본문 없음
- [로컬 통합 QA 공개 DEV 로그](../../../results/history/2026-11-23/20261123-172508_B_hybrid_gpt-6-luna_local-84b65ad.jsonl) — 10개 공개 DEV 질문·API 응답
- [당시 자동 집계](../../../results/history/2026-11-23/20261123-172508_B_hybrid_gpt-6-luna_local-84b65ad.summary.json) — `key_facts` 미설정 시점이라 미채점이 포함된 값, 공식 점수 아님

## 기준선·후속 작업의 구분

- **11/23 첫 공식 반영 결과:** Composite **70.52** (제출 커밋 `cdf3317`).
- **11/23 개선판 추가 피드백:** Composite **91.70**, **Day-1 공식 누적 미반영**. 서로 다른 Hidden 평가 Variant일 수 있어 점수 차이를 전부 순수 코드 효과라고 판단하지 않는다.
- **후속 개발:** 검색 [#19](https://github.com/hiju200208-png/rag_project/pull/19)·[#23](https://github.com/hiju200208-png/rag_project/pull/23), 생성·검증 [#17](https://github.com/hiju200208-png/rag_project/pull/17)·[#18](https://github.com/hiju200208-png/rag_project/pull/18)·[#21](https://github.com/hiju200208-png/rag_project/pull/21), 로깅 [#24](https://github.com/hiju200208-png/rag_project/pull/24).
- **현행 성능·Day-2 판단:** `main` 코드·현재 색인 Manifest·같은 공개/자체 회귀셋을 함께 확인한다. 이 이력 문서는 운영 설정을 변경하지 않는다.

## 공개·비공개 구분

이 폴더에는 공개 DEV 질문·응답 및 청크 ID·점수·원문 대조 설명만 포함하고, 공식 원본 PDF·파생 청크 본문·임베딩·색인·Hidden 문항·API 비밀정보는 보관하지 않는다.
