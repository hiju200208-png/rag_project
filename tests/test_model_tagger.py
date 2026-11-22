from src.data.model_tagger import applicable_models

INK = "MAN-INKJET-CVT830"
RELATED_337 = "DCP-T830DW/DCP-T835DW/MFC-T930DW/MFC-T935DW"


def test_no_scope_means_all_document_models():
    assert applicable_models(INK, None, None) == ["DCP-T530DW", "DCP-T730DW", "DCP-T830DW", "DCP-T835DW", "MFC-T930DW"]


def test_related_drops_out_of_scope_model():
    assert applicable_models(INK, RELATED_337, None) == ["DCP-T830DW", "DCP-T835DW", "MFC-T930DW"]


def test_inline_scope_narrows_further():
    assert applicable_models(INK, RELATED_337, None, "MFC-T930DW/MFC-T935DW") == ["MFC-T930DW"]


def test_out_of_scope_only_gives_empty():
    assert applicable_models(INK, None, "MFC-T935DW") == []