"""PDF -> chapter markdown via pymupdf4llm.

One whole-document to_markdown(page_chunks=True) call keeps header-size
calibration consistent; chapters are then assembled from per-page chunks using
the PDF's bookmark tree. Math in PDFs is extracted as plain text glyphs — a
documented limitation of this lightweight engine (see README).
"""

from __future__ import annotations

import contextlib
import io
import os
import re
from pathlib import Path

import pymupdf
import pymupdf4llm

from . import postprocess
from .models import BookConvertError, BookMeta, Chapter, ConversionResult
from .writer import slugify, word_count

_MIN_TEXT_CHARS = 25  # a page with fewer extractable chars counts as textless
_SCANNED_RATIO = 0.2  # below this fraction of text pages the book is skipped
_WARN_RATIO = 0.8
_MAX_CHAPTERS = 120
_FRONT_MATTER_MIN_WORDS = 100


def text_layer_ratio(doc: pymupdf.Document) -> float:
    if doc.page_count == 0:
        return 0.0
    with_text = sum(
        1 for page in doc if len(page.get_text("text").strip()) >= _MIN_TEXT_CHARS
    )
    return with_text / doc.page_count


def chapter_ranges(
    toc: list, page_count: int, warnings: list[str]
) -> list[tuple[str, int, int]] | None:
    """(title, first_page0, last_page0) per chapter from bookmarks, or None."""
    valid = [(lvl, str(title).strip(), page) for lvl, title, page in toc if 1 <= page <= page_count]
    entries = [(t, p - 1) for lvl, t, p in valid if lvl == 1]
    if len(entries) == 1 and sum(1 for lvl, _, _ in valid if lvl == 2) >= 2:
        # Single root bookmark (the book title): its level-2 children are the chapters.
        entries = [(t, p - 1) for lvl, t, p in valid if lvl == 2]

    by_page: dict[int, list[str]] = {}
    for title, p in entries:
        by_page.setdefault(p, []).append(title)
    for p, titles in sorted(by_page.items()):
        if len(titles) > 1:
            warnings.append(f"bookmarks {titles!r} share page {p + 1}; merged into one chapter")
    starts = sorted((p, " / ".join(titles)) for p, titles in by_page.items())

    if not (2 <= len(starts) <= _MAX_CHAPTERS):
        return None
    ranges = []
    for i, (p, title) in enumerate(starts):
        end = starts[i + 1][0] - 1 if i + 1 < len(starts) else page_count - 1
        ranges.append((title, p, max(end, p)))
    return ranges


@contextlib.contextmanager
def _quiet_stdout():
    """Silence stdout at the file-descriptor level.

    MuPDF's C layer writes parser chatter directly to fd 1, which
    contextlib.redirect_stdout cannot intercept.
    """
    sys_level = contextlib.redirect_stdout(io.StringIO())
    saved_fd = os.dup(1)
    devnull_fd = os.open(os.devnull, os.O_WRONLY)
    with sys_level:
        os.dup2(devnull_fd, 1)
        try:
            yield
        finally:
            os.dup2(saved_fd, 1)
            os.close(saved_fd)
            os.close(devnull_fd)


def _collect_media(media_dir: Path) -> dict[str, str | None]:
    """Rename written images to safe names; map original basename -> media/<new>."""
    mapping: dict[str, str | None] = {}
    for f in sorted(media_dir.iterdir()):
        if not f.is_file():
            continue
        stem = slugify(f.stem, fallback="img")
        new_name = f"{stem}{f.suffix.lower()}"
        if new_name != f.name:
            target = media_dir / new_name
            k = 2
            while target.exists():
                target = media_dir / f"{stem}-{k}{f.suffix.lower()}"
                k += 1
            f.rename(target)
            new_name = target.name
        mapping[f.name] = f"media/{new_name}"
    return mapping


class PdfEngine:
    name = "pymupdf4llm"

    def convert(self, source: Path, media_dir: Path, verbose: bool = False) -> ConversionResult:
        try:
            doc = pymupdf.open(source)
        except Exception as e:
            raise BookConvertError(f"cannot open PDF: {e}")

        with doc:
            meta_stub = BookMeta(title=source.stem)
            if doc.is_encrypted:
                return ConversionResult(
                    meta_stub, [], self.name, self._version(),
                    skipped=True, skip_reason="password-protected PDF",
                )

            ratio = text_layer_ratio(doc)
            if ratio < _SCANNED_RATIO:
                return ConversionResult(
                    meta_stub, [], self.name, self._version(),
                    skipped=True,
                    skip_reason=f"no usable text layer on {round((1 - ratio) * 100)}% of pages "
                                "(scanned book?) — OCR is not supported",
                )

            warnings: list[str] = []
            if ratio < _WARN_RATIO:
                warnings.append(
                    f"only {round(ratio * 100)}% of pages have a text layer; "
                    "some pages will come out empty"
                )

            meta = BookMeta(
                title=(doc.metadata.get("title") or "").strip() or source.stem,
                author=(doc.metadata.get("author") or "").strip(),
            )
            toc = doc.get_toc(simple=True)
            ranges = chapter_ranges(toc, doc.page_count, warnings)

            ctx = contextlib.nullcontext() if verbose else _quiet_stdout()
            with ctx:
                chunks = pymupdf4llm.to_markdown(
                    doc,
                    page_chunks=True,
                    write_images=True,
                    image_path=str(media_dir),
                    image_format="png",
                    dpi=150,
                    image_size_limit=0.05,
                    force_text=True,
                    table_strategy="lines_strict",
                    graphics_limit=5000,
                    show_progress=verbose,
                )
            pages_md = [c["text"] for c in chunks]
            if len(pages_md) != doc.page_count:
                raise BookConvertError(
                    f"pymupdf4llm returned {len(pages_md)} chunks for {doc.page_count} pages"
                )
            page_count = doc.page_count

        mapping = _collect_media(media_dir)

        # Assign every page to a chapter (-1 = front matter before the first bookmark).
        titles: dict[int, str] = {}
        if ranges:
            chapter_of = [-1] * page_count
            for ci, (title, start, end) in enumerate(ranges):
                titles[ci] = title
                for p in range(start, min(end, page_count - 1) + 1):
                    chapter_of[p] = ci
        else:
            chapter_of = [0] * page_count
            titles[0] = meta.title

        pages_md = postprocess.strip_headers_footers(pages_md, chapter_of, titles)

        def finish(index: int, title: str, md: str, source_ref: str) -> Chapter:
            md = postprocess.dehyphenate(md)
            md, img_warnings = postprocess.rewrite_image_refs(md, mapping)
            if verbose:
                warnings.extend(img_warnings)
            md = postprocess.normalize_headings(md, title)
            md = postprocess.collapse_blank_lines(md)
            return Chapter(
                index=index,
                title=title,
                markdown=md,
                source_ref=source_ref,
                word_count=word_count(md),
                images=sorted({m for m in re.findall(r"\]\((media/[^)]+)\)", md)}),
            )

        chapters: list[Chapter] = []
        if ranges:
            front_pages = [p for p, c in enumerate(chapter_of) if c == -1]
            if front_pages:
                front_md = "\n\n".join(pages_md[p] for p in front_pages)
                if word_count(front_md) >= _FRONT_MATTER_MIN_WORDS:
                    chapters.append(
                        finish(0, "Front Matter", front_md, f"pages 1-{len(front_pages)}")
                    )
                else:
                    warnings.append(
                        f"dropped {len(front_pages)} near-empty page(s) before the first bookmark"
                    )
            for ci, (title, start, end) in enumerate(ranges):
                md = "\n\n".join(pages_md[p] for p in range(start, min(end, page_count - 1) + 1))
                chapters.append(finish(ci + 1, title, md, f"pages {start + 1}-{end + 1}"))
        else:
            full_md = "\n\n".join(pages_md)
            parts = postprocess.split_markdown_by_headings(full_md)
            if parts:
                warnings.append("no usable PDF bookmarks; chapters derived from H1 headings")
                number = 0
                for title, body in parts:
                    if not title:
                        if word_count(body) < _FRONT_MATTER_MIN_WORDS:
                            continue
                        chapters.append(finish(0, "Front Matter", body, "heading-split"))
                        continue
                    number += 1
                    chapters.append(finish(number, title, body, "heading-split"))
            else:
                warnings.append("no PDF bookmarks and no clear headings; emitted as one chapter")
                chapters.append(finish(1, meta.title, full_md, f"pages 1-{page_count}"))

        if not chapters:
            raise BookConvertError("conversion produced no chapters")
        return ConversionResult(
            meta, chapters, self.name, self._version(), warnings=list(dict.fromkeys(warnings))
        )

    @staticmethod
    def _version() -> str:
        return f"pymupdf4llm {pymupdf4llm.version} + pymupdf {pymupdf.__version__}"
