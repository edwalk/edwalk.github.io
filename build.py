"""Static site generator for "From the Nosebleeds".

Usage:
    python3 build.py              build into dist/ (same as "build")
    python3 build.py build        build into dist/
    python3 build.py serve        build, serve and rebuild on change (not implemented yet)
    python3 build.py new TITLE    scaffold a post (not implemented yet)

Standard library only (Python 3.12+).
"""
import argparse
import re
import shutil
import sys
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

SITE = {
    "title": "From the Nosebleeds",
    "author": "Edward Walker",
    "base_url": "https://edwalk.github.io",  # no trailing slash
    "description": "Notes on sports analytics and data engineering.",
    "prompt_user": "edward",
    "prompt_host": "nosebleeds",
    "lang": "en",
}

ROOT = Path(__file__).parent
CONTENT = ROOT / "content"
TEMPLATES = ROOT / "templates"
STATIC = ROOT / "static"
DIST = ROOT / "dist"

DESCRIPTION_LIMIT = 160
FILENAME_DATE = re.compile(r"^(\d{4}-\d{2}-\d{2})-(.+)$")


def _parse_value(raw: str):
    """Turn one raw front matter value into a str or bool (unquoted true/false)."""
    value = raw.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
        return value[1:-1]
    if value.lower() == "true":
        return True
    if value.lower() == "false":
        return False
    return value


def parse_front_matter(text: str) -> tuple[dict, str]:
    """Split a leading ``---`` block of ``key: value`` lines from the body."""
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].rstrip("\r\n") != "---":
        return {}, text
    meta: dict = {}
    for index in range(1, len(lines)):
        line = lines[index].rstrip("\r\n")
        if line == "---":
            return meta, "".join(lines[index + 1:])
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, sep, raw = line.partition(":")
        if not sep:
            raise ValueError(f"front matter line has no colon: {line!r}")
        meta[key.strip()] = _parse_value(raw)
    raise ValueError("front matter is not closed with a '---' line")


def parse_date(value: str) -> date:
    """Accept YYYY-MM-DD or a full ISO timestamp; keep only the date part."""
    return datetime.fromisoformat(value.strip()).date()


def slugify(text: str) -> str:
    """Lowercase ASCII slug: accents dropped, other runs of characters become '-'."""
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", "-", ascii_text.lower()).strip("-")


@dataclass
class Post:
    title: str
    date: date
    slug: str
    description: str
    draft: bool
    body_md: str
    source: Path
    html: str = ""
    url: str = field(init=False)

    def __post_init__(self) -> None:
        self.url = f"/posts/{self.slug}/"


def _plain_text(markdown: str) -> str:
    """Strip the common Markdown markers from a paragraph, keeping its words."""
    text = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"\1", markdown)  # images
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)  # links
    text = re.sub(r"`([^`]*)`", r"\1", text)  # inline code
    text = re.sub(r"(\*+|(?<!\w)_+|_+(?!\w))", "", text)  # emphasis markers
    text = re.sub(r"^\s*(#+|>|[-+*]|\d+\.)\s+", "", text, flags=re.M)  # block markers
    return " ".join(text.split())


def _default_description(body_md: str) -> str:
    """First paragraph of the body, plain text, cut to DESCRIPTION_LIMIT on a word boundary."""
    paragraphs = [p for p in re.split(r"\n\s*\n", body_md.strip()) if p.strip()]
    text = _plain_text(paragraphs[0]) if paragraphs else ""
    if len(text) <= DESCRIPTION_LIMIT:
        return text
    cut = text[: DESCRIPTION_LIMIT - 1]
    head, sep, _ = cut.rpartition(" ")
    if sep:
        cut = head
    return cut.rstrip() + "…"


def load_posts(include_drafts: bool) -> list[Post]:
    """Read content/posts/*.md, newest first. Drafts are dropped unless asked for."""
    posts: list[Post] = []
    seen: dict[str, Path] = {}
    for source in sorted((CONTENT / "posts").glob("*.md")):
        meta, body = parse_front_matter(source.read_text(encoding="utf-8"))

        match = FILENAME_DATE.match(source.stem)
        slug = match.group(2) if match else source.stem
        if "date" in meta:
            post_date = parse_date(str(meta["date"]))
        elif match:
            post_date = parse_date(match.group(1))
        else:
            raise ValueError(f"{source.name}: no date in front matter or filename")

        title = meta.get("title")
        if not title:
            raise ValueError(f"{source.name}: title is required")

        draft = meta.get("draft", False)
        if not isinstance(draft, bool):
            raise ValueError(f"{source.name}: draft must be true or false")

        if slug in seen:
            raise ValueError(f"{source.name}: duplicate slug {slug!r} (also {seen[slug].name})")
        seen[slug] = source

        description = str(meta["description"]) if "description" in meta else _default_description(body)
        posts.append(Post(
            title=str(title),
            date=post_date,
            slug=slug,
            description=description,
            draft=draft,
            body_md=body,
            source=source,
        ))

    posts = [p for p in posts if include_drafts or not p.draft]
    posts.sort(key=lambda p: (p.date, p.slug), reverse=True)
    return posts


def build() -> None:
    """Recreate dist/ from scratch: copy static assets and add .nojekyll."""
    if DIST.exists():
        shutil.rmtree(DIST)
    DIST.mkdir(parents=True)
    if STATIC.exists():
        shutil.copytree(STATIC, DIST / "static")
    (DIST / ".nojekyll").write_text("", encoding="utf-8")


def not_implemented(name: str) -> int:
    print(f"{name}: not implemented", file=sys.stderr)
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="build.py", description=SITE["title"])
    subparsers = parser.add_subparsers(dest="command")
    subparsers.add_parser("build", help="build into dist/ (default)")
    subparsers.add_parser("serve", help="build, serve and rebuild on change")
    new = subparsers.add_parser("new", help="scaffold a new post")
    new.add_argument("title", nargs="?", help="post title")
    args = parser.parse_args(argv)

    command = args.command or "build"
    if command == "build":
        build()
        return 0
    if command == "serve":
        return not_implemented("serve")
    if command == "new":
        return not_implemented("new")
    parser.error(f"unknown command: {command}")
    return 2  # pragma: no cover


if __name__ == "__main__":
    sys.exit(main())
