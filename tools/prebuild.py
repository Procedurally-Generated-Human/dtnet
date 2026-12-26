#!/usr/bin/env python3
"""
Everything the documentation site needs before `zensical build` or `zensical serve`.

    python3 tools/prebuild.py

1. docs/llms.txt and docs/llms-full.txt (see make_llms.py).
2. docs/viewer/app/: the run viewer and its recorded runs, copied from
   emulator/viewer/. The site serves that copy; the page to edit is
   emulator/viewer/index.html.

All of it is generated and ignored by git.
"""
import os
import re
import shutil
import sys
import tomllib

import make_llms

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VIEWER = os.path.join(ROOT, "emulator", "viewer")
APP = os.path.join(ROOT, "docs", "viewer", "app")


def copy_viewer():
    shutil.rmtree(APP, ignore_errors=True)
    os.makedirs(APP)
    shutil.copy2(os.path.join(VIEWER, "index.html"), APP)
    runs = os.path.join(VIEWER, "runs")
    if os.path.isdir(runs):
        shutil.copytree(runs, os.path.join(APP, "runs"))
    n = sum(len(f) for _, _, f in os.walk(APP))
    print(f"copied the run viewer to docs/viewer/app/ ({n} files)")
    with open(os.path.join(ROOT, "zensical.toml"), "rb") as f:
        site = tomllib.load(f)["project"]["site_url"]
    with open(os.path.join(VIEWER, "index.html"), encoding="utf-8") as f:
        link = re.search(r'id="docs" href="([^"]*)"', f.read())
    if not link or link.group(1) != site:
        sys.exit(f"the viewer's Docs link ({link.group(1) if link else 'missing'}) is not site_url ({site}): "
                 "change it in emulator/viewer/index.html")


if __name__ == "__main__":
    make_llms.main()
    copy_viewer()
