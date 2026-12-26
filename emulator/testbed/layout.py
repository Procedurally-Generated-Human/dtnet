"""layout.py: where every file of a run folder goes. The one place that names them.

    <run>/
    ├── setup/                      what the run was
    │   ├── scenario_given.yaml       the scenario file as given
    │   ├── scenario_resolved.yaml    every random choice filled in, plus the record of the run (manifest)
    │   ├── topology.txt              routers, hosts, links and faults, for reading
    │   ├── interfaces.txt            interface names and addresses, which interface faces which
    │   ├── queue_disciplines.csv     the queue discipline of each router interface
    │   └── flows.csv                 one row per client: its server, and which end sends
    ├── clean/                      the data, as CSV
    │   ├── events.csv                run start and end, every step of every fault
    │   ├── interfaces/               one file per interface (tc)
    │   ├── transport/                one file per host, its TCP connections (ss)
    │   ├── paths/                    one file per client, the route of its data (traceroute)
    │   └── applications/
    │       ├── bulk/                 one file per bulk client (iperf)
    │       ├── video/                one file per video client (goDASH)
    │       └── gaming/               receiver and sender of each gaming session
    ├── raw/                        the tools' own output, kept to rebuild clean/
    │   ├── interfaces/  transport/  paths/
    │   ├── applications/bulk/  video/  gaming/
    │   ├── congestion/               the extra traffic of congestion faults
    │   └── pids/                     process ids of the loggers
    └── error.txt                   only when the run failed

Python 3.8, standard library only: imported inside the container, by
trim_snapshots.py outside it, and by viewer/export_run.py.
"""
import os

SETUP, CLEAN, RAW = "setup", "clean", "raw"

# key -> path relative to the run folder
FILES = {
    "scenario_given":    "setup/scenario_given.yaml",
    "scenario_resolved": "setup/scenario_resolved.yaml",
    "topology":          "setup/topology.txt",
    "interfaces":        "setup/interfaces.txt",
    "queue_disciplines": "setup/queue_disciplines.csv",
    "flows":             "setup/flows.csv",
    "events":            "clean/events.csv",
    "error":             "error.txt",
}
DIRS = {
    "setup":             "setup",
    "clean":             "clean",
    "raw":               "raw",
    "interfaces_clean":  "clean/interfaces",
    "transport_clean":   "clean/transport",
    "paths_clean":       "clean/paths",
    "bulk_clean":        "clean/applications/bulk",
    "video_clean":       "clean/applications/video",
    "gaming_clean":      "clean/applications/gaming",
    "interfaces_raw":    "raw/interfaces",
    "transport_raw":     "raw/transport",
    "paths_raw":         "raw/paths",
    "bulk_raw":          "raw/applications/bulk",
    "video_raw":         "raw/applications/video",
    "gaming_raw":        "raw/applications/gaming",
    "congestion_raw":    "raw/congestion",
    "pids":              "raw/pids",
}

# Where each old top-level name moved (migrate_run_folder.py). Old runs had no video CSV and no setup/.
OLD_TO_NEW = [
    ("scenario_input.yaml",    FILES["scenario_given"]),
    ("scenario_resolved.yaml", FILES["scenario_resolved"]),
    ("topo.txt",               FILES["topology"]),
    ("topology_links.txt",     FILES["interfaces"]),
    ("aqm_assignment.csv",     FILES["queue_disciplines"]),
    ("flows.csv",              FILES["flows"]),
    ("events/events.csv",      FILES["events"]),
    ("clean",                  DIRS["interfaces_clean"]),
    ("tcp_clean",              DIRS["transport_clean"]),
    ("paths_clean",            DIRS["paths_clean"]),
    ("traffic_clean",          DIRS["bulk_clean"]),
    ("gaming_clean",           DIRS["gaming_clean"]),
    ("raw",                    DIRS["interfaces_raw"]),
    ("tcp",                    DIRS["transport_raw"]),
    ("paths",                  DIRS["paths_raw"]),
    ("traffic",                DIRS["bulk_raw"]),
    ("video",                  DIRS["video_raw"]),
    ("gaming",                 DIRS["gaming_raw"]),
    ("congestion",             DIRS["congestion_raw"]),
    ("pids",                   DIRS["pids"]),
]

# The goDASH per-segment log, inside raw/applications/video/
GODASH_LOG = os.path.join("godash_logs", "{client}_{label}", "files", "logDownload.txt")
# Columns of the video CSV: goDASH's first 18, Arr_time renamed timestamp_ms. The ones after them are
# Protocol (missing in some rows) and five quality models dtnet switches off.
VIDEO_COLUMNS = 18


def run_paths(run_dir):
    """{key: absolute path} for every file and folder of a run folder."""
    p = {"run": run_dir}
    for k, rel in list(FILES.items()) + list(DIRS.items()):
        p[k] = os.path.join(run_dir, rel)
    return p


def make_dirs(run_dir):
    """Create every folder of the layout; return run_paths(run_dir)."""
    p = run_paths(run_dir)
    for k in DIRS:
        os.makedirs(p[k], exist_ok=True)
    return p


def is_old_layout(run_dir):
    """True for a run folder written before setup/ and clean/<kind>/ existed."""
    return (not os.path.isdir(os.path.join(run_dir, SETUP))
            and (os.path.exists(os.path.join(run_dir, "topology_links.txt"))
                 or os.path.isdir(os.path.join(run_dir, "tcp_clean"))))
