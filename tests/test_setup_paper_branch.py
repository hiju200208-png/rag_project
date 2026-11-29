import pytest

from src.common.config import ROOT, metadata
from src.common.schemas import Candidate, RetrievalResult, Status
from src.generation import answer
from src.generation import setup_paper_branch as branch
from src.retrieval import base
from tests.chunk_index import patch_chunk_index
from tests.test_generation_number_forms import chunk, scripted

MODELS = ["DCP-T830DW", "MFC-T930DW"]
DOCS = {d["document_id"]: d for d in metadata()["documents"]}
QSG = DOCS["QSG-INKJET-CVT830"]
BRO = DOCS["BRO-INKJET-T830"]
QUESTION = (f"{MODELS[0]}와 {MODELS[1]}의 브로슈어에서 제품 폭·깊이·높이는 같은가요? "
            "초기 설치 시 용지함에 일반 A4 용지를 넣는 분기 번호도 같은가요?")
STEP = "b 용지함에 일반 A4 용지 넣기"


def source(doc, page, seq, models, text, section, kind):
    return chunk(f"{doc['document_id']}#p{page}#{seq}", text, models).model_copy(update={
        "source_url": doc["source_url"], "version": doc["version"], "section": section, "chunk_type": kind,
    })


def fixtures():
    rows = [source(BRO, 7, f"{i:02}", [m], f"제품 크기: {i}mm x 2mm x 3mm (4kg)",
                   "제품 브로슈어 사양표 > 크기 › 제품 크기", "table_row") for i, m in enumerate(MODELS, 1)]
    anchor = source(QSG, 1, "03", MODELS, " / ".join(MODELS), "빠른 설정 가이드 > " + STEP, "text")
    return [*rows, anchor]


def test_original_diagram_arrows_bind_models_on_page_one_and_distinct_destination_pages():
    path = ROOT / QSG["local_file"]
    if not path.exists():
        pytest.skip("official QSG unavailable")
    args = (path, path.stat().st_mtime_ns, QSG["sha256"], tuple(QSG["target_models"]))
    arrows = branch._arrows(*args)
    resolved = {model: (a["label"], a["reference_page"], a["pdf_page"])
                for a in arrows for model in a["models"] if a["step"] == STEP}
    assert resolved["DCP-T530DW"] == ("2-A", 1, 1)
    assert resolved[MODELS[0]] == resolved[MODELS[1]] == ("2-B", 1, 2)
    assert not branch._arrows(path, args[1], "0" * 64, args[-1])


@pytest.fixture
def arrows(tmp_path, monkeypatch):
    path = tmp_path / QSG["local_file"]
    path.parent.mkdir(parents=True)
    path.touch()
    monkeypatch.setattr(branch, "ROOT", tmp_path)
    data = [{"label": "3-C", "reference_page": 1, "pdf_page": 2, "step": STEP, "models": [MODELS[0]]},
            {"label": "4-A", "reference_page": 1, "pdf_page": 3, "step": STEP, "models": [MODELS[1]]}]
    monkeypatch.setattr(branch, "_arrows", lambda *args: data)
    return data


def test_branch_and_dimensions_use_each_model_value_and_citation(monkeypatch, arrows):
    rows = fixtures()
    patch_chunk_index(monkeypatch, rows)
    monkeypatch.setattr(base, "retrieve", lambda *a, **kw: RetrievalResult(
        method="B_hybrid", query=QUESTION, filter_models=MODELS, candidates=[
            Candidate(chunk_id=c.chunk_id, rank=i, score=1/i) for i,c in enumerate(rows, 1)]))
    calls = scripted(monkeypatch, answer.LlmReply(f"분기를 확인할 수 없습니다. [{rows[-1].chunk_id}]", 10, 5))
    result = answer.answer(QUESTION)
    assert result.status == Status.ANSWERED and len(calls) == 1
    assert "1 × 2 × 3 mm" in result.answer and "2 × 2 × 3 mm" in result.answer and "다릅니다" in result.answer
    assert f"{MODELS[0]}는 3-C, {MODELS[1]}는 4-A" in result.answer
    assert {c.chunk_id for c in result.citations} == {row.chunk_id for row in rows}
    arrows[1]["label"] = arrows[0]["label"]
    assert "두 모델 모두 3-C" in branch.compare(QUESTION, MODELS, rows)


def test_unresolved_or_conflicting_model_page_branch_and_additional_question_fall_through(arrows):
    rows = fixtures()
    for change in ({"pdf_page": 2}, {"version": "other"}, {"applicable_models": MODELS[:1]},
                   {"section": "빠른 설정 가이드 > 다른 단계"}, {"text": MODELS[-1]}):
        assert branch.compare(QUESTION, MODELS, rows[:-1] + [rows[-1].model_copy(update=change)]) is None
    assert branch.compare(QUESTION + " 설치 공간도 비교해 주세요.", MODELS, rows) is None
    assert branch.compare(QUESTION.replace("일반 A4", "봉투"), MODELS, rows) is None
    assert branch.compare(QUESTION, MODELS, rows[1:]) is None
    assert branch.compare(QUESTION, MODELS, rows + [rows[0]]) is None
    arrows.append({**arrows[0], "label": "5-B"})
    assert branch.compare(QUESTION, MODELS, rows) is None
