"""EPUB -> chapter markdown via ebooklib (structure) + pandoc (HTML conversion).

Reading order comes from the spine (manifest order is NOT reading order).
Chapter boundaries come from the TOC; one TOC entry may span several spine
documents, and several TOC entries may share one document.
"""

from __future__ import annotations

import posixpath
import re
import zipfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from importlib.metadata import version as pkg_version
from pathlib import Path

import ebooklib
from bs4 import BeautifulSoup
from ebooklib import epub

from . import pandoc, postprocess
from .models import BookConvertError, BookMeta, Chapter, ConversionResult
from .writer import word_count

# encryption.xml algorithms that are mere font obfuscation, not DRM
_FONT_OBFUSCATION = (
    "http://www.idpf.org/2008/embedding",
    "http://ns.adobe.com/pdf/enc#RC",
)
_MIN_IMAGE_SIDE = 40  # px; smaller images are dropped as decorative
_TINY_CHAPTER_WORDS = 20


@dataclass
class TocEntry:
    depth: int
    title: str
    href: str  # normalized, fragment removed
    fragment: str = ""


@dataclass
class ChapterGroup:
    title: str  # "" when untitled (front matter / fallback)
    doc_hrefs: list[str]
    toc_titled: bool
    is_front: bool = False
    markdown: str | None = None  # pre-rendered body (heading-split recovery path)


def check_drm(path: Path) -> str | None:
    """Return a skip reason when the EPUB is DRM-encrypted, else None."""
    try:
        with zipfile.ZipFile(path) as zf:
            if "META-INF/encryption.xml" not in zf.namelist():
                return None
            xml = zf.read("META-INF/encryption.xml")
    except (zipfile.BadZipFile, OSError) as e:
        raise BookConvertError(f"unreadable EPUB container: {e}")
    algorithms = re.findall(rb'Algorithm="([^"]+)"', xml)
    foreign = [a for a in algorithms if a.decode("utf-8", "replace") not in _FONT_OBFUSCATION]
    if foreign:
        return "DRM-protected EPUB (encryption.xml present)"
    return None  # only font obfuscation; text is unaffected


def _first_meta(book: epub.EpubBook, name: str) -> str:
    try:
        values = book.get_metadata("DC", name)
    except Exception:
        return ""
    return str(values[0][0]).strip() if values else ""


def extract_meta(book: epub.EpubBook, fallback_title: str) -> BookMeta:
    return BookMeta(
        title=_first_meta(book, "title") or fallback_title,
        author=_first_meta(book, "creator"),
        language=_first_meta(book, "language"),
        identifier=_first_meta(book, "identifier"),
    )


def _norm_href(href: str) -> str:
    return posixpath.normpath(href.split("#")[0].lstrip("./"))


def _is_nav(item) -> bool:
    return isinstance(item, epub.EpubNav) or "nav" in (getattr(item, "properties", None) or [])


def spine_documents(book: epub.EpubBook, warnings: list[str]) -> list[tuple[str, object]]:
    """Reading-order documents as (normalized_href, item), linear only, nav excluded."""
    docs = []
    for entry in book.spine:
        idref, linear = entry if isinstance(entry, tuple) else (entry, "yes")
        item = book.get_item_with_id(idref)
        if item is None:
            warnings.append(f"spine references unknown item id {idref!r}")
            continue
        if item.get_type() != ebooklib.ITEM_DOCUMENT or _is_nav(item):
            continue
        if str(linear).lower() == "no":
            continue
        docs.append((_norm_href(item.file_name), item))
    return docs


def flatten_toc(book: epub.EpubBook) -> list[TocEntry]:
    entries: list[TocEntry] = []

    def walk(items, depth: int):
        for it in items:
            if isinstance(it, tuple) and len(it) == 2:
                section, children = it
                href = getattr(section, "href", "") or ""
                title = (getattr(section, "title", "") or "").strip()
                raw = href.split("#")
                entries.append(
                    TocEntry(depth, title, _norm_href(href) if href else "",
                             raw[1] if len(raw) > 1 else "")
                )
                walk(children, depth + 1)
            elif isinstance(it, (list, tuple)):
                walk(it, depth)
            else:
                href = getattr(it, "href", "") or ""
                title = (getattr(it, "title", "") or "").strip()
                if not href and not title:
                    continue
                raw = href.split("#")
                entries.append(
                    TocEntry(depth, title, _norm_href(href) if href else "",
                             raw[1] if len(raw) > 1 else "")
                )

    walk(book.toc or [], 0)
    return entries


def _title_from_html(html: bytes) -> str:
    soup = BeautifulSoup(html, "lxml")
    for tag in ("h1", "h2", "h3", "title"):
        el = soup.find(tag)
        if el and el.get_text(strip=True):
            return el.get_text(" ", strip=True)
    return ""


def group_chapters(
    spine: list[tuple[str, object]], toc: list[TocEntry], warnings: list[str]
) -> list[ChapterGroup]:
    spine_index = {href: i for i, href in enumerate(h for h, _ in spine)}
    base_index = {}
    for href, _ in spine:
        base_index.setdefault(posixpath.basename(href), []).append(href)

    def locate(href: str) -> int | None:
        if href in spine_index:
            return spine_index[href]
        candidates = base_index.get(posixpath.basename(href), [])
        if len(candidates) == 1:  # unique basename match tolerates path-relativity quirks
            return spine_index[candidates[0]]
        return None

    # Anchors: shallowest TOC depth that yields >= 2 spine-mapped, href-bearing entries.
    anchors: list[tuple[int, str]] = []  # (spine_idx, title)
    for max_depth in (0, 1, 2):
        seen: dict[int, str] = {}
        for e in toc:
            if e.depth > max_depth or not e.href:
                continue
            idx = locate(e.href)
            if idx is None:
                warnings.append(f"TOC entry {e.title!r} -> {e.href!r} not in spine; ignored")
                continue
            if idx not in seen:  # several entries into one doc: first one names the chapter
                seen[idx] = e.title
        if len(seen) >= 2:
            anchors = sorted(seen.items())
            break

    if not anchors:
        # No usable TOC: every spine doc is its own chapter, titled from its content.
        if toc:
            warnings.append("TOC could not be mapped to the spine; falling back to one chapter per file")
        return [ChapterGroup("", [href], toc_titled=False) for href, _ in spine]

    groups: list[ChapterGroup] = []
    first_idx = anchors[0][0]
    if first_idx > 0:
        groups.append(
            ChapterGroup("", [h for h, _ in spine[:first_idx]], toc_titled=False, is_front=True)
        )
    for k, (idx, title) in enumerate(anchors):
        end = anchors[k + 1][0] if k + 1 < len(anchors) else len(spine)
        groups.append(ChapterGroup(title, [h for h, _ in spine[idx:end]], toc_titled=True))
    return groups


def extract_images(book: epub.EpubBook, media_dir: Path, warnings: list[str]) -> dict[str, str | None]:
    """Write book images into media_dir; return href/basename -> 'media/<name>' | None (dropped)."""
    mapping: dict[str, str | None] = {}
    taken: set[str] = set()
    items = list(book.get_items_of_type(ebooklib.ITEM_IMAGE)) + list(
        book.get_items_of_type(ebooklib.ITEM_COVER)
    )
    for item in items:
        href = _norm_href(item.file_name)
        data = item.get_content()
        target: str | None
        if _image_too_small(data, item.media_type):
            target = None
        else:
            name = posixpath.basename(href)
            if name in taken:
                name = f"{posixpath.basename(posixpath.dirname(href)) or 'img'}-{name}"
            n, ext = posixpath.splitext(name)
            k = 2
            while name in taken:
                name = f"{n}-{k}{ext}"
                k += 1
            taken.add(name)
            try:
                (media_dir / name).write_bytes(data)
            except OSError as e:
                raise BookConvertError(f"failed writing image {name}: {e}")
            target = f"media/{name}"
        mapping[href] = target
        mapping.setdefault(posixpath.basename(href), target)
    return mapping


def _image_too_small(data: bytes, media_type: str) -> bool:
    if "svg" in (media_type or ""):
        return False  # vector: no cheap dimension check, keep
    try:
        import pymupdf

        pix = pymupdf.Pixmap(data)
        return pix.width < _MIN_IMAGE_SIDE or pix.height < _MIN_IMAGE_SIDE
    except Exception:
        return False  # undecodable: keep the file, let the ref survive


_MATH_PREFIX_RE = re.compile(rb"(</?)(?:m|mml):")


def _prep_html(content: bytes) -> bytes:
    # pandoc's tag-soup HTML reader only recognizes unprefixed MathML tags
    return _MATH_PREFIX_RE.sub(rb"\1", content)


class EpubEngine:
    name = "epub-pandoc"

    def convert(self, source: Path, media_dir: Path, verbose: bool = False) -> ConversionResult:
        skip = check_drm(source)
        meta_stub = BookMeta(title=source.stem)
        if skip:
            return ConversionResult(meta_stub, [], self.name, self._version(), skipped=True, skip_reason=skip)

        try:
            book = epub.read_epub(str(source), options={"ignore_ncx": False})
        except Exception as e:
            raise BookConvertError(f"cannot parse EPUB: {e}")

        warnings: list[str] = []
        meta = extract_meta(book, fallback_title=source.stem)
        spine = spine_documents(book, warnings)
        if not spine:
            raise BookConvertError("EPUB has no linear spine documents")
        toc = flatten_toc(book)
        groups = group_chapters(spine, toc, warnings)
        mapping = extract_images(book, media_dir, warnings)

        html_by_href = {href: _prep_html(item.get_content()) for href, item in spine}
        with ThreadPoolExecutor(max_workers=8) as pool:
            md_list = list(pool.map(pandoc.html_to_md, html_by_href.values()))
        md_by_href = dict(zip(html_by_href.keys(), md_list))

        # Degenerate TOC: whole book in <=2 docs while the TOC promises >=4 chapters.
        toc_titles = [g.title for g in groups if g.toc_titled]
        if len(spine) <= 2 and len(toc_titles) >= 4:
            full_md = "\n\n".join(md_by_href[h] for h, _ in spine)
            parts = postprocess.split_markdown_by_headings(full_md, toc_titles)
            if parts:
                groups = [
                    ChapterGroup(title, [], toc_titled=bool(title),
                                 is_front=not title, markdown=body)
                    for title, body in parts
                ]
                warnings.append("chapters recovered by heading split (book packed into few files)")

        chapters: list[Chapter] = []
        number = 0
        for g in groups:
            md = g.markdown
            if md is None:
                md = "\n\n".join(md_by_href[h] for h in g.doc_hrefs)
            md, img_warnings = postprocess.rewrite_image_refs(md, mapping)
            warnings.extend(img_warnings)

            title = g.title
            if not title and g.doc_hrefs:
                title = _title_from_html(html_by_href[g.doc_hrefs[0]])
            words = word_count(md)
            if words < _TINY_CHAPTER_WORDS and not g.toc_titled:
                if verbose:
                    warnings.append(f"skipped tiny untitled section ({', '.join(g.doc_hrefs) or 'split part'})")
                continue

            if g.is_front:
                index, title = 0, (title or "Front Matter")
            else:
                number += 1
                index, title = number, (title or f"Chapter {number}")

            md = postprocess.normalize_headings(md, title)
            md = postprocess.collapse_blank_lines(md)
            chapters.append(
                Chapter(
                    index=index,
                    title=title,
                    markdown=md,
                    source_ref=", ".join(g.doc_hrefs) or "heading-split",
                    word_count=word_count(md),
                    images=sorted({m for m in re.findall(r"\]\((media/[^)]+)\)", md)}),
                )
            )

        if not chapters:
            raise BookConvertError("conversion produced no chapters")
        return ConversionResult(
            meta, chapters, self.name, self._version(), warnings=list(dict.fromkeys(warnings))
        )

    @staticmethod
    def _version() -> str:
        return f"ebooklib {pkg_version('ebooklib')} + pandoc {pandoc.pandoc_version() or 'missing'}"
