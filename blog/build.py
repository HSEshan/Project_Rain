"""Turns a folder of Markdown posts into the static pages served at /blog.

    python blog/build.py CONTENT OUT              the published posts
    python blog/build.py CONTENT --serve          a preview with drafts, on http://localhost:8099/blog/

The posts are kept outside this repository (see README.md), and a content folder
inside it is refused.
"""

import argparse
import hashlib
import html
import re
import shutil
import sys
import tempfile
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from email.utils import format_datetime
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from string import Template

import markdown

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
FONT = REPO / "frontend/src/assets/fonts/inter.woff2"
SITE = "https://voice.eshanhs.dev"
# Marks a folder as built by this script, so it never empties another one
MARKER = ".built-by-rain-blog"
SLUG = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")
# What a post may publish besides its page. Anything else in its folder is refused,
# so that notes and originals never go out by accident
MEDIA = {".avif", ".gif", ".jpg", ".jpeg", ".png", ".svg", ".webp", ".mp4", ".webm"}
FILE = re.compile(r"[a-z0-9][a-z0-9._-]*")
KEYS = {"title", "date", "summary", "image", "draft"}


class ContentError(Exception):
    """Something in the content folder has to be fixed by its author."""


@dataclass(frozen=True)
class Post:
    slug: str
    title: str
    date: date
    summary: str
    body: str
    folder: Path
    image: str | None = None
    draft: bool = False

    @property
    def path(self) -> str:
        return f"/blog/{self.slug}/"


def read_post(folder: Path) -> Post:
    where = f"{folder.name}/post.md"
    if not SLUG.fullmatch(folder.name):
        raise ContentError(f"{folder.name}: use small letters, digits and single dashes")
    text = (folder / "post.md").read_text(encoding="utf-8-sig")
    parts = re.split(r"^---[ \t]*$\n?", text, maxsplit=2, flags=re.MULTILINE)
    if len(parts) != 3 or parts[0].strip():
        raise ContentError(f"{where}: start with the settings between two --- lines")
    settings = {}
    for line in filter(str.strip, parts[1].splitlines()):
        key, colon, value = line.partition(":")
        if not colon or key.strip() not in KEYS:
            raise ContentError(f"{where}: unknown setting {line!r}")
        settings[key.strip()] = value.strip()
    if missing := [key for key in ("title", "date", "summary") if not settings.get(key)]:
        raise ContentError(f"{where}: missing {', '.join(missing)}")
    try:
        day = date.fromisoformat(settings["date"])
    except ValueError:
        raise ContentError(f"{where}: write the date as 2030-01-31") from None
    if settings.get("draft", "false") not in ("true", "false"):
        raise ContentError(f"{where}: draft is true or false")
    image = settings.get("image")
    # By name, not is_file(): Windows finds Picture.PNG as picture.png, the server does not
    published = {path.name for path in folder.iterdir() if path.suffix in MEDIA}
    if image and (image not in published or image.startswith(".")):
        raise ContentError(f"{where}: there is no {image}")
    return Post(
        slug=folder.name,
        title=settings["title"],
        date=day,
        summary=settings["summary"],
        body=markdown.markdown(parts[2], extensions=["fenced_code", "tables", "sane_lists"]),
        folder=folder,
        image=image,
        draft=settings.get("draft") == "true",
    )


def media(folder: Path) -> list[Path]:
    """The pictures and videos next to a post."""
    found = []
    for path in sorted(folder.iterdir()):
        if path.suffix.lower() == ".md" or path.name.startswith("."):
            continue
        where = f"{folder.name}/{path.name}"
        if path.suffix not in MEDIA and path.suffix.lower() in MEDIA:
            raise ContentError(f"{where}: write the ending in small letters")
        if path.is_symlink() or not path.is_file() or path.suffix not in MEDIA:
            raise ContentError(f"{where}: only pictures and videos may lie next to a post")
        if not FILE.fullmatch(path.name):
            raise ContentError(f"{where}: use small letters, digits, dots and dashes")
        found.append(path)
    return found


def read_posts(content: Path, drafts: bool = False) -> list[Post]:
    """Newest first."""
    if content.resolve().is_relative_to(REPO):
        raise ContentError("Posts do not belong in this repository. Keep them in another folder")
    if not content.is_dir():
        raise ContentError(f"There is no folder {content}")
    posts = [read_post(path.parent) for path in sorted(content.glob("*/post.md"))]
    return sorted((p for p in posts if drafts or not p.draft), key=lambda p: p.date, reverse=True)


def long_date(day: date) -> str:
    return f"{day:%B} {day.day}, {day.year}"


def page(title: str, summary: str, path: str, main: str, style: str, image: str | None = None):
    share = image or "/landing/og.png"
    return Template((HERE / "page.html").read_text(encoding="utf-8")).substitute(
        title=html.escape(title),
        summary=html.escape(summary),
        url=SITE + path,
        image=SITE + share,
        kind="article" if path != "/blog/" else "website",
        style=style,
        main=main,
    )


def list_page(posts: list[Post], style: str) -> str:
    items = "\n".join(
        f'<li><a href="{p.path}"><time datetime="{p.date}">{long_date(p.date)}</time>'
        f"<h2>{html.escape(p.title)}</h2><p>{html.escape(p.summary)}</p></a></li>"
        for p in posts
    )
    main = (
        f'<h1>Blog</h1>\n<ul class="posts">\n{items}\n</ul>'
        if posts
        else "<h1>Blog</h1>\n<p>No posts yet.</p>"
    )
    return page("Rain blog", "Notes on building Rain.", "/blog/", main, style)


def post_page(post: Post, style: str) -> str:
    main = (
        f'<article>\n<header><time datetime="{post.date}">{long_date(post.date)}</time>'
        f"<h1>{html.escape(post.title)}</h1></header>\n{post.body}\n</article>\n"
        '<p class="back"><a href="/blog/">All posts</a></p>'
    )
    image = f"{post.path}{post.image}" if post.image else None
    return page(f"{post.title} | Rain blog", post.summary, post.path, main, style, image)


def feed(posts: list[Post]) -> str:
    items = "".join(
        f"<item><title>{html.escape(p.title)}</title><link>{SITE}{p.path}</link>"
        f"<guid>{SITE}{p.path}</guid><description>{html.escape(p.summary)}</description>"
        f"<pubDate>{format_datetime(datetime.combine(p.date, time(12), UTC))}</pubDate></item>\n"
        for p in posts
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n<rss version="2.0"><channel><title>Rain blog</title>'
        f"<link>{SITE}/blog/</link><description>Notes on building Rain.</description>\n{items}</channel></rss>\n"
    )


def build(content: Path, out: Path, drafts: bool = False) -> list[Post]:
    posts = read_posts(content, drafts)
    # Before the old pages go, so a wrong file leaves them alone
    files = {post.slug: media(post.folder) for post in posts}
    if out.exists():
        if any(out.iterdir()) and not (out / MARKER).exists():
            raise ContentError(f"{out} holds something else. Choose an empty folder")
        shutil.rmtree(out)
    out.mkdir(parents=True)
    (out / MARKER).touch()

    def write(name: str, text: str) -> None:
        (out / name).write_text(text, encoding="utf-8", newline="\n")

    css = (HERE / "style.css").read_text(encoding="utf-8")
    # The address changes with the file, so browsers may keep it for good
    style = f"/blog/style.css?v={hashlib.sha256(css.encode()).hexdigest()[:10]}"
    write("style.css", css)
    shutil.copy(FONT, out / "inter.woff2")
    write("index.html", list_page(posts, style))
    write("feed.xml", feed(posts))
    for post in posts:
        (out / post.slug).mkdir()
        for path in files[post.slug]:
            shutil.copy(path, out / post.slug)
        write(f"{post.slug}/index.html", post_page(post, style))
    return posts


class Preview(SimpleHTTPRequestHandler):
    def translate_path(self, path: str) -> str:
        return super().translate_path(path.removeprefix("/blog") or "/")


def main() -> None:
    ap = argparse.ArgumentParser(description="Builds the blog's pages from a folder of posts.")
    ap.add_argument("content", type=Path)
    ap.add_argument("out", type=Path, nargs="?")
    ap.add_argument("--drafts", action="store_true", help="include posts marked draft: true")
    ap.add_argument(
        "--serve", action="store_true", help="preview on this computer, drafts included"
    )
    args = ap.parse_args()
    if bool(args.out) == args.serve:
        ap.error("give either an output folder or --serve")
    try:
        if not args.serve:
            posts = build(args.content, args.out, args.drafts)
            print(f"{len(posts)} posts in {args.out}")
            return
        with tempfile.TemporaryDirectory() as temp:
            build(args.content, Path(temp) / "blog", drafts=True)
            handler = partial(Preview, directory=str(Path(temp) / "blog"))
            print("http://localhost:8099/blog/ (Ctrl+C to stop; start again to see changes)")
            ThreadingHTTPServer(("127.0.0.1", 8099), handler).serve_forever()
    except ContentError as error:
        sys.exit(str(error))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
