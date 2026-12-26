"""
ip_topohub.py  (Python 3.8 compatible)

TopoHub -> IPMininet adapter:
- TopoHub nodes become IPMininet routers
- Hosts hang off routers, any number per router. The caller says which:
  hosts=[("h_12_1", "12"), ("h_12_2", "12"), ...] (keyword of the topology
  class; scenario.assign_hosts builds the list). A host is named
  h_<router id>_<k>: the k-th host on that router. Without the keyword every
  router gets one host, h_<router id>_1.
- OSPF enabled on all routers (area 0)
- Per-link shaping, the same in both directions. link_capacity and link_delay
  (keywords of the topology class; the scenario's links block) say how each
  link gets its values: a number for every link, a list to pick from, or
  {"range": [low, high]} for a uniform draw. See draw_link_value.
- host_bw={"h_7": 100, ...} (keyword of the topology class) sets the capacity
  of those hosts' own links instead, e.g. for servers. The random draw for
  such a link is still made, so every other link gets the same value with
  or without it.
- Link configs are stored on the topo object (topo.link_configs) so
  run_exps.py can write them into the experiment folder after it's created.
- Importing this module makes IPMininet's address allocation repeatable
  (see _interfaces_by_name).
"""

# ---- Python 3.8 compatibility for topohub (importlib.resources.files) ----
import importlib.resources as ir
if not hasattr(ir, "files"):
    import importlib_resources  # pip install importlib_resources
    ir.files = importlib_resources.files
    ir.as_file = importlib_resources.as_file

import random
import topohub
from ipmininet.iptopo import IPTopo
from ipmininet.router.config import OSPF
from ipmininet.link import IPLink
from ipmininet.ipnet import BroadcastDomain


# IPMininet gives the interfaces of a link their addresses in the order it iterates a set of interface
# objects, and that order follows where the objects happen to sit in memory. Which end of a link got .1 and
# which .2 therefore changed from run to run, also with the same seed and scenario (28 of 73 addresses between
# two runs of one file). The routers pick among equal-cost next hops by hashing the packet's addresses, so a
# replay could route some flows over other links than the run it replays. Sorted by name, the order is the
# same every time: on a host link the router's interface comes first.
def _interfaces_by_name(self):
    return iter(sorted(self.interfaces, key=lambda i: (i.node.name, i.name)))


BroadcastDomain.__iter__ = _interfaces_by_name


# ─────────────────────────────────────────────
# Link capacity and delay
# ─────────────────────────────────────────────
# Used when the caller gives none: the scenario's defaults (scenario.DEFAULTS["links"]).
DEFAULT_CAPACITY_MBPS = {"range": [10, 20]}
DEFAULT_DELAY_MS      = {"range": [1, 5]}


def _whole(x) -> bool:
    return float(x).is_integer()


def draw_link_value(spec, decimals: int = 2):
    """
    One link's capacity or delay from its scenario value, drawn from the global RNG (run_exps seeds it
    with the run's seed):
        15                    that value, no draw
        [10, 100]             one of the list
        {"range": [10, 20]}   uniform between the two; whole numbers when both ends are whole
                              (random.randint, as before the range was configurable, so a seed
                              still gives the same links), else `decimals` decimals
    Delays are drawn with one decimal: tc reports a delay to 0.1 ms, and the AQM set-up and the delay
    fault put back the delay they read from it.
    """
    if isinstance(spec, dict):
        lo, hi = spec["range"]
        v = random.randint(int(lo), int(hi)) if _whole(lo) and _whole(hi) else round(random.uniform(lo, hi), decimals)
    elif isinstance(spec, list):
        v = random.choice(spec)
    else:
        v = spec
    return int(v) if _whole(v) else round(v, decimals)


def describe_link_value(spec, unit: str) -> str:
    """The scenario value in words, for setup/topology.txt and --check."""
    if isinstance(spec, dict):
        lo, hi = spec["range"]
        return f"{lo}–{hi} {unit}"
    if isinstance(spec, list):
        return f"one of {', '.join(str(x) for x in spec)} {unit}"
    return f"{spec} {unit}"


def host_name(router, k: int) -> str:
    """Name of the k-th host (k >= 1) attached to `router`."""
    return f"h_{router}_{k}"


class Demands(dict):
    def __missing__(self, key):
        return 0.0

    @property
    def maximum(self):
        try:
            return self.__maximum
        except AttributeError:
            try:
                self.__maximum = max(self.values())
            except ValueError:
                self.__maximum = 0.0
            return self.__maximum


class JSONIPTopo(IPTopo):
    demands = Demands()
    topo_json = {}
    name = "unknown"

    def build(self, *args, **params):
        _ = args
        topo = self.topo_json
        host_bw = params.pop("host_bw", None) or {}     # {host name: Mbit/s}: fixed capacity for these host links
        hosts = params.pop("hosts", None)               # [(host name, router id)], in creation order
        capacity = params.pop("link_capacity", None)    # scenario value, see draw_link_value
        delay_spec = params.pop("link_delay", None)
        capacity = DEFAULT_CAPACITY_MBPS if capacity is None else capacity
        delay_spec = DEFAULT_DELAY_MS if delay_spec is None else delay_spec
        self.link_capacity, self.link_delay = capacity, delay_spec   # for setup/topology.txt

        routers = []
        # link_configs is stored on the instance so run_exps.py can log it
        # into the experiment folder once that folder exists.
        self.link_configs = []   # [ {src, dst, bw_mbps, delay_ms} ]
        self.node_roles   = {}   # filled in partially here; run_exps adds roles

        # ── Routers ──────────────────────────────────────────────────────────
        for node in topo.get("nodes", []):
            rid = str(node["id"])
            r = self.addRouter(rid)
            routers.append(r)
            r.addDaemon(OSPF)
            self.node_roles[rid] = "router"

        # ── Hosts, each on its own link to its router ────────────────────────
        if hosts is None:
            hosts = [(host_name(rid, 1), rid) for rid in self.node_roles]
        self.host_router = {}    # {host name: router id}
        for hname, rid in hosts:
            rid = str(rid)
            if self.node_roles.get(rid) != "router":
                raise ValueError(f"host {hname}: no router {rid!r} in topology {self.name}")
            if hname in self.node_roles:
                raise ValueError(f"host {hname} is listed twice")
            self.addHost(hname)
            self.node_roles[hname] = "host"  # refined later in run_exps.py
            self.host_router[hname] = rid

            bw    = draw_link_value(capacity)
            delay = draw_link_value(delay_spec, decimals=1)
            if hname in host_bw:
                bw = host_bw[hname]

            self.addLink(
                hname, rid,
                cls=IPLink,
                delay=f"{delay}ms",
                bw=bw,
            )

            self.link_configs.append({
                "src": hname,
                "dst": rid,
                "bw_mbps": bw,
                "delay_ms": delay,
            })

        # ── Router-router links ───────────────────────────────────────────────
        for edge in topo.get("edges", []):
            src = str(edge["source"])
            dst = str(edge["target"])

            bw    = int(edge["bw"])    if "bw"    in edge else draw_link_value(capacity)
            delay = int(edge["delay"]) if "delay" in edge else draw_link_value(delay_spec, decimals=1)

            link_kwargs = {
                "cls": IPLink,
                "delay": f"{delay}ms",
                "bw": bw,
                "max_queue_size": edge.get("max_queue_size", 1000),
            }
            for k in ("loss", "jitter"):
                if k in edge:
                    link_kwargs[k] = edge[k]

            self.addLink(src, dst, **link_kwargs)

            self.link_configs.append({
                "src": src,
                "dst": dst,
                "bw_mbps": bw,
                "delay_ms": delay,
            })

        # ── OSPF area 0 ──────────────────────────────────────────────────────
        if routers:
            self.addOSPFArea(routers=routers, area=0)

        super().build(**params)


def make_topo_class_from_json(name, topo):
    cls_name = name.title().replace("/", "_")
    return type(str(cls_name), (JSONIPTopo,), {"name": name, "topo_json": topo})


class TopoClsDict(dict):
    def __missing__(self, key):
        topo = topohub.get(key)
        cls = make_topo_class_from_json(key, topo)
        self[key] = cls
        return cls


class TopoNamedClsDict(dict):
    def __missing__(self, key):
        topo = topohub.get(key, use_names=True)
        cls = make_topo_class_from_json(key, topo)
        self[key] = cls
        return cls


TOPO_CLS = TopoClsDict()
TOPO_NAMED_CLS = TopoNamedClsDict()