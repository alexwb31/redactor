"""Plain text / Markdown / CSV."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from ..matcher import Matcher


def read_text(path: Path) -> str:
    data = path.read_bytes()
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("latin-1")


def redact_file(
    src: Path, matcher: Matcher, text_out: Path | None, same_out: Path | None, warn: Callable[[str], None]
) -> None:
    redacted = matcher.redact(read_text(src))
    for out in {p for p in (text_out, same_out) if p is not None}:
        out.write_text(redacted, encoding="utf-8")
