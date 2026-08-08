import pytest

from bookconverter.pdf_engine import PdfEngine, chapter_ranges

from conftest import make_pdf


@pytest.fixture()
def converted(pdf_book, tmp_path):
    media = tmp_path / "media"
    media.mkdir()
    result = PdfEngine().convert(pdf_book, media)
    return result, media


class TestChapterRanges:
    def test_two_level1(self):
        toc = [[1, "One", 1], [1, "Two", 4]]
        assert chapter_ranges(toc, 6, []) == [("One", 0, 2), ("Two", 3, 5)]

    def test_single_root_promotes_level2(self):
        toc = [[1, "Book", 1], [2, "A", 2], [2, "B", 5]]
        assert chapter_ranges(toc, 8, []) == [("A", 1, 3), ("B", 4, 7)]

    def test_same_page_merged(self):
        warnings = []
        ranges = chapter_ranges([[1, "A", 1], [1, "B", 1], [1, "C", 3]], 4, warnings)
        assert ranges == [("A / B", 0, 1), ("C", 2, 3)]
        assert warnings

    def test_no_toc_returns_none(self):
        assert chapter_ranges([], 10, []) is None

    def test_single_entry_returns_none(self):
        assert chapter_ranges([[1, "Only", 1]], 10, []) is None

    def test_out_of_range_pages_ignored(self):
        assert chapter_ranges([[1, "A", 1], [1, "B", 99]], 6, []) is None


class TestPdfEngine:
    def test_chapters_split_by_bookmarks(self, converted):
        result, _ = converted
        assert not result.skipped
        assert [c.title for c in result.chapters] == ["Chapter One", "Chapter Two"]
        assert result.chapters[0].source_ref == "pages 1-3"
        assert result.chapters[1].source_ref == "pages 4-6"
        assert "page 2" in result.chapters[0].markdown
        assert "page 5" in result.chapters[1].markdown

    def test_headers_footers_stripped(self, converted):
        result, _ = converted
        for c in result.chapters:
            assert "My Great PDF Book" not in c.markdown, c.title
            assert not any(l.strip().isdigit() for l in c.markdown.splitlines()), c.title

    def test_no_hyphen_splits_survive(self, converted):
        result, _ = converted
        ch1 = result.chapters[0].markdown
        assert "conversion is hyphenated" in ch1
        assert "conver-" not in ch1

    def test_image_extracted_and_referenced(self, converted):
        result, media = converted
        images = list(media.glob("*.png"))
        assert images, "expected an extracted image"
        ch2 = result.chapters[1].markdown
        assert "](media/" in ch2

    def test_no_h1_in_bodies(self, converted):
        result, _ = converted
        for c in result.chapters:
            assert not any(l.startswith("# ") for l in c.markdown.splitlines()), c.title

    def test_metadata_fallback_to_stem(self, converted):
        result, _ = converted
        assert result.meta.title == "synthetic"

    def test_scanned_pdf_skipped(self, scanned_pdf, tmp_path):
        media = tmp_path / "m"
        media.mkdir()
        result = PdfEngine().convert(scanned_pdf, media)
        assert result.skipped
        assert "text layer" in result.skip_reason

    def test_no_toc_falls_back(self, tmp_path):
        media = tmp_path / "m"
        media.mkdir()
        pdf = make_pdf(tmp_path / "notoc.pdf", toc=False)
        result = PdfEngine().convert(pdf, media)
        assert not result.skipped
        assert result.chapters, "fallback should still produce chapters"
        joined = "\n".join(c.markdown for c in result.chapters)
        assert "body text" in joined
