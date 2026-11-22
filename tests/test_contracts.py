from src.api import to_runner
from src.common.config import metadata, target_model_codes
from src.common.schemas import AgentResult, Citation, Status


def test_metadata_ten_models_and_official_ids():
    assert len(target_model_codes()) == 10
    assert [d["document_id"] for d in metadata()["documents"]] == ["MAN-INKJET-CVT830", "MAN-LASER-CVL2508"]


def test_runner_abstain_has_empty_evidence():
    r = AgentResult(status=Status.INSUFFICIENT_EVIDENCE,
                    citations=[Citation(id="c1", chunk_id="x", document_id="MAN-INKJET-CVT830", pdf_page=1)])
    out = to_runner(r)
    assert out.abstained and out.evidence == [] and out.answer


def test_runner_answer_keeps_pdf_page():
    r = AgentResult(status=Status.UNSUPPORTED_CONFIRMED, answer="DCP-T830DW는 팩스를 지원하지 않아요.",
                    citations=[Citation(id="c1", chunk_id="inkjet_0014", document_id="MAN-INKJET-CVT830", pdf_page=14)])
    out = to_runner(r)
    assert not out.abstained and out.evidence[0].pdf_page == 14
