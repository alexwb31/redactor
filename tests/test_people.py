from redactor.people import classify, email_local_candidates, name_variants, parse_spec, split_name


def texts(name):
    return {v.text for v in name_variants(name)}


def test_classify():
    assert classify("john@x.com") == "email"
    assert classify("+1 (555) 123-4567") == "phone"
    assert classify("John Smith") == "name"
    assert classify("Agent 47") == "name"


def test_parse_spec():
    assert parse_spec(" John  Smith , johnsmith@email.com,Johnny, 555-123-4567,") == (
        ["John Smith", "Johnny"],
        ["johnsmith@email.com"],
        ["555-123-4567"],
    )


def test_basic_variants():
    v = texts("John Smith")
    assert {"John Smith", "John", "Smith", "J. Smith", "Smith, John", "Smith, J.", "Johnny Smith", "Johnny"} <= v
    # "Jack" is a nickname of John but also a common word, so only with the surname
    assert "Jack Smith" in v and "Jack" not in v


def test_middle_names_suffixes_particles():
    v = texts("John Michael Smith Jr.")
    assert {"John M. Smith", "J. M. Smith", "John Smith"} <= v
    parts = split_name("Maria de la Cruz")
    assert parts.last == "de la Cruz" and parts.middles == ()
    assert "Cruz" in texts("Maria de la Cruz")


def test_accents_normalised():
    assert "Jose Garcia" in texts("José García")


def test_single_word_alias():
    assert texts("Johnny") == {"Johnny"}
    assert texts("J") == set()  # lone initial is too ambiguous


def test_email_candidates():
    exact, fuzzy = email_local_candidates("John Smith")
    assert {"jsmith", "john.smith", "smithj", "john_smith", "johnsmith", "smith"} <= exact
    assert "johnsmith" in fuzzy
