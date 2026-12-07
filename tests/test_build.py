import sys
import tempfile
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


if __name__ == "__main__":
    unittest.main()
