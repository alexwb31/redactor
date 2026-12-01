"""The identity registry: who is Person 1, 2, ...; persisted as a local JSON mapping file."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

from .people import Person, email_key, parse_spec, phone_key

FORMAT_VERSION = 1


def person_placeholder(pid: int, attr: str | None = None, index: int = 1) -> str:
    if attr is None:
        return f"[Person {pid}]"
    return f"[Person {pid} {attr}]" if index == 1 else f"[Person {pid} {attr} {index}]"


# Tolerant of what LLMs do to placeholders: case, spacing, "[Person 1's email]".
_PLACEHOLDER_RE = re.compile(
    r"\[\s*(person|email|phone)\s*(\d+)(?:\s*['’]s)?(?:\s+(email|phone)(?:\s*(\d+))?)?\s*\]",
    re.IGNORECASE,
)


class Registry:
    def __init__(self) -> None:
        self.people: list[Person] = []
        # key -> {"n": number, "value": original text}
        self.unknown_emails: dict[str, dict] = {}
        self.unknown_phones: dict[str, dict] = {}

    # ------------------------------------------------------------------ persistence

    @classmethod
    def load(cls, path: Path) -> Registry:
        reg = cls()
        if not path.exists():
            return reg
        data = json.loads(path.read_text(encoding="utf-8"))
        reg.people = [Person.from_dict(p) for p in data.get("people", [])]
        unknown = data.get("unknown", {})
        reg.unknown_emails = dict(unknown.get("emails", {}))
        reg.unknown_phones = dict(unknown.get("phones", {}))
        return reg

    def to_dict(self) -> dict:
        return {
            "version": FORMAT_VERSION,
            "people": [p.to_dict() for p in self.people],
            "unknown": {"emails": self.unknown_emails, "phones": self.unknown_phones},
        }

    def save(self, path: Path) -> None:
        """Write atomically with owner-only permissions: this file holds the real identities."""
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(self.to_dict(), fh, indent=2, ensure_ascii=False)
            fh.write("\n")
        os.replace(tmp, path)

    # ------------------------------------------------------------------ people

    def get(self, pid: int) -> Person:
        for p in self.people:
            if p.id == pid:
                return p
        raise KeyError(pid)

    def add_spec(self, spec: str) -> Person:
        """Add a ``-p`` spec, merging into an existing person if any alias is already known."""
        names, emails, phones = parse_spec(spec)
        if not (names or emails or phones):
            raise ValueError(f"empty person spec: {spec!r}")
        hits = [p for p in self.people if p.overlaps(names, emails, phones)]
        if len(hits) > 1:
            ids = ", ".join(f"Person {p.id}" for p in hits)
            raise ValueError(f"{spec!r} matches several known people ({ids}); split it up")
        if hits:
            person = hits[0]
        else:
            canonical = (names or emails or phones)[0]
            next_id = max((p.id for p in self.people), default=0) + 1
            person = Person(id=next_id, canonical=canonical)
            self.people.append(person)
        person.merge(names, emails, phones)
        return person

    def email_owner(self, email: str) -> int | None:
        k = email_key(email)
        for p in self.people:
            if k in {email_key(e) for e in p.emails}:
                return p.id
        return None

    def phone_owner(self, phone: str) -> int | None:
        k = phone_key(phone)
        for p in self.people:
            if k in {phone_key(x) for x in p.phones}:
                return p.id
        return None

    # ------------------------------------------------------------------ placeholders

    def email_placeholder(self, pid: int, email: str) -> str:
        person = self.get(pid)
        keys = [email_key(e) for e in person.emails]
        if email_key(email) not in keys:
            person.emails.append(email)
            keys.append(email_key(email))
        return person_placeholder(pid, "email", keys.index(email_key(email)) + 1)

    def phone_placeholder(self, pid: int, phone: str) -> str:
        person = self.get(pid)
        keys = [phone_key(x) for x in person.phones]
        if phone_key(phone) not in keys:
            person.phones.append(phone)
            keys.append(phone_key(phone))
        return person_placeholder(pid, "phone", keys.index(phone_key(phone)) + 1)

    @staticmethod
    def _unknown(store: dict[str, dict], key: str, value: str, label: str) -> str:
        if key not in store:
            store[key] = {"n": max((v["n"] for v in store.values()), default=0) + 1, "value": value}
        return f"[{label} {store[key]['n']}]"

    def unknown_email_placeholder(self, email: str) -> str:
        return self._unknown(self.unknown_emails, email_key(email), email, "Email")

    def unknown_phone_placeholder(self, phone: str) -> str:
        return self._unknown(self.unknown_phones, phone_key(phone), phone, "Phone")

    # ------------------------------------------------------------------ unredact

    def unredact(self, text: str) -> tuple[str, list[str]]:
        """Replace placeholders with the real values. Returns (text, unresolved placeholders)."""
        unresolved: list[str] = []

        def lookup(m: re.Match) -> str | None:
            kind, n, attr, idx = m.group(1).lower(), int(m.group(2)), m.group(3), m.group(4)
            if kind == "person":
                try:
                    person = self.get(n)
                except KeyError:
                    return None
                if attr is None:
                    return person.canonical
                values = person.emails if attr.lower() == "email" else person.phones
                i = int(idx or 1) - 1
                return values[i] if 0 <= i < len(values) else None
            store = self.unknown_emails if kind == "email" else self.unknown_phones
            return next((v["value"] for v in store.values() if v["n"] == n), None)

        def repl(m: re.Match) -> str:
            value = lookup(m)
            if value is None:
                unresolved.append(m.group(0))
                return m.group(0)
            return value

        return _PLACEHOLDER_RE.sub(repl, text), unresolved
