# Day-5 사실 단위 로컬 재채점

`src.evaluation.fact_audit`는 고정한 루브릭과 기존 Runner JSONL의 공개 응답을 읽는다. 최초 생성·검색 호출은 0건이다. 기존 `src.evaluation.run`의 회귀 점수와 Day-1~4 결과는 그대로 보관한다. 출력의 `version`은 판정 규칙이고 `rubric_sha256`은 해당 평가 문항·사실·허용 표현·출처를 고정한 지문이다. 공식 채점기의 가중치와 의미 판정 구현은 미공개다.

```powershell
python -m src.evaluation.fact_audit --rubric rubric.json --responses saved-run.jsonl --output audit-new.json
```

아래는 실제 평가와 무관한 합성 형식 예다.

```json
{
  "version": "day5-facts-v1",
  "items": [{
    "query_id": "synthetic-a",
    "question": "MFC-X9100DW의 표준 조건 대기 전력은 얼마입니까?",
    "answerable": true,
    "gold_evidence": [{"document_id": "MAN-SYN", "pdf_page": 2}],
    "facts": [{
      "id": "power",
      "model": "MFC-X9100DW",
      "subjects": ["대기 전력", "대기 소비전력"],
      "requires": [["표준 조건", "표준 환경"]],
      "quantity": {"values": ["3"], "units": ["W", "와트"]},
      "source_ids": ["MAN-SYN#p2#01"]
    }]
  }]
}
```

사실은 답변에서 독립적으로 확인할 주장 하나다. 수치 사실에는 같은 배율의 `units`와 문자형 숫자 하나 또는 닫힌 범위의 양 끝을 넣는다. 척도가 다른 단위를 같은 별칭 목록에 넣지 않는다. 텍스트 사실은 `quantity` 대신 `accept`(대표 표현, 원문과 의미가 같은 표현 순)와 선택적 `reject`(독립적으로 검증된 반대 결론)를 쓴다. 독립적인 수치와 모델은 별도 사실로 만들고, 해당 값이 어느 모델·대상·조건인지 함께 고정한다. 실제 부정 의미가 정답인 사실은 부정 명제 전체를 `accept`에 적는다. 질문에서 주어진 단일 모델은 답에서 상속하며 여러 대상 간 귀속이 불분명하면 검토로 남긴다.

`subjects`는 해당 속성의 다른 이름이다. `requires`는 실제 답에서 함께 확인해야 하는 조건·예외로 각 내부 배열 중 하나면 된다. 질문이 이미 고정한 단일 실험조건까지 무조건 반복하게 설정하지 않는다. 원문 확인이 끝나지 않은 사실에는 구체적인 `review_reason`을 넣는다. 올바른 보류가 기대되는 질문은 `answerable: false`와 빈 사실 목록을 사용한다. 문항·사실 ID 중복, 예상 밖 응답 ID는 오류다. 누락·실패 응답도 예정 문항에는 남는다.

메뉴에서 고를 수 있는 값 전체를 비교하는 경우에는 값마다 사실을 하나 만들고, 각 `quantity.allowed_choices`에 실제 허용 숫자 문자열의 목록을 붙일 수 있다. 같은 문장에 올바른 선택지가 여러 개 있어도 해당 값을 인정하고, 같은 속성에 허용 밖의 값이 섞여 있으면 검토한다.

사실과 인용 결과를 따로 확인한다.

- `CORRECT`와 `SEMANTIC_MATCH`는 사실 점수 1이다. `MISSING`, `WRONG_VALUE`, `WRONG_MODEL`, `CONTRADICTED`, `INVALID_RESPONSE`, `OVER_ABSTENTION`은 그 사실만 0이다. 제시된 사실마다 양립 불가능한 절을 확인하며, 구조화되지 않은 값 목록·비교·대명사나 뜻을 자동 확정하지 못한 경우 `REVIEW_REQUIRED`에 남길 수 있다.
- `decided_only`는 확정된 사실 중 정답 비율이다. `lower`와 `upper`는 동일한 전체 예정 사실 분모에서 검토 대상이 전부 0 또는 전부 1이었을 때의 범위다. 확정 분모가 0이면 `decided_only`는 null이다. 정상 보류 문항 수는 사실 수와 별도로 집계한다.
- 페이지 Evidence는 기존 `metrics.evidence_score`를 사용한다. 분모는 답변 가능 전체다. 부당 보류·실행 실패는 0점이다. 답변 가능 문항의 Gold 페이지가 하나라도 없다면 전체 지표는 null이고 주석된 분모를 제공한다.
- 검토자가 원문에서 확인한 사실별 `source_ids`가 있으면 그 사실을 말한 문장에 실제로 인용한 행과 공개 Evidence의 상위 쪽을 함께 확인한다. 페이지는 같지만 행이 다르면 `WRONG_OR_MISSING_ROW`다. 출처를 문장에 귀속할 수 없거나 같은 사실에 검토되지 않은 인용이 섞이면 `REVIEW_REQUIRED`다. 사실에 출처를 주석하지 않았으면 `UNANNOTATED`다. 이 검사는 임의 문서 전반의 의미 함의 또는 실제 SDK 전송 여부까지 입증하지 않는다.

이 재채점기는 규칙 기반이다. 원문에 없는 표현을 의미상 동일하다고 자동 추정하지 않는다. 자료가 충돌하거나 사실-인용 귀속이 모호하면 원문 검토 결과를 새로운 루브릭 버전으로 기록하고, 비교할 모든 버전의 원래 응답을 같은 루브릭으로 다시 채점한다.
