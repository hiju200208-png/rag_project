"""Runner evidence uses five distinct PDF pages; no external API.

공식 채점은 evidence 앞 5개를 문서·쪽 단위로 본다. 같은 쪽 청크가 여러 번 들어가면
뒤에 인용한 다른 쪽이 5칸 밖으로 밀려 근거 점수를 잃는다.
"""
import pytest

from src import api
from src.common import config
from src.common.schemas import (
    AgentResult,
    Candidate,
    Chunk,
    Citation,
    Metrics,
    RetrievalResult,
    Status,
    runner_citations,
)
from src.generation import answer as module
from tests.chunk_index import patch_chunk_index
from src.ops import request_log

DOC = "MAN-LASER-CVL2508"
MODEL = "MFC-L2885DW"
# 같은 쪽(p10, p12)을 두 청크가 인용하고, 서로 다른 쪽은 6개(p10~p15)
PAGES = [10, 10, 11, 12, 12, 13, 14, 15]


def cite(page: int, n: int, doc: str = DOC) -> Citation:
    return Citation(id=f"c{n}", chunk_id=f"{doc}#p{page}#{n:02d}", document_id=doc, pdf_page=page)


def answered(citations) -> AgentResult:
    return AgentResult(status=Status.ANSWERED, answer="근거가 있는 답변", citations=citations,
                       metrics=Metrics(input_tokens=20, output_tokens=7))


def test_runner_citations_skip_repeated_pages_and_fill_five():
    cited = [cite(page, i) for i, page in enumerate(PAGES, 1)]
    chosen = runner_citations(cited)
    assert [(c.document_id, c.pdf_page) for c in chosen] == [(DOC, p) for p in (10, 11, 12, 13, 14)]
    # 쪽마다 처음 인용한 청크를 쓴다
    assert [c.chunk_id for c in chosen][:3] == [f"{DOC}#p10#01", f"{DOC}#p11#03", f"{DOC}#p12#04"]


def test_same_page_number_in_different_documents_is_not_a_duplicate():
    cited = [cite(5, 1), cite(5, 2, "QSG-LASER-CVL2480"), cite(5, 3)]
    assert [(c.document_id, c.pdf_page) for c in runner_citations(cited)] == [
        (DOC, 5), ("QSG-LASER-CVL2480", 5)]


def test_runner_response_sends_five_distinct_pages():
    response = api.to_runner(answered([cite(page, i) for i, page in enumerate(PAGES, 1)]))
    assert [(e.document_id, e.pdf_page) for e in response.evidence] == [(DOC, p) for p in (10, 11, 12, 13, 14)]


@pytest.mark.parametrize("status", [Status.ANSWERED, Status.INSUFFICIENT_EVIDENCE])
def test_request_log_records_exactly_the_runner_evidence(status):
    result = answered([cite(page, i) for i, page in enumerate(PAGES, 1)]).model_copy(update={"status": status})
    record = request_log.build_record(question="질문", request_id="r1", commit="abc1234", http_status=200,
                                      result=result, grounding_failure=False, latency_ms=1.0)
    sent = api.to_runner(result).evidence
    assert record["evidence"] == [[e.document_id, e.pdf_page] for e in sent]
    # 청크 단위 진단용: 보낸 쪽(p10~p14)의 인용 청크는 같은 쪽 두 번째 청크까지 모두 남는다
    sent_pages = {(e.document_id, e.pdf_page) for e in sent}
    assert record["evidence_chunk_ids"] == [c.chunk_id for c in result.citations
                                            if (c.document_id, c.pdf_page) in sent_pages]
    assert len(record["evidence_chunk_ids"]) == (7 if status == Status.ANSWERED else 0)


def page_chunk(page: int, n: int) -> Chunk:
    return Chunk(chunk_id=f"{DOC}#p{page}#{n:02d}", document_id=DOC, applicable_models=[MODEL],
                 source_url="https://example.test/manual.pdf", title="레이저 설명서", section="제품 사양",
                 pdf_page=page, version="v1", collected_at="2026-11-22T00:00:00+09:00",
                 text=f"항목{n}의 값은 {100 + n} mm입니다.")


def test_answer_keeps_every_cited_chunk_on_the_first_five_pages(monkeypatch):
    from src.retrieval import base

    chunks = [page_chunk(page, i) for i, page in enumerate(PAGES, 1)]
    ids = [c.chunk_id for c in chunks]
    patch_chunk_index(monkeypatch, chunks)
    monkeypatch.setitem(config.GENERATION, "max_context_chunks", len(chunks))
    monkeypatch.setattr(base, "retrieve", lambda *a, **k: RetrievalResult(
        method="B_hybrid", query="q", filter_models=[MODEL],
        candidates=[Candidate(chunk_id=cid, rank=i, score=1 / i) for i, cid in enumerate(ids, 1)]))
    monkeypatch.setattr(base, "get_chunks", lambda got: list(chunks))
    reply = "\n".join(f"항목{i}의 값은 {100 + i} mm입니다. [{c.chunk_id}]" for i, c in enumerate(chunks, 1))
    monkeypatch.setattr(module, "_call_llm", lambda prompt: module.LlmReply(reply, 20, 7))

    result = module.answer(f"{MODEL}의 항목 값은?")

    assert result.status == Status.ANSWERED
    # 예전에는 청크 5개에서 잘라 p10·p11·p12만 남았다. 이제 서로 다른 쪽 5개(p10~p14)의 인용 청크가 모두 남는다.
    assert [c.chunk_id for c in result.citations] == ids[:7]
    assert [(e.document_id, e.pdf_page) for e in api.to_runner(result).evidence] == [
        (DOC, p) for p in (10, 11, 12, 13, 14)]
