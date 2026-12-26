import pytest

from skillstore import package


def manifest(encoded):
    return (
        f"---\nname: demo\ndescription: Fixture\n"
        f"metadata: {{encoded: !!binary '{encoded}'}}\n---\nBody\n"
    ).encode()


@pytest.mark.parametrize(("encoded", "value"), [
    ("=YR= =ignored", b"a"),  # Historical decoder stops at completed padding.
    ("YQ==AAAA", b"a"),       # Do not decode a second group after padding.
    ("Y!WI=", b"ab"),
    ("YQ=I=", b"a\x02"),
    ("YWJj", b"abc"),
    ("-", b""),
])
def test_tagged_binary_frontmatter_retains_legacy_decoding(encoded, value):
    content = manifest(encoded)
    frontmatter, _ = package.parse_frontmatter(content)
    assert frontmatter["metadata"]["encoded"] == value
    assert package.validate({"SKILL.md": (content, False)})["ok"]


@pytest.mark.parametrize("encoded", ["YQ", "YQ=", "Y", "YéQ=="])
def test_tagged_binary_frontmatter_still_rejects_invalid_data(encoded):
    report = package.validate({"SKILL.md": (manifest(encoded), False)})
    assert not report["ok"]
    assert report["errors"][0].startswith("SKILL.md frontmatter is not valid YAML:")
