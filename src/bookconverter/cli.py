"""bookconvert command-line interface.

One bad book never kills the batch: every book is converted inside its own
try/except and reported in the final summary.
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
import traceback
from dataclasses import dataclass
from pathlib import Path

from . import __version__, pandoc
from .epub_engine import EpubEngine
from .models import BookConvertError
from .pdf_engine import PdfEngine
from .writer import find_existing_conversion, sha256_file, write_book

# Registry seam: heavier engines (e.g. marker) can be added here later.
PDF_ENGINES = {"pymupdf": PdfEngine}

SUFFIXES = {".epub", ".pdf"}


@dataclass
class Outcome:
    source: Path
    status: str  # ok | up-to-date | skipped | failed
    detail: str = ""
    chapters: int = 0
    words: int = 0


def discover(paths: list[Path]) -> list[Path]:
    books: list[Path] = []
    for p in paths:
        if p.is_dir():
            books.extend(
                f for f in sorted(p.rglob("*")) if f.is_file() and f.suffix.lower() in SUFFIXES
            )
        elif p.is_file():
            books.append(p)
        else:
            raise SystemExit(f"error: {p} does not exist")
    seen = set()
    unique = []
    for b in books:
        r = b.resolve()
        if r not in seen:
            seen.add(r)
            unique.append(b)
    return unique


def convert_one(
    source: Path, out_root: Path, pdf_engine: str, force: bool, single_file: bool, verbose: bool
) -> Outcome:
    suffix = source.suffix.lower()
    if suffix == ".epub":
        engine = EpubEngine()
    elif suffix == ".pdf":
        engine = PDF_ENGINES[pdf_engine]()
    else:
        return Outcome(source, "skipped", f"unsupported file type {suffix!r}")

    try:
        digest = sha256_file(source)
        existing = find_existing_conversion(out_root, digest, engine.name)
        if existing and not force:
            return Outcome(source, "up-to-date", str(existing))

        tmp = out_root / f".tmp-{source.stem}-{os.getpid()}"
        media_tmp = tmp / "media"
        media_tmp.mkdir(parents=True, exist_ok=True)
        try:
            result = engine.convert(source, media_tmp, verbose=verbose)
            if result.skipped:
                return Outcome(source, "skipped", result.skip_reason)
            book_dir = write_book(
                result, source, out_root, digest, media_tmp=media_tmp, single_file=single_file
            )
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

        if verbose:
            for w in result.warnings:
                print(f"    warning: {w}")
        return Outcome(
            source,
            "ok",
            str(book_dir),
            chapters=len(result.chapters),
            words=sum(c.word_count for c in result.chapters),
        )
    except BookConvertError as e:
        return Outcome(source, "failed", str(e))
    except Exception as e:
        if verbose:
            traceback.print_exc()
        return Outcome(source, "failed", f"unexpected error: {e.__class__.__name__}: {e}")


def print_summary(outcomes: list[Outcome]) -> None:
    name_w = max(len(o.source.name) for o in outcomes)
    print(f"\n{'BOOK':<{name_w}}  {'STATUS':<10}  {'CH':>3}  {'WORDS':>9}  DETAIL")
    for o in outcomes:
        ch = str(o.chapters) if o.chapters else "-"
        words = f"{o.words:,}" if o.words else "-"
        print(f"{o.source.name:<{name_w}}  {o.status:<10}  {ch:>3}  {words:>9}  {o.detail}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="bookconvert",
        description="Convert EPUB/PDF books to chapter-split Markdown for AI ingestion.",
    )
    parser.add_argument("paths", nargs="+", type=Path, help="book files or directories to scan")
    parser.add_argument("-o", "--output", type=Path, default=Path("converted"),
                        help="output directory (default: ./converted)")
    parser.add_argument("--engine", choices=sorted(PDF_ENGINES), default="pymupdf",
                        help="PDF conversion engine (default: pymupdf)")
    parser.add_argument("--force", action="store_true",
                        help="reconvert books that are already up to date")
    parser.add_argument("--single-file", action="store_true",
                        help="additionally write one combined markdown file per book")
    parser.add_argument("-v", "--verbose", action="store_true",
                        help="show warnings, progress and tracebacks")
    parser.add_argument("--version", action="version", version=f"bookconvert {__version__}")
    args = parser.parse_args(argv)

    books = discover(args.paths)
    if not books:
        print("no .epub or .pdf files found", file=sys.stderr)
        return 2

    if any(b.suffix.lower() == ".epub" for b in books) and pandoc.pandoc_version() is None:
        print(
            "error: pandoc is required for EPUB conversion but was not found on PATH\n"
            "       install it (e.g. apt install pandoc) or convert only PDFs",
            file=sys.stderr,
        )
        if all(b.suffix.lower() == ".epub" for b in books):
            return 2

    args.output.mkdir(parents=True, exist_ok=True)

    outcomes = []
    for book in books:
        print(f"converting {book.name} ...", flush=True)
        outcome = convert_one(
            book, args.output, args.engine, args.force, args.single_file, args.verbose
        )
        marker = {"ok": "done", "up-to-date": "up-to-date", "skipped": "SKIPPED", "failed": "FAILED"}
        print(f"  {marker[outcome.status]}: {outcome.detail}")
        outcomes.append(outcome)

    print_summary(outcomes)
    failed = sum(1 for o in outcomes if o.status == "failed")
    if failed == len(outcomes):
        return 2
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
