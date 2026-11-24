from dataclasses import dataclass
from types import SimpleNamespace as NS

import pytest

from src.retrieval.adaptive import choose_context, diagnose, recover_lists


def req(rid="R1", model="DCP-A123", item="인쇄 속도", **kw):
    data = {"requirement_id": rid, "model": model, "item": item, "scope_kind": "model_specific",
                "answer_type": "value", "expected_evidence_type": ("spec_table",), "conditions": (),
                "attributes": (), "clause": "인쇄 속도는 얼마인가요?"}
    return NS(**(data | kw))


def analysis(*reqs, relations=(), fallback=False):
    return NS(requirements=reqs, relation_types=relations, fallback_required=fallback)


def chunk(text="인쇄 속도 20 ppm", models=("DCP-A123",), kind="table_row"):
    return NS(text=text, applicable_models=list(models), chunk_type=kind)


def pool():
    return {str(i): chunk("일반 설명", kind="text") for i in range(1, 21)}


@pytest.mark.parametrize("candidate", [
    chunk("인쇄 속도 20 ppm", ("DCP-B456",)),
    chunk("인쇄 속도 20 ppm", ("DCP-A123", "DCP-B456")),
    chunk("인쇄 속도 DCP-B456 20 ppm"),
    chunk("인쇄 속도 20 ppm", kind="text"),
    chunk("인쇄 속도\n20 ppm"),
    chunk("인쇄 속도 20 ppm 미지원"),
    chunk("인쇄 속도 20"),
])
def test_no_signal_for_unsafe_rows(candidate):
    s = diagnose(analysis(req()), ["c"], lambda _: candidate)[0]
    assert s.signal == "no_signal"
    assert s.ranks == ()


@pytest.mark.parametrize("r", [req(model=None), req(item="속도"), req(item="connection:wired_lan"),
                               req(conditions=("일반 모드",)), req(attributes=("max",)),
                               req(clause="인쇄 속도 말고 다른 값을"), req(answer_type="yes_no"),
                               req(item="인쇄 속도|일반 모드")])
def test_unknown_does_not_read_chunks(r):
    def no_lookup(_):
        pytest.fail("unknown must not inspect candidates")
    assert diagnose(analysis(r), ["a"], no_lookup)[0].signal == "unknown"


@pytest.mark.parametrize("rel", ["concurrent_use", "mutually_exclusive", "alternative", "conditional",
                                  "model_plus_family_common"])
def test_unsafe_relation_unknown(rel):
    assert diagnose(analysis(req(), relations=(rel,)), ["c"], lambda _: chunk())[0].signal == "unknown"


def test_fallback_unknown():
    assert diagnose(analysis(req(), fallback=True), ["c"], lambda _: chunk())[0].signal == "unknown"


@pytest.mark.parametrize("rank,expected", [(1, 5), (5, 5), (6, 8), (8, 8), (9, 10), (10, 10), (11, 5)])
def test_context_is_existing_prefix(rank, expected):
    p = pool()
    p[str(rank)] = chunk()
    ids = list(p)
    decision = choose_context(analysis(req()), ids, p.__getitem__, 5)
    assert decision.context_k == expected
    assert ids == list(p)
    assert decision.requirements[0].ranks == (rank,)


def test_context_requires_every_requirement_to_have_candidate():
    p = pool()
    p["8"] = chunk()
    assert choose_context(analysis(req(), req("R2", item="해상도")), list(p), p.__getitem__, 5).context_k == 5


def test_same_model_item_distinct_requirement_ids_not_collapsed():
    a = analysis(req(), req("R2", conditions=("저소음",)))
    result = diagnose(a, ["c"], lambda _: chunk())
    assert [(s.requirement_id, s.signal) for s in result] == [("R1", "candidate"), ("R2", "unknown")]


@dataclass(frozen=True)
class Plan:
    subqueries: tuple


def sub(rid, text):
    return NS(requirement_ids=(rid,), text=text, models=("DCP-A123",))


def setup():
    p = pool()
    p["1"] = chunk()
    a = analysis(req(), req("R2", item="해상도"))
    plan = Plan((sub("R1", "already"), sub("R2", "missing")))
    return p, a, plan, [[("1", 1.0)]]


def test_recovery_calls_only_missing_and_caches():
    p, a, plan, baseline = setup()
    calls = []
    p["new"] = chunk("해상도 600 dpi")

    def search(text, models):
        calls.append((text, models))
        return [("new", .5)]

    def merge(plan, groups, lists, fn):
        assert [q.text for q in plan.subqueries] == ["missing"]
        for _ in range(2):
            assert fn("missing", ["DCP-A123"]) == [("new", .5)]
        return [[("new", .5), *lists[0]]]

    recovered, d = recover_lists(a, list(p), p.__getitem__, plan, [["DCP-A123"]], baseline,
                                 search, merge, rank=lambda ls: [cid for cid, _ in ls[0]], started=0, clock=lambda: 0)
    assert recovered[0][0][0] == "new" and baseline == [[("1", 1.0)]]
    assert calls == [("missing", ["DCP-A123"])]
    assert (d.reason, d.searched, d.missing_ids) == ("candidate_signal_gain", 1, ("R2",))


@pytest.mark.parametrize("case", ["no_plan", "unknown", "complete", "limit", "budget", "failure", "late"])
def test_recovery_falls_back(case):
    p, a, plan, baseline = setup()
    if case == "no_plan":
        plan = None
    elif case == "unknown":
        a = analysis(req(), req("R2", item=None))
    elif case == "complete":
        a = analysis(req())
    elif case == "limit":
        plan = Plan(tuple(sub("R2", str(i)) for i in range(4)))
    times = iter([0, 1])
    clock = (lambda: 1) if case == "budget" else (lambda: next(times)) if case == "late" else lambda: 0

    def search(*_):
        if case == "failure":
            raise RuntimeError("optional lookup failed")
        assert case == "late"
        return [("new", 1.0)]

    def merge(plan, groups, lists, fn):
        return [fn(plan.subqueries[0].text, list(plan.subqueries[0].models))]

    result, d = recover_lists(a, list(p), p.__getitem__, plan, [["DCP-A123"]], baseline,
                              search, merge, rank=lambda ls: [cid for cid, _ in ls[0]], started=0, clock=clock)
    assert result is baseline
    assert d.reason != "candidate_signal_gain"


def test_shared_row_explicit_target_is_only_a_candidate_signal():
    a = analysis(req())
    c = chunk("DCP-A123 인쇄 속도 20 ppm", ("DCP-A123", "DCP-B456"))
    assert diagnose(a, ["c"], lambda _: c)[0].signal == "candidate"
    c.text += " / DCP-B456 30 ppm"
    assert diagnose(a, ["c"], lambda _: c)[0].signal == "no_signal"


@pytest.mark.parametrize("answer,evidence,item,text,kind", [
    ("menu_path", "menu_path", "connection:wired_lan", "유선 LAN [설정] > [네트워크]", "text"),
    ("yes_no", "support_statement", "connection:nfc", "NFC를 지원합니다.", "text"),
    ("yes_no", "support_statement", "connection:nfc", "NFC를 지원하지 않습니다.", "text"),
    ("steps", "procedure", "connection:wifi_direct", "1. Wi-Fi Direct를 선택합니다.", "procedure"),
])
def test_explicit_typed_candidate_signals(answer, evidence, item, text, kind):
    r = req(item=item, answer_type=answer, expected_evidence_type=(evidence,), clause="기능을 알려 주세요")
    assert diagnose(analysis(r), ["c"], lambda _: chunk(text, kind=kind))[0].signal == "candidate"


@pytest.mark.parametrize("answer,evidence,item,text,kind", [
    ("menu_path", "menu_path", "connection:wired_lan", "유선 LAN 안내", "text"),
    ("yes_no", "support_statement", "connection:nfc", "NFC 이름만 표시", "text"),
    ("steps", "procedure", "connection:wifi_direct", "Wi-Fi Direct를 선택합니다.", "text"),
    ("menu_path", "menu_path", "connection:wireless_lan", "Wi-Fi Direct [설정] > [연결]", "text"),
])
def test_topic_alone_or_other_connection_not_a_typed_signal(answer, evidence, item, text, kind):
    r = req(item=item, answer_type=answer, expected_evidence_type=(evidence,), clause="기능을 알려 주세요")
    assert diagnose(analysis(r), ["c"], lambda _: chunk(text, kind=kind))[0].signal == "no_signal"


def test_plain_function_without_specific_feature_unknown():
    r = req(item="function:print", answer_type="steps", expected_evidence_type=("procedure",))
    assert diagnose(analysis(r), ["c"], lambda _: chunk())[0].signal == "unknown"


def test_short_pool_can_expand_to_available_prefix():
    p = pool()
    p["6"] = chunk()
    assert choose_context(analysis(req()), list(p)[:6], p.__getitem__, 5).context_k == 6


@pytest.mark.parametrize("retains_old,adds_new", [(True, False), (False, True), (False, False)])
def test_no_improvement_or_loss_keeps_baseline(retains_old, adds_new):
    p, a, plan, baseline = setup()
    p["new"] = chunk("해상도 600 dpi" if adds_new else "일반 안내")

    def merge(plan, groups, lists, fn):
        return [fn("missing", ["DCP-A123"]) + (lists[0] if retains_old else [])]

    result, d = recover_lists(a, list(p), p.__getitem__, plan, [["DCP-A123"]], baseline,
                              lambda *_: [("new", 1.0)], merge,
                              rank=lambda ls: [cid for cid, _ in ls[0]], started=0, clock=lambda: 0)
    assert result is baseline and d.reason == "no_signal_gain"


@pytest.mark.parametrize("text,expected", [("스캔 해상도 600 dpi", "candidate"),
                                          ("인쇄 해상도 600 dpi", "no_signal")])
def test_numeric_item_preserves_function(text, expected):
    r = req(item="해상도", features=("function:scan",))
    assert diagnose(analysis(r), ["c"], lambda _: chunk(text))[0].signal == expected


def test_ambiguous_numeric_function_is_unknown():
    r = req(item="해상도", features=("function:scan", "function:print"))
    assert diagnose(analysis(r), ["c"], lambda _: chunk())[0].signal == "unknown"


def test_pool_gain_cannot_displace_existing_top5_signal():
    p, a, plan, baseline = setup()
    p["new"] = chunk("해상도 600 dpi")
    def merge(plan, groups, lists, fn):
        return [fn("missing", ["DCP-A123"]) + [(str(i), .5) for i in range(2, 6)] + lists[0]]
    result, decision = recover_lists(a, list(p), p.__getitem__, plan, [["DCP-A123"]], baseline,
                                    lambda *_: [("new", 1.0)], merge,
                                    rank=lambda ls: [cid for cid, _ in ls[0]], started=0, clock=lambda: 0)
    assert result is baseline and decision.reason == "baseline_prefix_signal_loss"
