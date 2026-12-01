"""People: parsing ``-p`` specs, classifying aliases and generating name variants."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import asdict, dataclass, field

# --------------------------------------------------------------------------- normalisation

_PUNCT = str.maketrans({"‘": "'", "’": "'", "ʼ": "'", "‐": "-", "‑": "-"})


def normalize(text: str) -> str:
    """Strip accents / compatibility forms and unify apostrophes. Case is preserved."""
    text = unicodedata.normalize("NFKD", text.translate(_PUNCT))
    return "".join(c for c in text if not unicodedata.combining(c))


def name_key(text: str) -> str:
    """Comparison key for names: normalised, case-folded, whitespace collapsed."""
    return " ".join(normalize(text).casefold().split())


def email_key(text: str) -> str:
    return text.strip().casefold()


def phone_key(text: str) -> str:
    """Last 10 digits, so '+1 (555) 123-4567' and '555.123.4567' compare equal."""
    return re.sub(r"\D", "", text)[-10:]


def classify(alias: str) -> str:
    """Return 'email', 'phone' or 'name' for a single alias string."""
    if "@" in alias:
        return "email"
    compact = re.sub(r"[\s().+\-]", "", alias)
    if compact.isdigit() and len(compact) >= 7:
        return "phone"
    return "name"


# --------------------------------------------------------------------------- person model


@dataclass
class Person:
    id: int
    canonical: str
    names: list[str] = field(default_factory=list)
    emails: list[str] = field(default_factory=list)
    phones: list[str] = field(default_factory=list)

    def overlaps(self, names: list[str], emails: list[str], phones: list[str]) -> bool:
        return bool(
            {name_key(n) for n in names} & {name_key(n) for n in self.names}
            or {email_key(e) for e in emails} & {email_key(e) for e in self.emails}
            or {phone_key(p) for p in phones} & {phone_key(p) for p in self.phones}
        )

    def merge(self, names: list[str], emails: list[str], phones: list[str]) -> None:
        for value, bucket, key in (
            *((n, self.names, name_key) for n in names),
            *((e, self.emails, email_key) for e in emails),
            *((p, self.phones, phone_key) for p in phones),
        ):
            if key(value) not in {key(v) for v in bucket}:
                bucket.append(value)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> Person:
        return cls(
            id=int(data["id"]),
            canonical=data["canonical"],
            names=list(data.get("names", [])),
            emails=list(data.get("emails", [])),
            phones=list(data.get("phones", [])),
        )


def parse_spec(spec: str) -> tuple[list[str], list[str], list[str]]:
    """Split a ``-p`` value like ``"John Smith,john@x.com,Johnny"`` into names, emails, phones."""
    buckets: dict[str, list[str]] = {"name": [], "email": [], "phone": []}
    for raw in spec.split(","):
        alias = " ".join(raw.split())
        if alias:
            buckets[classify(alias)].append(alias)
    return buckets["name"], buckets["email"], buckets["phone"]


# --------------------------------------------------------------------------- name variants

_SUFFIXES = {"jr", "sr", "ii", "iii", "iv", "phd", "md", "esq", "dds", "cpa"}
_PARTICLES = {
    "de", "da", "del", "della", "der", "di", "du", "la", "le", "van", "von",
    "den", "ter", "bin", "binti", "al", "el", "dos", "das", "st",
}

_NICKNAME_GROUPS = [
    {"john", "johnny", "jack"},
    {"jonathan", "jon", "jonny"},
    {"william", "will", "bill", "billy", "willy", "liam"},
    {"robert", "rob", "bob", "bobby", "robbie"},
    {"richard", "rich", "rick", "ricky", "dick"},
    {"james", "jim", "jimmy", "jamie"},
    {"michael", "mike", "mikey", "mick"},
    {"thomas", "tom", "tommy"},
    {"christopher", "chris", "topher"},
    {"christina", "christine", "chris", "chrissy", "tina"},
    {"daniel", "dan", "danny"},
    {"matthew", "matt"},
    {"anthony", "tony"},
    {"joseph", "joe", "joey"},
    {"david", "dave", "davey"},
    {"edward", "ed", "eddie", "ted", "ned"},
    {"charles", "charlie", "chuck"},
    {"steven", "stephen", "steve"},
    {"andrew", "andy", "drew"},
    {"benjamin", "ben", "benny"},
    {"samuel", "sam", "sammy"},
    {"samantha", "sam", "sammy"},
    {"alexander", "alex", "xander"},
    {"alexandra", "alex", "lexi", "sandra"},
    {"nicholas", "nick", "nicky"},
    {"timothy", "tim", "timmy"},
    {"patrick", "pat", "paddy"},
    {"patricia", "pat", "patty", "trish"},
    {"gregory", "greg"},
    {"jeffrey", "jeff"},
    {"kenneth", "ken", "kenny"},
    {"ronald", "ron", "ronnie"},
    {"donald", "don", "donnie"},
    {"elizabeth", "liz", "lizzie", "beth", "betty", "eliza"},
    {"katherine", "catherine", "kathryn", "kate", "katie", "kathy", "cathy", "kat"},
    {"margaret", "maggie", "meg", "peggy"},
    {"jennifer", "jen", "jenny"},
    {"jessica", "jess", "jessie"},
    {"rebecca", "becky", "becca"},
    {"susan", "sue", "susie"},
    {"deborah", "debbie", "deb"},
    {"victoria", "vicky", "tori"},
    {"abigail", "abby"},
    {"barbara", "barb"},
    {"kimberly", "kim"},
    {"amanda", "mandy"},
    {"theodore", "theo", "ted", "teddy"},
    {"frederick", "fred", "freddie"},
    {"lawrence", "larry"},
    {"raymond", "ray"},
    {"leonard", "leo", "len", "lenny"},
    {"gerald", "gerry", "jerry"},
    {"peter", "pete"},
    {"philip", "phillip", "phil"},
    {"zachary", "zach", "zack"},
]

NICKNAMES: dict[str, set[str]] = {}
for _group in _NICKNAME_GROUPS:
    for _name in _group:
        NICKNAMES.setdefault(_name, set()).update(_group - {_name})

# Derived nicknames that are also everyday English words are only used in front of a
# surname ("Bill Smith"), never on their own ("will", "rob", "pat" ...).
COMMON_WORDS = {
    "will", "bill", "pat", "rob", "don", "art", "mark", "sue", "ray", "jack", "dick",
    "chuck", "drew", "rich", "ed", "nick", "kit", "kat", "meg", "deb", "barb", "len",
    "kim", "ken", "tina", "jerry", "ted", "ned", "sandra", "fred", "tom", "jim", "ben",
}


def nicknames(first: str) -> list[str]:
    return sorted(n.capitalize() for n in NICKNAMES.get(name_key(first), ()))


@dataclass(frozen=True)
class NameParts:
    first: str
    middles: tuple[str, ...]
    last: str | None  # None for single-word names


def split_name(name: str) -> NameParts:
    toks = normalize(name).split()
    while len(toks) > 2 and toks[-1].strip(".").casefold() in _SUFFIXES:
        toks.pop()
    if len(toks) == 1:
        return NameParts(toks[0], (), None)
    i = len(toks) - 1
    while i > 1 and toks[i - 1].casefold() in _PARTICLES:
        i -= 1
    return NameParts(toks[0], tuple(toks[1:i]), " ".join(toks[i:]))


@dataclass(frozen=True)
class Variant:
    text: str
    derived: bool = True  # generated by us (vs. typed by the user)
    fuzzy: bool = True  # eligible for fuzzy (typo-tolerant) matching

    @property
    def single(self) -> bool:
        return " " not in self.text


def name_variants(name: str) -> list[Variant]:
    """All the ways ``name`` may be written: full, first, last, initials, 'Last, First', nicknames."""
    out: dict[str, Variant] = {}

    def add(text: str, derived: bool = True, fuzzy: bool = True) -> None:
        text = " ".join(text.split())
        if " " not in text and len(text.strip(".")) < 2:
            return  # lone initials are far too ambiguous
        k = name_key(text)
        if k and (k not in out or (out[k].derived and not derived)):
            out[k] = Variant(text, derived, fuzzy)

    add(normalize(name), derived=False)
    parts = split_name(name)
    if parts.last is None:
        return list(out.values())

    f, l, fi = parts.first, parts.last, parts.first[0]
    add(f"{f} {l}", derived=False)
    add(f, derived=False)
    add(l, derived=False)
    if " " in l:  # "de la Cruz" -> also plain "Cruz"
        add(l.split()[-1])
    add(f"{fi}. {l}", fuzzy=False)
    add(f"{l}, {f}")
    add(f"{l}, {fi}.", fuzzy=False)
    if parts.middles:
        mids = " ".join(f"{m[0]}." for m in parts.middles)
        add(f"{f} {mids} {l}", fuzzy=False)
        add(f"{fi}. {mids} {l}", fuzzy=False)
    for nick in nicknames(f):
        add(f"{nick} {l}")
        if nick.casefold() not in COMMON_WORDS:
            add(nick, fuzzy=False)
    return list(out.values())


def email_local_candidates(name: str) -> tuple[set[str], set[str]]:
    """Likely email local-parts for ``name`` (exact set, and a separator-free set for fuzzy use)."""

    def clean(s: str) -> str:
        return re.sub(r"[\W_]", "", name_key(s))

    parts = split_name(name)
    exact: set[str] = set()
    fuzzy: set[str] = set()
    first = clean(parts.first)
    if len(first) >= 3:
        exact.add(first)
    if parts.last is None:
        return exact, fuzzy
    last = clean(parts.last)
    if len(last) >= 3:
        exact.add(last)
    for f in {first, *(clean(n) for n in nicknames(parts.first))}:
        if not f or not last:
            continue
        for sep in ("", ".", "_", "-"):
            exact.update({f + sep + last, last + sep + f, f[0] + sep + last, f + sep + last[0], last + sep + f[0]})
        fuzzy.update({f + last, last + f, f[0] + last})
    return exact, fuzzy
