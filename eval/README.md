# 평가셋

공개 개발 질문 10개를 운영진에게 받으면 아래 형식으로 넣습니다. 비공개 100문항과 정답표는 저장소에 넣지 않습니다.

`dev_questions.jsonl`
```json
{"qid": "D01", "type": "기능·사양 | 사용·설정·오류 | 유사모델구분 | 복합조건·예외 | 근거없음", "model_codes": ["MFC-L2805DW"], "question": "..."}
```

`dev_judgement.jsonl`
```json
{"qid": "D01", "answerable": true, "key_facts": ["..."], "conditions": ["..."], "evidence": [{"document_id": "laser_mono_common_ko", "page_viewer": 0, "section": "..."}], "reason": "..."}
```
