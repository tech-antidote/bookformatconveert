from bookconverter import postprocess as pp


class TestProtectedSplit:
    def test_roundtrip_identity(self):
        md = "text\n```python\ncode\n```\nmore\n"
        assert "".join(s for _, s in pp.protected_split(md)) == md

    def test_code_flagged(self):
        md = "a\n\n```python\nx = 1\n\n\ny = 2\n```\n\nb\n"
        segs = pp.protected_split(md)
        code = [s for is_code, s in segs if is_code]
        assert len(code) == 1
        assert "x = 1" in code[0] and code[0].startswith("```")

    def test_unclosed_fence_stays_code(self):
        md = "a\n```\ncode to end"
        segs = pp.protected_split(md)
        assert segs[-1][0] is True

    def test_longer_close_required(self):
        md = "````\n``` not a close\n````\nafter\n"
        segs = pp.protected_split(md)
        assert segs[0][0] is True and "not a close" in segs[0][1]
        assert segs[1] == (False, "after\n")


class TestLineSignature:
    def test_digits_normalized(self):
        assert pp.line_signature("**Chapter 3 · Functions   41**") == pp.line_signature(
            "Chapter 12 · Functions 7"
        )

    def test_page_number_sentinel(self):
        for line in ("41", "— 41 —", "  iv  ", "xii", "- 7 -", ""):
            assert pp.line_signature(line) == pp.PAGENUM, line

    def test_normal_words_not_roman(self):
        assert pp.line_signature("mixed content here") != pp.PAGENUM

    def test_heading_marker_stripped(self):
        assert pp.line_signature("## My Great Book") == pp.line_signature("My Great Book")


_WORDS = "alpha bravo charlie delta echo foxtrot golf hotel india juliet kilo lima mike november oscar papa quebec romeo sierra tango uniform victor whiskey xray yankee zulu".split()


def _make_pages(n=10, title="My Great Book", chapter="Getting Started"):
    """Synthetic per-page markdown with alternating recto/verso headers + page footers."""
    pages = []
    for i in range(n):
        header = title if i % 2 == 0 else chapter  # verso/recto alternation
        w = _WORDS[i % len(_WORDS)]
        body = f"Real {w} content line one on page {i}.\n\nAnother {w} paragraph {i}."
        pages.append(f"{header}\n\n{body}\n\n{i + 1}")
    return pages


class TestStripHeadersFooters:
    def test_alternating_headers_and_page_numbers_removed(self):
        pages = _make_pages(10)
        out = pp.strip_headers_footers(pages)
        joined = "\n".join(out)
        assert "My Great Book" not in joined
        assert "Getting Started" not in joined
        assert "Real delta content line one on page 3." in joined
        # standalone page numbers gone
        assert not any(l.strip().isdigit() for p in out for l in p.splitlines())

    def test_chapter_heading_on_first_page_survives(self):
        pages = _make_pages(10, chapter="Getting Started")
        pages[0] = "# Getting Started\n\nIntro text.\n\n1"
        out = pp.strip_headers_footers(
            pages, chapter_of=[0] * 10, chapter_titles={0: "Getting Started"}
        )
        assert "# Getting Started" in out[0]
        # ...but the running header version on later pages is stripped
        assert "Getting Started" not in "\n".join(out[1:])

    def test_infrequent_lines_kept(self):
        pages = _make_pages(10)
        pages[4] = "A unique opening line\n\nBody.\n\n5"
        out = pp.strip_headers_footers(pages)
        assert "A unique opening line" in out[4]

    def test_chapter_local_header(self):
        # Header only present in chapter 2's five pages (50% global would miss at 15%? no —
        # 5/10 = 50% > 15%; use 20 pages so 5/20 = 25%... still > 15%. Use 40 pages: 5/40 = 12.5%)
        pages = _make_pages(40)
        for i in range(20, 25):
            pages[i] = f"Chapter Title Header\n\nContent {i}.\n\n{i + 1}"
        chapter_of = [0] * 20 + [1] * 5 + [2] * 15
        out = pp.strip_headers_footers(pages, chapter_of=chapter_of)
        assert "Chapter Title Header" not in "\n".join(out)

    def test_empty_input(self):
        assert pp.strip_headers_footers([]) == []


class TestDehyphenate:
    def test_midword_join(self):
        assert pp.dehyphenate("conver-\nsion works") == "conversion works"

    def test_trailing_space_before_newline(self):
        assert pp.dehyphenate("conver- \nsion works") == "conversion works"

    def test_compound_keeps_hyphen(self):
        assert pp.dehyphenate("Navier-\nStokes equations") == "Navier-Stokes equations"

    def test_list_bullet_untouched(self):
        md = "some text\n- item one\n- item two"
        assert pp.dehyphenate(md) == md

    def test_code_untouched(self):
        md = "```\nfoo-\nbar\n```\n"
        assert pp.dehyphenate(md) == md


class TestCollapseBlankLines:
    def test_collapse(self):
        assert pp.collapse_blank_lines("a\n\n\n\nb\n") == "a\n\nb\n"

    def test_trailing_ws_stripped_and_single_final_newline(self):
        assert pp.collapse_blank_lines("a   \nb\n\n\n") == "a\nb\n"

    def test_code_blank_lines_kept(self):
        md = "a\n\n```\nx\n\n\n\ny\n```\n\nb\n"
        assert "x\n\n\n\ny" in pp.collapse_blank_lines(md)


class TestNormalizeHeadings:
    def test_duplicate_title_heading_removed(self):
        md = "# Functions\n\nBody text.\n"
        out = pp.normalize_headings(md, "Functions")
        assert "# Functions" not in out and "Body text." in out

    def test_decorated_title_heading_removed(self):
        md = "## Chapter 3: Functions\n\nBody.\n"
        out = pp.normalize_headings(md, "Functions")
        assert "Chapter 3" not in out

    def test_remaining_h1s_demoted(self):
        md = "Intro.\n\n# Section A\n\ntext\n\n## Sub\n\n# Section B\n"
        out = pp.normalize_headings(md, "Chapter Title")
        assert "# Section A" not in out.splitlines()
        assert "## Section A" in out.splitlines()
        assert "### Sub" in out.splitlines()

    def test_h6_cap(self):
        md = "# Top\n\n###### Deep\n"
        out = pp.normalize_headings(md, "Unrelated")
        assert "###### Deep" in out  # already at cap, stays H6

    def test_no_h1_no_demotion(self):
        md = "## Sub A\n\n### Sub B\n"
        assert pp.normalize_headings(md, "Unrelated") == md

    def test_code_headings_ignored(self):
        md = "```\n# not a heading\n```\n\n## Real\n"
        out = pp.normalize_headings(md, "Unrelated")
        assert "# not a heading" in out


class TestRewriteImageRefs:
    MAPPING = {
        "OEBPS/images/fig1.png": "media/fig1.png",
        "fig1.png": "media/fig1.png",
        "deco.png": None,
        "OEBPS/images/deco.png": None,
    }

    def test_rewrite_by_relative_path(self):
        out, warns = pp.rewrite_image_refs("![Figure 1](../images/fig1.png)", self.MAPPING)
        assert out == "![Figure 1](media/fig1.png)" and warns == []

    def test_dropped_image_removed(self):
        out, _ = pp.rewrite_image_refs("before ![](deco.png) after", self.MAPPING)
        assert out == "before  after"

    def test_unknown_kept_with_warning(self):
        md = "![x](missing.png)"
        out, warns = pp.rewrite_image_refs(md, self.MAPPING)
        assert out == md and len(warns) == 1

    def test_urlencoded_src(self):
        out, _ = pp.rewrite_image_refs("![f](images/fig%201.png)", {"fig 1.png": "media/fig-1.png"})
        assert out == "![f](media/fig-1.png)"

    def test_external_url_untouched(self):
        md = "![ext](https://example.com/x.png)"
        out, warns = pp.rewrite_image_refs(md, self.MAPPING)
        assert out == md and warns == []


class TestSplitMarkdownByHeadings:
    MD = (
        "Preface text before anything.\n\n"
        "# Chapter One\n\ntext one\n\n"
        "## Subsection\n\nsub text\n\n"
        "# Chapter Two\n\ntext two\n"
    )

    def test_h1_split(self):
        parts = pp.split_markdown_by_headings(self.MD)
        titles = [t for t, _ in parts]
        assert titles == ["", "Chapter One", "Chapter Two"]
        assert "sub text" in parts[1][1]

    def test_title_guided_split(self):
        parts = pp.split_markdown_by_headings(self.MD, ["Chapter One", "Chapter Two"])
        assert [t for t, _ in parts] == ["", "Chapter One", "Chapter Two"]

    def test_too_few_matches_returns_none(self):
        assert pp.split_markdown_by_headings(self.MD, ["Alpha", "Beta", "Gamma"]) is None

    def test_single_h1_returns_none(self):
        assert pp.split_markdown_by_headings("# Only One\n\ntext\n") is None

    def test_code_fence_headings_not_cut(self):
        md = "# A\n\n```\n# fake\n```\n\n# B\n"
        parts = pp.split_markdown_by_headings(md)
        assert [t for t, _ in parts] == ["A", "B"]
        assert "# fake" in parts[0][1]
