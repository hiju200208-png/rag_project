import hashlib

import pymupdf
import pytest

from src.data import brochure_tables


def _pdf(tmp_path):
    """Synthetic two-page PDF with right-aligned model and joined value columns."""
    doc = pymupdf.open()
    for page_number in (1, 2):
        page = doc.new_page(width=280, height=170)
        xs = [10, 72, 170, 260]
        for y in (23, 39, 54, 70):
            for left, right in zip(xs, xs[1:]):
                page.draw_line((left, y), (right, y))
        for top, bottom, inner in [(23, 39, [72]), (39, 54, [72, 170]), (54, 70, [72, 170])]:
            for x in inner:
                page.draw_line((x, top), (x, bottom))
        page.insert_text((81, 20), "A-1000", fontsize=8)
        page.insert_text((178, 20), "B-2000", fontsize=8)
        page.insert_text((12, 33), "Memory", fontsize=8)
        page.insert_text((90, 33), "256 MB", fontsize=8)
        page.insert_text((12, 49), "Rate", fontsize=8)
        if page_number == 2:
            page.insert_text((33, 47), "(i)", fontsize=4)
        page.insert_text((80, 49), "34 ppm", fontsize=8)
        page.insert_text((178, 49), "99 ppm", fontsize=8)
        page.insert_text((12, 64), "Tray", fontsize=8)
        page.insert_text((80, 64), "150", fontsize=8)
        page.insert_text((178, 64), "700", fontsize=8)
        if page_number == 1:
            page.insert_text((12, 88), "(i)", fontsize=4)
            page.insert_text((20, 89), "Standard XYZ", fontsize=8)
    path = tmp_path / "BRO-FIXTURE.pdf"
    doc.save(path)
    doc.close()
    return dict(document_id="BRO-FIXTURE", file=path.name, sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                pages=2, version="v1", added="2026-11-27", product_line="inkjet", models=["A-1000"],
                out_of_scope_models_in_doc=["B-2000"], url="https://example.test")


def test_physical_grid_model_column_and_cross_page_marker(tmp_path):
    doc = _pdf(tmp_path)
    rows, links = brochure_tables.read_pdf(tmp_path, doc)
    by_id = {c.chunk_id: c for c in rows}
    assert all(c.applicable_models == ["A-1000"] for c in rows)
    assert all("99 ppm" not in c.text and "700" not in c.text for c in rows)
    shared = next(c for c in rows if "Memory" in c.text)
    assert "256 MB" in shared.text
    rate = next(c for c in rows if c.pdf_page == 2 and c.text.startswith("Rate"))
    note, = links[rate.chunk_id]
    assert "34 ppm" in rate.text
    assert by_id[note].pdf_page == 1 and "Standard XYZ" in by_id[note].text
    with pytest.raises(ValueError, match="SHA-256"):
        brochure_tables.read_pdf(tmp_path, {**doc, "sha256": "0" * 64})
