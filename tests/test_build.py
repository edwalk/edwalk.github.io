import contextlib
import functools
import http.server
import io
import random
import re
import sys
import tempfile
import threading
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import build  # noqa: E402


class SiteConstantsTest(unittest.TestCase):
    def test_site_title_is_set(self):
        self.assertTrue(build.SITE["title"])


class ParseFrontMatterTest(unittest.TestCase):
    def test_quoted_and_unquoted_values(self):
        meta, body = build.parse_front_matter(
            "---\ntitle: 'Single'\nsubtitle: \"Double\"\nplain: bare words\n---\nBody\n"
        )
        self.assertEqual(meta, {"title": "Single", "subtitle": "Double", "plain": "bare words"})
        self.assertEqual(body, "Body\n")

    def test_only_one_pair_of_quotes_is_stripped(self):
        meta, _ = build.parse_front_matter("---\nvalue: \"'nested'\"\n---\n")
        self.assertEqual(meta["value"], "'nested'")

    def test_title_containing_colon_splits_on_first_colon_only(self):
        meta, _ = build.parse_front_matter("---\ntitle: Part 1: The start\n---\n")
        self.assertEqual(meta["title"], "Part 1: The start")

    def test_booleans_are_case_insensitive(self):
        meta, _ = build.parse_front_matter("---\na: true\nb: FALSE\nc: True\n---\n")
        self.assertIs(meta["a"], True)
        self.assertIs(meta["b"], False)
        self.assertIs(meta["c"], True)

    def test_quoted_boolean_stays_a_string(self):
        meta, _ = build.parse_front_matter("---\ndraft: 'false'\n---\n")
        self.assertEqual(meta["draft"], "false")

    def test_blank_and_comment_lines_are_ignored(self):
        meta, _ = build.parse_front_matter("---\n\n# a comment\ntitle: X\n\n---\nbody\n")
        self.assertEqual(meta, {"title": "X"})

    def test_no_front_matter_returns_whole_text(self):
        text = "Just a body.\n---\nnot front matter\n"
        self.assertEqual(build.parse_front_matter(text), ({}, text))

    def test_leading_dashes_must_be_exact_line(self):
        text = "----\ntitle: X\n---\nbody"
        self.assertEqual(build.parse_front_matter(text), ({}, text))

    def test_line_without_colon_raises_and_names_line(self):
        with self.assertRaisesRegex(ValueError, "no colon.*oops"):
            build.parse_front_matter("---\ntitle: X\noops\n---\n")

    def test_unclosed_block_raises(self):
        with self.assertRaisesRegex(ValueError, "not closed"):
            build.parse_front_matter("---\ntitle: X\n")


class ParseDateTest(unittest.TestCase):
    def test_plain_date(self):
        self.assertEqual(build.parse_date("2026-07-05"), date(2026, 7, 5))

    def test_iso_timestamp_keeps_date_part(self):
        self.assertEqual(build.parse_date("2026-07-05T20:24:22+01:00"), date(2026, 7, 5))


class SlugifyTest(unittest.TestCase):
    def test_punctuation_and_spacing(self):
        self.assertEqual(build.slugify("  Hello, World!!  -- It's 2026 "), "hello-world-it-s-2026")

    def test_accents_are_dropped(self):
        self.assertEqual(build.slugify("Café Déjà vu"), "cafe-deja-vu")


class LoadPostsTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.posts_dir = Path(self._tmp.name) / "posts"
        self.posts_dir.mkdir()
        patcher = mock.patch.object(build, "CONTENT", Path(self._tmp.name))
        patcher.start()
        self.addCleanup(patcher.stop)

    def write(self, name, text):
        (self.posts_dir / name).write_text(text, encoding="utf-8")

    def test_empty_directory_gives_no_posts(self):
        self.assertEqual(build.load_posts(include_drafts=True), [])

    def test_fields_come_from_front_matter_and_filename(self):
        self.write("2026-07-05-a-new-beginning.md",
                   "---\ntitle: 'A new beginning'\ndescription: Short one.\n---\nBody.\n")
        (post,) = build.load_posts(include_drafts=False)
        self.assertEqual(post.title, "A new beginning")
        self.assertEqual(post.date, date(2026, 7, 5))
        self.assertEqual(post.slug, "a-new-beginning")
        self.assertEqual(post.url, "/posts/a-new-beginning/")
        self.assertEqual(post.description, "Short one.")
        self.assertIs(post.draft, False)
        self.assertEqual(post.body_md, "Body.\n")
        self.assertEqual(post.source, self.posts_dir / "2026-07-05-a-new-beginning.md")

    def test_front_matter_date_overrides_filename(self):
        self.write("2026-07-05-post.md", "---\ntitle: T\ndate: 2026-08-01T09:00:00+01:00\n---\nx\n")
        (post,) = build.load_posts(include_drafts=False)
        self.assertEqual(post.date, date(2026, 8, 1))

    def test_missing_date_everywhere_raises_naming_file(self):
        self.write("no-date.md", "---\ntitle: T\n---\nx\n")
        with self.assertRaisesRegex(ValueError, "no-date.md"):
            build.load_posts(include_drafts=False)

    def test_missing_title_raises_naming_file(self):
        self.write("2026-07-05-untitled.md", "---\ndraft: false\n---\nx\n")
        with self.assertRaisesRegex(ValueError, "2026-07-05-untitled.md.*title"):
            build.load_posts(include_drafts=False)

    def test_non_boolean_draft_raises(self):
        self.write("2026-07-05-p.md", "---\ntitle: T\ndraft: maybe\n---\nx\n")
        with self.assertRaisesRegex(ValueError, "draft"):
            build.load_posts(include_drafts=False)

    def test_drafts_are_filtered_unless_requested(self):
        self.write("2026-07-05-live.md", "---\ntitle: Live\n---\nx\n")
        self.write("2026-07-06-wip.md", "---\ntitle: Wip\ndraft: true\n---\nx\n")
        self.assertEqual([p.slug for p in build.load_posts(include_drafts=False)], ["live"])
        self.assertEqual(
            [p.slug for p in build.load_posts(include_drafts=True)], ["wip", "live"]
        )

    def test_newest_first(self):
        self.write("2026-01-01-old.md", "---\ntitle: Old\n---\nx\n")
        self.write("2026-03-01-new.md", "---\ntitle: New\n---\nx\n")
        self.write("2026-02-01-mid.md", "---\ntitle: Mid\n---\nx\n")
        self.assertEqual(
            [p.slug for p in build.load_posts(include_drafts=False)], ["new", "mid", "old"]
        )

    def test_duplicate_slug_raises_even_for_drafts(self):
        self.write("2026-01-01-same.md", "---\ntitle: A\n---\nx\n")
        self.write("2026-02-01-same.md", "---\ntitle: B\ndraft: true\n---\nx\n")
        with self.assertRaisesRegex(ValueError, "duplicate slug 'same'"):
            build.load_posts(include_drafts=False)

    def test_default_description_is_first_paragraph_plain_text(self):
        body = "# Heading\n\nThis has **bold**, a [link](http://x.y) and `code`.\n\nSecond para.\n"
        self.write("2026-07-05-d.md", "---\ntitle: D\n---\n" + body)
        (post,) = build.load_posts(include_drafts=False)
        self.assertEqual(post.description, "Heading")

    def test_default_description_strips_markers(self):
        self.write("2026-07-05-d.md",
                   "---\ntitle: D\n---\nThis has **bold**, a [link](http://x.y) and `code`.\n")
        (post,) = build.load_posts(include_drafts=False)
        self.assertEqual(post.description, "This has bold, a link and code.")

    def test_default_description_truncates_on_word_boundary(self):
        words = " ".join(f"word{i}" for i in range(100))
        self.write("2026-07-05-long.md", f"---\ntitle: L\n---\n{words}\n")
        (post,) = build.load_posts(include_drafts=False)
        self.assertLessEqual(len(post.description), build.DESCRIPTION_LIMIT)
        self.assertTrue(post.description.endswith("…"))
        cut = post.description[:-1]
        self.assertTrue(words.startswith(cut))
        self.assertEqual(words[len(cut)], " ")

    def test_short_description_is_not_truncated(self):
        self.write("2026-07-05-s.md", "---\ntitle: S\n---\nShort text here.\n")
        (post,) = build.load_posts(include_drafts=False)
        self.assertEqual(post.description, "Short text here.")


class RenderBlockTest(unittest.TestCase):
    def render(self, text):
        return build.render_markdown(text)

    def test_empty_input_returns_empty_string(self):
        self.assertEqual(self.render(""), "")
        self.assertEqual(self.render("\n\n  \n"), "")

    def test_headings_one_to_four_with_slug_ids(self):
        self.assertEqual(
            self.render("# One\n## Two Words\n### Three\n#### Four!"),
            '<h1 id="one">One</h1>\n<h2 id="two-words">Two Words</h2>\n'
            '<h3 id="three">Three</h3>\n<h4 id="four">Four!</h4>',
        )

    def test_heading_needs_space_and_at_most_four_hashes(self):
        self.assertEqual(self.render("#NoSpace"), "<p>#NoSpace</p>")
        self.assertEqual(self.render("##### Five"), "<p>##### Five</p>")

    def test_duplicate_heading_ids_get_suffixes(self):
        self.assertEqual(
            self.render("# Intro\n\n# Intro\n\n## Intro"),
            '<h1 id="intro">Intro</h1>\n<h1 id="intro-2">Intro</h1>\n<h2 id="intro-3">Intro</h2>',
        )

    def test_paragraphs_join_lines_and_split_on_blank_lines(self):
        self.assertEqual(
            self.render("first line\nsecond line\n\nnew para"),
            "<p>first line second line</p>\n<p>new para</p>",
        )

    def test_fenced_code_with_language(self):
        self.assertEqual(
            self.render("```python\nx = 1 < 2\n```"),
            '<pre><code class="language-python">x = 1 &lt; 2</code></pre>',
        )

    def test_fenced_code_without_language_has_no_class(self):
        self.assertEqual(self.render("```\ncode\n```"), "<pre><code>code</code></pre>")

    def test_fence_info_string_after_language_is_ignored(self):
        self.assertEqual(
            self.render('```js title="x" extra\ncode\n```\n\nafter'),
            '<pre><code class="language-js">code</code></pre>\n<p>after</p>',
        )

    def test_fence_language_is_escaped_with_info_string(self):
        self.assertEqual(
            self.render("```a&b<c extra\ncode\n```\n\nafter"),
            '<pre><code class="language-a&amp;b&lt;c">code</code></pre>\n<p>after</p>',
        )

    def test_fence_with_info_string_interrupts_paragraph(self):
        self.assertEqual(
            self.render("text\n```sql example\nselect 1\n```\nafter"),
            '<p>text</p>\n<pre><code class="language-sql">select 1</code></pre>\n<p>after</p>',
        )

    def test_fenced_code_is_not_parsed_inline(self):
        self.assertEqual(
            self.render("```\n**not bold** `x` [a](b)\n```"),
            "<pre><code>**not bold** `x` [a](b)</code></pre>",
        )

    def test_star_and_underscore_inside_fence_are_left_alone(self):
        self.assertEqual(
            self.render("```\n*a* _b_ snake_case\n```"),
            "<pre><code>*a* _b_ snake_case</code></pre>",
        )

    def test_fence_containing_rule_and_heading_lines_is_literal(self):
        self.assertEqual(
            self.render("```\n---\n# not a heading\n```"),
            "<pre><code>---\n# not a heading</code></pre>",
        )

    def test_blockquote_contains_paragraph(self):
        self.assertEqual(
            self.render("> quoted\n> more"),
            "<blockquote><p>quoted more</p></blockquote>",
        )

    def test_blockquote_containing_list(self):
        self.assertEqual(
            self.render("> - a\n> - b"),
            "<blockquote><ul><li>a</li><li>b</li></ul></blockquote>",
        )

    def test_unordered_list_accepts_dash_and_star(self):
        self.assertEqual(self.render("- a\n* b"), "<ul><li>a</li><li>b</li></ul>")

    def test_ordered_list(self):
        self.assertEqual(self.render("1. one\n2. two"), "<ol><li>one</li><li>two</li></ol>")

    def test_nested_list_two_levels_deep(self):
        self.assertEqual(
            self.render("- a\n  - b\n    - c\n- d"),
            "<ul><li>a<ul><li>b<ul><li>c</li></ul></li></ul></li><li>d</li></ul>",
        )

    def test_loose_item_wraps_each_paragraph(self):
        self.assertEqual(
            self.render("- one\n\n  more\n- two"),
            "<ul><li><p>one</p><p>more</p></li><li>two</li></ul>",
        )

    def test_horizontal_rules(self):
        for rule in ("---", "***", "___", "-----"):
            with self.subTest(rule=rule):
                self.assertEqual(self.render(rule), "<hr>")

    def test_table_with_left_centre_and_right_alignment(self):
        self.assertEqual(
            self.render("| Left | Centre | Right |\n| :--- | :---: | ---: |\n| a | b | c |"),
            '<div class="table-wrap"><table><thead><tr>'
            '<th style="text-align:left">Left</th>'
            '<th style="text-align:center">Centre</th>'
            '<th style="text-align:right">Right</th>'
            "</tr></thead><tbody><tr>"
            '<td style="text-align:left">a</td>'
            '<td style="text-align:center">b</td>'
            '<td style="text-align:right">c</td>'
            "</tr></tbody></table></div>",
        )

    def test_table_without_alignment_has_no_style(self):
        self.assertIn("<th>A</th>", self.render("| A | B |\n|---|---|\n| 1 | 2 |"))

    def test_table_short_row_is_padded(self):
        self.assertIn("<td></td>", self.render("| A | B |\n|---|---|\n| 1 |"))

    def test_raw_html_block_passes_through_verbatim(self):
        raw = '<div class="x">\nhi <b>there</b>\n</div>'
        self.assertEqual(self.render(raw + "\n\nafter"), raw + "\n<p>after</p>")

    def test_autolink_is_not_treated_as_raw_html(self):
        self.assertEqual(
            self.render("<https://example.com>"),
            '<p><a href="https://example.com" rel="noopener">https://example.com</a></p>',
        )


class RenderInlineTest(unittest.TestCase):
    def inline(self, text):
        return build.render_inline(text)

    def test_code_span(self):
        self.assertEqual(self.inline("use `x*y*` here"), "use <code>x*y*</code> here")

    def test_code_span_is_escaped(self):
        self.assertEqual(self.inline("`<b>`"), "<code>&lt;b&gt;</code>")

    def test_bold(self):
        self.assertEqual(self.inline("**bold**"), "<strong>bold</strong>")

    def test_italic_with_star_and_underscore(self):
        self.assertEqual(self.inline("*one* and _two_"), "<em>one</em> and <em>two</em>")

    def test_underscores_inside_words_are_literal(self):
        self.assertEqual(self.inline("snake_case_name"), "snake_case_name")

    def test_backslash_escapes(self):
        self.assertEqual(self.inline(r"\*not em\* \_x\_ \#1"), "*not em* _x_ #1")

    def test_link(self):
        self.assertEqual(
            self.inline('[site](https://example.com "Home")'),
            '<a href="https://example.com" title="Home" rel="noopener">site</a>',
        )

    def test_relative_link_has_no_rel(self):
        self.assertEqual(self.inline("[post](/posts/x/)"), '<a href="/posts/x/">post</a>')

    def test_url_with_underscores_is_not_mangled(self):
        self.assertEqual(
            self.inline("[x](https://e.com/a_b_c)"),
            '<a href="https://e.com/a_b_c" rel="noopener">x</a>',
        )

    def test_link_url_with_parentheses(self):
        self.assertEqual(
            self.inline("[Corsi](https://en.wikipedia.org/wiki/Corsi_(statistic)) rocks"),
            '<a href="https://en.wikipedia.org/wiki/Corsi_(statistic)" rel="noopener">Corsi</a> rocks',
        )

    def test_link_in_parentheses_keeps_closing_paren_outside(self):
        self.assertEqual(self.inline("(see [x](/a))"), '(see <a href="/a">x</a>)')

    def test_image_url_with_parentheses(self):
        self.assertEqual(
            self.inline("![chart](/img/shots_(5v5).png)"),
            '<img src="/img/shots_(5v5).png" alt="chart" loading="lazy">',
        )

    def test_emphasis_inside_link_label(self):
        self.assertEqual(self.inline("[**b**](/x)"), '<a href="/x"><strong>b</strong></a>')

    def test_javascript_link_is_neutralised(self):
        self.assertEqual(self.inline("[x](javascript:void)"), '<a href="#">x</a>')

    def test_image_is_lazy(self):
        self.assertEqual(
            self.inline("![a cat](/static/cat.png)"),
            '<img src="/static/cat.png" alt="a cat" loading="lazy">',
        )

    def test_image_with_title(self):
        self.assertEqual(
            self.inline('![a](/b.png "t")'),
            '<img src="/b.png" alt="a" title="t" loading="lazy">',
        )

    def test_autolink(self):
        self.assertEqual(
            self.inline("<https://example.com>"),
            '<a href="https://example.com" rel="noopener">https://example.com</a>',
        )

    def test_hard_break_from_two_trailing_spaces(self):
        self.assertEqual(build.render_markdown("line one  \nline two"), "<p>line one<br>line two</p>")

    def test_hard_break_from_trailing_backslash(self):
        self.assertEqual(build.render_markdown("a\\\nb"), "<p>a<br>b</p>")

    def test_other_text_is_escaped(self):
        self.assertEqual(self.inline('a & "b" > c'), "a &amp; &quot;b&quot; &gt; c")

    def test_script_in_paragraph_is_escaped_not_executed(self):
        self.assertEqual(
            build.render_markdown("Some text <script>alert(1)</script>"),
            "<p>Some text &lt;script&gt;alert(1)&lt;/script&gt;</p>",
        )


class RenderRobustnessTest(unittest.TestCase):
    def test_punctuation_soup_does_not_raise(self):
        soup = "*_`[]()<>!#|\\-.:>\"'&=+{}~ \n\t" * 20
        self.assertIsInstance(build.render_markdown(soup), str)

    def test_deep_nesting_does_not_raise(self):
        self.assertIsInstance(build.render_markdown(">" * 500 + " deep"), str)
        self.assertIsInstance(build.render_markdown("  " * 200 + "- x"), str)
        self.assertIsInstance(build.render_markdown("\n".join("- " * i + "x" for i in range(300))), str)

    def test_random_text_does_not_raise(self):
        rng = random.Random(0)
        alphabet = "*_`[]()<>!#|\\-.:>\"'&=\n \t1234. ```"
        for _ in range(300):
            text = "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 300)))
            with self.subTest(text=text):
                self.assertIsInstance(build.render_markdown(text), str)


class RenderTemplateTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        patcher = mock.patch.object(build, "TEMPLATES", Path(self._tmp.name))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_fills_placeholders_with_or_without_spaces(self):
        (Path(self._tmp.name) / "t.html").write_text("{{a}} and {{ b }}", encoding="utf-8")
        self.assertEqual(build.render_template("t.html", a=1, b="x"), "1 and x")

    def test_missing_key_raises_naming_template_and_key(self):
        (Path(self._tmp.name) / "t.html").write_text("{{ a }} {{ missing }}", encoding="utf-8")
        with self.assertRaisesRegex(KeyError, "t.html.*missing"):
            build.render_template("t.html", a=1)


class BuildTest(unittest.TestCase):
    """Build into a temporary dist/ from a temporary content/ and static/."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        self.content = root / "content"
        (self.content / "posts").mkdir(parents=True)
        self.static = root / "static"
        (self.static / "css").mkdir(parents=True)
        (self.static / "css" / "style.css").write_text("body{}", encoding="utf-8")
        self.dist = root / "dist"
        for name, value in (("CONTENT", self.content), ("STATIC", self.static), ("DIST", self.dist)):
            patcher = mock.patch.object(build, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.write_post("2026-07-05-live.md",
                        "---\ntitle: 'A <b> & C'\ndescription: Live one.\n---\n"
                        "## Section\n\nHello world.\n")
        self.write_post("2026-07-06-wip.md", "---\ntitle: Work in progress\ndraft: true\n---\nSoon.\n")

    def write_post(self, name, text):
        (self.content / "posts" / name).write_text(text, encoding="utf-8")

    def build(self, **kwargs):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            build.build(**kwargs)
        return out.getvalue()

    def test_build_writes_every_expected_file(self):
        self.build()
        for rel in ("index.html", "posts/index.html", "posts/live/index.html",
                    "resume/index.html", "404.html", "feed.xml", "sitemap.xml",
                    ".nojekyll", "static/css/style.css"):
            with self.subTest(rel=rel):
                self.assertTrue((self.dist / rel).is_file())

    def test_summary_line_reports_posts_pages_and_time(self):
        summary = self.build()
        self.assertRegex(summary, r"^built 1 posts, 5 pages in \d+ ms\n$")

    def test_post_title_is_escaped_everywhere(self):
        self.build()
        page = (self.dist / "posts" / "live" / "index.html").read_text(encoding="utf-8")
        self.assertIn("A &lt;b&gt; &amp; C", page)
        self.assertNotIn("<b>", page)

    def test_post_body_is_rendered_markdown(self):
        self.build()
        page = (self.dist / "posts" / "live" / "index.html").read_text(encoding="utf-8")
        self.assertIn('<h2 id="section">Section</h2>', page)
        self.assertIn("<p>Hello world.</p>", page)

    def test_drafts_absent_by_default_and_present_when_requested(self):
        self.build()
        self.assertFalse((self.dist / "posts" / "wip").exists())
        self.build(include_drafts=True)
        self.assertTrue((self.dist / "posts" / "wip" / "index.html").is_file())

    def test_posts_page_says_so_when_there_are_none(self):
        for post in (self.content / "posts").glob("*.md"):
            post.unlink()
        self.build()
        self.assertIn("No posts yet.", (self.dist / "posts" / "index.html").read_text(encoding="utf-8"))


class InternalLinkTest(unittest.TestCase):
    """Every root-relative href/src in the real site must map to a file in dist/."""

    def test_internal_links_and_sources_resolve(self):
        with tempfile.TemporaryDirectory() as tmp:
            dist = Path(tmp) / "dist"
            with mock.patch.object(build, "DIST", dist), \
                    contextlib.redirect_stdout(io.StringIO()):
                build.build()

            missing = []
            for page in sorted(dist.rglob("*.html")):
                text = page.read_text(encoding="utf-8")
                for url in re.findall(r'(?:href|src)="(/[^"]*)"', text):
                    path = url.split("#")[0].split("?")[0].lstrip("/")
                    if not path or path.endswith("/"):
                        target = dist / path / "index.html"
                    else:
                        target = dist / path
                    if not target.is_file():
                        missing.append(f"{page.relative_to(dist)} -> {url}")
            self.assertEqual(missing, [])


class LoadPostsDescriptionTest(unittest.TestCase):
    def test_empty_description_line_uses_generated_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "posts").mkdir()
            (Path(tmp) / "posts" / "2026-07-05-e.md").write_text(
                "---\ntitle: E\ndescription:\n---\nGenerated from body.\n", encoding="utf-8")
            with mock.patch.object(build, "CONTENT", Path(tmp)):
                (post,) = build.load_posts(include_drafts=False)
        self.assertEqual(post.description, "Generated from body.")


RESUME = {
    "name": "Ada Tester",
    "tagline": "Analyst",
    "location": "Somewhere",
    "summary": "Builds <things> & *more*.",
    "links": [{"label": "github", "url": "https://github.com/x"},
              {"label": "TODO", "url": "TODO"}],
    "experience": [
        {"role": "Analyst", "org": "Acme", "start": "2023-04", "end": "present",
         "highlights": ["Did **x**", "TODO: y"]},
        {"role": "TODO", "org": "Ghost", "start": "2020", "end": "2021", "highlights": []},
    ],
    "education": [{"qualification": "BSc", "institution": "Uni", "start": "2015", "end": "2018"}],
    "skills": {"languages": ["python", "TODO"], "tools": ["TODO"]},
    "projects": [
        {"name": "Thing", "url": "", "description": "Does a thing"},
        {"name": "Other", "url": "https://o.example/", "description": "TODO"},
    ],
}


class ResumeTest(unittest.TestCase):
    def test_filled_fixture_renders_each_section(self):
        out = build.render_resume(RESUME)
        for heading in ("cat summary.txt", "cat experience.log", "cat education.log",
                        "ls skills/", "ls projects/"):
            self.assertIn(f'<h2 class="cmd">{heading}</h2>', out)
        self.assertIn("<strong>x</strong>", out)
        self.assertIn("2023-04 – present", out)
        self.assertIn("BSc", out)
        self.assertIn("python", out)

    def test_todo_fields_and_entries_are_omitted(self):
        out = build.render_resume(RESUME)
        self.assertNotIn("TODO", out)
        self.assertNotIn("Ghost", out)
        self.assertNotIn("tools", out)
        self.assertIn("Does a thing", out)

    def test_empty_sections_are_omitted_with_heading(self):
        out = build.render_resume({"name": "Only Name"})
        self.assertIn("<h1>Only Name</h1>", out)
        self.assertNotIn("cat experience.log", out)
        self.assertNotIn("ls projects/", out)

    def test_empty_url_gives_unlinked_project_name(self):
        out = build.render_resume(RESUME)
        self.assertIn('<strong class="entry-title">Thing</strong>', out)
        self.assertNotIn('href=""', out)

    def test_resume_text_is_escaped(self):
        out = build.render_resume(RESUME)
        self.assertIn("Builds &lt;things&gt; &amp; <em>more</em>.", out)
        self.assertNotIn("<things>", out)

    def test_find_todos_reports_paths(self):
        todos = build.find_todos(RESUME)
        self.assertIn("experience[1].role", todos)
        self.assertIn("links[1].label", todos)
        self.assertNotIn("name", todos)


class NewPostTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.content = Path(self._tmp.name)
        (self.content / "posts").mkdir()
        patcher = mock.patch.object(build, "CONTENT", self.content)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_creates_draft_with_front_matter(self):
        path = build.new_post("My Great Post!")
        today = date.today().isoformat()
        self.assertEqual(path.name, f"{today}-my-great-post.md")
        meta, body = build.parse_front_matter(path.read_text(encoding="utf-8"))
        self.assertEqual(meta["title"], "My Great Post!")
        self.assertEqual(meta["date"], today)
        self.assertEqual(meta["description"], "")
        self.assertIs(meta["draft"], True)
        self.assertEqual(body.strip(), "")

    def test_refuses_to_overwrite(self):
        build.new_post("Dup")
        with self.assertRaises(FileExistsError):
            build.new_post("Dup")

    def test_cli_exit_codes(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(build.main(["new", "Cli post"]), 0)
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(build.main(["new", "Cli post"]), 1)


class FeedAndServeTest(unittest.TestCase):
    """Uses the same temporary site as BuildTest: one live post and one draft."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        self.content = root / "content"
        (self.content / "posts").mkdir(parents=True)
        self.static = root / "static"
        self.static.mkdir()
        self.dist = root / "dist"
        for name, value in (("CONTENT", self.content), ("STATIC", self.static), ("DIST", self.dist)):
            patcher = mock.patch.object(build, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        (self.content / "posts" / "2026-07-05-live.md").write_text(
            "---\ntitle: 'Live & <kind>'\n---\nSee [older](/posts/old/) and ![i](/static/i.png).\n",
            encoding="utf-8")
        (self.content / "posts" / "2026-07-06-wip.md").write_text(
            "---\ntitle: Work in progress\ndraft: true\n---\nSoon.\n", encoding="utf-8")

    def quiet_build(self, **kwargs):
        with contextlib.redirect_stdout(io.StringIO()):
            build.build(**kwargs)

    def test_feed_parses_and_has_one_item_per_published_post(self):
        self.quiet_build()
        channel = ET.parse(self.dist / "feed.xml").getroot().find("channel")
        self.assertEqual(len(channel.findall("item")), 1)
        self.quiet_build(include_drafts=True)
        channel = ET.parse(self.dist / "feed.xml").getroot().find("channel")
        self.assertEqual([i.findtext("title") for i in channel.findall("item")], ["Live & <kind>"])

    def test_feed_links_and_images_are_absolute(self):
        self.quiet_build()
        item = ET.parse(self.dist / "feed.xml").getroot().find("channel/item")
        self.assertEqual(item.findtext("link"), "https://edwalk.github.io/posts/live/")
        self.assertEqual(item.find("guid").get("isPermaLink"), "true")
        body = item.findtext("description")
        self.assertIn('href="https://edwalk.github.io/posts/old/"', body)
        self.assertIn('src="https://edwalk.github.io/static/i.png"', body)

    def test_sitemap_parses_and_lists_pages(self):
        self.quiet_build()
        root = ET.parse(self.dist / "sitemap.xml").getroot()
        ns = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}
        locs = [u.findtext("s:loc", namespaces=ns) for u in root.findall("s:url", ns)]
        self.assertIn("https://edwalk.github.io/", locs)
        self.assertIn("https://edwalk.github.io/posts/live/", locs)
        self.assertNotIn("https://edwalk.github.io/posts/wip/", locs)

    def test_unknown_path_returns_styled_404(self):
        self.quiet_build()
        handler = functools.partial(build.SiteHandler, directory=str(self.dist))
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        url = f"http://127.0.0.1:{server.server_address[1]}/nope"
        with self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(url)
        self.assertEqual(caught.exception.code, 404)
        self.assertIn("No such file or directory", caught.exception.read().decode("utf-8"))


if __name__ == "__main__":
    unittest.main()
