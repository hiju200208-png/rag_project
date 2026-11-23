# 서버 PC 준비와 공식 제출 (Team Agent)

공식 평가는 주최측 Runner가 우리가 포털에 등록한 주소로 `GET /health`, `POST /agent/invoke`를 직접 부른다.
기준 공지: **"[RAG League] 공식 제출 일정 및 최종 평가·순위 산정 안내" (11/22 19:11, 다른 공지보다 우선)**,
"[필독] Team Agent API 규격 v2 및 공식 제출 준비 안내" (11/22 개정), "[긴급] Team Agent Endpoint 및 사전 테스트 재확인 안내".

## 0. 일정과 점수 (최우선 공지 요약)

| 날짜 | 제출 시간 | 횟수 | 점수에 들어가는 것 |
|---|---|---|---|
| 11/23(월) | 09:00~22:00 | 2회 | **첫 번째 제출 점수만** (두 번째는 피드백용) |
| 11/24(화)~11/29(일) | 09:00~22:00 (주말 포함) | 하루 2회 | 그날 확정 점수 중 **최고점** |
| 11/30(월) Final | **09:00~12:00** | **1회** | 별도 Final 세트 점수, 제출 순간 SHA 고정 |

```text
최종 점수 = 0.56 × D(7일 일별 최고점 평균) + 0.24 × F(Final) + 0.20 × P(발표·질의응답)
점수 = 100 × (0.70 × Answer Accuracy + 0.30 × Evidence Accuracy)
```

이 규칙에서 나오는 운영 원칙

- **하루라도 빠지면 그날 0점** → D에서 1/7이 빠진다(최대 8점). 매일 최소 1회는 반드시 낸다. 주말도 마찬가지라 서버를 켤 PC·장소를 미리 정한다.
- **우리 팀 원인 실패(서버 꺼짐·시간 초과·형식 오류)도 0점, 횟수 차감**. 화려한 기능보다 끝까지 응답하는 안정성이 먼저다.
- **11/23은 첫 제출만 반영** → 첫 제출은 DEV 질문·`check_endpoint`·사전 테스트까지 통과한 버전으로 낸다. 두 번째는 실험용.
- **11/24부터는 그날 최고점** → 1차는 검증된 버전, 2차는 새 시도(재순위화 등)를 내도 손해가 없다.
- **Final은 정오 마감·접수 순서대로 평가** → 11/29 밤까지 Final 커밋을 정하고 11/30 오전 일찍 낸다.
- Hit@5·P95·Token·비용은 **대회 최종 순위에 들어가지 않는** 참고 지표다 (60초 제한은 그대로). 최종 순위는 위 식(일별 평균 56 + Final 24 + 발표·질의응답 20)으로만 정한다.
- **Token Usage**: 11/23은 `usage` 미보고가 경고, **11/24 09:00 KST부터 필수 필드 누락·형식 오류가 사전 테스트 FAIL**이다. 보고한 모델이 `gpt-6-luna`/`text-embedding-3-small`과 다르면 FAIL. `check_endpoint`가 같은 날짜 기준으로 판정한다 (`--as-of 2026-11-24T09:00`으로 미리 리허설).

## 1. 네트워크: 어떤 주소를 등록하나

포털·Runner 서버는 학원 네트워크(KANT_16F, `10.2.x.x`) 안에 있다. 서버 PC가 어느 와이파이에 있느냐에 따라 닿는 주소가 다르다.

| 서버 PC 위치 | 학원 IP (`http://10.2.x.x:8000`) | ngrok (`https://….ngrok-free.app`) |
|---|---|---|
| 학원 KANT_16F | 닿음 (방화벽 허용 필요) | 닿음 |
| 집·카페 등 다른 와이파이 | **안 닿음** (집 IP는 사설망이라 밖에서 못 들어옴) | 닿음 |
| 와이파이를 바꾸거나 다시 연결 | IP가 바뀔 수 있음 → 등록 주소 무효 | 고정 주소면 그대로 |

**결정: ngrok 고정 주소(무료 계정에 1개 제공) 하나만 등록한다.**

- 학원·집 어디서 서버를 켜도 같은 주소라 포털 Endpoint를 다시 바꿀 필요가 없다. 주소를 바꾸면 사전 테스트가 "다시 실행 필요"가 된다.
- 학원 IP는 응답이 조금 빠르지만 와이파이가 바뀌면 끊긴다. 응답 시간 대부분은 LLM 호출이라 차이는 작다. (P95는 **기존 운영 리더보드**의 동점 처리 기준일 뿐, 대회 최종 순위와는 관계없다.)
- ngrok은 바깥으로 나가는 연결이라 Windows 방화벽 설정이 필요 없다.

주의

- **평가 중(QUEUED·RUNNING)에는 서버 PC를 옮기지 않는다.** 학원 → 집 이동, 노트북 덮기, 와이파이 전환 모두 연결이 끊겨 그 문항부터 실패하고, 제출 횟수는 돌려받지 못한다. 결과는 최대 1시간 걸리므로 **제출 후 1시간은 그 자리에서 켜 둔다.**
- ngrok 무료 안내 화면("You are about to visit…")은 브라우저에만 나오고 Runner 같은 프로그램 호출에는 나오지 않는다. `check_endpoint`가 같은 방식으로 확인한다.
- ngrok authtoken은 비밀값이다. 저장소·Slack·Q&A에 올리지 않는다.

## 2. 서버 PC 한 번 설정

```powershell
git clone https://github.com/hiju200208-png/rag_project.git
cd rag_project
uv sync                                  # 이후 명령은 모두 uv run으로 (같은 가상환경)
copy .env.example .env                   # .env에 OPENAI_API_KEY=... 입력 (커밋 금지)
```

- ngrok 설치 → `ngrok config add-authtoken <토큰>` → ngrok 대시보드(Domains)에서 무료 고정 주소 확인
- 절전 끄기: 설정 → 시스템 → 전원 → 화면·절전 "안 함", 노트북은 덮개를 닫아도 "아무것도 안 함"
- `.env`에 생성 모델 `gpt-6-luna`가 호출되는지 확인

## 3. 제출할 때마다

**순서: 서버 종료 → 준비(build_index → --check OK) → 서버 시작.** 서버가 켜진 채로 `build_index`를 돌리지 않는다 (색인을 다시 쓰는 중에 요청이 들어오면 실패한다).

```powershell
# 0) 서버(uvicorn) 창이 켜져 있으면 Ctrl+C로 먼저 끈다
git checkout main
git pull
uv run python -m src.ops.prepare_server --download   # PDF 확인 → 쪽 추출 → 청크 → build_index → --check → 커밋 확인
uv run uvicorn src.api:app --host 0.0.0.0 --port 8000  # 창 1 (끄지 않기)
ngrok http 8000 --url=https://<우리 고정 주소>.ngrok-free.app   # 창 2 (끄지 않기)
uv run python -m src.ops.check_endpoint https://<우리 고정 주소>.ngrok-free.app   # 창 3
```

1. `prepare_server` 요약에 `[실패]`가 없어야 한다. 기본이 **제출 준비 판정**이라 색인 입구 없음·`build_index --check` 실패·`index/.build.lock` 남음·HEAD ≠ origin/main·origin/main 조회 실패가 모두 `[실패]`다 (개발 중에는 `--dev`로 경고만). Git 줄의 커밋이 포털 [공식 제출] 화면의 "main 최신 Commit"과 같아야 한다.
2. `check_endpoint`가 PASS면 포털 **[Agent 설정]에서 Endpoint 저장 → [사전 테스트] 실행 → 모든 항목 PASS** 확인. Endpoint를 바꿔 저장하면 사전 테스트가 **STALE(다시 실행 필요)** 상태가 되어 제출할 수 없으니 반드시 다시 돌린다.
3. 포털 [공식 제출] → 제출 (11/23~29 하루 2회 09:00~22:00, 11/30 1회 09:00~12:00). 22:00 직전 제출은 결과가 늦으니 여유 있게.
4. 결과가 FINALIZED될 때까지 서버·ngrok·와이파이를 그대로 둔다.

**평가가 끝날 때까지 코드·색인을 바꾸지 않는다** (제출 커밋 == 실행 중인 코드).
다음 버전을 만들 때는 다른 PC나 다른 폴더에서 작업한다.

## 4. 문제가 생기면

| 증상 | 확인 |
|---|---|
| `prepare_server`: PDF 해시 불일치 | 덮어쓰지 않고 멈춘다. `--redownload`로 기존 파일을 `*.mismatch.pdf`로 백업한 뒤 다시 받는다. 다시 받은 것도 다르면(`*.part`로 남음) 공식 PDF가 바뀐 것일 수 있으니 팀에 공유 |
| `prepare_server`: `index/.build.lock` 남음 | 다른 `build_index`가 돌고 있지 않은지 확인 → 이전 실패 원인 확인 → 잠금 파일 삭제 → 다시 실행 |
| 사전 테스트가 STALE | Endpoint를 바꿔 저장했음 → [사전 테스트] 다시 실행 |
| `check_endpoint`: 연결 실패 | uvicorn·ngrok 창이 켜져 있는지, ngrok 주소가 포털 등록 주소와 같은지 |
| `/health`는 되는데 `/agent/invoke`가 500 | uvicorn 창의 오류. `.env`의 키, 색인(`index/`) 생성 여부 |
| 60초에 가까움 | 검색 후보 수·LLM 호출 횟수 줄이기 |
| `usage.model` FAIL | 생성 모델이 `gpt-6-luna`가 아님 (`src/common/config.py`) |
| 포털 사전 테스트만 실패 | 다른 네트워크의 PC에서 `check_endpoint`를 돌려 본다. 포털 화면의 오류 문장을 Q&A에 (키·토큰 제외) |
