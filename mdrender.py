"""Markdown-to-HTML rendering for build.py: a block parser and an inline renderer.

Standard library only. The supported subset:

Blocks
- `#` to `####` headings, with slug ids (duplicates get `-2`, `-3`)
- paragraphs; consecutive lines join with a space
- fenced code: three backticks, optional language as the first word of the
  info string (anything after it is ignored), closed by a line of three backticks
- `>` blockquotes, parsed recursively
- `- ` / `* ` unordered and `1. ` ordered lists; lines indented 2+ spaces
  continue an item, so lists nest
- `---`, `***` or `___` rules
- pipe tables with `:` alignment in the separator row
- raw HTML: a block starting with `<` and a letter passes through verbatim
  up to the next blank line

Inline
- `code` spans, `**bold**`, `*italic*` and `_italic_` (not inside words)
- `[text](url)` and `[text](url "title")` links, `![alt](src)` images; a URL
  may contain one level of balanced parentheses
- `<https://example.com>` autolinks
- backslash escapes; two trailing spaces or a trailing backslash give `<br>`
- everything else is HTML-escaped

Not supported: setext headings, indented code blocks, reference-style links,
footnotes, task lists, definition lists.
"""
import html
import re
import unicodedata


def slugify(text: str) -> str:
    """Lowercase ASCII slug: accents dropped, other runs of characters become '-'."""
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", "-", ascii_text.lower()).strip("-")


# --- Markdown -------------------------------------------------------------

MAX_NEST = 8  # blockquote/list nesting beyond this is treated as plain text
TOKEN = re.compile("\x00(\\d+)\x00")
CODE_SPAN = re.compile(r"(?<!`)(`+)(?!`)(.+?)(?<!`)\1(?!`)")
BACKSLASH = re.compile(r"\\([\\`*_\[\]()#\-.!|<>])")
URL = r"((?:[^()\s]|\([^()\s]*\))+)"  # one level of balanced parentheses
IMAGE = re.compile(r"!\[([^\]]*)\]\(" + URL + r"(?:\s+&quot;(.*?)&quot;)?\)")
LINK = re.compile(r"\[([^\]]+)\]\(" + URL + r"(?:\s+&quot;(.*?)&quot;)?\)")
AUTOLINK = re.compile(r"&lt;(https?://.+?)&gt;")
BOLD = re.compile(r"\*\*(?=\S)(.+?)(?<=\S)\*\*")
ITALIC_STAR = re.compile(r"(?<![*\w])\*(?=\S)(.+?)(?<=\S)\*(?![*\w])")
ITALIC_UNDER = re.compile(r"(?<!\w)_(?=\S)(.+?)(?<=\S)_(?!\w)")
HEADING = re.compile(r"(#{1,4}) (.+)")
FENCE = re.compile(r"```\s*([^`\s]*)(?:\s[^`]*)?")  # language word, rest of info string ignored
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
