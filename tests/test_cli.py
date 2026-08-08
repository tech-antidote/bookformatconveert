import json
import shutil

import pytest

from bookconverter.cli import discover, main

needs_pandoc = pytest.mark.skipif(shutil.which("pandoc") is None, reason="pandoc required")


@pytest.fixture()
def library(tmp_path, epub_book, pdf_book):
    lib = tmp_path / "library"
    sub = lib / "nested"
    sub.mkdir(parents=True)
    shutil.copy(epub_book, lib / "book.epub")
    shutil.copy(pdf_book, sub / "book.pdf")
    return lib


def test_discover_recursive_dedup(library):
    found = discover([library, library / "book.epub"])
    assert [f.name for f in found] == ["book.epub", "book.pdf"]


@needs_pandoc
class TestMain:
    def test_batch_with_corrupt_file(self, library, tmp_path, capsys):
        (library / "corrupt.epub").write_bytes(b"this is not a zip")
        out = tmp_path / "out"
        rc = main([str(library), "-o", str(out)])
        captured = capsys.readouterr().out

        assert rc == 1  # partial failure
        assert "FAILED" in captured and "corrupt.epub" in captured
        book_dirs = [d for d in out.iterdir() if d.is_dir()]
        assert len(book_dirs) == 2  # both good books converted
        for d in book_dirs:
            manifest = json.loads((d / "manifest.json").read_text())
            assert manifest["chapters"]

    def test_idempotent_rerun_and_force(self, library, tmp_path, capsys):
        out = tmp_path / "out"
        assert main([str(library), "-o", str(out)]) == 0
        capsys.readouterr()

        assert main([str(library), "-o", str(out)]) == 0
        assert capsys.readouterr().out.count("up-to-date") >= 2

        assert main([str(library), "-o", str(out), "--force"]) == 0
        assert "up-to-date" not in capsys.readouterr().out

    def test_single_file_flag(self, library, tmp_path):
        out = tmp_path / "out"
        assert main([str(library / "book.epub"), "-o", str(out), "--single-file"]) == 0
        combined = out / "synthetic-test-book" / "synthetic-test-book.md"
        assert combined.is_file()
        text = combined.read_text()
        assert "# Getting Started" in text and "# Reference" in text

    def test_scanned_pdf_skip_is_not_failure(self, scanned_pdf, tmp_path, capsys):
        out = tmp_path / "out"
        rc = main([str(scanned_pdf), "-o", str(out)])
        captured = capsys.readouterr().out
        assert rc == 0
        assert "SKIPPED" in captured and "text layer" in captured

    def test_all_failed_exit_2(self, tmp_path):
        bad = tmp_path / "bad.epub"
        bad.write_bytes(b"junk")
        assert main([str(bad), "-o", str(tmp_path / "out")]) == 2

    def test_missing_path_exits(self, tmp_path):
        with pytest.raises(SystemExit):
            main([str(tmp_path / "nope.epub"), "-o", str(tmp_path / "out")])
