"""Tests for scripts/check.py. Offline by default; `RAVEN_PUBLISH_NETWORK=1` also runs the lookups."""
import importlib.util
import os
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).parent
spec = importlib.util.spec_from_file_location(
    "check", HERE.parent / "skills" / "raven-publish" / "scripts" / "check.py")
check = importlib.util.module_from_spec(spec)
sys.modules["check"] = check
spec.loader.exec_module(check)

NETWORK = os.environ.get("RAVEN_PUBLISH_NETWORK") == "1"


def codes(rep, severity=None):
    return {f.code for f in rep.findings if severity in (None, f.severity)}


def test_orcid_checksum():
    assert check.orcid_checksum_ok("0000-0002-9366-1507")
    assert check.orcid_checksum_ok("0000-0002-1694-233X")
    assert not check.orcid_checksum_ok("0000-0002-9366-1508")


@pytest.mark.parametrize("name,verdict", [
    ("Alex D. Wade", "match"), ("A. D. Wade", "match"), ("Alex Wade", "match"), ("alex d wade", "match"),
    ("Alex D. Wde", "near"), ("Wade Alex", "near"), ("Alex D. Waide", "near"),
    ("Jane Doe", "mismatch"), ("Andrew Wade", "mismatch"),
])
def test_name_classification(name, verdict):
    rec = {"given": "Alex D.", "family": "Wade", "full": "Alex D. Wade", "credit": "",
           "others": [], "display": "Alex D. Wade"}
    assert check.classify_orcid_name(name, rec)[0] == verdict


def test_missing_accent_is_near_match():
    rec = {"given": "José", "family": "Núñez", "full": "José Núñez", "credit": "",
           "others": [], "display": "José Núñez"}
    assert check.classify_orcid_name("José Núñez", rec)[0] == "match"
    assert check.classify_orcid_name("Jose Nunez", rec) == ("near", "José Núñez")


def test_bib_parse_nested_braces():
    e = check.parse_bib("@article{k1,\n title = {The {FAIR} principles},\n doi = {10.1/x}\n}\n")[0]
    assert e["key"] == "k1" and e["title"] == "The {FAIR} principles" and e["doi"] == "10.1/x"


def test_good_fixture_has_no_errors():
    rep = check.run(HERE / "fixtures" / "good" / "paper.md", None, offline=not NETWORK)
    assert not rep.errors, [f.message for f in rep.errors]
    assert not codes(rep, "warning")


def test_bad_fixture_offline():
    rep = check.run(HERE / "fixtures" / "bad" / "paper.md", None, offline=True)
    errors = codes(rep, "error")
    assert {"license-invalid", "pub-type-spelling", "orcid-checksum", "ref-missing", "cite-undefined",
            "file-case", "file-missing", "label-duplicate", "unsupported-literalinclude",
            "fence-unclosed", "bib-url"} <= errors
    warnings = codes(rep, "warning")
    assert {"status-tag-multiple", "role-unknown", "author-no-orcid", "heading-skip", "raw-html",
            "math-macro", "table-ragged"} <= warnings
    fix = next(f.fix for f in rep.findings if f.code == "license-invalid")
    assert fix == {"key": "license", "value": "CC-BY-4.0"}


def test_inline_code_is_not_a_reference(tmp_path):
    p = tmp_path / "p.md"
    p.write_text("---\ntitle: T\nlicense: CC0-1.0\nkeywords: [Idea]\n---\n\nUse `[](#label)` for refs.\n")
    rep = check.run(p, None, offline=True)
    assert "ref-missing" not in codes(rep)


@pytest.mark.skipif(not NETWORK, reason="set RAVEN_PUBLISH_NETWORK=1 to run lookups")
def test_bad_fixture_network():
    rep = check.run(HERE / "fixtures" / "bad" / "paper.md", None, offline=False)
    c = codes(rep)
    assert {"orcid-name-near", "orcid-name-mismatch", "doi-unresolved", "doi-title-mismatch"} <= c
