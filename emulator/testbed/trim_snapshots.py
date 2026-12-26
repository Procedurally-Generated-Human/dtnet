"""
build_graph.py
==============
Builds temporal tripartite graph snapshots from experiment results.
Graph structure (100ms timesteps):
  APP nodes       — one per application client
  TRANSPORT nodes — one per client (TCP or UDP)
  INTERFACE nodes — router interfaces on the path
Edges:
  App ↔ Transport   (1-to-1, always)
  Transport ↔ Interface  (from traceroute path files)

Which interfaces a client is connected to:
  Runs with flows.csv (the traceroute runs on the host that sends the data):
    every egress queue its data crosses, sender to receiver: the server's own
    interface, one interface per router on the way, the last router's
    interface towards the client. Output is marked path_direction = "data".
  Older runs (traceroute from the client to its server): the client-to-server
    egress interfaces, as these runs were always processed. Marked
    path_direction = "client_to_server".
Feature sets:
  Interface    : rate_mbps, actual_send_rate_mbps, aqm, delay_ms, backlog_bytes, dropped_packets
  TCP transport: rtt_ms, cwnd, delivery_rate, cc
  UDP transport: packets, net_jitter_ms
  iperf app    : bandwidth_mbps
  video app    : Rep_Level, Buff_Level, Stall_Dur, Del_Rate, RTT
  gaming app   : e2e_avg_ms, bitrate_kbps, frames_decoded, decode_avg_ms

Trimming:
  Output is trimmed to a 1000-step (100s) window starting at the first bin
  where any interface node has non-zero data.  Everything before that bin
  and everything after bin (t_start + 1000) is discarded.
  Trimmed outputs are written to OUTPUT_DIR_TRIMMED instead of OUTPUT_DIR.
"""
import os
import glob
import json
import bisect
import numpy as np
import pandas as pd
import torch
from torch_geometric.data import Data

import layout
# ── CONFIG ────────────────────────────────────────────────────────────────────
# DTNET_DATA_DIR (optional) relocates the data folders outside the code tree.
# Default: next to this script (testbed/network_data, testbed/snapshots_trimmed).
_DATA_ROOT        = os.environ.get("DTNET_DATA_DIR", os.path.dirname(os.path.abspath(__file__)))
RUNS_DIR          = os.path.join(_DATA_ROOT, "network_data")
OUTPUT_DIR        = os.path.join(_DATA_ROOT, "snapshots")
OUTPUT_DIR_TRIMMED = os.path.join(_DATA_ROOT, "snapshots_trimmed")   # <-- trimmed outputs go here
BIN_MS = 100
TRIM_WINDOW_BINS  = 1000   # 1000 × 100ms = 100 s
MAX_PATH_STALENESS_MS   = 5000
MAX_TCP_STALENESS_MS    = 3000
MAX_INTF_STALENESS_MS   = 150
MAX_GAMING_STALENESS_MS = 600    # gaming logs are ~1s cadence; 600ms covers nearest neighbour
MAX_IPERF_STALENESS_MS  = 150
MAX_GODASH_STALENESS_MS = 6000
# ── Feature definitions ───────────────────────────────────────────────────────
INTF_NUMERIC_FEATURES  = ["rate_mbps", "actual_send_rate_mbps", "delay_ms", "backlog_bytes", "dropped_packets"]
INTF_FEATURES          = ["rate_mbps", "actual_send_rate_mbps", "aqm", "delay_ms", "backlog_bytes", "dropped_packets"]
AQM_ENCODING = {"pfifo": 0, "red": 1, "codel": 2, "fq_codel": 3, "bfifo": 4}
TCP_TRANSPORT_FEATURES    = ["rtt_ms", "cwnd", "delivery_rate", "cc"]
CC_ENCODING = {"cubic": 0, "bbr": 1, "reno": 2, "newreno": 3}
GAMING_TRANSPORT_FEATURES = ["packets", "net_jitter_ms"]
IPERF_APP_FEATURES  = ["bandwidth_mbps"]
VIDEO_APP_FEATURES  = ["Rep_Level", "Buff_Level", "Stall_Dur", "Del_Rate", "RTT"]
GAMING_APP_FEATURES = ["e2e_avg_ms", "bitrate_kbps", "frames_decoded", "decode_avg_ms"]
INTF_FEAT_DIM = len(INTF_FEATURES)
# ── HELPERS ───────────────────────────────────────────────────────────────────
def _make_entry(sorted_ts, records):
    return {"_ts": sorted_ts, "_rec": records}
def _nn_lookup(sorted_ts, records, bin_key, max_staleness_ms):
    if not records:
        return None
    target = bin_key * BIN_MS
    idx = bisect.bisect_left(sorted_ts, target)
    best_idx, best_diff = None, float("inf")
    for c in [idx - 1, idx]:
        if 0 <= c < len(sorted_ts):
            d = abs(sorted_ts[c] - target)
            if d < best_diff:
                best_diff, best_idx = d, c
    if best_idx is None or best_diff > max_staleness_ms:
        return None
    return records[best_idx]
def _resolve(entry, bin_key, max_staleness_ms, n_feats):
    val = _nn_lookup(entry["_ts"], entry["_rec"], bin_key, max_staleness_ms)
    return val if val is not None else np.zeros(n_feats, dtype=np.float32)
def _node_of(intf):
    """'12-eth3' -> '12', 'h_7-eth0' -> 'h_7'"""
    return intf.rsplit("-eth", 1)[0]
def egress_table(intf_counterpart):
    """{(node_a, node_b): the interface of node_a on its link to node_b}"""
    return {(_node_of(a), _node_of(b)): a for a, b in intf_counterpart.items()}
def trace_to_interfaces(hop_ips, trace_from, ip_to_intf, egress):
    """
    The egress interfaces along a traceroute that started on host `trace_from`,
    in travel order. A hop address only says WHICH NODE answered: a router
    answers from the interface on its own route back to the prober, which is
    not always the one the probe came in on. So the hops are read as a chain
    of nodes, and each step a -> b gives the interface of a on the link to b.
    A step between two nodes that share no link (an unanswered hop in
    between, or an address that is not in the topology) gives nothing.
    """
    nodes = [trace_from]
    for ip in hop_ips:
        intf = ip_to_intf.get(ip)
        nodes.append(_node_of(intf) if intf else None)
    out = []
    for a, b in zip(nodes, nodes[1:]):
        e = egress.get((a, b))
        if e is not None and e not in out:
            out.append(e)
    return out
def load_flows(base_dir):
    """flows.csv -> {client: row dict}; {} for runs from before that file existed."""
    try:
        df = pd.read_csv(layout.run_paths(base_dir)["flows"], dtype=str).fillna("")
    except Exception:
        return {}
    return {row["client"]: dict(row) for _, row in df.iterrows()}
def _strip_ipv6_mapped(ip):
    ip = ip.strip("[]")
    if ip.startswith("::ffff:"):
        ip = ip[7:]
    return ip
# ── TOPOLOGY PARSING ──────────────────────────────────────────────────────────
def parse_topology(topo_file):
    """
    Returns:
      ip_to_intf       : dict  IP str  -> interface name
      intf_counterpart : dict  intf    -> its link-partner interface
                         (built from the Links: section; both directions stored)
    """
    ip_to_intf       = {}
    intf_counterpart = {}
    in_mapping = False
    in_links   = False
    with open(topo_file) as f:
        for line in f:
            line = line.strip()
            if line.startswith("Links:"):
                in_links   = True
                in_mapping = False
                continue
            if line.startswith("# IP to Interface Mapping"):
                in_mapping = True
                in_links   = False
                continue
            if in_mapping and line.startswith("#"):
                in_mapping = False
                continue
            if in_links and line.startswith("#"):
                in_links = False
                continue
            if in_links and "<->" in line:
                parts = line.split("<->")
                if len(parts) == 2:
                    a, b = parts[0].strip(), parts[1].strip()
                    intf_counterpart[a] = b
                    intf_counterpart[b] = a
            if in_mapping and "->" in line:
                parts = line.split("->")
                if len(parts) == 2:
                    ip_to_intf[parts[0].strip()] = parts[1].strip()
    print(f"  [TOPO] {len(ip_to_intf)} IP->interface mappings, "
          f"{len(intf_counterpart)//2} link counterpart pairs")
    return ip_to_intf, intf_counterpart
# ── INTERFACE DATA ────────────────────────────────────────────────────────────
def load_interface_data(clean_dir, intf_nodes):
    """
    Features: rate_mbps, actual_send_rate_mbps, aqm (encoded int),
              delay_ms, backlog_bytes, dropped_packets
    actual_send_rate_mbps computed from sent_bytes diff.
    aqm encoded as integer via AQM_ENCODING (unknown -> -1).
    """
    data = {}
    for name in intf_nodes:
        path = os.path.join(clean_dir, f"{name}.csv")
        try:
            df = pd.read_csv(path)
        except Exception:
            data[name] = _make_entry([], [])
            continue
        df["timestamp_ms"] = pd.to_numeric(df["timestamp_ms"], errors="coerce").fillna(0)
        for c in ["rate_mbps", "sent_bytes", "delay_ms", "backlog_bytes", "dropped_packets"]:
            if c not in df.columns:
                df[c] = 0.0
            df[c] = pd.to_numeric(df[c], errors="coerce").fillna(0.0)
        if "aqm" not in df.columns:
            df["aqm"] = "pfifo"
        df = df.sort_values("timestamp_ms").reset_index(drop=True)
        bytes_diff  = df["sent_bytes"].diff().fillna(0).clip(lower=0)
        time_diff_s = (df["timestamp_ms"].diff().fillna(100) / 1000).clip(lower=1e-6)
        df["actual_send_rate_mbps"] = (bytes_diff / time_diff_s / 125_000).astype(np.float32)
        sorted_ts, records = [], []
        for _, row in df.iterrows():
            ts = int(row["timestamp_ms"])
            aqm_int = float(AQM_ENCODING.get(str(row["aqm"]).strip(), -1))
            feats = np.array([
                row["rate_mbps"],
                row["actual_send_rate_mbps"],
                aqm_int,
                row["delay_ms"],
                row["backlog_bytes"],
                row["dropped_packets"],
            ], dtype=np.float32)
            sorted_ts.append(ts)
            records.append(feats)
        data[name] = _make_entry(sorted_ts, records)
    n_with_data = sum(1 for v in data.values() if v["_ts"])
    print(f"  [INTF] Loaded {n_with_data}/{len(intf_nodes)} interface CSVs with data")
    return data
# ── TCP TRANSPORT DATA ────────────────────────────────────────────────────────
def load_tcp_transport_data(tcp_clean_dir, hosts, flows=None):
    """
    Features: rtt_ms, cwnd, delivery_rate, cc (encoded int).
    ESTAB rows only. Multiple connections per bin -> pick highest delivery_rate.

    The rows come from the client's own ss log, with one exception: a bulk
    (iperf) client whose data is sent by its server. The congestion window,
    delivery rate and algorithm that describe a transfer live at its sending
    end, so for those clients the rows are the server's connections to that
    client's address (the server's ss log, remote_ip = the client).
    """
    flows = flows or {}
    data = {}
    sender_logs = {}
    for host in hosts:
        fl = flows.get(host)
        peer_ip = None
        src_host = host
        if fl and fl.get("app") == "iperf" and fl.get("sender") and fl["sender"] != host:
            src_host, peer_ip = fl["sender"], fl.get("client_ip")
        path = os.path.join(tcp_clean_dir, f"{src_host}.csv")
        try:
            if src_host not in sender_logs:
                sender_logs[src_host] = pd.read_csv(path)
            df = sender_logs[src_host].copy()
        except Exception:
            data[host] = _make_entry([], [])
            continue
        df["timestamp_ms"] = pd.to_numeric(df["timestamp_ms"], errors="coerce").fillna(0)
        if "local_ip" in df.columns:
            df["local_ip"]  = df["local_ip"].astype(str).apply(_strip_ipv6_mapped)
        if "remote_ip" in df.columns:
            df["remote_ip"] = df["remote_ip"].astype(str).apply(_strip_ipv6_mapped)
        if peer_ip is not None:
            df = df[df["remote_ip"] == peer_ip].copy()
        if "state" in df.columns:
            df = df[df["state"] == "ESTAB"].copy()
        for c in ["rtt_ms", "cwnd", "delivery_rate"]:
            if c not in df.columns:
                df[c] = 0.0
            df[c] = pd.to_numeric(df[c], errors="coerce").fillna(0.0)
        if "cc" not in df.columns:
            df["cc"] = "cubic"
        df = df.sort_values("timestamp_ms").reset_index(drop=True)
        sorted_ts, records = [], []
        for ts_ms, group in df.groupby("timestamp_ms"):
            row = group.loc[group["delivery_rate"].idxmax()]
            cc_int = float(CC_ENCODING.get(str(row["cc"]).strip(), 0))
            feats = np.array([
                row["rtt_ms"],
                row["cwnd"],
                row["delivery_rate"],
                cc_int,
            ], dtype=np.float32)
            sorted_ts.append(int(ts_ms))
            records.append(feats)
        data[host] = _make_entry(sorted_ts, records)
    n_with_data = sum(1 for v in data.values() if v["_ts"])
    print(f"  [TCP ] Loaded {n_with_data}/{len(hosts)} TCP transport CSVs with ESTAB data")
    return data
# ── GAMING TRANSPORT DATA ─────────────────────────────────────────────────────
def load_gaming_transport_data(gaming_clean_dir, hosts):
    """
    Features: packets, net_jitter_ms.
    Gaming logs are recorded once per second (timestamp_ms values are unix
    seconds, not milliseconds).  Multiply by 1000 to convert to ms so that
    the nearest-neighbour bin lookup works correctly against the 100 ms grid.
    """
    data = {}
    for host in hosts:
        path = os.path.join(gaming_clean_dir, f"{host}_client.csv")
        try:
            df = pd.read_csv(path)
        except Exception:
            data[host] = _make_entry([], [])
            continue
        df["timestamp_ms"] = pd.to_numeric(df["timestamp_ms"], errors="coerce").fillna(0)
        for c in GAMING_TRANSPORT_FEATURES:
            if c not in df.columns:
                df[c] = 0.0
            df[c] = pd.to_numeric(df[c], errors="coerce").fillna(0.0)
        df = df.sort_values("timestamp_ms").reset_index(drop=True)
        sorted_ts = df["timestamp_ms"].tolist()
        records   = [np.array([row[c] for c in GAMING_TRANSPORT_FEATURES], dtype=np.float32)
                     for _, row in df.iterrows()]
        data[host] = _make_entry(sorted_ts, records)
    return data
# ── APP DATA ──────────────────────────────────────────────────────────────────
def load_iperf_app_data(traffic_clean_dir, hosts):
    data = {}
    for host in hosts:
        path = os.path.join(traffic_clean_dir, f"{host}_client.csv")
        try:
            df = pd.read_csv(path)
        except Exception:
            data[host] = _make_entry([], [])
            continue
        df["timestamp_ms"]   = pd.to_numeric(df["timestamp_ms"],   errors="coerce").fillna(0)
        df["bandwidth_mbps"] = pd.to_numeric(df.get("bandwidth_mbps", 0), errors="coerce").fillna(0.0)
        if "event" in df.columns:
            df = df[df["event"] == "data"].copy()
        df = df.sort_values("timestamp_ms").reset_index(drop=True)
        sorted_ts = df["timestamp_ms"].astype(int).tolist()
        records   = [np.array([row["bandwidth_mbps"]], dtype=np.float32) for _, row in df.iterrows()]
        data[host] = _make_entry(sorted_ts, records)
    return data
def load_godash_app_data(video_clean_dir, hosts):
    """
    clean/applications/video/<host>.csv, one row per segment (helpers.convert_video_log).
    timestamp_ms is goDASH's Arr_time, the wall-clock ms the segment arrived.
    """
    data = {}
    for host in hosts:
        path = os.path.join(video_clean_dir, f"{host}.csv")
        if not os.path.exists(path):
            print(f"  [WARN] No video log for {host} ({path})")
            data[host] = _make_entry([], [])
            continue
        try:
            df = pd.read_csv(path)
        except Exception as e:
            print(f"  [WARN] Could not read {path}: {e}")
            data[host] = _make_entry([], [])
            continue
        df["Arr_time"] = pd.to_numeric(df["timestamp_ms"], errors="coerce").fillna(0)
        for c in VIDEO_APP_FEATURES:
            if c not in df.columns:
                df[c] = 0.0
            df[c] = pd.to_numeric(df[c], errors="coerce").fillna(0.0)
        df = df.sort_values("Arr_time").reset_index(drop=True)
        sorted_ts = df["Arr_time"].astype(int).tolist()
        records   = [np.array([row[c] for c in VIDEO_APP_FEATURES], dtype=np.float32)
                     for _, row in df.iterrows()]
        data[host] = _make_entry(sorted_ts, records)
        print(f"    {host}: {len(sorted_ts)} goDASH segments")
    return data
def load_gaming_app_data(gaming_clean_dir, hosts):
    """
    Features: e2e_avg_ms, bitrate_kbps, frames_decoded, decode_avg_ms.
    Gaming logs are recorded once per second (timestamp_ms values are unix
    seconds, not milliseconds).  Multiply by 1000 to convert to ms so that
    the nearest-neighbour bin lookup works correctly against the 100 ms grid.
    """
    data = {}
    for host in hosts:
        path = os.path.join(gaming_clean_dir, f"{host}_client.csv")
        try:
            df = pd.read_csv(path)
        except Exception:
            data[host] = _make_entry([], [])
            continue
        df["timestamp_ms"] = pd.to_numeric(df["timestamp_ms"], errors="coerce").fillna(0)
        for c in GAMING_APP_FEATURES:
            if c not in df.columns:
                df[c] = 0.0
            df[c] = pd.to_numeric(df[c], errors="coerce").fillna(0.0)
        df = df.sort_values("timestamp_ms").reset_index(drop=True)
        sorted_ts = df["timestamp_ms"].tolist()
        records   = [np.array([row[c] for c in GAMING_APP_FEATURES], dtype=np.float32)
                     for _, row in df.iterrows()]
        data[host] = _make_entry(sorted_ts, records)
    return data
# ── PATH DATA ─────────────────────────────────────────────────────────────────
def load_path_data(paths_clean_dir, all_client_hosts, ip_to_intf, intf_counterpart=None):
    """
    Per client: a time series of interface lists from its <client>_path.csv.
    Path files that name where the trace started (column trace_from) are
    resolved here into the egress interfaces in travel order, and the entry
    is marked "resolved". Older files give the hop interfaces as they are;
    build_snapshots maps those to their link partners, as it always did.
    """
    egress = egress_table(intf_counterpart or {})
    path_data = {}
    for host in all_client_hosts:
        path_file = os.path.join(paths_clean_dir, f"{host}_path.csv")
        try:
            df = pd.read_csv(path_file)
        except Exception:
            path_data[host] = _make_entry([], [])
            continue
        df = df.sort_values("timestamp_ms").reset_index(drop=True)
        traced = "trace_from" in df.columns
        sorted_ts, records = [], []
        for _, row in df.iterrows():
            ts  = int(row["timestamp_ms"])
            ips = [ip.strip() for ip in str(row["path"]).split("->")]
            if traced:
                intfs = trace_to_interfaces(ips, str(row["trace_from"]), ip_to_intf, egress)
            else:
                intfs = []
                for ip in ips:
                    intf = ip_to_intf.get(ip)
                    if intf is not None and not intf.startswith("h_"):
                        intfs.append(intf)
            sorted_ts.append(ts)
            records.append(intfs)
        path_data[host] = _make_entry(sorted_ts, records)
        path_data[host]["resolved"] = traced
    for host, entry in path_data.items():
        if entry["_ts"]:
            print(f"  [PATH] {host} sample interfaces: {entry['_rec'][0]}"
                  f"{' (data direction, from the sender)' if entry.get('resolved') else ''}")
            break
    return path_data
def resolve_path(path_entry, bin_key):
    result = _nn_lookup(path_entry["_ts"], path_entry["_rec"],
                        bin_key, MAX_PATH_STALENESS_MS)
    return result if result is not None else []
# ── CLIENT DISCOVERY ──────────────────────────────────────────────────────────
def discover_clients(base_dir):
    lp = layout.run_paths(base_dir)
    traffic_clean_dir = lp["bulk_clean"]
    gaming_clean_dir  = lp["gaming_clean"]
    video_dir         = os.path.join(lp["video_raw"], "godash_logs")
    flows             = load_flows(base_dir)
    iperf_clients  = set()
    vod_clients    = set()
    lll_clients    = set()
    gaming_clients = set()
    for f in glob.glob(os.path.join(traffic_clean_dir, "h_*_client.csv")):
        host = os.path.basename(f).replace("_client.csv", "")
        iperf_clients.add(host)
    for f in glob.glob(os.path.join(gaming_clean_dir, "h_*_client.csv")):
        host = os.path.basename(f).replace("_client.csv", "")
        gaming_clients.add(host)
    for c, row in flows.items():                  # vod / lll from flows.csv; runs without raw/ have no goDASH folders
        if row.get("app") == "vod":
            vod_clients.add(c)
        elif row.get("app") == "lll":
            lll_clients.add(c)
    if os.path.isdir(video_dir):
        for d in os.listdir(video_dir):
            if d.endswith("_vod"):
                vod_clients.add(d[:-4])
            elif d.endswith("_lll"):
                lll_clients.add(d[:-4])
    priority = gaming_clients | vod_clients | lll_clients
    iperf_clients -= priority
    print(f"  [DISC] iperf={sorted(iperf_clients)} vod={sorted(vod_clients)} "
          f"lll={sorted(lll_clients)} gaming={sorted(gaming_clients)}")
    return {
        "iperf":  sorted(iperf_clients),
        "vod":    sorted(vod_clients),
        "lll":    sorted(lll_clients),
        "gaming": sorted(gaming_clients),
    }
def get_intf_nodes(clean_dir):
    files = glob.glob(os.path.join(clean_dir, "*.csv"))
    return sorted(os.path.basename(f).replace(".csv", "") for f in files)
# ── TRIM WINDOW ───────────────────────────────────────────────────────────────
def find_trim_window_from_snapshots(snapshots):
    """
    Scans the already-built snapshots (in timestamp order) and finds the first
    one where at least one active interface node has a non-zero x_intf vector.
    This is the true moment traffic starts flowing through interfaces.

    Returns (t_start_bin, t_end_bin) where bin = timestamp_ms // BIN_MS.
    Returns (None, None) if no such snapshot exists.
    """
    t_start_bin = None
    for snap in snapshots:
        if snap.x_intf.shape[0] > 0 and snap.x_intf.sum().item() != 0:
            t_start_bin = snap.timestamp_ms // BIN_MS
            break
    if t_start_bin is None:
        return None, None
    t_end_bin = t_start_bin + TRIM_WINDOW_BINS
    print(f"  [TRIM] Interface data first non-zero at bin {t_start_bin} "
          f"({t_start_bin * BIN_MS} ms)")
    print(f"  [TRIM] Window: bins {t_start_bin} → {t_end_bin} "
          f"({t_start_bin * BIN_MS} ms → {t_end_bin * BIN_MS} ms, "
          f"{TRIM_WINDOW_BINS * BIN_MS / 1000:.0f} s)")
    return t_start_bin, t_end_bin
# ── SNAPSHOT BUILDER ──────────────────────────────────────────────────────────
def build_snapshots(clients, intf_nodes,
                    intf_data,
                    tcp_transport_data, gaming_transport_data,
                    iperf_app_data, vod_app_data, lll_app_data, gaming_app_data,
                    path_data, intf_counterpart):
    intf_set    = set(intf_nodes)
    all_clients = (clients["iperf"] + clients["vod"] +
                   clients["lll"]   + clients["gaming"])
    client_subtype = {}
    for h in clients["iperf"]:  client_subtype[h] = 0
    for h in clients["vod"]:    client_subtype[h] = 1
    for h in clients["lll"]:    client_subtype[h] = 2
    for h in clients["gaming"]: client_subtype[h] = 3
    all_bins = set()
    for entry in intf_data.values():
        for ts in entry["_ts"]:
            all_bins.add(ts // BIN_MS)
    for entry in list(tcp_transport_data.values()) + list(gaming_transport_data.values()):
        for ts in entry["_ts"]:
            all_bins.add(ts // BIN_MS)
    for entry in list(iperf_app_data.values()) + list(gaming_app_data.values()):
        for ts in entry["_ts"]:
            all_bins.add(ts // BIN_MS)
    for entry in list(vod_app_data.values()) + list(lll_app_data.values()):
        for ts in entry["_ts"]:
            all_bins.add(ts // BIN_MS)
    print(f"  [SNAP] {len(all_bins)} total 100ms bins — building all first, then trimming")

    bins_to_process = sorted(all_bins)

    snapshots = []
    n_with_edges = n_without_edges = 0
    empty_entry = _make_entry([], [])
    for bin_key in bins_to_process:
        client_to_intfs = {}
        connected_intfs = set()
        for host in all_clients:
            entry = path_data.get(host, empty_entry)
            intfs = resolve_path(entry, bin_key)
            valid = []
            if entry.get("resolved"):          # already the egress interfaces along the data's route
                valid = [i for i in intfs if i in intf_set]
            else:                              # older runs: hop interfaces of a client-to-server trace
                for i in intfs:
                    cp = intf_counterpart.get(i)
                    if cp is not None and cp in intf_set:
                        valid.append(cp)
            client_to_intfs[host] = valid
            connected_intfs.update(valid)
        active_intfs = [n for n in intf_nodes if n in connected_intfs]
        n_clients  = len(all_clients)
        app_names  = [f"app_{h}"   for h in all_clients]
        tran_names = [f"trans_{h}" for h in all_clients]
        all_nodes  = app_names + tran_names + active_intfs
        local_idx  = {name: i for i, name in enumerate(all_nodes)}
        x_app   = []
        x_trans = []
        x_intf  = []
        for host in all_clients:
            st = client_subtype[host]
            if st == 0:
                feats = _resolve(iperf_app_data.get(host, empty_entry),
                                 bin_key, MAX_IPERF_STALENESS_MS, len(IPERF_APP_FEATURES))
            elif st in (1, 2):
                src = vod_app_data if st == 1 else lll_app_data
                feats = _resolve(src.get(host, empty_entry),
                                 bin_key, MAX_GODASH_STALENESS_MS, len(VIDEO_APP_FEATURES))
            else:
                feats = _resolve(gaming_app_data.get(host, empty_entry),
                                 bin_key, MAX_GAMING_STALENESS_MS, len(GAMING_APP_FEATURES))
            x_app.append(feats)
            if st in (0, 1, 2):
                feats = _resolve(tcp_transport_data.get(host, empty_entry),
                                 bin_key, MAX_TCP_STALENESS_MS, len(TCP_TRANSPORT_FEATURES))
            else:
                feats = _resolve(gaming_transport_data.get(host, empty_entry),
                                 bin_key, MAX_GAMING_STALENESS_MS, len(GAMING_TRANSPORT_FEATURES))
            x_trans.append(feats)
        for intf in active_intfs:
            feats = _resolve(intf_data.get(intf, empty_entry),
                             bin_key, MAX_INTF_STALENESS_MS, INTF_FEAT_DIM)
            x_intf.append(feats)
        x_app_t   = [torch.tensor(r, dtype=torch.float) for r in x_app]
        x_trans_t = [torch.tensor(r, dtype=torch.float) for r in x_trans]
        x_intf_t  = torch.tensor(
            np.stack(x_intf) if x_intf
            else np.zeros((0, INTF_FEAT_DIM), dtype=np.float32),
            dtype=torch.float
        )
        edge_src, edge_dst, edge_type = [], [], []
        for i, host in enumerate(all_clients):
            app_i   = local_idx[f"app_{host}"]
            trans_i = local_idx[f"trans_{host}"]
            edge_src  += [app_i,   trans_i]
            edge_dst  += [trans_i, app_i]
            edge_type += [0, 0]
            for intf in client_to_intfs[host]:
                if intf in local_idx:
                    intf_i = local_idx[intf]
                    edge_src  += [trans_i, intf_i]
                    edge_dst  += [intf_i,  trans_i]
                    edge_type += [1, 1]
        if any(et == 1 for et in edge_type):
            n_with_edges += 1
        else:
            n_without_edges += 1
        edge_index = torch.tensor([edge_src, edge_dst], dtype=torch.long) if edge_src \
                     else torch.zeros((2, 0), dtype=torch.long)
        edge_attr  = torch.tensor(edge_type, dtype=torch.long) if edge_type \
                     else torch.zeros(0, dtype=torch.long)
        node_type    = torch.tensor(
            [0] * n_clients + [1] * n_clients + [2] * len(active_intfs),
            dtype=torch.long)
        node_subtype = torch.tensor(
            [client_subtype[h] for h in all_clients] +
            [client_subtype[h] for h in all_clients] +
            [-1] * len(active_intfs),
            dtype=torch.long)
        data = Data(
            x_app=x_app_t,
            x_transport=x_trans_t,
            x_intf=x_intf_t,
            edge_index=edge_index,
            edge_attr=edge_attr,
            node_type=node_type,
            node_subtype=node_subtype,
            num_nodes=len(all_nodes),
            timestamp_ms=int(bin_key * BIN_MS),
            active_nodes=all_nodes,
            intf_nodes_active=active_intfs,
        )
        snapshots.append(data)
    print(f"  [SNAP] Built {len(snapshots)} snapshots (full, pre-trim)")
    print(f"         with transport-intf edges : {n_with_edges}")
    print(f"         without (pre-traffic bins): {n_without_edges}")

    # ── TRIM: now that snapshots are built, find the true start from x_intf ──
    t_start_bin, t_end_bin = find_trim_window_from_snapshots(snapshots)
    if t_start_bin is None:
        print("  [WARN] No non-zero interface data found — returning all snapshots untrimmed")
        return snapshots

    trimmed = [s for s in snapshots
               if t_start_bin <= s.timestamp_ms // BIN_MS <= t_end_bin]
    print(f"  [TRIM] Retained {len(trimmed)} / {len(snapshots)} snapshots "
          f"(dropped {len(snapshots) - len(trimmed)})")
    return trimmed
# ── STATS ─────────────────────────────────────────────────────────────────────
def print_stats(snapshots, clients):
    if not snapshots:
        return
    ts_list     = [g.timestamp_ms for g in snapshots]
    edge_counts = [g.edge_index.shape[1] for g in snapshots]
    node_counts = [g.num_nodes for g in snapshots]
    nonzero_trans = [sum(1 for t in g.x_transport if t.sum().item() != 0) for g in snapshots]
    nonzero_intf  = [(g.x_intf.sum(dim=1) != 0).sum().item() if g.x_intf.shape[0] > 0 else 0
                     for g in snapshots]
    n_all = len(clients["iperf"] + clients["vod"] + clients["lll"] + clients["gaming"])
    print(f"\n  {'='*56}")
    print(f"  SNAPSHOT STATS")
    print(f"  {'='*56}")
    print(f"  Total snapshots        : {len(snapshots)}")
    print(f"  Time range             : {ts_list[0]} → {ts_list[-1]} ms")
    print(f"  Duration               : {(ts_list[-1]-ts_list[0])/1000:.1f} s")
    print(f"  Clients                : {clients}")
    print(f"  Avg nodes/snapshot     : {np.mean(node_counts):.1f}")
    print(f"  Avg edges/snapshot     : {np.mean(edge_counts):.1f}")
    print(f"  Snapshots w/ t-i edges : {sum(1 for e in edge_counts if e > n_all * 2)}")
    print(f"  Avg non-zero transport : {np.mean(nonzero_trans):.1f} / {n_all}")
    print(f"  Avg non-zero intf      : {np.mean(nonzero_intf):.1f}")
    print(f"  {'='*56}\n")
# ── JSON EXPORT ───────────────────────────────────────────────────────────────
def export_json(snapshots, clients, intf_nodes, json_path, path_direction="client_to_server"):
    graphs_out = []
    for g in snapshots:
        graphs_out.append({
            "timestamp_ms":      g.timestamp_ms,
            "x_app":             [t.tolist() for t in g.x_app],
            "x_transport":       [t.tolist() for t in g.x_transport],
            "x_intf":            g.x_intf.tolist(),
            "edge_index":        g.edge_index.tolist() if g.edge_index.numel() > 0 else [[], []],
            "edge_attr":         g.edge_attr.tolist(),
            "node_type":         g.node_type.tolist(),
            "node_subtype":      g.node_subtype.tolist(),
            "active_nodes":      g.active_nodes,
            "intf_nodes_active": g.intf_nodes_active,
        })
    out = {
        "graphs":                    graphs_out,
        "intf_nodes_all":            intf_nodes,
        "clients":                   clients,
        "intf_features":             INTF_FEATURES,
        "tcp_transport_features":    TCP_TRANSPORT_FEATURES,
        "gaming_transport_features": GAMING_TRANSPORT_FEATURES,
        "iperf_app_features":        IPERF_APP_FEATURES,
        "video_app_features":        VIDEO_APP_FEATURES,
        "gaming_app_features":       GAMING_APP_FEATURES,
        "aqm_encoding":              AQM_ENCODING,
        "cc_encoding":               CC_ENCODING,
        "node_types":                {"0": "app", "1": "transport", "2": "interface"},
        "node_subtypes":             {"0": "iperf", "1": "vod", "2": "lll", "3": "gaming", "-1": "interface"},
        "edge_types":                {"0": "app-transport", "1": "transport-interface"},
        "bin_ms":                    BIN_MS,
        "path_direction":            path_direction,
    }
    with open(json_path, "w") as f:
        json.dump(out, f)
    print(f"  [INFO] JSON saved → {json_path}  ({os.path.getsize(json_path)/1e6:.1f} MB)")
# ── SINGLE RUN PROCESSOR ──────────────────────────────────────────────────────
def process_run(base_dir, output_dir):
    if layout.is_old_layout(base_dir):
        print(f"  [SKIP] {base_dir} is in the layout from before 2026-12-21: "
              f"move it with migrate_run_folder.py first")
        return False
    lp = layout.run_paths(base_dir)
    clean_dir         = lp["interfaces_clean"]
    tcp_clean_dir     = lp["transport_clean"]
    paths_clean_dir   = lp["paths_clean"]
    traffic_clean_dir = lp["bulk_clean"]
    gaming_clean_dir  = lp["gaming_clean"]
    video_dir         = lp["video_clean"]
    topo_file         = lp["interfaces"]
    required = [clean_dir, tcp_clean_dir, paths_clean_dir, topo_file]
    if not all(os.path.exists(p) for p in required):
        print(f"  [SKIP] Missing required dirs/files in {base_dir}")
        return False
    run_name  = os.path.basename(base_dir)
    pt_path   = os.path.join(output_dir, f"{run_name}_graph_snapshots.pt")
    json_path = os.path.join(output_dir, f"{run_name}_graph_snapshots.json")
    ip_to_intf, intf_counterpart = parse_topology(topo_file)
    clients     = discover_clients(base_dir)
    all_clients = clients["iperf"] + clients["vod"] + clients["lll"] + clients["gaming"]
    print(f"  [INFO] Clients: {clients}")
    if not all_clients:
        print("  [SKIP] No clients found.")
        return False
    intf_nodes = get_intf_nodes(clean_dir)
    print(f"  [INFO] Interface nodes: {len(intf_nodes)}")
    print("  [INFO] Loading interface data...")
    intf_data = load_interface_data(clean_dir, intf_nodes)
    print("  [INFO] Loading TCP transport data...")
    tcp_hosts = clients["iperf"] + clients["vod"] + clients["lll"]
    flows = load_flows(base_dir)
    tcp_transport_data = load_tcp_transport_data(tcp_clean_dir, tcp_hosts, flows)
    print("  [INFO] Loading gaming transport data...")
    gaming_transport_data = load_gaming_transport_data(gaming_clean_dir, clients["gaming"])
    print("  [INFO] Loading iperf app data...")
    iperf_app_data = load_iperf_app_data(traffic_clean_dir, clients["iperf"])
    print("  [INFO] Loading goDASH VoD data...")
    vod_app_data = load_godash_app_data(video_dir, clients["vod"])
    print("  [INFO] Loading goDASH LLL data...")
    lll_app_data = load_godash_app_data(video_dir, clients["lll"])
    print("  [INFO] Loading gaming app data...")
    gaming_app_data = load_gaming_app_data(gaming_clean_dir, clients["gaming"])
    print("  [INFO] Loading path data...")
    path_data = load_path_data(paths_clean_dir, all_clients, ip_to_intf, intf_counterpart)
    # "data": every client's path was traced from the host that sends its data
    with_path = [e for e in path_data.values() if e["_ts"]]
    path_direction = "data" if with_path and all(e.get("resolved") for e in with_path) else "client_to_server"
    print(f"  [INFO] Path direction: {path_direction}")
    print("  [INFO] Building snapshots (trimmed)...")
    snapshots = build_snapshots(
        clients, intf_nodes, intf_data,
        tcp_transport_data, gaming_transport_data,
        iperf_app_data, vod_app_data, lll_app_data, gaming_app_data,
        path_data, intf_counterpart,
    )
    if not snapshots:
        print("  [ERROR] No snapshots built.")
        return False
    print_stats(snapshots, clients)
    torch.save({
        "graphs":                    snapshots,
        "clients":                   clients,
        "intf_nodes":                intf_nodes,
        "intf_features":             INTF_FEATURES,
        "tcp_transport_features":    TCP_TRANSPORT_FEATURES,
        "gaming_transport_features": GAMING_TRANSPORT_FEATURES,
        "iperf_app_features":        IPERF_APP_FEATURES,
        "video_app_features":        VIDEO_APP_FEATURES,
        "gaming_app_features":       GAMING_APP_FEATURES,
        "aqm_encoding":              AQM_ENCODING,
        "cc_encoding":               CC_ENCODING,
        "bin_ms":                    BIN_MS,
        "path_direction":            path_direction,
    }, pt_path)
    print(f"  [INFO] .pt saved → {pt_path}")
    export_json(snapshots, clients, intf_nodes, json_path, path_direction)
    return True
# ── MAIN ─────────────────────────────────────────────────────────────────────
def main():
    os.makedirs(OUTPUT_DIR_TRIMMED, exist_ok=True)
    run_dirs = sorted(
        d for d in glob.glob(os.path.join(RUNS_DIR, "*"))
        if os.path.isdir(d)
    )
    if not run_dirs:
        print(f"[ERROR] No subfolders found in RUNS_DIR='{RUNS_DIR}'")
        return
    print(f"=== Build Trimmed Tripartite Graph Snapshots ===")
    print(f"    RUNS_DIR         : {RUNS_DIR}")
    print(f"    OUTPUT_DIR       : {OUTPUT_DIR_TRIMMED}")
    print(f"    Trim window      : {TRIM_WINDOW_BINS} bins × {BIN_MS} ms = "
          f"{TRIM_WINDOW_BINS * BIN_MS / 1000:.0f} s")
    print(f"    Runs found       : {len(run_dirs)}\n")
    results = {"ok": [], "skipped": [], "already_done": [], "failed": []}
    for run_dir in run_dirs:
        run_name = os.path.basename(run_dir)
        pt_path  = os.path.join(OUTPUT_DIR_TRIMMED, f"{run_name}_graph_snapshots.pt")
        if os.path.exists(pt_path):
            print(f"[──────] {run_name}  already processed (delete .pt to redo)\n")
            results["already_done"].append(run_name)
            continue
        print(f"[RUN ▶] {run_name}")
        print("─" * 60)
        try:
            ok = process_run(run_dir, OUTPUT_DIR_TRIMMED)
            if ok:
                results["ok"].append(run_name)
                print(f"[DONE ✓] {run_name}\n")
            else:
                results["skipped"].append(run_name)
                print(f"[SKIP ✗] {run_name}\n")
        except Exception as exc:
            results["failed"].append(run_name)
            import traceback
            print(f"[FAIL ✗] {run_name}  —  {exc}")
            traceback.print_exc()
            print()
    print("=" * 60)
    print(f"  Processed   : {len(results['ok'])}")
    print(f"  Already done: {len(results['already_done'])}")
    print(f"  Skipped     : {len(results['skipped'])}")
    print(f"  Failed      : {len(results['failed'])}")
    print("=" * 60)
if __name__ == "__main__":
    main()