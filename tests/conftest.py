"""Synthetic book fixtures — no network, no real books."""

from pathlib import Path

import pymupdf
import pytest
from ebooklib import epub


def tiny_png(w: int = 64, h: int = 64) -> bytes:
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, w, h))
    pix.clear_with(90)
    return pix.tobytes("png")


CH1_HTML = """<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops">
<head><title>Getting Started</title></head>
<body>
<h1>Getting Started</h1>
<p>Welcome to the very first chapter of this generated book, which contains
enough prose to comfortably pass the tiny-chapter threshold used by the engine.</p>
<pre><code class="language-python">def greet():
    return "hello"</code></pre>
<p>Inline math <math xmlns="http://www.w3.org/1998/Math/MathML"><msup><mi>E</mi><mn>2</mn></msup></math> here.</p>
<math xmlns="http://www.w3.org/1998/Math/MathML" display="block"><mfrac><mi>a</mi><mi>b</mi></mfrac></math>
<p><img src="../images/fig1.png" alt="Figure 1"/> and a decoration:
<img src="../images/deco.png" alt=""/></p>
</body></html>"""

CH2A_HTML = """<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml">
<head><title>Advanced Topics</title></head>
<body>
<h1>Advanced Topics</h1>
<p>The second chapter begins in this file and covers a table:</p>
<table><tr><th>Name</th><th>Value</th></tr><tr><td>alpha</td><td>1</td></tr></table>
</body></html>"""

CH2B_HTML = """<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml">
<head><title>Advanced Topics, continued</title></head>
<body>
<p>SPANNED-CONTENT-MARKER: the same chapter two continues in a second spine file
with more than enough words to matter for the grouping logic tests.</p>
</body></html>"""

CH3_HTML = """<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml">
<head><title>Reference</title></head>
<body>
<h1>Reference</h1>
<p>The third and final chapter of the synthetic book closes things out with a
short but sufficient amount of reference prose for testing purposes.</p>
</body></html>"""

COVER_HTML = """<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml">
<head><title>Cover</title></head>
<body><p>Cover page.</p></body></html>"""


def make_epub(path: Path, split_chapter: bool = False) -> Path:
    book = epub.EpubBook()
    book.set_identifier("urn:uuid:test-book-0001")
    book.set_title("Synthetic Test Book")
    book.set_language("en")
    book.add_author("Ada Fixture")

    cover = epub.EpubHtml(uid="cover", file_name="text/cover.xhtml", content=COVER_HTML.encode())
    ch1 = epub.EpubHtml(uid="c1", file_name="text/ch1.xhtml", content=CH1_HTML.encode())
    ch2a = epub.EpubHtml(uid="c2a", file_name="text/ch2a.xhtml", content=CH2A_HTML.encode())
    ch2b = epub.EpubHtml(uid="c2b", file_name="text/ch2b.xhtml", content=CH2B_HTML.encode())
    ch3 = epub.EpubHtml(uid="c3", file_name="text/ch3.xhtml", content=CH3_HTML.encode())
    docs = [cover, ch1, ch2a, ch2b, ch3] if split_chapter else [cover, ch1, ch2a, ch3]
    for d in docs:
        book.add_item(d)

    book.add_item(
        epub.EpubImage(
            uid="fig1", file_name="images/fig1.png", media_type="image/png",
            content=tiny_png(200, 150),
        )
    )
    book.add_item(
        epub.EpubImage(
            uid="deco", file_name="images/deco.png", media_type="image/png",
            content=tiny_png(8, 8),
        )
    )

    book.toc = (
        epub.Link("text/ch1.xhtml", "Getting Started", "c1"),
        epub.Link("text/ch2a.xhtml", "Advanced Topics", "c2a"),
        epub.Link("text/ch3.xhtml", "Reference", "c3"),
    )
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.spine = docs
    epub.write_epub(str(path), book)
    return path


_BODY_WORDS = (
    "alpha bravo charlie delta echo foxtrot golf hotel india juliet kilo lima "
    "mike november oscar papa quebec romeo sierra tango uniform victor whiskey"
).split()


def make_pdf(path: Path, toc: bool = True, headers: bool = True, scanned: bool = False) -> Path:
    doc = pymupdf.open()
    if scanned:
        img = tiny_png(400, 500)
        for _ in range(4):
            page = doc.new_page()
            page.insert_image(pymupdf.Rect(72, 72, 472, 572), stream=img)
        doc.save(str(path))
        doc.close()
        return path

    chapters = [("Chapter One", 0), ("Chapter Two", 3)]
    for pno in range(6):
        page = doc.new_page()  # default US Letter 612x792
        if headers:
            page.insert_text((72, 40), f"My Great PDF Book   {pno + 1}", fontsize=9)
            page.insert_text((300, 770), str(pno + 1), fontsize=9)
        y = 100
        starting = [t for t, start in chapters if start == pno]
        if starting:
            page.insert_text((72, y), starting[0], fontsize=24)
            y += 40
        w = _BODY_WORDS[pno % len(_BODY_WORDS)]
        lines = [
            f"This is body text {w} on page {pno + 1} of the synthetic pdf book.",
            f"It talks about {w} things at length and keeps the extractor busy.",
        ]
        if pno == 1:
            lines.append("The word conver-")
            lines.append("sion is hyphenated across lines here.")
        if pno == 4:
            lines.append("Compare Navier-")
            lines.append("Stokes flows in this chapter as well.")
        for line in lines:
            page.insert_text((72, y), line, fontsize=11)
            y += 16
        if pno == 2:
            page.insert_text((72, y + 10), "x = compute(42)", fontsize=10, fontname="cour")
        if pno == 5:
            page.insert_image(pymupdf.Rect(72, 300, 372, 500), stream=tiny_png(300, 200))
    if toc:
        doc.set_toc([[1, title, start + 1] for title, start in chapters])
    doc.save(str(path))
    doc.close()
    return path


@pytest.fixture(scope="session")
def epub_book(tmp_path_factory) -> Path:
    return make_epub(tmp_path_factory.mktemp("books") / "synthetic.epub")


@pytest.fixture(scope="session")
def epub_book_split(tmp_path_factory) -> Path:
    return make_epub(tmp_path_factory.mktemp("books") / "split.epub", split_chapter=True)


@pytest.fixture(scope="session")
def pdf_book(tmp_path_factory) -> Path:
    return make_pdf(tmp_path_factory.mktemp("books") / "synthetic.pdf")


@pytest.fixture(scope="session")
def scanned_pdf(tmp_path_factory) -> Path:
    return make_pdf(tmp_path_factory.mktemp("books") / "scanned.pdf", scanned=True)
