# Blog

Builds the pages at `/blog` from a folder of Markdown posts. The result is plain files: no database, no API and no
JavaScript, so a post can go live without a release of the app.

**The posts are not in this repository, and nothing about them belongs here**: no posts, drafts, pictures or lists of
topics. This folder is only the machinery, and `build.py` refuses a content folder inside the repository.

## A post

One folder each, whose name is its address (`/blog/my-post/`):

```
my-post/
  post.md        the text
  picture.webp   shown with ![what it shows](picture.webp)
```

`post.md` starts with its settings:

```
---
title: My post
date: 2030-01-31
summary: One line, for the list and for link previews.
image: picture.webp
draft: true
---
The text, in Markdown.
```

`image` (the link preview's picture) and `draft` are optional. Other `.md` files in the folder are never
published, and anything that is not a picture or video stops the build. Photos are published as they are, with their hidden data (place,
camera): remove it first. HTML
works inside the text, so only build posts you trust.

## Build and preview

```bash
pip install -r blog/requirements.txt
python blog/build.py ../my-posts --serve        # drafts included, http://localhost:8099/blog/
python blog/build.py ../my-posts blog_site      # what gets published
python -m unittest discover -s blog
```

Caddy serves `blog_site/` (gitignored) at `/blog`, so to publish, build and put the files there on the server. The page
links to `/favicon.svg` and `/landing/og.png`, which the app serves; the preview does without them.
