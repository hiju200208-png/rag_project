"""상담 화면 판단 로직 (S2·S3·S5). Streamlit·API 호출 없음."""
from src.ui import consult as C


def test_search_models_ignores_case_and_hyphen():
    groups = C.search_models("t830")
    assert groups == [(groups[0][0], ["DCP-T830DW"])]
    assert C.search_models("T999") == []
    assert sum(len(c) for _, c in C.search_models("")) == 10


def test_resolve_model_conflict_and_pass_model():
    d = C.resolve_model("DCP-T830DW 용지가 걸렸어요", "MFC-L2805DW")
    assert d.kind == "conflict" and d.question_models == ["DCP-T830DW"]
    d = C.resolve_model("용지가 걸렸어요", "DCP-T830DW")
    assert d.kind == "ok" and d.pass_model == "DCP-T830DW" and d.applied == ["DCP-T830DW"]
    d = C.resolve_model("DCP-T830DW 용지가 걸렸어요", "DCP-T830DW")
    assert d.kind == "ok" and d.pass_model is None  # 질문 기준
    assert C.resolve_model("DCP-T535DW 팩스 되나요", None).kind == "out_of_scope"


def test_ui_retarget_replaces_only_the_recognized_original_model():
    source = "dcp - t830dw에서 E50이 표시되고, T830DW 용지함을 사용했어요."
    sent = C.retarget_question(source, ["DCP-T830DW"], "MFC-L2805DW")
    assert sent == "MFC-L2805DW에서 E50이 표시되고, MFC-L2805DW 용지함을 사용했어요."
    assert C.extract(sent) == ["MFC-L2805DW"]
    assert "dcp - t830dw" in source


def test_explicit_comparison_keeps_question_models_even_with_a_prior_selection():
    question = "DCP-T530DW와 HL-L2464DW의 화면 차이를 비교해 주세요."
    decision = C.resolve_model(question, "MFC-L2805DW")
    assert decision.kind == "ok"
    assert decision.applied == ["DCP-T530DW", "HL-L2464DW"]
    assert C.api_question(question, decision.pass_model) == question


def test_document_scope_lists_brochures_separately():
    docs = [{"title": "공식 자료", "kind": kind, "target_models": ["DCP-T830DW"]}
            for kind in ("manual", "qsg", "brochure")]
    intro, _ = C.scope_text({"documents": docs})
    assert "지원 모델 1종" in intro
    assert "사용자 설명서 1종" in intro
    assert "빠른 설정 가이드 1종" in intro
    assert "브로슈어 1종" in intro


def test_pdf_preview_uses_verified_local_page_only(tmp_path, monkeypatch):
    import hashlib
    import pymupdf

    path = tmp_path / "fixture.pdf"
    with pymupdf.open() as pdf:
        pdf.new_page()
        pdf.save(path)
    doc = {"document_id": "fixture", "local_file": path.name, "pages": 1,
           "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
    monkeypatch.setattr(C, "ROOT", tmp_path)
    monkeypatch.setattr(C, "RAW_DIR", tmp_path)
    monkeypatch.setattr(C, "metadata", lambda: {"documents": [doc]})
    assert C.preview_pdf_page("fixture", 1).startswith(b"\x89PNG")
    assert C.preview_pdf_page("fixture", 2) is None
    doc["sha256"] = "0" * 64
    assert C.preview_pdf_page("fixture", 1) is None


def test_product_image_requires_exact_approved_mapping(tmp_path, monkeypatch):
    directory = tmp_path / "product-images"
    directory.mkdir()
    image = directory / "fixture.png"
    image.touch()
    (directory / "approved.json").write_text(
        '{"DCP-T830DW":{"file":"fixture.png","permission":"QA fixture"},'
        '"DCP-T835DW":{"file":"fixture.png"}}', encoding="utf-8")
    monkeypatch.setattr(C, "RAW_DIR", tmp_path)
    assert C.approved_product_image("DCP-T830DW") == image
    assert C.approved_product_image("DCP-T835DW") is None
    assert C.approved_product_image("DCP-T530DW") is None


def test_pending_rules_only_when_condition_missing():
    keys = [r.key for r in C.pending_rules("DCP-T830DW 용지가 걸렸어요", ["DCP-T830DW"])]
    assert keys == ["paper_source", "lcd_message"]
    # 질문에 조건이 이미 있으면 다시 묻지 않는다
    keys = [r.key for r in C.pending_rules("DCP-T830DW 다용도 용지함에서 Paper Jam 표시", ["DCP-T830DW"])]
    assert keys == []
    # 원문 대조 전 모델·비교 질문·증상 없음 → 묻지 않음
    assert C.pending_rules("MFC-L2805DW 용지가 걸렸어요", ["MFC-L2805DW"]) == []
    assert C.pending_rules("DCP-T830DW와 DCP-T835DW 용지 걸림", ["DCP-T830DW", "DCP-T835DW"]) == []
    assert C.pending_rules("DCP-T830DW 무게", ["DCP-T830DW"]) == []


def test_conditions_chips_and_unknown_and_question():
    tray, lcd = C.CONDITION_RULES
    cond = C.Conditions()
    assert not C.option_ready(None, "")
    other = tray.options[2]  # 잘 모르겠어요
    cond.set(tray, other)
    assert cond.chips() == [] and cond.unknown == ["paper_source"]  # 모름은 칩이 아님
    q = C.build_question("DCP-T830DW 용지가 걸렸어요", cond)
    assert "용지함은(는) 모름" in q and "다용도(MP) 용지함" in q
    cond.set(tray, tray.options[0])
    free = lcd.options[1]
    assert not C.option_ready(free, "  ")  # 다른 메시지는 입력 전 비활성
    assert C.option_ready(free, "잉크 없음")
    cond.set(lcd, free, "잉크 없음")
    assert cond.chips() == ["일반 용지함", "잉크 없음"] and cond.unknown == []
    assert C.build_question("Q", cond) == "Q (확인한 조건 - 용지함: 용지함, 메시지: 잉크 없음)"
    # 시안 S5 머리 줄: Paper Jam은 증상(용지 걸림)과 같은 뜻이라 한 번만
    cond.set(lcd, lcd.options[0])
    assert cond.chips() == ["일반 용지함", "Paper Jam"]
    assert cond.summary_line(["DCP-T830DW"], "용지 걸림") == ["DCP-T830DW", "일반 용지함", "용지 걸림"]
    # S5′ 조건 바꾸기 드롭다운은 지금 값에서 시작한다
    assert C.current_option_label(lcd, cond) == "용지 걸림이 표시돼요"
    assert C.current_option_label(tray, cond) == "일반 용지함"
    cond.set(tray, tray.options[2])
    assert C.current_option_label(tray, cond) == "잘 모르겠어요"


def test_parse_answer_maps_citations_and_drops_unknown_marks():
    text = "- 플러그를 뽑습니다. [MAN-INKJET-CVT830#p321#01]\n\n2. 덮개를 엽니다. [UNKNOWN#p1#01] [MAN-INKJET-CVT830#p322#01]"
    lines = C.parse_answer(text, ["MAN-INKJET-CVT830#p321#01", "MAN-INKJET-CVT830#p322#01"])
    assert [(ln.text, ln.refs) for ln in lines] == [("플러그를 뽑습니다.", [1]), ("덮개를 엽니다.", [2])]
    # 설명서 표기([Paper Jam (용지 걸림)])는 지우지 않는다
    lines = C.parse_answer("LCD에 [Paper Jam (용지 걸림)]이 표시된 경우 [MAN-INKJET-CVT830#p320#02]",
                           ["MAN-INKJET-CVT830#p320#02"])
    assert lines[0].text == "LCD에 [Paper Jam (용지 걸림)]이 표시된 경우" and lines[0].refs == [1]


def test_split_lead_and_roles_follow_plan_layout():
    text = ("용지함에서 인쇄 중 LCD에 [Paper Jam (용지 걸림)]이 표시된 경우에 해당하는 절차입니다. [A#p320#02]\n"
            "1. 전기 콘센트에서 제품의 플러그를 뽑습니다. [A#p321#01]\n2. 덮개를 엽니다. [A#p322#01]")
    lines = C.parse_answer(text, ["A#p320#02", "A#p321#01", "A#p322#01"])
    cond, lead, rest = C.split_lead(lines)
    assert cond.refs == [1] and lead.no == 1 and lead.text.startswith("전기 콘센트") and len(rest) == 1
    assert C.citation_roles(lines, 3, "troubleshooting") == ["적용 조건", "첫 조치", "이어지는 단계"]
    # 조건 문장이 없으면 첫 줄이 결론, 역할 모르는 근거는 번호
    lines = C.parse_answer("팩스를 지원하지 않아요. [A#p14#01]", ["A#p14#01", "A#p15#01"])
    assert C.citation_roles(lines, 2, "spec") == ["결론", "근거 2"]


def test_matching_spans_highlights_cited_part_only():
    src = "[No Paper Fed]: 용지를 넣으십시오.\n[Paper Jam (용지 걸림)]: 걸린 용지를 조심스럽게 제거한 다음 중지/나가기를 누르십시오."
    spans = C.matching_spans(src, "걸린 용지를 조심스럽게 제거한 다음 중지/나가기를 누르십시오.")
    marked = [s for s, on in spans if on]
    assert len(marked) == 1 and "조심스럽게" in marked[0]
    assert C.matching_spans(src, "") == [(src, False)]


class _Ch:
    def __init__(self, cid, models, page):
        self.chunk_id, self.applicable_models, self.pdf_page = cid, models, page
        self.document_id, self.title, self.source_url, self.section, self.printed_page = "D", "T", "u", "S", "315"


def test_from_invoke_maps_answer_citations_and_states():
    lookup = {"D#p321#01": _Ch("D#p321#01", ["DCP-T830DW", "DCP-T835DW"], 321)}.get
    body = {"answer": "1. 플러그를 뽑습니다. [D#p321#01] [GHOST#p1#01]", "abstained": False,
            "evidence": [{"document_id": "D", "pdf_page": 321}], "retrieved_chunk_ids": ["D#p320#02", "D#p321#01"],
            "usage": {"input_tokens": 10, "output_tokens": 5}}
    r = C.from_invoke("DCP-T830DW 용지 걸림", 200, body, ["DCP-T830DW"], lookup)
    assert r.status.value == "answered" and [c.chunk_id for c in r.citations] == ["D#p321#01"]  # 검색 안 된 표시는 버림
    assert r.citations[0].printed_page == "315" and r.applied_models == ["DCP-T830DW"]
    # 답변에 표시가 없으면 evidence 문서·쪽으로 검색 청크를 찾는다, 로컬 청크가 없어도 쪽은 남는다
    r = C.from_invoke("q", 200, {**body, "answer": "플러그를 뽑습니다."}, [], lambda _c: None)
    assert [(c.chunk_id, c.pdf_page) for c in r.citations] == [("D#p321#01", 321)]
    # 보류: 범위 밖 모델이면 out_of_scope, 아니면 근거 부족
    assert C.from_invoke("DCP-T535DW 팩스", 200, {"answer": "범위 밖", "abstained": True}, [], lookup).status.value == "out_of_scope"
    assert C.from_invoke("DCP-T830DW 가격", 200, {"answer": "x", "abstained": True}, [], lookup).status.value == "insufficient_evidence"
    # 서버 오류·시간 초과·연결 실패는 근거 부족이 아니라 오류
    assert C.from_invoke("q", 500, {"detail": "generation_error"}, [], lookup).status.value == "generation_error"
    assert C.from_invoke("q", 500, {"detail": "retrieval_error"}, [], lookup).status.value == "retrieval_error"
    assert C.from_invoke("q", 504, {"detail": "timeout"}, [], lookup).status.value == "timeout"
    down = C.from_invoke("q", None, None, [], lookup, error="ConnectionError")
    assert down.error.startswith(C.API_UNREACHABLE)


def test_api_question_prefixes_selected_model_once():
    assert C.api_question("용지가 걸렸어요", "DCP-T830DW") == "DCP-T830DW 용지가 걸렸어요"
    assert C.api_question("dcp-t830dw 용지 걸림", "DCP-T830DW") == "dcp-t830dw 용지 걸림"
    assert C.api_question("용지 걸림", None) == "용지 걸림"


def test_model_groups_dedupes_when_qsg_documents_are_added():
    meta = {"documents": [
        {"title": "잉크젯 공통 온라인 사용자 설명서", "product_line": "inkjet", "target_models": ["DCP-T530DW", "DCP-T830DW"]},
        {"title": "흑백 레이저 공통 온라인 사용자 설명서", "product_line": "laser_mono", "target_models": ["HL-L2464DW"]},
        {"title": "잉크젯 빠른 설정 가이드", "product_line": "inkjet", "target_models": ["DCP-T530DW", "DCP-T830DW"]},
        {"title": "레이저 빠른 설정 가이드", "product_line": "laser_mono", "target_models": ["HL-L2464DW"]},
    ]}
    groups = C.model_groups(meta)
    assert [t for t, _ in groups] == ["잉크젯 공통 온라인 사용자 설명서", "흑백 레이저 공통 온라인 사용자 설명서"]
    assert sum(len(c) for _, c in groups) == 3  # 모델은 한 번씩만


def test_answer_type_and_partial():
    assert C.answer_type("DCP-T830DW 용지가 걸렸어요", ["DCP-T830DW"]) == "troubleshooting"
    assert C.answer_type("A랑 B 화면 차이", ["MFC-L2805DW", "MFC-L2885DW"]) == "comparison"
    assert C.answer_type("무선 연결은 어떻게 설정해요?", ["MFC-L2805DW"]) == "how_to"
    assert C.answer_type("팩스가 되나요?", ["DCP-T830DW"]) == "spec"
    assert C.partial_models(["A", "B"], ["A"]) == (["A"], ["B"])
    assert C.partial_models(["A", "B"], ["A", "B"]) is None
    assert C.pdf_link("https://x/PDF.pdf", 321) == "https://x/PDF.pdf#page=321"


def test_scope_text_counts_documents_by_kind():
    meta = {"documents": [
        {"title": "잉크젯 설명서", "target_models": ["A", "B"]},
        {"title": "레이저 설명서", "target_models": ["C"]},
        {"title": "잉크젯 가이드", "kind": "qsg", "target_models": ["A"]},
    ]}
    s1, info = C.scope_text(meta)
    assert s1 == "지원 모델 3종의 한국어 공식 사용자 설명서 2종과 빠른 설정 가이드 1종을 기준으로 답해요."
    assert info == "확인한 자료 범위: 잉크젯 설명서, 레이저 설명서, 잉크젯 가이드 (지원 모델 3종)"
    s1, _ = C.scope_text({"documents": meta["documents"][:2]})
    assert s1 == "지원 모델 3종의 한국어 공식 사용자 설명서 2종을 기준으로 답해요."
