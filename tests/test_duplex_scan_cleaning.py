"""The duplex-side cleaning action needs both the conditional procedure and a matching scanner specification."""
import pytest

from src.common.schemas import Chunk
from src.generation.duplex_scan_cleaning import certify, requested


MODEL = "MFC-L2885DW"
OTHER = "MFC-L2805DW"


def row(page, kind, section, text):
    return Chunk(document_id="MAN-LASER-CVL2508", chunk_id=f"MAN-LASER-CVL2508#p{page}#01",
                 pdf_page=page, applicable_models=[MODEL, OTHER], title="레이저 설명서",
                 source_url="https://example.invalid/laser", text=text, section=section,
                 version="KOR 버전 0", collected_at="2026-01-01", chunk_type=kind)


SYMPTOM = row(482, "table_row", "전화 및 팩스 문제",
              "팩스 송신 시 검은색 세로줄이 나타납니다.: 유리 면에 먼지 또는 수정액이 묻어있기 때문입니다.")
PROCEDURE = row(518, "procedure", "일반 유지보수 > 제품 청소 > 스캐너 청소",
                "4. (자동 양면 스캐닝 모델의 경우) 스캐너 유리 커버(1)를 연 다음 다른 흰색 막대(2)와 "
                "스캐너 유리 스트립(3) 을 청소합니다.")
SPEC = row(627, "table_row", "부록 > 사양 › 스캐너 사양",
           f"자동 양면 스캔 ({MODEL}, MFC-L2880DWXL): 가능 (ADF에서)")
RANKED = [SYMPTOM, PROCEDURE]
CONDITION = "자동 양면 스캔 기종이면"
ACTION = "스캐너 유리 커버를 열고 추가 흰색 막대와 유리 스트립을"
SOURCE = f"[{PROCEDURE.chunk_id}]"
NOTE = "이 단계에서 쓸 천은 별도로 기재되지 않았습니다."


def test_binds_curated_model_row_and_keeps_note_and_other_cleaning_steps():
    plan = certify(MODEL, RANKED, [SPEC])
    assert plan.chunks == (*RANKED, SPEC)
    prefix = "먼저 ADF 쪽을 같은 천으로 닦습니다. "
    draft = f"{prefix}{CONDITION} {ACTION} 같은 천으로 닦습니다. {NOTE} {SOURCE}\r\n다음 단계를 진행합니다."
    after = plan.repair(draft)
    assert after.startswith(f"{prefix}{MODEL}는 ADF에서 자동 양면 스캔이 가능하므로 {ACTION} 청소합니다.")
    assert after.endswith(f"{NOTE} {SOURCE} [{SPEC.chunk_id}]\r\n다음 단계를 진행합니다.")
    assert plan.repair(after) == after


@pytest.mark.parametrize("spec", [
    SPEC.model_copy(update={"section": "부록 > 사양 › 프린터 사양"}),
    SPEC.model_copy(update={"text": SPEC.text.replace(MODEL, OTHER)}),
    SPEC.model_copy(update={"text": SPEC.text.replace("가능", "불가능")}),
    SPEC.model_copy(update={"version": "다른 판"}),
    SPEC.model_copy(update={"source_url": "https://example.invalid/other"}),
])
def test_inapplicable_or_unconfirmed_capability_falls_back(spec):
    assert certify(MODEL, RANKED, [spec]) is None


def test_ambiguous_or_missing_procedure_or_source_row_falls_back():
    assert certify(MODEL, [PROCEDURE], [SPEC]) is None
    assert certify(MODEL, RANKED, [SPEC, SPEC]) is None
    changed = PROCEDURE.model_copy(update={"text": PROCEDURE.text.replace("을 청소합니다", "에 용액을 바릅니다")})
    assert certify(MODEL, [SYMPTOM, changed], [SPEC]) is None
    assert certify(OTHER, RANKED, [SPEC]) is None


@pytest.mark.parametrize("draft", [
    f"{CONDITION} {ACTION} 마른 천으로 닦습니다. {SOURCE}",
    f"{CONDITION} {ACTION} 솔로 청소합니다. {SOURCE}",
    f"{CONDITION} {ACTION} 닦지 않아도 됩니다. {SOURCE}",
    f"{CONDITION} {ACTION} 청소합니다. 적용 여부는 미확인입니다. {SOURCE}",
    f"{CONDITION} {ACTION} 청소합니다. {SOURCE} [QSG-LASER-CVL2480#p1#01]",
    f"{OTHER} 설명입니다. {CONDITION} {ACTION} 청소합니다. {SOURCE}",
    f"{CONDITION} {ACTION} 청소합니다.",
    f"{MODEL}는 ADF 자동 양면 스캔을 지원하므로 {ACTION} 청소합니다. {SOURCE} [{SPEC.chunk_id}]",
])
def test_preserves_other_media_negative_conditions_and_complete_or_unattributed_steps(draft):
    assert certify(MODEL, RANKED, [SPEC]).repair(draft) == draft


def test_handles_synonyms_without_touching_received_fax_or_multiple_models():
    question = f"{MODEL} 송신 팩스에 흑색 세로선이 있어 스캐너를 닦으려면?"
    assert requested(question, [MODEL])
    assert not requested(question.replace("송신", "수신"), [MODEL])
    assert not requested(question + f" {OTHER}와 비교하면?", [MODEL, OTHER])
