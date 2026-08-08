import shutil

import pytest

from bookconverter import pandoc

needs_pandoc = pytest.mark.skipif(shutil.which("pandoc") is None, reason="pandoc required")


@needs_pandoc
def test_version_probe():
    v = pandoc.pandoc_version()
    assert v and v[0].isdigit()


@needs_pandoc
def test_basic_conversion():
    md = pandoc.html_to_md(b"<html><body><h1>Title</h1><p>Some <em>text</em>.</p></body></html>")
    assert "# Title" in md and "*text*" in md


@needs_pandoc
def test_mathml_to_dollars():
    html = (
        b"<p>Inline <math xmlns='http://www.w3.org/1998/Math/MathML'>"
        b"<msup><mi>E</mi><mn>2</mn></msup></math> and display:</p>"
        b"<math display='block'><mfrac><mi>a</mi><mi>b</mi></mfrac></math>"
    )
    md = pandoc.html_to_md(html)
    assert "$E^{2}$" in md
    assert "$$" in md and "\\frac{a}{b}" in md


@needs_pandoc
def test_code_block_language_tag():
    md = pandoc.html_to_md(b"<pre><code class='language-python'>x = 1</code></pre>")
    assert "``` python" in md and "x = 1" in md


@needs_pandoc
def test_table_to_pipes():
    md = pandoc.html_to_md(
        b"<table><tr><th>A</th><th>B</th></tr><tr><td>1</td><td>2</td></tr></table>"
    )
    assert "| A" in md and "| 1" in md


@needs_pandoc
def test_raw_html_stripped_content_kept():
    md = pandoc.html_to_md(b"<p><span epub:type='pagebreak' id='p41'>kept text</span></p>")
    assert "kept text" in md and "<span" not in md


@needs_pandoc
def test_no_hard_wrapping():
    long = ("word " * 60).strip().encode()
    md = pandoc.html_to_md(b"<p>" + long + b"</p>")
    assert max(len(l) for l in md.splitlines()) > 200
