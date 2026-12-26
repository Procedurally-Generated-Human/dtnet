---
description: "Visualise the first run in the browser with the run viewer, and find the link flap on the map and in the charts."
---

# Visualise the run

The run viewer plays your runs back in the browser. In it you can see the
network topology, a timeline of events and charts for any element you select,
and compare elements side by side to see how one affects another. The viewer
is part of the code, in `emulator/viewer/`, and also runs right here on this
website. This page visualises the run from [Your first run](first-run.md).

[:lucide-play: Watch this run now](../viewer/app/index.html#first-run){ .md-button .md-button--primary .dt-big }

This run is already included in the viewer, so the button opens it directly.
Steps 1 and 2 are for your own runs.

## 1. Make the viewer file

After [running your experiment](first-run.md), one command turns the run
folder into the file the viewer opens. From `dtnet/emulator`, outside the
container, run:

```bash
python3 viewer/export_run.py testbed/network_data/2026-12-13-04-11-53
```

Replace `2026-12-13-04-11-53` with the name of your run folder, which is the
date and time you ran it. For runs stored with `--data DIR`, give the run's
path under `DIR`.

The command needs `numpy`, `pandas`, `torch` and `torch_geometric`. It first
builds the run's [graph snapshots](../data/snapshots.md), then writes the
viewer file, `<run folder>_viewer.json`, to `snapshots_trimmed/`, next to
`network_data/`. When the snapshots already exist, it reuses them, and
`--rebuild` builds them again. Compressed with `gzip`, the file is about a
tenth of the size, and the viewer opens it as it is.

## 2. Open the run in the viewer

Open the [viewer on this site](../viewer/app/index.html), or
`emulator/viewer/index.html` from your copy of the code: it is the same page,
and it needs no server. Press **Open run file** and choose your run's
`_viewer.json` file from `testbed/snapshots_trimmed/`, or drop it on the page.
The file is read on your computer; nothing is uploaded.

## 3. Inspect the link flap

Open the **Faults** tab on the right and click **Link flap**.

[![The run viewer with the link flap selected: the link is marked down on the map, and the Metrics panel lists nine clients and charts both directions of the link](../assets/viewer-first-run-annotated.png)](../viewer/app/index.html#first-run)

- **The map** dims everything except the link between routers 3 and 13, and
  marks it `down`.
- **The Metrics panel** on the left lists the nine clients whose data crossed
  the link, each with the time its traceroute first showed another path. The
  chart below plots the throughput of both directions of the link, which
  falls to zero twice within the red band of the fault.
- **The timeline** at the bottom shows both faults as red bands. Press play,
  or drag along it.

The viewer's clock starts at the first snapshot, 5 s before `run_start` in
this run, so the flap scheduled for second 10 is at 15.0 s.

Also try:

- Click a client. The map shows the path of its data, and the panel charts
  its application and TCP metrics.
- Click a link's arrow, then Shift-click another to chart the two together.
  With the two links of router 3, one carries the traffic while the other is
  down.
- Press **Legend** for the icons, the colours and the widths.

[Viewer options](../viewer/options.md) describes the rest.
