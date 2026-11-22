# 서버 PC 준비와 공식 제출 (Team Agent)

공식 평가는 주최측 Runner가 우리가 포털에 등록한 주소로 `GET /health`, `POST /agent/invoke`를 직접 부른다.
기준 공지: "[필독] Team Agent API 규격 v2 및 공식 제출 준비 안내" (11/22 개정), "[긴급] Team Agent Endpoint 및 사전 테스트 재확인 안내".

## 1. 네트워크: 어떤 주소를 등록하나

포털·Runner 서버는 학원 네트워크(KANT_16F, `10.2.x.x`) 안에 있다. 서버 PC가 어느 와이파이에 있느냐에 따라 닿는 주소가 다르다.

| 서버 PC 위치 | 학원 IP (`http://10.2.x.x:8000`) | ngrok (`https://….ngrok-free.app`) |
|---|---|---|
| 학원 KANT_16F | 닿음 (방화벽 허용 필요) | 닿음 |
| 집·카페 등 다른 와이파이 | **안 닿음** (집 IP는 사설망이라 밖에서 못 들어옴) | 닿음 |
| 와이파이를 바꾸거나 다시 연결 | IP가 바뀔 수 있음 → 등록 주소 무효 | 고정 주소면 그대로 |

**결정: ngrok 고정 주소(무료 계정에 1개 제공) 하나만 등록한다.**

- 학원·집 어디서 서버를 켜도 같은 주소라 포털 Endpoint를 다시 바꿀 필요가 없다. 주소를 바꾸면 사전 테스트가 "다시 실행 필요"가 된다.
- 학원 IP는 응답이 조금 빠르지만(P95가 순위 3번째 기준) 와이파이가 바뀌면 끊긴다. 응답 시간 대부분은 LLM 호출이라 차이는 작다.
- ngrok은 바깥으로 나가는 연결이라 Windows 방화벽 설정이 필요 없다.

주의

- **평가 중(QUEUED·RUNNING)에는 서버 PC를 옮기지 않는다.** 학원 → 집 이동, 노트북 덮기, 와이파이 전환 모두 연결이 끊겨 그 문항부터 실패하고, 제출 횟수는 돌려받지 못한다. 결과는 최대 1시간 걸리므로 **제출 후 1시간은 그 자리에서 켜 둔다.**
- ngrok 무료 안내 화면("You are about to visit…")은 브라우저에만 나오고 Runner 같은 프로그램 호출에는 나오지 않는다. `check_endpoint`가 같은 방식으로 확인한다.
- ngrok authtoken은 비밀값이다. 저장소·Slack·Q&A에 올리지 않는다.

## 2. 서버 PC 한 번 설정

```powershell
git clone https://github.com/hiju200208-png/rag_project.git
cd rag_project
uv sync                                  # 또는 pip install -e .
copy .env.example .env                   # .env에 OPENAI_API_KEY=... 입력 (커밋 금지)
```

- ngrok 설치 → `ngrok config add-authtoken <토큰>` → ngrok 대시보드(Domains)에서 무료 고정 주소 확인
- 절전 끄기: 설정 → 시스템 → 전원 → 화면·절전 "안 함", 노트북은 덮개를 닫아도 "아무것도 안 함"
- `.env`에 생성 모델 `gpt-6-luna`가 호출되는지 확인

## 3. 제출할 때마다

```powershell
git checkout main
git pull
python -m src.ops.prepare_server --download     # PDF 확인 → 쪽 추출 → 청크 → 색인 → 커밋 확인
uvicorn src.api:app --host 0.0.0.0 --port 8000  # 창 1 (끄지 않기)
ngrok http 8000 --url=https://<우리 고정 주소>.ngrok-free.app   # 창 2 (끄지 않기)
python -m src.ops.check_endpoint https://<우리 고정 주소>.ngrok-free.app   # 창 3
```

1. `prepare_server` 요약에 `[실패]`가 없어야 한다. Git 줄의 커밋이 포털 [공식 제출] 화면의 "main 최신 Commit"과 같아야 한다.
2. `check_endpoint`가 PASS면 포털 [사전 테스트] 실행 → 모든 항목 PASS 확인.
3. 포털 [공식 제출] → 제출 (팀당 하루 2회, 09:00~22:00).
4. 결과가 FINALIZED될 때까지 서버·ngrok·와이파이를 그대로 둔다.

**평가가 끝날 때까지 코드·색인을 바꾸지 않는다** (제출 커밋 == 실행 중인 코드).
다음 버전을 만들 때는 다른 PC나 다른 폴더에서 작업한다.

## 4. 문제가 생기면

| 증상 | 확인 |
|---|---|
| `check_endpoint`: 연결 실패 | uvicorn·ngrok 창이 켜져 있는지, ngrok 주소가 포털 등록 주소와 같은지 |
| `/health`는 되는데 `/agent/invoke`가 500 | uvicorn 창의 오류. `.env`의 키, 색인(`index/`) 생성 여부 |
| 60초에 가까움 | 검색 후보 수·LLM 호출 횟수 줄이기 |
| `usage.model` FAIL | 생성 모델이 `gpt-6-luna`가 아님 (`src/common/config.py`) |
| 포털 사전 테스트만 실패 | 다른 네트워크의 PC에서 `check_endpoint`를 돌려 본다. 포털 화면의 오류 문장을 Q&A에 (키·토큰 제외) |
