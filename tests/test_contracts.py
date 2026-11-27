from src.api import to_runner
from src.common.config import metadata, target_model_codes
from src.common.schemas import AgentResult, Citation, Status


def test_metadata_ten_models_and_official_ids():
    assert len(target_model_codes()) == 10  # QSG가 같은 모델을 다시 적어도 중복 없이 10개
    assert [d["document_id"] for d in metadata()["documents"]] == [
        "MAN-INKJET-CVT830", "MAN-LASER-CVL2508", "QSG-INKJET-CVT830", "QSG-LASER-CVL2480",
        "BRO-INKJET-T830", "BRO-LASER-L2805"]  # Day-5 BROTHER10-PUBLIC-v3 (공지 #735)


def test_qsg_shares_manual_models_and_document_for_model_picks_manual():
    from src.common.config import document_for_model
    docs = {d["document_id"]: d for d in metadata()["documents"]}
    assert docs["QSG-INKJET-CVT830"]["target_models"] == docs["MAN-INKJET-CVT830"]["target_models"]
    assert docs["QSG-LASER-CVL2480"]["target_models"] == docs["MAN-LASER-CVL2508"]["target_models"]
    assert document_for_model("DCP-T830DW") == "MAN-INKJET-CVT830"
    assert document_for_model("MFC-L2885DW") == "MAN-LASER-CVL2508"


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
