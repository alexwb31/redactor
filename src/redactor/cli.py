"""Command line interface: ``redactor redact | unredact | people``."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .formats import HANDLERS, get_handler, text_format
from .mapping import Registry
from .matcher import Matcher

DEFAULT_MAP = Path("redactor-map.json")


def warn(msg: str) -> None:
    print(f"warning: {msg}", file=sys.stderr)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="redactor",
        description="Locally redact people's identities from documents before sharing them with LLMs.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    r = sub.add_parser(
        "redact",
        help="redact documents",
        description="Redact documents. Supported: " + ", ".join(sorted(HANDLERS)),
    )
    r.add_argument("files", nargs="+", type=Path, help="documents to redact")
    r.add_argument(
        "-p", "--person", action="append", default=[], metavar="ALIASES",
        help='one person, as comma-separated aliases, e.g. -p "John Smith,johnsmith@email.com,Johnny". '
        "Repeat for each person. People are remembered in the map file.",
    )
    r.add_argument("-o", "--out-dir", type=Path, help="output directory (default: next to each input)")
    r.add_argument("-m", "--map", type=Path, default=DEFAULT_MAP, help=f"mapping file (default: {DEFAULT_MAP})")
    r.add_argument(
        "--output", choices=["text", "same", "both"], default="both",
        help="write redacted plain text, a redacted copy in the original format, or both (default)",
    )
    r.add_argument(
        "--fuzzy", type=int, default=80, metavar="0-100",
        help="similarity needed to count a misspelling as a match (default 80; 0 disables fuzzy matching)",
    )
    r.add_argument(
        "--ignore-case", action="store_true",
        help="also match lowercase single names (e.g. 'john'); more thorough but more false positives",
    )
    r.add_argument(
        "--keep-unknown", action="store_true",
        help="don't redact emails/phone numbers that don't belong to a listed person",
    )

    u = sub.add_parser("unredact", help="restore real identities in text (e.g. an LLM's answer)")
    u.add_argument("file", nargs="?", default="-", help="text file to restore (default: stdin)")
    u.add_argument("-m", "--map", type=Path, default=DEFAULT_MAP, help=f"mapping file (default: {DEFAULT_MAP})")
    u.add_argument("-o", "--output", type=Path, help="write here instead of stdout")

    pe = sub.add_parser("people", help="show who each placeholder refers to")
    pe.add_argument("-m", "--map", type=Path, default=DEFAULT_MAP, help=f"mapping file (default: {DEFAULT_MAP})")
    return parser


def cmd_redact(args: argparse.Namespace) -> int:
    registry = Registry.load(args.map)
    for spec in args.person:
        try:
            registry.add_spec(spec)
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
    if not registry.people and args.keep_unknown:
        print("error: nothing to redact -- pass at least one -p/--person", file=sys.stderr)
        return 2
    if not registry.people:
        warn("no people given (-p); only emails and phone numbers will be redacted")

    matcher = Matcher(
        registry, fuzzy=args.fuzzy, redact_unknown=not args.keep_unknown, ignore_case=args.ignore_case, warn=warn
    )
    status = 0
    out_dirs: set[Path] = set()
    for src in args.files:
        handler = get_handler(src)
        if handler is None:
            warn(f"{src}: unsupported file type '{src.suffix}' (supported: {', '.join(sorted(HANDLERS))})")
            status = 1
            continue
        if not src.is_file():
            warn(f"{src}: no such file")
            status = 1
            continue
        out_dir = args.out_dir or src.parent
        out_dir.mkdir(parents=True, exist_ok=True)
        out_dirs.add(out_dir.resolve())
        suffix = src.suffix.lower()
        if handler is text_format:  # already plain text: one output, same extension
            text_out, same_out = None, out_dir / f"{src.stem}.redacted{suffix}"
        else:  # report.pdf -> report.redacted.pdf + report.redacted.pdf.txt
            same_out = out_dir / f"{src.stem}.redacted{suffix}" if args.output in ("same", "both") else None
            text_out = out_dir / f"{src.stem}.redacted{suffix}.txt" if args.output in ("text", "both") else None

        matcher.counts.clear()
        try:
            handler.redact_file(src, matcher, text_out, same_out, warn)
        except Exception as exc:  # keep going with the other files
            warn(f"{src}: failed: {exc}")
            status = 1
            continue
        total = sum(matcher.counts.values())
        detail = ", ".join(f"{ph} x{n}" for ph, n in sorted(matcher.counts.items()))
        outputs = ", ".join(str(p) for p in (text_out, same_out) if p)
        print(f"{src} -> {outputs}: {total} redaction(s){' (' + detail + ')' if detail else ''}", file=sys.stderr)

    registry.save(args.map)
    if args.map.resolve().parent in out_dirs:
        warn(f"{args.map} holds the real identities and sits next to the redacted files -- don't upload it")
    return status


def cmd_unredact(args: argparse.Namespace) -> int:
    if not args.map.exists():
        print(f"error: mapping file {args.map} not found", file=sys.stderr)
        return 2
    registry = Registry.load(args.map)
    text = sys.stdin.read() if args.file == "-" else Path(args.file).read_text(encoding="utf-8")
    restored, unresolved = registry.unredact(text)
    for ph in sorted(set(unresolved)):
        warn(f"{ph} is not in {args.map}; left as is")
    if args.output:
        args.output.write_text(restored, encoding="utf-8")
    else:
        sys.stdout.write(restored)
    return 0


def cmd_people(args: argparse.Namespace) -> int:
    if not args.map.exists():
        print(f"error: mapping file {args.map} not found", file=sys.stderr)
        return 2
    registry = Registry.load(args.map)
    for p in registry.people:
        print(f"[Person {p.id}]  {p.canonical}")
        aliases = [n for n in p.names if n != p.canonical]
        for label, values in (("aliases", aliases), ("emails", p.emails), ("phones", p.phones)):
            if values:
                print(f"    {label}: {', '.join(values)}")
    for label, store in (("Email", registry.unknown_emails), ("Phone", registry.unknown_phones)):
        for entry in sorted(store.values(), key=lambda v: v["n"]):
            print(f"[{label} {entry['n']}]  {entry['value']}")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    handler = {"redact": cmd_redact, "unredact": cmd_unredact, "people": cmd_people}[args.command]
    return handler(args)


if __name__ == "__main__":
    sys.exit(main())
