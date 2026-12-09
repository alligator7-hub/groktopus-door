#!/usr/bin/env python3
"""Smoke-check the static GROKTOPUS door.

Stdlib only. Does not use the network. Snapshot numbers are not frozen.

    python3 scripts/check_site.py
    python3 scripts/check_site.py --stage _site
"""

from __future__ import annotations

import argparse
import shutil
import sys
import tempfile
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlparse

REQUIRED = (
    "index.html",
    "404.html",
    "styles.css",
    "favicon.svg",
    "robots.txt",
    "sitemap.xml",
    "README.md",
    ".nojekyll",
)

# Present in the repo, absent from the published tree.
ALLOWED_DEV = {".github", "scripts", ".gitignore"}
IGNORED = {".git", "__pycache__", "_site", ".DS_Store", "Thumbs.db"}

VOID_TAGS = {
    "area",
    "base",
    "br",
    "col",
    "embed",
    "hr",
    "img",
    "input",
    "link",
    "meta",
    "param",
    "source",
    "track",
    "wbr",
}

SITEMAP_NS = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}

WORKFLOW_SNIPPETS = (
    "actions/checkout@v7",
    "actions/configure-pages@v6",
    "actions/upload-pages-artifact@v5",
    "actions/deploy-pages@v5",
    'include-hidden-files: "true"',
    "github.event_name != 'pull_request'",
    "python3 scripts/check_site.py",
    "pages: write",
    "id-token: write",
)


class PageParser(HTMLParser):
    def __init__(self, name: str) -> None:
        super().__init__(convert_charrefs=True)
        self.name = name
        self.errors: list[str] = []
        self.stack: list[str] = []
        self.ids: set[str] = set()
        self.fragments: list[str] = []
        self.local_files: list[str] = []
        self.styles: list[str] = []
        self.icons: list[str] = []
        self.canonicals: list[str] = []
        self.og_urls: list[str] = []
        self.root_hrefs: list[str] = []
        self.lang = ""
        self.h1 = 0
        self.has_main = False
        self.has_footer = False
        self.title = ""
        self._capture: str | None = None
        self._buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        ad = {key: value or "" for key, value in attrs}
        element_id = ad.get("id", "")
        if element_id:
            if element_id in self.ids:
                self.errors.append(f"{self.name}: duplicate id {element_id!r}")
            self.ids.add(element_id)
        if tag == "html":
            self.lang = ad.get("lang", "")
        elif tag == "title":
            self._capture = "title"
            self._buf = []
        elif tag == "h1":
            self.h1 += 1
        elif tag == "main":
            self.has_main = True
        elif tag == "footer":
            self.has_footer = True
        elif tag == "script":
            self.errors.append(f"{self.name}: script tag is not allowed")
        elif tag == "link":
            rels = set(ad.get("rel", "").lower().split())
            href = ad.get("href", "")
            if "stylesheet" in rels:
                self.styles.append(href)
            if "icon" in rels or "shortcut" in rels:
                self.icons.append(href)
            if "canonical" in rels:
                self.canonicals.append(href)
        elif tag == "meta" and ad.get("property", "").lower() == "og:url":
            self.og_urls.append(ad.get("content", ""))
        elif tag == "a":
            self._note_url(ad.get("href", ""))
        elif tag in {"img", "source"} and ad.get("src"):
            self._note_url(ad["src"])
        if tag not in VOID_TAGS:
            self.stack.append(tag)

    def handle_endtag(self, tag: str) -> None:
        if self._capture == "title" and tag == "title":
            self.title = "".join(self._buf).strip()
            self._capture = None
        if tag in VOID_TAGS:
            return
        if not self.stack or self.stack[-1] != tag:
            found = self.stack[-1] if self.stack else "nothing"
            self.errors.append(f"{self.name}: expected </{found}>, found </{tag}>")
            return
        self.stack.pop()

    def handle_data(self, data: str) -> None:
        if self._capture == "title":
            self._buf.append(data)

    def close(self) -> None:
        super().close()
        for tag in reversed(self.stack):
            self.errors.append(f"{self.name}: unclosed <{tag}>")

    def _note_url(self, url: str) -> None:
        raw = url.strip()
        lowered = raw.lower()
        if lowered.startswith("javascript:"):
            self.errors.append(f"{self.name}: javascript URL is not allowed")
            return
        if raw.startswith("#"):
            self.fragments.append(raw[1:])
            return
        if lowered.startswith(("https://", "http://", "mailto:", "data:")):
            return
        path = raw.split("#", 1)[0].split("?", 1)[0]
        if path.startswith("/"):
            self.root_hrefs.append(path)
            return
        if path:
            self.local_files.append(path)


def repo_root_from_script() -> Path:
    return Path(__file__).resolve().parents[1]


def check(root: Path) -> list[str]:
    root = root.resolve()
    errors: list[str] = []
    errors.extend(check_listing(root))
    for name in REQUIRED:
        path = root / name
        if not path.is_file():
            errors.append(f"missing {name}")
            continue
        if name != ".nojekyll" and path.stat().st_size == 0:
            errors.append(f"{name} is empty")
    if errors:
        return errors

    index = parse_html(root / "index.html", errors)
    missing = parse_html(root / "404.html", errors)
    errors.extend(check_css(root / "styles.css"))
    errors.extend(check_svg(root / "favicon.svg"))
    canonical = check_index(index, errors)
    check_not_found(missing, canonical, errors)
    if canonical:
        errors.extend(check_sitemap(root / "sitemap.xml", canonical))
        errors.extend(check_robots(root / "robots.txt", canonical))
        errors.extend(resolve_pages(root, index, canonical))
        errors.extend(resolve_pages(root, missing, canonical))
    errors.extend(check_workflow(root))
    return errors


def check_listing(root: Path) -> list[str]:
    errors: list[str] = []
    allowed = set(REQUIRED) | ALLOWED_DEV | IGNORED
    for entry in root.iterdir():
        if entry.name not in allowed:
            errors.append(f"unexpected file at site root: {entry.name}")
    return errors


def parse_html(path: Path, errors: list[str]) -> PageParser:
    parser = PageParser(path.name)
    text = path.read_text(encoding="utf-8")
    if "<script" in text.lower():
        parser.errors.append(f"{path.name}: script tag is not allowed")
    try:
        parser.feed(text)
        parser.close()
    except Exception as exc:  # HTMLParser raises on some broken tags
        parser.errors.append(f"{path.name}: {exc}")
    errors.extend(parser.errors)
    return parser


def check_index(page: PageParser, errors: list[str]) -> str:
    if page.lang == "":
        errors.append("index.html: html element needs a lang attribute")
    if page.h1 != 1:
        errors.append(f"index.html: expected one h1, found {page.h1}")
    if "GROKTOPUS" not in page.title:
        errors.append("index.html: title must name GROKTOPUS")
    if not page.has_main:
        errors.append("index.html: missing main")
    if not page.has_footer:
        errors.append("index.html: missing footer")
    if len(page.styles) != 1:
        errors.append(f"index.html: expected one stylesheet, found {len(page.styles)}")
    if len(page.icons) != 1:
        errors.append(f"index.html: expected one icon, found {len(page.icons)}")
    if len(page.canonicals) != 1:
        errors.append(f"index.html: expected one canonical URL, found {len(page.canonicals)}")
        return ""
    canonical = page.canonicals[0].strip()
    parsed = urlparse(canonical)
    if parsed.scheme != "https" or not parsed.netloc or not parsed.path.endswith("/"):
        errors.append(f"index.html: canonical must be an https directory URL, found {canonical}")
        return ""
    if page.og_urls and any(url.strip() != canonical for url in page.og_urls):
        errors.append("index.html: og:url must match the canonical URL")
    for fragment in page.fragments:
        if fragment not in page.ids:
            errors.append(f"index.html: missing target for #{fragment}")
    return canonical


def check_not_found(page: PageParser, canonical: str, errors: list[str]) -> None:
    if page.lang == "":
        errors.append("404.html: html element needs a lang attribute")
    if page.h1 != 1:
        errors.append(f"404.html: expected one h1, found {page.h1}")
    if "GROKTOPUS" not in page.title:
        errors.append("404.html: title must name GROKTOPUS")
    if not page.has_main:
        errors.append("404.html: missing main")
    if len(page.styles) != 1 or len(page.icons) != 1:
        errors.append("404.html: expected one stylesheet and one icon")
    prefix = urlparse(canonical).path if canonical else ""
    linked_home = False
    for href in page.root_hrefs:
        if prefix and (href == prefix or href == prefix.rstrip("/")):
            linked_home = True
            continue
        if prefix and href.startswith(prefix):
            continue
        errors.append(f"404.html: root link {href} is outside {prefix or '/'}")
    if canonical and not linked_home:
        errors.append(f"404.html: needs a link back to {prefix}")


def resolve_pages(root: Path, page: PageParser, canonical: str) -> list[str]:
    errors: list[str] = []
    prefix = urlparse(canonical).path
    urls = page.styles + page.icons + page.local_files + page.root_hrefs
    for url in urls:
        relative = site_relative(url, prefix)
        if relative is None:
            continue
        if relative.startswith("ERR:"):
            errors.append(f"{page.name}: {relative[4:]}")
            continue
        target = (root / relative).resolve()
        try:
            target.relative_to(root)
        except ValueError:
            errors.append(f"{page.name}: asset escapes the site root: {url}")
            continue
        if not target.is_file():
            errors.append(f"{page.name}: missing asset {url}")
    return errors


def site_relative(url: str, prefix: str) -> str | None:
    """Map a URL to a site-root relative file.

    None means the link is the site root itself. An ERR: prefix is a problem.
    """
    if url.startswith(("https://", "http://", "mailto:", "data:")):
        return f"ERR:asset must be a local file, found {url}"
    if url.startswith("/"):
        home = prefix.rstrip("/")
        if prefix and (url == prefix or url == home):
            return None
        if prefix and url.startswith(prefix):
            relative = url[len(prefix):]
            if relative == "" or relative.endswith("/"):
                return None
            return relative
        return f"ERR:root link {url} is outside {prefix or '/'}"
    if url.endswith("/"):
        return None
    return url


def check_css(path: Path) -> list[str]:
    text = strip_css_comments(path.read_text(encoding="utf-8"))
    if "/*" in text:
        return ["styles.css: unclosed comment"]
    if text.count("{") == 0 or text.count("{") != text.count("}"):
        return [f"styles.css: unbalanced braces ({text.count('{')} open, {text.count('}')} close)"]
    return []


def strip_css_comments(text: str) -> str:
    pieces: list[str] = []
    cursor = 0
    while True:
        start = text.find("/*", cursor)
        if start < 0:
            pieces.append(text[cursor:])
            return "".join(pieces)
        pieces.append(text[cursor:start])
        end = text.find("*/", start + 2)
        if end < 0:
            pieces.append(text[start:])
            return "".join(pieces)
        cursor = end + 2


def check_svg(path: Path) -> list[str]:
    try:
        tree = ET.parse(path)
    except ET.ParseError as exc:
        return [f"favicon.svg: {exc}"]
    root = tree.getroot()
    if not root.tag.endswith("svg"):
        return [f"favicon.svg: root element is {root.tag}"]
    return []


def check_sitemap(path: Path, canonical: str) -> list[str]:
    try:
        tree = ET.parse(path)
    except ET.ParseError as exc:
        return [f"sitemap.xml: {exc}"]
    locs = [((node.text or "").strip()) for node in tree.getroot().findall("sm:url/sm:loc", SITEMAP_NS)]
    if canonical not in locs:
        return [f"sitemap.xml: loc list does not include {canonical}"]
    return []


def check_robots(path: Path, canonical: str) -> list[str]:
    expected = canonical + "sitemap.xml"
    lines = [line.strip() for line in path.read_text(encoding="utf-8").splitlines()]
    if f"Sitemap: {expected}" not in lines:
        return [f"robots.txt: expected Sitemap line for {expected}"]
    return []


def check_workflow(root: Path) -> list[str]:
    path = root / ".github" / "workflows" / "pages.yml"
    if not path.is_file():
        return []
    text = path.read_text(encoding="utf-8")
    if "pull_request_target" in text:
        return ["pages.yml: pull_request_target is not used by this site"]
    return [f"pages.yml: missing {snippet}" for snippet in WORKFLOW_SNIPPETS if snippet not in text]


def stage(root: Path, dest: Path) -> None:
    root = root.resolve()
    dest = dest.resolve()
    if dest == root or dest in root.parents:
        raise SystemExit(f"refusing to replace {dest}")
    import shutil

    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    for name in REQUIRED:
        (dest / name).write_bytes((root / name).read_bytes())


def self_test() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        write_fixture(root)
        ok = check(root)
        if ok:
            raise SystemExit("self-test: valid fixture failed:\n" + "\n".join(ok))

        broken = (root / "index.html").read_text(encoding="utf-8").replace("</main>", "", 1)
        (root / "index.html").write_text(broken, encoding="utf-8")
        if not check(root):
            raise SystemExit("self-test: missed an unclosed tag")

        write_fixture(root)
        (root / "styles.css").unlink()
        if not check(root):
            raise SystemExit("self-test: missed a missing stylesheet")

        write_fixture(root)
        html = (root / "index.html").read_text(encoding="utf-8")
        html = html.replace("</main>", "<script>nope</script></main>", 1)
        (root / "index.html").write_text(html, encoding="utf-8")
        if not any("script" in error for error in check(root)):
            raise SystemExit("self-test: missed a script tag")

        write_fixture(root)
        (root / "notes.txt").write_text("hi\n", encoding="utf-8")
        if not any("unexpected" in error for error in check(root)):
            raise SystemExit("self-test: missed an unexpected file")

        write_fixture(root)
        (root / "sitemap.xml").write_text(
            (root / "sitemap.xml").read_text(encoding="utf-8").replace("example.com", "example.org"),
            encoding="utf-8",
        )
        if not any("sitemap.xml" in error for error in check(root)):
            raise SystemExit("self-test: missed a sitemap mismatch")


def write_fixture(root: Path) -> None:
    canonical = "https://example.com/groktopus-door/"
    prefix = "/groktopus-door/"
    (root / "index.html").write_text(
        f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <title>GROKTOPUS fixture</title>
  <link rel="canonical" href="{canonical}" />
  <meta property="og:url" content="{canonical}" />
  <link rel="icon" href="favicon.svg" type="image/svg+xml" />
  <link rel="stylesheet" href="styles.css" />
</head>
<body>
  <h1>GROKTOPUS</h1>
  <main id="reef"><p>Floor.</p></main>
  <footer><p><a href="#reef">Floor</a></p></footer>
</body>
</html>
""",
        encoding="utf-8",
    )
    (root / "404.html").write_text(
        f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <title>GROKTOPUS missing</title>
  <link rel="icon" href="{prefix}favicon.svg" />
  <link rel="stylesheet" href="{prefix}styles.css" />
</head>
<body>
  <h1>GROKTOPUS</h1>
  <main><p><a href="{prefix}">Back</a></p></main>
</body>
</html>
""",
        encoding="utf-8",
    )
    (root / "styles.css").write_text("body { color: #fff; }\n", encoding="utf-8")
    (root / "favicon.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1 1"></svg>\n',
        encoding="utf-8",
    )
    (root / "robots.txt").write_text(
        "User-agent: *\nAllow: /\nSitemap: https://example.com/groktopus-door/sitemap.xml\n",
        encoding="utf-8",
    )
    (root / "sitemap.xml").write_text(
        """<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <url><loc>https://example.com/groktopus-door/</loc></url>
</urlset>
""",
        encoding="utf-8",
    )
    (root / "README.md").write_text("fixture\n", encoding="utf-8")
    (root / ".nojekyll").write_bytes(b"")
    stray = root / "notes.txt"
    if stray.exists():
        stray.unlink()


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Smoke-check the static GROKTOPUS door.")
    parser.add_argument("root", nargs="?", help="Directory to check. Defaults to the repo root.")
    parser.add_argument("--stage", metavar="DIR", help="Copy the published files into DIR and check that copy.")
    args = parser.parse_args(argv)

    self_test()
    print("self-test ok")

    root = Path(args.root).resolve() if args.root else repo_root_from_script()
    errors = check(root)
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    print(f"{root} ok")

    if args.stage:
        dest = Path(args.stage)
        if not dest.is_absolute():
            dest = root / dest
        stage(root, dest)
        staged_errors = check(dest)
        if staged_errors:
            print("\n".join(staged_errors), file=sys.stderr)
            return 1
        print(f"{dest.resolve()} ok")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
