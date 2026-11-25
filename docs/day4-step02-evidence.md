# STEP 02 공개 DEV 근거 검토 및 오프라인 비교

## 재현

```powershell
python -m src.data.verify_sources
python -m src.data.structure_records
python -m src.data.structure_g03 --base-commit 41b31ce6123aa2478f65c772173bdf28cab42d6a
python -m src.data.structure_g03 --check
python -m src.evaluation.context_replay --questions data/questions_readiness_dev_v2.json --rankings <public-dev-run.jsonl> --output results/scratch/<new-report.json>
```

위 명령은 준비된 청크를 읽고 로컬 Structure 산출물만 생성한다. 색인이나 임베딩은 재생성하지 않는다. G03의 자동 확인 상태는 운영 승인을 의미하지 않는다. C08 로더는 초안 검증 후 사용을 차단하고 Structure Engine은 `atomic_structure_unavailable`로 돌아간다.

## 원문과 라벨

PDF 쪽수는 파일의 첫 페이지를 1로 센 번호다. 원문을 렌더링하여 표 제목, 모델 표기, 값의 열, 각주 번호, 인쇄 쪽수를 함께 대조했다. 이전 공개 DEV 파일은 그대로 두고 `questions_readiness_dev_v2.json`에 검토된 라벨을 저장했다. 평가 코드만 이 파일을 읽는다.

| 문항 | 원문 위치 | 확인한 근거 |
| --- | --- | --- |
| DEV-01 | 잉크젯 PDF 456, 인쇄 450 | 일반 사양의 프린터 유형 행. DCP-T830DW 공통 범위의 잉크젯 |
| DEV-02 | 레이저 PDF 622, 인쇄 615 | 일반 사양의 인쇄 방법 행. 전자사진 레이저 |
| DEV-03 | 레이저 PDF 622, 인쇄 615 | 평균 소비 전력의 피크 행. 약 920 W |
| DEV-04 | 레이저 PDF 624, 인쇄 617 | 온도 표의 보관 행. 0~40 °C. 작동 온도와 별개 |
| DEV-05 | 레이저 PDF 622·624, 인쇄 615·617 | 인쇄 저소음 행의 25 °C, 약 270 W와 각주 2의 네트워크 연결 측정 조건. 행과 각주를 한 필수 그룹으로 결합 |
| DEV-06 | 레이저 PDF 627, 인쇄 620 | 인터페이스 사양의 유선 LAN 적용 목록에 MFC-L2805DW 포함, HL-L2464DW 미포함. 무선 LAN은 별도 행 |
| DEV-07 | 레이저 PDF 623, 인쇄 616 | 비품 포함 중량의 HL-L2464DW 10.1 kg와 DCP-L2640DW 11.4 kg를 별도 필수 그룹으로 검토 |
| DEV-08 | 레이저 PDF 625, 인쇄 618 | MFC 범위의 팩스 최대 스캔 너비 208 mm와 최대 인쇄 너비 207.4 mm. 항목별 두 그룹이 한 청크를 공유 |

하나의 그룹 안에 있는 청크 목록은 모두 필요하며 대체 목록은 OR 조건이다. 이번 검토에서는 독립적으로 완전한 대체 근거를 확인한 그룹이 없어 각 그룹에 한 목록을 뒀다. 값 채점은 확인된 모델·항목·조건 및 값이 같은 절에 나타나는 보수적인 진단이다. 근거 판정은 실제 청크 그룹으로 별도 수행한다.

절차 회귀는 잉크젯 PDF 31·32쪽(인쇄 25·26쪽)의 낱장 용지 적재를 사용한다. 4단계 용지 조정대에서 페이지를 넘어 5단계 용지 묶음 준비로 이어지는 두 청크를 기존 코퍼스에서 읽는다.

## 기준선과 후보의 경계

- 운영은 기존 B_hybrid와 `answer._select_context`를 사용한다. `answer.answer()`의 초기 Context 포맷 지점에서 선택 ID·순서·렌더링 해시와 실효 설정을 기록한다. API 공개 응답은 그대로이며 기록은 요청 로그의 retrieval trace에 남는다. 최종 인용 청크 ID는 요청 로그에서만 기록한다.
- STEP 01 `readiness --api-log <agent.jsonl>`는 단일 시도에서 실행 ID, 질문 해시, 서버 커밋, HTTP 상태, 순위를 검증한 뒤 관측 Context를 붙인다. 재시도 및 매칭 불가 로그는 미측정이다. 저장 Top20으로 재구성한 Context는 관측 Context와 구별한다.
- 후보는 기존 B03·B05·B08·B10을 재사용한다. 명시적인 사양 용어를 원래 모델 범위에 붙이고 조건 검증이 불가능할 때 복구를 추정하지 않는다. B10은 모든 연결 청크를 보존하고 예산 내에서 기존 순위대로 빈자리를 채운다. 추정 예산 초과 시 기준선으로 돌아간다. 추정에 사용한 값은 렌더링 결과의 UTF-8 바이트 상한이며 SDK 실측은 별개다.
- 검색 비교는 실제 로컬 BM25 색인으로 BM25 단독, 질의 분해, Adaptive를 실행한 절제 실험이다. 후보 및 기준선의 Top5·Top20 그룹을 동일 라벨로 평가한다. 저장된 랭킹 Replay와 신규 B_hybrid 실측은 서로 다른 증빙이다.
- `Evidence Fingerprint`는 PDF 해시와 청크 본문·문서·페이지 범위·모델·섹션·출처를 고정한다. Structure Records와 G03는 각각 내용 해시를 기록한다. PDF 자동 추출 전수 검토는 별도 과제다.

## 통합 이관

#86과 공통인 `answer.answer()`의 변경은 초기 `_context(chunks)` 결과를 한 번 계산하고 telemetry에 기록하는 지점이다. 통합 시 최종 압축 이후 실제 초기 프롬프트에 들어가는 문자열과 선택 ID를 같은 호출에 넘겨야 한다. 정정 호출의 Context 증빙은 현재 기록 범위 밖이다. 운영 후보 활성화에는 검토된 원자 Structure 번들, 일치하는 실행 manifest, 실제 질의 벡터와 두 회차의 계측이 필요하다.
