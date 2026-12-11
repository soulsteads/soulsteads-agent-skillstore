import pytest

from skillstore import package as pkg
from skillstore.errors import UsageError
from skillstore.store import LocalStore


@pytest.mark.parametrize("version", ["1.0.1\u0662", "1.0.0\n", "1.0.0 ", " 1.0.0"])
def test_release_versions_require_ascii_full_match(version):
    with pytest.raises(UsageError):
        pkg.parse_version(version)


@pytest.mark.parametrize("version", ["1.0.0", "1.2.3-rc.2"])
def test_ascii_stable_and_prerelease_versions_remain_valid(version):
    assert pkg.parse_version(version)


@pytest.mark.parametrize("old_mode,new_mode", [(False, True), (True, False)])
def test_text_change_and_executable_mode_change_are_both_rendered(old_mode, new_mode):
    result = pkg.diff_trees({"run.sh": (b"echo old\n", old_mode)},
                            {"run.sh": (b"echo new\n", new_mode)})
    assert "-echo old\n" in result["diff"]
    assert "+echo new\n" in result["diff"]
    assert f"Mode change run.sh: {'755' if old_mode else '644'} -> {'755' if new_mode else '644'}" in result["diff"]


@pytest.mark.parametrize('old,new', [
    ({}, {'run.sh': (b'echo ready\n', True)}),
    ({'run.sh': (b'echo ready\n', True)}, {}),
])
def test_executable_addition_and_removal_do_not_claim_mode_transition(old, new):
    assert 'Mode change' not in pkg.diff_trees(old, new)['diff']


def test_binary_mode_only_change_does_not_claim_bytes_changed():
    result = pkg.diff_trees({"fixture.dat": (b"\x00\x01", False)},
                            {"fixture.dat": (b"\x00\x01", True)})
    assert result["diff"] == "Mode change fixture.dat: 644 -> 755\n"


def test_binary_bytes_change_and_mode_change_are_both_reported():
    result = pkg.diff_trees({"fixture.dat": (b"\x00\x01", False)},
                            {"fixture.dat": (b"\x00\x02", True)})
    assert "Binary file fixture.dat differs" in result["diff"]
    assert "Mode change fixture.dat: 644 -> 755" in result["diff"]


@pytest.mark.parametrize("old,new,marker", [
    (b"summary\n", b"summary", "+"),
    (b"summary", b"summary\n", "-"),
])
def test_final_newline_change_has_side_specific_marker(old, new, marker):
    diff = pkg.diff_trees({"summary.txt": (old, False)},
                          {"summary.txt": (new, False)})["diff"]
    marker_position = diff.index("\\ No newline at end of file")
    assert diff[:marker_position].splitlines()[-1].startswith(marker)


def test_unterminated_context_line_is_marked():
    diff = pkg.diff_trees({"note.txt": (b"old\nlast", False)},
                          {"note.txt": (b"new\nlast", False)})["diff"]
    assert " last\n\\ No newline at end of file\n" in diff


def test_crlf_content_is_preserved_in_rendered_diff():
    diff = pkg.diff_trees({"note.txt": (b"old\r\n", False)},
                          {"note.txt": (b"new\r\n", False)})["diff"]
    assert "-old\r\n" in diff
    assert "+new\r\n" in diff


@pytest.mark.parametrize("old,new,message", [
    ({}, {"marker": (b"", False)}, "Added empty file: marker"),
    ({"marker": (b"", False)}, {}, "Removed empty file: marker"),
])
def test_zero_byte_file_addition_and_removal_are_visible(old, new, message):
    result = pkg.diff_trees(old, new)
    assert result["changed"] is True
    assert message in result["diff"]


def test_catalog_search_uses_unicode_casefold_for_description():
    store = object.__new__(LocalStore)
    store._skill_names = lambda: ["notebook-count"]
    release = {"version": "1.0.0", "status": "reviewed", "description": "Catalog test: ΔΕΜΑ ΑΒΣΚ."}
    store._releases = lambda name: [release]
    store._latest_reviewed = lambda releases: releases[-1]
    for query in ("ΑΒΣ", "αβσ", "αβς"):
        assert [item["name"] for item in store.list_skills(query)] == ["notebook-count"]
