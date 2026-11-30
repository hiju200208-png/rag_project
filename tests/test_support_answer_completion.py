from types import SimpleNamespace

import pytest

from src.generation.support_answer_completion import (
    copy_count_source,
    redial_source,
    repair,
    scan_menu_source,
)

MODEL = "MFC-L2805DW"
OTHER = "DCP-L2640DW"


def chunk(section, text, page=3, kind="table_row", doc="BRO-FIXTURE", model=MODEL):
    return SimpleNamespace(chunk_id=f"{doc}#p{page}#01", text=text, section=section, document_id=doc,
                           document_type="pdf", pdf_page=page, pdf_page_end=None, version="en1",
                           applicable_models=[model], source_url="https://example.invalid/fixture", chunk_type=kind)


def test_fills_cited_keystroke_between_copy_and_layout_without_touching_other_steps():
    question = f"{MODEL}에서 양면 복사를 실행하는 순서를 알고 싶어요."
    source = chunk("양면 복사 › " + MODEL,
                   "2. (복사)를 누릅니다.\n3. 다이얼 패드를 사용하여 매수를 입력합니다.\n"
                   "5. [양면 복사] 옵션을 선택합니다. OK를 누릅니다. [양면⇒양면]을 선택합니다.",
                   doc="MAN-FIXTURE", kind="procedure")
    menu = f"시작 전에 [복사] → [양면 복사] → [양면⇒양면] 순서로 선택합니다. [{source.chunk_id}]"
    other_step = f"문서의 다음 면을 유리에 놓습니다. [{source.chunk_id}]"
    text = menu + "\n" + other_step
    fixed, sources = repair(question, [MODEL], text, [source], [source])
    assert sources == [source] and fixed.endswith(other_step)
    assert fixed.index("복사 매수를 입력") < fixed.index("[양면 복사]")
    assert repair(question, [MODEL], fixed, [source], [source]) is None
    assert repair(question.replace("실행하는", "매수 입력을 제외한"), [MODEL], text, [source], [source]) is None
    for section, excerpt in (("양면 복사 › 다른모델", source.text),
                             (source.section, source.text.replace("매수를 입력합니다", "확인을 누릅니다"))):
        other = chunk(section, excerpt, doc="MAN-FIXTURE", kind="procedure")
        assert repair(question, [MODEL], text, [other], [other]) is None


def test_direct_standard_binds_to_the_requested_band_and_direct_column():
    spec = chunk("사양 › 지원되는 프로토콜 및 보안 기능",
                 "무선 LAN (2.4GHz) IEEE 802.11b/g/n(인프라 모드), IEEE 802.11g/n(Wi-Fi Direct) "
                 "무선 LAN (5GHz) IEEE 802.11a/n(인프라 모드), IEEE 802.11a/n(Wi-Fi Direct) "
                 "(Wi-Fi Direct는 WPA2-PSK (AES)만 지원)", doc="MAN-FIXTURE", kind="text")
    question = f"{MODEL}의 Wi-Fi Direct 2.4GHz 표준과 보안 방식은?"
    draft = f"Wi-Fi Direct는 WPA2-PSK (AES)만 지원합니다. [{spec.chunk_id}]"
    answer, _ = repair(question, [MODEL], draft, [spec], [spec])
    assert answer.startswith(draft) and "IEEE 802.11g/n" in answer
    assert "802.11b" not in answer and "802.11a" not in answer
    other_band, _ = repair(question.replace("2.4GHz", "5GHz"), [MODEL], draft, [spec], [spec])
    assert "IEEE 802.11a/n" in other_band and "IEEE 802.11g/n" not in other_band
    assert repair(question.replace("표준과", "지원하지 않는 표준과"), [MODEL], draft, [spec], [spec]) is None
    assert repair(question, [MODEL], answer, [spec], [spec]) is None
    assert repair(question.replace("2.4GHz", "6GHz"), [MODEL], draft, [spec], [spec]) is None
    assert repair(question, [MODEL], draft.replace("AES", "TKIP"), [spec], [spec]) is None


def test_phone_power_exception_and_off_setting_need_separate_matching_sources():
    description = chunk("제품이 자동으로 꺼지도록 설정",
                        "전화선에 연결된 경우 제품은 전원 Off 모드로 전환되지 않습니다.", kind="text", doc="MAN-FIXTURE")
    setting = chunk("설정 테이블", "[자동 전원 끄기]: 시간을 선택합니다. Off로 설정할 경우 전원이 자동으로 꺼지지 않습니다.",
                    page=6, doc="MAN-FIXTURE")
    question = f"{MODEL}을 전화선에 연결한 상태에서 자동 전원 끄기와 Off 설정은 어떻게 동작하나요?"
    draft = f"자동 전원 끄기를 Off로 설정하면 기능이 해제됩니다. [{description.chunk_id}]"
    sources = [description, setting]
    answer, _ = repair(question, [MODEL], draft, sources, sources)
    off_line, connected_line = answer.splitlines()
    assert setting.chunk_id in off_line and description.chunk_id in connected_line and "전화선" in connected_line
    assert repair(question, [MODEL], answer, sources, sources) is None
    assert repair(question, [MODEL], draft.replace("해제됩니다", "해제되지 않습니다"), sources, sources) is None
    setting.version = "other"
    assert repair(question, [MODEL], draft, sources, sources) is None


def test_returned_scan_menu_evidence_must_prove_the_cited_sequence_for_the_model():
    section = "스캔 > 문서를 단일 PDF 파일로 스캔"
    overview = chunk(section, "파일 유형을 [PDF 다중 페이지]로 설정합니다.", kind="text", doc="MAN-FIXTURE")
    step = chunk(section + " › " + MODEL,
                 "3. [PC로] 옵션을 선택한 다음 OK를 누릅니다.\n4. [파일로] 옵션을 선택한 다음 OK를 누릅니다.",
                 kind="procedure", page=7, doc="MAN-FIXTURE")
    q = f"{MODEL}에서 PC로 스캔할 때 PDF 파일 형식과 메뉴를 알려 주세요."
    draft = f"[PC로]를 선택한 다음 [파일로]를 선택합니다. [{step.chunk_id}]\n[PDF 다중 페이지]로 설정합니다. [{overview.chunk_id}]"
    corpus = [step, overview]
    assert repair(q, [MODEL], draft, [overview], corpus) == (draft, [overview, step])
    assert repair(q, [MODEL], draft, corpus, corpus) is None
    assert repair(q, [MODEL], draft.replace("선택합니다.", "선택하지 않습니다."), [overview], corpus) is None
    assert scan_menu_source(q, [MODEL], draft.replace("\n", "\n\n- "), [overview], corpus) is step
    reversed_menu = draft.replace("[PC로]를 선택한 다음 [파일로]", "[파일로]를 선택한 다음 [PC로]")
    assert scan_menu_source(q, [MODEL], reversed_menu, [overview], corpus) is None
    assert scan_menu_source(q, [MODEL], draft.replace("설정합니다.", "설정하지 않습니다."), [overview], corpus) is None
    added_action = draft.replace("[PDF 다중 페이지]", "청소한 뒤 [PDF 다중 페이지]")
    assert scan_menu_source(q, [MODEL], added_action, [overview], corpus) is None
    assert scan_menu_source(q, [MODEL], draft + "\n이 메뉴는 사용하지 마세요.", [overview], corpus) is None
    assert scan_menu_source(q, [MODEL], draft, [overview], [overview]) is None
    step.version = "other"
    assert scan_menu_source(q, [MODEL], draft, [overview], corpus) is None
    step.version = overview.version
    step.applicable_models = [OTHER]
    assert repair(q, [MODEL], draft, [overview], corpus) is None


@pytest.mark.parametrize("bullet,separator", [("", "\n\n"), ("- ", "\n")])
def test_multiline_menu_draft_grounds_each_line_with_one_generation(monkeypatch, bullet, separator):
    from src.common.schemas import Chunk, Status
    from src.generation import answer
    from tests.test_generation_answer import patch_retrieval

    section = "스캔 > 문서를 단일 PDF 파일로 스캔"
    overview = chunk(section, "파일 유형을 [PDF 다중 페이지]로 설정합니다.", kind="text", doc="MAN-FIXTURE")
    step = chunk(section + " › " + MODEL,
                 "3. [PC로] 옵션을 선택한 다음 OK를 누릅니다.\n4. [파일로] 옵션을 선택한 다음 OK를 누릅니다.",
                 kind="procedure", page=7, doc="MAN-FIXTURE")
    corpus = [Chunk(**vars(row), title="설명서", collected_at="2026-01-01") for row in (overview, step)]
    patch_retrieval(monkeypatch, [row.chunk_id for row in corpus], corpus)
    monkeypatch.setattr(answer, "_context_limit", lambda models: 1)
    draft = (f"{bullet}[PC로]를 선택한 다음 [파일로]를 선택합니다. [{step.chunk_id}]{separator}"
             f"{bullet}파일 형식을 [PDF 다중 페이지]로 설정합니다. [{overview.chunk_id}]")

    def archived(prompt, *, phase, chunks, **kwargs):
        assert phase == "initial" and [row.chunk_id for row in chunks] == [overview.chunk_id]
        return answer.LlmReply(draft, 20, 5)

    monkeypatch.setattr(answer, "_invoke_llm", archived)
    result = answer.answer(f"{MODEL} PC 스캔에서 하나의 PDF 파일 형식은 무엇인가요?", config="B_hybrid")
    assert result.status == Status.ANSWERED and result.metrics.retry_count == 0
    assert result.answer == draft
    assert [c.chunk_id for c in result.citations] == [step.chunk_id, overview.chunk_id]


def copy_count_rows():
    panel = chunk("복사 > 문서 복사 › " + MODEL, "1. 문서를 로드합니다.\n2. (복사)를 누릅니다.\n"
                  "3. 다이얼 패드를 사용하여 매수를 입력합니다.", kind="procedure", doc="MAN-FIXTURE")
    spec = chunk("부록 > 사양 › 복사 사양", "컬러/흑백: 예/예\n다중 복사: 최대 76매 스택/정렬",
                 page=8, doc="MAN-FIXTURE")
    return panel, spec


@pytest.mark.parametrize("group_refs", [False, True])
def test_copy_count_uses_ranked_specification_without_retry_or_rewriting(monkeypatch, group_refs):
    from src.common.schemas import Chunk, Status
    from src.generation import answer
    from tests.test_generation_answer import patch_retrieval

    rows = [Chunk(**vars(row), title="설명서", collected_at="2026-01-01") for row in copy_count_rows()]
    panel, spec = rows
    patch_retrieval(monkeypatch, [c.chunk_id for c in rows], rows)
    monkeypatch.setattr(answer, "_context_limit", lambda models: 1)
    select = "문서를 넣고 (복사)를 누른 후, 다이얼 패드로 복사 매수를 입력하세요."
    detail = f"{MODEL}는 최대 76매까지 다중 복사를 지원합니다."
    draft = (f"{select} {detail} [{panel.chunk_id}] [{spec.chunk_id}]" if group_refs
             else f"{select} [{panel.chunk_id}]\n다중 복사는 최대 76매까지 스택/정렬할 수 있습니다. [{spec.chunk_id}]")

    def archived(prompt, *, phase, chunks, **kwargs):
        assert phase == "initial" and [c.chunk_id for c in chunks] == [panel.chunk_id]
        return answer.LlmReply(draft, 20, 5)

    monkeypatch.setattr(answer, "_invoke_llm", archived)
    result = answer.answer(f"{MODEL}의 복사 매수를 어떻게 입력하나요?", config="B_hybrid")
    assert result.status == Status.ANSWERED and result.metrics.retry_count == 0
    assert result.answer == draft and [c.chunk_id for c in result.citations] == [c.chunk_id for c in rows]


def test_copy_count_requires_the_exact_scoped_limit_and_its_affirmative_procedure():
    panel, spec = copy_count_rows()
    q = f"{MODEL}의 복사 부수는 어떻게 설정하나요?"
    draft = (f"(복사)를 누른 후, 다이얼 패드를 사용하여 매수를 입력합니다. [{panel.chunk_id}]\n"
             f"다중 복사는 최대 76매까지 스택/정렬할 수 있습니다. [{spec.chunk_id}]")
    candidates = [panel, spec]
    assert copy_count_source(q, [MODEL], draft, [panel], candidates) is spec
    for old, new in (("76매", "77매"), ("76매", "76초"), ("입력합니다", "입력하지 않습니다"),
                     ("스택/정렬", "양면 복사"), ("다중 복사는", OTHER + "는")):
        assert copy_count_source(q, [MODEL], draft.replace(old, new), [panel], candidates) is None
    assert copy_count_source(q, [MODEL], draft + " 청소를 시작합니다.", [panel], candidates) is None
    assert copy_count_source(q, [MODEL], draft, [panel], [panel]) is None
    assert copy_count_source(q, [MODEL], draft, candidates, candidates) is None
    spec.version = "other"
    assert copy_count_source(q, [MODEL], draft, [panel], candidates) is None
    spec.version = panel.version
    spec.applicable_models = [OTHER]
    assert copy_count_source(q, [MODEL], draft, [panel], candidates) is None


def redial_case():
    fax = chunk("팩스 > 팩스 송신", "팩스를 자동으로 송신합니다.", kind="text", doc="MAN-FIXTURE")
    procedure = chunk("팩스 > 팩스 송신 > 팩스 자동 재다이얼 설정 변경",
                      "자동으로 팩스 송신 시 회선이 사용 중이고 팩스 자동 재다이얼이 [설정]으로 설정된 경우 "
                      "제품이 7분 간격으로 최대 2회 재다이얼됩니다. 팩스 자동 재다이얼의 기본 설정은 [해제]입니다.",
                      page=8, kind="procedure", doc="MAN-FIXTURE")
    question = f"{MODEL} 자동 팩스 송신 중 회선이 통화 중이면 몇 분 간격으로 몇 번 다시 거나요?"
    draft = (f"팩스 자동 재다이얼이 [설정]이면 상대방 회선이 사용 중일 때 7분 간격으로 최대 2회 다시 겁니다. "
             f"기본 설정은 [해제]입니다. [{procedure.chunk_id}]")
    return question, draft, fax, procedure


def test_redial_checks_the_cited_procedure_before_accepting_the_archived_draft(monkeypatch):
    from src.common.schemas import Chunk, Status
    from src.generation import answer
    from tests.test_generation_answer import patch_retrieval

    question, draft, fax, source = redial_case()
    rows = [Chunk(**vars(c), title="설명서", collected_at="2026-01-01") for c in (fax, source)]
    patch_retrieval(monkeypatch, [c.chunk_id for c in rows], rows)
    monkeypatch.setattr(answer, "_context_limit", lambda models: 1)

    def archived(prompt, *, phase, chunks, **kwargs):
        assert phase == "initial" and [c.chunk_id for c in chunks] == [fax.chunk_id]
        return answer.LlmReply(draft, 20, 5)

    monkeypatch.setattr(answer, "_invoke_llm", archived)
    result = answer.answer(question, config="B_hybrid")
    assert result.status == Status.ANSWERED and result.metrics.retry_count == 0
    assert result.answer == draft and [c.chunk_id for c in result.citations] == [source.chunk_id]


def test_redial_rejects_wrong_time_count_condition_default_and_manual():
    q, draft, fax, source = redial_case()
    for old, new in (("7분", "8분"), ("7분", "7초"), ("최대 2회", "최대 3회"), ("최대", "최소"),
                     ("[설정]이면", "[해제]이면"), ("[해제]입니다", "[설정]입니다"), ("사용 중일", "연결된")):
        assert redial_source(q, [MODEL], draft.replace(old, new), [fax], [fax, source]) is None
    assert redial_source(q, [MODEL], draft + " 추가 비용이 없습니다.", [fax], [source]) is None
    assert redial_source(q.replace("자동", "수동"), [MODEL], draft, [fax], [source]) is None
    assert redial_source(q.replace("통화 중이면", "통화 중이 아닌데"), [MODEL], draft, [fax], [source]) is None
    assert redial_source(q, [MODEL], draft, [fax], []) is None
    assert redial_source(q, [MODEL], draft, [fax, source], [source]) is None
    source.version = "different edition"
    assert redial_source(q, [MODEL], draft, [fax], [source]) is None
    source.version = fax.version
    source.applicable_models = [OTHER]
    assert redial_source(q, [MODEL], draft, [fax], [source]) is None


def test_computes_difference_from_cited_sound_pressure_pair():
    c = chunk("일반 › 소음 수준", "소음 수준 ( 인쇄 / 저소음 인쇄 ): LpAm = 53 dB(A) / 48 dB(A)")
    q = f"{MODEL}의 저소음 인쇄 소음은 일반 인쇄에 비해 얼마나 감소합니까?"
    draft = f"일반 인쇄 53 dB(A), 저소음 인쇄 48 dB(A)입니다. [{c.chunk_id}]"
    reply, _ = repair(q, [MODEL], draft, [c], [c])
    assert "53 − 48 = 5 dB" in reply
    assert repair(q, [MODEL], reply, [c], [c]) is None
    assert repair(q, [MODEL], draft.replace("48 dB", "53 dB"), [c], [c]) is None
    assert repair(q.replace(MODEL, OTHER), [OTHER], draft, [c], [c]) is None
    assert repair(q, [MODEL], draft+" 감소량은 12 dB입니다.", [c], [c]) is None
    assert repair(q, [MODEL], draft+" 두 모드의 소음은 차이가 없습니다.", [c], [c]) is None


def test_page_total_uses_the_measured_fax_rate_and_document_length():
    c = chunk("사양 › 팩스 기능 › 전송 속도", "전송 속도: 약 3.5 초 (ITU-T 테스트 차트 , 표준 해상도 , JBIG)")
    q = f"{MODEL}에서 14페이지 팩스 전송은 몇 초인가요?"
    draft = f"ITU-T 테스트 차트, 표준 해상도, JBIG 조건입니다. [{c.chunk_id}]"
    result, _ = repair(q, [MODEL], draft, [c], [c])
    assert "약 49초" in result and "페이지당 약 3.5초" in result
    assert repair(q, [MODEL], result, [c], [c]) is None
    assert repair(q + " 27쪽이면?", [MODEL], draft, [c], [c]) is None
    assert repair(q.replace("14페이지", "14장"), [MODEL], draft, [c], [c]) is None
    assert repair(q + " 준비 시간도 포함하세요.", [MODEL], draft, [c], [c]) is None
    assert repair(q + " 고해상도로 보냅니다.", [MODEL], draft, [c], [c]) is None
    assert repair(q + " JBIG가 아닌 MMR로 보냅니다.", [MODEL], draft, [c], [c]) is None
    assert repair(q + " 컬러 팩스의 경우입니다.", [MODEL], draft, [c], [c]) is None
    for disputed in (" 총 6초입니다.", " 17초가 걸립니다.", " 3.5분이 걸립니다.", " 시간을 계산할 수 없습니다."):
        assert repair(q, [MODEL], draft+disputed, [c], [c]) is None


def test_curl_uses_the_face_up_outlet_and_preserves_the_condition_on_the_stack():
    c = chunk("인쇄 품질 개선", "후면 커버(페이스업 배지용지함)를 열고 인쇄된 용지가 배지용지함으로 배출되도록 합니다.\n"
              "말리거나 구겨진 이미지: 권장 인쇄 용지를 사용하지 않을 때는 프린터 드라이버에서 용지 말림 감소 모드를 선택합니다.",
              doc="MAN-FIXTURE")
    q = f"{MODEL}에서 용지가 말려 나오는 인쇄 문제는 어떻게 해결해요?"
    draft = f"용지 말림 감소 모드를 선택합니다. [{c.chunk_id}]\n용지가 올바르게 적재되었는지 확인합니다. [{c.chunk_id}]"
    result, _ = repair(q, [MODEL], draft, [c], [c])
    assert "올바르게 적재" not in result and "페이스업" in result
    c.text = c.text.replace("권장 인쇄 용지", "봉투")
    assert repair(q, [MODEL], draft, [c], [c]) is None


def test_envelope_keeps_toner_fixing_recommendation_only_with_its_own_condition():
    c = chunk("인쇄 품질 개선", "토너 정착 향상 모드를 선택해도 개선되지 않으면 두꺼운 봉투를 선택합니다.\n"
              "봉투 구김: 두 레버가 봉투 위치로 내려져 있는지 확인합니다.", doc="MAN-FIXTURE")
    q = f"{MODEL}에서 봉투 구김이 있으면 어떤 레버를 조정하나요?"
    correct = f"봉투 레버를 내립니다. [{c.chunk_id}]"
    unrelated = f"두꺼운 봉투를 선택하세요. [{c.chunk_id}]"
    result, _ = repair(q, [MODEL], correct+"\n"+unrelated, [c], [c])
    assert result == correct
    assert repair(q, [MODEL], correct+"\n토너 정착이 개선되지 않을 때에만 "+unrelated, [c], [c]) is None


def test_low_ink_warning_requires_both_cautions_in_the_cited_cleaning_procedure():
    c = chunk("프린트 헤드 청소", "이 방법은 많은 양의 잉크를 소모합니다. 잉크 양이 부족한 상태에서 청소를 시작하면 제품이 손상될 수 있습니다.",
              kind="procedure", doc="MAN-FIXTURE")
    q = f"{MODEL}에서 잉크 부족 상태로 특수 청소를 해도 안전한가요?"
    draft = f"일반 청소를 여러 번 해도 개선되지 않고 모든 탱크가 절반 이상일 때 사용합니다. [{c.chunk_id}]"
    result, _ = repair(q, [MODEL], draft, [c], [c])
    assert "많은 양의 잉크" in result and "손상" in result
    assert repair(q, [MODEL], result, [c], [c]) is None


@pytest.mark.parametrize("matches_edition", [True, False])
def test_airprint_procedure_requires_the_same_manual_and_linked_os_support(matches_edition):
    model = "DCP-T730DW"
    note = chunk("각주", "애플리케이션 인쇄는 PDF/JPG/BMP/PNG 파일 형식만 지원합니다", model=model, kind="footnote")
    os_row = chunk("지원되는 운영 체제", f"지원되는 운영 체제: macOS v12/13/14\n[각주 j: 같은 브로슈어 PDF 3쪽, {note.chunk_id}]",page=8,model=model)
    setup = chunk("AirPrint(macOS)를 사용하기 전에", "사용 팝업 메뉴",page=15,kind="procedure",doc="MAN-FIXTURE",model=model)
    steps = chunk("AirPrint(macOS)를 사용하여 인쇄", "인쇄 절차는 응용 프로그램별로 다를 수 있습니다. 파일 메뉴 / 프린터 팝업 / 원하는 옵션을 선택합니다. 프린트을 클릭합니다.",
                  page=20,kind="procedure",doc="MAN-FIXTURE",model=model)
    if not matches_edition:
        steps.version = "other"
    q = f"{model} macOS 13에서 AirPrint로 워드 문서를 인쇄하려면?"
    draft = f"앱에서는 .docx 파일을 직접 인쇄할 수 없습니다. [{note.chunk_id}]\n먼저 프린터를 추가합니다. [{setup.chunk_id}]\nWord 인쇄 메뉴는 나와 있지 않습니다. [{setup.chunk_id}]"
    answer = repair(q,[model],draft,[note,setup],[steps,note,os_row,setup])
    if matches_edition:
        assert f"[{steps.chunk_id}]" in answer[0] and "macOS 13" in answer[0] and "Safari" in answer[0]
    else:
        assert answer is None
