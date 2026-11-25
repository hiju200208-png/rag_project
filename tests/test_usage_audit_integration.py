import json
from types import SimpleNamespace as NS

from src import api
from src.common.schemas import AgentResult, InvokeRequest, Metrics, Status
from src.generation import answer as gen
from src.ops import request_log
from src.ops.usage_audit_check import verify
from src.retrieval import embedding, rerank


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
