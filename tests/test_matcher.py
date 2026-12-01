import pytest

from redactor.mapping import Registry
from redactor.matcher import Matcher


@pytest.fixture
def reg():
    r = Registry()
    r.add_spec("John Smith,johnsmith@email.com")
    r.add_spec("Jane Doe,555-123-4567")
    return r


def redact(reg, text, **kw):
    return Matcher(reg, **kw).redact(text)


@pytest.mark.parametrize(
    "text",
    [
        "John Smith", "JOHN SMITH", "john smith", "Smith", "John", "J. Smith", "J Smith",
        "Smith, John", "Johnny", "Johnny Smith", "Jöhn Smíth", "Jon Smtih", "John\nSmith",
    ],
)
def test_name_forms(reg, text):
    assert redact(reg, f"Hello {text} there.") == "Hello [Person 1] there."


def test_possessive_and_title(reg):
    assert redact(reg, "Dr. Smith's notes") == "Dr. [Person 1]'s notes"


def test_two_people_numbered(reg):
    assert redact(reg, "Jane Doe and John Smith") == "[Person 2] and [Person 1]"


@pytest.mark.parametrize(
    "text",
    [
        "Smithson is a different name.",
        "I will call tomorrow.",
        "Don't do that.",  # 'Don' is no one here, but make sure apostrophes don't break things
        "the smith forged it",  # lowercase single word: not a name unless --ignore-case
        "Johnson and Janet",
        "Dates like 2024-11-30 and 12.05.2024, ranges 2019-2024, IP 10.0.0.1.",
    ],
)
def test_no_false_positives(reg, text):
    assert redact(reg, text) == text


def test_ignore_case(reg):
    assert redact(reg, "ask john", ignore_case=True) == "ask [Person 1]"


def test_fuzzy_off(reg):
    assert redact(reg, "Jon Smtih", fuzzy=0) == "Jon Smtih"


def test_emails(reg):
    out = redact(reg, "johnsmith@email.com, jsmith@work.com, john.smith42@corp.io, bob@other.org")
    assert out == "[Person 1 email], [Person 1 email 2], [Person 1 email 3], [Email 1]"
    assert reg.get(1).emails == ["johnsmith@email.com", "jsmith@work.com", "john.smith42@corp.io"]


def test_keep_unknown(reg):
    assert redact(reg, "mail bob@other.org", redact_unknown=False) == "mail bob@other.org"


def test_phones(reg):
    out = redact(reg, "Call (555) 123-4567 or 555.123.4567 or +44 20 7946 0958.")
    assert out == "Call [Person 2 phone] or [Person 2 phone] or [Phone 1]."


def test_ambiguous_first_name_is_dropped():
    r = Registry()
    r.add_spec("John Smith")
    r.add_spec("John Doe")
    warnings = []
    m = Matcher(r, warn=warnings.append)
    assert m.redact("John Smith met John Doe; John left.") == "[Person 1] met [Person 2]; John left."
    assert any("'john'" in w for w in warnings)


def test_numbering_stable_across_matchers(reg):
    redact(reg, "bob@other.org")
    assert redact(reg, "alice@x.org and bob@other.org") == "[Email 2] and [Email 1]"
