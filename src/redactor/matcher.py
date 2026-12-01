"""Finding identities in plain text: exact name variants, fuzzy (typo-tolerant) names,
emails and phone numbers. No ML -- just normalisation, regexes and edit distance."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass

from rapidfuzz.distance import OSA

from .mapping import Registry, person_placeholder
from .people import email_local_candidates, name_key, name_variants, normalize, phone_key

EMAIL_RE = re.compile(r"(?<![\w.%+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}(?![\w-])")
PHONE_RE = re.compile(
    r"(?<![\w+])"
    r"(?:\+\d{1,3}[\s.-]?)?"  # country code
    r"(?:\(\d{1,4}\)[\s.-]?)?"  # (area code)
    r"\d{2,4}(?:[\s.-]?\d{2,4}){1,4}"
    r"(?![\w])"
)
_NOT_PHONE = [
    re.compile(r"\d{1,3}(?:\.\d{1,3}){3}"),  # IPv4 address
    re.compile(r"\d{1,4}[./-]\d{1,2}[./-]\d{1,4}"),  # dates
    re.compile(r"\d{4}\s*-\s*\d{4}"),  # year ranges
]
WORD_RE = re.compile(r"[^\W\d_]+(?:['-][^\W\d_]+)*")
_FUZZY_GAP = re.compile(r"[\s,.]{1,4}")

_LEFT = r"(?<!\w)"
# Word boundary on the right, but don't let "Don" match the "Don" in "Don't".
_RIGHT = r"(?!\w)(?!'(?:t|ll|re|ve|d|m)\b)"


@dataclass(frozen=True)
class Span:
    start: int
    end: int
    placeholder: str


def apply_spans(text: str, spans: list[Span]) -> str:
    out, pos = [], 0
    for sp in sorted(spans, key=lambda s: s.start):
        out.append(text[pos : sp.start])
        out.append(sp.placeholder)
        pos = sp.end
    out.append(text[pos:])
    return "".join(out)


def _normalize_with_map(text: str) -> tuple[str, list[int]]:
    """Normalise ``text`` char by char, returning it plus a map from new to original offsets."""
    chars: list[str] = []
    index: list[int] = []
    for i, ch in enumerate(text):
        norm = ch if ch.isascii() else normalize(ch)
        chars.append(norm)
        index.extend([i] * len(norm))
    return "".join(chars), index


def _variant_regex(text: str) -> str:
    """'J. Smith' -> J\\.?\\s*Smith ; 'Smith, John' -> Smith\\s*,\\s*John ; spaces -> \\s+."""
    out: list[str] = []
    loose = False  # previous token ended in punctuation, so the following space is optional
    for tok in text.split():
        if out:
            out.append(r"\s*" if loose else r"\s+")
        if re.fullmatch(r"\w\.", tok):
            out.append(re.escape(tok[0]) + r"\.?")
            loose = True
        elif tok.endswith(","):
            out.append(re.escape(tok[:-1]) + r"\s*,")
            loose = True
        else:
            out.append(re.escape(tok))
            loose = False
    return "".join(out)


def _case_forms(tok: str) -> set[str]:
    return {tok, tok[0].upper() + tok[1:], tok.upper()}


class Matcher:
    """Finds and replaces identities in text, numbering them through a :class:`Registry`."""

    def __init__(
        self,
        registry: Registry,
        *,
        fuzzy: int = 80,
        redact_unknown: bool = True,
        ignore_case: bool = False,
        warn: Callable[[str], None] | None = None,
    ) -> None:
        self.registry = registry
        self.fuzzy = max(0, min(fuzzy, 100))
        self.redact_unknown = redact_unknown
        self.ignore_case = ignore_case
        self.warn = warn or (lambda msg: None)
        self.counts: Counter[str] = Counter()
        self._fuzzy_cache: dict[str, int | None] = {}
        self._build()

    # ------------------------------------------------------------------ setup

    def _build(self) -> None:
        per_person: dict[int, dict[str, object]] = {}
        owners: dict[str, set[int]] = defaultdict(set)
        for person in self.registry.people:
            variants = {}
            for name in person.names:
                for v in name_variants(name):
                    k = name_key(v.text)
                    if k not in variants or (variants[k].derived and not v.derived):
                        variants[k] = v
            per_person[person.id] = variants
            for k in variants:
                owners[k].add(person.id)

        ambiguous = {k for k, ids in owners.items() if len(ids) > 1}
        for k in sorted(ambiguous):
            ids = sorted(owners[k])
            if any(not per_person[i][k].derived for i in ids):
                who = " and ".join(f"Person {i}" for i in ids)
                self.warn(f"'{k}' could be {who}; it will only be redacted as part of a longer, unambiguous name")

        self._name_rx: list[tuple[int, re.Pattern]] = []
        self._fuzzy_multi: dict[int, list[tuple[int, list[str], str]]] = defaultdict(list)
        self._fuzzy_single: list[tuple[int, str]] = []
        for pid, variants in per_person.items():
            ci: set[str] = set()  # case-insensitive alternatives (multi-word variants)
            cs: set[str] = set()  # case-sensitive alternatives (single words must be capitalised)
            for k, v in variants.items():
                if k in ambiguous:
                    continue
                if v.single and not self.ignore_case:
                    cs.update(re.escape(f) for f in _case_forms(v.text))
                else:
                    ci.add(_variant_regex(v.text))
                if v.fuzzy and self.fuzzy:
                    toks = WORD_RE.findall(k)
                    if len(toks) > 1 and all(len(t) >= 2 for t in toks):
                        self._fuzzy_multi[len(toks)].append((pid, toks, " ".join(toks)))
                    elif len(toks) == 1 and len(toks[0]) >= 6:
                        self._fuzzy_single.append((pid, toks[0]))
            for alts, flags in ((ci, re.IGNORECASE), (cs, 0)):
                if alts:
                    body = "|".join(sorted(alts, key=len, reverse=True))
                    self._name_rx.append((pid, re.compile(f"{_LEFT}(?:{body}){_RIGHT}", flags)))

        # Listed phone numbers, tolerant of any formatting between the digits.
        self._phone_rx: list[tuple[int, re.Pattern]] = []
        for person in self.registry.people:
            for phone in person.phones:
                digits = phone_key(phone)
                if len(digits) >= 7:
                    body = r"[\s().-]*".join(digits)
                    rx = rf"(?<![\d+])(?:\+?\d{{1,3}}[\s.-]*)?\(?{body}(?!\d)"
                    self._phone_rx.append((person.id, re.compile(rx)))

        # Email local-part guesses ("jsmith", "john.smith"), minus any shared by two people.
        combos = {p.id: email_local_candidates_all(p.names) for p in self.registry.people}
        counts = Counter(c for exact, _ in combos.values() for c in exact)
        self._email_combos = [
            (pid, {c for c in exact if counts[c] == 1}, fz) for pid, (exact, fz) in combos.items()
        ]

    # ------------------------------------------------------------------ matching

    def find(self, text: str) -> list[Span]:
        """Return non-overlapping spans (in ``text`` offsets) to replace, sorted by position."""
        if not text:
            return []
        norm, index = _normalize_with_map(text)
        cands: list[tuple[int, int, int, str, int | None]] = []  # (priority, start, end, kind, pid)

        for m in EMAIL_RE.finditer(norm):
            cands.append((0, m.start(), m.end(), "email", None))
        for pid, rx in self._phone_rx:
            for m in rx.finditer(norm):
                cands.append((1, m.start(), m.end(), "phone", pid))
        for m in PHONE_RE.finditer(norm):
            if _looks_like_phone(m.group()):
                cands.append((1, m.start(), m.end(), "phone", None))
        for pid, rx in self._name_rx:
            for m in rx.finditer(norm):
                cands.append((2, m.start(), m.end(), "name", pid))
        if self.fuzzy:
            cands.extend(self._fuzzy_candidates(norm))

        # Emails beat phones beat exact names beat fuzzy names; then longest first.
        cands.sort(key=lambda c: (c[0], -(c[2] - c[1]), c[1]))
        taken = bytearray(len(norm))
        selected: list[tuple[int, int, str, str, int | None]] = []
        for _, s, e, kind, pid in cands:
            if 1 in taken[s:e]:
                continue
            start, end = index[s], index[e - 1] + 1
            value = text[start:end]
            owner = self._owner(kind, value, pid)
            if owner is None and not self.redact_unknown:
                continue
            taken[s:e] = b"\x01" * (e - s)
            selected.append((start, end, kind, value, owner))

        # Hand out numbers (new emails, unknown contacts) in reading order.
        spans: list[Span] = []
        for start, end, kind, value, owner in sorted(selected):
            placeholder = self._placeholder(kind, value, owner)
            spans.append(Span(start, end, placeholder))
            self.counts[placeholder] += 1
        return spans

    def redact(self, text: str) -> str:
        return apply_spans(text, self.find(text))

    def _fuzzy_candidates(self, norm: str) -> list[tuple[int, int, int, str, int | None]]:
        threshold = self.fuzzy / 100
        tokens = [(m.start(), m.end(), m.group().casefold()) for m in WORD_RE.finditer(norm)]
        out = []

        for n, variants in self._fuzzy_multi.items():
            for i in range(len(tokens) - n + 1):
                window = tokens[i : i + n]
                if not all(_FUZZY_GAP.fullmatch(norm[a[1] : b[0]]) for a, b in zip(window, window[1:])):
                    continue
                words = [t[2] for t in window]
                joined = " ".join(words)
                hits = {
                    pid
                    for pid, vtoks, vjoined in variants
                    if all(w[0] == v[0] for w, v in zip(words, vtoks))
                    and abs(len(joined) - len(vjoined)) <= 3
                    and OSA.normalized_similarity(joined, vjoined) >= threshold
                }
                if len(hits) == 1:
                    out.append((3, window[0][0], window[-1][1], "name", hits.pop()))

        if self._fuzzy_single:
            for s, e, word in tokens:
                if len(word) < 6 or (not self.ignore_case and not norm[s].isupper()):
                    continue
                if word not in self._fuzzy_cache:
                    hits = {
                        pid
                        for pid, v in self._fuzzy_single
                        if v[0] == word[0]
                        and abs(len(v) - len(word)) <= 2
                        and OSA.normalized_similarity(word, v) >= threshold
                    }
                    self._fuzzy_cache[word] = hits.pop() if len(hits) == 1 else None
                pid = self._fuzzy_cache[word]
                if pid is not None:
                    out.append((3, s, e, "name", pid))
        return out

    # ------------------------------------------------------------------ placeholders

    def _owner(self, kind: str, value: str, pid: int | None) -> int | None:
        """Which person a match belongs to (None: an email/phone of nobody listed)."""
        if pid is not None:
            return pid
        if kind == "email":
            owner = self.registry.email_owner(value)
            return owner if owner is not None else self._attribute_email(value)
        return self.registry.phone_owner(value)

    def _placeholder(self, kind: str, value: str, owner: int | None) -> str:
        reg = self.registry
        if kind == "name":
            return person_placeholder(owner)
        if kind == "email":
            return reg.email_placeholder(owner, value) if owner is not None else reg.unknown_email_placeholder(value)
        return reg.phone_placeholder(owner, value) if owner is not None else reg.unknown_phone_placeholder(value)

    def _attribute_email(self, email: str) -> int | None:
        """Guess the owner of an unlisted email from its local part (jsmith@, john.smith42@ ...)."""
        local = normalize(email.split("@", 1)[0]).casefold().split("+", 1)[0]
        local = re.sub(r"\d+$", "", local)
        hits = {pid for pid, exact, _ in self._email_combos if local in exact}
        if not hits and self.fuzzy:
            bare = re.sub(r"[\W_]", "", local)
            if len(bare) >= 6:
                threshold = max(self.fuzzy, 85) / 100
                hits = {
                    pid
                    for pid, _, fz in self._email_combos
                    if any(OSA.normalized_similarity(bare, c) >= threshold for c in fz)
                }
        return hits.pop() if len(hits) == 1 else None


def email_local_candidates_all(names: list[str]) -> tuple[set[str], set[str]]:
    exact: set[str] = set()
    fuzzy: set[str] = set()
    for name in names:
        e, f = email_local_candidates(name)
        exact |= e
        fuzzy |= f
    return exact, fuzzy


def _looks_like_phone(s: str) -> bool:
    digits = sum(c.isdigit() for c in s)
    if not 7 <= digits <= 15:
        return False
    if any(rx.fullmatch(s) for rx in _NOT_PHONE):
        return False
    has_format = any(c in s for c in " .-()+")
    return has_format or digits in (10, 11)
