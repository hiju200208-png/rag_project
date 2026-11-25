# Baseline

마지막 갱신: 2026-11-23 KST

## 현재 채택 기준: Day-1 `cdf3317`

| 항목 | 값 |
|---|---|
| Git commit | `cdf3317` |
| 데이터 범위 | MAN 공식 설명서 2종 |
| 청크 수 | 1,781 |
| fingerprint | `092bc898189c` |
| 임베딩 | `text-embedding-3-small` |
| Vector store | Chroma |
| Sparse search | Kiwi BM25 |
| 기본 검색 | `B_hybrid` |
| 결합 | RRF, 사양 절 BM25 상위 3개 추가 |
| 생성 | `gpt-6-luna` |
| 생성 context | 검색 상위 5개 청크 |
| 재정렬 | 기본 비활성, 별도 실험 |

## 이 기준의 검증 이력

- PR #17·#18·#19 통합 후 생성 테스트 60개 통과
- 비네트워크 전체 회귀 419 passed, 23 skipped 기록
- 서버 배포·Preflight PASS 후 Day-1 제출 #16에 사용
- 공식 평가 서버 로그에서 HTTP 500 13회 확인

테스트 통과는 공식 성능을 보장하지 않는다. 특히 근거 검증 실패가 API에서 HTTP 500으로 변환된 운영 결함이 이 기준에서 발견됐다.

## 알려진 결함

### Grounding failure의 HTTP 500 변환

```text
1차 답변 근거 검증 실패
→ 교정 생성 1회
→ 교정 답변도 검증 실패
→ GENERATION_ERROR
→ api.py에서 HTTP 500
→ Runner 재시도 후 반복 실패 가능
```

수정 후보는 PR #21이다. 채택 전까지는 현재 기준의 결함으로 기록한다.

## 다음 기준 후보: Day-2

아래 항목이 모두 확인되기 전에는 Day-2 기준으로 승격하지 않는다.

- QSG PDF 2종의 SHA-256 일치
- 4개 문서의 파싱·청킹 및 문서별 `pdf_page` 보존
- 새 청크 수와 fingerprint 기록
- 색인 재생성 및 manifest 검사
- PR #20의 `cache_hit`과 QSG 문서 ID 계약 반영
- PR #21의 grounding failure 응답 수정 반영
- DEV·Endpoint·Preflight 통과

## 실험 비교 규칙

1. 이 문서의 기준 커밋에서 시작한다.
2. 데이터·검색·생성·API 중 한 축만 변경한다.
3. 동일한 평가 질문, 모델, 프롬프트, 데이터 fingerprint를 사용한다.
4. Answer, Evidence, Hit@5, Abstention, 오류 수, P95를 함께 기록한다.
5. 기존 정답과 정상 거부의 회귀가 없는지 확인한다.
6. 개선이 확인된 경우에만 새 기준 커밋과 결과로 이 문서를 갱신한다.
