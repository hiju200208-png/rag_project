# STEP 04 운영 증빙과 승인 후 평가 계획

## 읽기 전용 검증

```powershell
python -m src.ops.prepare_server --check --dev
python -m src.ops.runtime_manifest --questions data/questions_readiness_dev_v2.json --out results/scratch/runtime-baseline.json
python -m src.evaluation.efficiency --run <runner.jsonl> --journal <usage_audit.jsonl> --agent <agent.jsonl> --output results/scratch/efficiency.json
```

runtime_manifest는 현재 로드된 ChunkStore, BM25, Chroma와 기존 읽기 전용 검사 결과를 대조한다. 전체·문서별 청크 수, 토크나이저, 색인 지문, 원문·Context 근거 지문, PDF 해시, G03 구조 검증, 실제 생성 프롬프트 및 설정, git 상태를 기록한다. 현 Supabase는 기존 remote_index.check와 테스트를 사용한다. STEP 04의 preflight는 원격 실행을 증빙할 때까지 HOLD다.

로컬 서버의 RAG_RUNTIME_MANIFEST=1에서만 /health의 manifest 조회를 사용한다. 기본 /health와 invoke 스키마는 그대로다. verify-runtime 옵션은 실제 검색 구성·생성 모델·git 증빙이 다르면 invoke 전에 중단하고, 시작·끝 manifest가 달라지면 실행을 HOLD로 저장한다. 결함·타임아웃을 포함한 Runner 전체 시간을 사용한다. SDK·검색 시간은 별도 계층으로 기록하고 exclusive_stages에서 중첩 호출 시간을 빼므로 합산 중복을 피한다. 에이전트 로그 자체의 최종 쓰기와 HTTP 직렬화·네트워크는 내부 단계로 미측정이며 Runner 전체 시간에는 포함된다.

## 후보 상태

| 후보 | 상태 | 범위, 의존 관계, Fallback |
| --- | --- | --- |
| A 기존 B_hybrid | 운영 | 코퍼스 1836, 기존 색인과 프롬프트. 구조 후보 및 C Rerank 비활성 |
| B Context Packing | 오프라인 | 원문 검토 관계, 동일 Top20, 완전한 근거 그룹, 적정 예산 필요. 불명확하면 기존 Context |
| C 청킹 후보 | 격리 | 코퍼스 1966, 현재 캐시에서 신규 176개. 새 색인과 공통 원문 라벨 매핑 필요. 현재 1836개 색인 유지 |
| D grounding_review | 오프라인 | 인용된 행의 검토된 타입·범위 필요. 항목·조건 해석 불가 또는 상충 근거는 미측정. 통합 시 중복 판정 없이 한 증거 단위를 한 번 평가 |
| E 질의 분해·Adaptive·선택적 Rerank | 기본 비활성 | 동일 텍스트·모델 순서·요청별 검색 콜백 경계 내 재사용. 후보 조건 미충족 시 기존 순서. 활성화는 실제 검색·정확도 보호 검증 이후 |

검색 로그에는 모델 범위별 BM25·사양 BM25·Vector·RRF Top20과 BM25 필터 세트 해시·건수가 순서대로 기록된다. 추가 검색 여부는 단계 기록으로 확인한다. 이 자료와 최종 Top20을 함께 보면 DCP 중량 근거가 BM25, Vector, 병합 중 어디에서 처음 빠지는지 비교할 수 있다. 이전 로그의 DEV-01은 비교 불가능을 유지한다.

## 승인 후 실행 순서

1. 기준선 manifest와 허용 로그를 별도 경로에 고정한다. 실험은 평가 라벨 버전, PDF 원문, 설정 및 질의 목록을 고정하고 한 변인씩 바꾼다.
2. 운영 B_hybrid에서 기존 공개 DEV 중 승인된 3문항 Smoke를 실행한다. 기준선 10문항 결과를 확보한다.
3. 동일 Ranking Replay와 실제 검색·Context 후보 B, 선택적 검색 후보 E를 각각 기준선과 비교한다. 후보별 서버 활성 설정 증빙이 필요하다.
4. 별도 후보 C 색인으로 비교한다. 두 코퍼스의 평가 근거는 검토된 PDF·페이지·모델·조건·사실로 대응시킨다. 청크 ID 일치만으로 합치지 않는다. 근거가 바뀐 항목과 DEV-01 미대응을 coverage에 노출한다.
5. D를 단독 평가해 과차단·오통과를 비교한다. 검토된 타입 추출과 운영 연결 전에는 오프라인 결과만 인정한다.
6. 확정된 #86을 통합 후 같은 기준으로 재검증한다. 단계별 Usage와 Context 연결은 실제 SDK 호출 직전의 phase / ordinal, record_context_attempt 및 usage_audit.call을 사용한다. 교정·재확인 직전 request_budget.current().timeout_for, Context 선택·검증에 telemetry.span을 연결한다. 연결되지 않은 단계는 미측정이다.
7. 최종 기준·통합 후보를 10문항씩 독립 2회 실행한다. 비교 전 동일 평가 조건을 확인한다. 의도적으로 바꾼 후보 설정·데이터는 통제된 별도 실험으로 기록하고 기존 Gate의 비교 요건을 유지한다.

```powershell
$env:RAG_RUNTIME_MANIFEST='1'
python -m uvicorn src.api:app --host 127.0.0.1 --port 8000
# 승인 후 별도 터미널에서만 실행
python -m src.evaluation.run --endpoint http://127.0.0.1:8000 --config B_hybrid --llm gpt-6-luna --questions data/questions_readiness_dev_v2.json --only DEV-01,DEV-05,DEV-07 --verify-runtime --note smoke
python -m src.evaluation.run --endpoint http://127.0.0.1:8000 --config B_hybrid --llm gpt-6-luna --questions data/questions_readiness_dev_v2.json --verify-runtime --note baseline-r1
python -m src.evaluation.readiness --questions data/questions_readiness_dev_v2.json --corpus data/processed/chunks.jsonl --usage-journal <journal.jsonl> --api-log <agent.jsonl> <baseline1.jsonl> <baseline2.jsonl> <candidate1.jsonl> <candidate2.jsonl>
```

현재 B·C·D의 실제 서버 연결은 승인 후 통합 단계가 필요하다. 위 실행 명령은 현재 B_hybrid의 실제 사전 검증과 기준선 수집에 해당한다. 후보 실행에 동일 명령을 쓸 때는 설정·활성 기능·데이터를 서버 manifest에 반영하고 별도 실행 ID로 저장한다.

## 사용량 산정

Smoke 3 + 기준 10 + 단일 후보 4×10 + 최종 2×2×10 = **93 Runner 요청**이다. 기준 10문항을 후보별로 재사용하는 계획이며 매칭 가능한 경우에만 사용한다. HTTP 재시도 전과 캐시 재사용 경로 기준으로 질의 임베딩·최초 생성은 각각 최대 93콜이다. C 신규 코퍼스의 임베딩 대상은 176개 텍스트이며 합계 UTF-8 94,224바이트로 보수적인 토큰 상한은 94,224다. 배치 64로 최대 3 SDK 호출이다.

현 생성 경로의 빈 응답 재시도와 근거 교정은 실행당 0~2콜이며 93 요청에서 0~186콜이다. E의 선택적 Rerank는 단일 후보 10문항 기준 0~10콜이다. HTTP 재시도로 실제 서버 시도가 최대 186회가 되면 해당 단계 상한도 최대 두 배가 된다. SDK 내부 재시도 횟수와 #86 재확인 횟수는 미측정이며 별도 예산 합의가 필요하다.

생성 호출당 입력 2,000~6,000, 출력 100~2,000 토큰을 가정한다. 최초 93콜만 모두 실행하는 하단은 입력 186,000·출력 9,300 토큰, 교정·Rerank까지 289콜이 발생하는 상단은 입력 1,734,000·출력 578,000 토큰이다. Standard 공개 단가와 캐시 할인 미적용 기준으로 생성·Rerank 약 USD 0.0233~0.4624다. 질의당 20~120 임베딩 토큰 가정은 약 USD 0.00004~0.00023이며 C의 신규 임베딩 상한은 약 USD 0.00189다. 이 범위는 계획 시나리오이며 Runner/SDK 재시도 및 #86 추가 호출을 제외했다. 실제 비용은 관측된 모델·단계·캐시 및 Usage에 가격을 적용할 수 있을 때만 기록한다.

공개 단가 확인일 2026-11-26. [GPT-6 Luna](https://developers.openai.com/api/docs/models/gpt-6-luna) · [text-embedding-3-small](https://developers.openai.com/api/docs/models/text-embedding-3-small)
