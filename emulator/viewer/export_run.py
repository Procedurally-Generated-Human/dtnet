#!/usr/bin/env python3
"""
Turn one run folder into the single file the dtnet run viewer (viewer/index.html) opens.

One command does it all. If the run has no graph snapshots yet, it builds them
first with trim_snapshots.process_run (this step needs numpy, pandas, torch and
torch_geometric), into <data>/snapshots_trimmed/. Those snapshots only hold the
interfaces that sit on a client's path, so most links show one direction or
none. This script then adds what the viewer needs for the full picture and
writes ONE file to open:

  * every interface in clean/interfaces/*.csv, binned onto the snapshot timestamps with the
    same rules as trim_snapshots.py (nearest sample within 150 ms, send rate from
    the sent_bytes counter), so both directions of every link have data;
  * for the same interfaces, the queue backlog in packets (backlog_packets, a
    column the snapshots leave out) and the queue limit in
    packets as tc reported it (raw/interfaces/*.log): the viewer colours a link by how full
    its queue is, backlog / limit;
  * the link list from setup/interfaces.txt;
  * the TopoHub node coordinates, if the topohub package is importable;
  * each host's role from setup/topology.txt (which hosts are servers, which are clients),
    and each client's server;
  * the faults of the run, from clean/events.csv: kind, target, settings, and when
    each was really in place (see read_faults);
  * the ABR algorithm of each video client, from the manifest in
    setup/scenario_resolved.yaml.

The run folder must be in the layout of testbed/layout.py (older folders: testbed/migrate_run_folder.py).
The snapshot file says which way its paths run (path_direction): "data" for runs
that traced every route from the host that sends the data, "client_to_server"
for older runs. The viewer reads that field from the bundle.

Usage:
    python3 export_run.py RUN_DIR [--snapshots FILE] [--rebuild] [-o OUT]

RUN_DIR is network_data/<run>. The snapshot file defaults to
<RUN_DIR>/../../snapshots_trimmed/<run>_graph_snapshots.json, built when missing
(or always, with --rebuild), and the output to <run>_viewer.json next to it.
With existing snapshots, this script needs only the standard library.
"""
import argparse
import bisect
import csv
import glob
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "testbed"))
import layout                       # noqa: E402  the run folder layout, standard library only

MAX_INTF_STALENESS_MS = 150        # same as trim_snapshots.py


def num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def load_interface(path, features, aqm_encoding):
    """Return (sorted timestamps, one feature row per sample) for a clean/<intf>.csv."""
    with open(path, newline="") as f:
        rows = sorted(csv.DictReader(f), key=lambda r: num(r.get("timestamp_ms")))
    ts, recs, prev_bytes, prev_ts = [], [], None, None
    for r in rows:
        t = int(num(r.get("timestamp_ms")))
        sent = num(r.get("sent_bytes"))
        d_bytes = max(0.0, sent - prev_bytes) if prev_bytes is not None else 0.0
        d_s = max(1e-6, (t - prev_ts) / 1000.0) if prev_ts is not None else 0.1
        prev_bytes, prev_ts = sent, t
        values = {
            "rate_mbps": num(r.get("rate_mbps")),
            "actual_send_rate_mbps": d_bytes / d_s / 125000.0,
            # no aqm column -> pfifo; an empty cell (host interfaces) -> -1, as trim_snapshots.py does
            "aqm": float(aqm_encoding.get("pfifo" if r.get("aqm") is None else r["aqm"].strip(), -1)),
            "delay_ms": num(r.get("delay_ms")),
            "backlog_bytes": num(r.get("backlog_bytes")),
            "backlog_packets": num(r.get("backlog_packets")),
            "dropped_packets": num(r.get("dropped_packets")),
        }
        ts.append(t)
        recs.append([values.get(name, 0.0) for name in features])
    return ts, recs


def read_queue_limits(run_dir, names):
    """
    The packet limit of each interface's data queue, as tc printed it at the start
    of the run: the first "qdisc netem ... limit N" line of raw/<intf>.log that is
    not the OSPF class's own netem (parent 5:2, see helpers.protect_ospf). A full
    queue holds exactly this many packets (backlog_packets tops out at it).
    Returns {"default": the most common limit, "intf": {name: limit}} with only
    the interfaces that differ, or None when no log says. A delay fault can lower
    the limit for its window; that is in the fault's params (queue_limit).
    """
    found = {}
    for name in names:
        path = os.path.join(layout.run_paths(run_dir)["interfaces_raw"], name + ".log")
        try:
            with open(path, errors="replace") as f:
                head = f.read(8192)
        except OSError:
            continue
        for line in head.splitlines():
            if line.startswith("qdisc netem") and "parent 5:2" not in line:
                m = re.search(r"\blimit (\d+)", line)
                if m:
                    found[name] = int(m.group(1))
                break
    if not found:
        return None
    counts = {}
    for v in found.values():
        counts[v] = counts.get(v, 0) + 1
    default = max(counts, key=counts.get)
    return {"default": default, "intf": {n: v for n, v in found.items() if v != default}}


def nearest(ts, target):
    i = bisect.bisect_left(ts, target)
    best = None
    for c in (i - 1, i):
        if 0 <= c < len(ts) and (best is None or abs(ts[c] - target) < abs(ts[best] - target)):
            best = c
    return best if best is not None and abs(ts[best] - target) <= MAX_INTF_STALENESS_MS else None


def read_links(topo_file):
    links, on = [], False
    with open(topo_file) as f:
        for line in f:
            s = line.strip()
            if s.startswith("Links:"):
                on = True
            elif on and s.startswith("#"):
                on = False
            elif on and "<->" in s:
                a, b = (x.strip() for x in s.split("<->"))
                links.append([a, b])
    return links


def read_topo_key(run_dir):
    for key in ("interfaces", "topology"):
        try:
            with open(layout.run_paths(run_dir)[key]) as f:
                m = re.search(r"^(?:TopoHub key|Topology)\s*:\s*(\S+)", f.read(), re.M)
            if m:
                return m.group(1)
        except OSError:
            pass
    return None


def read_host_roles(run_dir):
    """NODE ROLES table of setup/topology.txt -> {"h_7_1": "video server on router 7 (serves 3 vod, 2 lll)", "h_0_2": "iperf client <- h_7_1 (10.0.3.1)", ...}
    (older runs: "h_7": "iperf server", "h_0": "iperf client -> 192.168.25.1")"""
    roles, on = {}, False
    try:
        with open(layout.run_paths(run_dir)["topology"]) as f:
            for line in f:
                if line.strip() == "NODE ROLES":
                    on = True
                elif on and line.strip().startswith("LINK CONFIGURATIONS"):
                    break
                elif on:
                    m = re.match(r"\s+(h_\S+)\s+(\S.*)$", line)
                    if m:
                        roles[m.group(1)] = m.group(2).strip()
    except OSError:
        pass
    return roles


def read_client_servers(roles, topo_file, run_dir=None):
    """{"h_0_2": "h_7_1", ...}: the server each client talks to. Current runs state it in setup/flows.csv. For older runs
    it comes from the roles: a role names the server as a host ("-> h_1", "<- h_11") or, for iperf, as an address,
    which the address table of setup/interfaces.txt turns into a host."""
    if run_dir:
        try:
            with open(layout.run_paths(run_dir)["flows"], newline="") as f:
                out = {r["client"]: r["server"] for r in csv.DictReader(f) if r.get("client") and r.get("server")}
            if out:
                return out
        except OSError:
            pass
    ip_host = {}
    with open(topo_file) as f:
        for line in f:
            m = re.match(r"\s*(\d+(?:\.\d+){3})\s*->\s*(h_\S+?)-eth\d+\s*$", line)
            if m:
                ip_host[m.group(1)] = m.group(2)
    out = {}
    for host, role in roles.items():
        if "client" not in role:
            continue
        m = re.search(r"(?:->|<-)\s*(h_\w+)", role)
        if m:
            out[host] = m.group(1)
            continue
        m = re.search(r"->\s*(\d+(?:\.\d+){3})", role)
        if m and m.group(1) in ip_host:
            out[host] = ip_host[m.group(1)]
    return out


def read_faults(run_dir):
    """The faults of the run, from clean/events.csv, in the order they were scheduled. None when the run has no events
    file (then the viewer cannot tell), [] for a run without faults. One entry per fault:

        kind, target      "delay", "34<->41" (a link) or "22" (a router)
        params            the fault's settings as written in the events file, e.g. {"extra_delay_ms": "169", ...}
        scheduled_ms      [start, end] as planned (run start + start, + duration)
        applied           whether the testbed logged that it put the fault in place
        start_ms, end_ms  when it was really in place and when it was taken back (the *_done events); the planned
                          times when it was never applied; end_ms is None when the run ended first
        intfs             the interfaces the testbed touched, when the events name them
        full_ms           delay with a ramp: when the full delay was reached
        down_ms           flap: each [down, up] period
        detail            what the testbed logged when it applied the fault (congestion: the offered load)
        note              "cancelled" or the error, for a fault that was not applied
    """
    files = [p for p in [layout.run_paths(run_dir)["events"]] if os.path.exists(p)]
    if not files:
        return None
    rows = []
    for path in files:
        with open(path, newline="") as f:
            for r in csv.DictReader(f):
                rows.append((int(num(r.get("ts_ms"))), r.get("event_type") or "", r.get("details") or ""))
    rows.sort(key=lambda r: r[0])
    run_start = next((ts for ts, typ, _ in rows if typ == "run_start"), None)
    seconds = lambda v: float(v.rstrip("s")) if v else None
    faults = []
    for ts, typ, det in rows:
        if not typ.endswith("_fault_scheduled"):
            continue
        parts = det.split(";")
        kv = dict(p.split("=", 1) for p in parts[1:] if "=" in p)
        start, dur = seconds(kv.pop("start", None)), seconds(kv.pop("duration", None))
        f = {"kind": typ[:-len("_fault_scheduled")], "target": parts[0], "params": kv, "applied": False}
        if start is not None and dur is not None:
            base = run_start if run_start is not None else ts
            f["scheduled_ms"] = [int(base + start * 1000), int(base + (start + dur) * 1000)]
        faults.append(f)

    used = set()                                   # rows already given to a fault

    def find(types, after, before, test):
        for n, (ts, typ, det) in enumerate(rows):
            if n not in used and typ in types and after <= ts <= before and test(det):
                used.add(n)
                return ts, det
        return None, ""

    names = lambda text: [x.split(":", 1)[1].split("=")[0] for x in text.split(";") if ":" in x]
    APPLY = {"link": "link_cut_done", "router": "router_cut_done", "loss": "loss_apply_done",
             "delay": "delay_apply_done", "congestion": "congestion_apply_done"}
    REVERT = {"loss": "loss_revert_done", "delay": "delay_revert_done", "congestion": "congestion_revert_done"}
    END = rows[-1][0] if rows else 0
    # plain faults first, flaps after: a flap is a series of link cuts, and must not take a link fault's own cut
    for f in sorted(faults, key=lambda f: f["kind"] == "flap"):
        kind, target = f["kind"], f["target"]
        w0, w1 = f.get("scheduled_ms", [0, END])
        mine = lambda det: det.split(";")[0] == target
        for ts, typ, det in rows:
            if typ == kind + "_fault_cancelled" and mine(det):
                f["note"] = "cancelled"
            elif typ in ("link_cut_error", "router_cut_error") and kind in ("link", "router") and mine(det) and w0 - 1500 <= ts <= w1 + 3000:
                f["note"] = det.split(";", 1)[1] if ";" in det else "error"
        if kind == "flap":
            downs = []
            while True:
                t0, det = find({"link_cut_done"}, w0 - 1500, w1 + 3000, mine)
                if t0 is None:
                    break
                cut = det.split("downed=", 1)[1] if "downed=" in det else ""
                t1, _ = find({"link_restore_done"}, t0, END, lambda d: d == "intfs=" + cut)
                downs.append([t0, t1])
                f["intfs"] = names(cut)
            if downs:
                done, _ = find({"flap_fault_done"}, downs[0][0], END, mine)
                f.update(applied=True, start_ms=downs[0][0], end_ms=done if done is not None else downs[-1][1], down_ms=downs)
        elif kind in APPLY:
            t0, det = find({APPLY[kind]}, w0 - 1500, w1 + 3000, mine)
            if t0 is not None:
                f.update(applied=True, start_ms=t0)
                if kind in ("link", "router"):
                    cut = det.split("downed=", 1)[1] if "downed=" in det else ""
                    f["intfs"] = names(cut)
                    f["end_ms"], _ = find({"link_restore_done"}, t0, END, lambda d: d == "intfs=" + cut)
                else:
                    f["end_ms"], _ = find({REVERT[kind]}, t0, END, mine)
                    if kind == "congestion":
                        f["detail"] = det.split(";", 1)[1] if ";" in det else ""
                    else:
                        f["intfs"] = names(det)
                    if kind == "delay":                         # a ramp: the delay starts to grow before it is fully applied
                        ramp, _ = find({"delay_ramp_start"}, w0 - 1500, t0, mine)
                        if ramp is not None:
                            f.update(start_ms=ramp, full_ms=t0)
        if not f["applied"] and "scheduled_ms" in f:
            f["start_ms"], f["end_ms"] = f["scheduled_ms"]
    return faults


def read_client_abr(run_dir):
    """The ABR algorithm goDASH ran on each video client: {"h_20_2": "conventional", ...}, from manifest.video in
    setup/scenario_resolved.yaml. {} when the run has no such file or no video clients. The manifest is written by the
    testbed with two spaces per level, which is all this reads (no YAML package needed)."""
    try:
        with open(layout.run_paths(run_dir)["scenario_resolved"]) as f:
            lines = f.read().splitlines()
    except OSError:
        return {}
    out, in_manifest, in_video, host = {}, False, False, None
    for line in lines:
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        indent = len(line) - len(line.lstrip(" "))
        if indent == 0:
            in_manifest, in_video = s == "manifest:", False
        elif in_manifest and indent == 2:
            in_video, host = s == "video:", None
        elif in_video and indent == 4 and s.endswith(":"):
            host = s[:-1].strip("'\"")
        elif in_video and indent == 6 and host and s.startswith("abr:"):
            out[host] = s[4:].strip().strip("'\"")
    return out


def node_positions(key):
    try:
        import topohub
    except ImportError:
        print("  [note] topohub is not installed here: the viewer will compute its own layout")
        return None
    try:
        return {str(n["id"]): n["pos"] for n in topohub.get(key)["nodes"] if "pos" in n}
    except Exception as exc:                                    # unknown key, old package, ...
        print(f"  [note] no coordinates for {key!r} ({exc}): the viewer will compute its own layout")
        return None


def build_snapshots(run_dir, out_dir):
    """Build the run's graph snapshots with trim_snapshots.py, into out_dir."""
    try:
        import trim_snapshots
    except ImportError as e:
        sys.exit(f"error: building the graph snapshots needs numpy, pandas, torch and torch_geometric ({e}).\n"
                 f"Run this with a Python that has them, or pass --snapshots FILE.")
    os.makedirs(out_dir, exist_ok=True)
    print(f"Building graph snapshots of {os.path.basename(run_dir)} ...")
    if not trim_snapshots.process_run(run_dir, out_dir):
        sys.exit(f"error: no graph snapshots could be built from {run_dir}")
    print("Adding the rest of the run for the viewer ...")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("run_dir", help="network_data/<run>")
    ap.add_argument("--snapshots", help="use this <run>_graph_snapshots.json instead of building it")
    ap.add_argument("--rebuild", action="store_true", help="build the snapshots again even if they exist")
    ap.add_argument("-o", "--out", help="output file (default: <run>_viewer.json next to the snapshots)")
    args = ap.parse_args()

    run_dir = os.path.abspath(args.run_dir)
    run = os.path.basename(run_dir)
    snap = args.snapshots or os.path.join(os.path.dirname(os.path.dirname(run_dir)),
                                          "snapshots_trimmed", f"{run}_graph_snapshots.json")
    if layout.is_old_layout(run_dir):
        sys.exit(f"error: {run_dir} is in the layout from before 2026-12-21: "
                 f"move it with testbed/migrate_run_folder.py first")
    clean_dir = layout.run_paths(run_dir)["interfaces_clean"]
    topo_file = layout.run_paths(run_dir)["interfaces"]
    if not args.snapshots and (args.rebuild or not os.path.exists(snap)):
        build_snapshots(run_dir, os.path.dirname(snap))
    for path, what in ((snap, "snapshot file"),
                       (clean_dir, "clean/interfaces/ folder"), (topo_file, "setup/interfaces.txt")):
        if not os.path.exists(path):
            sys.exit(f"error: missing {what}: {path}")
    out = args.out or os.path.join(os.path.dirname(snap), f"{run}_viewer.json")

    with open(snap) as f:
        d = json.load(f)
    stamps = [g["timestamp_ms"] for g in d["graphs"]]
    features = d["intf_features"]

    # the dataset's interface features, plus the backlog in packets where the logs have it
    paths = sorted(glob.glob(os.path.join(clean_dir, "*.csv")))
    if paths:
        with open(paths[0], newline="") as f:
            if "backlog_packets" in (next(csv.reader(f), None) or []) and "backlog_packets" not in features:
                features = features + ["backlog_packets"]

    names, values = [], []
    for path in paths:
        ts, recs = load_interface(path, features, d.get("aqm_encoding", {}))
        if not ts:
            continue
        picks = [nearest(ts, t) for t in stamps]
        names.append(os.path.basename(path)[:-4])
        # feature-major: values[interface][feature][snapshot]; null where no sample is close enough
        values.append([[None if p is None else round(recs[p][j], 4) for p in picks] for j in range(len(features))])

    d["intf_all"] = {"names": names, "features": features, "values": values}
    limits = read_queue_limits(run_dir, names)
    if limits:
        d["queue_limit_packets"] = limits
    d["topology_links"] = read_links(topo_file)
    key = read_topo_key(run_dir)
    d["topology_key"] = key
    pos = node_positions(key) if key else None
    if pos:
        d["node_pos"] = pos

    roles = read_host_roles(run_dir)
    if roles:
        d["host_roles"] = roles
        servers = read_client_servers(roles, topo_file, run_dir)
        if servers:
            d["client_server"] = servers
    faults = read_faults(run_dir)
    if faults is not None:
        d["faults"] = faults
    abr = read_client_abr(run_dir)
    if abr:
        d["client_abr"] = abr

    with open(out, "w") as f:
        json.dump(d, f, separators=(",", ":"))
    print(f"  {len(stamps)} snapshots, {len(names)} interfaces, {len(d['topology_links'])} links, "
          f"positions: {'yes' if pos else 'no'}, servers: {sum('server' in r for r in roles.values())}")
    print(f"  wrote {out}  ({os.path.getsize(out) / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
