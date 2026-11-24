# 날짜별 운영진 공지 (S7 날짜별 검증이 읽는 파일)

S7은 이 폴더의 `YYYY-MM-DD.json`만 읽어서 그 날의 검증 규칙(필수 문서·SHA·쪽수, usage 필수 항목)을 정합니다.
코드는 고치지 않습니다. 공지가 아직 없는 날짜는 가장 최근 공지 규칙을 임시로 쓰고 **PASS를 주지 않습니다**.

새 공지가 나오면 (보통 전날 18시 전후):
1. 직전 날짜 파일을 복사해 새 날짜 이름으로 저장
2. 공지에서 바뀐 값만 고치기 — `dataset`, `documents`(문서 ID → pages · sha256 · bytes · url), `usage_required`, `usage_fields`, `submission`, `notes`
3. S7을 새로고침하면 그 날짜가 "공지 확인"으로 바뀜

- `documents`의 키가 그 날 필수 문서 목록입니다 (빠진 문서 = FAIL).
- `usage_fields`에 `cache_hit`이 있으면 응답 계약 검사에서 cache_hit 불리언을 확인합니다.
- 공지 원문(Hidden 문항 등 비공개 내용)은 넣지 마세요. 규칙 값만 적습니다.
