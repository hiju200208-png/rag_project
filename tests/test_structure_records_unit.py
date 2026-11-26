"""구조 레코드 연결 규칙 — 합성 단위 테스트 (PDF · 청크 · 생성 파일 없이 실행).

#65 리뷰 반례: 다른 표의 각주 목록 재사용, 표 연속을 확인할 수 없는 다음 쪽 목록, 같은 y의 여러 칸,
각주 번호 · 본문 중복, 모델 전용 각주의 교집합 없음, 본문만 바뀐 청크(fingerprint).
"""
import json

import pytest

from src.data import structure_records as sr
from src.data.structure_records import PageData, link_document

DOC = "MAN-TEST"
A, B = "DCP-L2605DW", "MFC-L2885DW"


def chunk(cid, text, models=(A, B), ctype="table_row", page=1):
    return {"chunk_id": f"{DOC}#p{page}#{cid}", "document_id": DOC, "applicable_models": list(models),
            "chunk_type": ctype, "section": "부록 > 사양 › 테스트 표", "text": text, "pdf_page": page}


def by_page(*chunks):
    out = {}
    for c in chunks:
        out.setdefault((DOC, c["pdf_page"]), []).append(c)
    return out


def row(y, cell, markers, x=200.0):
    return {"y": y, "x": x, "cell": cell, "markers": markers}


def note(y, n, text):
    return {"y": y, "n": n, "text": text}


T1 = (80.0, 180.0)  # 행(y=100)이 있는 원문 표 영역


def cell_line(y, size=9.5, sup=False):
    return {"y": y, "size": size, "sup": sup}


def rows_of(records):
    return {r["record_id"]: r for r in records if r["content_type"] == "table_row"}


def test_same_page_row_links_its_footnote_list():
    page = PageData(marked=[row(100, "약 1,200페이지", [1])], blocks=[[note(200, 1, "ISO/IEC 19752 기준")]],
                    lines=[cell_line(100, sup=True), cell_line(150)], tables=[T1])
    recs, _ = link_document(DOC, {1: page}, by_page(chunk("01", "표준 토너 › 약 1,200페이지 1: A"),
                                                    chunk("02", "1 ISO/IEC 19752 기준", ctype="text")))
    r = rows_of(recs)[f"{DOC}#p1#01/L1"]
    assert r["verified"] and r["linked_record_ids"] == [f"{DOC}#p1#01/L1/fn1"]


def test_other_table_footnote_list_not_reused_when_text_in_between():
    # 표 1 행(각주 목록 없음) → 본문 제목(12.7pt) → 표 2 → 표 2 각주 목록: 표 1 행은 검증하지 않는다
    page = PageData(marked=[row(100, "60 g/m2", [1])], blocks=[[note(400, 1, "표 2의 각주입니다")]],
                    lines=[cell_line(100, sup=True), cell_line(250, size=12.7), cell_line(300)],
                    tables=[T1, (290.0, 380.0)])
    recs, _ = link_document(DOC, {1: page}, by_page(chunk("01", "무게: 60 g/m2 1"),
                                                    chunk("02", "1 표 2의 각주입니다", ctype="text")))
    r = rows_of(recs)[f"{DOC}#p1#01/L1"]
    assert not r["verified"] and "text_between_row_and_footnotes" in r["audit"]["problems"]


@pytest.mark.parametrize("next_lines,row_page_tail,ok", [
    ([], [], True),                                   # 다음 쪽 맨 위가 바로 각주 목록, 행 아래엔 쪽 번호뿐
    ([cell_line(40, size=10.0)], [], False),          # 다음 쪽 목록 위에 본문 → 연속 확인 불가
    ([], [cell_line(700, size=10.0)], False),         # 행 아래에 본문 → 표가 끝났을 수 있음
])
def test_next_page_footnotes_only_when_table_continuation_confirmed(next_lines, row_page_tail, ok):
    p1 = PageData(marked=[row(600, "약 3,000페이지", [1])], blocks=[],
                  lines=[cell_line(600, sup=True), cell_line(806, size=10.0), *row_page_tail], tables=[(560.0, 785.0)])
    p2 = PageData(blocks=[[note(60, 1, "A4/Letter 단면 페이지")]], lines=[*next_lines, cell_line(60, size=6.4)],
                  tables=[(120.0, 300.0)])
    recs, _ = link_document(DOC, {1: p1, 2: p2}, by_page(chunk("01", "대용량 › 약 3,000페이지 1: B"),
                                                         chunk("01", "1 A4/Letter 단면 페이지", ctype="text", page=2)))
    r = rows_of(recs)[f"{DOC}#p1#01/L1"]
    assert r["verified"] is ok
    if not ok:
        assert "next_page_not_continuation" in r["audit"]["problems"]


def test_two_marked_cells_on_same_y_are_kept_apart():
    # 같은 y에 위첨자 칸 둘 (서로 다른 열): (page, y, x) 키로 각각 대응
    page = PageData(marked=[row(100, "단면", [1], x=100), row(100, "양면", [2], x=300)],
                    blocks=[[note(200, 1, "단면 기준 측정"), note(212, 2, "양면 기준 측정")]],
                    lines=[cell_line(100, sup=True)], tables=[T1])
    recs, _ = link_document(DOC, {1: page}, by_page(chunk("01", "속도 › 단면 1: 30 ppm\n속도 › 양면 2: 15 ppm"),
                                                    chunk("02", "1 단면 기준 측정 2 양면 기준 측정", ctype="text")))
    rows = rows_of(recs)
    assert rows[f"{DOC}#p1#01/L1"]["linked_record_ids"] == [f"{DOC}#p1#01/L1/fn1"]
    assert rows[f"{DOC}#p1#01/L2"]["linked_record_ids"] == [f"{DOC}#p1#01/L2/fn2"]


def test_duplicate_footnote_number_in_list_is_not_linked():
    page = PageData(marked=[row(100, "약 1,200페이지", [1])],
                    blocks=[[note(200, 1, "첫 번째 각주 본문"), note(212, 1, "두 번째 같은 번호")]],
                    lines=[cell_line(100, sup=True)], tables=[T1])
    recs, _ = link_document(DOC, {1: page}, by_page(chunk("01", "토너 › 약 1,200페이지 1: A"),
                                                    chunk("02", "1 첫 번째 각주 본문 1 두 번째 같은 번호", ctype="text")))
    r = rows_of(recs)[f"{DOC}#p1#01/L1"]
    assert not r["verified"] and not r["linked_record_ids"] and "fn1_duplicate_number" in r["audit"]["problems"]


def test_footnote_text_in_two_chunks_is_ambiguous():
    page = PageData(marked=[row(100, "약 1,200페이지", [1])], blocks=[[note(200, 1, "ISO/IEC 19752 기준")]],
                    lines=[cell_line(100, sup=True)], tables=[T1])
    recs, _ = link_document(DOC, {1: page}, by_page(chunk("01", "토너 › 약 1,200페이지 1: A"),
                                                    chunk("02", "1 ISO/IEC 19752 기준", ctype="text"),
                                                    chunk("03", "참고: ISO/IEC 19752 기준", ctype="text")))
    r = rows_of(recs)[f"{DOC}#p1#01/L1"]
    assert not r["verified"] and "fn1_chunk_ambiguous" in r["audit"]["problems"]


@pytest.mark.parametrize("text,expect", [
    (f"{B}/MFC-L2880DW만 해당", [B]),            # 행 모델과 교집합 → 좁힘
    ("MFC-L2880DW/MFC-L2920DW만 해당", None),     # 지정 10개 밖 모델 전용 → 교집합 없음 → 연결 안 함 · 미검증
    ("ADF 모델만 해당", [A, B]),                  # 모델 코드 없는 조건 → 행 모델 그대로
])
def test_model_only_footnote_scope(text, expect):
    page = PageData(marked=[row(100, "양면 가능", [1])], blocks=[[note(200, 1, text)]], lines=[cell_line(100, sup=True)], tables=[T1])
    recs, _ = link_document(DOC, {1: page}, by_page(chunk("01", "자동 양면 › 양면 가능 1: 예"),
                                                    chunk("02", f"1 {text}", ctype="text")))
    r = rows_of(recs)[f"{DOC}#p1#01/L1"]
    if expect is None:
        assert not r["verified"] and not r["linked_record_ids"]
        assert "fn1_model_only_no_overlap" in r["audit"]["problems"]
    else:
        fn = next(x for x in recs if x["record_id"] == f"{DOC}#p1#01/L1/fn1")
        assert fn["applicable_models"] == expect and r["verified"]


def test_check_fails_when_chunk_text_changed_with_same_ids(tmp_path):
    # ID · 적용 모델이 같고 본문만 바뀐 청크 (#64 같은 변경) → 저장된 fingerprint와 달라 실패
    base = {"document_id": DOC, "applicable_models": [A], "source_url": "https://example.com", "title": "t",
            "section": "s", "pdf_page": 1, "pdf_page_end": None, "printed_page": "1", "version": "v",
            "collected_at": "2026-11-25", "chunk_type": "table_row", "product_line": "laser_mono"}
    chunks_path = tmp_path / "chunks.jsonl"
    chunks_path.write_text(json.dumps({**base, "chunk_id": f"{DOC}#p1#01", "text": "무게: 60 g/m2"}) + "\n",
                           encoding="utf-8")
    rec = {"record_id": f"{DOC}#p1#01/L1", "parent_chunk_id": f"{DOC}#p1#01", "applicable_models": [A],
           "linked_record_ids": []}
    out = tmp_path / "records.json"
    out.write_text(json.dumps({"chunks_fingerprint": sr.current_fingerprint(chunks_path), "records": [rec]}),
                   encoding="utf-8")
    assert sr.check(out, chunks_path) == 0
    chunks_path.write_text(json.dumps({**base, "chunk_id": f"{DOC}#p1#01", "text": "지원되는 문서 크기 › 무게: 60 g/m2"})
                           + "\n", encoding="utf-8")
    assert sr.check(out, chunks_path) == 1


# ---- #65 재리뷰 반례: 같은 표 소속을 원문 표 영역으로 적극 확인
def test_adjacent_table_footnotes_not_borrowed_without_text_between():
    # 표1(y 80~180) 행 y=100 · 9.5pt 표2 제목 y=250(또는 제목 없음) · 표2(y 240~380) 행 y=300 · 표2 각주1 y=400
    # 본문 크기 줄이 없어도, 각주 목록 앞에 표2가 시작하므로 표1 행은 검증하지 않는다
    page = PageData(marked=[row(100, "60 g/m2", [1])], blocks=[[note(400, 1, "표 2의 각주입니다")]],
                    lines=[cell_line(100, sup=True), cell_line(250), cell_line(300)],
                    tables=[T1, (240.0, 380.0)])
    recs, _ = link_document(DOC, {1: page}, by_page(chunk("01", "무게: 60 g/m2 1"),
                                                    chunk("02", "1 표 2의 각주입니다", ctype="text")))
    r = rows_of(recs)[f"{DOC}#p1#01/L1"]
    assert not r["verified"] and "footnote_list_not_right_after_row_table" in r["audit"]["problems"]


def test_row_outside_detected_tables_is_not_verified():
    page = PageData(marked=[row(100, "약 1,200페이지", [1])], blocks=[[note(200, 1, "ISO/IEC 19752 기준")]],
                    lines=[cell_line(100, sup=True)], tables=[])
    recs, _ = link_document(DOC, {1: page}, by_page(chunk("01", "표준 토너 › 약 1,200페이지 1: A"),
                                                    chunk("02", "1 ISO/IEC 19752 기준", ctype="text")))
    r = rows_of(recs)[f"{DOC}#p1#01/L1"]
    assert not r["verified"] and "row_table_not_detected" in r["audit"]["problems"]


@pytest.mark.parametrize("row_table,next_tables,ok", [
    ((560.0, 785.0), [(120.0, 300.0)], True),    # 행의 표가 쪽 끝까지, 다음 쪽 목록이 표들보다 위 (p630 → p631 모양)
    ((560.0, 650.0), [(120.0, 300.0)], False),   # 행의 표가 쪽 중간에서 끝남 (9.5pt 행만 이어져도) → 연속 아님
    ((560.0, 785.0), [(30.0, 50.0)], False),     # 다음 쪽 목록 위에 다른 표 → 그 표의 각주일 수 있음
])
def test_next_page_continuation_uses_table_regions(row_table, next_tables, ok):
    p1 = PageData(marked=[row(600, "약 3,000페이지", [1])], lines=[cell_line(600, sup=True), cell_line(700)],
                  tables=[row_table])
    p2 = PageData(blocks=[[note(60, 1, "A4/Letter 단면 페이지")]], lines=[cell_line(60, size=6.4)], tables=next_tables)
    recs, _ = link_document(DOC, {1: p1, 2: p2}, by_page(chunk("01", "대용량 › 약 3,000페이지 1: B"),
                                                         chunk("01", "1 A4/Letter 단면 페이지", ctype="text", page=2)))
    r = rows_of(recs)[f"{DOC}#p1#01/L1"]
    assert r["verified"] is ok
    if not ok:
        assert "next_page_not_continuation" in r["audit"]["problems"]


# ---- 여러 쪽 표 → 끝 쪽 각주 목록 (잉크젯 456 → 459쪽 일반 사양 모양)
def _span_pages(mid_pages, last_lines=(), last_tables=((214.0, 366.0),)):
    p1 = PageData(marked=[row(600, "약 0.10W", [1])], lines=[cell_line(600, sup=True)], tables=[(262.0, 786.0)])
    pages = {1: p1}
    for i, mid in enumerate(mid_pages, start=2):
        pages[i] = mid
    last = len(pages) + 1
    pages[last] = PageData(blocks=[[note(85, 1, "IEC 62301 기준으로 측정")]],
                           lines=[*last_lines, cell_line(85, size=6.4)], tables=list(last_tables))
    found = by_page(chunk("01", "소비 전력 › 전원 Off 1: 약 0.10W"),
                    chunk("01", "1 IEC 62301 기준으로 측정", ctype="text", page=last))
    return rows_of(link_document(DOC, pages, found)[0])[f"{DOC}#p1#01/L1"], last


def figure_page():  # 도해만 있는 사이 쪽: 괘선 표 · 본문 크기 줄 · 각주 목록 없음
    return PageData(marked=[row(50, "x", [9])], lines=[cell_line(300, size=7.0)])


def table_page(top=42.0, bottom=798.0):
    return PageData(marked=[row(50, "x", [9])], lines=[cell_line(400)], tables=[(top, bottom)])


@pytest.mark.parametrize("mids, last_lines, ok", [
    ([figure_page(), table_page()], [cell_line(46), cell_line(58)], True),   # 456 → 457(도해) → 458(표) → 459, 목록 위엔 넘어온 표 칸 줄만
    ([table_page()], [], True),                                              # 사이 쪽 하나
    ([figure_page(), table_page()], [cell_line(60, size=12.5)], False),     # 목록 위에 제목(본문 크기) → 다른 내용
    ([PageData(lines=[cell_line(300, size=12.5)])], [], False),             # 사이 쪽에 새 제목
    ([table_page(bottom=500.0)], [], False),                                 # 사이 쪽 표가 쪽 중간에서 끝남
    ([table_page(top=300.0)], [], False),                                    # 사이 쪽 표가 쪽 위에서 시작하지 않음
])
def test_multi_page_table_links_footnotes_only_when_every_page_continues(mids, last_lines, ok):
    r, _ = _span_pages(mids, last_lines)
    assert r["verified"] is ok, r["audit"]["problems"]
    if ok:
        assert r["linked_record_ids"] == [f"{DOC}#p1#01/L1/fn1"]
    else:
        assert "next_page_not_continuation" in r["audit"]["problems"]


def test_multi_page_stops_at_max_span():
    # 각주 목록이 MAX_SPAN_PAGES쪽보다 멀리 있으면 연결 후보도 만들지 않고 건너뛴다
    p1 = PageData(marked=[row(600, "약 0.10W", [1])], lines=[cell_line(600, sup=True)], tables=[(262.0, 786.0)])
    pages = {1: p1, **{i: figure_page() for i in range(2, 2 + sr.MAX_SPAN_PAGES)}}
    pages[2 + sr.MAX_SPAN_PAGES] = PageData(blocks=[[note(85, 1, "IEC 62301 기준으로 측정")]], lines=[cell_line(85, size=6.4)])
    recs, skipped = link_document(DOC, pages, by_page(chunk("01", "전원 Off 1: 약 0.10W")))
    assert f"{DOC}#p1#01/L1" not in rows_of(recs)
    assert {"page": 1, "reason": "no_footnote_block"}.items() <= next(s for s in skipped if s["cell"] == "약 0.10W").items()


def test_footnote_list_continues_when_numbers_follow_after_long_note():
    blocks = sr._blocks([note(85, 1, "a"), note(97, 2, "b"), note(109, 3, "긴 각주"), note(142, 4, "d"),
                         note(400, 1, "다른 목록")])
    assert [[n["n"] for n in b] for b in blocks] == [[1, 2, 3, 4], [1]]
    assert [[n["n"] for n in b] for b in sr._blocks([note(85, 1, "a"), note(140, 3, "b")])] == [[1], [3]]


@pytest.mark.parametrize("line, expected", [
    ("소비 전력 2 (A): 복사 3: 약 16W 전원 Off 4 5: 약 0.10W", "소비 전력 2 (A): 복사: 약 16W 전원 Off: 약 0.10W"),
    ("길이 1: 210 - 355.6mm", "길이: 210 - 355.6mm"),
    ("25 °C에서 약 490 W", "25 °C에서 약 490 W"),
    ("최대 20매 용지: 80gsm", "최대 20매 용지: 80gsm"),
])
def test_drop_markers_only_before_colon(line, expected):
    assert sr._drop_markers(line) == expected


def test_cell_text_without_superscript_matches_chunk_line_with_marker():
    page = PageData(marked=[row(100, "복사: 약 16W", [3])], blocks=[[note(200, 3, "ISO/IEC 24712 패턴 사용")]],
                    lines=[cell_line(100, sup=True)], tables=[T1])
    recs, _ = link_document(DOC, {1: page}, by_page(chunk("01", "소비 전력 › 복사 3: 약 16W"),
                                                    chunk("02", "3 ISO/IEC 24712 패턴 사용", ctype="text")))
    r = rows_of(recs)[f"{DOC}#p1#01/L1"]
    assert r["verified"] and r["audit"]["chunk_line"] == "소비 전력 › 복사 3: 약 16W"  # 저장은 원문 그대로


def test_footnote_in_chunk_of_other_model_group_is_not_linked():
    # 공통 각주가 다른 모델군 청크에 섞인 경우 (G02 사례 5): 행 모델 A가 각주 청크(B 전용)에 없으면 연결 안 함
    page = PageData(marked=[row(100, "전원 Off: 약 0.15W", [4])], blocks=[[note(200, 4, "IEC 62301 기준으로 측정")]],
                    lines=[cell_line(100, sup=True)], tables=[T1])
    recs, _ = link_document(DOC, {1: page}, by_page(chunk("01", "전원 Off 4: 약 0.15W", models=(A,)),
                                                    chunk("02", "4 IEC 62301 기준으로 측정", models=(B,), ctype="text")))
    r = rows_of(recs)[f"{DOC}#p1#01/L1"]
    assert not r["verified"] and r["linked_record_ids"] == []
    assert "fn4_footnote_chunk_models_differ" in r["audit"]["problems"]


def test_footnote_with_two_model_groups_split_across_chunks_is_named():
    text = f"({A}) 단면 인쇄 기준입니다. ({B}) ADF 기준입니다."
    page = PageData(marked=[row(100, "복사: 약 16W", [3])], blocks=[[note(200, 3, text)]],
                    lines=[cell_line(100, sup=True)], tables=[T1])
    recs, _ = link_document(DOC, {1: page}, by_page(chunk("01", "복사 3: 약 16W"),
                                                    chunk("02", f"3 ({A}) 단면 인쇄 기준입니다.", ctype="text"),
                                                    chunk("03", f"({B}) ADF 기준입니다.", ctype="text")))
    r = rows_of(recs)[f"{DOC}#p1#01/L1"]
    assert not r["verified"] and "fn3_model_split_across_chunks" in r["audit"]["problems"]


# ---- 단위 지수 위첨자 (g/m², mm²)는 각주 번호가 아니다 (#65 재검증: 레이저 624 · 625쪽 m²의 2가 각주 2로 연결됨)
def span(x0, x1, text, sup=False, size=9.5):
    return {"bbox": (x0, 0.0, x1, 10.0), "text": text, "flags": 1 if sup else 0, "size": size}


@pytest.mark.parametrize("prev_text, sup_text, gap, exponent", [
    ("용지: 80 g/m", "2", 0.0, True),        # 624쪽 ADF 권장 용지
    ("60 - 163 g/m", "2", 0.0, True),        # 625쪽 표준 용지함
    ("환경에서는 80 g/m", "2 ", 0.0, True),   # 각주 본문 안 (뒤 공백)
    ("면적 10 cm", "2", 0.2, True),
    ("부피 1 m", "3", 0.0, True),
    ("용지 출력", " 2", 0.0, False),          # 625쪽 진짜 각주 2: 앞에 공백
    ("60 - 163 g/m", "1", 0.0, False),        # 1은 지수가 아님
    ("60 - 163 g/m", "2", 3.2, False),        # 떨어져 있으면 각주
    ("Program", "2", 0.0, False),             # 단위가 아닌 m으로 끝남
    ("음압 ", "2", 0.0, False),
])
def test_unit_exponent_is_told_apart_from_footnote_marker(prev_text, sup_text, gap, exponent):
    prev = span(0.0, 50.0, prev_text)
    sup = span(50.0 + gap, 54.0 + gap, sup_text, sup=True, size=7.6)
    assert sr._is_unit_exponent(prev, sup) is exponent
    out = sr._unit_exponents([prev, sup])
    assert out[1]["text"] == sup_text                       # 글자는 그대로 (청크 본문도 "g/m2")
    assert bool(out[1]["flags"] & 1) is (not exponent)       # 지수면 위첨자 표시만 뗀다


class FakePage:
    def __init__(self, lines):
        self._lines = lines

    def get_text(self, kind):
        return {"blocks": [{"lines": [{"spans": spans} for spans in self._lines]}]}

    def find_tables(self):
        return type("T", (), {"tables": []})()


def test_extract_page_keeps_real_footnote_after_unit_exponent():
    # 625쪽 표준 용지함: "60 - 163 g/m" + 지수 2(붙음) + 각주 1(3.2pt 떨어짐) → 각주 표시는 1만
    page = FakePage([[span(326, 380, "60 - 163 g/m"), span(380, 384, "2", sup=True, size=7.6),
                      span(387.2, 391, "1", sup=True, size=7.6)],
                     [span(326, 380, "용지: 80 g/m"), span(380, 384, "2", sup=True, size=7.6)],
                     [span(100, 140, "용지 출력"), span(140, 144, " 2", sup=True, size=7.6)]])
    data = sr.extract_page(page)
    assert sorted((m["cell"], m["markers"]) for m in data.marked) == [("60 - 163 g/m2", [1]), ("용지 출력", [2])]
    # 지수만 있던 줄("용지: 80 g/m2")은 각주 표시 칸이 아니다


# ---- 11/26 강 심화 055 · 057: 나뉜 행 · 칸 이름과 값이 한 줄인 칸
TARGETS = {"DCP-T530DW", "DCP-T730DW", "DCP-T830DW", "DCP-T835DW", "MFC-T930DW"}  # 대상 밖 T735 · T935는 투영에서 빠짐
def _one_note_page(cell):
    return PageData(marked=[row(100, cell, [1])], blocks=[[note(200, 1, "297mm보다 큰 문서는 한 장씩")]],
                    lines=[cell_line(100, sup=True), cell_line(150)], tables=[T1])


def test_one_pdf_cell_split_into_model_group_lines_links_every_line():
    # 잉크젯 459쪽 "ADF 길이 1" 칸 하나 → 청크 T730 줄(#07) · T830 줄(#08): 둘 다 같은 각주에 연결 · 검증
    recs, _ = link_document(DOC, {1: _one_note_page("ADF 길이")}, by_page(
        chunk("07", "문서 크기 › ADF 길이 1 (DCP-T730DW, DCP-T735DW): 210 - 355.6mm", models=("DCP-T730DW",)),
        chunk("08", "문서 크기 › ADF 길이 1 (DCP-T830DW, MFC-T930DW): 148 - 355.6mm",
              models=("DCP-T830DW", "MFC-T930DW")),
        chunk("10", "1 297mm보다 큰 문서는 한 장씩", ctype="text",
              models=("DCP-T730DW", "DCP-T830DW", "MFC-T930DW"))), TARGETS)
    rows = rows_of(recs)
    for cid in ("07", "08"):
        r = rows[f"{DOC}#p1#{cid}/L1"]
        assert r["verified"] and r["linked_record_ids"] == [f"{DOC}#p1#{cid}/L1/fn1"]


@pytest.mark.parametrize("lines", [
    # 모델 목록 괄호가 없는 줄: 같은 글자가 다른 행에 또 나온 것 → 나뉜 행으로 보지 않는다
    ["문서 크기 › ADF 길이 1: 210mm", "스캔 › ADF 길이: 148mm"],
    # 괄호를 뺀 이름이 다름
    ["ADF 길이 1 (DCP-T730DW): 210mm", "ADF 길이 최대 (DCP-T830DW): 148mm"],
    # 모델이 겹침: 같은 모델의 두 줄은 다른 행
    ["ADF 길이 1 (DCP-T830DW): 210mm", "ADF 길이 1 (DCP-T830DW): 148mm"],
])
def test_split_row_needs_model_list_same_label_disjoint_models(lines):
    cand = [({"applicable_models": ["DCP-T830DW" if "T830" in ln else "DCP-T730DW"]}, 0, ln) for ln in lines]
    assert not sr._split_row(cand)


def test_cell_with_label_and_value_on_one_pdf_line_matches_chunk_line_with_colon():
    # 레이저 626쪽 "첫 복사본 출력 시간 1 23 °C 에서 10초 미만": PDF 칸 글자에 콜론이 없다
    recs, _ = link_document(DOC, {1: _one_note_page("첫 복사본 출력 시간23 °C 에서 10초 미만")}, by_page(
        chunk("13", "복사본 정렬: 예\n첫 복사본 출력 시간 1: 23 °C 에서 10초 미만"),
        chunk("14", "1 297mm보다 큰 문서는 한 장씩", ctype="text")))
    r = rows_of(recs)[f"{DOC}#p1#13/L2"]
    assert r["verified"] and r["linked_record_ids"] == [f"{DOC}#p1#13/L2/fn1"]


def test_colon_free_match_is_fallback_only():
    # 원래 방식으로 후보가 있으면 콜론을 뺀 비교로 넓히지 않는다 (순서 대응이 깨져 다른 줄에 붙는 것 방지)
    recs, _ = link_document(DOC, {1: _one_note_page("복사")}, by_page(
        chunk("01", "복사 1: 약 16W\n복사:속도 빠름"),
        chunk("02", "1 297mm보다 큰 문서는 한 장씩", ctype="text")))
    assert set(rows_of(recs)) == {f"{DOC}#p1#01/L1"}


def _split(lines, sections=None):
    """(줄, 적용 모델) → _split_row 후보."""
    sections = sections or ["부록 > 사양 › 문서 크기 사양"] * len(lines)
    return [({"applicable_models": list(models), "section": sec}, 0, ln)
            for (ln, models), sec in zip(lines, sections)]


T730_LINE = "ADF 길이 1 (DCP-T730DW, DCP-T735DW): 210mm"
T830_LINE = "ADF 길이 1 (DCP-T830DW, MFC-T930DW, MFC-T935DW): 148mm"


def test_split_row_projects_bracket_models_onto_targets():
    assert sr._split_row(_split([(T730_LINE, ["DCP-T730DW"]), (T830_LINE, ["DCP-T830DW", "MFC-T930DW"])]), TARGETS)


@pytest.mark.parametrize("lines,sections", [
    # 괄호 모델과 적용 모델이 뒤바뀜 (#88 리뷰 P1 반례)
    ([(T730_LINE, ["DCP-T830DW", "MFC-T930DW"]), (T830_LINE, ["DCP-T730DW"])], None),
    # 적용 모델이 비어 있음
    ([(T730_LINE, []), (T830_LINE, ["DCP-T830DW", "MFC-T930DW"])], None),
    # 괄호가 대상 밖 모델뿐 (투영하면 빈 집합)
    ([("ADF 길이 1 (DCP-T735DW): 210mm", []), (T830_LINE, ["DCP-T830DW", "MFC-T930DW"])], None),
    # 같은 이름 · 다른 절의 표 행
    ([(T730_LINE, ["DCP-T730DW"]), (T830_LINE, ["DCP-T830DW", "MFC-T930DW"])],
     ["부록 > 사양 › 문서 크기 사양", "부록 > 사양 › 스캐너 사양"]),
])
def test_split_row_rejects_model_mismatch_empty_and_other_section(lines, sections):
    assert not sr._split_row(_split(lines, sections), TARGETS)


@pytest.mark.parametrize("line,key", [
    ("첫 복사본 출력 시간 1: 23 °C 에서 10초 미만", "첫복사본출력시간23°C에서10초미만"),
    ("비율: 1:2", "비율1:2"),          # 값 안의 콜론은 유지 (#88 리뷰 P2 반례)
    ("시각 3: 10:30", "시각10:30"),
    ("콜론 없는 줄", "콜론없는줄"),
])
def test_line_key_drops_only_first_separator_colon(line, key):
    assert sr._line_key(line) == key
    assert sr._line_key("비율: 1:2") != sr._line_key("비율12")
