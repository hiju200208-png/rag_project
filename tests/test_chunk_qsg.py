"""빠른 설정 가이드(QSG) 청킹 (src/data/chunk_qsg.py).

앞부분은 PDF 없이 도는 규칙 테스트, 뒷부분은 data/raw의 QSG PDF가 있을 때만 도는 실제 쪽 회귀 테스트.
(PDF는 저장소에 없다: python -m src.ops.prepare_server 또는 공지 URL에서 받는다)
"""
import pytest

from src.common.config import ROOT, metadata
from src.data import chunk_qsg as Q

DCP = {"DCP-T530DW", "DCP-T730DW", "DCP-T830DW", "DCP-T835DW"}


def row(text, x0, y0, page=1, col=0, size=9.0, y1=None):
    return {"text": text, "x0": x0, "x1": x0 + 100, "y0": y0, "y1": y1 or y0 + 10, "size": size,
            "font": "MalgunGothic", "pdf_page": page, "col": col}


# ---- 규칙 (PDF 없이)
def test_model_list_scope_ends_at_big_gap_and_carries_over_column():
    rows = [row("공통 문장입니다.", 51, 400),
            row("DCP-T530DW / DCP-T730DW", 51, 447), row("1. 제품으로 이동합니다.", 51, 470),
            row("2. OK를 누릅니다.", 289, 30, col=1),  # 다음 단으로 넘어가도 같은 구간 (왼쪽 끝 기준을 새로 잡음)
            row("3. 선택합니다.", 289, 45, col=1),
            row("다시 공통 문장입니다.", 289, 140, col=1)]  # 40pt 넘게 떨어짐 → 단계 공통
    blocks = Q._blocks_columns(rows)
    assert [(b[1] and sorted(b[1]), [r["text"][:2] for r in b[2]]) for b in blocks] == [
        (None, ["공통"]), (["DCP-T530DW", "DCP-T730DW"], ["1.", "2.", "3."]), (None, ["다시"])]


def test_model_list_scope_ends_when_line_starts_further_left():
    rows = [row("MFC-T930DW / MFC-T935DW", 51, 296), row("1. 패널에서 누릅니다.", 51, 321),
            row("무선 설정에 성공하면 연결됨이 표시됩니다.", 28, 345)]
    blocks = Q._blocks_columns(rows)
    assert blocks[0][1] == {"MFC-T930DW", "MFC-T935DW"} and blocks[1][1] is None


def test_group_labels_take_only_their_band():
    groups = {"LCD": ["HL-L2464DW", "DCP-L2605DW", "DCP-L2640DW", "MFC-L2805DW"], "터치스크린": ["MFC-L2885DW"]}
    rows = [row("LCD 모델의 경우:", 23, 76), row("터치스크린 모델의 경우:", 193, 76),
            row("1. 메뉴를 누릅니다.", 23, 87), row("1. 사용하는 언어를 누릅니다.", 193, 90),
            row("• LCD DCP 모델의 경우:", 428, 120), row("문자를 선택합니다:", 428, 131),
            row("양쪽 공통 문장입니다.", 420, 160)]
    out = {name: (sorted(models) if models else None, [r["text"] for r in rs]) for name, models, rs in Q._blocks_grid(rows, groups)}
    assert out["LCD 모델의 경우"] == (sorted(groups["LCD"]), ["1. 메뉴를 누릅니다."])
    assert out["터치스크린 모델의 경우"] == (["MFC-L2885DW"], ["1. 사용하는 언어를 누릅니다."])
    assert out["LCD DCP 모델의 경우"][0] == ["DCP-L2605DW", "DCP-L2640DW"]
    assert out[None][1] == ["양쪽 공통 문장입니다."]  # 띠 밖(x 420 < 428-5)은 공통


def test_title_scope_by_codes_or_family():
    targets = ["HL-L2464DW", "DCP-L2605DW", "DCP-L2640DW", "MFC-L2805DW", "MFC-L2885DW"]
    assert Q._scope_of_title("6 전화선 연결 (MFC 모델의 경우)", targets) == {"MFC-L2805DW", "MFC-L2885DW"}
    assert Q._scope_of_title("c 전화선 코드 연결 (MFC-T930DW / MFC-T935DW)", []) == {"MFC-T930DW", "MFC-T935DW"}
    assert Q._scope_of_title("8 수동 무선 설정 (무선 모델)", targets) is None


# ---- 실제 PDF
DOCS = {d["document_id"]: d for d in metadata()["documents"] if d.get("kind") == "qsg"}
needs_pdf = pytest.mark.skipif(not all((ROOT / d["local_file"]).exists() for d in DOCS.values()),
                               reason="QSG PDF 없음 (data/raw)")


@pytest.fixture(scope="module")
def chunks():
    return {doc: Q.build(meta) for doc, meta in DOCS.items()}


def find(chunks, doc, page, phrase):
    hits = [c for c in chunks[doc] if c.pdf_page == page and phrase in c.text]
    assert hits, f"{doc} p{page}에 '{phrase}' 없음"
    return hits


@needs_pdf
def test_ids_pages_models_valid(chunks):
    for doc, cs in chunks.items():
        targets = DOCS[doc]["target_models"]
        assert len({c.chunk_id for c in cs}) == len(cs)
        for c in cs:
            assert 1 <= c.pdf_page <= DOCS[doc]["pages"] and c.applicable_models
            assert set(c.applicable_models) <= set(targets), c.chunk_id
            assert c.section.startswith("빠른 설정 가이드")


@needs_pdf
def test_inkjet_steps_and_scopes(chunks):
    ink = "QSG-INKJET-CVT830"
    assert {c.section.split(" > ")[1][0] for c in chunks[ink] if " > " in c.section} == set("abcdefghijklm")
    assert find(chunks, ink, 2, "LINE이 표시된 콘센트")[0].applicable_models == ["MFC-T930DW"]  # c 단계 제목
    assert find(chunks, ink, 5, "펌웨어 업데이트 정보 화면")[0].applicable_models == ["MFC-T930DW"]  # "…모델만"
    assert set(find(chunks, ink, 3, "Set up using LCD")[0].applicable_models) == DCP
    assert find(chunks, ink, 3, "QR 코드 화면")[0].applicable_models == ["MFC-T930DW"]
    assert set(find(chunks, ink, 7, "Find Network")[0].applicable_models) == DCP  # m: 6쪽 1단계 → 7쪽 2~4단계
    assert len(find(chunks, ink, 7, "[Connected (연결됨)]")[0].applicable_models) == 5  # 구간 끝 → 공통
    assert find(chunks, ink, 6, "제품 측면에서 올바른 포트")[0].applicable_models == ["DCP-T530DW", "DCP-T730DW"]
    assert "Pwd" in find(chunks, ink, 6, "기본 암호")[0].text
    assert find(chunks, ink, 4, "초기 잉크 시스템 청소")[0].printed_page == "4"


@needs_pdf
def test_inkjet_columns_not_merged_and_cover_models_dropped(chunks):
    ink = "QSG-INKJET-CVT830"
    assert not any("m 수동 무선 설정" in c.text for c in chunks[ink])  # 6쪽 왼쪽 단 끝과 붙지 않는다
    assert not any("DCP-T536DW / DCP-T730DW / DCP-T735DW" in c.text for c in chunks[ink] if c.pdf_page == 1
                   and c.section == "빠른 설정 가이드")


@needs_pdf
def test_laser_lcd_and_touchscreen_branches(chunks):
    las = "QSG-LASER-CVL2480"
    lcd = ["HL-L2464DW", "DCP-L2605DW", "DCP-L2640DW", "MFC-L2805DW"]
    assert find(chunks, las, 2, "메뉴 (Menu)를 누릅니다.")[0].applicable_models == lcd
    touch = find(chunks, las, 2, "[모든 설정]")[0]
    assert touch.applicable_models == ["MFC-L2885DW"] and "1. 사용하는 언어를 누릅니다." in touch.text
    assert find(chunks, las, 2, "[WLAN(Wi-Fi)]")[0].applicable_models == lcd
    assert find(chunks, las, 2, "팩스 기능을 사용하지 않을 경우")[0].applicable_models == ["MFC-L2805DW", "MFC-L2885DW"]
    assert find(chunks, las, 2, "다음 문자 중 하나를 선택")[0].applicable_models == ["DCP-L2605DW", "DCP-L2640DW"]
    assert len(find(chunks, las, 2, "SSID (네트워크 이름)를 선택하고")[0].applicable_models) == 5  # 오른쪽 공통 열
    assert len(find(chunks, las, 1, "주황색 부품")[0].applicable_models) == 5
