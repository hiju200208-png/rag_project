"""B05 wiring tests with synthetic chunks and fake search/LLM; no external API."""
from types import SimpleNamespace as NS

import pytest

from src.common import config
from src.common.schemas import Candidate, Chunk, RetrievalResult, Status
from src.generation import answer as generation
from src.retrieval import adaptive, base, multi_query
from tests.chunk_index import patch_chunk_index

MODEL = "DCP-T830DW"
QUERY = f"{MODEL} 인쇄 속도와 해상도는?"


def req(rid, item):
    return NS(requirement_id=rid, model=MODEL, item=item, scope_kind="model_specific",
              answer_type="value", expected_evidence_type=("spec_table",), conditions=(),
              attributes=(), clause=QUERY, features=())


def fixture_chunk(cid, text):
    return Chunk(chunk_id=cid, document_id="SYNTHETIC", applicable_models=[MODEL],
                 source_url="https://example.test/synthetic.pdf", title="Synthetic",
                 pdf_page=1, version="test", collected_at="2026-01-01",
                 chunk_type="table_row", text=text)


def mock_search(monkeypatch, *, missing=False):
    chunks = {f"c{i}": fixture_chunk(f"c{i}", "일반 설명") for i in range(1, 21)}
    chunks["c1"] = fixture_chunk("c1", "인쇄 속도 20 ppm")
    if not missing:
        chunks["c7"] = fixture_chunk("c7", "해상도 600 dpi")
    chunks["extra"] = fixture_chunk("extra", "해상도 600 dpi")
    q_analysis = NS(requirements=(req("R1", "인쇄 속도"), req("R2", "해상도")),
                    relation_types=("multi_item",), fallback_required=False, requested_models=(MODEL,))
    plan = multi_query.DecompositionPlan("test", (
        multi_query.SubQuery(("R1",), ((MODEL, "인쇄 속도"),), "speed", (MODEL,), MODEL,
                             "model_specific", ("spec_table",)),
        multi_query.SubQuery(("R2",), ((MODEL, "해상도"),), "resolution", (MODEL,), MODEL,
                             "model_specific", ("spec_table",)),
    ), ("multi_item",))
    embedding_calls, search_calls = [], []

    def embedding(text):
        embedding_calls.append(text)
        return [0.0]

    def search(text, method, models, store, bm25, vector, embed):
        search_calls.append(text)
        embed(base.strip_model_codes(text))
        if text == "resolution":
            return [("extra", 1.0)]
        return [(f"c{i}", 1 / i) for i in range(1, 21)]

    monkeypatch.setattr(base, "recognition", lambda q: NS(targets=(MODEL,), normalized_query=q))
    monkeypatch.setattr(base, "analyze", lambda q: q_analysis)
    monkeypatch.setattr(multi_query, "plan", lambda *a: plan)
    monkeypatch.setattr(base, "_search_one", search)
    monkeypatch.setattr(base, "ensure_first_step", lambda hits, *a: hits)
    monkeypatch.setitem(config.RETRIEVAL["B_hybrid"], "query_decomposition", False)
    monkeypatch.setitem(config.RETRIEVAL["B_hybrid"], "family_comparison_scope", False)
    monkeypatch.setitem(config.GENERATION, "max_context_chunks", 5)
    env = {"store": NS(get=chunks.__getitem__), "bm25": NS(), "vector": NS(embed=embedding)}
    return env, embedding_calls, search_calls


def run(env):
    return base.search_with(QUERY, method="B_hybrid", k=20, models=None, **env)


def test_default_off_same_rank_and_no_adaptive_execution(monkeypatch):
    env, embeddings, searches = mock_search(monkeypatch)
    monkeypatch.setitem(config.RETRIEVAL["B_hybrid"], "adaptive_retrieval", False)
    result = run(env)
    assert result.context_decision is None and result.recovery is None
    assert [c.chunk_id for c in result.result.candidates] == [f"c{i}" for i in range(1, 21)]
    assert len(embeddings) == len(searches) == 1


def test_context_expansion_preserves_rank_and_uses_no_additional_calls(monkeypatch):
    env, embeddings, searches = mock_search(monkeypatch)
    monkeypatch.setitem(config.RETRIEVAL["B_hybrid"], "adaptive_retrieval", True)
    result = run(env)
    assert result.context_decision.context_k == 8
    assert result.recovery.reason == "pool_has_signals"
    assert [c.chunk_id for c in result.result.candidates] == [f"c{i}" for i in range(1, 21)]
    assert len(embeddings) == len(searches) == 1


def test_recovery_reuses_embedding_and_targets_only_missing_item(monkeypatch):
    env, embeddings, searches = mock_search(monkeypatch, missing=True)
    monkeypatch.setitem(config.RETRIEVAL["B_hybrid"], "adaptive_retrieval", True)
    result = run(env)
    assert result.recovery.reason == "candidate_signal_gain"
    assert result.recovery.missing_ids == ("R2",)
    assert searches == [QUERY, "resolution"]
    assert len(embeddings) == 1
    assert "extra" in [c.chunk_id for c in result.result.candidates]
    assert len(result.result.candidates) <= 20


@pytest.mark.parametrize("method", ["B_hybrid", "C_rerank"])
def test_answer_uses_adaptive_prefix_and_preserves_official_limits(monkeypatch, method):
    monkeypatch.setitem(config.RETRIEVAL["B_hybrid"], "adaptive_retrieval", True)
    monkeypatch.setitem(config.GENERATION, "max_context_chunks", 5)
    ids = [f"c{i}" for i in range(1, 21)]
    chunk = fixture_chunk("c7", "해상도 600 dpi")
    result = RetrievalResult(method=method, query=QUERY, filter_models=[MODEL],
                             candidates=[Candidate(chunk_id=cid, rank=i, score=1/i)
                                         for i, cid in enumerate(ids, 1)])
    search = base.SearchOutcome(result=result, context_decision=adaptive.ContextDecision(8, "test", ()))
    monkeypatch.setattr(base, "retrieve_detailed", lambda *a, **kw: search)
    got = []
    patch_chunk_index(monkeypatch, [chunk])
    monkeypatch.setattr(base, "get_chunks", lambda selected: got.extend(selected) or [chunk])
    monkeypatch.setattr(generation, "_call_llm", lambda _: generation.LlmReply("해상도 600 dpi [c7]", 10, 3))
    limits = []
    select = generation._select_context
    monkeypatch.setattr(generation, "_select_context", lambda chunks, limit: limits.append(limit) or select(chunks, limit))
    output = generation.answer(f"{MODEL} 해상도는?", config=method)
    # 후보 풀(CONTEXT_POOL)을 불러와 같은 본문을 건너뛰며 고르되, 생성 근거 수는 검색이 정한 8개
    assert got == ids[:max(generation.CONTEXT_POOL, 8)]
    assert limits == [8]
    assert output.status == Status.ANSWERED
    assert output.retrieved_chunk_ids == ids and len(output.citations) <= 5


def test_explicit_caller_model_scope_conflict_skips_adaptation(monkeypatch):
    env, embeddings, searches = mock_search(monkeypatch)
    monkeypatch.setitem(config.RETRIEVAL["B_hybrid"], "adaptive_retrieval", True)
    result = base.search_with(QUERY, method="B_hybrid", k=20, models=["MFC-T930DW"], **env)
    assert result.context_decision is None and result.recovery is None
    assert len(embeddings) == len(searches) == 1
