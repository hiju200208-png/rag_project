# CLAUDE.md — YG920 Brother RAG Agent

새 세션은 이 파일 → `docs/PROJECT_STATE.md` → `docs/S7_OPERATIONS.md` 순서로 읽는다.

## 프로젝트

- Brother 프린터·복합기 공식 **한국어 사용자 설명서** 기반 기술지원 RAG Agent (KANT AI Agent Engineering, 팀 YG920, 4인).
- 지원 모델 10종 (공지로 바뀌기 전까지 고정): 잉크젯 DCP-T530DW · DCP-T730DW · DCP-T830DW · DCP-T835DW · MFC-T930DW / 레이저 HL-L2464DW · DCP-L2605DW · DCP-L2640DW · MFC-L2805DW · MFC-L2885DW.
- 일반 사용자 상담 화면 S1~S6, 팀 내부 검증 워크스페이스 **S7** (`/s7`).
- 환경: Windows · Python 3.13 · uv · FastAPI(`src/api.py`) · Streamlit(`src/ui/app_local.py`). 기본 브랜치 `main`.
- 일일 공식 평가(RAG League, 11/23~11/29 일별 + 11/30 Final)와 프로젝트 종합 100점 배점은 다른 값이다.

## 팀 (기여는 GitHub PR·커밋 기준으로 확인)

| 사람 | GitHub | 영역 |
|---|---|---|
| 노희주 | hiju200208-png | 데이터 수집·파싱·청킹·메타데이터·색인, 운영 서버 |
| 고나경 | zciop-nk | 검색·Hybrid·재정렬·Context Packing, S1~S7 UI |
| 황지나 | pang789789 | 답변 생성·인용·검증·API·최적화 |
| 윤강 | yg920 | 평가셋·채점(`src/evaluation`)·실험·재현 |

## 먼저 볼 파일

`README.md` · `docs/brief_notion.md` · `docs/service-plan-v1.4.md` · `docs/PROJECT_PLAN.md` · `src/common/config.py`(Day-4 플래그는 환경변수 기본 OFF) · `src/common/schemas.py` · `data/metadata.json` · `data/model_scope.csv` · `data/notices/` · `data/official/` · `data/ops/` · `src/evaluation/metrics.py` · `docs/s7-guide.md`

## S7 제품 정의

S7은 점수판이 아니라 **매일 바뀌는 공지에 맞춰 할 일·기술 대응·자체 문항·평가·실패 분석을 잇는 운영·품질 검증 워크스페이스**다.

6개 메뉴: 오늘의 작업 · 문항 관리 · 평가 실행 · 결과 분석 · 공식 성적 · 업무 연결.
코드: `src/ui/page_workspace.py`(상단·진입) · `src/ui/s7_pages.py`(메뉴 화면) · `src/ui/s7ops.py`(운영 로직) · `src/ui/workspace.py`(검증·채점 연결) · `src/ui/qgen.py` + `src/ui/qgen_reasoning.py`(문항 생성).

서로 독립인 네 가지: **평가 날짜**(공지·채점 규칙·허용 자료) · **출제 프로필**(BASELINE/SCALE/STRUCTURE/REASONING/MIXED) · **평가 대상 서버** · **문항 세트**. 날짜를 바꿔도 출제 유형이 강제로 바뀌지 않는다.

## 데이터 파일 (UI 코드 수정 없이 날짜를 늘린다)

| 파일 | 내용 | 규칙 |
|---|---|---|
| `data/notices/<날짜>.json` | 그날 공지 규칙 값·허용 자료(`documents`)·`notice_status` | `official`만 PASS 가능. `reference`(참고 정리)·`draft`·`test`는 미확정. 과거 날짜 파일은 고치지 않는다 |
| `data/ops/plans/<날짜>.json` | 요구사항 비교(`change`) · Git 판정(`git_status`+근거 파일·PR) · 해결 방안 · 업무 배분 · 추천 문항 구성 | 새 공지마다 새 파일 |
| `data/ops/question_profiles.json` | 출제 프로필·R01~R12 추론 유형·난이도 하한 | 새 평가 단계는 profiles에 추가 |
| `data/ops/documents.json` | 문서 등록부 (ID·파일·URL·SHA-256·쪽수·적용 모델·추가일·평가 적용일·색인 상태) | 같은 ID·같은 SHA 중복 등록 금지 |
| `data/official/results.json` | 우리 팀 제출 회차별 기록 | 캡처에 없는 값은 `null` |
| `data/official/daily_scores.json` | 일차별 기본·토큰 조정·최종·순위·전체 순위표·정정 이력 | 정정 공지가 있을 때만 해당 날짜·항목 수정, 전·후 모두 `corrections`에 보존 |
| `data/official/scoring.json` | 채점 규칙, `rule_versions`(날짜별 산식·토큰 효율 버전) | 새 산식으로 과거 날짜를 재계산하지 않는다 |
| `data/ops/pricing.json` | 모델 단가 | 확인된 값만. null이면 비용 "미확인" (0 아님) |

## 짧은 지시 처리 (상세 절차: `docs/S7_OPERATIONS.md`)

- "오늘 공지야." → 공지 분석 → 이전 일차 비교 → **최신 main·브랜치·PR·테스트 기반** 요구사항별 판정(근거 파일·PR·커밋) → 해결 방안 비교 → 역할 배분 → 문항 구성 추천 → notices·plans 파일 반영 → S7 확인.
- "우리 팀 1차 결과야." / "2차 결과 나왔어." → 성적만 기록 (전략 분석 반복하지 않음). 캡처에 있는 값만. 순위 미공개면 미확인.
- "정정 공지야." → 해당 날짜·항목만 `correct_score`로 수정, 전·후 보존.
- "오늘부터 이 자료도 추가됐어." → 파일 SHA-256·쪽수·적용 모델 확인 → `documents.json` 등록 → 그날 공지 `documents`에만 추가 (이전 날짜 범위 유지) → 파싱·색인 필요성·비용 보고.
- "문제 수준은 이 정도야." → 난이도 특성만 추출해 `question_profiles.json`의 프로필 지시·하한에 반영. 공식 문항 원문·정답을 복제·하드코딩하지 않는다.

## 문항 생성 · 난이도

- 기존 주제 8종(spec · procedure · troubleshooting · model_distinction · compound · condition · insufficient_info · figure)과 추론 역량 R01~R12는 별개 축. 한 문항에 추론 유형 여러 개 가능. **팀 자체 분류이며 공식 Hidden 유형이라고 주장하지 않는다.**
- REASONING 문항은 복수 근거 `evidence_groups`, `required_claims`, `expected_conclusion`, 객관 `complexity`를 갖고 `evidence_match: "all"`(기존 평가기에서 필수 근거 전부 요구). 생성 후 `review_status=needs_review` → 사람이 원문 대조해 `approved`.
- 검증: 사실이 해당 근거 쪽에 있는지 · 값이 그 모델 청크 값인지 · 산술 재계산 · 전제 오류 · 확인 불가 부분이 정말 없는지 · 근사 중복. 난이도 하한 미달은 **버리고 부족분으로 보고**(쉬운 문항으로 대체 금지).
- 출제 자료는 평가 날짜의 허용 문서만 (`load_chunks(allowed_docs=…)`). 생성·업로드 세트·스냅샷은 PDF 파생 데이터라 `results/scratch/`(git 제외)에만.

## 평가 실행 안전 규칙

선택한 문항 = 실제 호출 문항 (실행 직전 불변 스냅샷 `results/scratch/snapshots/`, 실행 후 ID 대조) · Preflight(문항·자료 범위·서버·중복 실행) 실패 시 버튼 잠금 · 제출 리허설은 `check_endpoint` 실패 시 전 문항 호출 없이 중단 · 실행 잠금(`results/scratch/s7_run.lock`) · 하위 프로세스 UTF-8 (`PYTHONUTF8=1`).
공용 평가기(`src/evaluation/metrics.py`) 산식은 팀 합의 없이 바꾸지 않는다 (예: 정답형 거부 시 Evidence 분모 제외 문제는 윤강 님과 합의 대상).

## 사용자 승인이 필요한 일 (묻기 전에 하지 않는다)

main 직접 push · 원격 브랜치 push · PR 생성·병합 · force push · `git reset --hard` · 미커밋 작업 삭제 · 운영 배포 · **공식 포털 제출·사전 테스트 버튼** · 유료 API(문항 생성·평가 호출·임베딩·재색인) · 팀원 코드 범위 밖 수정.
원본 PDF · 비공개 문제 · 재배포 제한 청크·구조 데이터 · 색인 · API 키를 원격 저장소나 외부로 보내지 않는다 (`.gitignore` 참고). 공식 포털 주소를 코드·문서에 넣지 않는다.

## 테스트

`uv run pytest -q` (Windows에서 기본 임시 폴더 권한 문제가 나면 `--basetemp <쓰기 가능한 폴더>`). S7 관련: `tests/test_s7_ops.py` · `tests/test_qgen_reasoning.py` · `tests/test_ui_qgen.py` · `tests/test_ui_workspace.py`.
Mock 평가: `uv run python -m src.evaluation.fake_agent --port 8011` → S7 평가 실행에서 서버 `http://127.0.0.1:8011` (비용 0).
