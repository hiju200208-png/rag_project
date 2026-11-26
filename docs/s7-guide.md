# S7 팀 검증 화면 가이드

> YG920 · Brother RAG · 2026-11-24 기준 · 작성 고나경
> **2026-11-26 개편: 6개 메뉴(오늘의 작업 · 문항 관리 · 평가 실행 · 결과 분석 · 공식 성적 · 업무 연결). 운영 절차는 [S7_OPERATIONS.md](S7_OPERATIONS.md), 아래 탭 설명은 개편 전 기준이며 기능은 각 메뉴로 옮겨졌습니다.**
> S7은 **제출 전 점검 · 문항 생성 · 사전 테스트 리허설 · 결과 분석 · 공식 성적 기록**을 한 화면에서 하는 팀 내부 도구입니다.
> 일반 사용자 화면(상담 S1~S6)과 같은 앱이지만 메뉴에는 없고 `/s7` 주소로만 열립니다.

**목차**

1. [5분 요약](#1-5분-요약)
2. [처음 설치 (각자 PC에서 한 번)](#2-처음-설치-각자-pc에서-한-번)
3. [매번 켜는 방법](#3-매번-켜는-방법)
4. [하루 사용 순서](#4-하루-사용-순서)
5. [탭별 사용법](#5-탭별-사용법)
6. [문항 직접 올리기 (JSON)](#6-문항-직접-올리기-json)
7. [매일 갱신하는 파일 (공지 · 공식 결과)](#7-매일-갱신하는-파일-공지--공식-결과)
8. [git에 올릴 것 / 올리면 안 되는 것](#8-git에-올릴-것--올리면-안-되는-것)
9. [막힐 때](#9-막힐-때)
10. [용어](#10-용어)

---

## 1. 5분 요약

| 하고 싶은 것 | 어디서 |
|---|---|
| 오늘 해야 할 일·마감·확보 성적 보기 | **오늘** 탭 |
| 제출 전에 사전 테스트처럼 돌려 보기 | **제출 리허설** 탭 → 문항 세트 고르기 → *리허설 시작* |
| 새 평가 문항 100개 만들기 | **문항 생성** 탭 → 세트 이름 → *새로 100문항 만들기* |
| 내가 만든 문항 파일로 테스트 | **제출 리허설** → *팀원 문항 파일 올리기 (JSON)* |
| 왜 틀렸는지, 누가 볼지 | **결과·오류 분석** 탭 → *100점 기준 점검* · 문항별 판정 |
| 공식 점수·대표 점수·확보 성적 | **공식 결과** 탭 |

- 화면의 점수는 **자체 추정치**입니다. 공식 점수는 공식 결과 탭에 기록한 값만 믿습니다.
- *리허설 시작* · *문항 만들기* · *응답 계약 검사* 버튼은 **LLM 토큰을 씁니다.** 둘러보기만 할 때는 누르지 않아도 됩니다.

---

## 2. 처음 설치 (각자 PC에서 한 번)

### 2-1. 준비물

| 항목 | 내용 |
|---|---|
| Git | 저장소 받기 |
| uv | 파이썬 환경 관리 (`pip install uv` 또는 공식 설치 스크립트) |
| Python 3.13 | `uv sync --all-groups --python 3.13`이 알아서 받아 줍니다 |
| OpenAI API 키 | 생성(gpt-6-luna)·임베딩(text-embedding-3-small)에 사용 |
| 공식 PDF 4종 | 운영진은 파일을 나눠 주지 않습니다. 각자 공식 URL에서 받습니다 |

### 2-2. 저장소 받기 · 환경 만들기

```powershell
git clone https://github.com/hiju200208-png/rag_project.git
cd rag_project
git switch ui/s1-s7-local        # S7이 main에 병합되기 전까지
uv sync --all-groups --python 3.13
```

### 2-3. `.env` — 각자 PC에만, 절대 커밋하지 않기

```powershell
Copy-Item .env.example .env
notepad .env
```

`.env` 안에 **본인 키 한 줄**만 넣습니다.

```
OPENAI_API_KEY=sk-...
```

- `.env`는 `.gitignore`에 들어 있어 `git add .`을 해도 올라가지 않습니다. 저장소에는 빈 템플릿 `.env.example`만 있습니다.
- 키는 **PC마다 각자** 넣습니다. Slack·GitHub·PR 본문·스크린샷에 키를 붙이지 마세요.
- 팀 공용 키를 쓰는지, 개인 키를 쓰는지는 팀 규칙을 따릅니다. 어느 쪽이든 넣는 곳은 각자의 `.env`입니다.
- 커밋 전 확인: `git status`에 `.env`가 보이면 **멈추고** 물어보세요 (정상이라면 보이지 않습니다).

### 2-4. 공식 PDF 넣기

| document_id | 저장 위치 (이름 그대로) | 공식 URL |
|---|---|---|
| MAN-INKJET-CVT830 | `data/raw/inkjet_common_ko.pdf` | https://support.brother.com/g/s/id/htmldoc/mfc/cv_dcpt830dw/kor/PDF/PDF.pdf |
| MAN-LASER-CVL2508 | `data/raw/laser_mono_common_ko.pdf` | https://support.brother.com/g/s/id/htmldoc/mfc/cv_dcpl2508dw/kor/PDF/PDF.pdf |
| QSG-INKJET-CVT830 | `data/raw/QSG-INKJET-CVT830.pdf` | https://download.brother.com/welcome/doc101574/cv_dcpt830dw_kor_qsg_a.pdf |
| QSG-LASER-CVL2480 | `data/raw/QSG-LASER-CVL2480.pdf` | https://download.brother.com/welcome/doc101432/cv_hll2480dw_kor_qsg.pdf |

```powershell
uv run python -m src.data.verify_sources     # [일치]가 문서 수만큼
Get-FileHash data\raw\QSG-INKJET-CVT830.pdf -Algorithm SHA256   # 9c48b9b7…91c10
Get-FileHash data\raw\QSG-LASER-CVL2480.pdf -Algorithm SHA256   # 46ae3f93…ee43b
```

> PDF·PDF로 만든 청크·임베딩은 **git에 올리지 않습니다** (운영진 공지). `data/raw/`, `data/processed/`, `index/`는 이미 `.gitignore`에 있습니다.

### 2-5. 청크 · 색인 만들기

```powershell
uv run python -m src.data.parse_pdf            # PDF → 쪽 텍스트 (API 호출 없음)
uv run python -m src.data.chunk                # → data/processed/chunks.jsonl (API 호출 없음)
uv run python -m src.data.build_index          # → index/ (임베딩 API 호출, 처음 한 번만 비용)
uv run python -m src.data.build_index --check  # [OK] 청크 수 · fingerprint
```

`--check`의 청크 수·fingerprint가 팀원과 같으면 같은 색인입니다 (2026-11-24 기준 1,829청크 · `07cce650c928`).

---

## 3. 매번 켜는 방법

터미널 두 개를 저장소 폴더에서 엽니다.

**터미널 1 — 로컬 API** (평가·상담 모두 이 서버를 부릅니다)

```powershell
uv run uvicorn src.api:app --host 127.0.0.1 --port 8000
```

**터미널 2 — 화면**

```powershell
uv run streamlit run src/ui/app_local.py
```

| 화면 | 주소 |
|---|---|
| S7 팀 검증 | http://localhost:8501/s7 |
| 상담 화면 (S1~S6) | http://localhost:8501/ |

> **git pull을 받았으면 두 터미널 모두 Ctrl+C로 끄고 다시 켜세요.** API는 켜진 시점의 코드로 답하고, 화면은 바뀐 모듈을 바로 다시 읽지 않을 때가 있습니다. 날짜별 검증의 `/health · 서버 커밋`이 WARN이면 API를 다시 켜라는 뜻입니다.

---

## 4. 하루 사용 순서

| 순서 | 탭 | 할 일 |
|---|---|---|
| 1 | 날짜별 검증 | 문서 4종 · SHA · 응답 계약 · cache_hit 확인 |
| 2 | 문항 생성 | 오늘 공지 PDF 기준으로 문항 세트를 만들거나 고르기 |
| 3 | 제출 리허설 | **랜덤 30 (공식 유형 비율)** 로 사전 테스트 → 전 문항 → GO/NO-GO |
| 4 | 결과·오류 분석 | 100점 기준표의 ❌ 항목과 걸린 문항을 보고 담당자에게 넘기기 |
| 5 | 공식 결과 | 제출 후 순위표를 받으면 기록 |

**오늘** 탭이 이 순서를 보여 주고, 오늘 기록이 있으면 *완료*, 없으면 *할 일*로 표시합니다.

---

## 5. 탭별 사용법

### 화면 위쪽 (모든 탭 공통)

| 항목 | 설명 |
|---|---|
| 검증 날짜 | 오늘이 자동 선택됩니다. 날짜마다 **검사 규칙 자체**(필수 문서·usage 항목)가 다릅니다. 공지가 아직 없는 날짜는 `(공지 전)`이 붙고 PASS가 나오지 않습니다 |
| 기준 담당자 | 나경 · 희주 · 지나 · 강. 업무 연결과 "내 관련 문항만" 필터에 씁니다 |
| 로컬 API | 기본 `http://127.0.0.1:8000`. 바꾼 뒤 오른쪽 위 **← 상담 화면**으로 가면 상담 화면도 같은 주소를 씁니다 (주소창에 직접 치면 새 세션이라 기본값으로 돌아갑니다) |
| 공식 조건 박스 | 그 날짜의 데이터셋 · 문서 수 · usage 규칙 · 제출 규칙 · **규칙 출처 파일** |

### 오늘

- 오늘 평가 단계 (예: Day-2 SCALE), 제출 마감까지 남은 시간, 확보한 최종 성적, 오늘 리허설 판정
- 하루 순서와 상태 (완료 / 할 일 / 확인)
- 마지막 리허설 점수와 **100점 기준 점검**
- 난이도 참고: 운영진 검증팀(RPM Pacemaker) 오늘 점수

### 날짜별 검증

| 버튼 | 내용 | 토큰 |
|---|---|---|
| PDF 원본 해시 검사 | 내 PC의 PDF가 공지 SHA-256과 같은지 | 안 씀 |
| 응답 계약 검사 | 실제 `/agent/invoke`를 질문 1개로 불러 강 님 평가기(`contract.validate`)로 판정 | 1회 |

판정: **PASS** 모두 통과 · **PASS (경고 있음)** · **FAIL** 하나라도 실패 · **확인 필요** 미실행 검사가 있거나 공지 전 날짜.

### 문항 생성

공식 PDF 4종의 **쪽 원문**으로 평가 문항을 만들고, 정답 값이 그 쪽 원문에 글자 그대로 있는지 확인합니다 (없으면 버림).

| 구성 | 기본 사양·기능 | 초기 설치·연결 | 문제 해결·유지보수 | 모델 간 비교 | 복합·다중 항목 | 각주·예외·조건 | 정보 부족·범위 밖 |
|---|---|---|---|---|---|---|---|
| **100점 목표 (기본)** | 20 | 15 | 15 | 15 | 15 | 10 | 10 |
| 간단 구성 | 25 | 13 | 12 | 20 | 10 | 10 | 10 |
| Day-1 공식 비율 | 38 | 17 | – | 17 | 15 | – | 13 |

1. **문항 구성** 고르기 (위 표)
2. **세트 이름** 쓰기 (예: `day2-qsg-1차`). 비우면 만든 시각이 이름이 됩니다.
3. **만들 문항 수** (기본 100) → *새로 100문항 만들기* (약 1~2분, 토큰 약 15만)
4. **검수**: 표에서 *확인할 점*이 있는 문항만 먼저 봅니다. 쓰지 않을 문항은 *사용* 체크를 풀고 *검수 저장*.

| 확인할 점 | 뜻 |
|---|---|
| '값'이 ○○ 청크에서 확인 안 됨 | 그 쪽에는 값이 있지만 그 모델용 부분인지 불확실 (표에 여러 모델이 섞인 쪽) |
| 두 모델 값이 같음 | 비교 문항인데 변별력이 낮음 |
| 정답 값이 긴 문장 | 다르게 말하면 오답 처리될 수 있음 |

- 만든 문항은 **개발용 60 / 검증용 20 / 최종 독립 20**으로 나뉩니다 (유형마다 같은 비율).
- **최종 독립 20**은 검색 규칙·프롬프트를 고칠 때 보지 않습니다. 제출 직전 마지막 확인에만 씁니다. 외워서 맞추면 Hidden 평가에 도움이 되지 않습니다.
- 문항은 PDF에서 나온 파생 데이터라 **이 PC에만** 저장됩니다 (`results/scratch/sets/`). 팀원은 각자 만듭니다.

### 제출 리허설

포털 **사전 테스트**와 공식 **채점 방식**을 내 PC에서 그대로 흉내 냅니다. 판정은 팀 도구를 고치지 않고 실행만 합니다.

1. **문항 세트**: 공개 DEV10 · 자체 사양29 · 생성 세트 · 올린 파일 · 전체 합치기
2. **구분**: 전체 / 개발용 / 검증용 / 최종 독립 (생성 세트일 때)
3. **문항 수**: 전체 / **랜덤 30 (공식 유형 비율)** — Day-1 공식 30문항 유형 + Day-2 가이드. 같은 날짜·번호면 같은 30문항이라 고치기 전후를 같은 시험으로 비교합니다. *다른 30문항 뽑기*로 바꿀 수 있습니다.
4. *리허설 시작* →
   - ① 노희주 `check_endpoint` — 사전 테스트 규칙 (주소 · /health · 응답 계약 · usage)
   - ② 윤강 `go_no_go` — 제출 커밋 · 서버 커밋 · 전 문항을 Runner와 같은 조건으로 (문항당 60초, 5xx·연결 실패만 1회 재시도, 64KB · Redirect 금지)

결과 화면

| 항목 | 읽는 법 |
|---|---|
| ① 사전 테스트 PASS/FAIL | 포털 Preflight와 같은 규칙 |
| ② 제출 판단 GO/NO-GO | 실패가 **커밋 검사에만** 있으면 노란 안내가 뜹니다 — 작업 브랜치에서 리허설하면 정상. 실제 제출 전에는 main을 받아 API를 재시작하고 다시 |
| 점수 한 줄 | 공식 순위표와 같은 열 순서 + **이전 최고점 대비 Δ** |
| 100점 기준 점검 | 아래 표 |
| 경고·실패 목록 | 어느 단계에서 났는지 |

> 여기서 PASS·GO여도 **포털 사전 테스트가 최종**입니다. 결과 확정까지 서버·ngrok·PC를 켜 둡니다.

### 결과·오류 분석

- 모든 실행을 **지금 평가기**(강 님 `src/evaluation`)와 **지금 정답 라벨**로 다시 채점해 보여 줍니다. 평가기나 라벨이 바뀌면 pull만 받아도 예전 실행까지 새 기준으로 비교됩니다. *당시 Composite* 열이 실행할 때 점수입니다.
- 실행 이름은 `11/24 12:15 · 자체29 · 제출 리허설 · 코드 26fc7c0 · 서버 17eafa8`처럼 보입니다 (언제 · 어떤 문항 · 목적 · 코드 · 답한 서버).

**100점 기준 점검** — 미달 항목 옆에 **걸린 문항**이 나옵니다. Composite 100점 = Answer·Evidence 모두 100%이고, 나머지는 실패 원인을 없애기 위한 내부 기준입니다.

| 기준 | 목표 |
|---|---|
| Answer Accuracy · Evidence Accuracy | 100% |
| 필수 근거 전체 충족률 (근거 만점 문항 비율) | 100% |
| 청크 Hit@5 | 100% |
| 모델별 정답 완성률 (비교·복합 문항 만점 비율) | 100% |
| Abstention Accuracy (공식 방식: 오류는 '보류 아님') | 100% |
| False Answer Rate | 0% |
| HTTP 오류율 · 타임아웃 | 0% · 0건 |
| API 계약 통과율 | 100% |

- 문항별 판정은 세 단계: **확인됨 / 원인 후보 / 판정 불가**. 원인이 확정되기 전에는 담당자를 단정하지 않고 *우선 확인*과 *연관*으로 나눕니다.
- *문항 상세*를 펼치면 질문 · 답변 · 근거 · 점수와 같은 요청의 **서버 기록**(실패 단계, 근거 검증 실패 여부, 지연)이 같이 보입니다.
- *자동 보고서 내려받기 (.md)* 로 공유합니다.

### 공식 결과

- 확보한 최종 성적 · 달성 가능한 최고 · 남은 배점 (일별 대표 × 0.08 + Final × 0.24 + 발표 20점)
- 우리 팀 공식 제출 기록. 날마다 **대표 점수**(FINALIZED 중 최고, 같으면 먼저 제출)에 ★ 반영 표시
- 난이도 참고: 운영진 검증팀 점수
- 공식 화면 캡처
- 공식 결과 ↔ 자체 실행 나란히 보기 (같은 커밋이 있으면 자동 선택). 공식은 Hidden, 자체는 우리 문항이라 같은 시험이 아닙니다.

### 평가 실행 (고급) · 서버 요청 로그 · 업무 연결

| 탭 | 용도 |
|---|---|
| 평가 실행 (고급) | 리허설 없이 평가기만 돌리기, **같은 문항으로 재시험** (예전 실행과 같은 문항) |
| 서버 요청 로그 | 이 PC의 `logs/agent.jsonl` 요약 (HTTP · 상태 · 실패 단계). 운영 서버 로그는 희주 님 PC |
| 업무 연결 | 담당자별 작업과 선행·공동·후속 연결. 체크 상태는 이 PC에만 저장 |

---

## 6. 문항 직접 올리기 (JSON)

AI로 만든 문항이나 직접 쓴 문항을 S7에 올려 바로 테스트할 수 있습니다.
**제출 리허설** 또는 **평가 실행** 탭 → *팀원 문항 파일 올리기 (JSON)* → 파일 선택 → 검사 통과 → *이 파일 저장하고 목록에 추가*.

### 형식

```json
[
  {
    "query_id": "GEN-NK-001",
    "type": "spec",
    "question": "MFC-L2805DW의 피크 소비 전력은 얼마입니까?",
    "answerable": true,
    "key_facts": [["920 W", "920W", "920와트"]],
    "gold_evidence": [{"document_id": "MAN-LASER-CVL2508", "pdf_page": 622}]
  },
  {
    "query_id": "GEN-NK-002",
    "type": "insufficient_info",
    "question": "DCP-T535DW의 팩스 기능은 어떻게 설정합니까?",
    "answerable": false
  }
]
```

| 키 | 필수 | 설명 |
|---|---|---|
| `query_id` | O | 파일 안에서 겹치지 않게. `GEN-<이니셜>-001`처럼 (DEV-·SPEC-와 겹치지 않게) |
| `question` | O | 질문 (모델명을 그대로 넣기) |
| `answerable` | 권장 | 답할 수 있으면 `true`, 설명서에 없거나 지원 10종 밖이면 `false` (답하지 않아야 정답) |
| `type` | 권장 | `spec` · `procedure` · `troubleshooting` · `model_distinction` · `compound` · `condition` · `insufficient_info` — 랜덤 30 유형 비율에 씁니다 |
| `key_facts` | 정답형 | 답에 꼭 들어가야 할 값. 항목 하나 = `["표기1", "표기2"]` (이 중 하나만 있으면 정답). 항목이 2개면 둘 다 있어야 만점 |
| `gold_evidence` | 정답형 | 정답 근거 `{document_id, pdf_page}` 목록 (하나만 맞아도 근거 인정). `pdf_page`는 **PDF 쪽 번호(1부터, 정수)** — 인쇄된 쪽 번호가 아닙니다 |
| `gold_chunk_ids` | 선택 | 청크 단위 Hit@5를 볼 때 (`MAN-LASER-CVL2508#p622#06`) |

`document_id`는 `MAN-INKJET-CVT830` · `MAN-LASER-CVL2508` · `QSG-INKJET-CVT830` · `QSG-LASER-CVL2480` 넷 중 하나입니다.

### 올릴 때 나오는 메시지

| 메시지 | 조치 |
|---|---|
| (오류) query_id · question 필수 / query_id 중복 | 고쳐서 다시 올리기 — 오류가 있으면 저장 버튼이 나오지 않습니다 |
| (오류) 공지에 없는 문서 | `document_id` 철자 확인 |
| (오류) gold_evidence는 [{document_id, pdf_page(정수)}] | `"pdf_page": "622"`처럼 문자열이면 숫자로 |
| (경고) gold_evidence 없음 | 근거·Hit@5를 채점하지 못함 (실행은 됨) |
| (경고) key_facts 없음 | 답변을 자동 채점하지 못함 (미채점) |

### 정답 값 쓰는 요령 (채점은 "글자 포함" 방식)

- 공백은 무시합니다. `920 W` = `920W`.
- 답에서 흔히 바꿔 쓰는 표기를 같이 넣습니다: `1200 × 1800` / `1200 x 1800`, `148 - 355.6mm` / `148~355.6mm` / `148–355.6mm`, `200 위치` / `200개 위치`.
- 숫자만(`148`) 쓰지 마세요. 아무 답에나 맞습니다. 단위까지 씁니다.
- 긴 문장 대신 핵심 값·메뉴 이름·버튼 이름을 씁니다 (`[네트워크] > [WLAN(Wi-Fi)] > [네트워크 찾기]`).

### 각자 AI로 문항을 만들 때 쓸 지시문 (예)

```
아래 PDF 쪽 원문만 보고, Brother 프린터 사용자 질문 10개를 JSON 배열로 만들어 줘.
- 형식: query_id, type, question, answerable, key_facts, gold_evidence (위 가이드 형식 그대로)
- 질문에는 모델명(지원 10종 중 하나)을 그대로 넣기
- key_facts 첫 표기는 원문에 글자 그대로 있는 짧은 값 (숫자+단위, 메뉴 이름)
- gold_evidence의 pdf_page는 PDF 쪽 번호
- 원문에 없는 내용은 만들지 말 것
```

> 어제 공식 Hidden 문항 원문을 그대로 넣거나 그 문항에 맞춰 고치지 마세요. 유형 단위로만 반영합니다.

---

## 7. 매일 갱신하는 파일 (공지 · 공식 결과)

코드를 고치지 않고 **파일만** 바꾸면 S7에 반영됩니다 (새로고침).

| 무엇이 바뀌면 | 파일 | 하는 일 |
|---|---|---|
| 운영진 공지 (전날 18시 전후) | `data/notices/YYYY-MM-DD.json` | 직전 날짜 파일을 복사해 바뀐 값만 수정 (`dataset`, `documents`의 SHA·쪽수, `usage_fields`, `submission`) — [data/notices/README.md](../data/notices/README.md) |
| 공식 순위표 | `data/official/results.json` | 우리 팀 행 한 줄 추가 (`status`, `composite`, 항목별 %, `rank`), 캡처는 `data/official/captures/` — [data/official/README.md](../data/official/README.md) |
| 채점 규칙 공지 | `data/official/scoring.json` | Composite 가중치, 일별·Final·발표 배점, 날짜별 단계 이름 |
| 문항 유형 비율 · 100점 기준 | `data/official/question_mix.json` | 생성 구성(presets), 랜덤 30 비율, 품질 기준 |
| 강 님 평가기 업데이트 | `src/evaluation/` | `git pull` 후 화면 재시작 → 결과 탭이 새 평가기로 다시 채점 (아래 "강 님 평가기 업데이트가 반영되는 방식") |

공지 파일이 없는 날짜는 직전 공지 규칙을 **임시로** 쓰고 PASS를 주지 않습니다. 공지 파일이 깨져 있으면 경고를 띄웁니다.

### 강 님 평가기 업데이트가 반영되는 방식

S7은 채점기를 따로 만들지 않고 강 님 코드(`src/evaluation`)를 그대로 씁니다. 강 님이 평가기를 올리면 S7 코드를 고치지 않아도 반영됩니다.

| S7 기능 | 쓰는 강 님 코드 | 반영 시점 |
|---|---|---|
| 결과·오류 분석 (모든 실행 다시 채점) | `metrics.score_item` · `metrics.summarize` | `git pull` 후 **화면(터미널 2) 재시작** |
| 날짜별 검증 — 응답 계약 검사 | `contract.validate` | `git pull` 후 화면 재시작 |
| 제출 리허설 · 평가 실행 | `python -m src.evaluation.go_no_go` · `src.evaluation.run` (매번 새로 실행) | `git pull`만 하면 바로 |

결과·오류 분석 탭 맨 위의 **"지금 평가기 (src/evaluation · 커밋 · 날짜)"** 로 강 님 버전이 들어왔는지 확인합니다.

#### 주의 1 — S7이 main에 병합되기 전에는 브랜치에 main을 합쳐야 합니다

강 님은 main에 올리고, S7은 PR #28이 병합되기 전까지 `ui/s1-s7-local` 브랜치에 있습니다.

**병합 전** (지금) — 충돌이 나면 나경에게

```powershell
git switch ui/s1-s7-local
git pull
git merge origin/main
```

**병합 후** — main만 받으면 됩니다

```powershell
git switch main
git pull
```

#### 주의 2 — 채점 기준이 아니라 출력 모양을 바꾸면 S7도 같이 고쳐야 합니다

채점 기준(부분점수, 분모, 근거 인정 규칙)만 바뀌면 그대로 반영됩니다. 아래를 바꾸면 S7 화면이 값을 못 읽을 수 있으니 **PR 리뷰어에 나경을 넣어 주세요.**

| S7이 읽는 것 | 예 |
|---|---|
| `go_no_go` · `run`이 찍는 줄 모양 | `[OK]` · `[경고]` · `[실패]` 줄, 맨 끝 `GO` / `NO-GO` 줄, `[실행] <run_id>` 줄 |
| 함수 이름 · 인자 | `metrics.score_item(질문, 행)`, `metrics.summarize(행 목록)`, `contract.validate(응답, 헤더)` |
| 문항 점수 항목 이름 | `answer` · `evidence` · `hit5` · `hit5_chunk` · `completed` · `abstained` · `abstain_ok` |
| 요약 항목 이름 | `answer_accuracy` · `evidence_accuracy` · `composite_estimate` · `hit_at_5` · `latency_ms` 등 |

**확인 방법**: 강 님 PR 브랜치에서 아래가 통과하면 S7이 읽는 부분은 그대로입니다.

```powershell
uv run pytest tests/test_ui_workspace.py tests/test_ui_qgen.py -q
```

---

## 8. git에 올릴 것 / 올리면 안 되는 것

| 경로 | 올림 | 이유 |
|---|---|---|
| `src/`, `tests/`, `docs/` | O | 코드·문서 |
| `data/notices/`, `data/official/` | O | 공지 규칙 값, 우리 팀 점수·캡처 (Hidden 문항 원문 없음) |
| `.env` | **X** | API 키 — `.gitignore` 처리됨 |
| `data/raw/` (PDF), `data/processed/` (청크), `index/` (임베딩) | **X** | 운영진 공지: PDF·청크·임베딩 비공개 |
| `results/scratch/` (생성·올린 문항 세트, 팀 상태 메모) | **X** | PDF 파생 데이터 · 개인 메모 — `.gitignore` 처리됨 |
| `logs/` (서버 요청 기록) | **X** | 개인 PC 기록 — `.gitignore` 처리됨 |
| `results/eval_runs/` 중 **생성·올린 문항으로 돌린 실행** (run_id에 `gate`·`gen` 등) | **X** | 질문 원문이 PDF 파생이라 저장소 규칙("공개 10문항만 기록")에 어긋남 |
| `results/eval_runs/` 중 공개 DEV10 공식 실험 | 팀 규칙대로 | [results/README.md](../results/README.md) |

커밋 전 체크

```powershell
git status          # .env · data/raw · index · results/scratch가 보이면 멈추기
git diff --stat
```

---

## 9. 막힐 때

| 증상 | 확인 |
|---|---|
| S7이 안 열림 | 터미널 2가 켜져 있는지, 주소 `http://localhost:8501/s7` |
| 날짜별 검증 `/health` FAIL | 터미널 1(API)이 켜져 있는지, 로컬 API 주소 |
| `/health · 서버 커밋` WARN | pull 뒤 API를 재시작하지 않음 → 터미널 1 Ctrl+C 후 다시 |
| 바꾼 화면이 안 보임 | 터미널 2 Ctrl+C 후 다시 |
| 리허설이 NO-GO, 노란 안내 | 커밋 검사만 실패 = 작업 브랜치라 정상. 제출 전엔 main + API 재시작 |
| 응답 계약 FAIL (cache_hit) | 서버 코드가 Day-2 계약(#20) 이후인지, API 재시작 |
| 상담 화면 "로컬 API에 연결하지 못했어요" | 터미널 1, 그리고 S7에서 바꾼 주소 |
| 문항 생성 "OPENAI_API_KEY가 없습니다" | `.env` 위치(저장소 루트)와 키 |
| 올린 문항 파일 오류 | 6장 메시지 표 |
| `pytest`가 PermissionError | `uv run pytest -q --basetemp=.pytest_tmp` |
| 서버가 뜨자마자 RetrievalError | `build_index --check`, 색인·청크 다시 만들기 |

---

## 10. 용어

| 용어 | 뜻 |
|---|---|
| Composite | 100 × (0.7 × Answer + 0.3 × Evidence). 공식 순위는 Composite가 아니라 Answer → Evidence → P95 → Abstention → False Answer 순 |
| 대표 점수 | 그날 FINALIZED 제출 중 Composite 최고. 일별 반영 = 대표 × 0.08 |
| Preflight (사전 테스트) | 포털의 제출 전 점검. 제출 횟수를 차감하지 않음 |
| Hidden Variant A/B | 1차·2차 제출에 서로 다른 Hidden 문항 |
| 부당 거부 | 답할 수 있는 질문을 보류 (오답) |
| False Answer | 답하면 안 되는 질문에 답함 |
| Hit@5 · 청크 Hit@5 | 상위 5개 검색 결과에 정답 쪽 · 정답 청크가 있는 비율 |
| 최종 독립 문항 | 튜닝에 쓰지 않고 마지막에만 확인하는 문항 |
