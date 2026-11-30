"""Loading directions must be attested by a procedure for the specific input and model."""
import pytest

from src.api import to_runner
from src.common.schemas import Chunk, Status
from src.evaluation.contract import validate
from src.generation import answer
from src.generation import paper_loading_face as loading
from tests.test_generation_answer import patch_retrieval

MODELS = ["DCP-T530DW", "MFC-L2805DW"]
TRAY, SLOT = "용지함", "수동 공급 슬롯"
PAIRS = tuple(zip(MODELS, (TRAY, SLOT)))
QUESTION = f"{MODELS[0]}의 {TRAY}과 {MODELS[1]}의 {SLOT}에 넣을 때 인쇄면은 어느 방향인가요?"


def row(model, feed, face, page):
    doc = "MAN-TEST"
    return Chunk(chunk_id=f"{doc}#p{page}#01", document_id=doc, document_type="pdf", pdf_page=page,
                 source_url="https://example.invalid/manual", title="공개 설명서 예시",
                 section=f"인쇄 > 용지 적재 > {feed}에 일반 용지 적재",
                 applicable_models=[model], chunk_type="procedure", version="1", collected_at="2026-01-01",
                 text=f"3. 용지의 인쇄면이 {face}로 향하도록 {feed}에 적재합니다.")


def test_reads_each_models_own_input_and_direction_from_the_source():
    assert loading.bindings(QUESTION, MODELS) == PAIRS
    sources = [row(MODELS[0], TRAY, "위", 1), row(MODELS[1], SLOT, "아래", 2)]
    plan = loading.certify(PAIRS, sources[::-1], ())
    for line, source in zip(plan.text.splitlines(), sources, strict=True):
        assert source.applicable_models[0] in line and source.chunk_id in line
        assert source.text.split("인쇄면이 ")[1].split(" 향하도록")[0] in line
    equivalent = plan.text.replace("넣습니다", "넣으세요")
    assert plan.repair(equivalent) == equivalent
    assert plan.repair(equivalent.replace("아래로", "위로")) == plan.text


@pytest.mark.parametrize("suffix", [" 봉투도 같은가요?", " 수용량은 얼마인가요?", " ADF의 인쇄면도 알려주세요."])
def test_keeps_unbound_extra_requirements_in_the_normal_path(suffix):
    assert not loading.bindings(QUESTION + suffix, MODELS)


def test_refuses_mismatched_models_special_media_or_conflicting_directions():
    tray = row(MODELS[0], TRAY, "아래", 1)
    slot = row(MODELS[1], SLOT, "위", 2)
    mismatches = [
        [tray, slot.model_copy(update={"applicable_models": [MODELS[0]]})],
        [tray, slot.model_copy(update={"section": slot.section.replace("일반 용지", "봉투")})],
        [tray, slot.model_copy(update={"text": slot.text.replace(SLOT, TRAY)})],
        [tray, slot, row(MODELS[1], SLOT, "아래", 3)],
    ]
    for sources in mismatches:
        assert loading.certify(PAIRS, sources, ()) is None


def test_unspecified_media_preserves_the_plain_paper_answer_and_adds_matching_thick_paper_evidence():
    primary = [row(MODELS[0], TRAY, "아래", 2), row(MODELS[1], SLOT, "위", 7)]
    thick = row(MODELS[1], SLOT, "위", 19)
    thick.section = thick.section.replace("일반 용지", "두꺼운 용지와 라벨")
    corpus = [*primary, thick]
    plan = loading.certify(PAIRS, corpus, ())
    draft = plan.text.replace("넣습니다", "넣으세요")
    revised, extra = plan.corroborate(QUESTION, draft, corpus)
    assert revised == draft + f" [{thick.chunk_id}]" and extra == thick
    assert plan.chunks == tuple(primary)
    assert plan.corroborate(QUESTION, revised, corpus) is None
    assert plan.corroborate(QUESTION.replace("넣을 때", "일반 용지를 넣을 때"), draft, corpus) is None
    assert plan.corroborate(QUESTION, draft.replace("위로", "아래로"), corpus) is None


@pytest.mark.parametrize("change", ["model", "edition", "path", "opposite", "condition", "conflict"])
def test_supplement_needs_an_unambiguous_direction_for_the_same_slot_and_edition(change):
    tray, slot = row(MODELS[0], TRAY, "아래", 8), row(MODELS[1], SLOT, "위", 9)
    thick = row(MODELS[1], SLOT, "위", 11)
    thick.section = thick.section.replace("일반 용지", "두꺼운 용지")
    candidates = [thick]
    if change == "model":
        thick.applicable_models = [MODELS[0]]
    elif change == "edition":
        thick.version = "이전 판"
    elif change == "path":
        thick.text = thick.text.replace(SLOT, TRAY)
    elif change == "opposite":
        thick.text = thick.text.replace("위로", "아래로")
    elif change == "condition":
        thick.text += " 단, 특수 용지는 반대 방향으로 넣습니다."
    else:
        candidates.append(thick.model_copy(update={"chunk_id": "MAN-TEST#p12#01", "pdf_page": 12,
                                                   "text": thick.text.replace("위로", "아래로")}))
    plan = loading.certify(PAIRS, [tray, slot], ())
    assert plan.corroborate(QUESTION, plan.text, [tray, slot, *candidates]) is None


@pytest.fixture
def feed_sections():
    def section(model, feed, face, page, medium):
        doc = "MAN-INKJET-CVT830" if model == MODELS[0] else "MAN-LASER-CVL2508"
        c = row(model, feed, face, page)
        return c.model_copy(update={"document_id": doc, "chunk_id": f"{doc}#p{page}#01",
                                    "section": c.section.replace("일반 용지", medium)})

    photo = section(MODELS[0], TRAY, "아래", 11, "인화지")
    photo.text = "2. 인쇄면이 아래로 향하도록 하여 사진 용지를 넣습니다."
    thick = section(MODELS[1], SLOT, "위", 23, "두꺼운 용지와 라벨")
    tray = section(MODELS[0], TRAY, "아래", 18, "일반 용지")
    slot = section(MODELS[1], SLOT, "위", 16, "일반 용지")
    # Both directions can be certified from the local manual, but the two full
    # ordinary-paper procedures are longer than the initial generation context.
    for c in (tray, slot):
        c.text += "\n용지 가이드를 맞춘 다음 표시된 적재 한도를 확인합니다."
    return photo, thick, tray, slot


def replay_draft(monkeypatch, question, sources, draft):
    initial = sources[:2]
    patch_retrieval(monkeypatch, [c.chunk_id for c in initial], sources)
    prompts = []

    def provider(prompt):
        prompts.append(prompt)
        return answer.LlmReply(draft, 30, 7)

    monkeypatch.setattr(answer, "_call_llm", provider)
    result = answer.answer(question, config="B_hybrid")
    assert len(prompts) == 1
    assert all(f"[{c.chunk_id}]" in prompts[0] for c in initial)
    assert all(f"[{c.chunk_id}]" not in prompts[0] for c in sources[2:])
    assert result.metrics.retry_count == 0
    assert (result.metrics.input_tokens, result.metrics.output_tokens) == (30, 7)
    return result


def photo_draft(photo, thick):
    return (f"- {MODELS[0]} 용지함: 인화지는 인쇄면이 아래를 향하도록 넣습니다. [{photo.chunk_id}]\n"
            f"- {MODELS[1]} 수동 공급 슬롯: 용지는 인쇄면이 위를 향하도록 넣습니다. [{thick.chunk_id}]")


@pytest.mark.parametrize("reply", ["marker", "korean-refusal", "photo-only-tray", "slot-only"])
def test_after_generation_uses_local_regular_paper_sources_without_reprompting(monkeypatch, feed_sections, reply):
    photo, thick, tray, slot = feed_sections
    if reply == "slot-only":
        feed_sections = (photo, slot, thick, tray)
        draft = f"{MODELS[1]}의 수동 공급 슬롯에는 용지의 인쇄면이 위로 향하도록 넣습니다. [{slot.chunk_id}]"
    else:
        draft = {"marker": answer.INSUFFICIENT_MARKER, "korean-refusal": answer.INSUFFICIENT_REPLY,
                 "photo-only-tray": photo_draft(photo, thick)}[reply]
    result = replay_draft(monkeypatch, QUESTION, feed_sections, draft)
    assert result.status == Status.ANSWERED
    lines = result.answer.splitlines()
    assert any(all(x in line for x in (MODELS[0], TRAY, "아래", tray.chunk_id)) for line in lines)
    assert any(all(x in line for x in (MODELS[1], SLOT, "위", slot.chunk_id)) for line in lines)
    assert answer._claims_are_grounded(result.answer, MODELS, feed_sections, question=QUESTION)
    wire = to_runner(result).model_dump(mode="json")
    assert not wire["abstained"]
    assert {(v["document_id"], v["pdf_page"]) for v in wire["evidence"]} == {
        (c.document_id, c.pdf_page) for c in (tray, slot, thick)
    }
    issues = validate(wire, {"content-type": "application/json"}, strict_usage=True, document_profile="v3")
    assert not [issue for issue in issues if issue[0] in {"fail", "warn"}]


@pytest.mark.parametrize("cause", ["missing-tray", "other-model", "conflicting-direction", "explicit-photo", "extra-request"])
def test_after_generation_requires_complete_unambiguous_matching_sources(monkeypatch, feed_sections, cause):
    photo, thick, tray, slot = feed_sections
    corpus = [photo, thick, slot]
    question = QUESTION
    if cause == "other-model":
        corpus.append(tray.model_copy(update={"applicable_models": ["DCP-T835DW"]}))
    elif cause == "conflicting-direction":
        conflicting = tray.model_copy(update={"chunk_id": f"{tray.document_id}#p19#01", "pdf_page": 19,
                                              "text": tray.text.replace("아래로", "위로")})
        corpus.extend([tray, conflicting])
    elif cause in {"explicit-photo", "extra-request"}:
        corpus.append(tray)
        question = QUESTION.replace("넣을 때", "인화지를 넣을 때") if cause == "explicit-photo" else QUESTION + " 급지 용량도 알려주세요."
    result = replay_draft(monkeypatch, question, corpus, answer.INSUFFICIENT_MARKER)
    assert result.status == Status.INSUFFICIENT_EVIDENCE and not result.citations


@pytest.mark.parametrize("cause", ["extra-instruction", "conflicting-claim", "different-edition"])
def test_after_generation_does_not_replace_an_unverified_photo_instruction(monkeypatch, feed_sections, cause):
    photo, thick, tray, slot = feed_sections
    draft = photo_draft(photo, thick)
    if cause == "extra-instruction":
        photo.text += "\n용지 가이드를 펼칩니다."
        draft += f"\n- {MODELS[0]}의 용지 가이드를 펼칩니다. [{photo.chunk_id}]"
    elif cause == "conflicting-claim":
        draft = draft.replace("아래를", "위를")
    else:
        tray.version = "별도 개정판"
    result = replay_draft(monkeypatch, QUESTION, feed_sections, draft)
    assert tray.chunk_id not in result.answer and slot.chunk_id not in result.answer
    if cause == "extra-instruction":
        assert "용지 가이드를 펼칩니다." in result.answer
