"""
scenario.py — YAML scenario files for run_exps.py  (Python 3.8 compatible)

A scenario file describes one run end to end: topology, hosts (servers and
clients, any number per router), TCP CC, router AQM, application settings,
the list of faults and the logging rate.
Every value is either pinned or drawn:

    topology: gabriel/30/4            literal
    topology: [gabriel/30/4, gabriel/40/1]   choose one
    start_s: {range: [30, 50]}        uniform draw
    start_s: random                   draw from the built-in default range

run_exps.py --config FILE loads the file, validates it (see validate()),
resolves every draw from the run seed and writes the result as
<run>/setup/scenario_resolved.yaml, which is itself a valid scenario file that
reproduces the run.

Validation happens in two stages, both before Mininet starts:
  1. static  — types, allowed values, unknown keys, ranges
  2. topology — client counts add up, named routers/hosts/links exist, AQM
                keys exist, explicit faults do not overlap on a link
All errors are collected and reported together as a ScenarioError.
"""
import copy
import math
import datetime
import os
import random
import re
import socket
import sys

import yaml

# ─────────────────────────────────────────────
# Vocabulary
# ─────────────────────────────────────────────
FAULT_KINDS   = ("link", "router", "loss", "delay", "flap", "congestion")
LINK_KINDS    = ("link", "loss", "delay", "flap", "congestion")
CC_ALGORITHMS = ("cubic", "bbr", "reno")
AQM_ALGORITHMS = ("pfifo", "red", "codel")
ABR_ALGORITHMS = ("conventional", "elastic", "progressive", "logistic",
                  "arbiter", "bba", "lol")
VIDEO_CONTENT = ("tos", "bbb")
CLIENT_TYPES  = ("iperf", "vod", "lll", "gaming")
SERVER_TYPES  = ("iperf", "video", "gaming")
SERVER_TYPE_OF = {"iperf": "iperf", "vod": "video", "lll": "video", "gaming": "gaming"}   # client type -> server type
ANY_SERVER    = "any"           # type of a shared server (hosts.servers given as one count or list): serves every client type
PLACEMENTS    = ("edge", "uniform", "core")
ROLE_KEYS = {"iperf": "iperf_clients", "vod": "vod_clients", "lll": "lll_clients", "gaming": "gaming_clients"}

# Most hosts (servers + clients) one run may have. A sanity bound against a typo like 5000, not a measured
# limit: every host adds an ss logger and two interface loggers that run 10 times a second, so the logging
# falls behind well before the emulation itself gives up. 250 hosts on 50 routers start fine.
MAX_HOSTS = 500
MAX_HOST_NAME = 10      # "<host>-eth0" must fit in a Linux interface name (15 characters)

# parameters each fault kind accepts (beyond kind / target / start_s / duration_s)
FAULT_PARAMS = {
    "link":       (),
    "router":     ("include_hosts",),
    "loss":       ("loss_pct", "burst_len", "direction"),
    "delay":      ("extra_delay_ms", "jitter_ms", "ramp_s", "queue_limit", "direction"),
    "flap":       ("down_s", "up_s", "jitter", "seed"),
    "congestion": ("overload", "n_flows", "proto", "direction", "surge_hosts"),
}
INT_PARAMS = {"burst_len", "n_flows", "queue_limit", "seed", "extra_delay_ms", "jitter_ms"}

# A Gilbert-Elliott loss fault needs enough bursts for the realised loss to
# resemble loss_pct: with the default 1-5 % / 4-16 pkt bursts a 10 s window on a
# lightly loaded direction sees ~1 burst (realised 0 % or 20 %). Loss faults
# therefore run at least this long; shorter explicit values are rejected.
LOSS_MIN_DURATION_S = 30

# helpers.schedule_congestion_fault's iperf port. Bulk-transfer clients listen on
# applications.iperf.port (the server sends to them), so the two must differ.
CONGESTION_SURGE_PORT = 5201

# Bounds of links.capacity_mbps and links.delay_ms. 1000 Mbit/s is the most Mininet's link shaping takes.
LINK_CAPACITY_MBPS = (1, 1000)
LINK_DELAY_MS = (0, 500)

DEFAULT_TOPOLOGIES = [f"gabriel/{n}/{i}" for n in range(15, 55, 5) for i in range(10)]

# ─────────────────────────────────────────────
# Defaults — this is exactly what run_exps.py did before scenario files
# ─────────────────────────────────────────────
DEFAULTS = {
    "name": None,
    "seed": "clock",
    "runs": 1,
    "duration_s": 100,
    "topology": "random",
    # Capacity (Mbit/s) and one-way delay (ms) of every link, router to router and host to router, the same
    # in both directions. Each: a number for every link, a list to pick from per link, or {range: [low, high]}
    # for a uniform draw per link (whole numbers when both ends are whole). Delays have one decimal at most. hosts.server_link_mbps overrides
    # the capacity of server links.
    "links": {"capacity_mbps": {"range": [10, 20]}, "delay_ms": {"range": [1, 5]}},
    "hosts": {
        # Capacity of each server's own link, Mbit/s. Servers send all the data, so a server on an ordinary
        # 10-20 Mbit/s link is the bottleneck for every one of its clients, and the queue builds on the server
        # host itself, where there is no AQM. 100 puts the contention back into the network, on router
        # interfaces. "same": drawn like every other link.
        "server_link_mbps": 100,
        # Servers per type: an iperf server sends the bulk data, a video server serves the vod and lll clients,
        # a gaming server runs the gaming sessions. Each: a count (placed on different routers) or a list of
        # routers / host names. Written as one count or list instead (servers: 3), the servers are shared:
        # every server serves clients of every type.
        "servers": {"iperf": 1, "video": 1, "gaming": 1},
        # Where hosts given as a count go. edge: mostly on routers at the rim of the network, few on the
        # routers most paths cross (Topology.placement_weights). uniform: every router alike. core: the
        # opposite of edge. One word for all hosts, or one per role. servers_on_dead_ends: false keeps
        # servers off routers with a single link while another router is free (Topology.server_weights).
        "placement": {"servers": "edge", "clients": "edge", "servers_on_dead_ends": True},
        "clients": {
            # Clients go on routers picked at random (see placement), any number per router. total: how many
            # clients the weighted types share (after the types given as a count); "routers" = as many as the
            # topology has routers.
            "total":  "routers",
            "iperf":  {"weight": [8, 12]},
            "vod":    {"weight": [2, 3]},
            "lll":    {"weight": [2, 3]},
            "gaming": {"weight": [1, 2]},
        },
        # Which server each client uses: random (any server of the client's kind, picked per client), or a map.
        # Keys: a client (h_3_1), a client type (gaming) or default; values: a server, a list of servers to
        # pick from, or random.
        "server_of": "random",
    },
    "transport": {"cc": "random"},
    "routers": {
        "aqm": "random",
        "ospf_priority": True,                # OSPF hellos get their own HTB class (see helpers.protect_ospf)
        "queue_packets": 1000,                # packet limit of the data queue on every router interface
        "aqm_params": {
            "codel": {"limit": 1000, "target_ms": 5, "interval_ms": 100},
            "red":   {"limit": 1500000, "min": 450000, "max": 1350000,
                      "avpkt": 1500, "burst": 500, "bandwidth_mbit": 20},
        },
    },
    "applications": {
        "iperf":  {"on_s": [5, 15], "off_s": [1, 2], "start_jitter_s": 2, "port": 5001},
        "video": {
            "vod": {"abr": "conventional", "max_buffer_s": 60, "content": "tos", "stream_duration_s": 200},
            "lll": {"abr": "conventional", "max_buffer_s": 6,  "content": "bbb", "stream_duration_s": 200},
        },
        "gaming": {"base_port": 5100},
    },
    "faults": "random",
    "fault_defaults": {
        "start_s":    [30, 50],
        "duration_s": [10, 20],
        "direction_weights": [2, 1, 1],       # both : n1->n2 : n2->n1
        "loss":       {"loss_pct": [1.0, 5.0], "burst_len": [4, 16], "duration_s": [30, 50]},
        "delay":      {"extra_delay_ms": [50, 200], "jitter_frac": [0.0, 0.2], "ramp_s": [0, 0, 5]},
        "flap":       {"down_s": [1.0, 3.0], "up_s": [3.0, 8.0], "jitter": 0.3},
        "congestion": {"overload": [1.3, 2.0], "n_flows": [2, 6], "udp_prob": 0.75},
    },
    "logging": {"tc_interval_s": 0.1, "ss_interval_s": 0.1, "traceroute_interval_s": 2.0},
}
TOP_KEYS = tuple(DEFAULTS.keys()) + ("manifest",)   # manifest: written by us, ignored on load


class ScenarioError(Exception):
    """All validation problems of one file, formatted for a human."""
    def __init__(self, source, errors):
        self.source = source
        self.errors = errors
        super().__init__(self.format())

    def format(self):
        n = len(self.errors)
        out = [f"{self.source}: {n} error{'s' if n != 1 else ''}"]
        for where, got, msg in self.errors:
            head = f"  {where}" + (f" = {got!r}" if got is not _NOTHING else "")
            out.append(head)
            for line in msg.splitlines():
                out.append(f"      {line}")
        return "\n".join(out)


_NOTHING = object()


class _Errors:
    def __init__(self):
        self.items = []

    def add(self, where, got, msg):
        self.items.append((where, got, msg))

    def raise_if_any(self, source):
        if self.items:
            raise ScenarioError(source, self.items)


# ─────────────────────────────────────────────
# Loading + merging
# ─────────────────────────────────────────────
def _deep_merge(base, override):
    """Dict merge where override wins; non-dict values replace wholesale."""
    if not isinstance(base, dict) or not isinstance(override, dict):
        return copy.deepcopy(override)
    out = copy.deepcopy(base)
    for k, v in override.items():
        out[k] = _deep_merge(base[k], v) if k in base else copy.deepcopy(v)
    return out


def load(path):
    """Read a YAML file and merge it over DEFAULTS. Returns (cfg, raw_text)."""
    with open(path) as f:
        text = f.read()
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as e:
        raise ScenarioError(path, [("(file)", _NOTHING, f"not valid YAML: {e}")])
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise ScenarioError(path, [("(file)", _NOTHING,
                                    f"top level must be a mapping, got {type(data).__name__}")])
    return from_dict(data, source=path), text


def from_dict(data, source="<dict>"):
    """Merge a scenario dict over DEFAULTS (static validation is separate)."""
    errs = _Errors()
    for k in data:
        if k not in TOP_KEYS:
            errs.add(k, _NOTHING, f"unknown top-level key. Allowed: {', '.join(k for k in TOP_KEYS if k != 'manifest')}")
    errs.raise_if_any(source)
    data = {k: v for k, v in data.items() if k != "manifest"}
    cfg = _deep_merge(DEFAULTS, data)
    # a user-supplied faults list / string replaces the default wholesale
    if "faults" in data:
        cfg["faults"] = copy.deepcopy(data["faults"])
    # hosts.server_of and each hosts.servers / hosts.clients entry replace the default wholesale. Servers given
    # per type keep the default for the types left out; servers given as one count or list replace all of it.
    hosts = data.get("hosts") if isinstance(data.get("hosts"), dict) else {}
    if "server_of" in hosts:
        cfg["hosts"]["server_of"] = copy.deepcopy(hosts["server_of"])
    if "servers" in hosts:
        given = hosts["servers"]
        if isinstance(given, dict) and given and all(k in SERVER_TYPES for k in given):
            cfg["hosts"]["servers"] = copy.deepcopy(DEFAULTS["hosts"]["servers"])
            for t, v in given.items():
                cfg["hosts"]["servers"][t] = copy.deepcopy(v)
        else:
            cfg["hosts"]["servers"] = copy.deepcopy(given)
    given = hosts.get("clients", {})
    if isinstance(given, dict):
        for t, v in given.items():
            cfg["hosts"]["clients"][t] = copy.deepcopy(v)
    else:
        cfg["hosts"]["clients"] = copy.deepcopy(given)     # validate_static reports "expected a mapping"
    return cfg


# ─────────────────────────────────────────────
# Value grammar helpers
# ─────────────────────────────────────────────
def _is_range(v):
    return isinstance(v, dict) and set(v.keys()) == {"range"}


def _is_number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _type_name(v):
    return type(v).__name__


def _check_number(errs, where, v, lo=None, hi=None, integer=False, allow_random=True,
                  allow_list=True, allow_range=True, allow_none=False):
    """Validate a literal | [choices] | {range: [lo, hi]} | 'random' number field.
    Returns (min, max) bounds of the possible values, or None if invalid."""
    what = "an integer" if integer else "a number"
    def ok_scalar(x, w):
        if allow_none and x is None:
            return True
        if not _is_number(x) or (integer and not float(x).is_integer()):
            errs.add(w, x, f"expected {what}, got {_type_name(x)}")
            return False
        if lo is not None and x < lo:
            errs.add(w, x, f"must be >= {lo}")
            return False
        if hi is not None and x > hi:
            errs.add(w, x, f"must be <= {hi}")
            return False
        return True

    if v == "random":
        if allow_random:
            return None
        errs.add(where, v, "'random' is not allowed here; give a value")
        return None
    if _is_range(v):
        if not allow_range:
            errs.add(where, v, "a range is not allowed here; give a value")
            return None
        r = v["range"]
        if not (isinstance(r, list) and len(r) == 2 and all(_is_number(x) for x in r)):
            errs.add(where, v, "range must be [low, high] with two numbers")
            return None
        if r[0] > r[1]:
            errs.add(where, v, f"range low {r[0]} is greater than high {r[1]}")
            return None
        if ok_scalar(r[0], where) and ok_scalar(r[1], where):
            return (r[0], r[1])
        return None
    if isinstance(v, list):
        if not allow_list:
            errs.add(where, v, "a list of choices is not allowed here; give a single value")
            return None
        if not v:
            errs.add(where, v, "choice list is empty")
            return None
        if all(ok_scalar(x, f"{where}[{i}]") for i, x in enumerate(v)):
            nums = [x for x in v if x is not None]
            return (min(nums), max(nums)) if nums else None
        return None
    if ok_scalar(v, where):
        return (v, v) if v is not None else None
    return None


def _check_choice(errs, where, v, allowed, allow_random=True, allow_list=True):
    if v == "random" and allow_random:
        return
    if isinstance(v, list) and allow_list:
        if not v:
            errs.add(where, v, "choice list is empty")
        for i, x in enumerate(v):
            if x not in allowed:
                errs.add(f"{where}[{i}]", x, f"not allowed. Allowed: {', '.join(map(str, allowed))}")
        return
    if v not in allowed:
        hint = "" if not allow_random else " (or random)"
        errs.add(where, v, f"not allowed. Allowed: {', '.join(map(str, allowed))}{hint}")


def _is_host_map(v):
    """{h_3: x, default: y} form of a per-client video setting (not a {range: ..} draw)."""
    return isinstance(v, dict) and "range" not in v


def _check_host_map(errs, where, m, check_value):
    if not m:
        errs.add(where, m, "per-host map is empty; use {default: ..., h_3: ...}")
    for k, v in m.items():
        k = str(k)
        if k != "default" and host_router(k) is None:
            errs.add(f"{where}.{k}", _NOTHING, "keys must be host names like h_3_1, or default")
            continue
        check_value(f"{where}.{k}", v)


def _check_keys(errs, where, d, allowed):
    if not isinstance(d, dict):
        errs.add(where, d, f"expected a mapping, got {_type_name(d)}")
        return False
    for k in d:
        if k not in allowed:
            errs.add(f"{where}.{k}", _NOTHING, f"unknown key. Allowed: {', '.join(allowed)}")
    return True


def draw(rng, v, default=None, integer=False):
    """Resolve a literal | [choices] | {range} | 'random' value with rng."""
    if v == "random":
        if default is None:
            raise ValueError("'random' without a default range")
        v = default
    if _is_range(v):
        lo, hi = v["range"]
        return rng.randint(int(lo), int(hi)) if integer else round(rng.uniform(lo, hi), 2)
    if isinstance(v, list):
        if len(v) == 2 and default is not None and v is default and all(_is_number(x) for x in v):
            # default ranges are plain [lo, hi] lists
            lo, hi = v
            return rng.randint(int(lo), int(hi)) if integer else round(rng.uniform(lo, hi), 2)
        return rng.choice(v)
    return v


def _draw_default_range(rng, rng_list, integer=False):
    if isinstance(rng_list, list) and len(rng_list) == 2 and all(_is_number(x) for x in rng_list):
        lo, hi = rng_list
        return rng.randint(int(lo), int(hi)) if integer else round(rng.uniform(lo, hi), 2)
    if isinstance(rng_list, list):
        return rng.choice(rng_list)
    return rng_list


# ─────────────────────────────────────────────
# Hosts: names, spec normalisation, pinned placement
# ─────────────────────────────────────────────
# A host is named after where it sits: h_<router id>_<k> is the k-th host on that router (k from 1).
# Servers and clients share the numbering of a router.
_HOST_RE = re.compile(r"^h_([A-Za-z0-9]+)_([1-9]\d*)$")


def host_name(router, k):
    return f"h_{router}_{k}"


def host_router(name):
    """Router id of a host name ('h_12_3' -> '12'), or None if `name` is not a host name."""
    m = _HOST_RE.match(name) if isinstance(name, str) else None
    return m.group(1) if m else None


def _host_index(name):
    return int(_HOST_RE.match(name).group(2))


def _is_router_id(v):
    """A placement entry that names a router: 12 or "12" (letters and digits only, so that the host names
    built from it, h_<router>_<k>, can be read back)."""
    if isinstance(v, bool):
        return False
    if isinstance(v, int):
        return v >= 0
    return isinstance(v, str) and re.fullmatch(r"[A-Za-z0-9]+", v) is not None and not v.startswith("h_")


def _norm_role(v, is_client):
    """int -> count, {range} -> drawn count, list -> placements, dict as-is."""
    if isinstance(v, bool):
        return v
    if isinstance(v, int) or _is_range(v):
        return {"count": v}
    if isinstance(v, list):
        return {"hosts": v}
    return v


def typed_servers(cfg):
    """True when hosts.servers gives servers per type ({iperf: 1, video: 1, gaming: 1}), False when it is one
    count or list of shared servers."""
    hosts = cfg.get("hosts") if isinstance(cfg.get("hosts"), dict) else {}
    raw = hosts.get("servers")
    return isinstance(raw, dict) and any(k in SERVER_TYPES for k in raw)


def _hosts_spec(cfg):
    """
    ([(server type, where, spec)], {client type: spec}). Server groups come in
    the order iperf, video, gaming, or as the single group ("any",
    "hosts.servers", spec) when the servers are shared. Specs are normalised to
    {"count": n | {range}}, {"hosts": [placement, ...]} or (clients)
    {"weight": [lo, hi]}; a placement is a router id or a host name. Anything
    malformed (reported by validate_static) comes back as it is, or is left out.
    """
    hosts = cfg.get("hosts") if isinstance(cfg.get("hosts"), dict) else {}
    raw = hosts.get("servers")
    if typed_servers(cfg):
        servers = [(t, f"hosts.servers.{t}", _norm_role(raw[t], False)) for t in SERVER_TYPES if t in raw]
    else:
        servers = [(ANY_SERVER, "hosts.servers", _norm_role(raw, False))]
    cl = hosts.get("clients")
    clients = {t: _norm_role(cl[t], True) for t in CLIENT_TYPES if isinstance(cl, dict) and t in cl}
    return servers, clients


def placement_of(cfg, role):
    """hosts.placement for "servers" or "clients": edge, uniform or core."""
    hosts = cfg.get("hosts") if isinstance(cfg.get("hosts"), dict) else {}
    pl = hosts.get("placement", DEFAULTS["hosts"]["placement"])
    return pl.get(role, DEFAULTS["hosts"]["placement"][role]) if isinstance(pl, dict) else pl


def servers_on_dead_ends(cfg):
    """hosts.placement.servers_on_dead_ends: may a server placed by count land on a router with a single link?"""
    hosts = cfg.get("hosts") if isinstance(cfg.get("hosts"), dict) else {}
    pl = hosts.get("placement", DEFAULTS["hosts"]["placement"])
    default = DEFAULTS["hosts"]["placement"]["servers_on_dead_ends"]
    return pl.get("servers_on_dead_ends", default) if isinstance(pl, dict) else default


def _spec_ok(spec, is_client):
    """Spec has exactly one known key and a value of the right shape (static validation passed)."""
    if not isinstance(spec, dict) or len(spec) != 1:
        return False
    k, v = next(iter(spec.items()))
    if k == "count":
        return (isinstance(v, int) and not isinstance(v, bool) and v >= 0) or \
               (_is_range(v) and isinstance(v["range"], list) and len(v["range"]) == 2
                and all(isinstance(x, int) and not isinstance(x, bool) and x >= 0 for x in v["range"])
                and v["range"][0] <= v["range"][1])
    if k == "hosts":
        return isinstance(v, list) and bool(v) and all(host_router(x) is not None or _is_router_id(x) for x in v)
    if k == "weight":
        return is_client and isinstance(v, list) and len(v) == 2 and all(_is_number(x) for x in v) and 0 < v[0] <= v[1]
    return False


def _count_bounds(spec):
    """(fewest, most) hosts a count / hosts spec can give; None for a weighted or malformed one."""
    if not isinstance(spec, dict):
        return None
    if isinstance(spec.get("hosts"), list):
        return len(spec["hosts"]), len(spec["hosts"])
    c = spec.get("count")
    if isinstance(c, int) and not isinstance(c, bool):
        return c, c
    if _is_range(c) and isinstance(c["range"], list) and len(c["range"]) == 2 \
            and all(isinstance(x, int) and not isinstance(x, bool) for x in c["range"]):
        return c["range"][0], c["range"][1]
    return None


def _pinned_groups(cfg):
    """
    The pinned hosts group by group, in naming order: a list of
    {"label": "servers" | client type, "stype": server type or None,
     "where": the scenario key, "raw": the entries as written,
     "placed": [(host, router)]}. See pinned_placement.
    """
    servers, clients = _hosts_spec(cfg)
    groups = [{"label": "servers", "stype": stype, "where": where, "spec": spec} for stype, where, spec in servers] + \
             [{"label": t, "stype": None, "where": f"hosts.clients.{t}", "spec": clients.get(t)} for t in CLIENT_TYPES]
    used = {}                                              # router -> numbers taken
    for g in groups:
        spec = g.pop("spec")
        g["raw"] = list(spec["hosts"]) if isinstance(spec, dict) and isinstance(spec.get("hosts"), list) else []
        for e in g["raw"]:
            r = host_router(e)
            if r is not None:
                used.setdefault(r, set()).add(_host_index(e))
    for g in groups:
        g["placed"] = []
        for e in g["raw"]:
            r = host_router(e)
            if r is not None:
                g["placed"].append((e, r))
            elif _is_router_id(e):
                r = str(e)
                k = 1
                while k in used.setdefault(r, set()):
                    k += 1
                used[r].add(k)
                g["placed"].append((host_name(r, k), r))
    return groups


def pinned_placement(cfg):
    """
    Every host the scenario pins to a place, named: {"servers": [(host, router)],
    "iperf": [...], "vod": [...], "lll": [...], "gaming": [...]}, entries in the
    order they are written (servers given per type: iperf servers, then video,
    then gaming). A host given by name keeps it. One given as a router gets the
    lowest free number on that router, servers first, then the client types in
    the order iperf, vod, lll, gaming; that depends on nothing drawn at random,
    so these names can be used elsewhere in the file (cc, AQM, server_of).
    Hosts given as a count or a weight are placed at run time and are not in here.
    Malformed entries (reported by validate_static) are skipped.
    """
    out = {"servers": []}
    for g in _pinned_groups(cfg):
        out.setdefault(g["label"], []).extend(g["placed"])
    return out


def pinned_server_types(cfg):
    """{pinned server: its type}: iperf, video or gaming, or "any" for shared servers."""
    return {h: g["stype"] for g in _pinned_groups(cfg) if g["label"] == "servers" for h, _ in g["placed"]}


# ─────────────────────────────────────────────
# Stage 1 — static validation
# ─────────────────────────────────────────────
def _fault_list(cfg):
    """faults: random | none | [] | [entries] -> list of entries (dicts)."""
    f = cfg["faults"]
    if f is None or f == "none" or f == []:
        return []
    if f == "random":
        return [{"kind": "random"}]
    return f


_ROLE_FORMS = {
    False: "a count (3), a draw ({range: [2, 5]}) or a list of routers / host names ([12, 30] or [h_12_1])",
    True:  "a count (20), a draw ({range: [10, 30]}), a list of routers / host names ([3, 3, 7] or [h_3_1]) "
           "or a share of the total ({weight: [lo, hi]})",
}


def _validate_role(errs, where, raw, is_client):
    """One hosts.servers / hosts.clients.<type> value. Returns the normalised spec if it is well formed."""
    spec = _norm_role(raw, is_client)
    allowed = ("count", "hosts", "weight") if is_client else ("count", "hosts")
    if not isinstance(spec, dict) or len(spec) != 1 or next(iter(spec)) not in allowed:
        errs.add(where, raw, f"must be {_ROLE_FORMS[is_client]}")
        return None
    k, v = next(iter(spec.items()))
    if k == "count":
        before = len(errs.items)
        _check_number(errs, where, v, lo=0, hi=MAX_HOSTS, integer=True, allow_random=False, allow_list=False)
        if len(errs.items) > before:
            return None
        if not _spec_ok(spec, is_client):          # e.g. {range: [2.0, 5.0]}: whole numbers, but not written as such
            errs.add(where, raw, "a count must be written as whole numbers, like 3 or {range: [2, 5]}")
            return None
    elif k == "hosts":
        if not isinstance(v, list) or not v:
            errs.add(where, v, "must be a non-empty list of routers (12) or host names (h_12_1); use 0 for none")
            return None
        bad = [e for e in v if host_router(e) is None and not _is_router_id(e)]
        for e in bad:
            errs.add(where, e, "not a router id (12) or a host name (h_<router>_<k>, like h_12_1: "
                               "the k-th host on router 12)")
        if bad:
            return None
        long = [e for e in v if host_router(e) is not None and len(e) > MAX_HOST_NAME]
        for e in long:
            errs.add(where, e, f"host name longer than {MAX_HOST_NAME} characters: its interface {e}-eth0 would "
                               f"not fit in a Linux interface name (15 characters)")
        if long:
            return None
    elif k == "weight":
        if not (isinstance(v, list) and len(v) == 2 and all(_is_number(x) for x in v) and 0 < v[0] <= v[1]):
            errs.add(where, v, "weight must be [low, high] with 0 < low <= high")
            return None
    return spec


def _validate_hosts_static(errs, cfg):
    hosts = cfg["hosts"]
    raw_servers = hosts.get("servers")
    typed = typed_servers(cfg)
    sspecs = {}                                            # server type ("any" when shared) -> spec, if well formed
    if typed:
        if _check_keys(errs, "hosts.servers", raw_servers, SERVER_TYPES):
            for t in SERVER_TYPES:
                if t in raw_servers:
                    spec = _validate_role(errs, f"hosts.servers.{t}", raw_servers[t], False)
                    if spec is not None:
                        sspecs[t] = spec
    else:
        before = len(errs.items)
        spec = _validate_role(errs, "hosts.servers", raw_servers, False)
        if spec is not None:
            sspecs[ANY_SERVER] = spec
        elif len(errs.items) == before + 1 and errs.items[-1][2].startswith("must be a count"):
            errs.items[-1] = ("hosts.servers", raw_servers,
                              "must be servers per type ({iperf: 1, video: 1, gaming: 1}; each a count, a draw "
                              "like {range: [1, 3]} or a list of routers / host names), or shared servers that "
                              "serve every client type: one count (3), draw or list ([12, 30])")

    pl = hosts.get("placement", "edge")
    if isinstance(pl, dict):
        if _check_keys(errs, "hosts.placement", pl, ("servers", "clients", "servers_on_dead_ends")):
            for k, v in pl.items():
                if k == "servers_on_dead_ends":
                    if not isinstance(v, bool):
                        errs.add(f"hosts.placement.{k}", v, "must be true or false")
                elif not isinstance(v, str) or v not in PLACEMENTS:
                    errs.add(f"hosts.placement.{k}", v, f"must be one of: {', '.join(PLACEMENTS)}")
    elif not isinstance(pl, str) or pl not in PLACEMENTS:
        errs.add("hosts.placement", pl, f"must be one of: {', '.join(PLACEMENTS)}, or one per role like "
                                        f"{{servers: uniform, clients: edge}}")

    cl = hosts.get("clients", {})
    cspecs = {}
    if _check_keys(errs, "hosts.clients", cl, CLIENT_TYPES + ("total",)):
        for typ in CLIENT_TYPES:
            if typ in cl:
                spec = _validate_role(errs, f"hosts.clients.{typ}", cl[typ], True)
                if spec is not None:
                    cspecs[typ] = spec
        total = cl.get("total", "routers")
        if total != "routers":
            if isinstance(total, (str, list, dict)) or isinstance(total, bool):
                errs.add("hosts.clients.total", total, "must be a number of clients, or routers "
                                                        "(as many clients as the topology has routers)")
            else:
                _check_number(errs, "hosts.clients.total", total, lo=0, hi=MAX_HOSTS, integer=True,
                              allow_random=False, allow_list=False, allow_range=False)

    # clients need a server (of their kind)
    may_have_clients = [t for t, spec in cspecs.items() if "weight" in spec or (_count_bounds(spec) or (0, 0))[1] > 0]
    if typed:
        for st in SERVER_TYPES:
            need = [t for t in may_have_clients if SERVER_TYPE_OF[t] == st]
            sb = _count_bounds(sspecs[st]) if st in sspecs else ((0, 0) if isinstance(raw_servers, dict)
                                                                 and st not in raw_servers else None)
            if sb is not None and sb[0] == 0 and need:
                errs.add(f"hosts.servers.{st}", raw_servers.get(st, 0),
                         f"{' and '.join(need)} clients need at least one {st} server "
                         f"(set the client count{'s' if len(need) != 1 else ''} to 0 to turn "
                         f"{'them' if len(need) != 1 else 'it'} off)")
    else:
        sb = _count_bounds(sspecs.get(ANY_SERVER))
        if sb is not None and sb[0] == 0 and may_have_clients:
            errs.add("hosts.servers", raw_servers,
                     f"clients need at least one server ({', '.join(may_have_clients)} clients are configured)")

    # a host name may be used once
    seen = {}
    server_groups = [(f"hosts.servers.{t}" if typed else "hosts.servers", sspecs[t])
                     for t in ((ANY_SERVER,) + SERVER_TYPES) if t in sspecs]
    for where, spec in server_groups + [(f"hosts.clients.{t}", cspecs.get(t)) for t in CLIENT_TYPES]:
        if isinstance(spec, dict) and isinstance(spec.get("hosts"), list):
            for h in spec["hosts"]:
                if host_router(h) is None:
                    continue
                if h in seen:
                    errs.add(where, h, f"host name already used by {seen[h]}" if seen[h] != where
                             else "host name listed twice")
                seen[h] = where

    # server_of
    so = hosts.get("server_of", "random")
    if isinstance(so, dict):
        if not so:
            errs.add("hosts.server_of", so, "map is empty; use random, or {h_3_1: h_12_1, default: random}")
        for k, v in so.items():
            if k != "default" and k not in CLIENT_TYPES and host_router(k) is None:
                errs.add(f"hosts.server_of.{k}", _NOTHING,
                         f"keys must be client host names like h_3_1, a client type ({', '.join(CLIENT_TYPES)}) or default")
            if isinstance(v, list):
                if not v or any(host_router(x) is None for x in v):
                    errs.add(f"hosts.server_of.{k}", v, "a list must name servers to pick from, like [h_12_1, h_30_1]")
            elif v != "random" and host_router(v) is None:
                errs.add(f"hosts.server_of.{k}", v, "must be a server host name like h_12_1, a list of them, or random")
    elif so != "random":
        errs.add("hosts.server_of", so, "must be random, or a map like {h_3_1: h_12_1, gaming: [h_30_1], default: random}")


def validate_static(cfg, source="<scenario>"):
    errs = _Errors()
    if cfg["name"] is not None and not isinstance(cfg["name"], str):
        errs.add("name", cfg["name"], "must be a string")
    if cfg["seed"] != "clock":
        _check_number(errs, "seed", cfg["seed"], lo=0, integer=True,
                      allow_random=False, allow_list=False, allow_range=False)
    _check_number(errs, "runs", cfg["runs"], lo=1, integer=True,
                  allow_random=False, allow_list=False, allow_range=False)
    dur = _check_number(errs, "duration_s", cfg["duration_s"], lo=5,
                        allow_random=False, allow_list=False, allow_range=False)

    # topology
    t = cfg["topology"]
    if t == "random":
        pass
    elif isinstance(t, str):
        pass
    elif isinstance(t, list):
        if not t or not all(isinstance(x, str) for x in t):
            errs.add("topology", t, "must be a non-empty list of topology keys")
    else:
        errs.add("topology", t, "must be a topology key like gabriel/30/4, a list of keys, or random")

    # links
    if _check_keys(errs, "links", cfg["links"], ("capacity_mbps", "delay_ms")):
        lk = cfg["links"]
        for key, lo, hi in (("capacity_mbps", LINK_CAPACITY_MBPS[0], LINK_CAPACITY_MBPS[1]),
                            ("delay_ms", LINK_DELAY_MS[0], LINK_DELAY_MS[1])):
            if key not in lk:
                errs.add(f"links.{key}", _NOTHING, "missing")
            elif isinstance(lk[key], dict) and not _is_range(lk[key]):
                errs.add(f"links.{key}", lk[key], "must be a number, a list of numbers to pick from, "
                                                  "or {range: [low, high]}")
            else:
                _check_number(errs, f"links.{key}", lk[key], lo=lo, hi=hi, allow_random=False)
        # tc reports a delay to 0.1 ms and two steps of a run put back the delay they read from it
        d = lk.get("delay_ms")
        nums = d["range"] if _is_range(d) else d if isinstance(d, list) else [d]
        if isinstance(nums, list) and any(_is_number(x) and abs(x * 10 - round(x * 10)) > 1e-9 for x in nums):
            errs.add("links.delay_ms", d, "at most one decimal: delays are set in steps of 0.1 ms")

    # hosts
    if _check_keys(errs, "hosts", cfg["hosts"], ("servers", "placement", "clients", "server_link_mbps", "server_of")):
        sl = cfg["hosts"].get("server_link_mbps", "same")
        if sl != "same":
            if isinstance(sl, str) or isinstance(sl, (list, dict)):
                errs.add("hosts.server_link_mbps", sl, "must be a number of Mbit/s, or same (drawn like every other link)")
            else:
                _check_number(errs, "hosts.server_link_mbps", sl, lo=1, hi=1000,
                              allow_random=False, allow_list=False, allow_range=False)
        _validate_hosts_static(errs, cfg)

    # transport
    if _check_keys(errs, "transport", cfg["transport"], ("cc",)):
        cc = cfg["transport"]["cc"]
        if isinstance(cc, dict):
            for k, v in cc.items():
                if k != "default" and host_router(k) is None:
                    errs.add(f"transport.cc.{k}", _NOTHING, "keys must be host names like h_3_1, or default")
                _check_choice(errs, f"transport.cc.{k}", v, CC_ALGORITHMS)
        else:
            _check_choice(errs, "transport.cc", cc, CC_ALGORITHMS)

    # routers
    if _check_keys(errs, "routers", cfg["routers"], ("aqm", "aqm_params", "ospf_priority", "queue_packets")):
        if not isinstance(cfg["routers"]["ospf_priority"], bool):
            errs.add("routers.ospf_priority", cfg["routers"]["ospf_priority"], "must be true or false")
        _check_number(errs, "routers.queue_packets", cfg["routers"]["queue_packets"], lo=1, integer=True,
                      allow_random=False, allow_list=False, allow_range=False)
        aqm = cfg["routers"]["aqm"]
        if isinstance(aqm, dict):
            for k, v in aqm.items():
                if k != "default" and not re.fullmatch(r"[^:\s]+:[^:\s]+", str(k)):
                    errs.add(f"routers.aqm.{k}", _NOTHING,
                             "keys must be router:neighbor like 3:7 or 3:h_3_1, or default")
                _check_choice(errs, f"routers.aqm.{k}", v, AQM_ALGORITHMS)
        else:
            _check_choice(errs, "routers.aqm", aqm, AQM_ALGORITHMS)
        ap = cfg["routers"]["aqm_params"]
        if _check_keys(errs, "routers.aqm_params", ap, ("codel", "red")):
            for alg, keys in (("codel", ("limit", "target_ms", "interval_ms")),
                              ("red", ("limit", "min", "max", "avpkt", "burst", "bandwidth_mbit"))):
                if alg in ap and _check_keys(errs, f"routers.aqm_params.{alg}", ap[alg], keys):
                    for k, v in ap[alg].items():
                        _check_number(errs, f"routers.aqm_params.{alg}.{k}", v, lo=0,
                                      allow_random=False, allow_list=False, allow_range=False)

    # applications
    app = cfg["applications"]
    if _check_keys(errs, "applications", app, ("iperf", "video", "gaming")):
        ip = app["iperf"]
        if _check_keys(errs, "applications.iperf", ip, ("on_s", "off_s", "start_jitter_s", "port")):
            for k in ("on_s", "off_s"):
                v = ip[k]
                if not (isinstance(v, list) and len(v) == 2 and all(_is_number(x) for x in v) and 0 < v[0] <= v[1]):
                    errs.add(f"applications.iperf.{k}", v, "must be [min, max] seconds with 0 < min <= max")
            _check_number(errs, "applications.iperf.start_jitter_s", ip["start_jitter_s"], lo=0,
                          allow_random=False, allow_list=False, allow_range=False)
            _check_number(errs, "applications.iperf.port", ip["port"], lo=1, hi=65535, integer=True,
                          allow_random=False, allow_list=False, allow_range=False)
            fl = _fault_list(cfg)
            kinds = set()                                   # every kind a fault entry may turn into
            for e in (fl if isinstance(fl, list) else []):
                k = e.get("kind") if isinstance(e, dict) else None
                kinds.update(str(x) for x in (k if isinstance(k, list) else [k]))
            if ip["port"] == CONGESTION_SURGE_PORT and kinds & {"congestion", "random"}:
                errs.add("applications.iperf.port", ip["port"],
                         f"port {CONGESTION_SURGE_PORT} belongs to the congestion fault's surge traffic, which listens "
                         "on client hosts, where the bulk-transfer receivers listen too; pick another port "
                         "or a scenario without congestion faults")
        vid = app["video"]
        if _check_keys(errs, "applications.video", vid, ("vod", "lll")):
            for typ in ("vod", "lll"):
                d = vid[typ]
                if _check_keys(errs, f"applications.video.{typ}", d,
                               ("abr", "max_buffer_s", "content", "stream_duration_s")):
                    if _is_host_map(d["abr"]):
                        _check_host_map(errs, f"applications.video.{typ}.abr", d["abr"],
                                        lambda w, v: _check_choice(errs, w, v, ABR_ALGORITHMS,
                                                                   allow_random=False, allow_list=False))
                    else:
                        _check_choice(errs, f"applications.video.{typ}.abr", d["abr"], ABR_ALGORITHMS)
                    if _is_host_map(d["max_buffer_s"]):
                        _check_host_map(errs, f"applications.video.{typ}.max_buffer_s", d["max_buffer_s"],
                                        lambda w, v: _check_number(errs, w, v, lo=1, integer=True, allow_random=False,
                                                                   allow_list=False, allow_range=False))
                    else:
                        _check_number(errs, f"applications.video.{typ}.max_buffer_s", d["max_buffer_s"], lo=1, integer=True)
                    _check_choice(errs, f"applications.video.{typ}.content", d["content"], VIDEO_CONTENT, allow_random=False)
                    _check_number(errs, f"applications.video.{typ}.stream_duration_s", d["stream_duration_s"],
                                  lo=1, integer=True, allow_random=False, allow_list=False, allow_range=False)
        gm = app["gaming"]
        if _check_keys(errs, "applications.gaming", gm, ("base_port",)):
            _check_number(errs, "applications.gaming.base_port", gm["base_port"], lo=1024, hi=60000, integer=True,
                          allow_random=False, allow_list=False, allow_range=False)

    # fault defaults
    fd = cfg["fault_defaults"]
    if _check_keys(errs, "fault_defaults", fd, ("start_s", "duration_s", "direction_weights",
                                                "loss", "delay", "flap", "congestion")):
        for k in ("start_s", "duration_s"):
            _check_number(errs, f"fault_defaults.{k}", {"range": fd[k]} if isinstance(fd[k], list) else fd[k], lo=0)
        dw = fd["direction_weights"]
        if not (isinstance(dw, list) and len(dw) == 3 and all(_is_number(x) and x >= 0 for x in dw) and sum(dw) > 0):
            errs.add("fault_defaults.direction_weights", dw, "must be three non-negative weights [both, n1->n2, n2->n1]")
        fd_ranges = {   # key -> (lo, hi, integer)
            "loss": {"loss_pct": (0.001, 99.0, False), "burst_len": (1, None, True)},
            "delay": {"extra_delay_ms": (1, None, True), "jitter_frac": (0.0, 1.0, False)},
            "flap": {"down_s": (0.1, None, False), "up_s": (0.1, None, False)},
            "congestion": {"overload": (0.1, None, False), "n_flows": (1, 64, True)},
        }
        for kind_, keys in fd_ranges.items():
            block = fd.get(kind_)
            if not isinstance(block, dict):
                errs.add(f"fault_defaults.{kind_}", block, "expected a mapping of parameter ranges")
                continue
            allowed_keys = set(keys) | ({"duration_s"} if kind_ == "loss" else set()) | \
                           ({"ramp_s"} if kind_ == "delay" else set()) | ({"jitter"} if kind_ == "flap" else set()) | \
                           ({"udp_prob"} if kind_ == "congestion" else set())
            for k_ in block:
                if k_ not in allowed_keys:
                    errs.add(f"fault_defaults.{kind_}.{k_}", _NOTHING, f"unknown key. Allowed: {', '.join(sorted(allowed_keys))}")
            for k_, (lo_, hi_, int_) in keys.items():
                v_ = block.get(k_)
                if v_ is None:
                    continue
                ok_ = (isinstance(v_, list) and len(v_) == 2 and all(_is_number(x) for x in v_) and v_[0] <= v_[1]
                       and (lo_ is None or v_[0] >= lo_) and (hi_ is None or v_[1] <= hi_)
                       and (not int_ or all(float(x).is_integer() for x in v_)))
                if not ok_:
                    errs.add(f"fault_defaults.{kind_}.{k_}", v_,
                             f"must be [min, max]{' integers' if int_ else ''} with min <= max"
                             + (f", >= {lo_}" if lo_ is not None else "") + (f", <= {hi_}" if hi_ is not None else ""))
            for k_, (lo_, hi_) in (("udp_prob", (0.0, 1.0)), ("jitter", (0.0, 0.99))):
                if k_ in block and not (_is_number(block[k_]) and lo_ <= block[k_] <= hi_):
                    errs.add(f"fault_defaults.{kind_}.{k_}", block[k_], f"must be a number in [{lo_}, {hi_}]")
            if "ramp_s" in block and not (isinstance(block["ramp_s"], list) and block["ramp_s"] and all(_is_number(x) and x >= 0 for x in block["ramp_s"])):
                errs.add(f"fault_defaults.{kind_}.ramp_s", block["ramp_s"], "must be a non-empty list of ramp seconds to choose from (e.g. [0, 0, 5])")
        ld = fd["loss"].get("duration_s") if isinstance(fd["loss"], dict) else None
        if not (isinstance(ld, list) and len(ld) == 2 and all(_is_number(x) for x in ld) and ld[0] <= ld[1]):
            errs.add("fault_defaults.loss.duration_s", ld, "must be [min, max] seconds")
        elif ld[0] < LOSS_MIN_DURATION_S:
            errs.add("fault_defaults.loss.duration_s", ld,
                     f"loss faults must last >= {LOSS_MIN_DURATION_S} s (Gilbert-Elliott bursts are too few "
                     f"in a shorter window for the realised loss to match loss_pct)")

    # faults
    faults = cfg["faults"]
    if faults not in (None, "none", "random") and not isinstance(faults, list):
        errs.add("faults", faults, "must be random, none, or a list of fault entries")
    else:
        for i, f in enumerate(_fault_list(cfg)):
            _validate_fault_entry(errs, i, f, cfg, dur)

    # logging
    lg = cfg["logging"]
    if _check_keys(errs, "logging", lg, ("tc_interval_s", "ss_interval_s", "traceroute_interval_s")):
        for k, v in lg.items():
            _check_number(errs, f"logging.{k}", v, lo=0.05, allow_random=False, allow_list=False, allow_range=False)

    errs.raise_if_any(source)


def _validate_fault_entry(errs, i, f, cfg, dur):
    where = f"faults[{i}]"
    if not isinstance(f, dict):
        errs.add(where, f, "each fault must be a mapping with at least kind")
        return
    kind = f.get("kind")
    if kind is None:
        errs.add(f"{where}.kind", _NOTHING, f"missing. Allowed: {', '.join(FAULT_KINDS)}, random")
        return
    kinds = kind if isinstance(kind, list) else [kind]
    if isinstance(kind, list) and not kind:
        errs.add(f"{where}.kind", kind, f"empty list. Allowed: {', '.join(FAULT_KINDS)}, random")
        return
    if kind != "random":
        for k in kinds:
            if k not in FAULT_KINDS:
                errs.add(f"{where}.kind", k, f"unknown fault kind. Allowed: {', '.join(FAULT_KINDS)}, random")
                return
    link_kind = kind == "random" or any(k in LINK_KINDS for k in kinds)
    router_kind = kind == "random" or "router" in kinds
    allowed = ["kind", "start_s", "duration_s"]
    if link_kind:
        allowed.append("link")
    if router_kind:
        allowed.append("router")
    params = set()
    for k in (FAULT_KINDS if kind == "random" else kinds):
        params.update(FAULT_PARAMS[k])
    allowed += sorted(params)
    for k in f:
        if k not in allowed:
            errs.add(f"{where}.{k}", _NOTHING, f"not a parameter of {kind}. Allowed: {', '.join(allowed)}")
    if "link" in f and "router" in f and kind != "random":
        errs.add(where, _NOTHING, "give either link or router, not both")

    # target
    if "link" in f:
        v = f["link"]
        if v not in ("random", "busiest") and not (
                isinstance(v, list) and len(v) == 2 and all(isinstance(x, (str, int)) for x in v)):
            errs.add(f"{where}.link", v, "must be [node1, node2], busiest, or random")
        elif isinstance(v, list) and str(v[0]) == str(v[1]):
            errs.add(f"{where}.link", v, "both ends are the same node")
    if "router" in f:
        v = f["router"]
        if v != "random" and not isinstance(v, (str, int)):
            errs.add(f"{where}.router", v, "must be a router id like 5, or random")

    # timing: explicit values must fit in the run; random draws are clamped later
    fd = cfg["fault_defaults"]
    s = _check_number(errs, f"{where}.start_s", f.get("start_s", "random"), lo=0)
    d = _check_number(errs, f"{where}.duration_s", f.get("duration_s", "random"), lo=0.5)
    only_loss = kinds == ["loss"]
    if d and d[0] < LOSS_MIN_DURATION_S and (only_loss or (kind != "random" and "loss" in kinds)):
        errs.add(f"{where}.duration_s", f["duration_s"],
                 f"loss faults must last >= {LOSS_MIN_DURATION_S} s so the realised loss resembles loss_pct "
                 f"(a {d[0]} s window sees too few Gilbert-Elliott bursts). Use >= {LOSS_MIN_DURATION_S} "
                 f"or another kind.")
    if dur is not None and only_loss and not d and dur[1] < LOSS_MIN_DURATION_S:
        errs.add(where, _NOTHING,
                 f"a loss fault needs >= {LOSS_MIN_DURATION_S} s but the run lasts {dur[1]} s")
    if dur is not None and (s or d):
        s_hi = s[1] if s else fd["start_s"][1]
        d_hi = d[1] if d else (fd["loss"]["duration_s"][1] if only_loss else fd["duration_s"][1])
        if s_hi + d_hi > dur[1]:
            errs.add(where, _NOTHING,
                     f"start_s + duration_s can reach {s_hi + d_hi}s but the run lasts {dur[1]}s "
                     f"(start_s up to {s_hi}, duration_s up to {d_hi}). Shorten the fault or extend duration_s.")

    # parameters
    if "direction" in f:
        v = f["direction"]
        if v != "random" and not (isinstance(v, str) and (v == "both" or "->" in v)):
            errs.add(f"{where}.direction", v, "must be both, node1->node2, node2->node1, or random")
        elif isinstance(v, str) and "->" in v and isinstance(f.get("link"), list):
            a, b = (str(x) for x in f["link"])
            if v not in (f"{a}->{b}", f"{b}->{a}"):
                errs.add(f"{where}.direction", v, f"does not match link {a}<->{b}; use {a}->{b} or {b}->{a}")
        elif isinstance(v, str) and "->" in v and f.get("link", "random") in ("random", "busiest"):
            errs.add(f"{where}.direction", v, "a named direction needs an explicit link; use both or random")
    num_bounds = {
        "loss_pct": (0.001, 99.0), "burst_len": (1, None), "extra_delay_ms": (1, None),
        "jitter_ms": (0, None), "ramp_s": (0, None), "queue_limit": (1, None),
        "down_s": (0.1, None), "up_s": (0.1, None), "jitter": (0.0, 0.99), "seed": (0, None),
        "overload": (0.1, None), "n_flows": (1, 64),
    }
    for p, (lo, hi) in num_bounds.items():
        if p in f:
            _check_number(errs, f"{where}.{p}", f[p], lo=lo, hi=hi, integer=p in INT_PARAMS,
                          allow_none=(p == "queue_limit"))
    rs, du = f.get("ramp_s"), f.get("duration_s")
    if _is_number(rs) and _is_number(du) and rs > du:
        errs.add(f"{where}.ramp_s", rs, f"ramp longer than the fault (duration_s {du}); the ramp would run past the end of the fault")
    lp, bl = f.get("loss_pct"), f.get("burst_len")
    if _is_number(lp) and _is_number(bl) and bl >= 1 and lp / 100.0 > bl / (1.0 + bl):
        errs.add(f"{where}.loss_pct", lp,
                 f"too high for burst_len {bl}: the Gilbert-Elliott model needs loss_pct <= "
                 f"{100 * bl / (1.0 + bl):.1f} % (loss_pct/100 <= burst_len/(burst_len+1)). "
                 f"Raise burst_len or lower loss_pct; for a full blackout use kind: link.")
    if "proto" in f:
        _check_choice(errs, f"{where}.proto", f["proto"], ("udp", "tcp"))
    if "surge_hosts" in f:
        v = f["surge_hosts"]
        if not (isinstance(v, list) and len(v) == 2 and all(host_router(h) is not None for h in v)
                and host_router(v[0]) != host_router(v[1])):
            errs.add(f"{where}.surge_hosts", v,
                     "must be two host names, one on each end of the link, like [h_3_1, h_7_2]")
        elif f.get("link", "random") in ("random", "busiest"):
            errs.add(f"{where}.surge_hosts", v, "named surge hosts need an explicit link")
    if "include_hosts" in f and not isinstance(f["include_hosts"], bool):
        errs.add(f"{where}.include_hosts", f["include_hosts"], "must be true or false")


# ─────────────────────────────────────────────
# Topology access (JSON, no Mininet needed)
# ─────────────────────────────────────────────
class Topology:
    """Node/link view of a TopoHub JSON topology, usable before Mininet starts."""
    def __init__(self, key, data):
        self.key = key
        self.routers = [str(n["id"]) for n in data.get("nodes", [])]
        self.edges = [(str(e["source"]), str(e["target"])) for e in data.get("edges", [])]
        self.router_links = {frozenset(e) for e in self.edges}

    def has_link(self, a, b):
        """A link between two routers. Hosts are not part of the topology: the scenario places them."""
        return frozenset((str(a), str(b))) in self.router_links

    def links_of(self, router, hosts=()):
        """All links a router kill takes down: its router links plus the uplinks of `hosts` (the hosts on it)."""
        router = str(router)
        out = {frozenset(e) for e in self.edges if router in e}
        out.update(frozenset((router, h)) for h in hosts)
        return out

    def neighbors(self, router):
        router = str(router)
        return sorted(b if a == router else a for a, b in self.edges if router in (a, b))

    def centrality(self):
        """
        {router: (transit, mean hops)}. transit: the share of the shortest paths
        between two other routers that pass through this one (betweenness
        centrality on hop counts, which is how OSPF routes here; equal-cost
        paths count in equal parts). mean hops: average distance to the others.
        """
        if getattr(self, "_centrality", None) is None:
            adj = {r: [] for r in self.routers}
            for a, b in self.edges:
                if a != b and a in adj and b in adj and b not in adj[a]:
                    adj[a].append(b)
                    adj[b].append(a)
            n = len(self.routers)
            transit = dict.fromkeys(self.routers, 0.0)
            hops = {}
            for src in self.routers:                       # Brandes' algorithm, one breadth-first search per router
                order, preds = [], {r: [] for r in self.routers}
                paths = dict.fromkeys(self.routers, 0)
                dist = dict.fromkeys(self.routers, -1)
                paths[src], dist[src] = 1, 0
                queue, head = [src], 0
                while head < len(queue):
                    v = queue[head]; head += 1
                    order.append(v)
                    for w in adj[v]:
                        if dist[w] < 0:
                            dist[w] = dist[v] + 1
                            queue.append(w)
                        if dist[w] == dist[v] + 1:
                            paths[w] += paths[v]
                            preds[w].append(v)
                dep = dict.fromkeys(self.routers, 0.0)
                for w in reversed(order):
                    for v in preds[w]:
                        dep[v] += paths[v] / paths[w] * (1 + dep[w])
                    if w != src:
                        transit[w] += dep[w]
                hops[src] = sum(d if d >= 0 else n for d in dist.values()) / max(1, n - 1)
            pairs = max(1, (n - 1) * (n - 2))
            self._centrality = {r: (transit[r] / pairs, hops[r]) for r in self.routers}
        return self._centrality

    def centre_to_rim(self):
        """The routers from the most central to the least: most transit first; equal transit (all the dead ends
        have none), the one closer to everything first; then the one with more links."""
        c = self.centrality()
        deg = {r: len(self.neighbors(r)) for r in self.routers}
        return sorted(self.routers, key=lambda r: (-round(c[r][0], 9), round(c[r][1], 9), -deg[r], self.routers.index(r)))

    def placement_weights(self, mode):
        """
        How likely each router is to get a host placed by count: [weight per
        router], in the order of self.routers.
          uniform  every router alike
          edge     by position in centre_to_rim(): the weight grows with the
                   square of the position, so the most central third of the
                   routers gets about 4 % of the hosts, the middle third 26 %
                   and the outer third 70 %
          core     the same the other way round
        """
        n = len(self.routers)
        if mode == "uniform" or n < 2:
            return [1.0] * n
        order = self.centre_to_rim()
        if mode == "core":
            order = order[::-1]
        pos = {r: i for i, r in enumerate(order)}
        return [((pos[r] + 0.5) / n) ** 2 for r in self.routers]

    def server_weights(self, mode):
        """
        placement_weights for servers when hosts.placement.servers_on_dead_ends
        is false: the same, except that a dead-end router (one link to the
        rest of the network) weighs nothing. Everything a server sends has to
        leave through that one link; with the bulk server there, a measured
        run had a 1.8 s round trip on it and connections that took 7 s to
        open. Such a router then gets a server only when every other router
        has one.
        """
        w = self.placement_weights(mode)
        dead_end = [len(self.neighbors(r)) <= 1 for r in self.routers]
        return w if all(dead_end) else [0.0 if d else x for x, d in zip(w, dead_end)]


def load_topology(key):
    import ip_topohub  # noqa: F401  (installs the importlib.resources shim for py3.8)
    import topohub
    try:
        data = topohub.get(key)
    except Exception as e:  # FileNotFoundError, KeyError, ...
        raise KeyError(f"{key}: {e}")
    return Topology(key, data)


def topology_candidates(cfg):
    t = cfg["topology"]
    if t == "random":
        return list(DEFAULT_TOPOLOGIES)
    return [t] if isinstance(t, str) else list(t)


# ─────────────────────────────────────────────
# Stage 2 — validation against the topology
# ─────────────────────────────────────────────
def _fault_links(entry, kind_hint, topo):
    """Set of links an explicitly targeted fault occupies, or None if random."""
    if "link" in entry and isinstance(entry["link"], list):
        return {frozenset(str(x) for x in entry["link"])}
    if "router" in entry and entry["router"] != "random" and kind_hint == "router":
        return topo.links_of(entry["router"])
    return None


def _fault_window(entry, fd):
    """(earliest start, latest end) of a fault entry."""
    def bounds(v, default):
        if v == "random" or v is None:
            return default[0], default[1]
        if _is_range(v):
            return v["range"][0], v["range"][1]
        if isinstance(v, list):
            return min(v), max(v)
        return v, v
    s0, s1 = bounds(entry.get("start_s", "random"), fd["start_s"])
    d0, d1 = bounds(entry.get("duration_s", "random"), fd["duration_s"])
    return s0, s1 + d1


def validate_topology(cfg, topos, source="<scenario>"):
    """
    topos: list of Topology objects, every candidate the run may draw.
    Checks must hold for all of them.
    """
    errs = _Errors()
    servers, clients = _hosts_spec(cfg)
    servers = [spec for _, _, spec in servers if _spec_ok(spec, False)]
    clients = {t: spec for t, spec in clients.items() if _spec_ok(spec, True)}
    smallest = min(topos, key=lambda t: len(t.routers))
    groups = _pinned_groups(cfg)
    known = {h: g["label"] for g in groups for h, _ in g["placed"]}         # host name -> "servers" | client type
    stype_of = pinned_server_types(cfg)                                     # pinned server -> iperf | video | gaming | any
    pinned_servers = set(stype_of)

    def unknown_host(h):
        return (f"{h} is not a host this scenario pins. Hosts given as a count or a weight are placed at random "
                f"and get their names at run time; to refer to one here, pin it in hosts.servers or "
                f"hosts.clients (by router, like [{host_router(h) or 3}], or by name).")

    # ── how many clients ──
    cl_raw = cfg["hosts"].get("clients") if isinstance(cfg["hosts"].get("clients"), dict) else {}
    total = cl_raw.get("total", "routers")
    fixed = [(t, _count_bounds(spec)) for t, spec in clients.items() if "weight" not in spec]
    weighted = [t for t, spec in clients.items() if "weight" in spec]
    fixed_max = sum(b[1] for _, b in fixed)
    total_ok = total == "routers" or (isinstance(total, int) and not isinstance(total, bool) and total >= 0)
    if total_ok and weighted:
        budget = len(smallest.routers) if total == "routers" else total
        need = fixed_max + len(weighted)
        if need > budget:
            parts = " + ".join(f"{b[1]} {t}" for t, b in fixed if b[1]) or "0"
            what = (f"hosts.clients.total is {total}" if total != "routers" else
                    f"hosts.clients.total is routers and topology {smallest.key} has {budget}" if len(topos) == 1 else
                    f"hosts.clients.total is routers and the smallest candidate topology ({smallest.key}) has {budget}")
            errs.add("hosts.clients", _NOTHING,
                     f"{what}, but the client types need {need}: {parts} given as counts"
                     f" + at least 1 each for the weighted types ({', '.join(weighted)}).\n"
                     f"Raise total, lower the counts, or give the weighted types a count (0 turns a type off).")
    elif total_ok and total != "routers" and fixed and all(b[0] == b[1] for _, b in fixed) and fixed_max != total:
        errs.add("hosts.clients.total", total,
                 f"the client counts add up to {fixed_max}, not {total}. total is only used by types given as "
                 f"{{weight: [lo, hi]}}; remove it or make the counts match.")
    most_servers = sum((_count_bounds(spec) or (0, 0))[1] for spec in servers)
    most = most_servers + (max(fixed_max + len(weighted), total if isinstance(total, int) and not isinstance(total, bool)
                        else max(len(t.routers) for t in topos)) if weighted else fixed_max)
    if most > MAX_HOSTS:
        errs.add("hosts", _NOTHING, f"up to {most} hosts (servers + clients); at most {MAX_HOSTS} are supported in one run")

    # ── pinned hosts sit on routers that exist in every candidate ──
    for g in groups:
        for h, r in g["placed"]:
            missing = [t.key for t in topos if r not in t.routers]
            if missing:
                errs.add(g["where"], h if h in g["raw"] else r, _missing_msg("router", r, missing, topos))

    # ── names used elsewhere in the file must be pinned hosts ──
    for typ in ("vod", "lll"):
        for k in ("abr", "max_buffer_s"):
            m = cfg["applications"]["video"][typ][k]
            if _is_host_map(m):
                for h in m:
                    if h == "default" or host_router(h) is None:
                        continue                      # malformed keys were reported in stage 1
                    if h not in known:
                        errs.add(f"applications.video.{typ}.{k}", h, unknown_host(h))
                    elif known[h] != typ:
                        what = "a server" if known[h] == "servers" else f"one of the {known[h]} clients"
                        errs.add(f"applications.video.{typ}.{k}", h, f"{h} is {what}, not a {typ} client")
    so = cfg["hosts"].get("server_of", "random")
    if isinstance(so, dict):
        for c, want in so.items():
            if c != "default" and c not in CLIENT_TYPES and host_router(c) is not None:
                if c not in known:
                    errs.add(f"hosts.server_of.{c}", _NOTHING, unknown_host(c))
                elif known[c] == "servers":
                    errs.add(f"hosts.server_of.{c}", _NOTHING, f"{c} is a server; keys are clients")
            # the client types this entry decides for: the client's own, the type named, or (default) every
            # type that can have clients and has no entry of its own
            if c in CLIENT_TYPES:
                for_types = [c]
            elif c == "default":
                for_types = [t for t in CLIENT_TYPES if t not in so and (_count_bounds(clients.get(t)) or (1, 1))[1] > 0]
            else:
                for_types = [known[c]] if known.get(c) in CLIENT_TYPES else []
            for srv in (want if isinstance(want, list) else [want]):
                if srv == "random" or host_router(srv) is None:
                    continue
                if srv not in pinned_servers:
                    errs.add(f"hosts.server_of.{c}", srv,
                             f"{srv} is one of the {known[srv]} clients, not a server" if srv in known
                             else unknown_host(srv))
                    continue
                wrong = [t for t in for_types if stype_of[srv] not in (ANY_SERVER, SERVER_TYPE_OF[t])]
                if wrong:
                    errs.add(f"hosts.server_of.{c}", srv,
                             f"{srv} is {_a(stype_of[srv])} server and cannot serve {' or '.join(wrong)} clients"
                             + (f". Give {' and '.join(wrong)} an entry of their own." if c == "default" else ""))

    # ── cc / aqm keys ──
    cc = cfg["transport"]["cc"]
    if isinstance(cc, dict):
        for h in cc:
            if h != "default" and host_router(h) is not None and h not in known:
                errs.add(f"transport.cc.{h}", _NOTHING, unknown_host(h))
    aqm = cfg["routers"]["aqm"]
    if isinstance(aqm, dict):
        for k in aqm:
            if k == "default" or ":" not in str(k):      # malformed keys were reported in stage 1
                continue
            r, nb = str(k).split(":", 1)
            t0 = topos[0]
            if nb.startswith("h_"):
                bad = [t.key for t in topos if r not in t.routers]
                if bad:
                    errs.add(f"routers.aqm.{k}", _NOTHING, _missing_msg("router", r, bad, topos))
                elif host_router(nb) != r:
                    errs.add(f"routers.aqm.{k}", _NOTHING,
                             f"{nb} is not a host on router {r}"
                             + (f" (its name puts it on router {host_router(nb)})" if host_router(nb) else
                                "; host names look like h_<router>_<k>") + ".")
                elif nb not in known:
                    errs.add(f"routers.aqm.{k}", _NOTHING, unknown_host(nb))
                continue
            bad = [t.key for t in topos if r not in t.routers or not t.has_link(r, nb)]
            if bad:
                hint = (f"router {r} connects to: {', '.join(t0.neighbors(r))}"
                        if r in t0.routers else f"no router {r}")
                errs.add(f"routers.aqm.{k}", _NOTHING,
                         f"no interface {r}:{nb} in {_keys_str(bad)}. {hint}.")

    # ── faults ──
    fd = cfg["fault_defaults"]
    entries = _fault_list(cfg)
    explicit = []   # (index, links, window)
    for i, f in enumerate(entries):
        if not isinstance(f, dict):
            continue
        where = f"faults[{i}]"
        kind = f.get("kind")
        if isinstance(f.get("link"), list):
            a, b = (str(x) for x in f["link"])
            for t in topos:
                if a not in t.routers or b not in t.routers:
                    bad = a if a not in t.routers else b
                    errs.add(f"{where}.link", f["link"],
                             f"{bad} is not a router in {t.key}. Routers: {', '.join(t.routers)}.")
                    break
                if not t.has_link(a, b):
                    errs.add(f"{where}.link", f["link"],
                             f"no link {a}<->{b} in {t.key}. Links touching router {a}: "
                             + ", ".join(f"{a}<->{n}" for n in t.neighbors(a)) + ".")
                    break
        if "router" in f and f["router"] != "random":
            r = str(f["router"])
            for t in topos:
                if r not in t.routers:
                    errs.add(f"{where}.router", f["router"],
                             f"not a router in {t.key}. Routers: {', '.join(t.routers)}.")
                    break
        sh = f.get("surge_hosts")
        if isinstance(sh, list) and len(sh) == 2 and all(host_router(h) is not None for h in sh):
            # the surge runs between one host on each end of the link
            for h in sh:
                if h not in known:
                    errs.add(f"{where}.surge_hosts", h, unknown_host(h))
                elif h in pinned_servers:
                    errs.add(f"{where}.surge_hosts", h, f"{h} is a server; the surge must come from other hosts")
            if isinstance(f.get("link"), list):
                ends = sorted(str(x) for x in f["link"])
                if sorted(host_router(h) for h in sh) != ends:
                    errs.add(f"{where}.surge_hosts", sh,
                             f"needs one host on each end of the link: one on router {ends[0]} and one on router "
                             f"{ends[1]} (host names look like h_<router>_<k>)")
        if kind == "router" and f.get("router", "random") != "random":
            r = str(f["router"])
            on_it = sorted(h for h in pinned_servers if host_router(h) == r)
            if on_it:
                errs.add(f"{where}.router", f["router"],
                         f"{', '.join(on_it)} {'is a server' if len(on_it) == 1 else 'are servers'} on this router; "
                         f"killing it would take all their clients' flows down")
        links = _fault_links(f, kind, topos[0]) if kind in FAULT_KINDS else None
        if links:
            explicit.append((i, links, _fault_window(f, fd)))

    # overlapping explicit faults on a shared link
    for x in range(len(explicit)):
        for y in range(x + 1, len(explicit)):
            i, li, (s_i, e_i) = explicit[x]
            j, lj, (s_j, e_j) = explicit[y]
            shared = li & lj
            if shared and s_i < e_j and s_j < e_i:
                names = ", ".join("<->".join(sorted(l)) for l in shared)
                errs.add(f"faults[{j}]", _NOTHING,
                         f"overlaps faults[{i}] on link {names}: faults[{i}] runs within "
                         f"t={s_i}..{e_i}s and faults[{j}] within t={s_j}..{e_j}s. "
                         f"Two faults on one link would clobber each other's tc state; "
                         f"move one in time or onto another link.")

    errs.raise_if_any(source)


def _keys_str(keys):
    return keys[0] if len(keys) == 1 else f"{len(keys)} candidate topologies (e.g. {keys[0]})"


def _missing_msg(what, name, missing, topos):
    t0 = next((t for t in topos if t.key in missing), topos[0])
    pool = t0.routers
    return (f"no {what} {name} in {_keys_str(missing)}. "
            f"{what.capitalize()}s in {t0.key}: {pool[0]} .. {pool[-1]} ({len(pool)}).")


def _a(word):
    return f"an {word}" if word[:1] in "aeiou" else f"a {word}"


def validate(cfg, source="<scenario>"):
    """
    Both stages, reported together. Stage 2 runs even when stage 1 found
    problems (so one round trip shows everything); if the file is too broken
    for stage 2 to run, only the stage-1 errors are reported.
    Returns the list of candidate Topology objects.
    """
    static_errs = []
    try:
        validate_static(cfg, source)
    except ScenarioError as e:
        static_errs = list(e.errors)
    errs = _Errors()
    topos = []
    t = cfg["topology"]
    if t == "random" or isinstance(t, str) or (isinstance(t, list) and all(isinstance(x, str) for x in t)):
        for key in topology_candidates(cfg):
            try:
                topos.append(load_topology(key))
            except KeyError as e:
                errs.add("topology", key, f"unknown topology key ({e}). "
                                           f"Known keys look like gabriel/15/0 .. gabriel/50/9.")
    if errs.items or not topos:
        raise ScenarioError(source, static_errs + errs.items)
    try:
        validate_topology(cfg, topos, source)
    except ScenarioError as e:
        raise ScenarioError(source, static_errs + list(e.errors))
    except Exception:
        if static_errs:
            raise ScenarioError(source, static_errs)
        raise
    if static_errs:
        raise ScenarioError(source, static_errs)
    return topos


# ─────────────────────────────────────────────
# Resolution — pre-network part
# ─────────────────────────────────────────────
def pick_seed(cfg, cli_seed=None):
    if cli_seed is not None:
        return int(cli_seed), f"--seed {cli_seed}"
    if cfg["seed"] == "clock":
        return None, "clock"
    return int(cfg["seed"]), f"scenario seed {cfg['seed']}"


def assign_hosts(topo, cfg, rng):
    """
    Place the hosts of one run (no Mininet): which servers and clients exist,
    which router each sits on, and which server each client uses.

    topo: a Topology (its routers and links are what matters). Order of work,
    which is also the order of the draws from rng:
      1. hosts pinned in the scenario keep their place and name (pinned_placement)
      2. server counts given as a range are drawn (iperf, video, gaming)
      3. servers given as a count go on different routers, whatever their type
         (more servers than routers: every router gets one before any gets
         two). Which routers: hosts.placement for servers; with
         servers_on_dead_ends false, dead-end routers last
         (Topology.server_weights)
      4. client counts: literal, drawn from a range, or a weighted share of
         hosts.clients.total (each weighted type gets at least 1)
      5. each of those clients goes on a router picked at random, any number
         per router. How likely each router is: hosts.placement for clients
      6. each client gets a server: the one hosts.server_of names for the
         client, else for its type, else its default; "random" or a list means
         one picked at random (from the servers of the client's kind, or from
         the list). An iperf client can only use an iperf server, a vod or lll
         client a video server, a gaming client a gaming server; shared
         servers (type "any") serve everyone.

    Returns {"servers": [...], "server_type": {server: iperf | video | gaming | any},
    "iperf_clients": [...], "vod_clients": [...], "lll_clients": [...],
    "gaming_clients": [...], "host_router": {host: router},
    "server_of": {client: server}}.
    """
    servers, clients = _hosts_spec(cfg)
    routers = list(topo.routers)
    if not routers:
        raise ValueError(f"topology {topo.key} has no routers")
    pinned = pinned_placement(cfg)
    host_router_map = {}
    used = {}                                              # router -> numbers taken
    for lst in pinned.values():
        for h, r in lst:
            if r not in routers:
                raise ValueError(f"host {h}: no router {r} in topology {topo.key}")
            used.setdefault(r, set()).add(_host_index(h))

    def new_host(router):
        k = 1
        while k in used.setdefault(router, set()):
            k += 1
        used[router].add(k)
        return host_name(router, k)

    def count_of(spec):
        return draw(rng, spec["count"], integer=True) if _is_range(spec["count"]) else int(spec["count"])

    out = {"servers": [], "server_type": {}, "host_router": host_router_map}
    for key in ROLE_KEYS.values():
        out[key] = []

    # servers: counts first, then one order of routers that all the servers placed by count walk along
    pinned_types = pinned_server_types(cfg)
    n_of = {stype: count_of(spec) for stype, _, spec in servers if "hosts" not in spec}
    smode = placement_of(cfg, "servers")
    server_w = topo.placement_weights(smode) if servers_on_dead_ends(cfg) else topo.server_weights(smode)
    order = _weighted_order(rng, routers, server_w) if sum(n_of.values()) else []
    placed = 0
    for stype, _, spec in servers:
        if "hosts" in spec:
            mine = [h for h, _ in pinned["servers"] if pinned_types[h] == stype]
        else:
            mine = [new_host(order[(placed + i) % len(order)]) for i in range(n_of[stype])]
            placed += n_of[stype]
        out["servers"] += mine
        for h in mine:
            out["server_type"][h] = stype

    # how many clients of each type
    counts, weights = {}, {}
    for typ in CLIENT_TYPES:
        spec = clients.get(typ, {"count": 0})
        if "hosts" in spec:
            continue
        if "count" in spec:
            counts[typ] = count_of(spec)
        else:
            weights[typ] = rng.uniform(*spec["weight"])
    if weights:
        # one client each first, then the rest by weight (largest remainder), so every
        # weighted type gets >= 1 and all clients together come to the total
        total = cfg["hosts"]["clients"].get("total", "routers")
        total = len(routers) if total == "routers" else int(total)
        budget = total - sum(counts.values()) - sum(len(pinned[t]) for t in CLIENT_TYPES)
        keys = list(weights)
        if budget < len(keys):
            raise ValueError(f"hosts.clients: {total} clients in total leave {budget} for the weighted types "
                             f"({', '.join(keys)}), which need at least 1 each")
        wsum = sum(weights.values())
        rest = budget - len(keys)
        shares = {t: weights[t] / wsum * rest for t in keys}
        for t in keys:
            counts[t] = 1 + int(shares[t])
        left = rest - sum(int(shares[t]) for t in keys)
        for t in sorted(keys, key=lambda t: shares[t] - int(shares[t]), reverse=True)[:left]:
            counts[t] += 1

    # where the clients go
    router_w = topo.placement_weights(placement_of(cfg, "clients"))
    for typ in CLIENT_TYPES:
        if typ in counts:
            out[ROLE_KEYS[typ]] = [new_host(rng.choices(routers, weights=router_w)[0]) for _ in range(counts[typ])]
        else:
            out[ROLE_KEYS[typ]] = [h for h, _ in pinned[typ]]

    for h in all_hosts(out):
        host_router_map[h] = host_router(h)

    # which server each client uses
    so = cfg["hosts"].get("server_of", "random")
    so = so if isinstance(so, dict) else {}
    out["server_of"] = {}
    for c in all_clients(out):
        typ = client_type(out, c)
        usable = [s for s in out["servers"] if out["server_type"][s] in (ANY_SERVER, SERVER_TYPE_OF[typ])]
        # the client's own entry, else its type's, else the default
        want = so.get(c, so.get(typ, so.get("default", "random")))
        if want == "random":
            if not usable:
                raise ValueError(f"{typ} client {c} has no server to use: there is no "
                                 f"{SERVER_TYPE_OF[typ] + ' ' if typed_servers(cfg) else ''}server in this run")
            want = rng.choice(usable)
        elif isinstance(want, list):
            want = rng.choice(want)
        if want not in out["servers"]:
            raise ValueError(f"hosts.server_of: {c} -> {want}, but {want} is not a server of this run "
                             f"(servers: {' '.join(out['servers']) or 'none'})")
        if want not in usable:
            raise ValueError(f"hosts.server_of: {c} -> {want}, but {want} is {_a(out['server_type'][want])} server "
                             f"and {c} is {_a(typ)} client")
        out["server_of"][c] = want
    return out


def _weighted_order(rng, items, weights):
    """All of `items` in a random order: the next one is always drawn with a chance in proportion to its weight.
    Items that weigh nothing come last, in a random order of their own."""
    pool, w, out = list(items), list(weights), []
    while pool:
        i = rng.choices(range(len(pool)), weights=w)[0] if sum(w) > 0 else rng.randrange(len(pool))
        out.append(pool.pop(i))
        w.pop(i)
    return out


def all_clients(assignment):
    """Every client of the run, in the order iperf, vod, lll, gaming."""
    return [h for typ in CLIENT_TYPES for h in assignment[ROLE_KEYS[typ]]]


def all_hosts(assignment):
    """Every host of the run: servers first, then the clients. This is also the order the hosts are created in."""
    return list(assignment["servers"]) + all_clients(assignment)


def hosts_at(assignment):
    """{router: [hosts on it]}, hosts in creation order."""
    out = {}
    for h in all_hosts(assignment):
        out.setdefault(assignment["host_router"][h], []).append(h)
    return out


def topo_hosts(assignment):
    """[(host, router)] in creation order, for the topology class (ip_topohub: hosts=...)."""
    return [(h, assignment["host_router"][h]) for h in all_hosts(assignment)]


def serves_text(assignment, server):
    """'serves 3 vod, 2 lll': how many clients of each type the server can have use it."""
    stype = assignment["server_type"][server]
    mine = [c for c in all_clients(assignment) if assignment["server_of"].get(c) == server]
    return "serves " + ", ".join(f"{sum(1 for c in mine if client_type(assignment, c) == t)} {t}"
                                 for t in CLIENT_TYPES if stype in (ANY_SERVER, SERVER_TYPE_OF[t]))


def client_type(assignment, host):
    for typ in CLIENT_TYPES:
        if host in assignment[ROLE_KEYS[typ]]:
            return typ
    return None


def resolve_cc(host_names, cfg, rng):
    cc = cfg["transport"]["cc"]
    if isinstance(cc, dict):
        default = cc.get("default", "random")
        return {h: draw(rng, cc.get(h, default), default=list(CC_ALGORITHMS)) for h in host_names}
    return {h: draw(rng, cc, default=list(CC_ALGORITHMS)) for h in host_names}


def resolve_aqm(topo, cfg, rng, assignment):
    """{'router:neighbor': aqm} for every router interface (towards each of its hosts + router links)."""
    aqm = cfg["routers"]["aqm"]
    ends = []
    for h in all_hosts(assignment):
        ends.append((assignment["host_router"][h], h))
    for a, b in topo.edges:
        ends.append((a, b))
        ends.append((b, a))
    out = {}
    for r, nb in ends:
        key = f"{r}:{nb}"
        if isinstance(aqm, dict):
            v = aqm.get(key, aqm.get("default", "random"))
        else:
            v = aqm
        out[key] = draw(rng, v, default=list(AQM_ALGORITHMS))
    return out


def _per_host(rng, spec, host, fallback, default=None, integer=False):
    """A video setting for one client: per-host map ({h_3: x, default: y}) or a normal draw."""
    if _is_host_map(spec):
        v = spec.get(host, spec.get("default", fallback))
        return int(v) if integer else v
    return draw(rng, spec, default=default, integer=integer)


def resolve_video(assignment, cfg, rng):
    """Per-client goDASH settings: {host: {type, abr, max_buffer_s, content, stream_duration_s}}."""
    out = {}
    for typ, key in (("vod", "vod_clients"), ("lll", "lll_clients")):
        spec = cfg["applications"]["video"][typ]
        dflt = DEFAULTS["applications"]["video"][typ]
        for h in assignment[key]:
            out[h] = {
                "type": typ,
                "abr": _per_host(rng, spec["abr"], h, dflt["abr"], default=list(ABR_ALGORITHMS)),
                "max_buffer_s": int(_per_host(rng, spec["max_buffer_s"], h, dflt["max_buffer_s"], integer=True)),
                "content": spec["content"],
                "stream_duration_s": int(spec["stream_duration_s"]),
            }
    return out


# ─────────────────────────────────────────────
# Resolution — faults (needs the built topology and live traffic paths)
# ─────────────────────────────────────────────
class FaultPlanError(Exception):
    pass


def _router_links(topo_obj):
    return [lc for lc in topo_obj.link_configs
            if not lc["src"].startswith("h_") and not lc["dst"].startswith("h_")]


def _pick_link(frng, links, traffic_links=None):
    """Weighted by flows carried (helpers.links_on_paths), uniform fallback."""
    if traffic_links:
        weighted = [(lc, traffic_links.get(tuple(sorted((lc["src"], lc["dst"]))), 0)) for lc in links]
        busy = [(lc, w) for lc, w in weighted if w > 0]
        if busy:
            idx = frng.choices(range(len(busy)), weights=[w for _, w in busy])[0]
            return busy[idx]
    return frng.choice(links), 0


def _lc_key(lc):
    return frozenset((lc["src"], lc["dst"]))


def plan_faults(topo_obj, cfg, seed, assignment, traffic_links=None):
    """
    Turn cfg['faults'] into concrete plans using the built topology
    (topo_obj.link_configs / node_roles). Each entry gets its own RNG stream
    f"{seed}-fault-{i}". Random targets avoid links already occupied by an
    overlapping fault; explicit overlaps were rejected at validation.
    Returns a list of plan dicts (kind, target, args, start_s, duration_s,
    params, info) for schedule_planned_fault().
    """
    fd = cfg["fault_defaults"]
    duration = cfg["duration_s"]
    entries = _fault_list(cfg)
    servers = set(assignment["servers"])
    all_links = _router_links(topo_obj)
    uplink = {lc["src"]: lc["bw_mbps"] for lc in topo_obj.link_configs if lc["src"].startswith("h_")}
    at = hosts_at(assignment)
    topo_view = Topology(getattr(topo_obj, "name", "?"),
                         {"nodes": [{"id": n} for n, r in topo_obj.node_roles.items() if r == "router"],
                          "edges": [{"source": lc["src"], "target": lc["dst"]} for lc in all_links]})
    plans = []

    def occupied_during(start, end):
        occ = set()
        for p in plans:
            if start < p["start_s"] + p["duration_s"] and p["start_s"] < end:
                occ |= p["_links"]
        return occ

    for i, entry in enumerate(entries):
        frng = random.Random(f"{seed}-fault-{i}")
        where = f"faults[{i}]"

        # timing first, so the target can avoid overlapping faults
        s_spec = entry.get("start_s", "random")
        d_spec = entry.get("duration_s", "random")
        start0 = round(float(draw(frng, s_spec, default=fd["start_s"])), 1)
        dur0 = round(float(draw(frng, d_spec, default=fd["duration_s"])), 1)
        dur_loss = round(float(_draw_default_range(frng, fd["loss"]["duration_s"])), 1)
        s_rand, d_rand = s_spec == "random", d_spec == "random"

        def timing(kind):
            start, dur_s = start0, (dur_loss if (kind == "loss" and d_rand) else dur0)
            if start + dur_s > duration:
                if not s_rand and not d_rand:
                    raise FaultPlanError(f"{where}: start_s {start} + duration_s {dur_s} exceeds the run ({duration}s)")
                if s_rand:                      # pull a random start back so the fault fits
                    start = round(max(0.0, min(start, duration - dur_s)), 1)
                if start + dur_s > duration and d_rand:
                    dur_s = round(max(1.0, duration - start), 1)
            if kind == "loss" and dur_s < LOSS_MIN_DURATION_S:
                raise FaultPlanError(f"{where}: a loss fault needs >= {LOSS_MIN_DURATION_S} s but only {dur_s} s "
                                     f"fit (run {duration}s, start {start})")
            return start, dur_s

        kind_spec = entry.get("kind", "random")
        kinds = list(FAULT_KINDS) if kind_spec == "random" else (kind_spec if isinstance(kind_spec, list) else [kind_spec])
        frng.shuffle(kinds) if len(kinds) > 1 else None
        plan, last_err = None, None
        for kind in kinds:
            try:
                start, dur_s = timing(kind)
                occ = occupied_during(start, start + dur_s)
                plan = _plan_one(kind, entry, frng, topo_obj, topo_view, cfg, at, servers,
                                 all_links, uplink, traffic_links, occ, start, dur_s, where)
                break
            except FaultPlanError as e:
                last_err = e
                if len(kinds) == 1:
                    raise
        if plan is None:
            raise FaultPlanError(f"{where}: no fault kind could be placed: {last_err}")
        plan["index"] = i
        plans.append(plan)
    for p in plans:
        p.pop("_links", None)
    return plans


def _direction(frng, spec, n1, n2, fd):
    choices = ["both", f"{n1}->{n2}", f"{n2}->{n1}"]
    if spec == "random" or spec is None:
        return frng.choices(choices, weights=fd["direction_weights"])[0]
    if isinstance(spec, list):
        return frng.choice(spec)
    return spec


def _param(frng, entry, name, default, integer=False):
    v = entry.get(name, "random")
    if v == "random":
        return _draw_default_range(frng, default, integer=integer)
    return draw(frng, v, integer=integer)


def surge_host(router, link_bw, at, servers, uplink):
    """
    The host on `router` that a congestion surge on a link of `link_bw` Mbit/s
    is sent from (and to): the non-server host with the fastest uplink, which
    must be more than 1.1 times the link so that the link is what fills up.
    Returns (host, None) or (None, why not).
    """
    cands = [h for h in at.get(str(router), []) if h not in servers]
    if not cands:
        on = at.get(str(router), [])
        return None, (f"router {router} has no host" if not on else
                      f"the only host{'s' if len(on) != 1 else ''} on router {router} "
                      f"({' '.join(on)}) {'are servers' if len(on) != 1 else 'is a server'}")
    best = max(cands, key=lambda h: (uplink.get(h, 0), -cands.index(h)))
    if uplink.get(best, 0) <= 1.1 * link_bw:
        return None, (f"the fastest host on router {router} that is not a server, {best}, has a "
                      f"{uplink.get(best)} Mbps uplink, not faster than the link ({link_bw} Mbps)")
    return best, None


def _surge_pair(lc, entry, at, servers, uplink):
    """(host on lc['src'], host on lc['dst'], reasons) for a congestion fault on link lc."""
    named = entry.get("surge_hosts")
    out, why = [], []
    for end in (lc["src"], lc["dst"]):
        if isinstance(named, list):
            mine = [h for h in named if host_router(h) == end]
            h = mine[0] if len(mine) == 1 else None
            if h is None:
                why.append(f"surge_hosts {named} has no host on router {end}")
            elif h not in at.get(end, []):
                why.append(f"surge host {h} does not exist in this run"); h = None
            elif h in servers:
                why.append(f"surge host {h} is a server"); h = None
            elif uplink.get(h, 0) <= 1.1 * lc["bw_mbps"]:
                why.append(f"surge host {h} has a {uplink.get(h)} Mbps uplink, not faster than the link "
                           f"({lc['bw_mbps']} Mbps)"); h = None
        else:
            h, reason = surge_host(end, lc["bw_mbps"], at, servers, uplink)
            if reason:
                why.append(reason)
        out.append(h)
    return out[0], out[1], why


def _plan_one(kind, entry, frng, topo_obj, topo_view, cfg, at, servers,
              all_links, uplink, traffic_links, occ, start, dur_s, where):
    fd = cfg["fault_defaults"]
    server_routers = {host_router(h) for h in servers}

    if kind == "router":
        spec = entry.get("router", "random")
        if spec == "random":
            cands = [r for r in topo_view.routers if r not in server_routers
                     and not (topo_view.links_of(r) & occ)]
            if not cands:
                raise FaultPlanError(f"{where}: no router available for a router fault "
                                     f"(routers with a server excluded, {len(occ)} links occupied by overlapping faults)")
            router = frng.choice(cands)
        else:
            router = str(spec)
            if router in server_routers:
                on_it = sorted(h for h in servers if host_router(h) == router)
                raise FaultPlanError(f"{where}: router {router} has a server on it ({' '.join(on_it)}); "
                                     f"pin servers elsewhere or choose another router")
            if topo_view.links_of(router) & occ:
                raise FaultPlanError(f"{where}: router {router} shares a link with an overlapping fault")
        params = {}
        if "include_hosts" in entry:
            params["include_hosts"] = bool(entry["include_hosts"])
        return {"kind": "router", "target": router, "args": (router,), "router": router,
                "start_s": start, "duration_s": dur_s, "params": params,
                "info": {"neighbors": " ".join(topo_view.neighbors(router)),
                         "hosts": " ".join(at.get(router, [])) or "none"},
                "_links": topo_view.links_of(router)}

    # link kinds
    spec = entry.get("link", "random")
    cands = [lc for lc in all_links if _lc_key(lc) not in occ]
    if kind == "congestion":
        cands = [lc for lc in cands if not _surge_pair(lc, entry, at, servers, uplink)[2]]
    flows = None
    if isinstance(spec, list):
        a, b = (str(x) for x in spec)
        match = [lc for lc in all_links if _lc_key(lc) == frozenset((a, b))]
        if not match:
            raise FaultPlanError(f"{where}: no link {a}<->{b} in this topology")
        lc = match[0]
        if _lc_key(lc) in occ:
            raise FaultPlanError(f"{where}: link {a}<->{b} is occupied by an overlapping fault")
        if kind == "congestion":
            why = _surge_pair(lc, entry, at, servers, uplink)[2]
            if why:
                raise FaultPlanError(f"{where}: link {a}<->{b} cannot be congested from its hosts: " + "; ".join(why))
        if traffic_links:
            flows = traffic_links.get(tuple(sorted((a, b))), 0)
    else:
        info_cands = len(cands)
        if not cands:
            raise FaultPlanError(f"{where}: no link available for a {kind} fault "
                                 f"({len(all_links)} router links, {len(occ)} occupied by overlapping faults"
                                 + (", each end needs a host that is not a server with an uplink faster than the link"
                                    if kind == "congestion" else "") + ")")
        if spec == "busiest":
            if not traffic_links:
                raise FaultPlanError(f"{where}: link: busiest needs traffic paths, none were measured")
            ranked = sorted(cands, key=lambda lc: -traffic_links.get(tuple(sorted((lc["src"], lc["dst"]))), 0))
            lc = ranked[0]
            flows = traffic_links.get(tuple(sorted((lc["src"], lc["dst"]))), 0)
        else:
            lc, flows = _pick_link(frng, cands, traffic_links)
    n1, n2 = lc["src"], lc["dst"]

    params, info = {}, {}
    if kind == "loss":
        params = {"loss_pct": round(float(_param(frng, entry, "loss_pct", fd["loss"]["loss_pct"])), 2),
                  "burst_len": int(_param(frng, entry, "burst_len", fd["loss"]["burst_len"], integer=True)),
                  "direction": _direction(frng, entry.get("direction"), n1, n2, fd)}
        if params["loss_pct"] / 100.0 > params["burst_len"] / (1.0 + params["burst_len"]):
            raise FaultPlanError(f"{where}: loss_pct {params['loss_pct']} with burst_len {params['burst_len']} is not a valid "
                                 f"Gilbert-Elliott model (needs loss_pct <= {100 * params['burst_len'] / (1.0 + params['burst_len']):.1f} %)")
    elif kind == "delay":
        extra = int(_param(frng, entry, "extra_delay_ms", fd["delay"]["extra_delay_ms"], integer=True))
        if "jitter_ms" in entry:
            jitter = int(draw(frng, entry["jitter_ms"], integer=True))
        else:
            jitter = int(round(extra * _draw_default_range(frng, fd["delay"]["jitter_frac"])))
        params = {"extra_delay_ms": extra, "jitter_ms": jitter,
                  "ramp_s": min(float(_param(frng, entry, "ramp_s", fd["delay"]["ramp_s"])), float(dur_s)),
                  "direction": _direction(frng, entry.get("direction"), n1, n2, fd)}
        if "queue_limit" in entry and entry["queue_limit"] is not None:
            params["queue_limit"] = int(draw(frng, entry["queue_limit"], integer=True))
    elif kind == "flap":
        params = {"down_s": round(float(_param(frng, entry, "down_s", fd["flap"]["down_s"])), 1),
                  "up_s": round(float(_param(frng, entry, "up_s", fd["flap"]["up_s"])), 1),
                  "jitter": float(_param(frng, entry, "jitter", fd["flap"]["jitter"])),
                  "seed": int(entry["seed"]) if "seed" in entry and entry["seed"] != "random" else frng.randrange(1, 2**31)}
    elif kind == "congestion":
        if "proto" in entry and entry["proto"] != "random":
            proto = draw(frng, entry["proto"])
        else:
            proto = "udp" if frng.random() < fd["congestion"]["udp_prob"] else "tcp"
        params = {"overload": round(float(_param(frng, entry, "overload", fd["congestion"]["overload"])), 2),
                  "n_flows": int(_param(frng, entry, "n_flows", fd["congestion"]["n_flows"], integer=True)),
                  "proto": proto,
                  "direction": _direction(frng, entry.get("direction"), n1, n2, fd)}
        h1, h2, _ = _surge_pair(lc, entry, at, servers, uplink)
        params["surge_hosts"] = [h1, h2]               # one on each end, in the order of the link's ends
        info = {"uplinks_mbps": f"{uplink[h1]} {uplink[h2]}"}
    base_info = {"bw_mbps": lc["bw_mbps"], "delay_ms": lc["delay_ms"]}
    if flows is not None:
        base_info["flows_on_link"] = flows
    if not isinstance(spec, list):
        base_info["picked"] = f"{spec} of {info_cands} candidate links"
    base_info.update(info)
    return {"kind": kind, "target": f"{n1}<->{n2}", "args": (n1, n2), "node1": n1, "node2": n2,
            "start_s": start, "duration_s": dur_s, "params": params, "info": base_info,
            "_links": {_lc_key(lc)}}


def preflight(topo_obj, cfg, assignment):
    """
    Checks that need the built topology (link bandwidths) and the host
    assignment but not the live network. Catches, before Mininet starts:
      - an explicit congestion link that cannot be congested from its hosts
        (an end without a host that is not a server, or whose uplink is not
        faster than the link)
      - an explicit router fault on a router that got a server
    Returns a list of error strings (empty = fine).
    """
    errs = []
    servers = set(assignment["servers"])
    at = hosts_at(assignment)
    uplink = {lc["src"]: lc["bw_mbps"] for lc in topo_obj.link_configs if lc["src"].startswith("h_")}
    links = {_lc_key(lc): lc for lc in _router_links(topo_obj)}
    for i, f in enumerate(_fault_list(cfg)):
        if not isinstance(f, dict):
            continue
        kind = f.get("kind")
        if kind == "congestion" and isinstance(f.get("link"), list):
            a, b = (str(x) for x in f["link"])
            lc = links.get(frozenset((a, b)))
            if lc is None:
                continue
            why = _surge_pair(lc, f, at, servers, uplink)[2]
            if why:
                errs.append(f"faults[{i}]: link {a}<->{b} cannot be congested from its hosts: " + "; ".join(why)
                            + ". Pick another link, pin a client with a fast uplink on each end, "
                              "or use link: busiest.")
        if kind == "router" and f.get("router", "random") != "random":
            r = str(f["router"])
            on_it = sorted(h for h in servers if assignment["host_router"][h] == r)
            if on_it:
                errs.append(f"faults[{i}]: router {r} has a server on it this run ({' '.join(on_it)}); "
                            f"pin servers elsewhere or choose another router.")
    return errs


# ─────────────────────────────────────────────
# Manifest (scenario_resolved.yaml)
# ─────────────────────────────────────────────
def _plain(obj):
    """Make something yaml.safe_dump can write (tuples -> lists, etc.)."""
    if isinstance(obj, dict):
        return {str(k) if not isinstance(k, (str, int, float, bool)) else k: _plain(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set, frozenset)):
        return [_plain(v) for v in (sorted(obj) if isinstance(obj, (set, frozenset)) else obj)]
    if isinstance(obj, float):
        return round(obj, 4)
    return obj


def link_values(cfg):
    """links.capacity_mbps and links.delay_ms as the keywords ip_topohub's topology class takes."""
    return {"link_capacity": cfg["links"]["capacity_mbps"], "link_delay": cfg["links"]["delay_ms"]}


def server_link_bw(cfg, assignment):
    """{server host: Mbit/s} for hosts.server_link_mbps; {} when it is "same" (every host link drawn alike)."""
    sl = cfg["hosts"].get("server_link_mbps", "same")
    if sl == "same":
        return {}
    return {h: sl for h in assignment["servers"]}


def pinned_scenario(cfg, seed, topo_key, assignment, cc_map, aqm_map, video_map, fault_plans):
    """
    A copy of cfg with every draw replaced by the value used, so it can be
    fed back to run_exps.py --config to reproduce the run.
    """
    out = copy.deepcopy(cfg)
    out["seed"] = seed
    out["runs"] = 1
    out["topology"] = topo_key
    # every host by name (the name says which router it is on); an empty role is count 0
    out["hosts"] = {
        "server_link_mbps": cfg["hosts"].get("server_link_mbps", "same"),
        "servers": ({t: [s for s in assignment["servers"] if assignment["server_type"][s] == t] or 0
                     for t in SERVER_TYPES} if typed_servers(cfg) else list(assignment["servers"]) or 0),
        "placement": copy.deepcopy(cfg["hosts"].get("placement", DEFAULTS["hosts"]["placement"])),
        "clients": {typ: list(assignment[ROLE_KEYS[typ]]) or 0 for typ in CLIENT_TYPES},
        "server_of": dict(assignment["server_of"]) or "random",
    }
    out["transport"]["cc"] = dict(cc_map)
    out["routers"]["aqm"] = dict(aqm_map)
    # abr / max_buffer_s may have been drawn per client: pin to the single
    # value when all clients of a type agree, else to a per-host map
    for typ in ("vod", "lll"):
        vals = {h: v for h, v in video_map.items() if v["type"] == typ}
        for k in ("abr", "max_buffer_s"):
            distinct = {v[k] for v in vals.values()}
            if len(distinct) == 1:
                out["applications"]["video"][typ][k] = next(iter(distinct))
            elif len(distinct) > 1:
                out["applications"]["video"][typ][k] = {h: vals[h][k] for h in sorted(vals)}
    faults = []
    for p in fault_plans or []:
        e = {"kind": p["kind"], "start_s": p["start_s"], "duration_s": p["duration_s"]}
        if p["kind"] == "router":
            e["router"] = p["router"]
        else:
            e["link"] = [p["node1"], p["node2"]]
        e.update(p["params"])
        faults.append(e)
    out["faults"] = faults
    return _plain(out)


def environment_info(argv=None):
    return {
        "image": os.environ.get("DTNET_IMAGE", "unknown"),
        "git_commit": os.environ.get("DTNET_GIT_COMMIT", "unknown"),
        "hostname": socket.gethostname(),
        "python": sys.version.split()[0],
        "argv": list(argv if argv is not None else sys.argv),
        "cwd": os.getcwd(),
    }


def write_manifest(path, pinned, manifest):
    """pinned: output of pinned_scenario(); manifest: dict of run facts."""
    doc = dict(pinned)
    doc["manifest"] = _plain(manifest)
    header = ("# scenario_resolved.yaml — every draw of this run pinned to the value used.\n"
              "# Re-run with:  python3 run_exps.py --config scenario_resolved.yaml\n"
              "# The 'manifest' section is informational and ignored on load.\n")
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        f.write(header)
        yaml.safe_dump(doc, f, sort_keys=False, default_flow_style=False, width=100)
    os.replace(tmp, path)
    return path


def now_iso():
    return datetime.datetime.now().isoformat(timespec="seconds")


# ─────────────────────────────────────────────
# Pretty printing for --check
# ─────────────────────────────────────────────
def describe(cfg, seed, topo_key, assignment, cc_map, aqm_map, video_map, fault_entries):
    lines = []
    lines.append(f"Scenario   : {cfg.get('name') or '(unnamed)'}")
    lines.append(f"Seed       : {seed}")
    lines.append(f"Duration   : {cfg['duration_s']}s   runs: {cfg['runs']}")
    lines.append(f"Topology   : {topo_key}")
    lines.append(f"Hosts      : {len(all_hosts(assignment))} on {len(set(assignment['host_router'].values()))} routers")
    if typed_servers(cfg):
        for t in SERVER_TYPES:
            lines.append(f"  {t + '_servers':<15} "
                         f"{' '.join(s for s in assignment['servers'] if assignment['server_type'][s] == t) or '-'}")
    else:
        lines.append(f"  {'servers':<15} {' '.join(assignment['servers']) or '-'}  (shared: each serves every client type)")
    for typ in CLIENT_TYPES:
        lines.append(f"  {ROLE_KEYS[typ]:<15} {' '.join(assignment[ROLE_KEYS[typ]]) or '-'}")
    per_router = {}
    for h in all_clients(assignment):
        per_router[assignment["host_router"][h]] = per_router.get(assignment["host_router"][h], 0) + 1
    if per_router:
        hist = {}
        for n in per_router.values():
            hist[n] = hist.get(n, 0) + 1
        lines.append("  clients per router: " + ", ".join(f"{hist[n]} router{'s' if hist[n] != 1 else ''} with {n}"
                                                          for n in sorted(hist)))
    lines.append(f"  placement: servers {placement_of(cfg, 'servers')}"
                 f"{'' if servers_on_dead_ends(cfg) else ' (not on dead-end routers)'}, clients {placement_of(cfg, 'clients')} "
                 f"(hosts given as a count; pinned hosts sit where the file says)")
    for srv in assignment["servers"]:
        lines.append(f"  {srv} {serves_text(assignment, srv)}")
    import ip_topohub
    lines.append(f"Links      : capacity {ip_topohub.describe_link_value(cfg['links']['capacity_mbps'], 'Mbit/s')}, "
                 f"delay {ip_topohub.describe_link_value(cfg['links']['delay_ms'], 'ms')}")
    sl = cfg["hosts"].get("server_link_mbps", "same")
    lines.append("Server links: " + ("drawn like every other link" if sl == "same" else f"{sl} Mbit/s each"))
    from collections import Counter
    lines.append(f"TCP CC     : {dict(Counter(cc_map.values()))}")
    lines.append(f"AQM        : {dict(Counter(aqm_map.values()))} over {len(aqm_map)} router interfaces")
    if video_map:
        lines.append("Video      :")
        for h, v in sorted(video_map.items()):
            lines.append(f"  {h:<6} {v['type']}  abr={v['abr']}  buffer={v['max_buffer_s']}s  content={v['content']}")
    lines.append(f"Faults     : {len(fault_entries)}")
    for i, e in enumerate(fault_entries):
        tgt = e.get("link", e.get("router", "random"))
        extra = {k: v for k, v in e.items() if k not in ("kind", "link", "router")}
        lines.append(f"  [{i}] kind={e.get('kind')} target={tgt} {extra}")
    lines.append("  (random targets and parameters are drawn at run time, after traffic starts)")
    return "\n".join(lines)
