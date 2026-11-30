# FINAL 제출본 기록 (2026-11-30, YG920)

FINAL 공식 제출(팀별 1회) 때 Endpoint에서 평가받은 서버 구성이다. 포털 제출 화면의 Commit 칸은
저장소 main 최신(제출 시점 `0f1b2c6`, #133 머지)을 기록하지만, 실제 채점은 Endpoint 서버 응답으로 이뤄진다.
그 서버(이하 **D**)의 구성은 아래와 같다.

## D 구성

| 항목 | 값 |
|---|---|
| 서버 코드 | `c99419a` (PR #136 `hiju/final-completion`) = #133 `b389fef` + FINAL 완결성 보완 |
| 청크 | 표준 2,015 + 브로슈어 '-' 표시 청크 1개 = **2,016** |
| 색인 fingerprint | **`cb5d7d8d7f49`** |
| 검색·생성 | B_hybrid · prompt v2 · gpt-6-luna · text-embedding-3-small · 완결성 보완 켜짐 · rerank 끔 |
| main과의 관계 | 제출 시점 main `0f1b2c6`(#133 `7dd5f88`)과 달랐다. 이후 #133 마지막 3커밋(`dba68f4`·`a6c55d8`·`7dd5f88`)을 되돌리고 #136을 합쳐 **main 서버 코드를 D(`c99419a`)와 같게** 맞췄다 (`git diff c99419a`는 이 문서·`final_dash_chunks` 모듈·그 테스트만) |

## D 재현

```powershell
git switch --detach c99419a
uv sync --all-groups
uv run python -m src.ops.prepare_server          # 표준 2,015청크
# '-' 표시 청크 (비공개 검토 장부 필요, 이 커밋 이후 main에 있는 모듈)
uv run python -m src.data.final_dash_chunks --facts <비공개>/facts_review.json --ledger <비공개>/review_ledger.json
uv run python -m src.data.build_index
uv run python -m src.data.build_index --check     # 청크 2016개, fingerprint cb5d7d8d7f49
```

main에서 재현할 때는 `git switch --detach c99419a` 대신 main 그대로 쓰면 된다 (서버 코드가 D와 같다).

## 제출 전 검증 (팀 자체 라벨, 공식 점수 아님)

공식 1~5일차 제출 문항 8세트(240문항)를 D 서버에 **새 API 호출로 2회** 보내 채점했다. 모든 지표는 문항별 2회 중 나쁜 쪽 기준이다.

| Composite | Answer | Evidence | Hit@5 | Abstention | False Answer | P95 |
|---|---|---|---|---|---|---|
| 90.5 | 89.6 | 92.5 | 93.9 | 95.4 | 0 | 12.0초 |

- FINAL 산식(0.9 × 문항별 최솟값 평균 + 0.1 × 두 회 모두 만점 비율): **89.48** (최솟값 평균 90.72, 두 회 만점 188/240)
- 정상 보류 27/27 · 부당 보류 11/213 · 오류·타임아웃 0 (480회)
- 같은 실제 제출 응답을 이 채점기로 다시 매기면 공식 점수보다 3~10점 높게 나왔다 (Day3~5). 절대 점수가 아니라 후보 비교용이다.

## 채택·미채택 근거 (같은 2,015/2,016 색인, 새 API 2회)

| 변경 | 처음 세트 60 | 확인용 세트 61 (겹치지 않는 문항) | 판단 |
|---|---|---|---|
| #133 (B) | 78.0 | 82.5 | 기준 |
| + 완결성 보완 (#136) | 80.0 | 83.3 | 두 세트 모두 개선 → 채택 |
| + '-' 표시 청크 (D) | 82.9 | 85.2 | 두 세트 모두 개선, '-' 9문항 0 → 88.9 → 채택 |
| 근거 청크 5 → 8 (#134) | 81.4 | 83.6 (A 85.4보다 낮음) | 확인용에서 뒤집힘 → 미채택 |
| 근거 청크 5 → 12 | 82.9 | 79.7, 정상 보류 하락 | 미채택 |

문항 세트와 실행 기록은 PDF 파생·공식 문항 데이터라 저장소에 넣지 않는다 (#711, `.gitignore`).
