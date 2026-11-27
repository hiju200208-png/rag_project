"""브로슈어 사양표 '-' 칸과 설명서의 명시적 미지원을 구분한다 (Day-5 팀 합의). 합성 근거, 외부 API 없음."""
import pytest

from src.common.schemas import Chunk
from src.generation import answer as module

MODEL = "DCP-T830DW"


def chunk(cid: str, text: str, models=(MODEL,)) -> Chunk:
    return Chunk(chunk_id=cid, document_id=cid.split("#")[0], title="t", source_url="u", section="합성",
                 pdf_page=int(cid.split("#p")[1].split("#")[0]), text=text, applicable_models=list(models),
                 chunk_type="table_row", version="test", collected_at="2026-11-27")


# #118 형식: 대상 모델 열이 '-'인 항목만 모은 모델 전용 청크
DASH = chunk("BRO-INKJET-T830#p7#09",
             f"제품 브로슈어 사양표(PDF 7쪽)에서 {MODEL} 열이 '-'로 표시된 항목:\n"
             f"- 팩스 > 팩스 메모리: '-' ({MODEL} 칸에는 값이 기재되어 있지 않습니다)")
# 문구가 바뀌어 "없습니다"가 들어가도 '-' 행은 미지원 근거가 아니어야 한다
DASH_REWORDED = chunk("BRO-INKJET-T830#p7#10", f"- 팩스 > 팩스 메모리: '-' ({MODEL} 칸에는 값이 없습니다)")
# 설명서의 명시적 미지원 문장 (합성)
MANUAL_NO = chunk("MAN-INKJET-CVT830#p20#01", f"{MODEL}는 팩스 기능을 지원하지 않습니다.")
CTX = [DASH, DASH_REWORDED, MANUAL_NO]
Q = f"{MODEL}의 팩스 메모리는 어떻게 되나요?"


def grounded(text: str) -> bool:
    return module._claims_are_grounded(text, [MODEL], CTX, question=Q)


@pytest.mark.parametrize("dash", [DASH, DASH_REWORDED])
@pytest.mark.parametrize("claim", [
    f"{MODEL}는 팩스 메모리를 지원하지 않습니다.",
    f"{MODEL}는 팩스 메모리가 미지원입니다.",
    f"{MODEL}는 브로슈어 사양표에 '-'로 표시되어 있어 팩스 메모리를 지원하지 않습니다.",
])
def test_dash_cell_alone_does_not_confirm_unsupported(dash, claim):
    assert not grounded(f"{claim} [{dash.chunk_id}]")


@pytest.mark.parametrize("claim", [
    f"브로슈어 사양표에서 {MODEL}의 팩스 메모리 칸은 '-'로 표시되어 값이 없습니다.",
    f"{MODEL}의 팩스 메모리는 브로슈어 사양표에 ‘-’로 표시되어 있습니다.",
])
def test_reporting_the_dash_marking_is_grounded(claim):
    assert grounded(f"{claim} [{DASH.chunk_id}]")


def test_explicit_manual_statement_still_supports_unsupported():
    assert grounded(f"{MODEL}는 팩스 기능을 지원하지 않습니다. [{MANUAL_NO.chunk_id}]")


def test_answer_can_keep_dash_marking_and_manual_statement_apart():
    text = (f"- 브로슈어 사양표: {MODEL}의 팩스 메모리 칸은 '-'로 표시되어 값이 없습니다. [{DASH.chunk_id}]\n"
            f"- 설명서: {MODEL}는 팩스 기능을 지원하지 않습니다. [{MANUAL_NO.chunk_id}]")
    assert grounded(text)
