# bookconverter

Convert EPUB and PDF books into clean, chapter-split Markdown for AI ingestion
(wiki pages, RAG corpora, LLM context).

Each book becomes a folder of per-chapter markdown files with YAML frontmatter,
a `manifest.json` index, and extracted images:

```text
converted/
└── clean-code/
    ├── manifest.json          # book meta, source SHA256, ordered chapter list
    ├── 00-front-matter.md     # only when substantial
    ├── 01-clean-code.md
    ├── 02-meaningful-names.md
    └── media/
        └── fig-2-1.png
```

Every chapter file:

```markdown
---
book: Clean Code
author: Robert C. Martin
chapter: 2
title: Meaningful Names
source: clean-code.epub
---

# Meaningful Names
...
```

Exactly one H1 per file (the chapter title), body headings normalized beneath it —
so heading-aware chunkers can split cleanly on structure.

## Setup

```bash
cd ~/bookconverter
uv venv .venv && uv pip install -e . --group dev   # or: python3 -m venv .venv && .venv/bin/pip install -e .
```

Requires system `pandoc` for EPUB conversion (`apt install pandoc`). PDFs work without it.

## Usage

```bash
.venv/bin/bookconvert ~/books -o converted            # convert every .epub/.pdf under ~/books
.venv/bin/bookconvert book.epub other.pdf -o out -v   # specific files, verbose warnings
.venv/bin/bookconvert ~/books -o out --force          # reconvert even if up to date
.venv/bin/bookconvert ~/books -o out --single-file    # also emit one combined .md per book
```

- Re-runs are **idempotent**: a book whose SHA256 already appears in an output
  manifest is skipped (`--force` overrides).
- One bad book never kills the batch; a summary table and exit code
  (0 ok / 1 partial / 2 total failure) report what happened.
- DRM-protected EPUBs and scanned PDFs (no text layer) are **skipped with a
  reason**, never converted into garbage.

## How it converts

| Source | Pipeline |
|--------|----------|
| EPUB | `ebooklib` reads spine order, TOC, metadata and images; each chapter's XHTML goes through `pandoc -f html -t gfm-tex_math_gfm-raw_html --wrap=none` |
| PDF  | one whole-document `pymupdf4llm.to_markdown(page_chunks=True)` call; chapters assembled from bookmark page ranges |

Chapter boundaries: EPUB TOC entries mapped onto spine files (an entry spanning
several files, or several entries in one file, both work); PDF bookmarks with
fallbacks to H1-splitting, then single-chapter.

Shared cleanup passes (all skip fenced code): running header/footer removal by
cross-page line-signature frequency, page-number removal, hyphenation repair,
heading normalization, image-ref rewriting to `media/`, decorative-image
dropping (< 40px), blank-line collapsing.

## Known limitations

- **Math in PDFs** is extracted as plain glyph text and often garbles — a
  limitation of lightweight text extraction. EPUB math (MathML) converts
  properly to `$...$` / `$$...$$` LaTeX. If you need faithful PDF math, plug a
  heavier ML engine (e.g. `marker`) into the `PDF_ENGINES` registry in
  `cli.py` — the `Engine` protocol in `models.py` is the seam.
- **PDF chapters split at page granularity**: a chapter starting mid-page keeps
  that page's leading lines. Harmless for retrieval.
- **EPUB footnotes** become `[¹](#fn1)` links plus trailing note paragraphs,
  not markdown `[^1]` footnotes.
- Scanned PDFs are skipped; OCR is out of scope by design.
- PyMuPDF is AGPL-3.0 — fine for personal/internal use; review before
  redistributing this tool.

## Tests

```bash
.venv/bin/python -m pytest        # 88 tests, no network, no real books needed
```

Fixtures are synthesized at test time (`tests/conftest.py`): an EPUB with code,
tables, MathML, images and a chapter spanning two spine files; a PDF with
running headers, footers, bookmarks, hyphenation and an embedded image.
