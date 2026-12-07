"""Static site generator for "From the Nosebleeds".

Usage:
    python3 build.py                        build into dist/ (same as "build")
    python3 build.py build [--drafts]       build into dist/
    python3 build.py serve [--port N] [--drafts]
                                            build, serve on 127.0.0.1, rebuild on change
    python3 build.py new "Post title"       scaffold a draft post in content/posts/

Standard library only (Python 3.12+). Markdown rendering lives in mdrender.py.
"""
import argparse
import functools
import html
import re
import shutil
import sys
import threading
import time
import tomllib
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from email.utils import format_datetime
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape

from mdrender import render_inline, render_markdown, slugify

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

        # An empty "description:" line means "use the generated one".
        description = str(meta.get("description") or "").strip() or _default_description(body)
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


esc = html.escape  # use on every value that comes from content
PLACEHOLDER = re.compile(r"\{\{\s*(\w+)\s*\}\}")
READING_WPM = 220
FEED_LIMIT = 20


def render_template(name: str, **ctx) -> str:
    """Fill {{ key }} slots in templates/<name>. Values are inserted as given (callers escape)."""
    text = (TEMPLATES / name).read_text(encoding="utf-8")

    def substitute(m: re.Match) -> str:
        key = m.group(1)
        if key not in ctx:
            raise KeyError(f"template {name!r} has no value for {key!r}")
        return str(ctx[key])

    return PLACEHOLDER.sub(substitute, text)


# --- Resume -----------------------------------------------------------------

def load_resume() -> dict:
    path = CONTENT / "resume.toml"
    if not path.exists():
        return {}
    with path.open("rb") as handle:
        return tomllib.load(handle)


def _todo(value) -> bool:
    return isinstance(value, str) and value.strip().startswith("TODO")


def _field(value) -> str:
    """A field's text, or '' when it is missing or still a TODO placeholder."""
    if value is None or _todo(value):
        return ""
    return str(value).strip()


def find_todos(data, prefix: str = "") -> list[str]:
    """Paths of every value still holding a TODO placeholder, e.g. experience[0].role."""
    found: list[str] = []
    if isinstance(data, dict):
        for key, value in data.items():
            found += find_todos(value, f"{prefix}.{key}" if prefix else key)
    elif isinstance(data, list):
        for index, value in enumerate(data):
            found += find_todos(value, f"{prefix}[{index}]")
    elif _todo(data):
        found.append(prefix)
    return found


def _section(command: str, inner: str) -> str:
    return f'<h2 class="cmd">{esc(command)}</h2>\n{inner}' if inner else ""


def _entries(items: list, title_key: str, org_key: str, highlights_key: str | None = None) -> str:
    out = []
    for item in items:
        title = _field(item.get(title_key))
        if not title:
            continue
        org = _field(item.get(org_key))
        dates = " – ".join(v for v in (_field(item.get("start")), _field(item.get("end"))) if v)
        head = f'<strong class="entry-title">{esc(title)}</strong>'
        if org:
            head += f' <span class="entry-org">{esc(org)}</span>'
        if dates:
            head += f' <span class="entry-dates">{esc(dates)}</span>'
        points = []
        if highlights_key:
            points = [render_inline(_field(h)) for h in item.get(highlights_key, []) if _field(h)]
        listing = "<ul>" + "".join(f"<li>{p}</li>" for p in points) + "</ul>" if points else ""
        out.append(f'<div class="entry"><p class="entry-head">{head}</p>{listing}</div>')
    return "".join(out)


def _skill_rows(skills: dict) -> str:
    rows = []
    for group, values in skills.items():
        if _todo(group) or not isinstance(values, list):
            continue
        items = [v for v in (_field(x) for x in values) if v]
        if items:
            rows.append(f'<p class="skill-row"><span class="skill-group">{esc(group)}</span> '
                        f'{esc(", ".join(items))}</p>')
    return "".join(rows)


def _project_list(projects: list) -> str:
    out = []
    for project in projects:
        name = _field(project.get("name"))
        if not name:
            continue
        url = _field(project.get("url"))
        title = f'<a href="{esc(url)}" rel="noopener">{esc(name)}</a>' if url else esc(name)
        desc = _field(project.get("description"))
        body = f"<p>{esc(desc)}</p>" if desc else ""
        out.append(f'<div class="entry"><p class="entry-head">'
                   f'<strong class="entry-title">{title}</strong></p>{body}</div>')
    return "".join(out)


def render_resume(data: dict) -> str:
    """Body HTML for the resume page. TODO values and empty sections are left out."""
    name = _field(data.get("name")) or SITE["author"]
    parts = [f"<h1>{esc(name)}</h1>"]
    if tagline := _field(data.get("tagline")):
        parts.append(f'<p class="tagline">{esc(tagline)}</p>')
    if location := _field(data.get("location")):
        parts.append(f'<p class="post-meta">{esc(location)}</p>')
    links = [f'<a href="{esc(url)}" rel="noopener">{esc(label)}</a>'
             for label, url in ((_field(l.get("label")), _field(l.get("url")))
                                for l in data.get("links", []))
             if label and url]
    if links:
        parts.append('<p class="resume-links">' + " ".join(f"[{link}]" for link in links) + "</p>")

    summary = _field(data.get("summary"))
    parts.append(_section("cat summary.txt", f"<p>{render_inline(summary)}</p>" if summary else ""))
    parts.append(_section("cat experience.log",
                          _entries(data.get("experience", []), "role", "org", "highlights")))
    parts.append(_section("cat education.log",
                          _entries(data.get("education", []), "qualification", "institution")))
    parts.append(_section("ls skills/", _skill_rows(data.get("skills", {}))))
    parts.append(_section("ls projects/", _project_list(data.get("projects", []))))
    return "\n".join(p for p in parts if p)


# --- Pages ------------------------------------------------------------------

def page(content: str, *, title: str | None, description: str, path: str,
         prompt_path: str, active: str | None = None, og_type: str = "website") -> str:
    """Wrap a page fragment in base.html."""
    page_title = f"{title} · {SITE['title']}" if title else SITE["title"]
    nav = {name: (' aria-current="page"' if name == active else "")
           for name in ("home", "posts", "resume")}
    return render_template(
        "base.html",
        lang=esc(SITE["lang"]),
        page_title=esc(page_title),
        description=esc(description),
        canonical=esc(SITE["base_url"] + path),
        og_type=og_type,
        site_title=esc(SITE["title"]),
        prompt_user=esc(SITE["prompt_user"]),
        prompt_host=esc(SITE["prompt_host"]),
        prompt_path=esc(prompt_path),
        nav_home=nav["home"],
        nav_posts=nav["posts"],
        nav_resume=nav["resume"],
        year=datetime.now().year,
        author=esc(SITE["author"]),
        content=content,
    )


def render_post_list(posts: list[Post]) -> str:
    items = []
    for post in posts:
        iso = post.date.isoformat()
        items.append(
            f'  <li><time datetime="{iso}">{iso}</time> '
            f'<a href="{post.url}">{esc(post.title)}</a>\n'
            f'      <span class="post-desc">{esc(post.description)}</span></li>'
        )
    return '<ul class="post-list">\n' + "\n".join(items) + "\n</ul>"


def home_page(posts: list[Post], resume: dict) -> str:
    summary = _field(resume.get("summary"))
    intro = f"<p>{render_inline(summary)}</p>" if summary else f"<p>{esc(SITE['description'])}</p>"
    content = render_template(
        "home.html",
        site_title=esc(SITE["title"]),
        intro=intro,
        post_list=render_post_list(posts[:5]),
    )
    return page(content, title=None, description=SITE["description"], path="/",
                prompt_path="~", active="home")


def posts_page(posts: list[Post]) -> str:
    content = render_template(
        "posts.html",
        post_list=render_post_list(posts) if posts else "<p>No posts yet.</p>",
    )
    return page(content, title="Posts", description=SITE["description"], path="/posts/",
                prompt_path="~/posts", active="posts")


def post_page(post: Post, newer: Post | None, older: Post | None) -> str:
    newer_link = (f'<a href="{newer.url}">← newer: {esc(newer.title)}</a>' if newer else "")
    older_link = (f'<a href="{older.url}">older: {esc(older.title)} →</a>' if older else "")
    words = len(post.body_md.split())
    content = render_template(
        "post.html",
        title=esc(post.title),
        date_iso=post.date.isoformat(),
        reading_time=max(1, round(words / READING_WPM)),
        body=post.html,
        newer_link=newer_link,
        older_link=older_link,
    )
    return page(content, title=post.title, description=post.description, path=post.url,
                prompt_path=f"~{post.url.rstrip('/')}", active="posts", og_type="article")


def resume_page(resume: dict) -> str:
    content = render_template("resume.html", body=render_resume(resume))
    return page(content, title="Resume", description=SITE["description"], path="/resume/",
                prompt_path="~/resume", active="resume")


def not_found_page() -> str:
    content = render_template("404.html", prompt_path="~/404")
    return page(content, title="404", description=SITE["description"], path="/404.html",
                prompt_path="~/404")


# --- Feed and sitemap -------------------------------------------------------

def _absolute_urls(fragment: str) -> str:
    """Make root-relative href/src values absolute, for feed readers."""
    base = SITE["base_url"]
    return re.sub(r'(href|src)="/(?!/)', lambda m: f'{m.group(1)}="{base}/', fragment)


def _cdata(text: str) -> str:
    return text.replace("]]>", "]]]]><![CDATA[>")


def feed_xml(published: list[Post]) -> str:
    base = SITE["base_url"]
    items = []
    for post in published[:FEED_LIMIT]:
        link = base + post.url
        pub = datetime.combine(post.date, datetime.min.time(), tzinfo=timezone.utc)
        items.append(
            "<item>"
            f"<title>{xml_escape(post.title)}</title>"
            f"<link>{xml_escape(link)}</link>"
            f'<guid isPermaLink="true">{xml_escape(link)}</guid>'
            f"<pubDate>{format_datetime(pub)}</pubDate>"
            f"<description><![CDATA[{_cdata(_absolute_urls(post.html))}]]></description>"
            "</item>"
        )
    head = (
        '<?xml version="1.0" encoding="utf-8"?>\n<rss version="2.0">\n<channel>\n'
        f"<title>{xml_escape(SITE['title'])}</title>\n"
        f"<link>{xml_escape(base + '/')}</link>\n"
        f"<description>{xml_escape(SITE['description'])}</description>\n"
        f"<language>{SITE['lang']}</language>\n"
        f"<lastBuildDate>{format_datetime(datetime.now(timezone.utc))}</lastBuildDate>\n"
    )
    return head + "\n".join(items) + "\n</channel>\n</rss>\n"


def sitemap_xml(posts: list[Post]) -> str:
    base = SITE["base_url"]
    entries = [f"<url><loc>{xml_escape(base + path)}</loc></url>" for path in ("/", "/posts/", "/resume/")]
    for post in posts:
        entries.append(f"<url><loc>{xml_escape(base + post.url)}</loc>"
                       f"<lastmod>{post.date.isoformat()}</lastmod></url>")
    return ('<?xml version="1.0" encoding="utf-8"?>\n'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
            + "\n".join(entries) + "\n</urlset>\n")


# --- Build ------------------------------------------------------------------

def render_site(include_drafts: bool) -> tuple[dict[str, str], int, list[str]]:
    """Render every output file in memory. Returns (rel path -> text, post count, TODO paths).

    Nothing is written here, so a bad post leaves the existing dist/ untouched.
    """
    posts = load_posts(include_drafts)
    for post in posts:
        post.html = render_markdown(post.body_md)
    published = [p for p in posts if not p.draft]
    resume = load_resume()

    files = {
        "index.html": home_page(posts, resume),
        "posts/index.html": posts_page(posts),
        "resume/index.html": resume_page(resume),
        "404.html": not_found_page(),
        "feed.xml": feed_xml(published),
        "sitemap.xml": sitemap_xml(posts),
    }
    for index, post in enumerate(posts):
        newer = posts[index - 1] if index > 0 else None
        older = posts[index + 1] if index + 1 < len(posts) else None
        files[post.url.strip("/") + "/index.html"] = post_page(post, newer, older)
    return files, len(posts), find_todos(resume)


def build(include_drafts: bool = False) -> None:
    """Build the whole site into DIST.

    Post bodies must start their own headings at ## : the post title is the page's h1.
    """
    started = time.perf_counter()
    files, post_count, todos = render_site(include_drafts)
    if todos:
        print(f"warning: content/resume.toml still has TODO in: {', '.join(todos)}", file=sys.stderr)

    if DIST.exists():
        shutil.rmtree(DIST)
    DIST.mkdir(parents=True)
    if STATIC.exists():
        shutil.copytree(STATIC, DIST / "static")
    (DIST / ".nojekyll").write_text("", encoding="utf-8")
    for rel, text in files.items():
        target = DIST / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")

    pages = sum(1 for rel in files if rel.endswith(".html"))
    elapsed_ms = round((time.perf_counter() - started) * 1000)
    print(f"built {post_count} posts, {pages} pages in {elapsed_ms} ms")


# --- Authoring: new and serve -----------------------------------------------

def new_post(title: str) -> Path:
    """Create a draft post file for today. Refuses to overwrite an existing file."""
    slug = slugify(title)
    if not slug:
        raise ValueError("title needs at least one letter or digit to make a filename")
    today = date.today().isoformat()
    target = CONTENT / "posts" / f"{today}-{slug}.md"
    if target.exists():
        raise FileExistsError(f"{target} already exists")
    single_line = " ".join(title.split())
    quote = '"' if "'" in single_line else "'"
    text = (f"---\ntitle: {quote}{single_line.replace(quote, '’')}{quote}\n"
            f"date: {today}\ndescription:\ndraft: true\n---\n\n")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    return target


WATCH_INTERVAL = 1.0


def _watched_files() -> list[Path]:
    files = [ROOT / "build.py", ROOT / "mdrender.py"]
    for folder in (CONTENT, TEMPLATES, STATIC):
        if folder.exists():
            files += [p for p in folder.rglob("*") if p.is_file()]
    return files


def _snapshot() -> dict[Path, float]:
    snap: dict[Path, float] = {}
    for path in _watched_files():
        try:
            snap[path] = path.stat().st_mtime
        except OSError:  # removed between listing and stat
            pass
    return snap


def _watch(stop: threading.Event, include_drafts: bool) -> None:
    seen = _snapshot()
    while not stop.wait(WATCH_INTERVAL):
        current = _snapshot()
        if current != seen:
            seen = current
            try:
                build(include_drafts)
            except Exception as exc:  # keep serving the last good output
                print(f"rebuild failed: {exc}", file=sys.stderr)


class SiteHandler(SimpleHTTPRequestHandler):
    def send_error(self, code, message=None, explain=None):
        not_found = DIST / "404.html"
        if code != HTTPStatus.NOT_FOUND or not not_found.is_file():
            return super().send_error(code, message, explain)
        body = not_found.read_bytes()
        self.send_response(HTTPStatus.NOT_FOUND)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)


def serve(port: int, include_drafts: bool) -> int:
    try:
        build(include_drafts)
    except Exception as exc:
        print(f"build failed: {exc}", file=sys.stderr)
        return 1
    handler = functools.partial(SiteHandler, directory=str(DIST))
    server = ThreadingHTTPServer(("127.0.0.1", port), handler)
    stop = threading.Event()
    threading.Thread(target=_watch, args=(stop, include_drafts), daemon=True).start()
    print(f"serving {DIST} at http://127.0.0.1:{port}/ (Ctrl-C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print()
    finally:
        stop.set()
        server.server_close()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="build.py", description=SITE["title"])
    subparsers = parser.add_subparsers(dest="command")
    build_cmd = subparsers.add_parser("build", help="build into dist/ (default)")
    build_cmd.add_argument("--drafts", action="store_true", help="include draft posts")
    serve_cmd = subparsers.add_parser("serve", help="build, serve and rebuild on change")
    serve_cmd.add_argument("--port", type=int, default=8000)
    serve_cmd.add_argument("--drafts", action="store_true", help="include draft posts")
    new_cmd = subparsers.add_parser("new", help="scaffold a draft post")
    new_cmd.add_argument("title", help="post title")
    args = parser.parse_args(argv)

    command = args.command or "build"
    if command == "build":
        try:
            build(getattr(args, "drafts", False))
        except Exception as exc:
            print(f"build failed: {exc}", file=sys.stderr)
            return 1
        return 0
    if command == "serve":
        return serve(args.port, args.drafts)
    if command == "new":
        try:
            path = new_post(args.title)
        except (ValueError, FileExistsError) as exc:
            print(f"new: {exc}", file=sys.stderr)
            return 1
        try:
            print(path.relative_to(ROOT))
        except ValueError:  # content lives outside the repo (tests)
            print(path)
        return 0
    parser.error(f"unknown command: {command}")
    return 2  # pragma: no cover


if __name__ == "__main__":
    sys.exit(main())
