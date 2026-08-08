import json

import pytest
import yaml

from bookconverter.models import BookConvertError, BookMeta, Chapter, ConversionResult
from bookconverter import writer


def make_result(title="Test Book", author="Jane Doe", chapters=None):
    if chapters is None:
        chapters = [
            Chapter(index=1, title="Introduction", markdown="Hello world.", source_ref="ch1"),
            Chapter(index=2, title="Deep Dive", markdown="More **text** here.", source_ref="ch2"),
        ]
    return ConversionResult(
        meta=BookMeta(title=title, author=author, language="en", identifier="id-1"),
        chapters=chapters,
        engine="test-engine",
        engine_version="1.0",
    )


@pytest.fixture
def source(tmp_path):
    src = tmp_path / "test-book.epub"
    src.write_bytes(b"fake epub bytes")
    return src


class TestSlugify:
    def test_basic(self):
        assert writer.slugify("Chapter 3: Functions & Closures!") == "chapter-3-functions-closures"

    def test_unicode(self):
        assert writer.slugify("Café Räksmörgås") == "cafe-raksmorgas"

    def test_empty_falls_back(self):
        assert writer.slugify("★☆★") == "chapter"
        assert writer.slugify("", fallback="book") == "book"

    def test_truncation_no_trailing_dash(self):
        slug = writer.slugify("word " * 40)
        assert len(slug) <= 60 and not slug.endswith("-")


class TestFrontmatter:
    def test_roundtrip(self):
        result = make_result()
        fm = writer.frontmatter(result, result.chapters[0], "test-book.epub")
        assert fm.startswith("---\n") and fm.endswith("---\n")
        data = yaml.safe_load(fm.strip("-\n"))
        assert data == {
            "book": "Test Book",
            "author": "Jane Doe",
            "chapter": 1,
            "title": "Introduction",
            "source": "test-book.epub",
        }

    def test_author_omitted_when_empty(self):
        result = make_result(author="")
        fm = writer.frontmatter(result, result.chapters[0], "x.epub")
        assert "author" not in yaml.safe_load(fm.strip("-\n"))


class TestWriteBook:
    def test_layout_and_manifest(self, tmp_path, source):
        out = tmp_path / "out"
        digest = writer.sha256_file(source)
        book_dir = writer.write_book(make_result(), source, out, digest)

        assert book_dir == out / "test-book"
        assert (book_dir / "01-introduction.md").is_file()
        assert (book_dir / "02-deep-dive.md").is_file()

        manifest = json.loads((book_dir / "manifest.json").read_text())
        assert manifest["schema"] == 1
        assert manifest["book"]["title"] == "Test Book"
        assert manifest["source"]["sha256"] == digest
        assert [c["file"] for c in manifest["chapters"]] == ["01-introduction.md", "02-deep-dive.md"]
        assert all(c["words"] > 0 for c in manifest["chapters"])

    def test_exactly_one_h1(self, tmp_path, source):
        digest = writer.sha256_file(source)
        book_dir = writer.write_book(make_result(), source, tmp_path / "out", digest)
        text = (book_dir / "01-introduction.md").read_text()
        h1s = [l for l in text.splitlines() if l.startswith("# ")]
        assert h1s == ["# Introduction"]

    def test_duplicate_chapter_titles_deduped(self, tmp_path, source):
        chapters = [
            Chapter(index=1, title="Notes", markdown="a", source_ref="1"),
            Chapter(index=1, title="Notes", markdown="b", source_ref="2"),
        ]
        digest = writer.sha256_file(source)
        book_dir = writer.write_book(make_result(chapters=chapters), source, tmp_path / "out", digest)
        assert (book_dir / "01-notes.md").is_file()
        assert (book_dir / "01-notes-2.md").is_file()

    def test_find_existing_conversion(self, tmp_path, source):
        out = tmp_path / "out"
        digest = writer.sha256_file(source)
        book_dir = writer.write_book(make_result(), source, out, digest)
        assert writer.find_existing_conversion(out, digest, "test-engine") == book_dir
        assert writer.find_existing_conversion(out, digest, "other-engine") is None
        assert writer.find_existing_conversion(out, "0" * 64, "test-engine") is None

    def test_title_collision_different_source_gets_suffix(self, tmp_path, source):
        out = tmp_path / "out"
        digest1 = writer.sha256_file(source)
        writer.write_book(make_result(), source, out, digest1)

        source2 = source.parent / "other.epub"
        source2.write_bytes(b"different bytes")
        digest2 = writer.sha256_file(source2)
        book_dir2 = writer.write_book(make_result(), source2, out, digest2)
        assert book_dir2.name == f"test-book-{digest2[:6]}"

    def test_refuses_foreign_dir(self, tmp_path, source):
        out = tmp_path / "out"
        foreign = out / "test-book"
        foreign.mkdir(parents=True)
        (foreign / "precious.txt").write_text("user data")
        with pytest.raises(BookConvertError, match="refusing"):
            writer.write_book(make_result(), source, out, writer.sha256_file(source))

    def test_media_moved_in(self, tmp_path, source):
        media_tmp = tmp_path / "staging" / "media"
        media_tmp.mkdir(parents=True)
        (media_tmp / "fig1.png").write_bytes(b"png")
        digest = writer.sha256_file(source)
        book_dir = writer.write_book(make_result(), source, tmp_path / "out", digest, media_tmp=media_tmp)
        assert (book_dir / "media" / "fig1.png").is_file()

    def test_single_file(self, tmp_path, source):
        digest = writer.sha256_file(source)
        book_dir = writer.write_book(
            make_result(), source, tmp_path / "out", digest, single_file=True
        )
        combined = (book_dir / "test-book.md").read_text()
        assert "# Introduction" in combined and "# Deep Dive" in combined

    def test_rewrite_same_source_overwrites(self, tmp_path, source):
        out = tmp_path / "out"
        digest = writer.sha256_file(source)
        writer.write_book(make_result(), source, out, digest)
        book_dir = writer.write_book(make_result(), source, out, digest)
        assert book_dir == out / "test-book"
        assert (book_dir / "01-introduction.md").is_file()
