from hashlib import sha256
import sys

import pymupdf
import pytest

from src.common.config import DOC_INKJET, DOC_LASER
from src.common.schemas import Status
from src.generation import driver_saving_options as saving
from tests.test_generation_requested_source import chunk, run


MODELS = ["MFC-T930DW", "HL-L2464DW"]
Q = f"{MODELS[0]}와 {MODELS[1]}의 Windows 드라이버에서 소모품 절약 옵션명은 무엇인가요?"
SECTION = "인쇄 > 컴퓨터에서 인쇄(Windows) > 드라이버 설정 › 고급 탭"


def entry(doc, page, n, text, models, kind="procedure"):
    return chunk(f"{doc}#p{page}#{n:02}", text, models).model_copy(update={"section": SECTION, "chunk_type": kind})


HEADER = entry(DOC_INKJET, 12, 1, "4. 다른 인쇄 옵션 버튼 고급 색 설정 하프톤을 설정합니다.", MODELS[:1])
INK = entry(DOC_INKJET, 12, 2, "(DCP-T530DW) 고급 품질 설정 얼룩 감소 출력물의 번짐을 줄입니다. "
            "잉크 농도 감소 잉크를 절약하려면 이 기능을 선택합니다.", ["DCP-T530DW"], "text")
LASER = entry(DOC_LASER, 22, 1, "3. 토너 절약 모드 문서를 인쇄할 때 토너를 적게 사용하려면 이 기능을 선택합니다.",
              MODELS[1:])
BLOCKS = [(30, "4. 다른 인쇄 옵션 버튼"), (40, "고급 색 설정"), (52, "하프톤을 설정합니다."),
          (40, "(DCP-T530DW) 고급 품질 설정"), (52, "품질을 설정합니다."),
          (40, "얼룩 감소"), (52, "출력물의 번짐을 줄입니다."),
          (40, "잉크 농도 감소"), (52, "잉크를 절약하려면 이 기능을 선택합니다.")]


@pytest.fixture
def layout(monkeypatch, tmp_path):
    (tmp_path / "source.pdf").write_bytes(b"fixture")
    monkeypatch.setattr(saving, "ROOT", tmp_path)
    monkeypatch.setattr(saving, "metadata", lambda: {"documents": [
        {"document_id": DOC_INKJET, "version": INK.version, "source_url": INK.source_url,
         "local_file": "source.pdf", "sha256": "fixture hash"}]})
    blocks = list(BLOCKS)
    monkeypatch.setattr(saving, "_page_blocks", lambda *args: tuple(blocks))
    return blocks


def test_mixed_model_driver_answer_uses_only_verified_sibling(monkeypatch, layout):
    result = run(monkeypatch, Q, f"얼룩 감소 옵션을 사용합니다. [{HEADER.chunk_id}]",
                 [HEADER, LASER, INK], MODELS)
    assert result.status == Status.ANSWERED
    assert f"{MODELS[0]}의 Windows 드라이버 절약 옵션은 [잉크 농도 감소]" in result.answer
    assert f"{MODELS[1]}의 Windows 드라이버 절약 옵션은 [토너 절약 모드]" in result.answer
    assert {c.chunk_id for c in result.citations} == {INK.chunk_id, LASER.chunk_id}
    _, sources = saving.certify(Q, MODELS, [HEADER, LASER], [INK])
    assert "고급 품질" not in sources[0].text and sources[0].applicable_models == MODELS[:1]
    assert INK.applicable_models == ["DCP-T530DW"]


@pytest.mark.parametrize("index,block", [
    (3, (40, "(DCP-T530DW)")), (3, (40, "관련 모델: DCP-T530DW")), (7, (52, "잉크 농도 감소")),
    (7, (40, "(DCP-T530DW) 잉크 농도 감소")), (8, (40, "잉크를 절약하려면 이 기능을 선택합니다.")),
    (8, (52, "출력물의 번짐을 줄입니다.")), (5, (40, "잉크 농도 감소")),
])
def test_group_boundaries_scope_and_ambiguous_option_labels(layout, index, block):
    layout[index] = block
    assert saving.certify(Q, MODELS, [HEADER, LASER], [INK]) is None


def test_cross_edition_missing_file_and_other_models_cannot_supply_proof(layout, tmp_path):
    for delta in ({"version": "other"}, {"section": "Mac 드라이버"}, {"pdf_page": 13}):
        assert saving.certify(Q, MODELS, [HEADER, LASER], [INK.model_copy(update=delta)]) is None
    assert saving.certify(Q, MODELS, [HEADER, LASER.model_copy(update={"applicable_models": MODELS[:1]})], [INK]) is None
    (tmp_path / "source.pdf").unlink()
    assert saving.certify(Q, MODELS, [HEADER, LASER], [INK]) is None


@pytest.mark.parametrize("question", [
    Q.replace("절약", "얼룩 감소"), Q.replace("Windows", "macOS"), Q.replace("절약", "절약 해제"),
    Q + " 잉크 부족 표시를 무시해도 됩니까?", Q + " LCD 메뉴 언어는 어떻게 바꾸나요?",
])
def test_scope_does_not_consume_other_driver_tasks(question):
    assert not saving.requested(question, MODELS)


def test_pdf_layout_accepts_only_registered_content_hash(tmp_path):
    path = tmp_path / "driver.pdf"
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        page.insert_text((40, 80), "Heading")
        page.insert_text((52, 110), "Option description.")
        pdf.save(path)
    stat = path.stat()
    args = (1, stat.st_mtime_ns, stat.st_size)
    assert saving._page_blocks(path, "incorrect", *args) == ()
    assert saving._page_blocks(path, sha256(path.read_bytes()).hexdigest(), *args) == (
        (40, "Heading"), (52, "Option description."))


@pytest.fixture
def portable(monkeypatch, tmp_path):
    content = b"synthetic source PDF for the import-free path"
    digest = sha256(content).hexdigest()
    document = {"document_id": DOC_INKJET, "source_url": INK.source_url, "version": INK.version,
                "local_file": "manual.pdf", "sha256": digest}
    monkeypatch.setattr(saving, "ROOT", tmp_path)
    monkeypatch.setattr(saving, "metadata", lambda: {"documents": [document]})
    receipt = saving.evidence_fingerprint([HEADER, INK], {DOC_INKJET: digest},
                                          structure={"driver_option_page_layout": saving._REVIEWED_LAYOUT})
    monkeypatch.setattr(saving, "_REVIEWED_ROWS", receipt)
    monkeypatch.setitem(sys.modules, "pymupdf", None)
    return tmp_path / "manual.pdf", content, document


def test_reviewed_rows_without_pdf_or_renderer(portable):
    path, content, _ = portable
    remote = saving.certify(Q, MODELS, [HEADER, LASER], [INK])
    assert remote and remote[1][0].chunk_id == INK.chunk_id
    path.write_bytes(content)
    assert saving.certify(Q, MODELS, [HEADER, LASER], [INK]) == remote
    path.write_bytes(b"different present PDF; do not bypass even without the renderer")
    assert saving.certify(Q, MODELS, [HEADER, LASER], [INK]) is None


@pytest.mark.parametrize("bad_anchor,bad_row", [
    ({"text": HEADER.text + " changed parent"}, {}), ({"applicable_models": [*MODELS]}, {}),
    ({}, {"text": INK.text + " revised qualification"}), ({}, {"version": "2"}),
    ({}, {"applicable_models": MODELS[:1]}), ({}, {"chunk_id": f"{DOC_INKJET}#p12#03"}),
])
def test_review_receipt_binds_full_source_rows(portable, bad_anchor, bad_row):
    assert saving.certify(Q, MODELS, [HEADER.model_copy(update=bad_anchor), LASER],
                          [INK.model_copy(update=bad_row)]) is None


def test_review_receipt_rejects_new_pdf_or_geometry(portable, monkeypatch):
    _, _, doc = portable
    original = doc["sha256"]
    doc["sha256"] = "f" * 64
    assert saving.certify(Q, MODELS, [HEADER, LASER], [INK]) is None
    doc["sha256"] = original
    monkeypatch.setattr(saving, "_REVIEWED_LAYOUT", "0" * 64)
    assert saving.certify(Q, MODELS, [HEADER, LASER], [INK]) is None
