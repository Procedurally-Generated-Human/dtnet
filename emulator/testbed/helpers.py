# helpers.py
import os
import re
import math
import csv
import time
import datetime
import threading
import random

import layout

# =========================
# Folder layout + events log
# =========================
def create_experiment_folders(base_folder="network_data", script_path=None):
    if script_path is None:
        script_dir = os.getcwd()
    else:
        script_dir = os.path.dirname(os.path.abspath(script_path))
    timestamp = datetime.datetime.now().strftime("%Y-%m-%d-%H-%M-%S")
    # DTNET_DATA_DIR (optional) relocates all data folders (network_data,
    # snapshots_trimmed, ...) outside the code tree. Default: next to the code.
    data_root = os.environ.get("DTNET_DATA_DIR", script_dir)
    experiment_dir = os.path.join(data_root, base_folder, timestamp)
    lp = layout.make_dirs(experiment_dir)          # setup/, clean/<kind>/, raw/<kind>/ (layout.py)
    events_file = lp["events"]
    if not os.path.exists(events_file) or os.path.getsize(events_file) == 0:
        with open(events_file, "w") as f:
            f.write("ts_ms,event_type,details\n")
    return {
        "experiment_dir": experiment_dir,
        "raw_dir": lp["interfaces_raw"],
        "clean_dir": lp["interfaces_clean"],
        "pid_dir": lp["pids"],
        "traffic_dir": lp["bulk_raw"],
        "traffic_clean_dir": lp["bulk_clean"],
        "links_file": lp["interfaces"],
        "traffic_plan_file": os.path.join(lp["bulk_raw"], "traffic_plan.txt"),
        "events_file": events_file,
        "tcp_dir": lp["transport_raw"],
        "tcp_clean_dir": lp["transport_clean"],
        "gaming_dir": lp["gaming_raw"],
        "gaming_clean_dir": lp["gaming_clean"],
        "path_dir": lp["paths_raw"],
        "path_clean_dir": lp["paths_clean"],
        "video_dir": lp["video_raw"],
        "video_clean_dir": lp["video_clean"],
        "congestion_dir": lp["congestion_raw"],
        "layout": lp,
    }

def _now_ms() -> int:
    return int(time.time() * 1000)

def log_event(events_file: str, event_type: str, details: str):
    ts = _now_ms()
    with open(events_file, "a") as f:
        details = details.replace("\n", " ").replace("\r", " ")
        f.write(f"{ts},{event_type},{details}\n")

# =========================
# Link cut/restore wrappers (IPMininet-native)
# =========================
# Mininet's node.cmd() is not thread-safe (it polls the node's shell); two
# fault threads touching the same node at the same instant collide with
# "concurrent poll() invocation" / AssertionError. Every node command issued
# from a fault thread goes through this lock. The commands take milliseconds,
# so simultaneous faults still land within a few ms of each other.
FAULT_CMD_LOCK = threading.RLock()


def node_cmd(node, cmd: str) -> str:
    with FAULT_CMD_LOCK:
        return node.cmd(cmd)


def cut_link(net, node1: str, node2: str, events_file: str):
    failure_plan = [(node1, node2)]
    log_event(events_file, "link_cut_request", f"{node1}<->{node2}")  # no commas: keeps the CSV row intact
    try:
        with FAULT_CMD_LOCK:
            interfaces_down = net.runFailurePlan(failure_plan)
    except Exception as e:
        log_event(events_file, "link_cut_error", f"{node1}<->{node2};err={repr(e)}")
        raise RuntimeError(f"cut_link {node1}<->{node2}: {e!r}") from e
    if not interfaces_down:
        log_event(events_file, "link_cut_empty", f"{node1}<->{node2};no_intfs_returned")
        raise RuntimeError(f"cut_link {node1}<->{node2}: no interfaces returned")
    details = ";".join([f"{i.node.name}:{i.name}" for i in interfaces_down])
    log_event(events_file, "link_cut_done", f"{node1}<->{node2};downed={details}")
    return interfaces_down

def restore_intfs(net, interfaces_down, events_file: str):
    if not interfaces_down:
        log_event(events_file, "link_restore_skip", "interfaces_down=[]")
        return
    details = ";".join([f"{i.node.name}:{i.name}" for i in interfaces_down])
    log_event(events_file, "link_restore_request", f"intfs={details}")
    try:
        with FAULT_CMD_LOCK:
            net.restoreIntfs(interfaces_down)
    except Exception as e:
        log_event(events_file, "link_restore_error", f"err={repr(e)};intfs={details}")
        raise RuntimeError(f"restore_intfs {details}: {e!r}") from e
    log_event(events_file, "link_restore_done", f"intfs={details}")


# =========================
# Router cut/restore (all links of one router)
# =========================
def hosts_of(net, router: str):
    """Names of the hosts attached to `router`, sorted (h_<router>_1, h_<router>_2, ...)."""
    return [n for n in router_neighbors(net, router) if n.startswith("h_")]


def router_neighbors(net, router: str):
    """Names of every node directly linked to `router` (routers and its h_* hosts)."""
    out = set()
    for link in net.links:
        a, b = link.intf1.node.name, link.intf2.node.name
        if a == router:
            out.add(b)
        elif b == router:
            out.add(a)
    return sorted(out)


def cut_router(net, router: str, events_file: str, include_hosts: bool = True):
    """
    Emulate a router crash: bring down every interface on every link attached
    to `router`. Neighbours see carrier loss immediately, so OSPF drops the
    adjacencies at once instead of waiting for the dead interval. With
    include_hosts the router's own h_* hosts lose their uplinks too (as they
    would in a real crash). Returns the downed interfaces for restore_intfs().
    """
    neighbors = router_neighbors(net, router)
    if not include_hosts:
        neighbors = [n for n in neighbors if not n.startswith("h_")]
    plan = [(router, n) for n in neighbors]
    log_event(events_file, "router_cut_request", f"{router};neighbors={' '.join(neighbors)}")
    try:
        with FAULT_CMD_LOCK:
            interfaces_down = net.runFailurePlan(plan)
    except Exception as e:
        log_event(events_file, "router_cut_error", f"{router};err={repr(e)}")
        raise RuntimeError(f"cut_router {router}: {e!r}") from e
    if not interfaces_down:
        log_event(events_file, "router_cut_empty", f"{router};no_intfs_returned")
        raise RuntimeError(f"cut_router {router}: no interfaces returned")
    details = ";".join([f"{i.node.name}:{i.name}" for i in interfaces_down])
    log_event(events_file, "router_cut_done", f"{router};downed={details}")
    return interfaces_down


# =========================
# Forwarding paths (which links carry which flows)
# =========================
_RE_ROUTE_DEV = re.compile(r"\bdev (\S+)")


def route_line(node, dst_ip: str, src_ip: str = None, in_intf: str = None) -> str:
    """
    The `ip route get dst_ip` result line for `dst_ip` (e.g. "10.0.0.5 via
    192.168.1.2 dev h_2-eth0 src ..."), or "" if none. Only the line that
    starts with dst_ip is trusted: node.cmd() shares the node's shell with
    background loggers whose output can interleave.

    With src_ip and in_intf the kernel is asked how it forwards a packet
    from src_ip that arrived on in_intf. Where a router has several
    equal-cost next hops it picks one by hashing the packet's source and
    destination address, so a lookup without them can name a next hop the
    flow never uses.
    """
    how = f" from {src_ip} iif {in_intf}" if src_ip and in_intf else ""
    out = node_cmd(node, f"ip route get {dst_ip}{how}") or ""
    for line in out.splitlines():
        line = line.strip()
        if line.startswith(dst_ip) and " dev " in line:
            return line
    return ""


def path_links(net, src_host: str, dst_ip: str, max_hops: int = 40):
    """
    The links a flow from `src_host` to `dst_ip` traverses right now, as an
    ordered list of (node1, node2) pairs. The forwarding tables are followed
    hop by hop, and every router is asked about a packet with the flow's own
    source address arriving on the link it really arrives on, so the answer
    is the next hop this flow gets, also where equal-cost paths exist.
    Stops at the node that owns dst_ip. Returns [] if the walk fails.
    """
    links, node = [], net[src_host]
    src_ip, in_intf = node.IP(), None
    for _ in range(max_hops):
        if dst_ip in (i.IP() for i in node.intfList()):
            return links
        line = route_line(node, dst_ip, src_ip, in_intf) if in_intf else route_line(node, dst_ip)
        if not line and in_intf:
            line = route_line(node, dst_ip)        # lookup refused (e.g. strict reverse-path filter): plain lookup
        m = _RE_ROUTE_DEV.search(line)
        if not m or m.group(1) == "lo":
            return []
        intf = node.intf(m.group(1))
        link = getattr(intf, "link", None)
        if link is None:
            return []
        far = link.intf2 if link.intf1.node is node else link.intf1
        links.append((node.name, far.node.name))
        node, in_intf = far.node, far.name
    return []


def make_flow(net, client: str, server: str, app: str, proto: str = "tcp", port=None, sender: str = None):
    """
    One application flow, as written to flows.csv. `sender` is the host the
    data comes from: the server for every traffic type (bulk transfer, video
    and gaming all flow server -> client), unless stated otherwise.
    """
    sender = sender or server
    receiver = client if sender == server else server
    return {"client": client, "app": app, "server": server,
            "client_ip": net[client].IP(), "server_ip": net[server].IP(),
            "sender": sender, "receiver": receiver, "receiver_ip": net[receiver].IP(),
            "proto": proto, "port": "" if port is None else port}


FLOW_FIELDS = ["client", "app", "server", "client_ip", "server_ip", "sender", "receiver", "receiver_ip",
               "proto", "port"]


def write_flows(path: str, flows):
    """flows.csv: who talks to whom and which end sends the data. trim_snapshots.py and the viewer read it."""
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FLOW_FIELDS)
        w.writeheader()
        for fl in flows:
            w.writerow({k: fl.get(k, "") for k in FLOW_FIELDS})


def flow_paths(net, flows):
    """{client: [node, node, ...]} from the sender to the receiver of each flow, as forwarded right now ([] if unknown)."""
    out = {}
    for fl in flows:
        if fl["sender"] not in net:
            continue
        links = path_links(net, fl["sender"], fl["receiver_ip"])
        out[fl["client"]] = [links[0][0]] + [b for _, b in links] if links else []
    return out


def links_on_paths(net, flows, routers_only: bool = True, paths: dict = None):
    """
    {(node1, node2): flow_count} over the data path (sender -> receiver) of
    every flow in `flows` (make_flow dicts), with each link keyed in
    sorted-name order. With routers_only, host uplinks are left out.
    `paths` takes a flow_paths() result to avoid walking twice.
    """
    counts = {}
    for nodes in (paths if paths is not None else flow_paths(net, flows)).values():
        for a, b in zip(nodes, nodes[1:]):
            if routers_only and (a.startswith("h_") or b.startswith("h_")):
                continue
            key = tuple(sorted((a, b)))
            counts[key] = counts.get(key, 0) + 1
    return counts


# =========================
# Scheduled faults (non-blocking)
# =========================
class ScheduledFault:
    """
    Handle returned by every schedule_*_fault().

      fault.wait()        block until the fault has run (apply + revert)
      fault.cancel()      abort; if the fault is currently active it is reverted first
      fault.is_active     True between apply and revert   (alias: is_down)
      fault.done          True once reverted (or cancelled before apply)
      fault.state         whatever apply returned (interfaces, netem bases, pids, ...)
      fault.params        the fault's own parameters (loss_pct, up_s, ...)

    Inside apply functions:
      fault.sleep(s)      cancellable sleep -> True if cancelled
      fault.remaining()   seconds until the scheduled revert
    """
    def __init__(self, kind: str, target: str, start_s: float, duration_s: float,
                 params: dict = None):
        self.kind, self.target = kind, target
        self.start_s, self.duration_s = start_s, duration_s
        self.params = dict(params or {})
        self.state = None
        self.interfaces_down = []
        self.is_active = False
        # filled in by the scheduler thread (epoch ms, same clock as events.csv)
        self.scheduled_at_ms = None
        self.applied_at_ms = None
        self.reverted_at_ms = None
        self.apply_error = None
        self.revert_error = None
        self._cancel = threading.Event()
        self._done = threading.Event()
        self._thread: threading.Thread = None
        self._deadline = None

    # alias kept for the link/router faults
    @property
    def is_down(self) -> bool:
        return self.is_active

    @property
    def done(self) -> bool:
        return self._done.is_set()

    @property
    def cancelled(self) -> bool:
        return self._cancel.is_set()

    def wait(self, timeout: float = None) -> bool:
        return self._done.wait(timeout)

    def timeline(self) -> dict:
        """Planned vs actual timing, for the run manifest."""
        def rel(ts):
            return None if ts is None or self.scheduled_at_ms is None else round((ts - self.scheduled_at_ms) / 1000, 2)
        return {
            "scheduled_at_ms": self.scheduled_at_ms,
            "applied_at_ms": self.applied_at_ms,
            "reverted_at_ms": self.reverted_at_ms,
            "applied_at_s": rel(self.applied_at_ms),
            "reverted_at_s": rel(self.reverted_at_ms),
            "cancelled": self.cancelled,
            "apply_error": self.apply_error,
            "revert_error": self.revert_error,
        }

    def cancel(self):
        self._cancel.set()
        if self._thread is not None:
            self._thread.join(timeout=15)

    def sleep(self, seconds: float) -> bool:
        """Cancellable sleep; returns True if the fault was cancelled meanwhile."""
        return self._cancel.wait(max(0.0, seconds))

    def remaining(self) -> float:
        """Seconds until the scheduled revert (0 once past it)."""
        if self._deadline is None:
            return self.duration_s
        return max(0.0, self._deadline - time.monotonic())

    def __repr__(self):
        extra = "".join(f", {k}={v}" for k, v in self.params.items())
        return (f"{self.kind.capitalize()}Fault({self.target}, "
                f"start={self.start_s}s, duration={self.duration_s}s{extra})")


LinkFault = ScheduledFault   # backwards-compatible name


def _params_str(params: dict) -> str:
    """k=v;k=v with no commas, so it fits in one events.csv cell."""
    return ";".join(f"{k}={str(v).replace(',', ' ')}" for k, v in params.items())


def _start_fault(fault: ScheduledFault, apply_fn, revert_fn, events_file: str) -> ScheduledFault:
    """
    Run apply_fn(fault) start_s seconds from now and revert_fn(fault, state) at
    start_s + duration_s (an absolute deadline: an apply that takes time, e.g.
    a delay ramp or a flap loop, does not push the revert later). Cancelling
    during the active window reverts immediately. All in a daemon thread.
    """
    if fault.start_s < 0 or fault.duration_s <= 0:
        raise ValueError("fault: start_s must be >= 0 and duration_s > 0")
    kind, target = fault.kind, fault.target
    detail = f"{target};start={fault.start_s}s;duration={fault.duration_s}s"
    if fault.params:
        detail += ";" + _params_str(fault.params)
    log_event(events_file, f"{kind}_fault_scheduled", detail)
    fault.scheduled_at_ms = _now_ms()

    t0 = time.monotonic()
    fault._deadline = t0 + fault.start_s + fault.duration_s

    def _run():
        try:
            if fault._cancel.wait(fault.start_s):
                log_event(events_file, f"{kind}_fault_cancelled", f"{target};before_apply")
                return
            fault.is_active = True
            fault.applied_at_ms = _now_ms()
            try:
                fault.state = apply_fn(fault)
            except Exception as e:
                fault.apply_error = repr(e)
                log_event(events_file, f"{kind}_apply_error", f"{target};err={repr(e)}")
                fault.state = None
            fault._cancel.wait(fault.remaining())        # revert on deadline *or* cancel
            try:
                revert_fn(fault, fault.state)
            except Exception as e:
                fault.revert_error = repr(e)
                log_event(events_file, f"{kind}_revert_error", f"{target};err={repr(e)}")
            fault.reverted_at_ms = _now_ms()
            fault.is_active = False
        finally:
            fault._done.set()

    fault._thread = threading.Thread(target=_run, daemon=True, name=repr(fault))
    fault._thread.start()
    return fault


def _require_link(net, node1: str, node2: str, who: str):
    for n in (node1, node2):
        if n not in net:
            raise ValueError(f"{who}: node {n!r} not in network")
    if not net[node1].connectionsTo(net[node2]):
        raise ValueError(f"{who}: no link between {node1!r} and {node2!r}")


def link_intfs(net, node1: str, node2: str, direction: str = "both"):
    """
    The interfaces of link node1<->node2 that carry traffic in `direction`,
    as [(node, intf_name), ...]. tc shaping is egress-only, so:
      "both"             -> both ends
      f"{node1}->{node2}" -> node1's interface (its egress towards node2)
      f"{node2}->{node1}" -> node2's interface
    """
    pairs = net[node1].connectionsTo(net[node2])      # [(intf_on_node1, intf_on_node2), ...]
    fwd, rev = f"{node1}->{node2}", f"{node2}->{node1}"
    if direction == "both":
        return [(net[node1], i1.name) for i1, _ in pairs] + [(net[node2], i2.name) for _, i2 in pairs]
    if direction == fwd:
        return [(net[node1], i1.name) for i1, _ in pairs]
    if direction == rev:
        return [(net[node2], i2.name) for _, i2 in pairs]
    raise ValueError(f"direction must be 'both', {fwd!r} or {rev!r}, got {direction!r}")


def _intfs_str(targets) -> str:
    return ";".join(f"{node.name}:{intf}" for node, intf in targets)


# ---------- link cut ----------

def schedule_link_fault(net, node1: str, node2: str, start_s: float, duration_s: float,
                        events_file: str) -> ScheduledFault:
    """
    Cut the link node1<->node2 `start_s` seconds from now, restore it
    `duration_s` seconds later. Returns immediately; the fault runs in a
    daemon thread. Timestamps of the actual cut/restore land in events.csv.

    Raises ValueError up front if the nodes do not exist or are not adjacent,
    so a typo fails at schedule time instead of silently logging
    link_cut_empty halfway through the run.
    """
    _require_link(net, node1, node2, "schedule_link_fault")
    fault = ScheduledFault("link", f"{node1}<->{node2}", start_s, duration_s)

    def apply(f):
        f.interfaces_down = cut_link(net, node1, node2, events_file)
        return f.interfaces_down

    def revert(f, intfs):
        restore_intfs(net, intfs, events_file)
        f.interfaces_down = []

    return _start_fault(fault, apply, revert, events_file)


# ---------- router kill ----------

def schedule_router_fault(net, router: str, start_s: float, duration_s: float,
                          events_file: str, include_hosts: bool = True) -> ScheduledFault:
    """
    Kill `router` `start_s` seconds from now (down all its links, see
    cut_router) and bring it back `duration_s` seconds later. Returns
    immediately; same handle/semantics as schedule_link_fault.

    Raises ValueError up front if the router does not exist or has no links.
    """
    if router not in net:
        raise ValueError(f"schedule_router_fault: node {router!r} not in network")
    if not router_neighbors(net, router):
        raise ValueError(f"schedule_router_fault: {router!r} has no links")
    fault = ScheduledFault("router", router, start_s, duration_s)

    def apply(f):
        f.interfaces_down = cut_router(net, router, events_file, include_hosts)
        return f.interfaces_down

    def revert(f, intfs):
        restore_intfs(net, intfs, events_file)
        f.interfaces_down = []

    return _start_fault(fault, apply, revert, events_file)


# ---------- OSPF control-plane protection ----------

OSPF_CLASS = "5:2"           # htb class for IP protocol 89 on router-router interfaces
OSPF_NETEM_HANDLE = "30:"    # its leaf: netem with the link's base delay
OSPF_RATE_KBIT = 512


def protect_ospf(net):
    """
    Give OSPF (IP protocol 89) its own HTB class and queue on every
    router-to-router interface. ipmininet runs OSPF with 200 ms hellos and a
    1 s dead interval; a saturated data queue (1000 packets ~ 1 s at 12 Mbit/s,
    plus drops) otherwise kills adjacencies and the routes oscillate every few
    seconds during a congestion fault. Real routers queue the control plane
    separately for the same reason.

    tc tree afterwards:  htb 5: -> class 5:1 (data) -> netem 10: [-> aqm 20:]
                                -> class 5:2 (ospf) -> netem 30:
    plus a u32 filter on 5: steering proto 89 to 5:2. The data path is
    untouched, so faults, AQMs and the tc logs keep working on 5:1 / 10:.
    Returns {router: [intf, ...]}; raises RuntimeError if tc refuses.
    """
    routers = set(net.routers)
    done = {}
    for r in net.routers:
        for intf in r.intfList():
            link = getattr(intf, "link", None)
            if link is None:
                continue
            peer = link.intf2 if link.intf1 is intf else link.intf1
            if peer.node not in routers:
                continue                      # host uplink: carries no OSPF
            name = intf.name
            ceil = htb_rate_mbps(r, name)
            base = netem_read(r, name)
            cmds = [
                f"tc class add dev {name} parent 5: classid {OSPF_CLASS} htb "
                f"rate {OSPF_RATE_KBIT}kbit ceil {ceil:.3f}Mbit prio 0",
                f"tc qdisc add dev {name} parent {OSPF_CLASS} handle {OSPF_NETEM_HANDLE} "
                f"netem delay {base['delay_ms']:.3f}ms limit 100",
                f"tc filter add dev {name} parent 5: protocol ip prio 1 u32 "
                f"match ip protocol 89 0xff flowid {OSPF_CLASS}",
            ]
            for cmd in cmds:
                out = node_cmd(r, cmd)
                if out and out.strip():
                    raise RuntimeError(f"protect_ospf: {r.name}:{name}: {out.strip()} (cmd: {cmd})")
            done.setdefault(r.name, []).append(name)
    n = sum(len(v) for v in done.values())
    print(f"\nOSPF priority class {OSPF_CLASS} installed on {n} router interfaces")
    return done


# ---------- netem helpers (loss / delay faults) ----------

_RE_NETEM_QDISC = re.compile(r"^qdisc netem (\S+) parent (\S+) (.*)$", re.M)
_RE_NETEM_DELAY2 = re.compile(r"delay ([0-9.]+)(us|ms|s)(?:\s+([0-9.]+)(us|ms|s))?")
_RE_NETEM_LIMIT = re.compile(r"limit (\d+)")
_RE_HTB_RATE = re.compile(r"class htb 5:1 .*?\brate (\d+(?:\.\d+)?)([KMG]?)bit")


def _to_ms(val: str, unit: str) -> float:
    return float(val) * {"us": 0.001, "ms": 1.0, "s": 1000.0}[unit]


def netem_read(node, intf: str) -> dict:
    """
    The live netem parameters on `intf`: handle, parent, delay_ms, jitter_ms,
    limit and the raw parameter string. Every link in the testbed has exactly
    one data-path netem (handle 10: under htb class 5:1; the OSPF class 5:2 has
    its own netem which is ignored here); raises if none is found.
    """
    out = node_cmd(node, f"tc qdisc show dev {intf}")
    ms = [m for m in _RE_NETEM_QDISC.finditer(out or "") if m.group(2) != OSPF_CLASS]
    if not ms:
        raise RuntimeError(f"netem_read: no netem qdisc on {node.name}:{intf}: {out!r}")
    m = ms[0]
    handle, parent, rest = m.group(1), m.group(2), m.group(3).strip()
    d = _RE_NETEM_DELAY2.search(rest)
    lim = _RE_NETEM_LIMIT.search(rest)
    return {
        "handle": handle, "parent": parent, "raw": rest,
        "delay_ms": _to_ms(d.group(1), d.group(2)) if d else 0.0,
        "jitter_ms": _to_ms(d.group(3), d.group(4)) if (d and d.group(3)) else 0.0,
        "limit": int(lim.group(1)) if lim else 1000,
    }


def netem_set(node, intf: str, base: dict, delay_ms: float = None, jitter_ms: float = None,
              limit: int = None, extra: str = "") -> str:
    """
    Replace the netem parameters on `intf` in place (tc qdisc change), keeping
    the handle/parent from `base` so any codel/red child stays attached.
    Unspecified values fall back to `base`. Returns the resulting raw netem
    parameter string as tc reports it.
    """
    delay_ms = base["delay_ms"] if delay_ms is None else delay_ms
    jitter_ms = base["jitter_ms"] if jitter_ms is None else jitter_ms
    limit = base["limit"] if limit is None else limit
    clause = f"delay {delay_ms:.3f}ms"
    if jitter_ms and jitter_ms > 0:
        clause += f" {jitter_ms:.3f}ms"
    clause += f" limit {int(limit)}"
    if extra:
        clause += " " + extra.strip()
    cmd = (f"tc qdisc change dev {intf} parent {base['parent']} handle {base['handle']} "
           f"netem {clause}")
    out = node_cmd(node, cmd)
    if out and out.strip():
        raise RuntimeError(f"netem_set failed on {node.name}:{intf}: {out.strip()} (cmd: {cmd})")
    return netem_read(node, intf)["raw"]


def netem_restore(node, intf: str, base: dict) -> str:
    """Put the netem on `intf` back to `base` (as read by netem_read)."""
    return netem_set(node, intf, base)


def set_queue_packets(net, packets: int) -> int:
    """
    Packet limit of the data queue (netem 10:) on every router interface, towards
    routers and towards hosts. The limit covers the packets netem holds and those
    in the AQM under it. Host interfaces and the OSPF queue keep theirs. Returns
    the number of interfaces set.
    """
    if int(packets) != packets or packets < 1:
        raise ValueError("queue_packets must be an integer >= 1")
    n = 0
    for r in net.routers:
        for intf in r.intfList():
            if intf.name == "lo" or getattr(intf, "link", None) is None:
                continue
            netem_set(r, intf.name, netem_read(r, intf.name), limit=int(packets))
            n += 1
    print(f"Queue limit {int(packets)} packets on {n} router interfaces")
    return n



def htb_rate_mbps(node, intf: str) -> float:
    """The HTB class rate (link bandwidth) configured on `intf`, in Mbit/s."""
    out = node_cmd(node, f"tc class show dev {intf}") or ""
    m = _RE_HTB_RATE.search(out)
    if not m:
        raise RuntimeError(f"htb_rate_mbps: no htb class on {node.name}:{intf}: {out!r}")
    val, unit = float(m.group(1)), m.group(2)
    return val * {"": 1e-6, "K": 1e-3, "M": 1.0, "G": 1e3}[unit]


def gemodel_params(loss_pct: float, burst_len: float):
    """
    Gilbert-Elliott parameters (as percentages for tc) that give a mean loss
    of `loss_pct` in bursts averaging `burst_len` packets. The bad state drops
    everything, the good state nothing:
        r = 1 / burst_len              (chance per packet of leaving the bad state)
        p = r * L / (1 - L)            (chance per packet of entering it)
    """
    if not (0 < loss_pct < 100):
        raise ValueError("loss_pct must be in (0, 100)")
    if burst_len < 1:
        raise ValueError("burst_len must be >= 1")
    L = loss_pct / 100.0
    r = 1.0 / burst_len
    p = r * L / (1.0 - L)
    if p > 1.0:
        raise ValueError(f"loss_pct {loss_pct} with burst_len {burst_len} needs p = {p:.2f} > 1; "
                         f"max loss for this burst length is {100 * burst_len / (1 + burst_len):.1f} %")
    return round(p * 100, 4), round(r * 100, 4)


# ---------- loss burst ----------

def schedule_loss_fault(net, node1: str, node2: str, start_s: float, duration_s: float,
                        events_file: str, loss_pct: float = 3.0, burst_len: float = 8,
                        direction: str = "both") -> ScheduledFault:
    """
    Bursty packet loss on link node1<->node2 (a degrading optic / bad cable):
    netem Gilbert-Elliott loss with mean `loss_pct` percent in bursts of
    about `burst_len` packets, applied `start_s` seconds from now for
    `duration_s` seconds. `direction` is "both", "node1->node2" or
    "node2->node1" (tc is egress-only; one direction = one end's interface).
    The link's own delay/limit and any AQM child are preserved and restored.
    """
    _require_link(net, node1, node2, "schedule_loss_fault")
    targets = link_intfs(net, node1, node2, direction)
    p, r = gemodel_params(loss_pct, burst_len)
    fault = ScheduledFault("loss", f"{node1}<->{node2}", start_s, duration_s,
                           {"loss_pct": loss_pct, "burst_len": burst_len, "direction": direction})
    extra = f"loss gemodel {p}% {r}% 100% 0%"

    def apply(f):
        bases, lines = [], []
        for node, intf in targets:
            base = netem_read(node, intf)
            raw = netem_set(node, intf, base, extra=extra)
            bases.append((node, intf, base))
            lines.append(f"{node.name}:{intf}=[{raw}]")
        log_event(events_file, "loss_apply_done",
                  f"{f.target};gemodel p={p}% r={r}%;" + ";".join(lines))
        return bases

    def revert(f, bases):
        lines = []
        for node, intf, base in (bases or []):
            raw = netem_restore(node, intf, base)
            lines.append(f"{node.name}:{intf}=[{raw}]")
        log_event(events_file, "loss_revert_done", f"{f.target};" + ";".join(lines))

    return _start_fault(fault, apply, revert, events_file)


# ---------- latency spike ----------

def schedule_delay_fault(net, node1: str, node2: str, start_s: float, duration_s: float,
                         events_file: str, extra_delay_ms: float = 100.0, jitter_ms: float = 0.0,
                         ramp_s: float = 0.0, queue_limit: int = None,
                         direction: str = "both") -> ScheduledFault:
    """
    Latency spike on link node1<->node2: netem delay raised by `extra_delay_ms`
    (plus optional `jitter_ms`) on top of the link's base delay, `start_s`
    seconds from now for `duration_s` seconds. With `ramp_s` > 0 the delay
    climbs linearly over that many seconds (0.5 s steps) instead of stepping;
    the revert still happens at start_s + duration_s. `queue_limit` replaces
    netem's packet limit for the window (smaller = bufferbloat turns into
    drops); None keeps the link's own. Base settings and AQM child preserved.
    """
    _require_link(net, node1, node2, "schedule_delay_fault")
    if extra_delay_ms <= 0:
        raise ValueError("extra_delay_ms must be > 0")
    targets = link_intfs(net, node1, node2, direction)
    params = {"extra_delay_ms": extra_delay_ms, "jitter_ms": jitter_ms,
              "ramp_s": ramp_s, "direction": direction}
    if queue_limit is not None:
        params["queue_limit"] = queue_limit
    fault = ScheduledFault("delay", f"{node1}<->{node2}", start_s, duration_s, params)

    def apply(f):
        bases = [(node, intf, netem_read(node, intf)) for node, intf in targets]
        steps = max(1, int(round(ramp_s / 0.5))) if ramp_s > 0 else 1
        if steps > 1:
            log_event(events_file, "delay_ramp_start", f"{f.target};steps={steps};ramp_s={ramp_s}")
        lines = []
        for i in range(1, steps + 1):
            frac = i / steps
            lines = []
            for node, intf, base in bases:
                raw = netem_set(node, intf, base,
                                delay_ms=base["delay_ms"] + extra_delay_ms * frac,
                                jitter_ms=base["jitter_ms"] + jitter_ms * frac,
                                limit=queue_limit)
                lines.append(f"{node.name}:{intf}=[{raw}]")
            if i < steps and f.sleep(ramp_s / steps):
                break
        log_event(events_file, "delay_apply_done", f"{f.target};" + ";".join(lines))
        return bases

    def revert(f, bases):
        lines = []
        for node, intf, base in (bases or []):
            raw = netem_restore(node, intf, base)
            lines.append(f"{node.name}:{intf}=[{raw}]")
        log_event(events_file, "delay_revert_done", f"{f.target};" + ";".join(lines))

    return _start_fault(fault, apply, revert, events_file)


# ---------- link flap ----------

def schedule_flap_fault(net, node1: str, node2: str, start_s: float, duration_s: float,
                        events_file: str, down_s: float = 2.0, up_s: float = 4.0,
                        jitter: float = 0.3, seed: int = None) -> ScheduledFault:
    """
    Flapping link node1<->node2 (unstable transceiver): from `start_s` on,
    repeatedly cut the link for ~`down_s` and restore it for ~`up_s`, each
    interval randomised by +-`jitter` (fraction), until `duration_s` has
    elapsed. Always ends with the link up. Every transition is logged as
    link_cut_done / link_restore_done; flap_fault_done reports the cycle count.
    `seed` makes the jitter reproducible.
    """
    _require_link(net, node1, node2, "schedule_flap_fault")
    if down_s <= 0 or up_s <= 0 or not (0 <= jitter < 1):
        raise ValueError("down_s/up_s must be > 0 and 0 <= jitter < 1")
    fault = ScheduledFault("flap", f"{node1}<->{node2}", start_s, duration_s,
                           {"down_s": down_s, "up_s": up_s, "jitter": jitter})
    rnd = random.Random(seed)

    def jit(x):
        return x * (1 + rnd.uniform(-jitter, jitter))

    def apply(f):
        cycles = 0
        while not f.cancelled and f.remaining() > 0.5:
            f.interfaces_down = cut_link(net, node1, node2, events_file)
            cycles += 1
            f.sleep(min(jit(down_s), f.remaining()))
            restore_intfs(net, f.interfaces_down, events_file)
            f.interfaces_down = []
            if f.cancelled:
                break
            up = jit(up_s)
            if f.remaining() <= up + 0.5:          # not enough time for another cycle
                break
            f.sleep(up)
        return cycles

    def revert(f, cycles):
        if f.interfaces_down:                      # only if apply was interrupted mid-cut
            restore_intfs(net, f.interfaces_down, events_file)
            f.interfaces_down = []
        log_event(events_file, "flap_fault_done", f"{f.target};cycles={cycles}")

    return _start_fault(fault, apply, revert, events_file)


# ---------- congestion surge ----------

def schedule_congestion_fault(net, node1: str, node2: str, start_s: float, duration_s: float,
                              events_file: str, overload: float = 1.5, n_flows: int = 4,
                              proto: str = "udp", direction: str = "both",
                              port: int = 5201, log_dir: str = None,
                              surge_hosts=None) -> ScheduledFault:
    """
    Congestion surge on link node1<->node2 (flash crowd / backup job / flood):
    one host on each end blasts iperf traffic at the other across the link for
    `duration_s` seconds, starting `start_s` from now. surge_hosts = (host on
    node1, host on node2) names them; without it the first host found on each
    router is used. Offered load is `overload` x the link's HTB rate, split over
    `n_flows` parallel flows. proto "udp" never backs off (true saturation);
    "tcp" models many well-behaved users. `direction` as in the other link
    faults. Surge iperf logs go to `log_dir` (default raw/congestion/ of the run folder).
    The route from each source is checked with `ip route get` and logged, so
    the event record shows the surge really crossed the link.
    """
    _require_link(net, node1, node2, "schedule_congestion_fault")
    if proto not in ("udp", "tcp"):
        raise ValueError("proto must be 'udp' or 'tcp'")
    if overload <= 0 or n_flows < 1:
        raise ValueError("overload must be > 0 and n_flows >= 1")
    if surge_hosts is None:
        surge_hosts = []
        for r in (node1, node2):
            on_it = hosts_of(net, r)
            if not on_it:
                raise ValueError(f"schedule_congestion_fault: router {r} has no host to send the surge from")
            surge_hosts.append(on_it[0])
    if len(surge_hosts) != 2:
        raise ValueError("schedule_congestion_fault: surge_hosts must name two hosts, one on each end of the link")
    h1, h2 = surge_hosts
    for h, r in ((h1, node1), (h2, node2)):
        if h not in net:
            raise ValueError(f"schedule_congestion_fault: host {h!r} not in network")
        if h not in hosts_of(net, r):
            raise ValueError(f"schedule_congestion_fault: host {h} is not attached to router {r} "
                             f"(hosts there: {hosts_of(net, r) or 'none'})")
    fwd, rev = f"{node1}->{node2}", f"{node2}->{node1}"
    if direction == "both":
        pairs = [(h1, h2), (h2, h1)]
    elif direction == fwd:
        pairs = [(h1, h2)]
    elif direction == rev:
        pairs = [(h2, h1)]
    else:
        raise ValueError(f"direction must be 'both', {fwd!r} or {rev!r}")
    if log_dir is None:
        log_dir = layout.run_paths(os.path.dirname(os.path.dirname(os.path.abspath(events_file))))["congestion_raw"]
    fault = ScheduledFault("congestion", f"{node1}<->{node2}", start_s, duration_s,
                           {"overload": overload, "n_flows": n_flows, "proto": proto,
                            "direction": direction, "surge_hosts": f"{h1} {h2}"})

    def apply(f):
        os.makedirs(log_dir, exist_ok=True)
        with FAULT_CMD_LOCK:
            (i1, i2), = net[node1].connectionsTo(net[node2])[:1]
        bw = htb_rate_mbps(net[node1], i1.name)
        per_flow = overload * bw / n_flows
        t_run = max(1, int(round(f.remaining())))
        pids, notes = [], []
        for src_name, dst_name in pairs:
            src, dst = net[src_name], net[dst_name]
            dst_ip = dst.IP()
            route = (route_line(src, dst_ip) or "?").split(" src ")[0].replace(",", " ")
            slog = os.path.join(log_dir, f"{dst_name}_surge_server.log")
            clog = os.path.join(log_dir, f"{src_name}_surge_client.log")
            u = "-u " if proto == "udp" else ""
            spid = (node_cmd(dst, f"iperf -s {u}-p {port} > '{slog}' 2>&1 & echo $!").split() or ["?"])[-1]
            b = f"-b {per_flow:.2f}M " if proto == "udp" else ""
            cpid = (node_cmd(src, f"iperf -c {dst_ip} {u}{b}-P {n_flows} -t {t_run} -p {port} "
                            f"-l 1400 -i 1 > '{clog}' 2>&1 & echo $!").split() or ["?"])[-1]
            pids.append((dst, spid, src, cpid))
            notes.append(f"{src_name}->{dst_name}({dst_ip}) pid={cpid} route=[{route}]")
        log_event(events_file, "congestion_apply_done",
                  f"{f.target};link_bw={bw:.1f}Mbps;offered={overload * bw:.1f}Mbps "
                  f"({n_flows}x{per_flow:.2f}Mbps {proto});" + ";".join(notes))
        return pids

    def revert(f, pids):
        for dst, spid, src, cpid in (pids or []):
            node_cmd(src, f"kill {cpid} 2>/dev/null; pkill -f 'iperf -c .* -p {port}' 2>/dev/null")
            node_cmd(dst, f"kill {spid} 2>/dev/null")
        log_event(events_file, "congestion_revert_done", f"{f.target};flows_killed={len(pids or [])}")

    return _start_fault(fault, apply, revert, events_file)


# =========================
# Interface logger (tc text logs)
# =========================
def gather_interface_metrics(net, interval: float, raw_dir: str, pid_dir: str):
    print(f"Starting interface metrics collection (interval={interval}s)...")
    for node in net.values():
        interfaces = [intf.name for intf in node.intfList() if intf.name != "lo"]
        for interface in interfaces:
            out = os.path.join(raw_dir, f"{interface}.log")
            pidfile = os.path.join(pid_dir, f"tc_{interface}.pid")
            cmd = (
                "sh -lc '"
                f"( while true; do "
                f"    sleep {interval}; "
                f"    echo \"$(date +%s%3N)\"; "
                f"    tc -s -d qdisc show dev {interface}; "
                f"    tc -s -d class show dev {interface}; "
                f"    echo \"\"; "
                f"  done > \"{out}\" ) & "
                f"echo $! > \"{pidfile}\""
                "'"
            )
            node.cmd(cmd)
    print(f"Raw logs -> {raw_dir}")

def stop_interface_metrics(net, pid_dir: str):
    if not os.path.isdir(pid_dir):
        return
    print("\nStopping interface metrics collection...")
    iface_to_node = {}
    for n in net.values():
        for intf in n.intfList():
            if intf.name != "lo":
                iface_to_node[intf.name] = n
    for pidname in os.listdir(pid_dir):
        if not pidname.startswith("tc_") or not pidname.endswith(".pid"):
            continue
        iface = pidname[len("tc_"):-4]
        node = iface_to_node.get(iface)
        if not node:
            continue
        pidpath = os.path.join(pid_dir, pidname)
        node.cmd(f"sh -lc 'kill $(cat \"{pidpath}\") 2>/dev/null || true'")
    print("Stopped.")

# =========================
# TCP transport logger (ss -ti)
# =========================
def gather_tcp_metrics_ss(net, interval: float, tcp_dir: str, pid_dir: str, only_hosts: bool = True):
    print(f"Starting TCP metrics collection via ss (interval={interval}s)...")
    os.makedirs(tcp_dir, exist_ok=True)
    os.makedirs(pid_dir, exist_ok=True)
    nodes = list(net.values())
    if only_hosts:
        nodes = [n for n in nodes if n.name.startswith("h_")]
    for node in nodes:
        out = os.path.join(tcp_dir, f"{node.name}.ss.log")
        pidfile = os.path.join(pid_dir, f"ss_{node.name}.pid")
        cmd = (
            "sh -lc '"
            f"( while true; do "
            f"    echo \"$(date +%s%3N)\"; "
            f"    ss -ti -H 2>/dev/null || true; "
            f"    echo \"\"; "
            f"    sleep {interval}; "
            f"  done > \"{out}\" ) & "
            f"echo $! > \"{pidfile}\""
            "'"
        )
        node.cmd(cmd)
    print(f"TCP ss logs -> {tcp_dir}")

def stop_tcp_metrics_ss(net, pid_dir: str):
    if not os.path.isdir(pid_dir):
        return
    print("\nStopping TCP metrics collection (ss)...")
    nodes = {n.name: n for n in net.values()}
    for pidname in os.listdir(pid_dir):
        if not (pidname.startswith("ss_") and pidname.endswith(".pid")):
            continue
        node_name = pidname[len("ss_"):-4]
        node = nodes.get(node_name)
        if not node:
            continue
        pidpath = os.path.join(pid_dir, pidname)
        node.cmd(f"sh -lc 'kill $(cat \"{pidpath}\") 2>/dev/null || true'")
    for node in net.values():
        node.cmd("sh -lc 'pkill -f \"ss -ti\" 2>/dev/null || true'")
    print("Stopped.")

# ==========================================================
# TCP ss logs -> per-connection CSV (post-processing)
# ==========================================================
_RE_TS_MS = re.compile(r"^\d{13}$")
_RE_SOCK_LINE = re.compile(
    r"^(?P<state>\S+)\s+\d+\s+\d+\s+(?P<local>\S+)\s+(?P<remote>\S+)\s*$"
)

def _split_ip_port(s: str):
    if ":" not in s:
        return s, ""
    ip, port = s.rsplit(":", 1)
    return ip, port

def _mbps_to_float(x: str):
    try:
        if x.endswith("Mbps"):
            return float(x[:-4])
        if x.endswith("Kbps"):
            return float(x[:-4]) / 1000.0
        if x.endswith("Gbps"):
            return float(x[:-4]) * 1000.0
        return float(x)
    except Exception:
        return None

def _to_int(v: str):
    try:
        return int(float(v))
    except Exception:
        return None

def _to_float(v: str):
    try:
        return float(v)
    except Exception:
        return None

def _parse_metrics_blob(blob: str):
    s = (blob or "").strip()
    if not s:
        return {}
    toks = s.split()
    if not toks:
        return {}
    out = {}
    out["cc"] = toks[0]
    INT_KEYS = {
        "rto", "ato", "mss", "pmtu", "rcvmss", "advmss", "cwnd",
        "bytes_received", "bytes_acked", "bytes_sent",
        "segs_out", "segs_in", "data_segs_in",
        "lastsnd", "lastrcv", "lastack", "delivered",
        "rcv_space", "rcv_ssthresh",
        "ssthresh", "retrans", "reordering", "backoff"
    }
    FLOAT_KEYS = {"minrtt", "rcv_rtt"}
    i = 1
    while i < len(toks):
        t = toks[i]
        if t == "app_limited":
            out["app_limited"] = 1
            i += 1
            continue
        if t in ("send", "pacing_rate", "delivery_rate"):
            if i + 1 < len(toks):
                out[t] = _mbps_to_float(toks[i + 1])
                i += 2
            else:
                i += 1
            continue
        if ":" in t:
            k, v = t.split(":", 1)
            if k == "rtt" and "/" in v:
                a, b = v.split("/", 1)
                out["rtt_ms"] = _to_float(a)
                out["rtt_var_ms"] = _to_float(b)
                i += 1
                continue
            if k in FLOAT_KEYS:
                out[k] = _to_float(v)
                i += 1
                continue
            if k in INT_KEYS:
                out[k] = _to_int(v)
                i += 1
                continue
            if k == "wscale":
                out["wscale"] = v
                i += 1
                continue
            out[k] = v
            i += 1
            continue
        i += 1
    return out

def convert_tcp_ss_log_to_csvs(log_path: str, out_dir: str):
    node_name = os.path.basename(log_path).replace(".ss.log", "")
    all_rows = []
    cur_ts = None
    sample_lines = []

    def flush_sample(ts, lines):
        if ts is None:
            return
        j = 0
        while j < len(lines):
            line = lines[j].strip()
            if not line:
                j += 1
                continue
            m = _RE_SOCK_LINE.match(line)
            if not m:
                j += 1
                continue
            state = m.group("state")
            local = m.group("local")
            remote = m.group("remote")
            local_ip, local_port = _split_ip_port(local)
            remote_ip, remote_port = _split_ip_port(remote)
            k = j + 1
            metric_lines = []
            while k < len(lines) and (lines[k].startswith("\t") or lines[k].startswith(" ")):
                metric_lines.append(lines[k].strip())
                k += 1
            metrics = _parse_metrics_blob(" ".join(metric_lines))
            row = {
                "timestamp_ms": ts,
                "state": state,
                "local_ip": local_ip,
                "local_port": local_port,
                "remote_ip": remote_ip,
                "remote_port": remote_port,
            }
            row.update(metrics)
            all_rows.append(row)
            j = k

    with open(log_path, "r", errors="replace") as f:
        for raw in f:
            line = raw.rstrip("\n")
            if _RE_TS_MS.match(line.strip()):
                flush_sample(cur_ts, sample_lines)
                cur_ts = int(line.strip())
                sample_lines = []
                continue
            sample_lines.append(line)
    flush_sample(cur_ts, sample_lines)

    if not all_rows:
        return 0
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, f"{node_name}.csv")
    fieldnames = [
        "timestamp_ms",
        "state",
        "local_ip", "local_port",
        "remote_ip", "remote_port",
        "cc",
        "wscale",
        "rto",
        "rtt_ms",
        "rtt_var_ms",
        "ato",
        "minrtt",
        "mss", "pmtu", "rcvmss", "advmss",
        "cwnd",
        "bytes_received",
        "bytes_acked",
        "bytes_sent",
        "segs_out", "segs_in", "data_segs_in",
        "send",
        "pacing_rate",
        "delivery_rate",
        "lastsnd", "lastrcv", "lastack",
        "rcv_rtt",
        "rcv_space",
        "rcv_ssthresh",
        "ssthresh", "retrans", "reordering", "backoff",
        "delivered",
        "app_limited",
    ]
    with open(out_path, "w", newline="") as out:
        w = csv.DictWriter(out, fieldnames=fieldnames)
        w.writeheader()
        for row in all_rows:
            if "app_limited" not in row:
                row["app_limited"] = ""
            w.writerow({k: row.get(k, "") for k in fieldnames})
    return 1

def convert_all_tcp_logs(tcp_dir: str, tcp_clean_dir: str):
    print("\nConverting TCP ss logs -> per-node CSVs (clients only)...")
    os.makedirs(tcp_clean_dir, exist_ok=True)
    total_csv = 0
    nfiles = 0
    for name in os.listdir(tcp_dir):
        if not name.endswith(".ss.log"):
            continue
        node_name = name.replace(".ss.log", "")
        if not node_name.startswith("h_"):
            continue
        src = os.path.join(tcp_dir, name)
        try:
            n = convert_tcp_ss_log_to_csvs(src, tcp_clean_dir)
            print(f"  {name} -> {node_name}.csv")
            total_csv += n
            nfiles += 1
        except Exception as e:
            print(f"  FAILED {name}: {e}")
    print(f"Done. Processed {nfiles} file(s), wrote {total_csv} CSV(s).")

# =========================
# Raw tc log -> Clean CSV
# =========================
_RE_TIMESTAMP  = re.compile(r"^\d{13}$")
_RE_RATE       = re.compile(r"\brate\s+([0-9.]+)\s*([KMG]?)bit\b")
_RE_SENT       = re.compile(
    r"Sent\s+(\d+)\s+bytes\s+(\d+)\s+pkt\s+\(dropped\s+(\d+),\s+overlimits\s+(\d+)\s+requeues\s+(\d+)\)"
)
_RE_BACKLOG    = re.compile(r"\bbacklog\s+([0-9.]+)([KMG]?)(?:b|B)\s+(\d+)p\b")

def _rate_to_mbps(val: float, suffix: str) -> float:
    mult = {"": 1.0, "K": 1e3, "M": 1e6, "G": 1e9}[suffix]
    return (val * mult) / 1e6

def _backlog_to_bytes(val: float, suffix: str) -> int:
    mult = {"": 1, "K": 1024, "M": 1024**2, "G": 1024**3}[suffix]
    return int(float(val) * mult)

def _detect_aqm(line: str):
    """
    Return the AQM algorithm name if this qdisc line is an AQM qdisc,
    otherwise return None.
    """
    l = line.lower()
    if "qdisc red"    in l: return "red"
    if "qdisc codel"  in l: return "codel"
    if "qdisc fq_codel" in l: return "fq_codel"
    if "qdisc pfifo"  in l: return "pfifo"
    if "qdisc bfifo"  in l: return "bfifo"
    return None

def convert_tc_log_to_csv(log_path: str, csv_path: str, fallback_aqm: str = None) -> int:
    """
    One row per tc sample. The counters are those of the data class (htb 5:1),
    except dropped_packets: that is the count of the data path's netem (10:),
    which also holds what the AQM under it (CoDel, RED) dropped. The class
    does not see those drops.
    """
    rows = []
    cur = None
    in_htb_class_block = False
    in_data_netem = False
    netem_dropped = None
    with open(log_path, "r", errors="replace") as f:
        for raw in f:
            line = raw.strip()
            if _RE_TIMESTAMP.match(line):
                if cur is not None:
                    rows.append(cur)
                cur = {
                    "timestamp_ms":    int(line),
                    "aqm":             None,
                    "delay_ms":        None,
                    "rate_mbps":       None,
                    "sent_bytes":      None,
                    "sent_packets":    None,
                    "dropped_packets": None,
                    "overlimits":      None,
                    "requeues":        None,
                    "backlog_bytes":   None,
                    "backlog_packets": None,
                }
                in_htb_class_block = False
                in_data_netem = False
                netem_dropped = None
                continue
            if cur is None:
                continue
            if line.startswith(("qdisc", "class")):
                in_data_netem = False
            # the OSPF control-plane class (5:2, see protect_ospf) and its
            # netem are not part of the data path: skip them
            if line.startswith("qdisc") and f"parent {OSPF_CLASS}" in line:
                continue
            # detect AQM qdisc lines
            aqm = _detect_aqm(line)
            if aqm is not None:
                cur["aqm"] = aqm
                continue
            if line.startswith("qdisc netem"):
                # tc prints the delay in us, ms or s by size, and nothing at all for a delay of 0
                m = _RE_NETEM_DELAY2.search(line)
                cur["delay_ms"] = round(_to_ms(m.group(1), m.group(2)), 3) if m else 0.0
                in_data_netem = True
                continue
            if in_data_netem:
                m = _RE_SENT.search(line)
                if m:
                    netem_dropped = int(m.group(3))
                continue
            if line.startswith("class htb"):
                parts = line.split()
                in_htb_class_block = len(parts) < 3 or parts[2] != OSPF_CLASS
                if not in_htb_class_block:
                    continue
                m = _RE_RATE.search(line)
                if m:
                    cur["rate_mbps"] = _rate_to_mbps(float(m.group(1)), m.group(2))
                continue
            if in_htb_class_block:
                m = _RE_SENT.search(line)
                if m:
                    cur["sent_bytes"]      = int(m.group(1))
                    cur["sent_packets"]    = int(m.group(2))
                    cur["dropped_packets"] = int(m.group(3)) if netem_dropped is None else netem_dropped
                    cur["overlimits"]      = int(m.group(4))
                    cur["requeues"]        = int(m.group(5))
                    continue
                m = _RE_BACKLOG.search(line)
                if m:
                    cur["backlog_bytes"]   = _backlog_to_bytes(float(m.group(1)), m.group(2))
                    cur["backlog_packets"] = int(m.group(3))
                    continue
    if cur is not None:
        rows.append(cur)
    # the logger is killed mid-write at the end of a run: drop a final block
    # that has no htb class line (no rate / counters)
    rows = [r for r in rows if r["rate_mbps"] is not None]
    # Fill in fallback_aqm (e.g. "pfifo") for rows where no AQM qdisc line
    # appeared in the tc output — happens when pfifo is used since it leaves
    # no extra qdisc line.
    if fallback_aqm:
        for r in rows:
            if not r.get("aqm"):
                r["aqm"] = fallback_aqm
    fieldnames = [
        "timestamp_ms",
        "aqm",
        "delay_ms",
        "rate_mbps",
        "sent_bytes",
        "sent_packets",
        "dropped_packets",
        "overlimits",
        "requeues",
        "backlog_bytes",
        "backlog_packets",
    ]
    os.makedirs(os.path.dirname(csv_path), exist_ok=True)
    with open(csv_path, "w", newline="") as out:
        w = csv.DictWriter(out, fieldnames=fieldnames)
        w.writeheader()
        for r in rows:
            w.writerow(r)
    return len(rows)

def convert_all_logs(raw_dir: str, clean_dir: str, aqm_assignment_file: str = None):
    """
    Convert raw tc logs to clean CSVs.
    If aqm_assignment_file is provided, the aqm column is filled in from that
    file for interfaces where the AQM was pfifo (which leaves no qdisc line
    in the tc output and would otherwise be null).
    """
    # Build interface -> aqm lookup from the sidecar file if available
    aqm_map = {}
    if aqm_assignment_file and os.path.exists(aqm_assignment_file):
        with open(aqm_assignment_file, "r") as f:
            reader = csv.DictReader(f)
            for row in reader:
                aqm_map[row["interface"]] = row["aqm"]

    print("\nConverting raw logs -> clean CSV ...")
    os.makedirs(clean_dir, exist_ok=True)
    nfiles = 0
    for name in os.listdir(raw_dir):
        if not name.endswith(".log"):
            continue
        src = os.path.join(raw_dir, name)
        dst = os.path.join(clean_dir, name[:-4] + ".csv")
        # interface name is the log filename without .log
        intf_name = name[:-4]
        fallback_aqm = aqm_map.get(intf_name)
        try:
            nrows = convert_tc_log_to_csv(src, dst, fallback_aqm=fallback_aqm)
            print(f"  {name} -> {os.path.basename(dst)} ({nrows} rows)")
            nfiles += 1
        except Exception as e:
            print(f"  FAILED {name}: {e}")
    print(f"Done. Converted {nfiles} file(s).")

# =========================
# iperf2 on/off traffic
# =========================
# Bulk transfer is a download: the data flows from the server to the client.
# iperf 2.0.13 (the version in the image) has no working reverse mode, so the
# two iperf roles are swapped instead: each client host runs the receiving
# end (`iperf -s`) and the server host runs one sending end (`iperf -c`) per
# client, driven by that client's on/off schedule. What stays with the client:
# its log (<client>_client.log: the schedule's ON/OFF marks plus the rate it
# received every 100 ms), its schedule seed and its congestion control, which
# the sender sets on that client's connection (iperf -Z).
_STAMP_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "stamp_lines.sh")

def start_iperf2_traffic(
    net,
    traffic_dir: str,
    plan_file: str,
    pid_dir: str,
    seed: int = None,
    exclude_hosts=None,
    on_min: int = 10,
    on_max: int = 20,
    off_min: int = 1,
    off_max: int = 2,
    start_jitter_max: int = 3,
    port: int = 5001,
    server_hosts: list = None,
    client_hosts: list = None,
    cc_map: dict = None,
    client_server: dict = None,
):
    """
    Start the bulk downloads. cc_map {client: congestion control} sets the
    algorithm of the connection that carries each client's data; a client
    missing from it gets the server host's default. client_server {client:
    server host} says which server sends to which client; a client missing
    from it gets one of server_hosts in turn.
    """
    import random
    cc_map = cc_map or {}
    client_server = client_server or {}
    if server_hosts is not None and client_hosts is not None:
        servers = [net[h] for h in server_hosts]
        clients = [net[h] for h in client_hosts]
        if seed is None:
            seed = int(time.time() * 1000000) % (2**31)
        for c in clients:
            if c.name in client_server and client_server[c.name] not in server_hosts:
                raise ValueError(f"iperf client {c.name}: its server {client_server[c.name]} is not among "
                                 f"the servers {list(server_hosts)}")
        client_to_server = {
            c.name: (net[client_server[c.name]] if c.name in client_server else servers[i % len(servers)]).IP()
            for i, c in enumerate(clients)
        }
    else:
        hosts = [n for n in net.values() if n.name.startswith("h_")]
        if exclude_hosts:
            hosts = [h for h in hosts if h.name not in exclude_hosts]
        if len(hosts) < 2:
            print("Not enough hosts for traffic.")
            return {"servers": [], "clients": [], "client_to_server": {}}
        if seed is None:
            seed = int(time.time() * 1000000) % (2**31)
        random.seed(seed)
        hosts_shuffled = hosts.copy()
        random.shuffle(hosts_shuffled)
        half = len(hosts_shuffled) // 2
        servers = hosts_shuffled[:half]
        clients = hosts_shuffled[half:]
        client_to_server = {}
        for c in clients:
            assigned_server = random.choice(servers)
            client_to_server[c.name] = assigned_server.IP()
    # Per-client seeds for the on/off schedule, derived from the run seed so the
    # traffic pattern is reproducible (replaces the old /dev/urandom reads).
    sched_rng = random.Random(seed)
    shell_seeds = {c.name: sched_rng.randrange(1, 2**31) for c in clients}
    by_ip = {srv.IP(): srv for srv in servers}
    with open(plan_file, "w") as f:
        f.write("iperf2 on/off bulk traffic plan\n")
        f.write(f"seed={seed}\nport={port}\n")
        f.write("direction=server->client (the server host runs `iperf -c <client>`, the client host `iperf -s`)\n")
        f.write(f"on=[{on_min},{on_max}] sec\n")
        f.write(f"off=[{off_min},{off_max}] sec\n")
        f.write(f"start_jitter=[0,{start_jitter_max}] sec\n\n")
        f.write("Servers:\n")
        for s in servers:
            f.write(f"  {s.name} ip={s.IP()}\n")
        f.write("\nClients (with assigned servers):\n")
        for c in clients:
            assigned_ip = client_to_server[c.name]
            assigned_srv = by_ip.get(assigned_ip)
            srv_name = assigned_srv.name if assigned_srv else "unknown"
            f.write(f"  {c.name} ip={c.IP()} <- server={srv_name} ({assigned_ip}) sched_seed={shell_seeds[c.name]}"
                    f" cc={cc_map.get(c.name) or 'server default'}\n")
    # Receiving ends first, so every sender finds its port open. stdbuf makes
    # iperf hand over each report line as it is produced, and stamp_lines.sh
    # puts the arrival time in front of it: iperf only prints times relative
    # to the start of a connection, and the stamp on its "connected with" line
    # is when that start was. (The sender's ON mark cannot serve as the start:
    # the connection is set up through the server's busy uplink and is
    # typically established most of a second after the mark.) The sender's
    # loop adds its marks to the same file from another process; each line is
    # written in one piece, so the two never mix inside a line.
    for c in clients:
        clog = os.path.join(traffic_dir, f"{c.name}_client.log")
        rpid = os.path.join(pid_dir, f"traffic_recv_{c.name}.pid")
        c.cmd(
            "sh -lc '"
            f"( stdbuf -oL -eL iperf -s -p {port} -i 0.1 2>&1 | bash \"{_STAMP_SCRIPT}\" >> \"{clog}\" ) & "
            f"echo $! > \"{rpid}\""
            "'"
        )
    time.sleep(0.5)
    for c in clients:
        clog = os.path.join(traffic_dir, f"{c.name}_client.log")
        slog = os.path.join(traffic_dir, f"{c.name}_sender.log")
        cpid = os.path.join(pid_dir, f"traffic_client_{c.name}.pid")
        assigned_server_ip = client_to_server[c.name]
        sender = by_ip[assigned_server_ip]
        shell_seed = shell_seeds[c.name]
        cc_opt = f"-Z {cc_map[c.name]} " if cc_map.get(c.name) else ""
        # rand_int is a plain function call (not $(...)), so it runs in the
        # loop's own shell and advances the LCG state `st` in place. bash's
        # $RANDOM is NOT usable here: it is reseeded in every subshell.
        # The loop runs on the server host. Killing the sender leaves its
        # unsent buffer to drain for seconds, so the socket is destroyed too.
        # That alone does not end the connection for the client: the reset
        # it sends has to leave through the server's own link, and when that
        # link is full it is dropped (a reset is never sent twice). The
        # client's end would stay open, and iperf numbers the reports of the
        # next connection on the clock of such a leftover. So the client's
        # end is destroyed as well, from inside the client's network
        # namespace (no packet has to arrive for that): after every transfer,
        # and once more before the next one starts.
        drop_recv = (f"nsenter -t {c.pid} -n ss -K sport = {port} dst {assigned_server_ip} "
                     ">/dev/null 2>&1; ")
        loop = (
            "sh -lc '"
            f"st={shell_seed}; "
            "rand_int(){ "
            "  st=$(( (st * 1103515245 + 12345) % 2147483648 )); "
            "  r=$(( $1 + ((st / 65536) % ($2 - $1 + 1)) )); "
            "}; "
            f"rand_int 0 {start_jitter_max}; sleep $r; "
            f"srv=\"{assigned_server_ip}\"; dst=\"{c.IP()}\"; "
            "while true; do "
            f"  rand_int {on_min} {on_max}; on=$r; "
            f"  rand_int {off_min} {off_max}; off=$r; "
            f"  {drop_recv}"
            f"  echo \"[CLIENT {c.name}] $(date +%s%3N) ON srv=$srv t=$on\" >> \"{clog}\"; "
            f"  iperf -c $dst -p {port} -t $on -i 0.1 {cc_opt}>> \"{slog}\" 2>&1 & "
            "  IPERF_PID=$!; "
            "  sleep $on; "
            "  kill -9 $IPERF_PID 2>/dev/null; "
            f"  ss -K dst $dst dport = {port} >/dev/null 2>&1; "
            f"  {drop_recv}"
            f"  echo \"[CLIENT {c.name}] $(date +%s%3N) OFF t=$off\" >> \"{clog}\"; "
            "  sleep $off; "
            "done & "
            f"echo $! > \"{cpid}\""
            "'"
        )
        sender.cmd(loop)
    print(f"\niperf2 traffic started: {len(servers)} servers, {len(clients)} clients (server -> client)")
    print(f"Seed: {seed}")
    print(f"Traffic logs -> {traffic_dir}")
    print(f"Traffic plan -> {plan_file}")
    return {
        "servers": [s.name for s in servers],
        "clients": [c.name for c in clients],
        "client_to_server": client_to_server,
        "client_server_host": {c.name: by_ip[client_to_server[c.name]].name for c in clients},
        "port": port,
    }

def stop_iperf2_traffic(net, pid_dir: str):
    if not os.path.isdir(pid_dir):
        return
    print("\nStopping iperf2 traffic...")
    name_to_node = {n.name: n for n in net.values()}
    # the on/off loops (traffic_client_*) first, so that none starts a new
    # sender against a receiver that has just been stopped
    for pidname in sorted(os.listdir(pid_dir), key=lambda n: (not n.startswith("traffic_client_"), n)):
        if not pidname.endswith(".pid"):
            continue
        if not pidname.startswith(("traffic_server_", "traffic_client_", "traffic_recv_")):
            continue
        base = pidname[:-4]
        parts = base.split("_", 2)
        if len(parts) < 3:
            continue
        node_name = parts[2]
        node = name_to_node.get(node_name)
        if not node:
            continue
        pidpath = os.path.join(pid_dir, pidname)
        node.cmd(f"sh -lc 'kill $(cat \"{pidpath}\") 2>/dev/null || true'")
    for node in net.values():
        node.cmd("sh -lc 'pkill -f \"iperf -c\" 2>/dev/null || true'")
    for node in net.values():
        node.cmd("sh -lc 'pkill -f \"^iperf -s\" 2>/dev/null || true'")
    print("iperf2 traffic stopped.")

# =========================
# iperf client log parser
# =========================
# A stamped report line is "on its connection's clock" when it was printed between this much before and this much
# after the end of its interval. Measured over 30,000 lines on a lightly loaded machine: 10 ms before (0.1 %) to
# 67 ms after (the latest). On a loaded one (94 hosts, load average 55 on 20 cores) the stamp on a connection's
# "connected with" line came up to 48 ms late, which makes every line of that connection look that much early;
# hence 80 ms of room on the early side. It must stay below the report interval (100 ms): a line printed a
# full interval early is one that iperf filled in afterwards. A line on a wrong clock (the reason this test
# exists) is seconds off, not tens of milliseconds.
_REPORT_EARLY_MS, _REPORT_LATE_MS = 80, 250
_RE_LINE_STAMP = re.compile(r"^(?P<stamp>\d{9,11}\.\d+) (?P<rest>.*)$")     # added by stamp_lines.sh
_RE_IPERF_CONNECTED = re.compile(r"^\[\s*(?P<id>\d+)\]\s+local\s+\S+\s+port\s+\d+\s+connected with\s")
_RE_IPERF_INTERVAL = re.compile(
    r"^\[\s*(?P<id>\d+)\]\s+"
    r"(?P<t0>[\d.]+)-\s*(?P<t1>[\d.]+)\s+sec\s+"
    r"(?P<xfer>[\d.]+)\s+(?P<xunit>\w*Bytes)\s+"
    r"(?P<bw>[\d.]+)\s+(?P<bwunit>\w*bits/sec)"      # idle intervals print "0.00 Bytes  0.00 bits/sec"
)
_RE_ON_OFF = re.compile(
    r"^\[CLIENT\s+(?P<host>\S+)\]\s+(?P<ts_ms>\d{13})\s+(?P<state>ON|OFF)"
    r"(?:\s+srv=(?P<srv>\S+))?"
    r"(?:\s+t=(?P<dur>\d+))?"
)

def _xfer_to_bytes(val: float, unit: str) -> float:
    u = unit.upper()
    if u.startswith("G"): return val * 1e9
    if u.startswith("M"): return val * 1e6
    if u.startswith("K"): return val * 1e3
    return val

def _bw_to_mbps(val: float, unit: str) -> float:
    u = unit.upper()
    if u.startswith("G"): return val * 1e3
    if u.startswith("M"): return val
    if u.startswith("K"): return val / 1e3
    return val / 1e6          # plain "bits/sec"

def convert_iperf_client_log_to_csv(log_path: str, out_path: str) -> int:
    """
    <client>_client.log -> CSV, one row per ON/OFF mark and per 100 ms report.
    Reads both kinds of log: the client as receiver (the current runs, with
    the marks written by the sender's loop) and the client as sender (runs
    from before the transfer direction was reversed).
    A report's time is the start of its connection plus its interval start.
    The start is the time stamped on the connection's "connected with" line
    (current runs); logs without stamps (the older runs) use the ON mark.
    iperf prints a report as its 100 ms end, so on a stamped line the stamp
    must agree with that time. Where it does not, the interval numbers are
    not on this connection's clock: iperf counts a connection that starts
    while an earlier one is still open on the earlier one's clock, and fills
    in the intervals "before" it in one go. Such a line is dated by its own
    stamp, and dropped if it carries no bytes (a filled-in interval).
    When a connection ends, the receiving iperf also prints one line for the
    whole connection ("0.0000-9.9871 sec"); that is a summary, not a 100 ms
    report, and is left out.
    """
    rows = []
    current_server = ""
    current_on_ms = None
    conn_on_ms = {}          # iperf's connection id -> its start: the stamp of its "connected with" line,
                             # else the ON mark in force when it connected
    conn_last_end = {}       # iperf's connection id -> end of its latest report
    newest = None            # id of the connection announced last
    with open(log_path, "r", errors="replace") as f:
        for raw in f:
            line = raw.rstrip("\n")
            stamp_ms = None
            m = _RE_LINE_STAMP.match(line)
            if m:
                stamp_ms, line = int(float(m.group("stamp")) * 1000), m.group("rest")
            m = _RE_ON_OFF.match(line)
            if m:
                ts_ms = int(m.group("ts_ms"))
                if m.group("state") == "ON":
                    current_on_ms = ts_ms
                    if m.group("srv"):
                        current_server = m.group("srv")
                rows.append({
                    "timestamp_ms":     ts_ms,
                    "interval_start_s": "",
                    "interval_end_s":   "",
                    "transfer_bytes":   "",
                    "bandwidth_mbps":   "",
                    "event":            m.group("state"),
                    "server_ip":        current_server,
                })
                continue
            m = _RE_IPERF_CONNECTED.match(line)
            if m:
                conn_on_ms[m.group("id")] = stamp_ms if stamp_ms is not None else current_on_ms
                conn_last_end.pop(m.group("id"), None)
                newest = m.group("id")
                continue
            m = _RE_IPERF_INTERVAL.match(line)
            if m and current_on_ms is not None:
                t0 = float(m.group("t0"))
                t1 = float(m.group("t1"))
                cid = m.group("id")
                if t0 + 1e-9 < conn_last_end.get(cid, 0.0):
                    continue                     # starts before the previous report ended: the end-of-connection summary
                conn_last_end[cid] = t1
                on_ms = conn_on_ms.get(cid)
                if on_ms is None:
                    on_ms = current_on_ms
                abs_ms = on_ms + int(t0 * 1000)
                xfer = _xfer_to_bytes(float(m.group("xfer")), m.group("xunit"))
                if xfer == 0 and newest is not None and cid != newest:
                    continue                     # an earlier connection that iperf still lists: its empty reports say
                                                 # nothing about the client, which is receiving on the newest one
                if stamp_ms is not None:
                    late_ms = stamp_ms - (on_ms + t1 * 1000)       # 0..60 ms when the report is on this connection's clock
                    if not -_REPORT_EARLY_MS <= late_ms <= _REPORT_LATE_MS:
                        if xfer == 0:
                            continue
                        abs_ms = stamp_ms - int(round((t1 - t0) * 1000))
                rows.append({
                    "timestamp_ms":     abs_ms,
                    "interval_start_s": t0,
                    "interval_end_s":   t1,
                    "transfer_bytes":   xfer,
                    "bandwidth_mbps":   _bw_to_mbps(float(m.group("bw")), m.group("bwunit")),
                    "event":            "data",
                    "server_ip":        current_server,
                })
    if not rows:
        return 0
    fieldnames = [
        "timestamp_ms",
        "interval_start_s", "interval_end_s",
        "transfer_bytes", "bandwidth_mbps",
        "event", "server_ip",
    ]
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", newline="") as out:
        w = csv.DictWriter(out, fieldnames=fieldnames)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in fieldnames})
    return len(rows)

def convert_all_iperf_client_logs(traffic_dir: str, traffic_clean_dir: str):
    print("\nConverting iperf client logs -> CSV ...")
    os.makedirs(traffic_clean_dir, exist_ok=True)
    nfiles = total_rows = 0
    for name in os.listdir(traffic_dir):
        if not name.endswith("_client.log"):
            continue
        src = os.path.join(traffic_dir, name)
        dst = os.path.join(traffic_clean_dir, name.replace(".log", ".csv"))
        try:
            n = convert_iperf_client_log_to_csv(src, dst)
            print(f"  {name} -> {os.path.basename(dst)} ({n} rows)")
            total_rows += n
            nfiles += 1
        except Exception as e:
            print(f"  FAILED {name}: {e}")
    print(f"Done. Converted {nfiles} file(s), {total_rows} total rows.")

# =========================
# Reachability (routing has converged)
# =========================
def slowest_round_trip_s(link_configs, pairs) -> float:
    """
    An upper bound, in seconds, of the round-trip time between the (host, host) pairs on an idle network:
    twice the links of the route with the fewest links, each taken at the largest link delay configured.
    """
    adj, worst = {}, 0.0
    for lc in link_configs:
        a, b = str(lc["src"]), str(lc["dst"])
        adj.setdefault(a, set()).add(b)
        adj.setdefault(b, set()).add(a)
        worst = max(worst, float(lc["delay_ms"]))
    longest = 0
    for src in {a for a, _ in pairs}:
        dist, frontier = {src: 0}, [src]
        while frontier:
            nxt = []
            for n in frontier:
                for m in adj.get(n, ()):
                    if m not in dist:
                        dist[m] = dist[n] + 1
                        nxt.append(m)
            frontier = nxt
        longest = max([longest] + [dist.get(b, 0) for a, b in pairs if a == src])
    return 2 * longest * worst / 1000.0


def wait_reachable(net, pairs, timeout_s: float = 60.0, ping_wait_s: int = 1):
    """
    Wait until every (source host, destination host) pair in `pairs` answers a
    ping, at most timeout_s seconds. OSPF needs about 11 s after the network
    starts before every host can reach every other; traffic started earlier
    than that fails in ways the logs do not explain (a video client that
    cannot fetch its manifest just exits). One answered ping means the route
    works in both directions. ping_wait_s is how long one ping waits for its
    answer: it has to cover the round trip of the longest route, which passes
    1 s once links have tens of ms of delay (slowest_round_trip_s). Returns
    (seconds waited, [pairs still without an answer]).
    """
    ping_wait_s = max(1, int(math.ceil(ping_wait_s)))
    pending = {}
    for src, dst in pairs:
        if src != dst:
            pending.setdefault(src, set()).add(dst)
    ip_of = {d: net[d].IP() for ds in pending.values() for d in ds}
    t0 = time.monotonic()
    while pending:
        for src in sorted(pending):
            ips = " ".join(ip_of[d] for d in sorted(pending[src]))
            # all of one source's pings at once; each prints a line of its own when it is answered
            out = net[src].cmd("sh -c '"
                               f"for ip in {ips}; do ( ping -c 1 -W {ping_wait_s} $ip >/dev/null 2>&1 && echo REACHED $ip ) & done; wait"
                               "'")
            got = set(re.findall(r"REACHED (\S+)", out or ""))
            pending[src] = {d for d in pending[src] if ip_of[d] not in got}
        pending = {src: ds for src, ds in pending.items() if ds}
        if not pending or time.monotonic() - t0 > timeout_s:
            break
        time.sleep(0.5)
    return time.monotonic() - t0, sorted((src, d) for src, ds in pending.items() for d in ds)


# =========================
# Topology info
# =========================
def write_topology_info(net, topo_key: str, links_file: str):
    with open(links_file, "w") as f:
        f.write(f"TopoHub key: {topo_key}\n\n")
        f.write("Nodes:\n")
        for name in sorted(net.keys()):
            node = net[name]
            f.write(f"  - {name}\n")
            for intf in node.intfList():
                if intf.name != "lo" and intf.ip:
                    f.write(f"      {intf.name}: {intf.ip}\n")
        f.write("\nLinks:\n")
        for link in net.links:
            f.write(f"  {link}\n")
        f.write("\n# IP to Interface Mapping (for path reconstruction)\n")
        for name in sorted(net.keys()):
            node = net[name]
            for intf in node.intfList():
                if intf.name != "lo" and intf.ip:
                    f.write(f"{intf.ip} -> {intf.name}\n")

# =========================
# Path metrics (traceroute)
# =========================
def gather_path_metrics(
    net,
    interval: float,
    path_dir: str,
    pid_dir: str,
    flows,
    port: int = 5001,
):
    """
    Trace the route of every flow in `flows` (make_flow dicts), over and over.
    The trace runs on the host that SENDS the flow's data and targets the
    receiver, so it follows the data: routes are not the same in both
    directions (each router picks among equal-cost next hops on its own),
    and a trace from the receiving end can show links the data never uses.
    The probes carry the flow's own source and destination address, which is
    all the routers hash on when they choose among equal-cost next hops.
    One log per client, <client>_path.log, as before.
    """
    print(f"Starting path tracking with TCP traceroute (interval={interval}s), from each flow's sender...")
    os.makedirs(path_dir, exist_ok=True)
    # Linux answers at most about one expired probe per second per sender
    # address. One server traces to all its clients at once, so the first
    # routers would leave most probes unanswered and hops would go missing.
    for node in net.values():
        if not node.name.startswith("h_"):
            node.cmd("sysctl -w net.ipv4.icmp_ratelimit=0 >/dev/null 2>&1")
    # -w 5,3,10: wait for an answer at most 5 s, but give up on a probe after 3 times the answer time of the
    # same hop (10 times that of the next hop). A bare "-w 5" switches that off, and every probe a busy queue
    # drops then holds the trace up for the full 5 s. All traces now start through the server's router, the
    # busiest queues of the network, so that happened in most traces.
    for fl in flows:
        client_name, src, dst_ip = fl["client"], net[fl["sender"]], fl["receiver_ip"]
        out = os.path.join(path_dir, f"{client_name}_path.log")
        pidfile = os.path.join(pid_dir, f"path_{client_name}.pid")
        cmd = (
            f"nohup bash -c 'while true; do "
            f"  echo \"TIMESTAMP:$(date +%s%3N)\"; "
            f"  echo \"TRACE:{fl['sender']}->{fl['receiver']}\"; "
            f"  traceroute -T -p {port} -n -m 15 -w 5,3,10 -q 3 -z 100 {dst_ip}; "
            f"  echo \"END_SNAPSHOT\"; "
            f"  sleep {interval}; "
            f"done' > {out} 2>&1 & echo $! > {pidfile}"
        )
        src.cmd(cmd)
    print(f"Path logs -> {path_dir}")

def stop_path_metrics(net, pid_dir: str):
    if not os.path.isdir(pid_dir):
        return
    print("\nStopping path tracking...")
    nodes = {n.name: n for n in net.values()}
    for pidname in os.listdir(pid_dir):
        if not pidname.startswith("path_") or not pidname.endswith(".pid"):
            continue
        node_name = pidname[len("path_"):-4]
        node = nodes.get(node_name)
        if not node:
            continue
        pidpath = os.path.join(pid_dir, pidname)
        node.cmd(f"sh -lc 'kill $(cat \"{pidpath}\") 2>/dev/null || true'")
    print("Path tracking stopped.")

_RE_TRACE_ENDS = re.compile(r"^TRACE:(\S+)->(\S+)$")

def convert_path_log_to_csv(log_path: str, output_csv: str):
    """
    <client>_path.log -> CSV with one row per finished trace: the hop
    addresses in the order the probes met them. Logs that name the two ends
    of the trace (a "TRACE:<from>-><to>" line per trace) also get the columns
    trace_from and trace_to; logs from before that are traces from the client
    to its server and keep the three original columns.
    A trace that traceroute abandoned half-way ("send probe: ...") is left out.
    """
    rows = []
    current_ts = None
    current_hops = []
    has_valid_hops = False
    aborted = False
    trace_from = trace_to = None
    with open(log_path, "r", errors="replace") as f:
        for line in f:
            line = line.strip()
            if line.startswith("TIMESTAMP:"):
                current_ts = int(line.split(":")[1])
                current_hops = []
                has_valid_hops = False
                aborted = False
                continue
            if line.startswith("send probe:"):
                # traceroute could not send (e.g. "No buffer space available" when the host's own link is
                # full) and stopped: the hops printed so far are the start of a path, not a path
                aborted = True
                continue
            if line.startswith("END_SNAPSHOT"):
                if current_ts and current_hops and has_valid_hops and not aborted:
                    rows.append({
                        "timestamp_ms": current_ts,
                        "path": " -> ".join(current_hops),
                        "num_hops": len(current_hops),
                        "trace_from": trace_from,
                        "trace_to": trace_to,
                    })
                current_ts = None
                current_hops = []
                has_valid_hops = False
                continue
            if not line or "traceroute to" in line or "traceroute_failed" in line:
                continue
            m_ends = _RE_TRACE_ENDS.match(line)
            if m_ends:
                trace_from, trace_to = m_ends.group(1), m_ends.group(2)
                continue
            # hop line: "<n>  <ip> t1 t2 t3" — a lost probe prints "*" first
            # (" 7  * 192.168.0.2  1313 ms *"), so take the first IPv4 token
            match = re.match(r'\s*\d+\s+(.*)$', line)
            if match and "!N" not in line:
                ipm = re.search(r'\b(\d{1,3}(?:\.\d{1,3}){3})\b', match.group(1))
                if ipm:
                    current_hops.append(ipm.group(1))
                    has_valid_hops = True
    # a trailing block without END_SNAPSHOT is the trace that was killed when
    # the run stopped: it is truncated (ends at an intermediate hop), drop it
    if rows:
        fieldnames = ["timestamp_ms", "path", "num_hops"]
        if any(r["trace_from"] for r in rows):
            fieldnames += ["trace_from", "trace_to"]
        with open(output_csv, "w", newline="") as out:
            writer = csv.DictWriter(out, fieldnames=fieldnames, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)
        return len(rows)
    return 0

def convert_all_path_logs(path_dir: str, path_clean_dir: str):
    print("\nConverting path logs to CSV...")
    print(f"Looking in directory: {path_dir}")
    if not os.path.exists(path_dir):
        print(f"ERROR: Path directory does not exist: {path_dir}")
        return
    all_files = os.listdir(path_dir)
    print(f"Found {len(all_files)} files in path_dir:")
    for f in all_files:
        print(f"  - {f}")
    os.makedirs(path_clean_dir, exist_ok=True)
    total_rows = 0
    nfiles = 0
    for name in all_files:
        if not name.endswith("_path.log"):
            print(f"Skipping {name} (doesn't end with _path.log)")
            continue
        print(f"\nProcessing {name}...")
        src = os.path.join(path_dir, name)
        client_name = name.replace("_path.log", "")
        dst = os.path.join(path_clean_dir, f"{client_name}_path.csv")
        file_size = os.path.getsize(src)
        print(f"  File size: {file_size} bytes")
        with open(src, "r") as f:
            first_lines = [f.readline() for _ in range(5)]
        print(f"  First 5 lines:")
        for line in first_lines:
            print(f"    {line.rstrip()}")
        try:
            n = convert_path_log_to_csv(src, dst)
            print(f"  Result: {name} -> {client_name}_path.csv ({n} traces)")
            total_rows += n
            nfiles += 1
        except Exception as e:
            print(f"  FAILED {name}: {e}")
            import traceback
            traceback.print_exc()
    print(f"\nDone. Processed {nfiles} file(s), wrote {total_rows} path traces.")

# =========================
# Cloud gaming traffic
# =========================

_HELPERS_DIR = os.path.dirname(os.path.abspath(__file__))
_GAMING_SERVER_SCRIPT = os.path.join(_HELPERS_DIR, "gaming_server.py")
_GAMING_CLIENT_SCRIPT = os.path.join(_HELPERS_DIR, "gaming_client.py")

def start_gaming_traffic(
    net,
    gaming_dir: str,
    pid_dir: str,
    events_file: str,
    server_host: str = None,
    client_hosts: list = None,
    base_port: int = 5100,
    ts_map_dir: str = "/tmp",
    pairs: list = None,
    reserved_ports=(),
):
    """
    Start one cloud-gaming session per (server, client) pair: `pairs`, or
    server_host with every host in client_hosts. Session i uses the three UDP
    ports base_port + 10*i .. +2; a block that contains one of reserved_ports
    (ports other traffic uses on the same hosts) is skipped.
    """
    if pairs is None:
        pairs = [(server_host, c) for c in (client_hosts or [])]
    reserved = {int(p) for p in reserved_ports}
    sessions  = []
    block = 0

    for server_host, client_host in pairs:
        srv_node  = net[server_host]
        server_ip = srv_node.IP()
        cli_node  = net[client_host]
        client_ip = cli_node.IP()

        while reserved & {base_port + block * 10 + k for k in range(3)}:
            block += 1
        offset            = block * 10
        block            += 1
        rtp_port          = base_port + offset
        rtcp_srv_cli_port = base_port + offset + 1
        rtcp_cli_srv_port = base_port + offset + 2
        if rtcp_cli_srv_port > 65535:
            raise ValueError(f"gaming session for {client_host}: port {rtcp_cli_srv_port} is past 65535 "
                             f"(base_port {base_port}, {len(pairs)} sessions)")

        ts_map_path = os.path.join(
            ts_map_dir,
            f"rtp_ts_map_{server_host}_{client_host}_{rtp_port}.txt",
        )

        srv_log = os.path.join(gaming_dir, f"{server_host}_to_{client_host}_server.log")
        cli_log = os.path.join(gaming_dir, f"{client_host}_client.log")
        srv_pid = os.path.join(pid_dir,    f"gaming_server_{server_host}_to_{client_host}.pid")
        cli_pid = os.path.join(pid_dir,    f"gaming_client_{client_host}.pid")

        srv_cmd = (
            "sh -lc '"
            f"python3 {_GAMING_SERVER_SCRIPT} "
            f"{client_ip} {rtp_port} {rtcp_srv_cli_port} {rtcp_cli_srv_port} "
            f"{ts_map_path} "
            f"> \"{srv_log}\" 2>&1 & "
            f"echo $! > \"{srv_pid}\""
            "'"
        )
        srv_node.cmd(srv_cmd)
        time.sleep(1)

        cli_cmd = (
            "sh -lc '"
            f"python3 {_GAMING_CLIENT_SCRIPT} "
            f"{server_ip} {rtp_port} {rtcp_srv_cli_port} {rtcp_cli_srv_port} "
            f"{ts_map_path} "
            f"> \"{cli_log}\" 2>&1 & "
            f"echo $! > \"{cli_pid}\""
            "'"
        )
        cli_node.cmd(cli_cmd)

        session = {
            "server":            server_host,
            "client":            client_host,
            "server_ip":         server_ip,
            "client_ip":         client_ip,
            "rtp_port":          rtp_port,
            "rtcp_srv_cli_port": rtcp_srv_cli_port,
            "rtcp_cli_srv_port": rtcp_cli_srv_port,
            "ts_map_path":       ts_map_path,
        }
        sessions.append(session)

        log_event(
            events_file, "gaming_start",
            f"server={server_host}({server_ip}) client={client_host}({client_ip}) "
            f"rtp_port={rtp_port} rtcp_s2c={rtcp_srv_cli_port} rtcp_c2s={rtcp_cli_srv_port}",
        )

        print(f"  [gaming] {server_host}({server_ip}) -> {client_host}({client_ip}) "
              f"RTP={rtp_port} RTCP(S->C)={rtcp_srv_cli_port} RTCP(C->S)={rtcp_cli_srv_port}")
        print(f"           server log: {srv_log}")
        print(f"           client log: {cli_log}")

    gaming_servers = sorted({s["server"] for s in sessions})
    print(f"\nCloud gaming started: {len(sessions)} session(s) from {len(gaming_servers)} server(s) "
          f"{gaming_servers}")

    return {"server": gaming_servers, "sessions": sessions}


def stop_gaming_traffic(net, pid_dir: str, events_file: str):
    if not os.path.isdir(pid_dir):
        return
    print("\nStopping cloud-gaming traffic...")
    name_to_node = {n.name: n for n in net.values()}
    for pidname in os.listdir(pid_dir):
        if not pidname.endswith(".pid"):
            continue
        if not (pidname.startswith("gaming_server_") or pidname.startswith("gaming_client_")):
            continue
        pidpath = os.path.join(pid_dir, pidname)
        if pidname.startswith("gaming_client_"):
            node_name = pidname[len("gaming_client_"):-4]
        else:
            inner = pidname[len("gaming_server_"):-4]
            node_name = inner.split("_to_")[0]
        node = name_to_node.get(node_name)
        if not node:
            continue
        node.cmd(f"sh -lc 'kill $(cat \"{pidpath}\") 2>/dev/null || true'")
    for node in net.values():
        node.cmd("sh -lc 'pkill -f gaming_server.py 2>/dev/null || true'")
        node.cmd("sh -lc 'pkill -f gaming_client.py 2>/dev/null || true'")
    log_event(events_file, "gaming_stop", "all sessions stopped")
    print("Cloud-gaming traffic stopped.")

# =========================
# Gaming log parsers
# =========================

_RE_GAMING_SERVER = re.compile(
    r"^\[(?P<ts>\d+)\]\s+"
    r"frames=(?P<frames>\d+)\s+"
    r"kf=(?P<kf>\d+)\s+"
    r"pkts=(?P<pkts>\d+)\s+"
    r"bitrate=(?P<bitrate>[\d.]+)kbps\s+"
    r"encode_avg=(?P<enc_avg>[\d.]+)ms\s+"
    r"encode_max=(?P<enc_max>[\d.]+)ms\s+"
    r"frame_jitter=(?P<frame_jitter>[\d.]+)ms\s+"
    r"au_avg=(?P<au_avg>[\d.]+)B\s+"
    r"\|\s+RTCP:\s+rtt=(?P<rtt>\S+)\s+"
    r"loss=(?P<loss>[\d.]+)%\s+"
    r"remote_jitter=(?P<remote_jitter>[\d.]+)\s+"
    r"cumulative_lost=(?P<cum_lost>\d+)"
)

_GAMING_SERVER_FIELDS = [
    "timestamp_ms",
    "frames", "keyframes", "packets", "bitrate_kbps",
    "encode_avg_ms", "encode_max_ms", "frame_jitter_ms", "au_avg_bytes",
    "rtcp_rtt_ms", "rtcp_loss_pct", "rtcp_remote_jitter", "rtcp_cumulative_lost",
]

def convert_gaming_server_log_to_csv(log_path: str, out_path: str) -> int:
    rows = []
    with open(log_path, "r", errors="replace") as f:
        for raw in f:
            m = _RE_GAMING_SERVER.match(raw.strip())
            if not m:
                continue
            rtt_raw = m.group("rtt")
            try:
                rtt_ms = float(rtt_raw.replace("ms", ""))
            except ValueError:
                rtt_ms = ""
            rows.append({
                "timestamp_ms":         int(m.group("ts")),
                "frames":               int(m.group("frames")),
                "keyframes":            int(m.group("kf")),
                "packets":              int(m.group("pkts")),
                "bitrate_kbps":         float(m.group("bitrate")),
                "encode_avg_ms":        float(m.group("enc_avg")),
                "encode_max_ms":        float(m.group("enc_max")),
                "frame_jitter_ms":      float(m.group("frame_jitter")),
                "au_avg_bytes":         float(m.group("au_avg")),
                "rtcp_rtt_ms":          rtt_ms,
                "rtcp_loss_pct":        float(m.group("loss")),
                "rtcp_remote_jitter":   float(m.group("remote_jitter")),
                "rtcp_cumulative_lost": int(m.group("cum_lost")),
            })
    if not rows:
        return 0
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", newline="") as out:
        w = csv.DictWriter(out, fieldnames=_GAMING_SERVER_FIELDS)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in _GAMING_SERVER_FIELDS})
    return len(rows)

_RE_GAMING_CLIENT = re.compile(
    r"^\[(?P<ts>\d+)\]\s+"
    r"pkts=(?P<pkts>\d+)\s+"
    r"lost=(?P<lost>\d+)\s+"
    r"reord=(?P<reord>\d+)\s+"
    r"bitrate=(?P<bitrate>[\d.]+)kbps\s+"
    r"frames=(?P<frames>\d+)\s+"
    r"decode_avg=(?P<dec_avg>[\d.]+)ms\s+"
    r"decode_max=(?P<dec_max>[\d.]+)ms\s+"
    r"net_jitter=(?P<net_jitter>[\d.]+)ms\s+"
    r"e2e_avg=(?P<e2e_avg>[\d.]+)ms\s+"
    r"e2e_max=(?P<e2e_max>[\d.]+)ms\s+"
    r"e2e_jitter=(?P<e2e_jitter>[\d.]+)ms\s+"
    r"\|\s+RTCP:\s+rfc3550_jitter=(?P<rtcp_jitter>[\d.]+)ms\s+"
    r"loss=(?P<loss>[\d.]+)%\s+"
    r"cumulative_lost=(?P<cum_lost>\d+)\s+"
    r"got_sr=(?P<got_sr>\S+)"
)

_GAMING_CLIENT_FIELDS = [
    "timestamp_ms",
    "packets", "lost", "reordered", "bitrate_kbps", "frames_decoded",
    "decode_avg_ms", "decode_max_ms", "net_jitter_ms",
    "e2e_avg_ms", "e2e_max_ms", "e2e_jitter_ms",
    "rtcp_jitter_ms", "rtcp_loss_pct", "rtcp_cumulative_lost", "rtcp_got_sr",
]

def convert_gaming_client_log_to_csv(log_path: str, out_path: str) -> int:
    rows = []
    with open(log_path, "r", errors="replace") as f:
        for raw in f:
            m = _RE_GAMING_CLIENT.match(raw.strip())
            if not m:
                continue
            rows.append({
                "timestamp_ms":         int(m.group("ts")),
                "packets":              int(m.group("pkts")),
                "lost":                 int(m.group("lost")),
                "reordered":            int(m.group("reord")),
                "bitrate_kbps":         float(m.group("bitrate")),
                "frames_decoded":       int(m.group("frames")),
                "decode_avg_ms":        float(m.group("dec_avg")),
                "decode_max_ms":        float(m.group("dec_max")),
                "net_jitter_ms":        float(m.group("net_jitter")),
                "e2e_avg_ms":           float(m.group("e2e_avg")),
                "e2e_max_ms":           float(m.group("e2e_max")),
                "e2e_jitter_ms":        float(m.group("e2e_jitter")),
                "rtcp_jitter_ms":       float(m.group("rtcp_jitter")),
                "rtcp_loss_pct":        float(m.group("loss")),
                "rtcp_cumulative_lost": int(m.group("cum_lost")),
                "rtcp_got_sr":          m.group("got_sr"),
            })
    if not rows:
        return 0
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", newline="") as out:
        w = csv.DictWriter(out, fieldnames=_GAMING_CLIENT_FIELDS)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in _GAMING_CLIENT_FIELDS})
    return len(rows)

def convert_video_log(src: str, dst: str) -> int:
    """goDASH's logDownload.txt (one row per segment, columns separated by spaces) -> CSV.

    Keeps the first layout.VIDEO_COLUMNS columns, Seg_# to Seg_Repl, and renames Arr_time, the
    arrival time of the segment in epoch ms, to timestamp_ms like every other clean file. Returns
    the number of segments."""
    with open(src) as f:
        rows = [line.split() for line in f if line.strip()]
    if not rows:
        return 0
    header = rows[0][:layout.VIDEO_COLUMNS]
    header = ["timestamp_ms" if h == "Arr_time" else h for h in header]
    with open(dst, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        for r in rows[1:]:
            if len(r) >= layout.VIDEO_COLUMNS:
                w.writerow(r[:layout.VIDEO_COLUMNS])
    return len(rows) - 1


def convert_all_video_logs(video_dir: str, video_clean_dir: str):
    """Every goDASH log under raw/applications/video/godash_logs/ -> clean/applications/video/<client>.csv."""
    os.makedirs(video_clean_dir, exist_ok=True)
    root = os.path.join(video_dir, "godash_logs")
    if not os.path.isdir(root):
        return
    for name in sorted(os.listdir(root)):
        src = os.path.join(root, name, "files", "logDownload.txt")
        if not os.path.exists(src):
            continue
        client = name.rsplit("_", 1)[0]                 # h_3_2_vod -> h_3_2
        try:
            n = convert_video_log(src, os.path.join(video_clean_dir, client + ".csv"))
            print(f"[VIDEO] {name}: {n} segments -> {client}.csv")
        except Exception as e:
            print(f"[VIDEO] {name}: not converted ({e})")


def convert_all_gaming_logs(gaming_dir: str, gaming_clean_dir: str):
    print("\nConverting gaming logs -> clean CSV ...")
    os.makedirs(gaming_clean_dir, exist_ok=True)
    nfiles = total_rows = 0
    for name in os.listdir(gaming_dir):
        src = os.path.join(gaming_dir, name)
        dst = os.path.join(gaming_clean_dir, name.replace(".log", ".csv"))
        if name.endswith("_server.log"):
            converter = convert_gaming_server_log_to_csv
        elif name.endswith("_client.log"):
            converter = convert_gaming_client_log_to_csv
        else:
            continue
        try:
            n = converter(src, dst)
            print(f"  {name} -> {os.path.basename(dst)} ({n} rows)")
            total_rows += n
            nfiles += 1
        except Exception as e:
            print(f"  FAILED {name}: {e}")
    print(f"Done. Converted {nfiles} file(s), {total_rows} total rows.")

# =========================
# TCP Congestion Control assignment
# =========================

CC_ALGORITHMS = ["cubic", "bbr", "reno"]

def assign_cc(net, cc_map):
    """
    Set the TCP congestion control of each h_* host from {host: cc}.
    Hosts missing from the map are left alone. The choice shows up in the
    ss -ti logs (cc column).
    """
    print("\nAssigning TCP CC algorithms:")
    for host in [n for n in net.values() if n.name.startswith("h_")]:
        cc = cc_map.get(host.name)
        if cc is None:
            continue
        out = host.cmd(f"sysctl -w net.ipv4.tcp_congestion_control={cc}")
        if "error" in out.lower() or "invalid" in out.lower():
            raise RuntimeError(f"{host.name}: cannot set tcp_congestion_control={cc}: {out.strip()}")
        print(f"  {host.name} -> {cc}")


def assign_random_cc(net, seed=None):
    """Random CC per host (kept for callers that do not use scenario files)."""
    rng = random.Random(seed)
    hosts = [n.name for n in net.values() if n.name.startswith("h_")]
    assign_cc(net, {h: rng.choice(CC_ALGORITHMS) for h in hosts})

# =========================
# AQM assignment (routers)
# =========================

AQM_ALGORITHMS = ["pfifo", "red", "codel"]

AQM_PARAMS = {
    "codel": {"limit": 1000, "target_ms": 5, "interval_ms": 100},
    "red":   {"limit": 1500000, "min": 450000, "max": 1350000,
              "avpkt": 1500, "burst": 500, "bandwidth_mbit": 20},
}


def _aqm_child_cmd(aqm, params):
    p = dict(AQM_PARAMS[aqm])
    p.update(params or {})
    if aqm == "red":
        return (f"red limit {int(p['limit'])} min {int(p['min'])} max {int(p['max'])} "
                f"avpkt {int(p['avpkt'])} burst {int(p['burst'])} adaptive "
                f"bandwidth {int(p['bandwidth_mbit'])}Mbit")
    if aqm == "codel":
        return (f"codel limit {int(p['limit'])} target {p['target_ms']}ms "
                f"interval {p['interval_ms']}ms")
    raise ValueError(f"no child qdisc for aqm {aqm!r}")


def apply_aqm(net, intf_assignment, aqm_params=None, experiment_dir=None):
    """
    Install AQMs on router interfaces.
      intf_assignment : [(router_name, intf_name, aqm)]  aqm in AQM_ALGORITHMS
      aqm_params      : {"codel": {...}, "red": {...}} overriding AQM_PARAMS

    pfifo keeps the existing htb -> netem hierarchy. red / codel re-add the
    netem leaf (same delay and packet limit) and hang the AQM under it as
    handle 20:.
    Writes setup/queue_disciplines.csv (interface, aqm) of the run folder so that
    convert_all_logs() can label interfaces without an AQM line. Returns the
    sidecar path or None.
    """
    aqm_params = aqm_params or {}
    rows = []
    print("\nAssigning AQM algorithms to routers:")
    for router_name, intf, aqm in intf_assignment:
        router = net[router_name]
        rows.append({"interface": intf, "aqm": aqm})
        if aqm == "pfifo":
            print(f"  {router.name}:{intf} -> pfifo (unchanged)")
            continue
        tc_out = router.cmd(f"tc qdisc show dev {intf}")
        # the data path's netem, not the OSPF class's; tc prints us, ms or s, and no delay at all for 0
        delay_ms = 0
        m = re.search(r"qdisc netem \S+ parent 5:1 .*?delay\s+([0-9.]+)(us|ms|s)\b", tc_out)
        if m:
            delay_ms = _to_ms(m.group(1), m.group(2))
        limit = 1000
        m = re.search(r"qdisc netem \S+ parent 5:1 limit (\d+)", tc_out)
        if m:
            limit = int(m.group(1))
        parent_handle = "5:1"
        parents = [m2.group(1) for m2 in re.finditer(r"qdisc netem\s+\S+\s+parent\s+(\S+)", tc_out)
                   if m2.group(1) != OSPF_CLASS]
        if parents:
            parent_handle = parents[0]
        router.cmd(f"tc qdisc del dev {intf} parent {parent_handle} 2>/dev/null || true")
        router.cmd(f"tc qdisc add dev {intf} parent {parent_handle} handle 10: netem delay {delay_ms}ms limit {limit}")
        out = router.cmd(f"tc qdisc add dev {intf} parent 10:1 handle 20: "
                         + _aqm_child_cmd(aqm, aqm_params.get(aqm)))
        if out.strip():
            raise RuntimeError(f"{router.name}:{intf}: tc refused {aqm}: {out.strip()}")
        print(f"  {router.name}:{intf} -> {aqm} (delay preserved: {delay_ms}ms)")

    sidecar_path = None
    if experiment_dir and rows:
        sidecar_path = layout.run_paths(experiment_dir)["queue_disciplines"]
        with open(sidecar_path, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=["interface", "aqm"])
            w.writeheader()
            w.writerows(rows)
        print(f"  AQM assignment saved -> {sidecar_path}")
    return sidecar_path


def assign_aqm_by_link(net, aqm_map, aqm_params=None, experiment_dir=None):
    """
    aqm_map: {"router:neighbor": aqm} (scenario.resolve_aqm). The interface is
    the router's end of the link to that neighbor. Returns (sidecar_path,
    {"router-ethN": aqm}).
    """
    intf_assignment, by_intf = [], {}
    for key, aqm in aqm_map.items():
        router, nb = key.split(":", 1)
        pairs = net[router].connectionsTo(net[nb])
        if not pairs:
            raise RuntimeError(f"aqm {key}: {router} has no interface towards {nb}")
        for i1, _ in pairs:
            intf_assignment.append((router, i1.name, aqm))
            by_intf[i1.name] = aqm
    intf_assignment.sort(key=lambda t: (t[0], t[1]))
    return apply_aqm(net, intf_assignment, aqm_params, experiment_dir), by_intf


def assign_random_aqm(net, seed=None, experiment_dir=None):
    """Random AQM per router interface (kept for callers that do not use scenario files)."""
    rng = random.Random(seed)
    intf_assignment = []
    for router in [n for n in net.values() if not n.name.startswith("h_")]:
        for intf in [i.name for i in router.intfList() if i.name != "lo"]:
            intf_assignment.append((router.name, intf, rng.choice(AQM_ALGORITHMS)))
    return apply_aqm(net, intf_assignment, experiment_dir=experiment_dir)
