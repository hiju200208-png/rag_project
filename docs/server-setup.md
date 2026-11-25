# 서버 준비와 공식 제출 (Team Agent · 오라클 VM)

공식 평가에서는 주최측 Runner가 우리가 포털에 등록한 주소로 `GET /health`와 `POST /agent/invoke`를 직접 부른다.
기준 공지: **"[RAG League] 공식 제출 일정 및 최종 평가·순위 산정 안내" (11/22 19:11, 다른 공지보다 우선)**,
"[필독] Team Agent API 규격 v2 및 공식 제출 준비 안내" (11/22 개정), "[긴급] Team Agent Endpoint 및 사전 테스트 재확인 안내".
외부 클라우드 VM 사용은 운영진 답변(Q&A, 11/23)으로 허용됐다. 조건은 [5절](#5-운영진-승인-조건과-대회-후-삭제)에 정리했다.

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

- **하루라도 빠지면 그날 0점**이다. D에서 1/7이 빠지니 최대 8점 손해다. 주말을 포함해 매일 최소 1회는 반드시 낸다.
- **우리 팀 원인으로 실패해도(서버 꺼짐·시간 초과·형식 오류) 0점이고 횟수도 차감**된다. 화려한 기능보다 끝까지 응답하는 안정성이 먼저다. 그래서 서버를 노트북이 아니라 VM에 둔다.
- **11/23은 첫 제출만 반영**된다. 첫 제출은 DEV 질문, `check_endpoint`, 사전 테스트를 모두 통과한 버전으로 낸다. 두 번째는 실험용이다.
- **11/24부터는 그날 최고점**이 반영된다. 1차는 검증된 버전으로 내고, 2차에 새 시도(재순위화 등)를 내도 손해가 없다.
- **Final은 정오 마감이고 접수 순서대로 평가**된다. 11/29 밤까지 Final 커밋을 정하고 11/30 오전 일찍 낸다.
- Hit@5·P95·Token·비용은 **대회 최종 순위에 들어가지 않는** 참고 지표다. 60초 제한은 그대로 적용된다. 최종 순위는 위 식(일별 평균 56 + Final 24 + 발표·질의응답 20)으로만 정한다.
- **Token Usage**
  - 11/23까지는 `usage`를 보고하지 않아도 경고만 나온다. **11/24 09:00 KST부터는 필수 필드가 빠지거나 형식이 틀리면 사전 테스트 FAIL**이다.
  - 보고한 모델이 `gpt-6-luna`/`text-embedding-3-small`과 다르면 FAIL이다.
  - `check_endpoint`가 같은 날짜 기준으로 판정한다. `--as-of 2026-11-24T09:00`으로 미리 리허설할 수 있다.

## 1. 구조: 누가 무엇을 하나

| | 오라클 VM (공식 서버) | 내 노트북 (주 사용 PC) |
|---|---|---|
| 역할 | 공식 평가 서버. 대회 기간 내내 켜 둔다 | 개발, 실험, 속도 검증, VM 관리(SSH) |
| 돌아가는 것 | `uvicorn`(127.0.0.1:8000) + `ngrok`(고정 주소). 둘 다 systemd로 상시 실행 | 코드 수정, 로컬 `uvicorn`(localhost만), `check_endpoint` |
| 데이터 | PDF·청크·색인을 `prepare_server`로 VM 안에서 만든다 | 개발용 사본 |
| 위치 | 상관없음 | 속도를 잴 때는 학원 **KANT_16F** |

**등록 주소는 ngrok 고정 주소(무료 계정에 1개 제공) 하나뿐이다.** 포털 Endpoint는 바꾸지 않는다. 바꾸면 사전 테스트가 STALE이 된다.

- ngrok은 VM에서 밖으로 나가는 연결이다. 그래서 **오라클 보안 목록(Security List)에 8000 포트를 열지 않는다.** 인바운드는 SSH(22)만 둔다.
- 외부와의 통신은 ngrok이 HTTPS로 처리하므로 "HTTPS 원칙"을 지킨다.
- **같은 고정 주소는 한 곳에서만 띄울 수 있다.** VM이 서비스하는 동안 노트북에서 같은 주소로 ngrok을 띄우면 VM 연결이 끊긴다. 노트북 실험은 ngrok 없이 `localhost`로만 한다.

**속도 검증은 KANT_16F에서 노트북으로 VM 주소를 부른다.**

- Runner가 학원 네트워크 안에 있어서, 노트북을 KANT_16F에 붙이고 ngrok 주소를 부르면 Runner와 거의 같은 경로를 잴 수 있다.
- 노트북 로컬 서버로 잰 시간은 실제와 다르니 기준으로 쓰지 않는다.

```powershell
uv run python -m src.ops.check_endpoint https://<우리 고정 주소>.ngrok-free.app
```

## 2. 오라클 VM 한 번 설정

### 2-1. 인스턴스 만들기 (오라클 콘솔)

1. **Compute → Instances → Create instance**에서 다음과 같이 고른다.
   - 이미지: **Canonical Ubuntu 24.04** (aarch64)
   - Shape: **VM.Standard.A1.Flex** (Always Free, ARM)
   - OCPU·메모리: 가능하면 4 OCPU / 24GB, 안 되면 2 OCPU / 12GB. 재순위화 모델까지 넉넉하다.
2. SSH 키는 "Generate a key pair"로 만들어 개인 키를 내려받는다. **개인 키는 팀원끼리만 직접 전달하고, 저장소·Slack에는 올리지 않는다.**
3. 리전 자리가 없다고 나오면("Out of capacity") 시간을 두고 다시 시도하거나 다른 가용 도메인(AD)을 고른다.
4. 만든 뒤 VCN의 **Security List 인바운드 규칙에 22번만 남아 있는지** 확인한다. 8000 등 다른 포트는 열지 않는다.

### 2-2. 접속 (노트북 → VM)

```powershell
ssh -i C:\Users\<나>\.ssh\oracle_rag.key ubuntu@<VM 공인 IP>
```

이후는 VM 안(bash)에서 실행한다.

```bash
sudo apt update && sudo apt install -y git
```

### 2-3. 저장소 받기 (비공개 저장소 → 읽기 전용 Deploy key)

저장소가 비공개라 VM에 인증 수단이 필요하다. 개인 토큰(PAT)이나 개인 비밀번호는 VM에 넣지 않는다. **읽기 전용 Deploy key**를 쓴다.

```bash
ssh-keygen -t ed25519 -f ~/.ssh/rag_deploy -N ""   # VM 전용 키
cat ~/.ssh/rag_deploy.pub                           # 이 공개 키를 GitHub에 등록
```

1. GitHub 저장소 **Settings → Deploy keys → Add deploy key**에 위 공개 키를 붙인다. **"Allow write access"는 체크하지 않는다.**
2. VM이 이 키를 쓰도록 설정하고 저장소를 받는다.

```bash
cat >> ~/.ssh/config <<'EOF'
Host github.com
  IdentityFile ~/.ssh/rag_deploy
  IdentitiesOnly yes
EOF
git clone git@github.com:hiju200208-png/rag_project.git ~/rag_project
cd ~/rag_project
```

### 2-4. 설치 스크립트 (`deploy/setup_vm.sh`)

시간대(KST), uv, ngrok 설치, `uv sync --frozen --all-groups`, `.env` 권한 600, systemd 서비스 설치를 한 번에 한다. 여러 번 실행해도 된다.
`deploy/`는 이 PR이 main에 머지된 뒤에 생긴다. 머지 전에는 `git checkout ops/server-setup` 상태에서 `setup_vm.sh`만 먼저 돌릴 수 있다. `deploy.sh`는 main을 배포하므로 머지 후에 쓴다.

```bash
bash deploy/setup_vm.sh https://<우리 고정 주소>.ngrok-free.app
```

비밀값은 스크립트가 넣지 않는다. 끝에 `[할 일]`이 나오면 직접 넣고 스크립트를 한 번 더 돌린다.

```bash
nano .env                              # OPENAI_API_KEY=... (커밋 금지, 권한 600)
ngrok config add-authtoken <토큰>       # ngrok 대시보드에서. 저장소·Slack·Q&A에 올리지 않는다
```

- `uv sync`에서 ARM용 패키지가 없어 실패하면 오류 줄을 팀에 공유한다. kiwipiepy, chromadb, torch 등이 대상이다.

### 2-5. 상시 실행 (systemd)

`setup_vm.sh`가 `deploy/*.service.template`의 사용자·경로·고정 주소를 채워 `/etc/systemd/system/`에 설치한다.
서비스 파일을 VM에서 직접 고치지 말고, 템플릿을 고쳐 커밋한 뒤 `setup_vm.sh`를 다시 실행한다.

| 서비스 | 하는 일 | 부팅 자동 시작 |
|---|---|---|
| `rag-agent` | `uv run --frozen uvicorn src.api:app --host 127.0.0.1 --port 8000` | `setup_vm.sh`가 등록 |
| `rag-ngrok` | `ngrok http 127.0.0.1:8000 --url=<고정 주소>` | **전환할 때 `deploy.sh`가 등록** |

- `rag-ngrok`의 자동 시작을 처음부터 켜지 않는 이유: 노트북이 같은 고정 주소로 서비스하는 동안 VM이 재부팅되면 VM이 주소를 가져가 노트북 연결이 끊긴다.
- uvicorn을 `127.0.0.1`에만 묶어서, ngrok을 거치지 않고는 밖에서 접근할 수 없게 한다.
- `.env`를 `EnvironmentFile`로 읽어서 `OPENAI_API_KEY`가 프로세스 환경변수로만 들어간다.
- 로그를 볼 때는 `journalctl -u rag-agent -f`, `journalctl -u rag-ngrok -f`. **로그에 키나 요청 헤더가 찍히지 않는지** 한 번 확인한다. 공지상 키는 로그에도 넣으면 안 된다.

### 2-6. 노트북 → VM 전환 (한 번만)

노트북이 고정 주소로 서비스하는 동안에도 VM을 미리 준비할 수 있다. 주소를 넘기는 순간만 짧게 끊긴다.

1. **미리 준비 (노트북 서비스 유지):** VM에서 `bash deploy/deploy.sh --no-ngrok`. ngrok은 건드리지 않고 VM 안의 `/health`까지만 확인한다.
2. **전환 시점:** 그날 마지막 제출 결과가 FINALIZED된 뒤, 다음 제출 전. 평가 중에는 전환하지 않는다.
3. 노트북에서 ngrok 창을 끈다 (`Ctrl+C`). 노트북 uvicorn도 끈다.
4. VM에서 `bash deploy/deploy.sh`. `rag-ngrok`이 켜지고 부팅 자동 시작도 등록된다.
5. 노트북(KANT_16F)에서 `check_endpoint`를 PASS시키고 포털 **[사전 테스트]**를 다시 돌린다. 주소는 같으므로 Endpoint는 바꾸지 않는다.
6. VM에서 `sudo reboot` → 1~2분 뒤 다시 `check_endpoint`. 두 서비스가 저절로 켜지는지 확인한다.
7. 이후 노트북에서는 같은 고정 주소로 ngrok을 띄우지 않는다 (3절 예비 상황 제외).

## 3. 배포하고 제출할 때마다

**순서: 노트북에서 main 머지 → VM에서 `deploy.sh` → 노트북에서 검증 → 제출.**
`deploy.sh`가 서버 중지 → `git pull --ff-only` → `uv sync --frozen --all-groups` → `prepare_server --download` → 서버 시작 → 로컬 `/health` → ngrok 시작을 차례로 한다.
`prepare_server`가 실패하면 서버를 켜지 않고 멈춘다. 서버가 켜진 채로 `build_index`를 돌리지 않기 위해서다(색인을 다시 쓰는 중에 요청이 들어오면 실패).

```bash
# VM (ssh 접속 후)
cd ~/rag_project && bash deploy/deploy.sh
```

> **`default-groups`에서 `local`을 뺀 PR 머지 후 첫 배포만:** `git pull --ff-only origin main`을 먼저 하고 `bash deploy/deploy.sh`를 실행한다.
> 이미 실행 중인 이전 `deploy.sh`가 새 `pyproject.toml`에 그냥 `uv sync --frozen`을 돌리면 local 패키지(chromadb·pymupdf 등)가 지워져 `prepare_server`가 실패하고 서버가 켜지지 않는다.

```powershell
# 노트북 (속도까지 보려면 KANT_16F에서)
uv run python -m src.ops.check_endpoint https://<우리 고정 주소>.ngrok-free.app
```

1. `prepare_server` 요약에 `[실패]`가 없어야 한다.
   - 기본이 **제출 준비 판정**이라 다음이 모두 `[실패]`다: 색인 입구 없음, `build_index --check` 실패, `index/.build.lock` 남음, HEAD ≠ origin/main, origin/main 조회 실패. 개발 중에는 `--dev`를 붙이면 경고만 나온다.
   - Git 줄의 커밋이 포털 [공식 제출] 화면의 "main 최신 Commit"과 같아야 한다.
2. `check_endpoint`가 PASS면 포털 **[사전 테스트]를 실행해 모든 항목이 PASS인지** 확인한다. 주소가 그대로면 Endpoint를 다시 저장할 필요는 없다. Endpoint나 인증 설정을 바꿨다면 사전 테스트가 **STALE(다시 실행 필요)**이 되니 반드시 다시 돌린다.
3. 포털 [공식 제출]에서 제출한다. 11/23~29는 하루 2회(09:00~22:00), 11/30은 1회(09:00~12:00)다. 22:00 직전 제출은 결과가 늦으니 여유 있게 낸다.
4. 결과가 FINALIZED될 때까지(최대 1시간) **VM에서 아무것도 하지 않는다.** `git pull`, 서비스 재시작, VM 재부팅, `prepare_server` 모두 금지다.

**평가가 끝날 때까지 VM의 코드와 색인을 바꾸지 않는다** (제출 커밋 == 실행 중인 코드).
다음 버전은 노트북에서 만든다. VM에는 다음 제출 직전에만 배포한다.

### 예비: VM이 안 될 때 노트북으로 서버 띄우기

VM 장애로 그날 제출을 놓칠 것 같을 때만 쓴다. **같은 고정 주소를 쓰므로 VM의 ngrok부터 끈다.**

```bash
sudo systemctl disable --now rag-ngrok   # VM (접속할 수 있으면). disable까지 해야 VM 재부팅 때 주소를 다시 가져가지 않는다
```

```powershell
# 노트북: 절전 "안 함", 덮개 닫아도 "아무것도 안 함"으로 바꾼 뒤
uv run python -m src.ops.prepare_server --download
uv run uvicorn src.api:app --host 127.0.0.1 --port 8000                  # 창 1 (끄지 않기)
ngrok http 8000 --url=https://<우리 고정 주소>.ngrok-free.app             # 창 2 (끄지 않기)
uv run python -m src.ops.check_endpoint https://<우리 고정 주소>.ngrok-free.app   # 창 3
```

- 평가 중에는 노트북을 옮기거나 덮거나 와이파이를 바꾸지 않는다. 끊기면 그 문항부터 실패하고, 제출 횟수는 돌려받지 못한다.
- VM이 복구되면 노트북 ngrok을 끄고 VM에서 `bash deploy/deploy.sh`로 되돌린다 (ngrok 자동 시작도 다시 등록된다).

## 4. 문제가 생기면

서버는 `/agent/invoke` 요청마다 `logs/agent.jsonl`에 한 줄씩 남긴다(Git 제외). 시각·HTTP 상태·내부 상태·실패 단계와 이유·근거 검증 실패로 보류했는지·지연·토큰·인용 문서와 쪽을 기록하고, **질문과 답변 원문은 남기지 않는다**(질문은 sha256 앞 16자만).

```powershell
uv run python -m src.ops.request_log --since 2026-11-24T09:00   # 그 시각 이후 요청 요약
```

| 증상 | 확인 |
|---|---|
| `prepare_server`: PDF 해시 불일치 | 덮어쓰지 않고 멈춘다. `--redownload`로 기존 파일을 `*.mismatch.pdf`로 백업한 뒤 다시 받는다. 다시 받은 것도 다르면(`*.part`로 남음) 공식 PDF가 바뀐 것일 수 있으니 팀에 공유 |
| `prepare_server`: PDF 받기 `HTTP 403` | Brother 사이트 접근 제한. 남은 문서도 요청하지 않고 멈춘다. **우회하지 말고 수 분 기다린 뒤** 다시 실행 (요청 간격 8초·재시도 최대 2회는 자동으로 지킴) |
| `prepare_server`: `index/.build.lock` 남음 | 다른 `build_index`가 돌고 있지 않은지 확인 → 이전 실패 원인 확인 → 잠금 파일 삭제 → 다시 실행 |
| 사전 테스트가 STALE | Endpoint나 인증 설정을 바꿔 저장했음 → [사전 테스트] 다시 실행 |
| `check_endpoint`: 연결 실패·502 | `systemctl status rag-agent rag-ngrok`. ngrok 주소가 포털 등록 주소와 같은지, 노트북에서 같은 주소로 ngrok이 떠 있지 않은지 |
| ngrok: "already online" / 주소 사용 중 | 같은 고정 주소가 다른 곳(노트북 등)에서 떠 있음 → 그쪽을 끈다 |
| `/health`는 되는데 `/agent/invoke`가 500 | `journalctl -u rag-agent -n 100`. `.env`의 키, 색인(`index/`) 생성 여부 |
| 서비스가 계속 재시작됨 | `journalctl -u rag-agent -n 100`으로 첫 오류 확인. `uv`·`ngrok` 경로가 서비스 파일과 같은지 |
| `uv sync` 실패 (ARM) | 실패한 패키지 이름과 오류 줄을 팀에 공유. 그동안 제출은 3절 예비(노트북)로 |
| 60초에 가까움 | KANT_16F 노트북에서 잰 값 기준으로 검색 후보 수·LLM 호출 횟수를 줄인다 |
| `usage.model` FAIL | 생성 모델이 `gpt-6-luna`가 아님 (`src/common/config.py`) |
| 포털 사전 테스트만 실패 | 다른 네트워크의 PC에서 `check_endpoint`를 돌려 본다. 포털 화면의 오류 문장을 Q&A에 올린다 (키·토큰 제외) |

## 5. 운영진 승인 조건과 대회 후 삭제

출처는 운영진 Q&A 답변(11/23)이다. 외부 클라우드 VM과 VM 안의 청크·벡터 색인 저장을 **대회 기간에 한해** 허용한다. 클라우드를 썼다고 감점하지 않는다.

지켜야 할 것

- API 규격 v2 준수, Runner 접근 가능, 사전 테스트 PASS, 평가 기간 중 정상 운영. Endpoint나 인증을 바꾸면 사전 테스트를 다시 돌린다.
- **HTTPS**로 외부 통신 구간을 보호한다. ngrok 주소를 쓰면 지켜진다.
- 데이터는 Brother 공식 URL에서 직접 받은 자료만 쓴다(`prepare_server --download`). VM과 저장소에는 팀원만 접근한다.
- 청크·색인 파일을 외부에서 내려받을 수 없게 한다. 정적 파일 서빙을 켜지 않고, 8000 등 포트를 열지 않는다.
- PDF 원본과 가공 데이터는 공개 저장소에 올리거나 재배포하지 않는다. 우리 저장소는 비공개이고, `data/raw`·`data/processed`·`index`는 `.gitignore` 대상이다.
- 비밀값(`OPENAI_API_KEY`, ngrok 토큰, SSH·Deploy 키)은 서버 환경변수와 파일에만 둔다. 응답, `usage`, 로그, Git, README, Slack, Q&A, 스크린샷에 넣지 않는다.

**대회 종료 후(11/30 Final 결과 확정 뒤) 삭제 체크리스트**

- [ ] 오라클 콘솔에서 인스턴스를 **Terminate**한다. 이때 **"Permanently delete the attached boot volume"을 체크**한다.
- [ ] Storage → **Block Volumes / Boot Volumes**에 남은 볼륨이 없는지 확인한다.
- [ ] **Boot volume backups / Block volume backups / Custom images**(스냅샷)를 만들었다면 삭제한다.
- [ ] **Object Storage** 버킷에 올린 파일이 있으면 삭제한다.
- [ ] GitHub 저장소 **Deploy keys**에서 VM 키를 삭제한다.
- [ ] 필요하면 ngrok authtoken을 재발급해 기존 토큰을 무효화한다.
