import json
from types import SimpleNamespace as NS

from src import api
from src.common import usage_audit
from src.common.schemas import AgentResult, Candidate, Chunk, InvokeRequest, Metrics, RetrievalResult, Status
from src.generation import answer as gen
from src.ops import request_log
from src.ops.usage_audit_check import verify
from src.retrieval import embedding, rerank
from tests.chunk_index import patch_chunk_index


def test_api_and_all_sdk_boundaries_use_same_journal(monkeypatch, tmp_path):
    path = tmp_path / "agent.jsonl"
    monkeypatch.setattr(request_log, "LOG_PATH", path)
    monkeypatch.setattr(api, "git_short_sha", lambda: "c78aafe")

    def llm_client(text, n, m):
        resp = NS(usage=NS(prompt_tokens=n, completion_tokens=m, total_tokens=n + m),
                  choices=[NS(message=NS(content=text))], _request_id=f"req-{n}")
        return NS(chat=NS(completions=NS(create=lambda **kw: resp)))

    def fake_answer(_):
        resp = NS(usage=NS(prompt_tokens=5, total_tokens=5), data=[NS(index=0, embedding=[1.0])])
        embedding.embed_with(NS(embeddings=NS(create=lambda **kw: resp)), ["test"])
        rerank.openai_llm("test", client=llm_client('{"1": 5}', 20, 4))
        gen._call_llm("test", client=llm_client("test answer", 10, 3))
        return AgentResult(status=Status.INSUFFICIENT_EVIDENCE, answer="No evidence",
                           metrics=Metrics(input_tokens=30, output_tokens=7))

    monkeypatch.setattr(gen, "answer", fake_answer)
    result = api.invoke(InvokeRequest(question="audit test", request_id="runner-a"))
    assert result.usage.total_tokens == 37
    journal = [json.loads(line) for line in (tmp_path / "usage_audit.jsonl").read_text(encoding="utf-8").splitlines()]
    api_rows = request_log.load(path)
    assert verify(journal, api_rows)["results"] == {"verified": 1}
    assert [r["stage"] for r in journal if r["event"] == "call_finished"] == ["embedding", "rerank", "generation"]
    assert journal[-1]["embedding_total_tokens"] == 5


def test_generation_retry_phases_preserve_provider_usage(monkeypatch, tmp_path):
    from src.retrieval import base

    cid = "MAN-LASER-CVL2508#p622#02"
    source = Chunk(
        chunk_id=cid, document_id="MAN-LASER-CVL2508",
        applicable_models=["MFC-L2885DW"], source_url="https://example.test/manual.pdf",
        title="레이저 설명서", section="제품 사양", pdf_page=622,
        version="v1", collected_at="2026-11-22T00:00:00+09:00",
        text="MFC-L2885DW의 LCD는 2.7인치 TFT 컬러 터치스크린입니다.",
    )
    found = RetrievalResult(
        method="B_hybrid", query="MFC-L2885DW LCD 크기는?",
        filter_models=["MFC-L2885DW"],
        candidates=[Candidate(chunk_id=cid, rank=1, score=1.0)],
    )
    monkeypatch.setattr(base, "retrieve", lambda *a, **kw: found)
    patch_chunk_index(monkeypatch, [source])

    scenarios = [
        (["2.7인치입니다. [" + cid + "]"], ["initial"]),
        (["", "2.7인치입니다. [" + cid + "]"], ["initial", "empty_retry"]),
        (["99인치입니다. [" + cid + "]", "2.7인치입니다. [" + cid + "]"],
         ["initial", "grounding_retry"]),
    ]
    for index, (answers, expected_phases) in enumerate(scenarios):
        pending = list(answers)

        def create(*, _pending=pending, _index=index, **kwargs):
            text = _pending.pop(0)
            return NS(
                usage=NS(prompt_tokens=10, completion_tokens=3, total_tokens=13),
                choices=[NS(message=NS(content=text), finish_reason="stop")],
                _request_id=f"req-{_index}-{len(_pending)}",
            )

        monkeypatch.setattr(gen, "_client", lambda: NS(chat=NS(completions=NS(create=create))))
        path = tmp_path / f"usage-{index}.jsonl"
        with usage_audit.capture(f"runner-{index}", path=path) as audit:
            result = gen.answer("MFC-L2885DW LCD 크기는?", config="B_hybrid")
            audit.reconcile(result.metrics.input_tokens, result.metrics.output_tokens)
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
        calls = [row for row in rows if row["event"] == "call_finished"]
        assert result.status == Status.ANSWERED
        assert [row["phase"] for row in calls] == expected_phases
        assert all(row["raw_usage"]["total_tokens"] == 13 for row in calls)
        assert rows[-1]["audit_complete"] is True
        assert rows[-1]["llm_totals_match"] is True
