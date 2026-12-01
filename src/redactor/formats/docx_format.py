"""Word .docx: redacts every XML part under /word/ (body, tables, headers, footers, footnotes,
endnotes, comments, text boxes, tracked deletions, field codes), hyperlink targets, reviewer
names and document properties. Formatting is kept even when a name is split across runs."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from lxml import etree

from ..matcher import Matcher

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
MC_FALLBACK = "{http://schemas.openxmlformats.org/markup-compatibility/2006}Fallback"
XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
W_P, W_T, W_DEL, W_INSTR = W + "p", W + "t", W + "delText", W + "instrText"
TEXT_TAGS = {W_T, W_DEL}
BREAK_TAGS = {W + "tab", W + "br", W + "cr"}
PERSON_ATTRS = {"author": "Author", "initials": "A", "userId": ""}


def redact_file(
    src: Path, matcher: Matcher, text_out: Path | None, same_out: Path | None, warn: Callable[[str], None]
) -> None:
    import docx
    from docx.opc.part import XmlPart

    doc = docx.Document(str(src))
    sections: list[tuple[str, str]] = []

    for part in doc.part.package.iter_parts():
        name = str(part.partname)
        is_xml = part.content_type.endswith("xml")
        if is_xml and (name.startswith("/word/") or name in ("/docProps/app.xml", "/docProps/custom.xml")):
            if isinstance(part, XmlPart):
                root, writeback = part._element, False
            else:
                root, writeback = etree.fromstring(part.blob), True
            if name.startswith("/word/"):
                _redact_word_tree(root, matcher)
                text = _tree_text(root)
                if text.strip():
                    sections.append((name, text))
            else:
                _redact_props_tree(root, matcher)
            if writeback:
                part._blob = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)

        # mailto: links and other external targets live in the relationships, not the text.
        for rel in part.rels.values():
            if rel.is_external:
                target = matcher.redact(rel.target_ref)
                if target != rel.target_ref:
                    rel._target = target

    props = doc.core_properties
    props.author = ""
    props.last_modified_by = ""
    for attr in ("title", "subject", "keywords", "comments", "category"):
        value = getattr(props, attr)
        if value:
            setattr(props, attr, matcher.redact(value))

    if same_out is not None:
        doc.save(str(same_out))
    if text_out is not None:
        text_out.write_text(_join_sections(sections), encoding="utf-8")


def _owner(el: etree._Element) -> etree._Element | None:
    """Nearest enclosing paragraph (text boxes nest paragraphs inside paragraphs)."""
    p = el.getparent()
    while p is not None and p.tag != W_P:
        p = p.getparent()
    return p


def _redact_paragraph(p: etree._Element, matcher: Matcher) -> None:
    nodes: list[tuple[etree._Element, int, int]] = []
    pieces: list[str] = []
    pos = 0
    for el in p.iter(*TEXT_TAGS, *BREAK_TAGS):
        if _owner(el) is not p:
            continue
        s = (el.text or "") if el.tag in TEXT_TAGS else " "
        if el.tag in TEXT_TAGS:
            nodes.append((el, pos, pos + len(s)))
        pieces.append(s)
        pos += len(s)
    if not nodes:
        return
    # Edit right-to-left so earlier offsets stay valid.
    for span in reversed(matcher.find("".join(pieces))):
        first = True
        for el, start, end in nodes:
            if end <= span.start or start >= span.end:
                continue
            text = el.text or ""
            a, b = max(span.start, start) - start, min(span.end, end) - start
            el.text = text[:a] + (span.placeholder if first else "") + text[b:]
            el.set(XML_SPACE, "preserve")
            first = False


def _redact_word_tree(root: etree._Element, matcher: Matcher) -> None:
    for p in root.iter(W_P):
        _redact_paragraph(p, matcher)
    for el in root.iter(W_INSTR):  # field codes, e.g. HYPERLINK "mailto:..."
        if el.text:
            el.text = matcher.redact(el.text)
    for el in root.iter(W + "fldSimple"):
        if el.get(W + "instr"):
            el.set(W + "instr", matcher.redact(el.get(W + "instr")))
    for el in root.iter():  # reviewer / comment author names
        if not isinstance(el.tag, str):
            continue
        for attr, value in el.attrib.items():
            local = etree.QName(attr).localname
            if local in PERSON_ATTRS and value:
                redacted = matcher.redact(value)
                el.set(attr, redacted if redacted != value else PERSON_ATTRS[local])


def _redact_props_tree(root: etree._Element, matcher: Matcher) -> None:
    for el in root.iter():
        if not isinstance(el.tag, str):
            continue
        if etree.QName(el).localname in ("Company", "Manager"):
            el.text = ""
        elif el.text and el.text.strip():
            el.text = matcher.redact(el.text)


def _tree_text(root: etree._Element) -> str:
    lines = []
    for p in root.iter(W_P):
        if any(a.tag == MC_FALLBACK for a in p.iterancestors()):
            continue  # legacy duplicate of a text box
        chunks = []
        for el in p.iter(W_T, *BREAK_TAGS):
            if _owner(el) is p:
                if el.tag == W_T:
                    chunks.append(el.text or "")
                else:
                    chunks.append("\t" if el.tag == W + "tab" else "\n")
        lines.append("".join(chunks))
    return "\n".join(lines)


def _join_sections(sections: list[tuple[str, str]]) -> str:
    sections.sort(key=lambda s: s[0] != "/word/document.xml")  # main body first
    out = []
    for name, text in sections:
        if name != "/word/document.xml":
            out.append(f"\n--- {Path(name).stem} ---\n")
        out.append(text.strip("\n"))
    return "\n".join(out) + "\n"
