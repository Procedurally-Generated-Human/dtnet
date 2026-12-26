#!/usr/bin/env python3
"""
Write docs/llms.txt and docs/llms-full.txt from the pages listed in zensical.toml.

    python3 tools/make_llms.py

llms.txt       an index for language models: every page with its address and
               its description (from the page's front matter), grouped like
               the site's navigation.
llms-full.txt  every page in one file, in navigation order, with the files a
               page includes (--8<-- "path") put in place.

Both are generated; run this before `zensical build`. Python 3.11 or newer
(tomllib), standard library only.
"""
import os
import re
import sys
import tomllib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOCS = os.path.join(ROOT, "docs")
INCLUDE = re.compile(r'^(\s*)--8<--\s+"([^"]+)"\s*$')


def pages(nav, section=None):
    """Flatten the nav into (section, title, path) in order."""
    for entry in nav:
        for title, target in entry.items():
            if isinstance(target, list):
                yield from pages(target, title)
            else:
                yield section, title, target


def read_page(path):
    """A page's Markdown, with included files put in place."""
    out = []
    with open(os.path.join(DOCS, path), encoding="utf-8") as f:
        for line in f.read().split("\n"):
            m = INCLUDE.match(line)
            if not m:
                out.append(line)
                continue
            with open(os.path.join(ROOT, m.group(2)), encoding="utf-8") as inc:
                body = inc.read()
            if m.group(2).endswith(".svg"):      # a diagram: its description, not its markup
                d = re.search(r"<desc[^>]*>(.*?)</desc>", body, re.S)
                out.append("Diagram: " + " ".join(d.group(1).split()) if d else "")
                continue
            out.extend(m.group(1) + l for l in body.rstrip("\n").split("\n"))
    return "\n".join(out)


def split_page(md):
    """(description from the front matter, the page without its front matter)."""
    m = re.match(r"---\n(.*?)\n---\n+", md, re.S)
    if not m:
        return "", md
    d = re.search(r"^description:\s*(.+)$", m.group(1), re.M)
    return (d.group(1).strip().strip('"') if d else ""), md[m.end():]


def url(base, path):
    stem = path[:-3]
    if stem == "index":
        return base
    if stem.endswith("/index"):
        stem = stem[:-6]
    return base + stem + "/"


def main():
    with open(os.path.join(ROOT, "zensical.toml"), "rb") as f:
        project = tomllib.load(f)["project"]
    base = project["site_url"].rstrip("/") + "/"
    index = [f"# {project['site_name']}", "", f"> {project['site_description']}", ""]
    full = [f"# {project['site_name']}: the documentation in one file", "",
            f"{project['site_description']}", "", f"Source: {base}", ""]
    current = object()
    for section, title, path in pages(project["nav"]):
        if section != current:
            current = section
            index += ["", f"## {section or 'Start here'}", ""]
        if not path.endswith(".md"):             # a link in the menu that is not a page, like the run viewer
            index.append(f"- [{title}]({base}{path}): a web application, not a page of text.")
            continue
        about, md = split_page(read_page(path))
        index.append(f"- [{title}]({url(base, path)})" + (f": {about}" if about else ""))
        full += ["", "---", "", f"<!-- page: {url(base, path)} (docs/{path}) -->", "", md.rstrip("\n"), ""]
    index += ["", "## Optional", "",
              f"- [The documentation in one file]({base}llms-full.txt): every page above, joined."]
    for name, lines in (("llms.txt", index), ("llms-full.txt", full)):
        with open(os.path.join(DOCS, name), "w", encoding="utf-8") as f:
            f.write("\n".join(lines).rstrip("\n") + "\n")
        print(f"wrote docs/{name} ({os.path.getsize(os.path.join(DOCS, name)):,} bytes)")


if __name__ == "__main__":
    sys.exit(main())
