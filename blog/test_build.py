"""python -m unittest discover -s blog"""

import tempfile
import unittest
from pathlib import Path

import build as blog

POST = """---
title: Fish & <chips>
date: 2030-01-31
summary: A "short" line
---
# Heading

Some *text* and `code`.

![A dot](dot.png)
"""


class BuildTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.content, self.out = Path(temp.name) / "content", Path(temp.name) / "out"
        self.add("first", POST)

    def add(self, slug, text):
        folder = self.content / slug
        folder.mkdir(parents=True)
        (folder / "post.md").write_text(text, encoding="utf-8")
        (folder / "dot.png").write_bytes(b"png")
        (folder / "notes.md").write_text("private", encoding="utf-8")

    def text(self, name):
        return (self.out / name).read_text(encoding="utf-8")

    def test_a_post_has_its_own_page_title_and_preview(self):
        blog.build(self.content, self.out)
        page = self.text("first/index.html")
        self.assertIn("<title>Fish &amp; &lt;chips&gt; | Rain blog</title>", page)
        self.assertIn('content="A &quot;short&quot; line"', page)
        self.assertIn("<em>text</em>", page)
        self.assertIn("January 31, 2030", page)
        self.assertIn('href="/blog/first/"', self.text("index.html"))
        self.assertIn("https://voice.eshanhs.dev/blog/first/", self.text("feed.xml"))

    def test_pictures_are_published_and_notes_are_not(self):
        blog.build(self.content, self.out)
        self.assertTrue((self.out / "first/dot.png").exists())
        self.assertEqual(list(self.out.rglob("*.md")), [])

    def test_anything_else_next_to_a_post_stops_the_build(self):
        blog.build(self.content, self.out)
        for name in ("notes.txt", "cover.psd", "My Picture.png"):
            with self.subTest(name):
                extra = self.content / "first" / name
                extra.write_bytes(b"x")
                with self.assertRaisesRegex(blog.ContentError, name):
                    blog.build(self.content, self.out)
                self.assertTrue((self.out / "first/index.html").exists())
                extra.unlink()

    def test_a_capital_ending_gets_its_own_message(self):
        (self.content / "first" / "photo.JPG").write_bytes(b"x")
        with self.assertRaisesRegex(blog.ContentError, "small letters"):
            blog.build(self.content, self.out)

    def test_the_preview_picture_must_be_one_that_is_published(self):
        self.add("second", POST.replace("---\n#", "image: post.md\n---\n#"))
        with self.assertRaisesRegex(blog.ContentError, "there is no post.md"):
            blog.build(self.content, self.out)

    def test_the_preview_picture_must_match_to_the_letter(self):
        self.add("second", POST.replace("---\n#", "image: Dot.png\n---\n#"))
        with self.assertRaisesRegex(blog.ContentError, "there is no Dot.png"):
            blog.build(self.content, self.out)

    def test_a_draft_is_left_out(self):
        self.add("later", POST.replace("---\n#", "draft: true\n---\n#").replace("Fish", "Secret"))
        blog.build(self.content, self.out)
        self.assertFalse((self.out / "later").exists())
        self.assertNotIn("Secret", self.text("index.html") + self.text("feed.xml"))
        self.assertEqual(len(blog.build(self.content, self.out, drafts=True)), 2)

    def test_the_newest_is_first_and_a_removed_post_goes(self):
        self.add("older", POST.replace("2030", "2029"))
        self.assertEqual([p.slug for p in blog.build(self.content, self.out)], ["first", "older"])
        for file in (self.content / "older").iterdir():
            file.unlink()
        blog.build(self.content, self.out)
        self.assertFalse((self.out / "older").exists())

    def test_posts_inside_the_repository_are_refused(self):
        with self.assertRaisesRegex(blog.ContentError, "do not belong"):
            blog.read_posts(blog.REPO / "blog")

    def test_it_does_not_empty_a_folder_it_did_not_make(self):
        self.out.mkdir()
        (self.out / "thesis.txt").write_text("keep")
        with self.assertRaisesRegex(blog.ContentError, "holds something else"):
            blog.build(self.content, self.out)
        self.assertTrue((self.out / "thesis.txt").exists())

    def test_mistakes_are_named(self):
        for wrong, message in (
            (POST.replace("title: Fish & <chips>\n", ""), "missing title"),
            (POST.replace("2030-01-31", "31/1/2030"), "write the date"),
            (POST.replace("summary", "sumary"), "unknown setting"),
            ("no settings", "between two ---"),
        ):
            (self.content / "first/post.md").write_text(wrong, encoding="utf-8")
            with self.subTest(message), self.assertRaisesRegex(blog.ContentError, message):
                blog.read_posts(self.content)


if __name__ == "__main__":
    unittest.main()
