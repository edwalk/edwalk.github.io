"""Static site generator for "From the Nosebleeds".

Usage:
    python3 build.py              build into dist/ (same as "build")
    python3 build.py build        build into dist/
    python3 build.py serve        build, serve and rebuild on change (not implemented yet)
    python3 build.py new TITLE    scaffold a post (not implemented yet)

Standard library only (Python 3.12+).
"""
import argparse
import html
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


# --- Markdown -------------------------------------------------------------

MAX_NEST = 8  # blockquote/list nesting beyond this is treated as plain text
TOKEN = re.compile("\x00(\\d+)\x00")
CODE_SPAN = re.compile(r"(?<!`)(`+)(?!`)(.+?)(?<!`)\1(?!`)")
BACKSLASH = re.compile(r"\\([\\`*_\[\]()#\-.!|<>])")
IMAGE = re.compile(r"!\[([^\]]*)\]\(([^)\s]+)(?:\s+&quot;(.*?)&quot;)?\)")
LINK = re.compile(r"\[([^\]]+)\]\(([^)\s]+)(?:\s+&quot;(.*?)&quot;)?\)")
AUTOLINK = re.compile(r"&lt;(https?://.+?)&gt;")
BOLD = re.compile(r"\*\*(?=\S)(.+?)(?<=\S)\*\*")
ITALIC_STAR = re.compile(r"(?<![*\w])\*(?=\S)(.+?)(?<=\S)\*(?![*\w])")
ITALIC_UNDER = re.compile(r"(?<!\w)_(?=\S)(.+?)(?<=\S)_(?!\w)")
HEADING = re.compile(r"(#{1,4}) (.+)")
FENCE = re.compile(r"```\s*([^`\s]*)\s*")
HR = re.compile(r"-{3,}|\*{3,}|_{3,}")
UL = re.compile(r"([-*]) (.*)")
OL = re.compile(r"(\d+)\. (.*)")
RAW_HTML = re.compile(r"<[a-zA-Z][a-zA-Z0-9-]*(?:\s|/?>|$)")
ALIGN_CELL = re.compile(r":?-+:?")


def render_inline(text: str) -> str:
    """Render one line (or joined paragraph) of inline Markdown to HTML.

    Code spans, escapes and generated tags are stashed as placeholder tokens so
    that later steps cannot touch their contents.
    """
    slots: list[str] = []

    def stash(fragment: str) -> str:
        slots.append(fragment)
        return f"\x00{len(slots) - 1}\x00"

    def restore(s: str) -> str:
        while TOKEN.search(s):
            s = TOKEN.sub(lambda m: slots[int(m.group(1))], s)
        return s

    def attr(s: str) -> str:
        """Already-escaped text as an attribute value: no tags, no tokens."""
        return re.sub(r"<[^>]*>", "", restore(s))

    def emphasis(s: str) -> str:
        s = BOLD.sub(r"<strong>\1</strong>", s)
        s = ITALIC_STAR.sub(r"<em>\1</em>", s)
        return ITALIC_UNDER.sub(r"<em>\1</em>", s)

    def image(m: re.Match) -> str:
        title = f' title="{attr(m.group(3))}"' if m.group(3) is not None else ""
        return stash(f'<img src="{attr(m.group(2))}" alt="{attr(m.group(1))}"{title} loading="lazy">')

    def link(m: re.Match) -> str:
        href = attr(m.group(2))
        if re.match(r"\s*(javascript|vbscript|data):", html.unescape(href), re.IGNORECASE):
            href = "#"
        tag = f' href="{href}"'
        if m.group(3) is not None:
            tag += f' title="{attr(m.group(3))}"'
        if href.startswith(("http://", "https://")):
            tag += ' rel="noopener"'
        return stash(f"<a{tag}>{emphasis(m.group(1))}</a>")

    def autolink(m: re.Match) -> str:
        url = attr(m.group(1))
        return stash(f'<a href="{url}" rel="noopener">{url}</a>')

    text = text.replace("\x01", stash("<br>"))  # hard break marker from paragraphs
    text = CODE_SPAN.sub(lambda m: stash(f"<code>{html.escape(m.group(2))}</code>"), text)
    text = BACKSLASH.sub(lambda m: stash(html.escape(m.group(1))), text)
    text = html.escape(text)
    text = IMAGE.sub(image, text)
    text = LINK.sub(link, text)
    text = AUTOLINK.sub(autolink, text)
    return restore(emphasis(text))


def _unique_id(base: str, ids: set[str]) -> str:
    candidate, k = base, 2
    while candidate in ids:
        candidate = f"{base}-{k}"
        k += 1
    ids.add(candidate)
    return candidate


def _split_row(line: str) -> list[str]:
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|") and not s.endswith("\\|"):
        s = s[:-1]
    return [c.strip() for c in re.split(r"(?<!\\)\|", s)]


def _align(cell: str) -> str | None:
    left, right = cell.startswith(":"), cell.endswith(":")
    if left and right:
        return "center"
    if right:
        return "right"
    if left:
        return "left"
    return None


def _cell(tag: str, content: str, align: str | None) -> str:
    style = f' style="text-align:{align}"' if align else ""
    return f"<{tag}{style}>{render_inline(content)}</{tag}>"


def _table(lines: list[str], start: int, head: list[str], sep: list[str]) -> tuple[str, int]:
    aligns = [_align(c) for c in sep]
    rows, j = [], start
    while j < len(lines) and lines[j].strip() and "|" in lines[j]:
        cells = _split_row(lines[j])
        rows.append((cells + [""] * len(head))[: len(head)])
        j += 1
    ths = "".join(_cell("th", c, a) for c, a in zip(head, aligns))
    trs = "".join(
        "<tr>" + "".join(_cell("td", c, a) for c, a in zip(row, aligns)) + "</tr>"
        for row in rows
    )
    return (
        '<div class="table-wrap"><table>'
        f"<thead><tr>{ths}</tr></thead><tbody>{trs}</tbody></table></div>",
        j,
    )


def _starts_block(s: str) -> bool:
    return bool(
        (s.startswith("```") and FENCE.fullmatch(s))
        or HEADING.fullmatch(s)
        or HR.fullmatch(s)
        or s.startswith(">")
        or UL.fullmatch(s)
        or OL.fullmatch(s)
    )


def _join_paragraph(lines: list[str]) -> str:
    """Join paragraph lines with spaces; two trailing spaces or a backslash give a hard break."""
    text = ""
    for k, raw in enumerate(lines):
        piece = raw.strip()
        if k == len(lines) - 1:
            text += piece
        elif raw.endswith("  "):
            text += piece + "\x01"
        elif piece.endswith("\\") and not piece.endswith("\\\\"):
            text += piece[:-1] + "\x01"
        else:
            text += piece + " "
    return text


def _parse_list(lines: list[str], i: int, tag: str, ids: set[str], depth: int) -> tuple[str, int]:
    """Parse consecutive items of one list. Returns (html, index after the list)."""
    item_re = UL if tag == "ul" else OL
    n = len(lines)
    items: list[tuple[bool, list[tuple[str, str]]]] = []
    while True:
        first = item_re.fullmatch(lines[i].strip()).group(2)
        i += 1
        cont: list[str] = []
        while i < n:
            line = lines[i]
            if line.strip() and line[0] in " \t":
                cont.append(line)
                i += 1
            elif not line.strip():
                j = i
                while j < n and not lines[j].strip():
                    j += 1
                if j < n and lines[j][0] in " \t":
                    cont.extend([""] * (j - i))
                    i = j
                else:
                    break
            else:
                break
        indents = [len(c) - len(c.lstrip()) for c in cont if c.strip()]
        if indents:
            cut = min(indents)
            cont = [c[cut:] if c.strip() else "" for c in cont]
        body = [first] + cont
        loose = any(not b.strip() for b in body)
        items.append((loose, _blocks(body, ids, depth + 1)))

        j = i
        while j < n and not lines[j].strip():
            j += 1
        if j < n and not lines[j][0].isspace() and item_re.fullmatch(lines[j].strip()):
            i = j
        else:
            break

    lis = []
    for loose, blocks in items:
        inner = "".join(
            f"<p>{payload}</p>" if kind == "p" and loose else payload
            for kind, payload in blocks
        )
        lis.append(f"<li>{inner}</li>")
    return f"<{tag}>{''.join(lis)}</{tag}>", i


def _blocks(lines: list[str], ids: set[str], depth: int = 0) -> list[tuple[str, str]]:
    """Parse lines into (kind, html) blocks. Kind 'p' holds inline HTML to be wrapped in <p>."""
    out: list[tuple[str, str]] = []
    n = len(lines)
    i = 0
    while i < n:
        s = lines[i].strip()
        if not s:
            i += 1
            continue

        fence = FENCE.fullmatch(s) if s.startswith("```") else None
        if fence:
            lang = fence.group(1)
            j = i + 1
            body = []
            while j < n and lines[j].strip() != "```":
                body.append(lines[j])
                j += 1
            cls = f' class="language-{html.escape(lang)}"' if lang else ""
            out.append(("html", f"<pre><code{cls}>{html.escape(chr(10).join(body))}</code></pre>"))
            i = j + 1
            continue

        heading = HEADING.fullmatch(s)
        if heading:
            level = len(heading.group(1))
            text = heading.group(2).strip()
            anchor = _unique_id(slugify(text) or "section", ids)
            out.append(("html", f'<h{level} id="{anchor}">{render_inline(text)}</h{level}>'))
            i += 1
            continue

        if HR.fullmatch(s):
            out.append(("html", "<hr>"))
            i += 1
            continue

        if s.startswith(">") and depth < MAX_NEST:
            inner = []
            while i < n and lines[i].strip().startswith(">"):
                inner.append(re.sub(r"^\s*> ?", "", lines[i], count=1))
                i += 1
            out.append(("html", f"<blockquote>{_render(_blocks(inner, ids, depth + 1))}</blockquote>"))
            continue

        if (UL.fullmatch(s) or OL.fullmatch(s)) and depth < MAX_NEST:
            tag = "ul" if UL.fullmatch(s) else "ol"
            list_html, i = _parse_list(lines, i, tag, ids, depth)
            out.append(("html", list_html))
            continue

        if "|" in s and i + 1 < n and "|" in lines[i + 1]:
            head = _split_row(s)
            sep = _split_row(lines[i + 1])
            if len(sep) == len(head) and all(ALIGN_CELL.fullmatch(c) for c in sep):
                table_html, i = _table(lines, i + 2, head, sep)
                out.append(("html", table_html))
                continue

        if RAW_HTML.match(s):
            j = i
            while j < n and lines[j].strip():
                j += 1
            out.append(("html", "\n".join(lines[i:j])))
            i = j
            continue

        j = i
        while j < n and lines[j].strip() and (j == i or not _starts_block(lines[j].strip())):
            j += 1
        out.append(("p", render_inline(_join_paragraph(lines[i:j]))))
        i = j
    return out


def _render(blocks: list[tuple[str, str]]) -> str:
    return "\n".join(f"<p>{p}</p>" if kind == "p" else p for kind, p in blocks)


def render_markdown(text: str) -> str:
    """Render the supported Markdown subset to an HTML fragment. Never raises on text input."""
    text = text.replace("\x00", "�").replace("\x01", "�")
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    return _render(_blocks(lines, set()))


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
