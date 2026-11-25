"""11/25 N+3: LCD 메시지 표 조회 · 근거 목록 안정화 · 표 모델 칸 보충."""
from src.common.schemas import Chunk
from src.data import context_supplements as cs
from src.generation import answer as module
from src.retrieval import base
from src.retrieval.corpus import ChunkStore


def _c(cid, text, section="문제 해결 > 오류 및 유지보수 메시지", models=("DCP-L2605DW",), kind="table_row", page=445):
    return Chunk(chunk_id=cid, document_id="MAN-LASER-CVL2508", applicable_models=list(models),
                 source_url="u", title="t", section=section, pdf_page=page, version="v",
                 collected_at="2026-11-25", chunk_type=kind, text=text)


STORE = ChunkStore([
    _c("L#p445#01", "오류 메시지 › 원인: 조치\n[토너 부족] › 토너 카트리지의 수명이 다 되었습니다.: 새 토너를 주문하십시오."),
    _c("L#p449#01", "[토너 부족] › 수명이 다 되어 갑니다.: 주문", models=("MFC-L2885DW",), page=449),
    _c("L#p500#01", "1. [일반 설정]을 누릅니다.", section="문제 해결 > 오류 및 유지보수 메시지 > 절차", kind="procedure", page=500),
    _c("L#p10#01", "인쇄 품질 토너 얼룩", section="인쇄 품질", page=10),
])
HITS = [("L#p10#01", 1.0), ("x", 0.9), ("y", 0.8), ("z", 0.7)]


def test_message_named_in_question_moves_into_top2_for_that_model():
    out = base.ensure_error_message("DCP-L2605DW에 '토너 부족'이 뜨면 인쇄를 멈춰야 하나요?", HITS, STORE,
                                    ["DCP-L2605DW"], 2, 20)
    assert [cid for cid, _ in out[:3]] == ["L#p10#01", "L#p445#01", "x"]
    assert "L#p449#01" not in [cid for cid, _ in out]  # 다른 모델 행은 올리지 않는다


def test_menu_brackets_and_unnamed_questions_do_not_trigger():
    assert base.ensure_error_message("DCP-L2605DW 일반 설정 메뉴는?", HITS, STORE, ["DCP-L2605DW"], 2, 20) == HITS
    assert base.ensure_error_message("DCP-L2605DW 토너는 몇 장?", HITS, STORE, ["DCP-L2605DW"], 2, 20) == HITS


def test_stable_evidence_dedupes_pages_and_orders_by_retrieval_rank(monkeypatch):
    gen = dict(module.GENERATION); gen["stable_evidence"] = True
    monkeypatch.setattr(module, "GENERATION", gen)
    a, a2, b = _c("L#p20#01", "a", page=20), _c("L#p20#02", "a2", page=20), _c("L#p30#01", "b", page=30)
    out = module._stable_evidence([b, a2, a], ["L#p20#01", "L#p20#02", "L#p30#01"])
    assert [c.chunk_id for c in out] == ["L#p20#01", "L#p30#01"]


def test_split_model_codes_in_pdf_cells_are_rejoined():
    assert cs._clean_cell("MFC L2800DW/MFC L2805DW\n- -") == "MFC-L2800DW/MFC-L2805DW"


def test_recheck_missing_value_without_number_is_abstain():
    f = module._recheck_states_value_missing
    assert f("HL-L2464DW의 퓨저 유니트 교체 주기는 몇 페이지인가요?",
             "교체 주기는 근거에 제시되어 있지 않습니다. 비품 교체 주기는 인쇄 분량에 따라 달라집니다. [L#p508#01]")
    assert not f("DCP-T530DW 봉투 최대 매수와 허용 평량은 얼마인가요?",
                 "최대 10매입니다. 허용 평량은 제공된 근거에 없습니다. [I#p42#01]")
    assert not f("MFC-L2885DW LCD 크기는 몇 인치인가요?", "2.7인치입니다. [L#p622#05]")


def test_spec_page_with_same_values_is_added_once(monkeypatch):
    gen = dict(module.GENERATION); gen["evidence_spec_augment"] = True
    monkeypatch.setattr(module, "GENERATION", gen)
    body = _c("L#p514#01", "드럼 수명은 약 15,000페이지입니다.", section="일반 유지보수", page=514)
    spec = _c("L#p631#02", "DR2560 › 약 15,000페이지 1", section="부록 > 비품", page=631)
    other = _c("L#p630#01", "TN2560XL › 약 3,000페이지", section="부록 > 비품", page=630)
    out = module._augment_spec_evidence([body], [body, other, spec], "약 15,000페이지입니다. [L#p514#01]")
    assert [c.chunk_id for c in out] == ["L#p514#01", "L#p631#02"]
    assert module._augment_spec_evidence([body], [body, other], "메뉴를 누릅니다.") == [body]


def test_message_name_used_as_plain_words_does_not_trigger():
    store = ChunkStore([_c("L#p443#02", "[수동 급지] › 수동 급지 슬롯에 용지가 없습니다.: 용지를 넣으십시오.", page=443)])
    hits = [("a", 1.0), ("b", 0.9)]
    assert base.ensure_error_message("DCP-L2605DW 수동 급지 슬롯 용지 용량은?", hits, store, ["DCP-L2605DW"], 2, 20) == hits
    assert base.ensure_error_message("DCP-L2605DW에 수동 급지 메시지가 떠요", hits, store, ["DCP-L2605DW"], 2, 20)[1][0] == "L#p443#02"
    assert base.ensure_error_message("DCP-L2605DW에 '수동 급지'가 표시돼요", hits, store, ["DCP-L2605DW"], 2, 20)[1][0] == "L#p443#02"


def test_unquoted_toner_low_with_display_verb_triggers():
    out = base.ensure_error_message("DCP-L2605DW 토너 부족이 뜨면 인쇄를 멈춰야 하나요?", HITS, STORE, ["DCP-L2605DW"], 2, 20)
    assert out[1][0] == "L#p445#01"


def test_message_expansion_adds_section_tokens_only_for_named_messages():
    assert base.message_expansion_tokens('DCP-L2605DW 화면에 "토너 부족"이 떴어요', STORE, ["DCP-L2605DW"]) == \
        base.MESSAGE_SECTION_TOKENS
    assert base.message_expansion_tokens("DCP-L2605DW 토너 교체 주기는?", STORE, ["DCP-L2605DW"]) == []
    # 메시지가 다른 모델 표에만 있으면 확장하지 않는다
    assert base.message_expansion_tokens('HL-L2464DW에 "토너 부족"이 떠요', STORE, ["HL-L2464DW"]) == []


def test_forced_insertion_is_off_by_default():
    from src.common.config import RETRIEVAL
    assert int(RETRIEVAL["B_hybrid"]["error_message_lookup"]["position"]) == 0
    assert RETRIEVAL["B_hybrid"]["error_message_expansion"] is True
