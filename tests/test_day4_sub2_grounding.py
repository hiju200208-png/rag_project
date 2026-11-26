"""Day-4 2차: 후처리가 맞는 답 줄을 지우던 문제 (1차 30문항 진단에서 찾은 4가지)."""
import pytest

from src.common import config
from src.common.schemas import Chunk
from src.generation import answer as module


def make_chunk(cid, text, models):
    return Chunk(chunk_id=cid, document_id=cid.split("#")[0], applicable_models=models,
                 source_url="https://example.test/manual.pdf", title="t", section="s",
                 pdf_page=int(cid.split("#p")[1].split("#")[0]), version="v1",
                 collected_at="2026-11-22T00:00:00+09:00", text=text)


LASER = ["HL-L2464DW", "DCP-L2605DW", "DCP-L2640DW", "MFC-L2805DW", "MFC-L2885DW"]
SPEC = make_chunk(
    "MAN-LASER-CVL2508#p628#03",
    "무선 LAN (2.4GHz) IEEE 802.11b/g/n(인프라 모드), IEEE 802.11g/n(Wi-Fi Direct) "
    "무선 LAN (5GHz) IEEE 802.11a/n(인프라 모드), IEEE 802.11a/n(Wi-Fi Direct) "
    "네트워크 보안(Wi-Fi Direct) WPA2-PSK (AES)",
    LASER,
)
POWER = make_chunk(
    "MAN-INKJET-CVT830#p417#01",
    "제품이 특정 시간 동안 작업을 수신하지 않으면 자동으로 전원 Off 모드로 전환됩니다. "
    "제품이 네트워크, USB 케이블 또는 전화선에 연결된 경우 제품은 전원 Off 모드로 전환되지 않습니다.",
    ["MFC-T930DW"],
)


@pytest.fixture
def integrated(monkeypatch):
    monkeypatch.setitem(config.GENERATION, "day4_integration", True)


def test_prompt_v2_is_default_and_overridable(monkeypatch):
    assert config.GENERATION["prompt_version"] == "v2" or config.os.environ.get("RAG_PROMPT_VERSION")
    assert (config.PROMPT_DIR / f"answer_{config.GENERATION['prompt_version']}.txt").exists()


def test_standard_identifier_matches_source_literal(integrated):
    line = "2.4GHz 대역의 Wi-Fi Direct는 IEEE 802.11g/n을 사용합니다. [MAN-LASER-CVL2508#p628#03]"
    assert module._claims_are_grounded(line, ["DCP-L2640DW"], [SPEC])


def test_identifier_absent_from_source_is_still_rejected(integrated):
    only_5ghz = make_chunk("MAN-LASER-CVL2508#p628#03", "무선 LAN (5GHz) IEEE 802.11a/n(Wi-Fi Direct)", LASER)
    line = "Wi-Fi Direct는 IEEE 802.11g/n을 사용합니다. [MAN-LASER-CVL2508#p628#03]"
    assert not module._claims_are_grounded(line, ["DCP-L2640DW"], [only_5ghz])


def test_question_value_repeated_as_condition_is_allowed(integrated):
    q = "MFC-T930DW 자동 전원 끄기를 1시간으로 해 두면 전원 Off 모드로 들어가나요?"
    line = ("자동 전원 끄기를 1시간으로 설정해도 전화선에 연결된 상태에서는 전원 Off 모드로 "
            "전환되지 않습니다. [MAN-INKJET-CVT830#p417#01]")
    assert module._claims_are_grounded(line, ["MFC-T930DW"], [POWER], question=q)


def test_question_value_asserted_without_condition_needs_source(integrated):
    q = "MFC-T930DW 자동 전원 끄기를 1시간으로 해 두면 전원 Off 모드로 들어가나요?"
    line = "네, 1시간 뒤 전원 Off 모드로 전환됩니다. [MAN-INKJET-CVT830#p417#01]"
    assert not module._claims_are_grounded(line, ["MFC-T930DW"], [POWER], question=q)


def test_value_not_in_question_still_needs_source(integrated):
    q = "MFC-T930DW 자동 전원 끄기를 켜 두면 전원 Off 모드로 들어가나요?"
    line = "자동 전원 끄기를 1시간으로 설정해도 전원 Off 모드로 전환되지 않습니다. [MAN-INKJET-CVT830#p417#01]"
    assert not module._claims_are_grounded(line, ["MFC-T930DW"], [POWER], question=q)


def test_list_block_inherits_trailing_citation(integrated):
    text = ("WLAN 보고서 인쇄 경로:\n1. 메뉴를 누릅니다.\n2. [보고서 인쇄]를 선택합니다.\n"
            "3. 시작을 누릅니다. [MAN-LASER-CVL2508#p299#02]")
    out = module._propagate_block_citations(text).split("\n")
    assert all(line.endswith("[MAN-LASER-CVL2508#p299#02]") for line in out)
    # 메뉴명 대괄호는 출처로 보지 않는다
    assert "[보고서 인쇄] [" not in out[0]


def test_lead_in_across_blank_line_inherits(integrated):
    text = "다시 시도할 때는 다음을 확인하세요.\n\n1. 하나만 켜 두세요.\n2. 몇 분 뒤 다시 하세요. [X#p301#02]"
    out = module._propagate_block_citations(text).split("\n")
    assert out[0].endswith("[X#p301#02]") and out[2].endswith("[X#p301#02]")


def test_plain_uncited_sentence_does_not_inherit(integrated):
    text = "제품을 바닥에 두세요.\n1. 전원을 끕니다. [X#p529#01]"
    out = module._propagate_block_citations(text).split("\n")
    assert out[0] == "제품을 바닥에 두세요."


def test_propagation_off_without_integration(monkeypatch):
    monkeypatch.setitem(config.GENERATION, "day4_integration", False)
    text = "1. 메뉴를 누릅니다.\n2. 시작을 누릅니다. [X#p299#02]"
    assert module._propagate_block_citations(text) == text


def test_compound_question_keeps_supported_part(integrated):
    q = ("MFC-L2805DW에서 [수신 중]이 표시되면 어떻게 하나요? 원격 코드는 몇 자리로 바꿀 수 있고 "
         "어느 메뉴에서 바꾸나요?")
    text = ("송수화기를 내려놓으십시오. [MAN-LASER-CVL2508#p176#01]\n"
            "코드를 바꿀 수 있는 자리 수와 메뉴는 근거에 나와 있지 않습니다. [MAN-LASER-CVL2508#p205#01]")
    cleaned, _ = module._without_missing_value_lines(q, text, ["MFC-L2805DW"])
    assert cleaned == "송수화기를 내려놓으십시오. [MAN-LASER-CVL2508#p176#01]"


def test_v2_missing_value_wording_abstains(integrated):
    q = "DCP-T830DW를 무선 공유기에 연결해 쓸 때 최대 몇 m 떨어진 곳까지 통신이 되나요?"
    text = ("최대 m 수치는 제공된 근거에 없습니다. 다만 공유기에 가깝게 두는 것이 좋습니다. "
            "[MAN-INKJET-CVT830#p240#01]")
    cleaned, _ = module._without_missing_value_lines(q, text, ["DCP-T830DW"])
    assert cleaned is None


@pytest.mark.parametrize("text", [
    "정확히 몇 초 후인지는 안내되어 있지 않습니다. 청소가 끝나면 시트를 인쇄합니다. [X#p5#03]",
    "아니요. 이 정보로 실제 수신을 확인한 곳의 수를 알 수는 없습니다. [X#p157#02]",
    "둘 중 어느 쪽도 **확인된 원인으로 기재할 수 없습니다**. [X#p350#02]",
    "실제 케이블 길이는 제공된 정보만으로 확인할 수 없습니다. [X#p462#03]",
    "- **원인 A:** 확정할 수 없습니다. [X#p1#01]\n- **원인 B:** 근거에 없습니다. [X#p1#01]",
])
def test_indeterminate_lead_is_abstention(integrated, text):
    assert module._leads_with_indeterminate(text, ["DCP-T730DW"])


@pytest.mark.parametrize("text", [
    "표지 기능이 작동하려면 먼저 기지국 ID를 설정해야 합니다. [X#p163#01]\n메뉴 경로는 근거에서 확인되지 않습니다. [X#p587#01]",
    "아니요. 잉크 업소버 상자 교체는 보증 대상에 포함되지 않습니다. [X#p304#01]",
    "아니요. 스캐너 유리로는 사용할 수 없습니다. [X#p1#01]",
    "- **예시 모델:** 근거에 명시되어 있지 않아 확인할 수 없습니다. [X#p2#06]\n"
    "- **수동 무선 설정:** [Menu]를 누르고 [네트워크]를 선택합니다. [X#p2#06]",
])
def test_answer_first_then_missing_part_stays_answer(integrated, text):
    assert not module._leads_with_indeterminate(text, ["MFC-L2885DW"])


def test_indeterminate_rule_off_without_integration(monkeypatch):
    monkeypatch.setitem(config.GENERATION, "day4_integration", False)
    assert not module._leads_with_indeterminate("확인할 수 없습니다. [X#p1#01]", ["DCP-T730DW"])


def test_single_value_question_still_abstains(integrated):
    q = "MFC-L2805DW 토너 카트리지 하나의 무게는 몇 g인가요? 택배로 보낼 때 참고하려고 합니다."
    text = ("카트리지 무게는 나와 있지 않습니다. [MAN-LASER-CVL2508#p623#11]\n"
            "제품 중량은 11.6 kg입니다. [MAN-LASER-CVL2508#p623#11]")
    cleaned, _ = module._without_missing_value_lines(q, text, ["MFC-L2805DW"])
    assert cleaned is None
