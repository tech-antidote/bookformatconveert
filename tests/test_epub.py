import shutil

import pytest

from bookconverter.epub_engine import EpubEngine

needs_pandoc = pytest.mark.skipif(shutil.which("pandoc") is None, reason="pandoc required")


@pytest.fixture()
def converted(epub_book, tmp_path):
    media = tmp_path / "media"
    media.mkdir()
    result = EpubEngine().convert(epub_book, media, verbose=True)
    return result, media


@needs_pandoc
class TestEpubEngine:
    def test_metadata(self, converted):
        result, _ = converted
        assert result.meta.title == "Synthetic Test Book"
        assert result.meta.author == "Ada Fixture"
        assert not result.skipped

    def test_chapters_from_toc_and_cover_skipped(self, converted):
        result, _ = converted
        titles = [c.title for c in result.chapters]
        assert titles == ["Getting Started", "Advanced Topics", "Reference"]
        assert [c.index for c in result.chapters] == [1, 2, 3]
        assert all("Cover page" not in c.markdown for c in result.chapters)

    def test_code_table_math(self, converted):
        result, _ = converted
        ch1 = result.chapters[0].markdown
        assert "``` python" in ch1 and 'return "hello"' in ch1
        assert "$E^{2}$" in ch1
        assert "$$" in ch1 and "\\frac{a}{b}" in ch1
        ch2 = result.chapters[1].markdown
        assert "| Name" in ch2 and "| alpha" in ch2

    def test_images_extracted_and_rewritten(self, converted):
        result, media = converted
        assert (media / "fig1.png").is_file()
        assert not (media / "deco.png").exists()  # 8x8 decorative image dropped
        ch1 = result.chapters[0].markdown
        assert "![Figure 1](media/fig1.png)" in ch1
        assert "deco.png" not in ch1
        assert "media/fig1.png" in result.chapters[0].images

    def test_no_h1_left_in_bodies(self, converted):
        result, _ = converted
        for c in result.chapters:
            assert not any(l.startswith("# ") for l in c.markdown.splitlines()), c.title

    def test_spanning_toc_entry_groups_both_files(self, epub_book_split, tmp_path):
        media = tmp_path / "m"
        media.mkdir()
        result = EpubEngine().convert(epub_book_split, media)
        ch2 = next(c for c in result.chapters if c.title == "Advanced Topics")
        assert "SPANNED-CONTENT-MARKER" in ch2.markdown
        assert "ch2a.xhtml" in ch2.source_ref and "ch2b.xhtml" in ch2.source_ref

    def test_drm_epub_skipped(self, tmp_path):
        import zipfile

        drm = tmp_path / "drm.epub"
        with zipfile.ZipFile(drm, "w") as zf:
            zf.writestr("mimetype", "application/epub+zip")
            zf.writestr(
                "META-INF/encryption.xml",
                '<encryption><EncryptedData><EncryptionMethod '
                'Algorithm="http://www.w3.org/2001/04/xmlenc#aes128-cbc"/>'
                "</EncryptedData></encryption>",
            )
        media = tmp_path / "m2"
        media.mkdir()
        result = EpubEngine().convert(drm, media)
        assert result.skipped and "DRM" in result.skip_reason

    def test_font_obfuscation_not_treated_as_drm(self, tmp_path, epub_book):
        import zipfile

        src = tmp_path / "fontobf.epub"
        with zipfile.ZipFile(epub_book) as zin, zipfile.ZipFile(src, "w") as zout:
            for name in zin.namelist():
                zout.writestr(name, zin.read(name))
            zout.writestr(
                "META-INF/encryption.xml",
                '<encryption><EncryptedData><EncryptionMethod '
                'Algorithm="http://www.idpf.org/2008/embedding"/>'
                "</EncryptedData></encryption>",
            )
        media = tmp_path / "m3"
        media.mkdir()
        result = EpubEngine().convert(src, media)
        assert not result.skipped
