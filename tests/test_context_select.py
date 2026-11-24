"""생성 근거 선택: 비교 질문은 근거를 더 넓히고, 본문이 같은 청크는 하나만 넣는다 (11/24 Day-2 비교 질문 보류 대응)."""
from types import SimpleNamespace

from src.common.config import GENERATION
from src.generation import answer as module


def c(cid, text):
    return SimpleNamespace(chunk_id=cid, text=text)


def test_single_model_keeps_default_limit():
    assert module._context_limit(["DCP-T830DW"]) == GENERATION["max_context_chunks"] == 5
    assert module._context_limit([]) == 5


def test_comparison_uses_wider_limit():
    assert module._context_limit(["DCP-T730DW", "MFC-T930DW"]) == GENERATION["max_context_chunks_comparison"] == 10


def test_duplicate_text_is_skipped_and_next_candidate_fills():
    chunks = [c("p31#01", "• [용지 확인] 설정이 [설정]이면 메시지가 나타납니다."),
              c("p34#01", "•  [용지 확인] 설정이 [설정]이면\n메시지가 나타납니다."),  # 공백 · 줄바꿈만 다름
              c("p55#02", "1. 메뉴을 누릅니다."),
              c("p55#05", "1. 설정을 누릅니다.")]
    picked = module._select_context(chunks, 3)
    assert [x.chunk_id for x in picked] == ["p31#01", "p55#02", "p55#05"]


def test_select_keeps_search_order_and_limit():
    chunks = [c(f"p{i}#01", f"본문 {i}") for i in range(10)]
    assert [x.chunk_id for x in module._select_context(chunks, 5)] == [f"p{i}#01" for i in range(5)]


def test_same_text_for_different_models_is_kept():
    a = SimpleNamespace(chunk_id="p623#01", text="중량: 11.4 kg", applicable_models=["DCP-L2640DW"])
    b = SimpleNamespace(chunk_id="p623#02", text="중량: 11.4 kg", applicable_models=["HL-L2464DW"])
    assert [x.chunk_id for x in module._select_context([a, b], 5)] == ["p623#01", "p623#02"]
