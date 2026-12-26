#!/usr/bin/env python3
"""migrate_run_folder.py RUN_DIR... — move run folders written before 2026-12-21 into the current layout
(layout.py): setup/, clean/<kind>/, raw/<kind>/. Also writes the video CSVs those runs did not have.

Files are moved, not copied, and nothing is deleted except folders left empty. A folder already in the
current layout is left alone. Run folders belong to root, so run it through the container:

    ./run.sh --data DIR python3 -B migrate_run_folder.py /data/network_data/*/

Standard library only (Python 3.8).
"""
import os
import sys

import helpers
import layout


def migrate(run):
    run = run.rstrip("/")
    if not layout.is_old_layout(run):
        print(f"{run}: already in the current layout, or not a run folder")
        return False
    # the old raw/ and clean/ become raw/interfaces/ and clean/interfaces/: step them aside first
    aside = {}
    for name in ("raw", "clean"):
        src = os.path.join(run, name)
        if os.path.isdir(src):
            aside[name] = os.path.join(run, name + ".__old")
            os.rename(src, aside[name])
    moved = 0
    for old, new in layout.OLD_TO_NEW:
        src = aside.get(old, os.path.join(run, old))
        dst = os.path.join(run, new)
        if not os.path.exists(src):
            continue
        if os.path.exists(dst):
            raise RuntimeError(f"{run}: both {old} and {new} exist")
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        os.rename(src, dst)
        moved += 1
    events_dir = os.path.join(run, "events")
    if os.path.isdir(events_dir) and not os.listdir(events_dir):
        os.rmdir(events_dir)
    p = layout.make_dirs(run)
    helpers.convert_all_video_logs(video_dir=p["video_raw"], video_clean_dir=p["video_clean"])
    print(f"{run}: {moved} files and folders moved")
    return True


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    for r in sys.argv[1:]:
        migrate(r)
