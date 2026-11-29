import json

import pytest

from src.common.schemas import Chunk
from src.generation import answer, manual_footnotes, receive_capacity
from src.retrieval.corpus import ChunkStore, chunks_fingerprint

MODEL = "MFC-L2885DW"
Q = f"{MODEL}에서 용지가 없을 때의 팩스 수신 최대 매수와 시험 조건을 알려 주세요. 실제 도면은 몇 장 보관되나요?"


@pytest.fixture
def setup(tmp_path, monkeypatch):
    def build(*, note_version="2", verified_line_error=False):
        meta = {
            "document_id": "MAN-FAX",
            "pdf_page": 7,
            "applicable_models": [MODEL],
            "section": "부록 > 사양 › 팩스 사양",
            "source_url": "manual",
            "title": "사양",
            "collected_at": "2026-11-29",
            "version": "2",
        }
        line = f"용지 부족 수신 ({MODEL}): 최대 321페이지 2"
        body = "‘페이지’는 ‘ITU-T 테스트 차트 문서 No.2’(일반적인 비즈니스 레터, 표준 해상도, JBIG 코드)을 말합니다."
        row = Chunk(
            **meta,
            chunk_id="MAN-FAX#p7#01",
            chunk_type="table_row",
            text="메모리 전송: 최대 999매 1\n" + line,
        )
        note = Chunk(
            **(meta | {"version": note_version}),
            chunk_id="MAN-FAX#p7#02",
            chunk_type="text",
            text="2 " + body,
        )
        store = ChunkStore([row, note])
        common = {
            "document_id": row.document_id,
            "applicable_models": [MODEL],
            "source_pages": [7],
            "scope_id": "fax",
            "item_path": ["팩스 사양", "용지 부족 수신"],
            "verified": True,
        }
        target = dict(
            common,
            record_id="note",
            content_type="footnote",
            parent_chunk_id=note.chunk_id,
            linked_record_ids=[],
            audit={"footnote_no": 2, "footnote_text": body},
        )
        cell = dict(
            common,
            record_id="cell",
            content_type="table_row",
            parent_chunk_id=row.chunk_id,
            linked_record_ids=["note"],
            audit={
                "markers": [2],
                "chunk_line": line,
                "problems": ["mismatched physical cell"] if verified_line_error else [],
            },
        )
        path = tmp_path / "notes.json"
        path.write_text(
            json.dumps(
                {
                    "version": 2,
                    "chunks_fingerprint": chunks_fingerprint(store.all()),
                    "records": [cell, target],
                }
            ),
            encoding="utf8",
        )
        monkeypatch.setattr(manual_footnotes, "_PATH", path)
        return row, note, store, f"- **용지 부족 수신:** 최대 321페이지입니다. [{row.chunk_id}]"

    return build


def test_verified_fax_reception_line_supplies_its_test_conditions_and_actual_limit(setup):
    row, note, store, original = setup()
    body, sources = receive_capacity.repair(Q, [MODEL], original, [row], store)
    assert body.startswith(original + "\n") and sources == (row, note)
    assert "ITU-T 테스트 차트 문서 No.2" in body and "표준 해상도, JBIG 코드" in body
    assert "실제 문서의 보관 장수를 확정할 수 없습니다" in body and f"[{note.chunk_id}]" in body
    assert answer._claims_are_grounded(body, [MODEL], sources, question=Q)
    assert receive_capacity.repair(Q, [MODEL], body, sources, store) is None


def test_keep_existing_actual_caveat_and_omit_caveat_when_only_test_conditions_requested(setup):
    row, _note, store, draft = setup()
    existing = draft + f"\n고해상도 도면의 실제 장수는 알 수 없습니다. [{row.chunk_id}]"
    repaired, _ = receive_capacity.repair(Q, [MODEL], existing, [row], store)
    assert repaired.startswith(existing) and "확정할 수 없습니다" not in repaired
    body, _ = receive_capacity.repair(Q.split(". ")[0], [MODEL], draft, [row], store)
    assert "JBI" in body and "실제 문서" not in body


def test_reject_wrong_answer_condition_measure_model_and_unverified_or_cross_edition_note(setup):
    row, note, store, draft = setup()
    for wrong in (
        draft.replace("321", "999"),
        draft.replace("용지 부족 수신", "메모리 전송"),
        draft.replace("최대", "실제 도면도 반드시 최대"),
        draft.replace("321페이지입니다", "321페이지인지 알 수 없습니다"),
        draft.replace("수신:", "수신: MFC-L2805DW는"),
        draft.replace(row.chunk_id, note.chunk_id),
        draft + f"\n실제 도면은 반드시 321매 보관합니다. [{row.chunk_id}]",
    ):
        assert receive_capacity.repair(Q, [MODEL], wrong, [row, note], store) is None
    assert not receive_capacity.requested(Q + " 전송 속도도 알려 주세요.", [MODEL])
    assert not receive_capacity.requested(Q, [MODEL, "MFC-L2805DW"])
    assert not receive_capacity.requested(Q.replace("팩스 수신", "복사"), [MODEL])
    for kw in ({"note_version": "1"}, {"verified_line_error": True}):
        row, _, store, draft = setup(**kw)
        assert receive_capacity.repair(Q, [MODEL], draft, [row], store) is None


def test_caveat_can_restate_the_rated_capacity_without_promising_an_actual_count(setup):
    row, note, store, draft = setup()
    caveat = (f"최대 321페이지라는 수치만으로 고해상도 도면을 몇 장 보관하는지 정할 수는 없습니다. "
              f"[{row.chunk_id}]")
    full, sources = receive_capacity.repair(Q, [MODEL], draft + "\n" + caveat, [row], store)
    assert caveat in full and "표준 해상도, JBIG 코드" in full
    assert sources == (row, note) and answer._claims_are_grounded(full, [MODEL], sources, question=Q)
    assert receive_capacity.repair(Q, [MODEL], full, sources, store) is None
    for wrong in (
        caveat.replace("321", "123"),
        caveat.replace("정할", "55장은 보장되고 나머지는 정할"),
        caveat.replace(". [", ". 다만 고해상도에서도 최대치를 보장합니다. ["),
        caveat.replace(". [", ". MMR 방식입니다. ["),
    ):
        assert receive_capacity.repair(Q, [MODEL], draft + "\n" + wrong, [row], store) is None


def test_replace_only_row_cited_test_condition_refusal_with_verified_footnote(setup):
    row, note, store, draft = setup()
    denial = f"시험 조건은 인용된 사양에 각주 번호만 있고 조건 내용이 없어 확인할 수 없습니다. [{row.chunk_id}]"
    text = draft + "\n" + denial
    full, sources = receive_capacity.repair(Q, [MODEL], text, [row], store)
    assert denial not in full and f"표준 해상도, JBIG 코드)입니다. [{note.chunk_id}]" in full
    assert answer._claims_are_grounded(full, [MODEL], sources, question=Q)
    for wrong in (
        denial.replace("인용된 사양에", "MMR 코드로만 측정되며"),
        denial.replace(". [", ". 용지를 넣으세요. ["),
        denial.replace(row.chunk_id, note.chunk_id),
    ):
        assert receive_capacity.repair(Q, [MODEL], draft + "\n" + wrong, [row, note], store) is None
