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

# ---- 레이저 627쪽 표 머리 칸 분리 (PR #2 승인 리뷰 후속 P1)
def by_id(chunks, chunk_id):
    return next(c for c in chunks if c["chunk_id"] == chunk_id)


def test_laser_627_resolution_row_not_merged_with_print_speed(chunks):
    res = by_id(chunks, "MAN-LASER-CVL2508#p627#06")
    assert res["text"] == "Resolution(해상도): 1200 x 1200 dpi 이하"


@pytest.mark.parametrize("chunk_id, models, value", [
    ("MAN-LASER-CVL2508#p627#07", ["HL-L2464DW"], "분당 최대 28페이지(A4 크기)"),
    ("MAN-LASER-CVL2508#p627#08", ["DCP-L2605DW"], "분당 최대 30페이지(A4 크기)"),
    ("MAN-LASER-CVL2508#p627#09", ["DCP-L2640DW", "MFC-L2805DW", "MFC-L2885DW"], "분당 최대 34페이지(A4 크기)"),
])
def test_laser_627_single_sided_speed_rows(chunks, chunk_id, models, value):
    # 자체 CP02: 단면 인쇄 속도. "인쇄 속도 › 단면 인쇄", 각주 번호(1 2 / 3)는 칸 이름에 남긴다
    c = by_id(chunks, chunk_id)
    assert c["text"].startswith("인쇄 속도 1 2 › 단면 인쇄 3 (")
    assert c["applicable_models"] == models and value in c["text"]
    assert "Resolution" not in c["text"] and "•" not in c["text"]


@pytest.mark.parametrize("chunk_id, models", [
    ("MAN-LASER-CVL2508#p627#10", ["HL-L2464DW", "DCP-L2605DW"]),
    ("MAN-LASER-CVL2508#p627#11", ["DCP-L2640DW", "MFC-L2805DW", "MFC-L2885DW"]),
])
def test_laser_627_duplex_speed_is_sibling_of_single_sided(chunks, chunk_id, models):
    # 양면 인쇄는 단면 인쇄 아래가 아니라 같은 "인쇄 속도" 아래의 세부 항목
    c = by_id(chunks, chunk_id)
    assert c["text"].startswith("인쇄 속도 1 2 › 양면 인쇄 (")
    assert c["applicable_models"] == models


def test_laser_627_speed_footnotes_kept(chunks):
    note = by_id(chunks, "MAN-LASER-CVL2508#p627#13")["text"]
    assert "3 이러한 인쇄 속도는 단면 인쇄용이며 ISO/IEC 24734" in note


def test_laser_627_wired_lan_excludes_hl_l2464dw(chunks):
    # 공식 DEV-06: 유선 LAN 적용 모델 목록에 HL-L2464DW가 없음 → 미지원
    lan = by_id(chunks, "MAN-LASER-CVL2508#p627#15")
    assert "10Base-T/100Base-TX" in lan["text"]
    assert "MFC-L2805DW" in lan["applicable_models"] and "HL-L2464DW" not in lan["applicable_models"]


def test_laser_626_copy_resolution_and_first_copy_time_separate(chunks):
    copy = text_on(chunks, LASER, 626)
    assert "해상도: 최대 600 x 600 dpi" in copy
    assert "첫 복사본 출력 시간 1: 23 °C 에서 10초 미만" in copy
    assert "Resolution(해상도) 2: 최대 1200 x 1200 dpi(스캐너 유리에서)" in copy
    assert "용지 부족 수신 (MFC-L2800DW, MFC-L2805DW, MFC-L2820DW): 최대 400페이지" in copy


def test_laser_625_output_trays_are_siblings(chunks):
    out = text_on(chunks, LASER, 625)
    assert "용지 출력 2 › 페이스다운 배지용지함: 최대 120매" in out
    assert "용지 출력 2 › 페이스업 배지용지함: 1매" in out


@pytest.mark.parametrize("page, needle, models", [
    (622, "피크", None),                         # 공식 DEV-03 피크 소비 전력 920 W
    (623, "11.4 kg", ["DCP-L2640DW"]),           # 공식 DEV-07 중량
    (625, "207.4 mm", None),                     # 공식 DEV-08 팩스 인쇄 너비
])
def test_official_dev_evidence_pages_unchanged(chunks, page, needle, models):
    hits = [c for c in on_page(chunks, LASER, page) if needle in c["text"]]
    assert hits, (page, needle)
    if models is not None:
        assert any(c["applicable_models"] == models for c in hits)


# ---- 글자 간격으로 표 칸 나누기 (자체 사양셋 SPEC-05 · 06 정답 행)
@pytest.mark.parametrize("doc, page, needle", [
    (INK, 462, "자동 양면 인쇄 › 용지 크기: A4, Letter, Executive, A5"),   # SPEC-05
    (LASER, 625, "용지함 (표준) › 최대 용지 용량: 일반 용지(80 g/m2) 최대 250매"),  # SPEC-06
    (INK, 460, "용지 부족 수신: 최대 170매"),
    (INK, 459, "문서 크기 › ADF 너비: 139.7 - 215.9mm"),
    (LASER, 624, "문서 크기 › 스캐너 유리 길이: 최대 300 mm"),
    (LASER, 625, "수동 급지 슬롯 › 용지 유형: 일반 용지"),
])
def test_table_cells_split_by_character_gap(chunks, doc, page, needle):
    assert needle in text_on(chunks, doc, page)


# ---- 절차 안 괄호 하위 단계 · 그림 이름표 (11/24 Day-2 비교 질문 보류 원인)
@pytest.mark.parametrize("page,needle", [
    (53, "원하는 용지함 옵션"),  # "c." 다음 줄의 "(DCP-T830DW/DCP-T835DW) 원하는 용지함 옵션"
    (55, "[Tray Setting (용지함 설정)]"),  # "b. (DCP-T830DW/DCP-T835DW) [Tray Setting]"
])
def test_inline_scoped_substep_stays_in_procedure(chunks, page, needle):
    dcp = [c for c in on_page(chunks, INK, page) if "DCP-T530DW" in c["applicable_models"]
           and c["chunk_type"] == "procedure"]
    assert len(dcp) == 1, [c["chunk_id"] for c in dcp]
    text = dcp[0]["text"]
    assert "1. 메뉴" in text and "(DCP-T830DW/DCP-T835DW)" in text and needle in text
    assert "3. 중지/나가기" in text
    # 괄호 하위 단계만 따로 떨어진 청크가 없어야 한다
    assert not [c for c in on_page(chunks, INK, page) if c["applicable_models"] == ["DCP-T830DW", "DCP-T835DW"]]


@pytest.mark.parametrize("page,model", [(155, "DCP-T835DW"), (156, "MFC-T930DW")])
def test_figure_labels_not_table_rows(chunks, page, model):
    # 그림 이름표 "2 in 1 ID(세로) / 2 in 1 ID(가로)"를 표로 떼지 않아 1단계와 나머지 단계가 한 청크
    rows = on_page(chunks, INK, page)
    assert not [c for c in rows if c["chunk_type"] == "table_row"]
    steps = [c for c in rows if model in c["applicable_models"] and c["chunk_type"] == "procedure"]
    assert len(steps) == 1
    assert "1. ID 카드면이 아래로" in steps[0]["text"] and "5. 흑백 시작" in steps[0]["text"]


# ---- 표 안 국가 · 지역 제목 (11/25 Day-3 STRUCTURE: 적용 조건 유지)
@pytest.mark.parametrize("value,region,absent", [
    ("약 700페이지", "호주 및 뉴질랜드의 경우", "기타 국가의 경우"),      # 호주 · 뉴질랜드 전용 인박스 토너
    ("(인도, 한국 및 필리핀 제외)", "기타 국가의 경우", "호주 및 뉴질랜드의 경우"),
])
def test_laser_630_supply_rows_keep_region_caption(chunks, value, region, absent):
    rows = [line for c in on_page(chunks, LASER, 630) if c["chunk_type"] == "table_row"
            for line in c["text"].splitlines() if value in line]
    assert rows and all(line.startswith(f"{region} › ") for line in rows)
    assert not any(absent in line.split(" › ")[0] for line in rows)


def test_laser_630_region_tables_are_separate_chunks(chunks):
    # 두 지역 표가 한 청크에 섞이지 않는다 (청크마다 지역 제목 하나)
    for c in on_page(chunks, LASER, 630):
        if c["chunk_type"] == "table_row":
            heads = {line.split(" › ")[0] for line in c["text"].splitlines()}
            assert len(heads & {"호주 및 뉴질랜드의 경우", "기타 국가의 경우"}) == 1, c["chunk_id"]


# ---- 표 바로 위 제목 줄 (11/25: Day-2 ADF 평량 문항 — 제목이 앞 글에만 있어 표 행이 검색에서 밀림)
@pytest.mark.parametrize("doc,page,needle", [
    (LASER, 52, "무게:: 60 에서 105 g/m²"),   # ADF
    (LASER, 54, "무게:: 최대 2 kg"),          # 스캐너 유리
    (INK, 66, "무게:: 최대 2kg"),
])
def test_table_rows_keep_title_above_table(chunks, doc, page, needle):
    rows = [line for c in on_page(chunks, doc, page) if c["chunk_type"] == "table_row"
            for line in c["text"].splitlines() if needle in line]
    assert rows and all(line.startswith("지원되는 문서 크기 › ") for line in rows)


# ---- 표 행이 다음 쪽으로 넘어가면 넘어간 값은 그 쪽을 근거 쪽으로 (11/25 G03 사례 6 · 8: 근거 점수 = document_id + pdf_page)
@pytest.mark.parametrize("doc,needle,page,absent_page", [
    (INK, "(MFC-T930DW, MFC-T935DW): 전원 Off 4 5: 약 0.10W", 457, 456),  # MFC-T930DW 소비 전력: 복사 · 대기 · 절전은 456, 전원 Off는 457 맨 위
    (INK, "용지: 80gsm", 459, 458),                      # ADF 최대 20매(458) / 80gsm(459)
    (LASER, "25 °C에서 약 490 W", 623, 622),            # 평균 복사 소비 전력: 모델 목록은 622 맨 아래, 값은 623 맨 위
])
def test_table_value_cites_page_where_value_is(chunks, doc, needle, page, absent_page):
    hits = [c for c in chunks if c["document_id"] == doc and c["chunk_type"] == "table_row" and needle in c["text"]]
    assert hits and all(c["pdf_page"] == page for c in hits), [(c["chunk_id"], c["pdf_page"]) for c in hits]
    assert not any(needle in c["text"] for c in on_page(chunks, doc, absent_page))


# ---- 괄호 모델 범위는 그 문단 · 그 각주까지 (잉크젯 459 · 462쪽): 공통 각주 · 아래 표가 앞 모델 범위에 딸려 가지 않음
ALL_INK = {"DCP-T530DW", "DCP-T730DW", "DCP-T830DW", "DCP-T835DW", "MFC-T930DW"}


@pytest.mark.parametrize("doc,page,needle,models", [
    (INK, 459, "IEC 62301 Edition 2.0", ALL_INK),                    # 공통 각주 4 (각주 3의 T730 이후 범위에 딸려 가던 것)
    (INK, 459, "(DCP-T530DW/DCP-T535DW/DCP-T536DW) 단면 인쇄", {"DCP-T530DW"}),  # 각주 3의 모델군별 조각은 그대로
    (INK, 462, "네트워크 보안(무선)", ALL_INK),                       # 글머리표 "(MFC-T930DW/…)" 범위가 표로 새던 것
    (INK, 462, "네트워크 보안(유선)", {"DCP-T830DW", "DCP-T835DW", "MFC-T930DW"}),  # 원문 행 아래 범위 줄
    (INK, 462, "Wi-Fi Direct는 WPA2-PSK(AES)만", ALL_INK),
])
def test_inline_model_scope_ends_at_footnote_and_table(chunks, doc, page, needle, models):
    hits = [c for c in on_page(chunks, doc, page) if needle in c["text"]]
    assert len(hits) == 1, [c["chunk_id"] for c in hits]
    assert set(hits[0]["applicable_models"]) == models, hits[0]["applicable_models"]


# ---- 문제 해결 장 표 (DEEP-083 원문 대조: 행 섞임 · 쪽 넘김 행 제목 · 청크 경계 빈 키 · 팩스 전용 모델)
HEADER_WORDS = r"(문제|제안|오류 메시지|원인|조치|인터페이스|잘못된 인쇄 품질 예|권장 사항|확인)"


def test_no_troubleshoot_header_rows_or_empty_keys(chunks):
    for c in chunks:
        for line in c["text"].split("\n"):
            assert not line.startswith(":"), (c["chunk_id"], line[:60])
            if c["chunk_type"] == "table_row":
                key = line.partition(": ")[0]
                # 키 끝이 머리글 단어 ("복사 문제 › 문제: 제안 …", 레이저 500쪽)도 포함
                assert not re.fullmatch(rf"(.* › )?{HEADER_WORDS}( › {HEADER_WORDS})*", key), (c["chunk_id"], line[:60])
                assert not re.match(rf"(.* › )?{HEADER_WORDS}( {HEADER_WORDS})+( |$)", line), (c["chunk_id"], line[:60])


@pytest.mark.parametrize("doc,page,title,action,absent", [
    (INK, 350, "수신 시 검은색 선.: 발신자의 스캐너가 더러울 수 있습니다.", None, "상대방에게 팩스를 다시"),
    (LASER, 482, "수신 시 검은색 세로 줄: 코로나 와이어가 더러울 수 있습니다.", "발신자의 스캐너가 더러울 수", "상대방에게"),
    (INK, 350, "진한 농도로 인쇄됨 / 가로 줄무늬 / 맨 위쪽과 아래쪽 문장 잘림 / 선 누락: 일반적으로",
     "상대방에게 팩스를 다시 보내라고 요청하십시오.", "발신자의 스캐너"),
])
def test_received_fax_rows_not_mixed(chunks, doc, page, title, action, absent):
    rows_ = [line for line in text_on(chunks, doc, page).split("\n") if line.startswith(title)]
    assert len(rows_) == 1, rows_
    assert action is None or action in rows_[0]
    assert absent not in rows_[0]


def test_continued_fax_receive_row_keeps_title(chunks):
    first = on_page(chunks, INK, 353)[0]
    assert first["text"].startswith("팩스를 수신할 수 없습니다.: • 송신 메시지 시작 후 5초")
    assert first["text"].index("• 말하는 내용을 20초로") < first["text"].index("4. 자동 응답기가")


def test_fax_only_print_table_is_mfc_only(chunks):
    for c in on_page(chunks, INK, 350):
        assert c["applicable_models"] == ["MFC-T930DW"], c["chunk_id"]


def test_print_quality_figure_text_dropped(chunks):
    for page in range(475, 480):
        assert "ABCDEFGH" not in text_on(chunks, LASER, page)
    assert "페이지 전체에 검은색 토너 표시가 나타남: • 레이저 프린터용 라벨" in text_on(chunks, LASER, 477)


def test_error_table_sub_row_keeps_model_scope(chunks):
    hits = [c for c in on_page(chunks, INK, 299) if "수동 급지 슬롯의 가운데에 들어가지" in c["text"]]
    assert len(hits) == 1
    assert hits[0]["applicable_models"] == ["DCP-T530DW", "DCP-T730DW"]
    assert "원인: 용지가 수동 급지 슬롯의 가운데에 들어가지 않았습니다. / 조치: 용지를 꺼냈다가" in hits[0]["text"]


def test_gold_fax_send_rows_unchanged(chunks):
    by_id = {c["chunk_id"]: c for c in chunks}
    assert by_id[f"{INK}#p353#02"]["text"].startswith("팩스를 송신할 수 없습니다.: 모든 회선 코드 연결을 점검합니다.")
    assert by_id[f"{INK}#p353#03"]["text"].startswith("팩스 송신 시 검은색 세로줄이 나타납니다.: 송신하는 팩스에")


@pytest.mark.parametrize("needle,table", [
    ("팩스 송신 시 검은색 세로줄이 나타납니다.:", "팩스 송신"),
    ("수신 시 검은색 세로 줄:", "수신한 팩스 인쇄"),
    ("팩스를 수신할 수 없습니다.:", "팩스 수신"),
    ("단일 회선에서 기능을 사용자 지정합니다.:", "수신 전화 처리"),
])
def test_laser_fax_tables_keep_table_title_in_section(chunks, needle, table):
    # 레이저 480~482쪽 표 제목은 본문 크기 줄이라 소제목으로 잡히지 않았다 (송신 표 행과 수신 표 행 구분)
    hits = [c for c in chunks if c["document_id"] == LASER and 480 <= c["pdf_page"] <= 482 and needle in c["text"]]
    assert hits and all(c["section"].endswith(f" › {table}") for c in hits), [(c["chunk_id"], c["section"]) for c in hits]


def test_narrow_left_column_rows_split(chunks):
    # 왼쪽 열 폭 52pt(레이저 480쪽) · 89pt(잉크젯 311쪽) 표도 행마다 나뉜다
    assert "\n단일 회선에서 기능을 사용자 지정합니다.: 단일 회선에" in text_on(chunks, LASER, 480)
    assert "[연결 오류 03]: 원인: • 네트워크나 서버 설정이 올바르지 않습니다." in text_on(chunks, INK, 311)
