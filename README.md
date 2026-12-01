# redactor

Redact people's identities from PDFs, Word documents and text files **locally**, so the
documents can be handed to cloud LLMs and agents without revealing who is in them.

```
Report on John Smith and his manager Jane Doe.      Report on [Person 1] and his manager [Person 2].
Contact: johnsmith@email.com or jsmith@work.com  →  Contact: [Person 1 email] or [Person 1 email 2]
Johnny will present. Mr. Smith agreed.              [Person 1] will present. Mr. [Person 1] agreed.
```

Placeholders are numbered consistently across documents, and `redactor unredact` puts the
real identities back into whatever the LLM sends you. No ML model, nothing leaves your machine.

## Install

```sh
uv sync                      # then run with: uv run redactor ...
# or install as a tool:  uv tool install .
```

## Usage

```sh
# Each -p is one person: comma-separated names, nicknames, emails, phone numbers.
redactor redact contract.pdf notes.docx \
    -p "John Smith,johnsmith@email.com,555-123-4567" \
    -p "Jane Doe,JD" \
    -o redacted/

# -> redacted/contract.redacted.pdf       (true redaction, layout preserved)
#    redacted/contract.redacted.pdf.txt   (plain text, ideal for pasting into an LLM)
#    redacted/notes.redacted.docx
#    redacted/notes.redacted.docx.txt
#    ./redactor-map.json                  (who is who -- keep this private!)

# People are remembered, so later documents keep the same numbering without repeating -p:
redactor redact another.pdf -o redacted/

# Restore names in the LLM's answer (file or stdin):
pbpaste | redactor unredact
redactor unredact answer.txt -o answer.real.txt

# Who is Person 1?
redactor people
```

| Option | Meaning |
|---|---|
| `-p, --person ALIASES` | One person, as comma-separated aliases. The first name given is used by `unredact`. Repeatable. |
| `-o, --out-dir DIR` | Where to write outputs (default: next to each input). |
| `-m, --map FILE` | Mapping file (default `./redactor-map.json`). Use one per project to keep numbering separate. |
| `--output text\|same\|both` | Plain text, a redacted copy in the original format, or both (default). |
| `--fuzzy N` | Similarity (0-100) for typo matching; default 80, `0` turns it off. |
| `--ignore-case` | Also match lowercase single names (`john`). More thorough, more false positives. |
| `--keep-unknown` | Don't redact emails/phones that don't belong to a listed person (default: they become `[Email N]` / `[Phone N]`). |

Supported inputs: `.pdf`, `.docx`, `.txt`, `.md`, `.csv`, `.json`.

## What gets matched

From `-p "John Michael Smith"` the tool automatically matches:

- **Name forms**: `John Michael Smith`, `John Smith`, `John`, `Smith`, `J. Smith`, `J Smith`,
  `John M. Smith`, `Smith, John`, `Smith, J.`, possessives (`Smith's`), any case for multi-word
  forms, and accents ignored (`Jöhn` = `John`).
- **Nicknames**: `Johnny Smith`, `Johnny`, `Jack Smith` (built-in table; nicknames that are
  ordinary words, like *Will* or *Bill*, are only matched together with the surname).
- **Typos / OCR errors**: `Jon Smtih` (edit-distance based; first letters must agree).
- **Related emails**: `jsmith@work.com`, `john.smith42@corp.io` are linked to John Smith
  automatically and get their own `[Person 1 email N]` placeholder.
- **Phone numbers**: listed numbers in any formatting (`(555) 123-4567` = `555.123.4567`).

Single words (`John`, `Smith`) must be capitalised to match (unless `--ignore-case`), so
"the smith forged it" is left alone. If two listed people share a first or last name, that
word alone is ambiguous: it is skipped with a warning, and only the full names are redacted.

**Fuzzy matching errs on the side of redacting**: with John Smith listed, a *Joan Smith* would
also be redacted as `[Person 1]`, unless you list her too (exact matches win over fuzzy ones).

## What gets scrubbed

- **PDF**: page text (the glyphs are removed from the file, not just covered), link targets
  (`mailto:`), annotation text and authors, form field values, bookmarks, and metadata.
  Pages that are only scanned images have no text to redact and produce a warning (no OCR).
  Embedded file attachments are not processed (warning).
- **DOCX**: body, tables (nested too), headers, footers, footnotes, endnotes, comments, text
  boxes, tracked deletions, field codes, hyperlink targets, reviewer/comment author names,
  and document properties (author, last modified by, company, title...). Run formatting is
  preserved even when a name is split across differently formatted runs.

Not handled: names inside images, and other formats (`.xlsx`, `.pptx`, `.odt`). New formats
can be added as a handler in `src/redactor/formats/`.

## The mapping file

`redactor-map.json` contains the real identities (written with `0600` permissions). Don't
upload it alongside the redacted files; the tool warns you if it sits in the output directory.
It is `.gitignore`d in this repo.

## Development

```sh
uv run pytest
```

PyMuPDF is pinned below 2.0: PyMuPDF 2.x (MuPDF 1.28.5+) shifts the text after a redaction to
the left, overlapping the redaction box. `test_pdf_layout_preserved` catches this if you
upgrade. Note that PyMuPDF is AGPL-licensed.
