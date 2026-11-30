from types import SimpleNamespace as NS

from src.generation import coverage_context as cc


def chunk(cid, text, *, section="A > B", models=("M1",), kind="text", page=None, doc="DOC"):
    page = page if page is not None else int(cid.split("#p")[1].split("#")[0])
    return NS(chunk_id=cid, text=text, section=section, applicable_models=list(models),
              chunk_type=kind, pdf_page=page, document_id=doc)


class Store:
    def __init__(self, chunks):
        self.chunks = {c.chunk_id: c for c in chunks}

    def all(self):
        return list(self.chunks.values())

    def get(self, chunk_id):
        return self.chunks[chunk_id]

    def ids_for_model(self, model):
        return {cid for cid, c in self.chunks.items() if model in c.applicable_models}


class BM25:
    def __init__(self, table):
        self.table, self.calls = table, []

    def search(self, query, k=20, allowed=None, extra_tokens=None):
        self.calls.append((query, k, allowed))
        for key, ids in self.table.items():
            if key in query:
                return [(i, 1.0) for i in ids if allowed is None or i in allowed][:k]
        return []


def test_split_requests_and_premise():
    q = "M1을 같은 회선에 둡니다. 어떤 모드를 고르나요? 또 벨 횟수는 어떻게 맞추라고 하며, 지연 설정은 어떻게 되나요?"
    assert cc.split_requests(q) == ["M1을 같은 회선에 둡니다. 어떤 모드를 고르나요",
                                    "또 벨 횟수는 어떻게 맞추라고", "지연 설정은 어떻게 되나요"]
    assert cc.premise(q) == "M1을 같은 회선에 둡니다."
    assert cc.premise("M1 최대 몇 mm인가요?") == ""
    assert cc.request_queries("M1 최대 몇 mm인가요?") == []


def test_single_request_without_structure_is_unchanged():
    base = [chunk("DOC#p1#01", "본문")]
    store = Store(base)
    bm25 = BM25({})
    out = cc.extend("M1 용지 크기는 무엇인가요?", ["M1"], base, store=store, bm25=bm25,
                    fetch=lambda ids: [store.chunks[i] for i in ids])
    assert out == base and bm25.calls == []


def test_each_request_gets_its_source_and_original_order_is_kept():
    base = [chunk("DOC#p1#01", "모드 설명")]
    extra = chunk("DOC#p9#01", "벨 횟수 설명")
    other = chunk("DOC#p8#01", "다른 모델", models=("M2",))
    store = Store(base + [extra, other])
    bm25 = BM25({"벨 횟수": ["DOC#p8#01", "DOC#p9#01"], "모드": ["DOC#p1#01"]})
    q = "M1을 씁니다. 어떤 모드인가요? 벨 횟수는 몇 번인가요?"
    out = cc.extend(q, ["M1"], base, store=store, bm25=bm25, fetch=lambda ids: [store.chunks[i] for i in ids])
    assert [c.chunk_id for c in out] == ["DOC#p1#01", "DOC#p9#01"]  # M2-only chunk filtered by model scope
    assert all(call[2] == {"DOC#p1#01", "DOC#p9#01"} for call in bm25.calls)


def test_cap_and_duplicate_text_are_respected():
    base = [chunk(f"DOC#p{i}#01", f"본문{i}") for i in range(1, 10)]
    dup = chunk("DOC#p20#01", "본문1")
    new = [chunk(f"DOC#p{i}#01", f"새{i}") for i in range(30, 33)]
    store = Store(base + [dup] + new)
    bm25 = BM25({"": ["DOC#p20#01"] + [c.chunk_id for c in new]})
    q = "M1입니다. 첫째는 무엇인가요? 둘째는 무엇인가요?"
    out = cc.extend(q, ["M1"], base, store=store, bm25=bm25, fetch=lambda ids: [store.chunks[i] for i in ids], cap=10)
    assert len(out) == 10 and "DOC#p20#01" not in [c.chunk_id for c in out]


def test_model_specific_table_row_and_announced_procedure():
    intro_row = chunk("DOC#p5#01", "모든 모델 행", models=("M1", "M2"), kind="table_row")
    only_m1 = chunk("DOC#p5#02", "M1 전용 행", models=("M1",), kind="table_row")
    only_m2 = chunk("DOC#p5#03", "M2 전용 행", models=("M2",), kind="table_row")
    intro = chunk("DOC#p7#01", "교체하면 다음 단계를 완료하여 재설정해야 합니다.", section="R", models=("M1", "M2"))
    steps = chunk("DOC#p7#02", "1. OK를 누릅니다.", section="R › M1", models=("M1",), kind="procedure")
    far = chunk("DOC#p9#01", "1. 멀리", section="R", models=("M1",), kind="procedure")
    store = Store([intro_row, only_m1, only_m2, intro, steps, far])
    assert cc.structural_siblings([intro_row], ["M1"], store) == ["DOC#p5#02"]
    assert cc.structural_siblings([intro], ["M1"], store) == ["DOC#p7#02"]
    # A plain text without a table reference or announced steps adds nothing.
    plain = chunk("DOC#p7#03", "설명", section="R", models=("M1",))
    store.chunks[plain.chunk_id] = plain
    assert cc.structural_siblings([plain], ["M1"], Store([plain, steps])) == []


def test_text_pointing_to_table_adds_rows_for_requested_model():
    text = chunk("DOC#p3#01", "테이블의 버튼을 눌러 수신합니다.", models=("M1", "M2"))
    row = chunk("DOC#p3#02", "M1 › 다른 방법: [후크]", models=("M1",), kind="table_row")
    row_other = chunk("DOC#p3#03", "M2 › 다른 방법: 온훅", models=("M2",), kind="table_row")
    store = Store([text, row, row_other])
    assert cc.structural_siblings([text], ["M1"], store) == ["DOC#p3#02"]


def test_table_reference_prefers_model_row_over_shared_header():
    # 공유 머리 행이 앞에 있어도 요청 모델 전용 행(실제 답)이 먼저 붙는다.
    text = chunk("DOC#p3#01", "다음 테이블의 버튼을 눌러 동작 A를 합니다.", models=("M1", "M2"))
    header = chunk("DOC#p3#02", "적용 가능한 모델: 동작 A를 하려면", models=("M1", "M2"), kind="table_row")
    row_m2 = chunk("DOC#p3#03", "M2 › 동작 A를 하려면: 버튼 B2", models=("M2",), kind="table_row")
    row_m1 = chunk("DOC#p3#04", "M1 › 동작 A를 하려면: [버튼 B1]", models=("M1",), kind="table_row")
    store = Store([text, header, row_m2, row_m1])
    assert cc.structural_siblings([text], ["M1"], store) == ["DOC#p3#04", "DOC#p3#02"]


def test_procedure_adds_next_numbered_step_split_into_its_own_chunk():
    first = chunk("DOC#p4#03", "1. 부품 A를 닫습니다.\n2. 부품 B를 빼냅니다.", models=("M1", "M2"), kind="procedure")
    third = chunk("DOC#p4#04", "3. (M1 전용) 부품 C를 들어올립니다.", models=("M1",), kind="procedure")
    later = chunk("DOC#p4#05", "5. 부품 B를 밀어 넣습니다.", models=("M1", "M2"), kind="procedure")
    store = Store([first, third, later])
    assert cc.structural_siblings([first], ["M1"], store) == ["DOC#p4#04"]
    # 다음 단계 번호가 아니면 붙이지 않는다.
    assert cc.structural_siblings([first], ["M1"], Store([first, later])) == []
    # 앞 안내문이 여러 개여도 안내문 1개 + 다음 단계 1개가 각각 붙는다.
    note1 = chunk("DOC#p4#01", "• 설정 D 안내", models=("M1", "M2"))
    note2 = chunk("DOC#p4#02", "(M1) 설정 E 안내", models=("M1",))
    store = Store([note1, note2, first, third, later])
    assert cc.structural_siblings([first], ["M1"], store) == ["DOC#p4#01", "DOC#p4#04"]


def test_anaphoric_request_uses_previous_source_condition():
    first = chunk("DOC#p2#01", "표지를 추가합니다. • 기지국 ID를 설정하지 않으면 이 기능은 작동되지 않습니다.")
    target = chunk("DOC#p9#01", "기지국 ID 설정 절차")
    store = Store([first, target])
    bm25 = BM25({"기지국 ID를 설정하지 않으면": ["DOC#p9#01"], "표지": ["DOC#p2#01"]})
    q = "M1으로 표지를 붙입니다. 먼저 무엇이 설정되어야 하나요? 그 항목을 설정하는 메뉴 경로는 무엇인가요?"
    out = cc.extend(q, ["M1"], [], store=store, bm25=bm25, fetch=lambda ids: [store.chunks[i] for i in ids])
    assert "DOC#p9#01" in [c.chunk_id for c in out]
    assert any(call[0].startswith("기지국 ID를 설정하지 않으면") and call[1] == 4 for call in bm25.calls)


def test_compact_header_drops_model_suffix_and_lists_asked_models(monkeypatch):
    from src.generation import answer as A
    c = NS(chunk_id="DOC#p3#01", document_id="DOC", pdf_page=3, section="팩스 > 수신 › M1/M2/M3",
           applicable_models=["M1", "M2", "M3"], text="본문")
    monkeypatch.setitem(A.GENERATION, "rev6_compact_header", False)
    assert "절: 팩스 > 수신 › M1/M2/M3\n적용 모델: M1, M2, M3" in A._context([c])
    monkeypatch.setitem(A.GENERATION, "rev6_compact_header", True)
    assert "절: 팩스 > 수신\n적용 모델: M2\n본문: 본문" in A._context([c], requested_models=("M2",))
    assert "적용 모델: M1, M2, M3" in A._context([c], requested_models=("M9",))
    monkeypatch.setitem(A.GENERATION, "rev7_shared_model_scope", True)
    compact = A._context([c] * 6, requested_models=("M2",))
    assert "모델 범위" not in compact
    assert compact.count("적용 모델: M2\n") == 6


def test_procedure_brings_its_short_intro():
    intro = chunk("DOC#p6#01", "메시지를 최대 2개까지 생성합니다.", section="C", models=("M1", "M2"))
    steps = chunk("DOC#p6#02", "1. [표지 메모]를 누릅니다.", section="C › M1", models=("M1",), kind="procedure")
    store = Store([intro, steps])
    assert cc.structural_siblings([steps], ["M1"], store) == ["DOC#p6#01"]


def test_trailing_statement_is_not_a_request():
    assert cc.split_requests("M1 토너 무게는 몇 g인가요? 택배로 보낼 때 참고하려고 합니다.") == ["M1 토너 무게는 몇 g인가요"]


def test_team_sdk_options_send_effort_only_on_initial_generation():
    from src.generation.sdk_options import generation_options
    settings = {"max_completion_tokens": 2000, "rev51_reasoning_effort": "low", "temperature": None}
    assert generation_options(settings, "initial") == {"max_completion_tokens": 2000, "reasoning_effort": "low"}
    assert generation_options(settings, "grounding_retry") == {"max_completion_tokens": 2000}
    assert "reasoning_effort" not in generation_options({**settings, "rev51_reasoning_effort": ""}, "initial")
