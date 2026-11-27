"""VERSION A combined candidate: original catalog remains independently recoverable."""
import json
from pathlib import Path

from src.data.day5_baseline import validate_catalog
from src.common.config import documents_for_model

ROOT=Path(__file__).resolve().parents[1]

def test_combined_catalog_preserves_four_document_baseline():
    active=json.loads((ROOT/"data/metadata.day5.baseline.json").read_bytes())
    draft=json.loads((ROOT/"data/metadata.json").read_bytes())
    notice=json.loads((ROOT/"data/notices/2026-11-27.json").read_bytes())
    old,added=validate_catalog(active,draft,notice)
    assert len(old)==4 and len(added)==2
    assert set(added)=={"BRO-INKJET-T830","BRO-LASER-L2805"}
    assert "BRO-INKJET-T830" in documents_for_model("DCP-T830DW","brochure",documents=draft["documents"])
    assert "BRO-INKJET-T830" not in documents_for_model("DCP-T530DW","brochure",documents=draft["documents"])
