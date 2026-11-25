# Day-3 STRUCTURE 공개 DEV 라벨 기준 (B06)

자체 STRUCTURE DEV 문항의 선정·라벨 규칙입니다. **문항 본문과 라벨 파일은 공개 PDF 파생물이라 Git에 올리지 않습니다**
(`results/scratch/b07/structure_dev_draft_v*.json`, gitignored, 팀 내부 공유). 이 문서는 기준만 담습니다.

## 1. 독립성
- 공식 Hidden 문항·정답·실패 사례, 그 분석 결과에서 문항·표현·대상 페이지를 가져오지 않는다.
- 범위는 공개 설명서 PDF(잉크젯 CVT830, 레이저 CVL2508)의 구조 유형에서 고른다. 기존 자체29·DEV 문항 gold 청크와 겹치지 않게 한다.
- 최종 독립 평가 세트(holdout)는 열람·사용하지 않는다.

## 2. 균형 범주
| 범주 | structure_type 예 |
|---|---|
| 단일 모델 사양(표 행) | table_model_spec |
| 복수 모델 비교 | table_model_spec_footnote, model_specific_footnote |
| 모델 공통/전용 조건 | model_dedicated_section, footnote_exception |
| 수치·단위·조건·각주 | number_unit_condition(_footnote) |
| 그림·도해 | figure_callout, figure_symbol_dimension |
| 메뉴 계층 | menu_hierarchy |
| 복합 질문 | compound |
| 명시적 미지원 | explicit_unsupported(_footnote) |
| 근거 없음 | no_evidence, justified_abstention |

## 3. 라벨 형식 (B07 evidence_eval 계약)
- `evidence_groups`: 그룹 간 **AND**, 각 그룹의 `alternatives`는 완전한 청크 집합 간 **OR**
- 그룹마다 `models`(적용 모델), `item`(사양 항목), 실제 PDF 쪽(`pdf_pages`)
- 모든 청크 ID는 평가할 corpus에 존재해야 한다(`parse_label` 통과). corpus fingerprint를 결과와 함께 기록한다
- `label_status`: `draft_unreviewed` → 독립 검토 후 `reviewed`. 검토 전 결과는 확정 지표로 쓰지 않는다

## 4. 답변 대 보류 구분
- **명시적 미지원**: 설명서에 "지원되지 않음/사용할 수 없음"이 있으면 `answerable: true` — 근거를 인용해 "불가"라고 답하는 것이 정답. 보류는 오답.
- **근거 없음(정당 보류)**: 해당 모델·기능에 대한 서술 자체가 없으면 `answerable: false`. 추측 답변은 False Answer.
- 경계 사례(예: 기능이 없는 모델에 그 기능의 세부를 묻는 경우)는 검토자가 둘 중 하나로 확정하고 `note`에 이유를 남긴다.

## 5. 검토 체크리스트 (독립 검토자)
1. 질문이 하나의 해석만 갖는가 (모델·항목·조건)
2. gold 청크가 답의 모든 필수 사실(값·단위·조건·각주)을 포함하는가, 빠진 그룹은 없는가
3. 다른 모델의 값이 정답으로 섞일 여지는 없는가
4. 명시적 미지원/근거 없음 구분이 4절과 맞는가
5. 질문이 공식 Hidden 문항을 닮지 않았는가
