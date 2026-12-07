"""Static site generator for "From the Nosebleeds".

Usage:
    python3 build.py              build into dist/ (same as "build")
    python3 build.py build        build into dist/
    python3 build.py serve        build, serve and rebuild on change (not implemented yet)
    python3 build.py new TITLE    scaffold a post (not implemented yet)

Standard library only (Python 3.12+).
"""
import argparse
import shutil
import sys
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
