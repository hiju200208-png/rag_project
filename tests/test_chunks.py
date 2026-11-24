"""실제 청크 회귀 테스트 (PR #2 리뷰 4번).

data/processed/chunks.jsonl이 있어야 돈다. PDF·청크는 저장소에 없으므로 없으면 건너뛴다.
만드는 법: python -m src.data.parse_pdf && python -m src.data.chunk
"""
import json
import re

import pytest

from src.common.config import PROCESSED_DIR, metadata, target_model_codes

CHUNKS = PROCESSED_DIR / "chunks.jsonl"
pytestmark = pytest.mark.skipif(not CHUNKS.exists(), reason="chunks.jsonl 없음 (parse_pdf → chunk 먼저 실행)")

INK, LASER = "MAN-INKJET-CVT830", "MAN-LASER-CVL2508"


@pytest.fixture(scope="module")
def chunks() -> list[dict]:
    with open(CHUNKS, encoding="utf-8") as f:
        return [json.loads(line) for line in f]


def on_page(chunks, doc, page):
    return [c for c in chunks if c["document_id"] == doc and c["pdf_page"] == page]


def text_on(chunks, doc, page):
    return "\n".join(c["text"] for c in on_page(chunks, doc, page))


# ---- 공통 메타데이터 (PR #1 리뷰 후속 2번)
def test_every_chunk_has_valid_models_and_page(chunks):
    targets = set(target_model_codes())
    pages = {d["document_id"]: d["pages"] for d in metadata()["documents"]}
    for c in chunks:
        assert c["applicable_models"], c["chunk_id"]
        assert set(c["applicable_models"]) <= targets, c["chunk_id"]
        assert 1 <= c["pdf_page"] <= pages[c["document_id"]], c["chunk_id"]


def test_chunk_ids_unique(chunks):
    ids = [c["chunk_id"] for c in chunks]
    assert len(ids) == len(set(ids))


def test_no_arrow_glyph_left(chunks):
    # 설명서의 화살표(→)가 PDF에서 "uu"로 추출됨. 본문·표 행 모두 바꿔야 함 (예: 레이저 443쪽 "uu 관련 정보")
    left = [c["chunk_id"] for c in chunks if re.search(r"(?<![A-Za-z])uu(?![A-Za-z])", c["text"])]
    assert not left, left[:5]


def test_chunk_id_format_matches_portal_example(chunks):
    # 포털 API 규격 v2 예시: "MAN-LASER-CVL2508#p622#01" (문서#p시작 쪽#순번)
    for c in chunks:
        m = re.fullmatch(r"((?:MAN|QSG)-[A-Z]+-[A-Z0-9]+)#p(\d+)#(\d{2,})", c["chunk_id"])
        assert m, c["chunk_id"]
        assert m.group(1) == c["document_id"] and int(m.group(2)) == c["pdf_page"], c["chunk_id"]


# ---- 한국어 공백 보존 (리뷰 3번)
def test_space_kept_at_line_break(chunks):
    text = text_on(chunks, INK, 14)
    assert "인쇄할 수 있습니다" in text
    assert "용지에 팩스를" in text
    assert "수있습니다" not in text


def test_split_word_rejoined(chunks):
    text = text_on(chunks, INK, 320)
    assert "걸린 용지를 제거합니다" in text
    assert "걸 린" not in text


# ---- 모델군 구간 (320 → 321쪽)
def test_model_group_boundary_on_inkjet_320_321(chunks):
    top = on_page(chunks, INK, 320)[0]
    assert top["applicable_models"] == ["DCP-T530DW", "DCP-T730DW"]
    condition = next(c for c in on_page(chunks, INK, 320) if "Paper Jam" in c["text"])
    assert condition["applicable_models"] == ["DCP-T830DW", "DCP-T835DW"]
    first_step = next(c for c in on_page(chunks, INK, 321) if "1. 전기 콘센트에서 제품의 플러그를 뽑습니다." in c["text"])
    assert first_step["applicable_models"] == ["DCP-T830DW", "DCP-T835DW"]


# ---- 범위 밖 모델 제외
def test_out_of_scope_models_never_tagged(chunks):
    out = {m for d in metadata()["documents"] for m in d["out_of_scope_models"]}
    assert not any(out & set(c["applicable_models"]) for c in chunks)


def test_laser_278_wireless_excludes_mfc_l2800dw(chunks):
    wireless = [c for c in on_page(chunks, LASER, 278) if "무선 네트워크 설정을 기록" in c["text"]]
    assert wireless and wireless[0]["applicable_models"] == ["HL-L2464DW", "DCP-L2605DW", "DCP-L2640DW", "MFC-L2805DW"]




# ---- 문단·단계 앞 괄호 모델 범위 (리뷰 1번, 잉크젯 337쪽)
def chunk_with(chunks, doc, page, phrase):
    found = [c for c in on_page(chunks, doc, page) if phrase in c["text"]]
    assert len(found) == 1, f"{page}쪽 '{phrase}' 청크 {len(found)}개"
    return found[0]


def test_inkjet_337_conditions_split_by_model(chunks):
    dcp = chunk_with(chunks, INK, 337, "다용도(MP) 용지함을 사용할 경우")
    assert dcp["applicable_models"] == ["DCP-T830DW", "DCP-T835DW"]
    mfc = chunk_with(chunks, INK, 337, "[내부/MP 용지걸림]")
    assert mfc["applicable_models"] == ["MFC-T930DW"]
    assert "다용도(MP) 용지함을 사용할 경우" not in mfc["text"]


def test_inkjet_337_fax_warning_only_for_mfc(chunks):
    warning = chunk_with(chunks, INK, 337, "다른 팩스 기기로 전송할")
    assert warning["applicable_models"] == ["MFC-T930DW"]
    assert warning["text"].startswith("[중요]")


def test_inkjet_337_common_steps_keep_all_related_models(chunks):
    step1 = chunk_with(chunks, INK, 337, "1. 전기 콘센트에서 제품의 플러그를 뽑습니다.")
    assert step1["applicable_models"] == ["DCP-T830DW", "DCP-T835DW", "MFC-T930DW"]
    step2 = chunk_with(chunks, INK, 337, "2. 다용도 용지함에 급지된 용지를 제거합니다.")
    assert step2["applicable_models"] == ["DCP-T830DW", "DCP-T835DW", "MFC-T930DW"]


def test_step_level_scope_on_inkjet_39(chunks):
    step5 = chunk_with(chunks, INK, 39, "5. (DCP-T530DW/")
    assert step5["applicable_models"] == ["DCP-T530DW", "DCP-T730DW"]
    step7 = chunk_with(chunks, INK, 39, "7. 인쇄면이 아래로")
    assert len(step7["applicable_models"]) == 5




# ---- 사양표·설정 테이블 행별 모델 (리뷰 2번)
def test_laser_622_memory_split_by_model(chunks):
    small = chunk_with(chunks, LASER, 622, "128 MB")
    large = chunk_with(chunks, LASER, 622, "256 MB")
    assert small["applicable_models"] == ["HL-L2464DW"]
    assert large["applicable_models"] == ["DCP-L2605DW", "DCP-L2640DW", "MFC-L2805DW", "MFC-L2885DW"]
    assert small["chunk_type"] == large["chunk_type"] == "table_row"


def test_laser_622_lcd_split_by_model(chunks):
    touch = chunk_with(chunks, LASER, 622, "2.7인치(67.5 mm) TFT 컬러 터치스크린 LCD")
    assert touch["applicable_models"] == ["MFC-L2885DW"]
    text_lcd = chunk_with(chunks, LASER, 622, "10자(2바이트) x 2줄")
    assert text_lcd["applicable_models"] == ["HL-L2464DW", "DCP-L2605DW", "DCP-L2640DW", "MFC-L2805DW"]


def test_laser_622_common_row_keeps_all_models(chunks):
    peak = chunk_with(chunks, LASER, 622, "약 920 W")
    assert len(peak["applicable_models"]) == 5


def test_fax_spec_only_for_mfc(chunks):
    assert chunk_with(chunks, INK, 460, "ITU-T 그룹 3")["applicable_models"] == ["MFC-T930DW"]
    assert chunk_with(chunks, LASER, 625, "33,600 bps")["applicable_models"] == ["MFC-L2805DW", "MFC-L2885DW"]


def test_laser_625_head_cell_inline_model_list(chunks):
    # 재리뷰: 머리 칸 "자동 양면 송신(MFC-L2885DW/MFC-L2880DW/MFC-L2880DWXL/MFC-L2920DW)" → 지정 모델 중 MFC-L2885DW만
    duplex_send = chunk_with(chunks, LASER, 625, "자동 양면 송신")
    assert duplex_send["applicable_models"] == ["MFC-L2885DW"]
    assert "가능 (ADF에서)" in duplex_send["text"]
    # 괄호가 다음 줄(값 열)로 넘어간 "양면 인쇄 수신(… MFC-L2880DW/" + "MFC-L2880DWXL/MFC-L2920DW)" → MFC 지정 2종
    duplex_recv = chunk_with(chunks, LASER, 625, "양면 인쇄 수신")
    assert duplex_recv["applicable_models"] == ["MFC-L2805DW", "MFC-L2885DW"]
    assert "MFC-L2880DWXL" not in duplex_recv["text"]  # 넘어간 모델 목록이 값으로 섞이지 않음


def test_inkjet_settings_table_row_scope(chunks):
    tray = [c for c in on_page(chunks, INK, 431) if "[Tray Setting (용지함 설정)]" in c["text"]]
    assert tray and all(c["applicable_models"] == ["DCP-T830DW", "DCP-T835DW"] for c in tray)


def test_table_scope_continues_to_next_page(chunks):
    # 459쪽 "(DCP-T530DW/…" → 460쪽 "DCP-T730DW/DCP-T735DW)"로 이어지는 수동 급지 슬롯 범위
    slot = [c for c in chunks if c["document_id"] == INK and c["pdf_page"] in (459, 460)
            and c["text"].startswith("용지 입력 › 수동 급지 슬롯")]
    assert {c["pdf_page"] for c in slot} == {459, 460}
    assert all(c["applicable_models"] == ["DCP-T530DW", "DCP-T730DW"] for c in slot)


def test_note_box_titles_are_not_sections(chunks):
    assert not any(c["section"].endswith(("> 참고", "> 경고")) for c in chunks)


def test_table_row_models_within_listed_models(chunks):
    import re

    for c in chunks:
        if c["chunk_type"] != "table_row":
            continue
        note = re.search(r"\(((?:(?:DCP|MFC|HL)-[A-Z0-9]+(?:, )?)+)\):", c["text"])
        if note:
            assert set(c["applicable_models"]) <= set(note.group(1).split(", ")), c["chunk_id"]