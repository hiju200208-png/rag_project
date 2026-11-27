from types import SimpleNamespace

import pytest

from src.generation import limit_calculation as calc
from src.generation.answer import GENERATION, _claims_are_grounded, _grounded_subset, _numeric_pairs_are_supported


A, B = "MFC-T930DW", "DCP-T830DW"


def chunk(text, owner=A, cid="BRO-SYN#p2#03"):
    return SimpleNamespace(chunk_id=cid, document_id=cid.partition("#")[0], applicable_models=[owner],
                           chunk_type="table_row", text=text, section="합성 비교표")


@pytest.mark.parametrize("value,inside,margins", [
    (8, (False, False), (32, 52)),
    (40, (True, True), (0, 20)),
    (45, (False, True), (5, 15)),
    (65, (False, False), (25, 5)),
])
def test_paired_ranges_are_verified_per_original_column(value, inside, margins):
    row = chunk("허용 폭 (상단 슬롯 / 하단 슬롯): 10 - 40 mm / 20 - 60 mm")
    q = f"{A} 브로슈어에서 {value} mm 원고가 상단 슬롯과 하단 슬롯의 상한까지 얼마나 남나요?"
    proof = calc.certify(q, [A], [row])
    for line, upper, ok, margin in zip(proof.statements, (40, 60), inside, margins):
        assert ("범위 안입니다" in line) == ok
        assert (f"상한까지 {margin} mm 남습니다" if value <= upper else f"상한보다 {margin} mm 큽니다") in line
    if sum(inside) == 1:
        assert ("상단 슬롯" if inside[0] else "하단 슬롯") + "만" in proof.statements[-1]
    assert calc.certify(q.replace("mm 원고", "cm 원고"), [A], [row]) is None
    assert calc.certify(q, [B], [row]) is None
    assert calc.certify(q.replace("원고", "원고와 2 mm 용지"), [A], [row]) is None


def test_counted_files_require_one_size_one_count_and_a_unique_cited_limit():
    row = chunk("• 최대 6개의 파일(총 18MB)을 이메일에 첨부할 수 있습니다.",
                cid="MAN-SYN#p9#01")
    q = f"{A}에서 3 MB짜리 파일 7개를 메일로 보냅니다. 첨부 한도를 초과합니까?"
    proof = calc.certify(q, [A], [row])
    assert "총 21 MB" in proof.statements[1] and "모두 초과" in proof.statements[1]
    assert "0개입니다" in calc.certify(q.replace("7개", "6개"), [A], [row]).statements[1]
    assert calc.certify(q.replace("3 MB", "3 GB"), [A], [row]) is None
    assert calc.certify(q.replace("메일로", "외부 파일 2개와 함께 메일로"), [A], [row]) is None
    assert calc.certify(q, [A], [row, chunk(row.text.replace("18MB", "16MB"), cid="MAN-SYN#p8#01")]) is None
    keep = f"첨부 파일 한도와 별도로 이미지 파일의 형식은 JPEG입니다. [{row.chunk_id}]"
    assert calc.repair(proof, keep) == keep
    wrong = f"첨부 파일 개수 한도는 2개입니다. [{row.chunk_id}]"
    assert calc.repair(proof, wrong) == "\n".join(proof.lines)
    assert calc.repair(proof, "INSUFFICIENT_EVIDENCE") == "INSUFFICIENT_EVIDENCE"
    mixed = f"파일당 3 MB씩 7개를 전송합니다. 첨부 문서의 형식은 JPEG입니다. [{row.chunk_id}]"
    assert all(line in calc.repair(proof, mixed) for line in (*proof.lines, "형식은 JPEG입니다"))


def test_partial_recovery_keeps_only_recomputed_cited_limits_and_grounded_other_facts(monkeypatch):
    monkeypatch.setitem(GENERATION, "rev6_coverage_context", True)
    row = chunk("허용 폭 (위 슬롯 / 아래 슬롯): 10 - 40 mm / 20 - 60 mm")
    q = f"{A} 브로슈어에서 52 mm 폭은 위 슬롯과 아래 슬롯의 상한까지 얼마나 남나요?"
    proof = calc.certify(q, [A], [row])
    other = chunk("별도 표시가 켜지면 헤드 청소 버튼을 누릅니다.", cid="BRO-SYN#p3#01")
    extra = f"표시가 켜지면 헤드 청소 버튼을 누릅니다. [{other.chunk_id}]"
    wrong = f"다른 용지함의 용량은 888매입니다. [{row.chunk_id}]"
    draft = "\n".join([*proof.lines, extra, wrong])
    assert _grounded_subset(draft, [A], [row, other], 0.5, question=q) == "\n".join([*proof.lines, extra])
    assert not _claims_are_grounded(proof.lines[1].replace("8 mm 남습니다", "9 mm 남습니다"), [A], [row], question=q)
    assert not _claims_are_grounded(proof.lines[0], [A], [other], question=q)


@pytest.mark.parametrize("source,answer", [("19.2kbps", "19.2 kbps"), ("19.2 kbps", "19.2kbps")])
def test_source_quantity_keeps_the_prefix(source, answer):
    row = chunk(f"통신 속도: {source}")
    assert _numeric_pairs_are_supported(f"통신 속도는 {answer}입니다.", [row])
    assert not _numeric_pairs_are_supported("통신 속도는 19.2 bps입니다.", [row])


def test_ratio_binds_both_model_rows_property_units_and_direction(monkeypatch):
    monkeypatch.setitem(GENERATION, "rev6_coverage_context", True)
    cs = [chunk("용량: 24 MB"), chunk("용량: 48MB", B, "BRO-SYN#p2#04")]
    q = f"{A}의 용량은 {B}의 몇 배인가요?"
    citations = " ".join(f"[{c.chunk_id}]" for c in cs)
    claim = f"{A} 용량 24 MB는 {B} 용량 48 MB의 0.5배입니다."
    ok = lambda text, evidence=cs: _claims_are_grounded(f"{text} {citations}", [A, B], evidence, question=q)
    proof = calc.certify_ratio(q, [A,B], cs)
    assert "0.5배" in proof.line and _claims_are_grounded(proof.line, [A,B], cs, question=q)
    assert calc.repair_ratio(proof, claim + " " + citations) == proof.line
    for wrong in (claim.replace("0.5배", "2배"), claim.replace("0.5배", "2 배"),
                  claim.replace("24 MB", "48 MB"), claim.replace("용량", "속도"),
                  claim.replace("24 MB는", "24 MB 대비"), claim.replace("48 MB의", "48 MB가"),
                  claim.replace("입니다", "가 아닙니다"), claim.replace("24 MB는", "24 GB는"),
                  f"{B} 용량은 {A} 용량의 0.5배입니다."):
        assert not ok(wrong)
        assert calc.repair_ratio(proof, wrong + " " + citations) == proof.line
    assert not ok(claim, cs[:1])
    assert calc.certify_ratio(q, [A,B], cs[:1]) is None
    assert calc.certify_ratio(q, [A,B], cs + [chunk("용량: 26 MB", cid="BRO-SYN#p2#06")]) is None
    assert calc.certify_ratio(q, [A,B], [cs[0], chunk("용량: 48 GB", B)]) is None
    shared = chunk("용량: 24 MB", cid="BRO-SYN#p2#05")
    shared.applicable_models = [A,B]
    assert calc.certify_ratio(q, [A,B], cs + [shared]) is None
    manual = chunk("용량: 22 MB", cid="MAN-SYN#p2#05")
    assert calc.certify_ratio("브로슈어에서 "+q, [A,B], cs + [manual]) == proof
    assert calc.certify_ratio("설명서에서 "+q, [A,B], cs + [manual]) is None
    assert calc.certify_ratio(q, [A,B], cs + [chunk("용량: 22 MB (옵션)",cid="BRO-SYN#p2#08")]) is None


def test_labeled_division_requires_matching_expression_and_original_owner_rows(monkeypatch):
    monkeypatch.setitem(GENERATION, "rev6_coverage_context", True)
    cs = [chunk("용량: 30 MB"), chunk("용량: 12MB", B, "BRO-SYN#p2#04")]
    q = f"{A}의 용량은 {B}의 몇 배인가요?"
    citations = " ".join(f"[{c.chunk_id}]" for c in cs)
    plain = "용량 비율: 30 MB ÷ 12 MB = 2.5배입니다."
    assigned = f"용량: {A}는 30 MB, {B}는 12 MB이며, 30 ÷ 12 = **2.5배**입니다."
    def ok(text):
        return _claims_are_grounded(f"{text} {citations}", [A, B], cs, question=q)
    proof = calc.certify_ratio(q, [A,B], cs)
    assert "2.5배" in proof.line
    assert all(calc.repair_ratio(proof, draft+" "+citations) == proof.line for draft in (plain, assigned))
    for wrong in (plain.replace("2.5배", "3배"), plain.replace("30 MB ÷ 12 MB", "12 MB ÷ 30 MB"),
                  plain.replace("÷", "+"), plain.replace("MB", "GB"), plain.replace("용량", "속도"),
                  plain.replace("입니다", "가 아닙니다"), assigned.replace("는 12", "는 30"),
                  assigned.replace(A, B)):
        assert not ok(wrong)
    assert not _claims_are_grounded(f"{plain} [{cs[0].chunk_id}]", [A, B], cs, question=q)
    assert calc.repair_ratio(proof, f"{plain} [{cs[0].chunk_id}]") == f"{plain} [{cs[0].chunk_id}]"
    speed = chunk("통신 속도: 19.2kbps", B, "BRO-SYN#p3#01")
    independent = f"{B} 통신 속도는 19.2 kbps입니다. [{speed.chunk_id}]"
    combined = f"{assigned} {citations} {independent}"
    assert calc.repair_ratio(proof, combined) == proof.line + "\n" + independent
    assert _claims_are_grounded(calc.repair_ratio(proof, combined), [A,B], cs+[speed], question=q)
    assert not _claims_are_grounded(calc.repair_ratio(proof, combined.replace("19.2 kbps", "32 kbps")),
                                    [A,B], cs+[speed], question=q)
    monkeypatch.setitem(GENERATION, "rev6_coverage_context", False)
    assert not ok(plain)


def test_verified_calculation_survives_several_invalid_duplicates_and_preserves_independent_sentence(monkeypatch):
    monkeypatch.setitem(GENERATION, "rev6_coverage_context", True)
    row = chunk("• 최대 6개의 파일(총 18MB)을 이메일에 첨부할 수 있습니다.\n첨부 문서의 형식은 JPEG입니다.",
                cid="MAN-SYN#p9#01")
    q = f"{A}에서 3 MB짜리 파일 7개를 메일로 보냅니다. 첨부 한도를 초과합니까?"
    proof = calc.certify(q, [A], [row])
    bad = [f"분석 결과에 의한 전송량은 {amount} MB입니다. [{row.chunk_id}]" for amount in (65, 80, 99, 100, 111)]
    bad[0] = bad[0].replace("입니다. [", "입니다. 첨부 문서의 형식은 JPEG입니다. [")
    repaired = calc.repair(proof, "\n".join(bad))
    result = _grounded_subset(repaired, [A], [row], 0.5, question=q)
    assert result and all(line in result for line in (*proof.lines, "첨부 문서의 형식은 JPEG입니다."))
    assert not any(str(value) in result for value in (65, 80, 99, 100, 111))
    assert not _grounded_subset("\n".join(bad), [A], [row], 0.5, question=q)
    assert not _grounded_subset(repaired, [A], [row], 0.8, question=q)
