from types import SimpleNamespace

from src.generation.answer import _claims_are_grounded, _remove_menu_list_numbers


def test_only_sequence_numbers_of_source_backed_menu_labels_are_removed():
    model = "MFC-T930DW"
    doc = SimpleNamespace(chunk_id="MAN-SYN#p3#01", text="원본 저장 또는 사본 저장 메뉴를 선택합니다.",
                          applicable_models=[model], chunk_type="manual", section="")
    cite = f"[{doc.chunk_id}]"
    draft = f"- {model} 방법 1: [원본 저장] 메뉴를 누릅니다. {cite}\n- {model} 방법 2: [사본 저장] 메뉴를 누릅니다. {cite}"
    cleaned = _remove_menu_list_numbers(draft, [doc], [model])
    assert cleaned == draft.replace("방법 1:", "방법:").replace("방법 2:", "방법:")
    assert _claims_are_grounded(cleaned, [model], [doc])
    extras = cleaned + f"\n- 용량은 888 MB입니다. {cite}"
    assert not _claims_are_grounded(extras, [model], [doc])
    for old, new in (("방법 2:", "방법 3:"), ("[사본 저장]", "[없는 메뉴]"),
                     ("[사본 저장]", "[원본 저장]"), ("방법 1:", "전압 1:"),
                     (doc.chunk_id, "MAN-SYN#p4#01")):
        changed = draft.replace(old, new)
        assert _remove_menu_list_numbers(changed, [doc], [model]) == changed
    assert _remove_menu_list_numbers(draft, [doc], ["DCP-T830DW"]) == draft
