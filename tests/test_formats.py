"""End-to-end tests: build real DOCX/PDF files, redact them through the CLI, and check that
no identity survives anywhere we can extract text from."""

import json
import re

import docx
import pymupdf
import pytest
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

from redactor.cli import main

PEOPLE = ["-p", "John Smith,johnsmith@email.com", "-p", "Jane Doe"]
LEAKS = re.compile(r"smith|jane|doe\b|johnny|555|7946", re.IGNORECASE)


def run(tmp_path, *files, extra=()):
    map_path = tmp_path / "map.json"
    rc = main(["redact", *map(str, files), "-o", str(tmp_path / "out"), "-m", str(map_path), *PEOPLE, *extra])
    assert rc == 0
    return tmp_path / "out", map_path


# --------------------------------------------------------------------------- DOCX


def make_docx(path):
    d = docx.Document()
    d.core_properties.author = "John Smith"
    d.core_properties.title = "Notes about Jane Doe"
    d.sections[0].header.paragraphs[0].text = "Prepared by Jane Doe"
    p = d.add_paragraph("Meeting with ")
    p.add_run("Jo").bold = True  # name split across runs with different formatting
    p.add_run("hn Sm").italic = True
    p.add_run("ith about the budget.")
    d.add_paragraph("Johnny emailed jsmith@work.com and called 555-867-5309.")
    table = d.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "Owner"
    table.cell(0, 1).text = "J. Smith"
    nested = table.cell(0, 1).add_table(rows=1, cols=1)
    nested.cell(0, 0).text = "Backup: Jane"
    # mailto hyperlink whose target lives in the relationships part
    link_p = d.add_paragraph()
    r_id = d.part.relate_to("mailto:johnsmith@email.com", RT.HYPERLINK, is_external=True)
    link = OxmlElement("w:hyperlink")
    link.set(qn("r:id"), r_id)
    run_el = OxmlElement("w:r")
    t = OxmlElement("w:t")
    t.text = "contact"
    run_el.append(t)
    link.append(run_el)
    link_p._p.append(link)
    # review comment by a listed person
    para = d.add_paragraph("Final remarks.")
    d.add_comment(para.runs, text="Jane Doe should review", author="John Smith", initials="JS")
    d.save(path)


def docx_all_text(path):
    """Every text node and attribute in the package, plus relationship targets."""
    d = docx.Document(str(path))
    chunks = []
    for part in d.part.package.iter_parts():
        if part.content_type.endswith("xml"):
            chunks.append(part.blob.decode("utf-8", "replace"))
        chunks.extend(rel.target_ref for rel in part.rels.values() if rel.is_external)
    return "\n".join(chunks)


def test_docx(tmp_path):
    src = tmp_path / "notes.docx"
    make_docx(src)
    out, map_path = run(tmp_path, src)

    text = (out / "notes.redacted.docx.txt").read_text()
    assert not LEAKS.search(text), text
    assert "Meeting with [Person 1] about the budget." in text
    assert "[Person 1] emailed [Person 1 email 2] and called [Phone 1]." in text
    assert "Prepared by [Person 2]" in text
    assert "Backup: [Person 2]" in text

    redacted = out / "notes.redacted.docx"
    assert not LEAKS.search(docx_all_text(redacted))
    d = docx.Document(str(redacted))
    assert d.core_properties.author == ""
    assert d.core_properties.title == "Notes about [Person 2]"
    meeting = d.paragraphs[0]
    assert meeting.text == "Meeting with [Person 1] about the budget."
    assert meeting.runs[1].bold  # placeholder took the formatting of the first run of the name

    people = json.loads(map_path.read_text())["people"]
    assert people[0]["emails"] == ["johnsmith@email.com", "jsmith@work.com"]


# --------------------------------------------------------------------------- PDF


def make_pdf(path):
    doc = pymupdf.open()
    page = doc.new_page()
    lines = [
        "Report on John Smith and his manager Jane Doe.",
        "Contact: johnsmith@email.com or 555-867-5309.",
        "Johnny will present. Mr. Smith agreed.",
        "Neighbour line must survive intact.",
        "Typo check: Jon Smtih signed off.",
    ]
    for i, line in enumerate(lines):
        page.insert_text((72, 72 + i * 13), line, fontsize=11)  # tight line spacing
    page.insert_link({"kind": pymupdf.LINK_URI, "from": pymupdf.Rect(72, 80, 300, 92), "uri": "mailto:johnsmith@email.com"})
    annot = page.add_text_annot((400, 72), "Ask Jane Doe")
    annot.set_info(title="John Smith")
    annot.update()
    doc.set_metadata({"author": "John Smith", "title": "Jane Doe review"})
    doc.set_toc([[1, "About John Smith", 1]])
    doc.save(path)


def line_words(page):
    """Words grouped into lines by vertical centre, each line sorted left to right."""
    lines: list[tuple[float, list]] = []
    for w in sorted(page.get_text("words"), key=lambda w: (w[1] + w[3]) / 2):
        centre = (w[1] + w[3]) / 2
        if lines and abs(lines[-1][0] - centre) < 3:
            lines[-1][1].append(w)
        else:
            lines.append((centre, [w]))
    return [sorted(ws, key=lambda w: w[0]) for _, ws in lines]


def visual_lines(page):
    return [" ".join(w[4] for w in ws) for ws in line_words(page)]


def test_pdf(tmp_path):
    src = tmp_path / "report.pdf"
    make_pdf(src)
    out, _ = run(tmp_path, src)

    text = (out / "report.redacted.pdf.txt").read_text()
    assert not LEAKS.search(text), text
    assert "Report on [Person 1] and his manager [Person 2]." in text

    doc = pymupdf.open(out / "report.redacted.pdf")
    page = doc[0]
    assert not LEAKS.search(page.get_text())
    assert visual_lines(page) == [
        "Report on [Person 1] and his manager [Person 2] .",
        "Contact: [Person 1 email] or [Phone 1] .",
        "[Person 1] will present. Mr. [Person 1] agreed.",
        "Neighbour line must survive intact.",
        "Typo check: [Person 1] signed off.",
    ]
    assert not any(v for v in doc.metadata.values() if v and LEAKS.search(v))
    assert all("johnsmith" not in (link.get("uri") or "") for link in page.get_links())
    for annot in page.annots():
        assert not LEAKS.search(annot.info["content"] + annot.info["title"])
    assert doc.get_toc() == [[1, "About [Person 1]", 1]]
    raw = (out / "report.redacted.pdf").read_bytes()
    assert b"Smith" not in raw


def test_pdf_layout_preserved(tmp_path):
    """Text after a redaction must stay where it was (PyMuPDF 2.x shifts it left)."""
    src = tmp_path / "report.pdf"
    make_pdf(src)
    out, _ = run(tmp_path, src)
    before = pymupdf.open(src)[0].get_text("words")
    after_page = pymupdf.open(out / "report.redacted.pdf")[0]
    kept = {(w[4], round(w[1])): w[0] for w in after_page.get_text("words")}
    for w in before:
        if (w[4], round(w[1])) in kept:
            assert kept[(w[4], round(w[1]))] == pytest.approx(w[0], abs=0.5), w[4]
    # and placeholders don't overlap the words that follow them
    for words in line_words(after_page):
        for a, b in zip(words, words[1:]):
            assert a[2] <= b[0] + 0.5, (a[4], b[4])


def test_text_and_unredact(tmp_path, capsys):
    src = tmp_path / "chat.md"
    src.write_text("# Notes\nJane Doe met John Smith (johnsmith@email.com).\n")
    out, map_path = run(tmp_path, src)
    redacted = (out / "chat.redacted.md").read_text()
    assert redacted == "# Notes\n[Person 2] met [Person 1] ([Person 1 email]).\n"

    llm_answer = tmp_path / "answer.txt"
    llm_answer.write_text("[Person 1] should email [Person 2]; reach him at [Person 1 email].")
    assert main(["unredact", str(llm_answer), "-m", str(map_path)]) == 0
    assert capsys.readouterr().out == "John Smith should email Jane Doe; reach him at johnsmith@email.com."


def test_unsupported(tmp_path):
    src = tmp_path / "x.xyz"
    src.write_text("John Smith")
    assert main(["redact", str(src), "-m", str(tmp_path / "m.json"), *PEOPLE]) == 1


@pytest.mark.parametrize("output,expected", [("text", {"a.redacted.pdf.txt"}), ("same", {"a.redacted.pdf"})])
def test_output_modes(tmp_path, output, expected):
    src = tmp_path / "a.pdf"
    make_pdf(src)
    out, _ = run(tmp_path, src, extra=["--output", output])
    assert {p.name for p in out.iterdir()} == expected


def test_same_stem_different_formats_do_not_collide(tmp_path):
    make_pdf(tmp_path / "sample.pdf")
    make_docx(tmp_path / "sample.docx")
    out, _ = run(tmp_path, tmp_path / "sample.pdf", tmp_path / "sample.docx")
    assert {p.name for p in out.iterdir()} == {
        "sample.redacted.pdf", "sample.redacted.pdf.txt", "sample.redacted.docx", "sample.redacted.docx.txt",
    }
    assert "Report on" in (out / "sample.redacted.pdf.txt").read_text()
    assert "Meeting with" in (out / "sample.redacted.docx.txt").read_text()
