import stat

import pytest

from redactor.mapping import Registry
from redactor.matcher import Matcher


def test_add_spec_merges_into_existing_person():
    r = Registry()
    p1 = r.add_spec("John Smith,johnsmith@email.com")
    p2 = r.add_spec("John Smith,Johnny,555-000-1111")
    assert p1 is p2
    assert p1.names == ["John Smith", "Johnny"] and p1.phones == ["555-000-1111"]
    assert r.add_spec("johnsmith@email.com,J-Dawg") is p1  # merge via email too


def test_add_spec_conflict():
    r = Registry()
    r.add_spec("John Smith")
    r.add_spec("Jane Doe")
    with pytest.raises(ValueError):
        r.add_spec("John Smith,Jane Doe")


def test_save_load_roundtrip(tmp_path):
    path = tmp_path / "map.json"
    r = Registry()
    r.add_spec("John Smith,johnsmith@email.com")
    Matcher(r).redact("bob@other.org")
    r.save(path)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    r2 = Registry.load(path)
    assert r2.to_dict() == r.to_dict()


def test_unredact_roundtrip():
    r = Registry()
    r.add_spec("John Smith,johnsmith@email.com")
    r.add_spec("Jane Doe")
    original = "John Smith (johnsmith@email.com) emailed Jane Doe and bob@other.org."
    redacted = Matcher(r).redact(original)
    assert "Smith" not in redacted and "bob" not in redacted
    restored, unresolved = r.unredact(redacted)
    assert restored == original and unresolved == []


def test_unredact_tolerates_llm_mangling():
    r = Registry()
    r.add_spec("John Smith,johnsmith@email.com")
    text = "[person 1]'s email is [ Person 1 email ] (aka [Person 1's email]); [Person 9] is unknown."
    restored, unresolved = r.unredact(text)
    assert restored == (
        "John Smith's email is johnsmith@email.com (aka johnsmith@email.com); [Person 9] is unknown."
    )
    assert unresolved == ["[Person 9]"]
