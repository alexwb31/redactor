"""PDF via PyMuPDF. The redacted copy uses true redaction: the original glyphs are removed
from the content stream (not just covered), the placeholder is drawn in their place, and
metadata, link targets, annotations, form fields and bookmarks are scrubbed too."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from ..matcher import Matcher, Span, apply_spans

FILL = (0.88, 0.88, 0.88)
FONT = "helv"


def redact_file(
    src: Path, matcher: Matcher, text_out: Path | None, same_out: Path | None, warn: Callable[[str], None]
) -> None:
    import pymupdf

    doc = pymupdf.open(str(src))
    if doc.needs_pass:
        raise ValueError("PDF is password protected")

    page_texts = []
    for page in doc:
        text, boxes = _page_text(page)
        spans = matcher.find(text)
        page_texts.append(apply_spans(text, spans))
        if not text.strip() and page.get_images():
            warn(f"{src.name} page {page.number + 1}: no text layer (scanned image?) -- not redacted, needs OCR")
        if same_out is not None:
            _scrub_page_objects(page, matcher)
            for span in spans:
                _add_redaction(page, boxes, span, pymupdf)
            page.apply_redactions(
                images=pymupdf.PDF_REDACT_IMAGE_NONE,
                graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
                text=pymupdf.PDF_REDACT_TEXT_REMOVE,
            )

    if text_out is not None:
        body = "".join(
            (f"\n--- Page {i} ---\n\n" if i > 1 else "") + t.strip("\n") + "\n" for i, t in enumerate(page_texts, 1)
        )
        text_out.write_text(body, encoding="utf-8")

    if same_out is not None:
        if doc.embfile_count():
            warn(f"{src.name}: has embedded file attachments, which were NOT redacted")
        doc.set_metadata({})
        doc.del_xml_metadata()
        toc = doc.get_toc(simple=True)
        new_toc = [[lvl, matcher.redact(title), pno] for lvl, title, pno in toc]
        if new_toc != toc:
            doc.set_toc(new_toc)
        # garbage=4 drops the now-unreferenced original objects so nothing lingers in the file.
        doc.save(str(same_out), garbage=4, deflate=True, clean=True)
    doc.close()


Box = tuple[tuple[float, float, float, float], tuple[int, int], float]


def _page_text(page) -> tuple[str, list[Box | None]]:
    """Page text built from individual characters, with each character's bbox and line id."""
    chars: list[str] = []
    boxes: list[Box | None] = []
    for b, block in enumerate(page.get_text("rawdict")["blocks"]):
        if block.get("type") != 0:
            continue
        if chars:
            chars.append("\n")
            boxes.append(None)
        for l, line in enumerate(block["lines"]):
            for span in line["spans"]:
                for ch in span["chars"]:
                    chars.append(ch["c"])
                    boxes.append((ch["bbox"], (b, l), span["size"]))
            chars.append("\n")
            boxes.append(None)
    return "".join(chars), boxes


def _add_redaction(page, boxes: list[Box | None], span: Span, pymupdf) -> None:
    lines: dict[tuple[int, int], tuple[object, float]] = {}
    for box in boxes[span.start : span.end]:
        if box is None:
            continue
        bbox, line_id, size = box
        if line_id in lines:
            rect, size0 = lines[line_id]
            lines[line_id] = (rect | pymupdf.Rect(bbox), max(size0, size))
        else:
            lines[line_id] = (pymupdf.Rect(bbox), size)

    for i, (rect, size) in enumerate(lines.values()):
        # Trim the box a little so neighbouring lines/letters aren't caught by the redaction.
        dy = rect.height * 0.12
        rect = pymupdf.Rect(rect.x0 + 0.3, rect.y0 + dy, rect.x1 - 0.3, rect.y1 - dy)
        if rect.is_empty:
            continue
        if i == 0:  # placeholder goes on the first line of a span that wraps
            width = pymupdf.get_text_length(span.placeholder, fontname=FONT, fontsize=1)
            # Shrink the placeholder to fit the box; PyMuPDF silently drops text that doesn't fit.
            fontsize = min(size, rect.height / 1.25, rect.width / width * 0.98)
            page.add_redact_annot(
                rect, text=span.placeholder, fontname=FONT, fontsize=fontsize, fill=FILL, text_color=(0, 0, 0)
            )
        else:
            page.add_redact_annot(rect, fill=FILL)


def _scrub_page_objects(page, matcher: Matcher) -> None:
    for link in page.get_links():
        uri = link.get("uri")
        if uri:
            new = matcher.redact(uri)
            if new != uri:
                link["uri"] = new
                page.update_link(link)
    for annot in page.annots():
        info = annot.info
        title = info.get("title", "")
        new_title = matcher.redact(title)
        changes = {
            "content": matcher.redact(info.get("content", "")),
            "subject": matcher.redact(info.get("subject", "")),
            # The title is the annotation's author: an identity even when not on our list.
            "title": new_title if new_title != title or not title else "Author",
        }
        if any(changes[k] != info.get(k, "") for k in changes):
            annot.set_info(**changes)
            annot.update()
    for widget in page.widgets():
        value = widget.field_value
        if isinstance(value, str) and value:
            new = matcher.redact(value)
            if new != value:
                widget.field_value = new
                widget.update()
