"""Format handlers. Each module exposes::

    redact_file(src, matcher, text_out, same_out, warn) -> None

writing redacted plain text to ``text_out`` and/or a redacted copy in the original
format to ``same_out`` (either may be ``None``).
"""

from __future__ import annotations

from pathlib import Path
from types import ModuleType

from . import docx_format, pdf_format, text_format

HANDLERS: dict[str, ModuleType] = {
    ".txt": text_format,
    ".md": text_format,
    ".markdown": text_format,
    ".csv": text_format,
    ".json": text_format,
    ".docx": docx_format,
    ".pdf": pdf_format,
}


def get_handler(path: Path) -> ModuleType | None:
    return HANDLERS.get(path.suffix.lower())
