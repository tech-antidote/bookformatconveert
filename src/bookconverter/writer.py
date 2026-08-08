"""Output contract: book directory layout, frontmatter, manifest, idempotency."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

import yaml

from .models import BookConvertError, Chapter, ConversionResult

MANIFEST_SCHEMA = 1


def slugify(text: str, fallback: str = "chapter", max_len: int = 60) -> str:
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_text.lower()).strip("-")
    slug = slug[:max_len].strip("-")
    return slug or fallback


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while block := f.read(1024 * 1024):
            h.update(block)
    return h.hexdigest()


def word_count(markdown: str) -> int:
    return len(re.findall(r"\S+", markdown))


def read_manifest(book_dir: Path) -> dict | None:
    manifest_path = book_dir / "manifest.json"
    if not manifest_path.is_file():
        return None
    try:
        return json.loads(manifest_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None


def find_existing_conversion(out_root: Path, digest: str, engine_name: str) -> Path | None:
    """Locate a book dir under out_root already converted from this exact source+engine."""
    if not out_root.is_dir():
        return None
    for manifest_path in out_root.glob("*/manifest.json"):
        manifest = read_manifest(manifest_path.parent)
        if not manifest:
            continue
        if (
            manifest.get("source", {}).get("sha256") == digest
            and manifest.get("engine", {}).get("name") == engine_name
        ):
            return manifest_path.parent
    return None


def frontmatter(result: ConversionResult, chapter: Chapter, source_name: str) -> str:
    data = {
        "book": result.meta.title,
        "author": result.meta.author,
        "chapter": chapter.index,
        "title": chapter.title,
        "source": source_name,
    }
    if not result.meta.author:
        del data["author"]
    dumped = yaml.safe_dump(data, allow_unicode=True, sort_keys=False, default_flow_style=False)
    return f"---\n{dumped}---\n"


def _chapter_filename(chapter: Chapter, taken: set[str]) -> str:
    base = f"{chapter.index:02d}-{slugify(chapter.title)}"
    name = f"{base}.md"
    n = 2
    while name in taken:
        name = f"{base}-{n}.md"
        n += 1
    taken.add(name)
    return name


def _book_dir_for(result: ConversionResult, source: Path, digest: str, out_root: Path) -> Path:
    slug = slugify(result.meta.title, fallback=slugify(source.stem, fallback="book"))
    book_dir = out_root / slug
    manifest = read_manifest(book_dir)
    if manifest and manifest.get("source", {}).get("sha256") not in (None, digest):
        # Different book already lives under this title slug; disambiguate.
        book_dir = out_root / f"{slug}-{digest[:6]}"
    return book_dir


def build_manifest(result: ConversionResult, source: Path, digest: str, chapter_files: list[tuple[str, Chapter]]) -> dict:
    return {
        "schema": MANIFEST_SCHEMA,
        "book": {
            "title": result.meta.title,
            "author": result.meta.author,
            "language": result.meta.language,
            "identifier": result.meta.identifier,
        },
        "source": {
            "file": source.name,
            "sha256": digest,
            "bytes": source.stat().st_size,
        },
        "engine": {"name": result.engine, "version": result.engine_version},
        "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "chapters": [
            {
                "index": ch.index,
                "file": fname,
                "title": ch.title,
                "words": ch.word_count,
                "source_ref": ch.source_ref,
                "images": ch.images,
            }
            for fname, ch in chapter_files
        ],
        "warnings": result.warnings,
    }


def write_book(
    result: ConversionResult,
    source: Path,
    out_root: Path,
    digest: str,
    media_tmp: Path | None = None,
    single_file: bool = False,
) -> Path:
    """Materialize a ConversionResult as a book directory. Returns the book dir path."""
    book_dir = _book_dir_for(result, source, digest, out_root)

    if book_dir.exists():
        if read_manifest(book_dir) is None and any(book_dir.iterdir()):
            raise BookConvertError(
                f"output dir {book_dir} exists but has no manifest.json; refusing to overwrite"
            )
        shutil.rmtree(book_dir)
    book_dir.mkdir(parents=True)

    if media_tmp is not None and media_tmp.is_dir() and any(media_tmp.iterdir()):
        shutil.move(str(media_tmp), str(book_dir / "media"))

    taken: set[str] = set()
    chapter_files: list[tuple[str, Chapter]] = []
    for chapter in result.chapters:
        if not chapter.word_count:
            chapter.word_count = word_count(chapter.markdown)
        fname = _chapter_filename(chapter, taken)
        body = chapter.markdown.strip("\n")
        text = f"{frontmatter(result, chapter, source.name)}\n# {chapter.title}\n\n{body}\n"
        (book_dir / fname).write_text(text, encoding="utf-8")
        chapter_files.append((fname, chapter))

    if single_file:
        head = {"book": result.meta.title, "author": result.meta.author, "source": source.name}
        dumped = yaml.safe_dump(head, allow_unicode=True, sort_keys=False)
        combined = [f"---\n{dumped}---\n"]
        for _, chapter in chapter_files:
            combined.append(f"# {chapter.title}\n\n{chapter.markdown.strip()}\n")
        (book_dir / f"{slugify(result.meta.title, fallback='book')}.md").write_text(
            "\n".join(combined), encoding="utf-8"
        )

    manifest = build_manifest(result, source, digest, chapter_files)
    (book_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return book_dir
