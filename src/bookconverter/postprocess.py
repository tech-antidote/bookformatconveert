"""Pure text-cleanup passes shared by both engines.

Every pass leaves fenced code blocks untouched via the protected-region splitter.
"""

from __future__ import annotations

import posixpath
import re
import urllib.parse
from math import ceil

_FENCE_RE = re.compile(r"^\s{0,3}(`{3,}|~{3,})")
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
_ROMAN_RE = re.compile(r"^m{0,4}(cm|cd|d?c{0,3})(xc|xl|l?x{0,3})(ix|iv|v?i{0,3})$", re.IGNORECASE)

PAGENUM = "#PAGENUM"


def protected_split(md: str) -> list[tuple[bool, str]]:
    """Split markdown into [(is_code, segment), ...] preserving all characters."""
    segments: list[tuple[bool, str]] = []
    current: list[str] = []
    in_code = False
    fence_char = ""
    fence_len = 0

    def flush(code: bool):
        nonlocal current
        if current:
            segments.append((code, "".join(current)))
            current = []

    for line in md.splitlines(keepends=True):
        m = _FENCE_RE.match(line)
        if not in_code and m:
            flush(False)
            in_code = True
            fence_char = m.group(1)[0]
            fence_len = len(m.group(1))
            current.append(line)
        elif in_code and m and m.group(1)[0] == fence_char and len(m.group(1)) >= fence_len \
                and line.strip().strip(fence_char) == "":
            current.append(line)
            flush(True)
            in_code = False
        else:
            current.append(line)
    flush(in_code)
    return segments


def apply_outside_code(md: str, fn) -> str:
    return "".join(seg if is_code else fn(seg) for is_code, seg in protected_split(md))


def line_signature(line: str) -> str:
    """Normalize a line so running headers/footers match across pages.

    Digit runs and standalone roman numerals become '#'; emphasis, case and
    surrounding punctuation are ignored. Lines carrying no content beyond a
    page number collapse to the PAGENUM sentinel.
    """
    s = line.strip()
    s = re.sub(r"^#{1,6}\s+", "", s)
    s = re.sub(r"[*_`]+", "", s)
    s = re.sub(r"\d+", "#", s)
    s = re.sub(r"\s+", " ", s).strip()
    s = s.strip(" .·—–\\-|:").lower()
    if not s or all(c in "# " for c in s):
        return PAGENUM
    if len(s) <= 8 and _ROMAN_RE.match(s.replace(" ", "")):
        return PAGENUM
    return s


def _signatures_match(a: str, b: str) -> bool:
    if not a or not b or PAGENUM in (a, b):
        return a == b and a != ""
    return a == b or a in b or b in a


def _code_line_mask(page_md: str) -> list[bool]:
    """Per-line flag: True when the line belongs to a fenced code block."""
    mask: list[bool] = []
    for is_code, seg in protected_split(page_md):
        mask.extend(is_code for _ in seg.splitlines())
    return mask


def _zone_indices(lines: list[str], code_mask: list[bool], depth: int = 3) -> tuple[list[int], list[int]]:
    """Indices of the first/last non-empty, non-code lines; zones never overlap."""
    eligible = [
        i for i, l in enumerate(lines) if l.strip() and not (i < len(code_mask) and code_mask[i])
    ]
    n = len(eligible)
    top_n = min(depth, (n + 1) // 2)
    bottom_n = min(depth, n - top_n)
    top = eligible[:top_n]
    bottom = eligible[n - bottom_n:] if bottom_n else []
    return top, bottom


def strip_headers_footers(
    pages: list[str],
    chapter_of: list[int] | None = None,
    chapter_titles: dict[int, str] | None = None,
) -> list[str]:
    """Remove running headers/footers from per-page markdown.

    A line signature is stripped from a zone when it recurs on >=15% of all
    pages (catches recto/verso alternation at ~50% each), on >=40% of its
    chapter's pages (chapter-title running headers), or is a bare page number.
    """
    total = len(pages)
    if total == 0:
        return pages
    chapter_of = chapter_of or [0] * total
    chapter_titles = chapter_titles or {}

    page_lines = [p.splitlines() for p in pages]
    zones = [
        _zone_indices(lines, _code_line_mask(page))
        for page, lines in zip(pages, page_lines)
    ]

    top_pages: dict[str, set[int]] = {}
    bottom_pages: dict[str, set[int]] = {}
    for pno, (lines, (top, bottom)) in enumerate(zip(page_lines, zones)):
        for i in top:
            top_pages.setdefault(line_signature(lines[i]), set()).add(pno)
        for i in bottom:
            bottom_pages.setdefault(line_signature(lines[i]), set()).add(pno)

    global_threshold = max(3, ceil(0.15 * total))
    chapter_pages: dict[int, list[int]] = {}
    for pno, ch in enumerate(chapter_of):
        chapter_pages.setdefault(ch, []).append(pno)
    first_page_of = {ch: min(pnos) for ch, pnos in chapter_pages.items()}

    def strip_set(counts: dict[str, set[int]], chapter: int) -> set[str]:
        out = {PAGENUM}
        ch_pages = set(chapter_pages.get(chapter, []))
        ch_threshold = max(3, ceil(0.4 * len(ch_pages)))
        for sig, pnos in counts.items():
            if len(pnos) >= global_threshold or len(pnos & ch_pages) >= ch_threshold:
                out.add(sig)
        return out

    result = []
    for pno, lines in enumerate(page_lines):
        ch = chapter_of[pno]
        top, bottom = zones[pno]
        top_strip = strip_set(top_pages, ch)
        bottom_strip = strip_set(bottom_pages, ch)
        title_sig = line_signature(chapter_titles.get(ch, "")) if chapter_titles.get(ch) else None

        doomed: set[int] = set()
        for i in top:
            sig = line_signature(lines[i])
            if sig not in top_strip:
                break
            if (
                pno == first_page_of.get(ch)
                and title_sig
                and _HEADING_RE.match(lines[i])
                and _signatures_match(sig, title_sig)
            ):
                break  # real chapter heading, not a running header
            doomed.add(i)
        for i in reversed(bottom):
            sig = line_signature(lines[i])
            if sig not in bottom_strip:
                break
            doomed.add(i)

        kept = [l for i, l in enumerate(lines) if i not in doomed]
        result.append("\n".join(kept))
    return result


def dehyphenate(md: str) -> str:
    """Join words split by end-of-line hyphenation (outside code blocks)."""

    def fix(text: str) -> str:
        # lowercase continuation -> mid-word split: drop the hyphen
        text = re.sub(
            r"([A-Za-zÀ-öø-ÿ]{2,})-[ \t]*\n[ \t]*([a-zà-öø-ÿ]{2,})", r"\1\2", text
        )
        # uppercase continuation -> hyphenated compound: keep hyphen, join lines
        text = re.sub(r"([A-Za-z]{2,})-[ \t]*\n[ \t]*([A-Z][a-z])", r"\1-\2", text)
        return text

    return apply_outside_code(md, fix)


def collapse_blank_lines(md: str) -> str:
    def fix(text: str) -> str:
        text = re.sub(r"[ \t]+$", "", text, flags=re.MULTILINE)
        return re.sub(r"\n{3,}", "\n\n", text)

    out = apply_outside_code(md, fix)
    return out.strip("\n") + "\n"


def normalize_headings(md: str, chapter_title: str) -> str:
    """Ensure the body carries no H1 and no duplicate of the chapter title.

    The writer prepends the canonical `# {title}`, so: the first body heading
    (level 1-3) matching the title is dropped, and any remaining H1s cause a
    uniform demotion of every heading by one level (capped at H6).
    """
    segments = protected_split(md)
    title_sig = line_signature(chapter_title) if chapter_title.strip() else None

    checked_first = False
    if title_sig:
        for si, (is_code, seg) in enumerate(segments):
            if is_code or checked_first:
                continue
            lines = seg.splitlines(keepends=True)
            for li, line in enumerate(lines):
                m = _HEADING_RE.match(line)
                if not m or len(m.group(1)) > 3:
                    continue
                # Only the first level 1-3 heading is a title candidate.
                if _signatures_match(line_signature(m.group(2)), title_sig):
                    del lines[li]
                    segments[si] = (is_code, "".join(lines))
                checked_first = True
                break
            if checked_first:
                break

    has_h1 = any(
        re.match(r"^#\s", line)
        for is_code, seg in segments
        if not is_code
        for line in seg.splitlines()
    )
    if has_h1:
        def demote(seg: str) -> str:
            return re.sub(
                r"^(#{1,6})(\s)",
                lambda m: "#" * min(6, len(m.group(1)) + 1) + m.group(2),
                seg,
                flags=re.MULTILINE,
            )
        segments = [(c, s) if c else (c, demote(s)) for c, s in segments]

    return "".join(s for _, s in segments)


_IMG_RE = re.compile(r"!\[([^\]]*)\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)")


def rewrite_image_refs(md: str, mapping: dict[str, str | None]) -> tuple[str, list[str]]:
    """Point image refs at media/, drop refs to discarded images.

    mapping keys are original hrefs/filenames (and their basenames); values are
    'media/<name>' or None for images that were dropped as decorative.
    """
    warnings: list[str] = []

    def lookup(src: str) -> tuple[bool, str | None]:
        src = urllib.parse.unquote(src)
        for key in (src, posixpath.normpath(src), posixpath.basename(src)):
            if key in mapping:
                return True, mapping[key]
        return False, None

    def fix(text: str) -> str:
        def repl(m: re.Match) -> str:
            alt, src = m.group(1), m.group(2)
            if src.startswith(("http://", "https://", "data:")):
                return m.group(0)
            found, target = lookup(src)
            if not found:
                warnings.append(f"image reference not found in book media: {src}")
                return m.group(0)
            if target is None:
                return ""  # dropped decorative image
            return f"![{alt}]({target})"

        return _IMG_RE.sub(repl, text)

    return apply_outside_code(md, fix), warnings


def split_markdown_by_headings(
    md: str, titles: list[str] | None = None
) -> list[tuple[str, str]] | None:
    """Split one markdown blob into (title, body) chapters at heading lines.

    With `titles` (from a TOC): greedy in-order signature matching; succeeds when
    >= max(2, 60%) of titles anchor to a heading. Without titles: split at H1s
    when 2-120 exist. Returns None when no sensible split is found; a non-empty
    leading remainder becomes a ("", body) front-matter entry.
    """
    lines = md.splitlines(keepends=True)
    # Map line index -> heading (level, text) for non-code lines only.
    headings: list[tuple[int, int, str]] = []  # (line_idx, level, text)
    offset = 0
    for is_code, seg in protected_split(md):
        seg_lines = seg.splitlines(keepends=True)
        if not is_code:
            for i, line in enumerate(seg_lines):
                m = _HEADING_RE.match(line)
                if m and len(m.group(1)) <= 2:
                    headings.append((offset + i, len(m.group(1)), m.group(2).strip()))
        offset += len(seg_lines)

    cut_points: list[tuple[int, str]] = []  # (line_idx, chapter_title)
    if titles:
        pos = 0
        for title in titles:
            sig = line_signature(title)
            for hi in range(pos, len(headings)):
                idx, _level, text = headings[hi]
                if _signatures_match(line_signature(text), sig):
                    cut_points.append((idx, title))
                    pos = hi + 1
                    break
        if len(cut_points) < max(2, ceil(0.6 * len(titles))):
            return None
    else:
        h1s = [(idx, text) for idx, level, text in headings if level == 1]
        if not (2 <= len(h1s) <= 120):
            return None
        cut_points = h1s

    chapters: list[tuple[str, str]] = []
    first_cut = cut_points[0][0]
    if first_cut > 0:
        leading = "".join(lines[:first_cut])
        if leading.strip():
            chapters.append(("", leading))
    for ci, (idx, title) in enumerate(cut_points):
        end = cut_points[ci + 1][0] if ci + 1 < len(cut_points) else len(lines)
        chapters.append((title, "".join(lines[idx:end])))
    return chapters
