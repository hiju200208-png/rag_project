"""BM25 · 토크나이저 · 청크 저장소 단위 테스트. tests/fixtures의 가짜 청크 20개만 쓴다 (API 비용 0, 실제 PDF 불필요)."""
from __future__ import annotations

from pathlib import Path

import pytest

from src.common.errors import RetrievalError
from src.retrieval.bm25 import BM25Index
from src.retrieval.corpus import ChunkStore, load_chunks
from src.retrieval.tokenizer import tokenize

FIXTURE = Path(__file__).parent / "fixtures" / "chunks_fixture.jsonl"


@pytest.fixture(scope="module")
def store() -> ChunkStore:
    return ChunkStore.from_file(FIXTURE)


@pytest.fixture(scope="module")
def index(store) -> BM25Index:
    return BM25Index.build(store.all())


def ids(hits):
    return [i for i, _ in hits]


# --- 토크나이저 ---
def test_model_code_kept_as_one_token():
    toks = tokenize("DCP-T830DW에서 용지가 걸렸어요")
    assert "dcpt830dw" in toks
    assert "dcp" not in toks and "dw" not in toks  # 쪼개진 조각이 남지 않음


@pytest.mark.parametrize("q", ["DCP-T830DW는 팩스가 되나요?", "MFC-L2805DW랑 MFC-L2885DW 화면"])
def test_particle_after_code_not_misread(q):
    """코드를 지운 자리의 조사 '는'이 동사 '늘다'로 분석되던 문제."""
    toks = tokenize(q)
    assert "늘" not in toks and "modelcode" not in toks


@pytest.mark.parametrize("q", ["DCP-T830DW","dcp t830dw", "DCPT830DW", "DCP T830DW"])
def test_model_code_spelling_variants(q):
    assert tokenize(q) == ["dcpt830dw"]


def test_long_code_not_truncated():
    assert tokenize("MFC-L2880DWXL 토너")[0] == "mfcl2880dwxl"


def test_two_codes_both_kept():
    toks = tokenize("DCP-T830DW vs DCP-T835DW 차이")
    assert "dcpt830dw" in toks and "dcpt835dw" in toks


def test_numbers_and_english_terms():
    toks = tokenize("팩스 속도 33,600 bps, LCD에 Paper Jam")
    assert {"33600", "bps", "lcd", "paper", "jam", "팩스"} <= set(toks)


def test_empty_text():
    assert tokenize("") == [] and tokenize("   ") == []


# --- 청크 저장소 ---
def test_hash_ids_roundtrip(store):
    c = store.get("MAN-LASER-CVL2508#p622#02")
    assert c.pdf_page == 622 and c.document_id == "MAN-LASER-CVL2508"
    assert [x.chunk_id for x in store.get_many(["MAN-INKJET-CVT830#p321#01", "MAN-INKJET-CVT830#p320#02"])] == [
        "MAN-INKJET-CVT830#p321#01", "MAN-INKJET-CVT830#p320#02"]


def test_unknown_id_is_retrieval_error(store):
    with pytest.raises(RetrievalError):
        store.get("MAN-INKJET-CVT830#p999#01")


def test_missing_chunk_file_is_retrieval_error(tmp_path):
    with pytest.raises(RetrievalError):
        load_chunks(tmp_path / "none.jsonl")


def test_broken_chunk_file_is_retrieval_error(tmp_path):
    p = tmp_path / "bad.jsonl"
    p.write_text('{"chunk_id": "x"}\n', encoding="utf-8")
    with pytest.raises(RetrievalError):
        load_chunks(p)


def test_duplicate_chunk_id_rejected(store):
    c = store.all()[0]
    with pytest.raises(ValueError):
        ChunkStore([c, c])
    with pytest.raises(ValueError):
        BM25Index.build([c, c])


def test_empty_corpus_rejected():
    with pytest.raises(ValueError):
        BM25Index.build([])


# --- BM25 검색 ---
def test_paper_jam_t830_top1(index, store):
    hits = index.search("DCP-T830DW 용지 걸림", k=5, allowed=store.ids_for_model("DCP-T830DW"))
    assert hits[0][0] in {"MAN-INKJET-CVT830#p320#02", "MAN-INKJET-CVT830#p321#01"}
    for cid in ids(hits):
        assert "DCP-T830DW" in store.get(cid).applicable_models


def test_model_filter_excludes_other_model_rows(index, store):
    """레이저 625쪽: MFC-L2805DW 질문에 MFC-L2885DW 전용 '자동 양면 송신' 행이 나오면 안 됨."""
    hits = index.search("MFC-L2805DW 자동 양면 송신", k=20, allowed=store.ids_for_model("MFC-L2805DW"))
    assert "MAN-LASER-CVL2508#p625#01" not in ids(hits)
    hits_2885 = index.search("MFC-L2885DW 자동 양면 송신", k=5, allowed=store.ids_for_model("MFC-L2885DW"))
    assert hits_2885[0][0] == "MAN-LASER-CVL2508#p625#01"


def test_spec_rows_by_model(index, store):
    """레이저 622쪽: HL-L2464DW 메모리는 128 MB 행만."""
    hits = index.search("HL-L2464DW 메모리 용량", k=20, allowed=store.ids_for_model("HL-L2464DW"))
    assert "MAN-LASER-CVL2508#p622#01" in ids(hits)
    assert "MAN-LASER-CVL2508#p622#02" not in ids(hits)


def test_dcp_question_drops_mfc_fax_warning(index, store):
    """잉크젯 337쪽: DCP 질문에서 MFC 전용 팩스 보존 경고는 걸러짐."""
    hits = index.search("DCP-T830DW 다용도 용지함 용지 걸림", k=20, allowed=store.ids_for_model("DCP-T830DW"))
    assert "MAN-INKJET-CVT830#p337#02" not in ids(hits)
    assert "MAN-INKJET-CVT830#p337#01" in ids(hits)


def test_zero_score_chunks_are_not_candidates(index):
    assert index.search("ㅁㄴㅇㄹ 전혀관계없는질의", k=20) == []


def test_family_tokens():
    from src.retrieval.tokenizer import family_tokens

    assert family_tokens(["DCP-T830DW"]) == ["dcp"]
    assert family_tokens(["MFC-L2805DW", "MFC-L2885DW", "HL-L2464DW"]) == ["hl", "mfc"]


def test_extra_tokens_find_family_sentence(index, store):
    """'DCP 모델은 팩스 기능을 지원하지 않습니다'는 모델 코드가 아니라 모델군 이름으로 쓰여 있다."""
    allowed = store.ids_for_model("DCP-T830DW")
    plain = index.search("DCP-T830DW는 팩스가 되나요?", k=20, allowed=allowed)
    fam = index.search("DCP-T830DW는 팩스가 되나요?", k=20, allowed=allowed, extra_tokens=["dcp"])
    p14 = "MAN-INKJET-CVT830#p14#01"
    assert fam[0][0] == p14
    assert dict(fam)[p14] > dict(plain)[p14]
    assert index.search("", k=5, extra_tokens=["dcp"]) == []  # 빈 질문에 토큰만으로 검색하지 않음


def test_filtered_scores_and_ties_match_unfiltered_search(index):
    query = "용지 용지"
    full = index.search(query, k=len(index.chunk_ids), extra_tokens=["용지"])
    assert full
    allowed = {cid for cid, _ in full[::2]} | {"unknown"}
    expected = [hit for hit in full if hit[0] in allowed]
    assert index.search(query, k=len(index.chunk_ids), allowed=allowed, extra_tokens=["용지"]) == expected
    assert index.search(query, allowed={"unknown"}) == []


def test_empty_query_and_k(index):
    assert index.search("", k=5) == []
    assert index.search("용지 걸림", k=0) == []


def test_top_k_and_sorted(index):
    hits = index.search("용지 걸림", k=3)
    assert len(hits) == 3
    scores = [s for _, s in hits]
    assert scores == sorted(scores, reverse=True)


def test_deterministic(store):
    a = BM25Index.build(store.all()).search("토너 카트리지 교체", k=10)
    b = BM25Index.build(store.all()).search("토너 카트리지 교체", k=10)
    assert a == b


def test_save_load_roundtrip(index, tmp_path):
    p = tmp_path / "bm25.pkl"
    index.save(p)
    loaded = BM25Index.load(p)
    assert loaded.fingerprint == index.fingerprint
    assert loaded.search("MFC-L2885DW LCD", k=5) == index.search("MFC-L2885DW LCD", k=5)
    assert all("#p" in cid for cid in loaded.chunk_ids)


def test_load_missing_or_broken_is_retrieval_error(tmp_path):
    with pytest.raises(RetrievalError):
        BM25Index.load(tmp_path / "none.pkl")
    bad = tmp_path / "bad.pkl"
    bad.write_bytes(b"not a pickle")
    with pytest.raises(RetrievalError):
        BM25Index.load(bad)


def test_fingerprint_changes_with_chunks(store):
    chunks = store.all()
    assert BM25Index.build(chunks).fingerprint != BM25Index.build(chunks[:-1]).fingerprint
