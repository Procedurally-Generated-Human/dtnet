# dtnet: notes for coding agents

dtnet is a network emulator. It builds a routed IP network inside one Docker
container (IPMininet, FRR with OSPF, Open vSwitch), runs real applications
over it (iperf, goDASH video over Caddy, GStreamer cloud gaming), injects
faults, and logs interfaces, TCP connections, paths and applications ten
times a second. One YAML scenario file describes a run.

The user documentation is in `docs/` (Markdown): `docs/scenario/` for the
scenario format, `docs/data/` for what a run writes and how to use it,
`docs/reference/` for the command line and every event.

## Layout

| path | what it is |
|---|---|
| `emulator/run.sh` | Launcher: pulls the image on first use (`PUBLISHED_IMAGE`; a machine that built `dtnet-ipm-all:v5` before the release uses that), starts the container with the right privileges and mounts. |
| `emulator/testbed/run_exps.py` | Entry point. Reads scenario files, runs batches, writes the manifest. |
| `emulator/testbed/scenario.py` | Scenario schema, defaults, validation, and every random draw. |
| `emulator/testbed/helpers.py` | Links and `tc`, fault scheduling, loggers, log-to-CSV converters, bulk and gaming traffic. |
| `emulator/testbed/video_helpers.py` | The video application (goDASH clients, Caddy server). |
| `emulator/testbed/gaming_server.py`, `gaming_client.py` | The gaming sender and receiver. |
| `emulator/testbed/ip_topohub.py` | Builds the IPMininet network from a TopoHub topology. |
| `emulator/testbed/trim_snapshots.py` | Optional post-processing: graph snapshots from run folders. |
| `emulator/testbed/layout.py` | The run folder layout (`setup/`, `clean/`, `raw/`): every path of a run folder is named here and nowhere else. |
| `emulator/testbed/migrate_run_folder.py` | Moves a run folder from the layout before 2026-12-21 into the current one. |
| `emulator/testbed/scenarios/` | Example scenario files. `default.yaml` lists every key. |
| `emulator/testbed/tests/` | Tests: plain asserts, no pytest in the image. |
| `emulator/viewer/` | The run viewer: `index.html` (the only copy; the docs site serves it from `docs/viewer/app/`, made by `tools/prebuild.py`), `export_run.py` that turns a run folder into the file it opens (building the run's snapshots first when missing), and `runs/` with the recorded runs of its menu. |
| `docs/`, `zensical.toml`, `tools/prebuild.py` | The documentation site. |

## Commands

All from `emulator/`. The emulator only runs inside the container.

```bash
./run.sh python3 run_exps.py FILE --check        # validate a scenario, print the plan, start nothing
./run.sh python3 -B tests/test_scenario.py       # scenario tests, a few seconds
./run.sh python3 -B tests/edge_cases.py          # malformed and boundary inputs
./run.sh --data DIR python3 run_exps.py scenarios/first_run.yaml   # a real 40 s run, about 80 s
```

Docs, from the repository root:

```bash
pip install zensical
python3 tools/prebuild.py && zensical serve      # preview at http://localhost:8000
```

## Rules that are easy to break

- **One container at a time.** It uses the host's network stack. Check
  `docker ps` before starting a run and never start a second one.
- **Python in the container is 3.8.** No `match`, no `tomllib`, no
  `str.removeprefix`.
- **A new scenario key goes in three places together:** `scenario.DEFAULTS`,
  `scenario.validate_static`, and `scenarios/default.yaml` (with a comment: the docs show that file as
  the list of every key). Then document it in `docs/scenario/`.
- **Validator bounds must match the runtime checks** in
  `helpers.schedule_*_fault`. A mismatch only shows after the whole network
  has started.
- **Name run folder paths through `layout.py`**, never as string literals:
  the emulator, `reconvert_logs.py`, `trim_snapshots.py` and `export_run.py`
  all read it.
- **Mininet's `node.cmd()` is not thread-safe.** Fault threads call
  `helpers.node_cmd` (it takes `FAULT_CMD_LOCK`).
- **Parsers of `tc` output must skip the OSPF class**: lines with
  `parent 5:2` and `class htb 5:2`. The data path is class `5:1` and its
  netem `10:`.
- **Validate with a real run before calling a change done.** `--check` and
  the tests do not start the network.
- **Test runs go to their own data folder** (`--data DIR`), never into a
  dataset.
- Run folders are written by root. With Docker from snap, only mount folders
  under `/home`, `/mnt` or `/media`. `run.sh` passes stdin through only on a
  terminal, so give scripts as files, not heredocs.

## Documentation rules

- Example scenario files are included into the pages from
  `emulator/testbed/scenarios/` by path, not copied. Change the file, not the
  page.
- Command output shown in the docs is real output. When behaviour changes,
  rerun the command and paste the new output.
- Each page starts with a one-line `description:` in its front matter;
  `tools/make_llms.py` turns those into `llms.txt`.
- The run viewer on the site is a build-time copy of `emulator/viewer/`. Edit
  the page there, never under `docs/viewer/app/`.
