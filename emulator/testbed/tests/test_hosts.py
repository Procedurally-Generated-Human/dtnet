#!/usr/bin/env python3
"""
Checks for the host model (any number of hosts per router, servers without a
type): which host is told to run what. The helpers are driven with a fake
network that records every command, so no Mininet is needed.

    ./run.sh python3 -B tests/test_hosts.py        (in the container)
    python3 -B tests/test_hosts.py                 (on any host with python3)
"""
import importlib.util
import os
import re
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))


def load(name):
    """A module of the testbed without importing ipmininet."""
    spec = importlib.util.spec_from_file_location(name, os.path.join(os.path.dirname(HERE), name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


helpers = load("helpers")
video_helpers = load("video_helpers")
helpers.time.sleep = lambda s: None          # the helpers pause between commands; nothing to wait for here
video_helpers.sleep = lambda s: None
results = []


def case(fn):
    try:
        fn()
        results.append((fn.__name__, None))
    except AssertionError as e:
        results.append((fn.__name__, str(e) or "assertion failed"))
    return fn


# ── a network that only records ──────────────────────────────────────────────
class Intf:
    def __init__(self, node, name):
        self.node, self.name = node, name


class Link:
    def __init__(self, a, b):
        self.intf1, self.intf2 = a, b


class Node:
    def __init__(self, name, ip, pid):
        self.name, self._ip, self.pid = name, ip, pid
        self.cmds, self.links = [], []
        self.reply = lambda cmd: ""

    def IP(self):
        return self._ip

    def cmd(self, cmd):
        self.cmds.append(cmd)
        return self.reply(cmd)

    def connectionsTo(self, other):
        out = []
        for l in self.links:
            if l.intf1.node is self and l.intf2.node is other:
                out.append((l.intf1, l.intf2))
            elif l.intf2.node is self and l.intf1.node is other:
                out.append((l.intf2, l.intf1))
        return out


class Net(dict):
    """routers: ids; hosts: {name: router}; edges: [(router, router)]"""
    def __init__(self, routers, hosts, edges=()):
        super().__init__()
        self.links = []
        n = [0]
        for r in routers:
            self[r] = Node(r, f"10.9.{len(self)}.1", 1000 + len(self))
        for h, r in hosts.items():
            self[h] = Node(h, f"10.0.{len(self)}.1", 1000 + len(self))
            self._link(h, r, n)
        for a, b in edges:
            self._link(a, b, n)

    def _link(self, a, b, n):
        n[0] += 1
        l = Link(Intf(self[a], f"{a}-eth{n[0]}"), Intf(self[b], f"{b}-eth{n[0]}"))
        self.links.append(l)
        self[a].links.append(l)
        self[b].links.append(l)


def small_net():
    # router 3 has a server and two clients; router 5 a server; router 7 three clients
    return Net(["3", "5", "7"],
               {"h_3_1": "3", "h_3_2": "3", "h_3_3": "3", "h_5_1": "5", "h_7_1": "7", "h_7_2": "7", "h_7_3": "7"},
               edges=[("3", "5"), ("5", "7")])


# ── bulk transfer ────────────────────────────────────────────────────────────
@case
def bulk_each_client_is_fed_by_its_own_server():
    net = small_net()
    servers, clients = ["h_3_1", "h_5_1"], ["h_3_2", "h_7_1", "h_7_2", "h_7_3"]
    server_of = {"h_3_2": "h_3_1", "h_7_1": "h_5_1", "h_7_2": "h_3_1", "h_7_3": "h_5_1"}
    cc = {"h_3_2": "bbr", "h_7_1": "reno", "h_7_2": "cubic", "h_7_3": "bbr"}
    with tempfile.TemporaryDirectory() as tmp:
        info = helpers.start_iperf2_traffic(net, traffic_dir=tmp, plan_file=os.path.join(tmp, "plan.txt"), pid_dir=tmp,
                                            seed=5, port=5001, server_hosts=servers, client_hosts=clients,
                                            cc_map=cc, client_server=server_of)
        plan = open(os.path.join(tmp, "plan.txt")).read()
    assert info["client_server_host"] == server_of, info["client_server_host"]
    assert info["client_to_server"] == {c: net[s].IP() for c, s in server_of.items()}
    # every client runs one receiver and nothing else
    for c in clients:
        cmds = net[c].cmds
        assert len(cmds) == 1 and "iperf -s -p 5001" in cmds[0] and f"{c}_client.log" in cmds[0], (c, cmds)
    # every server runs one sender loop per client of its own, aimed at that client, with that client's algorithm
    for s in servers:
        mine = [c for c in clients if server_of[c] == s]
        loops = net[s].cmds
        assert len(loops) == len(mine), (s, len(loops), mine)
        for c, loop in zip(mine, loops):
            assert f'dst="{net[c].IP()}"' in loop and f'srv="{net[s].IP()}"' in loop, (s, c)
            assert f"-Z {cc[c]} " in loop and f"{c}_sender.log" in loop and f"[CLIENT {c}]" in loop, (s, c)
            assert f"nsenter -t {net[c].pid} -n ss -K sport = 5001 dst {net[s].IP()}" in loop, (s, c)
            assert f"traffic_client_{c}.pid" in loop
    for r in ("3", "5", "7"):
        assert net[r].cmds == [], "routers run nothing"
    for c, s in server_of.items():
        assert re.search(rf"^\s+{c} ip=\S+ <- server={s} \({re.escape(net[s].IP())}\)", plan, re.M), plan


@case
def bulk_refuses_a_server_that_is_not_one():
    net = small_net()
    with tempfile.TemporaryDirectory() as tmp:
        try:
            helpers.start_iperf2_traffic(net, traffic_dir=tmp, plan_file=os.path.join(tmp, "p"), pid_dir=tmp, seed=1,
                                         server_hosts=["h_3_1"], client_hosts=["h_7_1"],
                                         client_server={"h_7_1": "h_5_1"})
            assert False, "expected ValueError"
        except ValueError as e:
            assert "h_5_1 is not among the servers" in str(e), e
    assert all(n.cmds == [] for n in net.values()), "nothing may be started before the check"


# ── gaming ───────────────────────────────────────────────────────────────────
@case
def gaming_one_session_per_pair_on_its_own_ports():
    net = small_net()
    pairs = [("h_3_1", "h_3_2"), ("h_5_1", "h_7_1"), ("h_3_1", "h_7_2"), ("h_5_1", "h_7_3")]
    with tempfile.TemporaryDirectory() as tmp:
        ev = os.path.join(tmp, "events.csv")
        out = helpers.start_gaming_traffic(net, gaming_dir=tmp, pid_dir=tmp, events_file=ev, pairs=pairs,
                                           base_port=5190, reserved_ports=(5001, 5201, 443))
    s = out["sessions"]
    assert [(x["server"], x["client"]) for x in s] == pairs
    # 5190.., then the block 5200..5202 is skipped because 5201 is taken, then 5210, 5220
    assert [x["rtp_port"] for x in s] == [5190, 5210, 5220, 5230], [x["rtp_port"] for x in s]
    assert out["server"] == ["h_3_1", "h_5_1"]
    for x in s:
        srv_cmds = [c for c in net[x["server"]].cmds if "gaming_server.py" in c and f" {x['rtp_port']} " in c]
        cli_cmds = [c for c in net[x["client"]].cmds if "gaming_client.py" in c]
        assert len(srv_cmds) == 1 and f"gaming_server.py {x['client_ip']} {x['rtp_port']} " in srv_cmds[0], x
        assert f"{x['server']}_to_{x['client']}_server.log" in srv_cmds[0]
        assert len(cli_cmds) == 1 and f"gaming_client.py {x['server_ip']} {x['rtp_port']} " in cli_cmds[0], x
        assert x["server_ip"] == net[x["server"]].IP() and x["client_ip"] == net[x["client"]].IP()
    assert len(net["h_3_1"].cmds) == 2 and len(net["h_5_1"].cmds) == 2


@case
def gaming_old_call_form_still_works():
    net = small_net()
    with tempfile.TemporaryDirectory() as tmp:
        out = helpers.start_gaming_traffic(net, gaming_dir=tmp, pid_dir=tmp, events_file=os.path.join(tmp, "e.csv"),
                                           server_host="h_5_1", client_hosts=["h_7_1", "h_7_2"], base_port=6000)
    assert [(x["server"], x["client"], x["rtp_port"]) for x in out["sessions"]] == \
        [("h_5_1", "h_7_1", 6000), ("h_5_1", "h_7_2", 6010)]


# ── video ────────────────────────────────────────────────────────────────────
def _video_net():
    net = small_net()
    for name in ("h_3_1", "h_5_1"):
        net[name].reply = lambda cmd: "HTTP=200" if "curl" in cmd else ""
    return net


@case
def video_each_client_streams_from_its_own_server():
    net = _video_net()
    here = os.path.dirname(HERE)
    server_of = {"h_3_2": "h_5_1", "h_7_1": "h_3_1", "h_7_2": "h_5_1"}
    with tempfile.TemporaryDirectory() as tmp:
        info = video_helpers.start_video_streaming(
            net, video_dir=tmp, pid_dir=tmp, godash_bin="/opt/godash/godash",
            godash_config=os.path.join(here, "godash_configure.json"),
            server_hosts=["h_3_1", "h_5_1"], vod_client_hosts=["h_3_2", "h_7_1"], lll_client_hosts=["h_7_2"],
            client_server=server_of)
        for c, s in server_of.items():
            label = "lll" if c == "h_7_2" else "vod"
            cfg = open(os.path.join(tmp, "configs", f"config_{c}_{label}.json")).read()
            assert f"https://{net[s].IP()}/" in cfg, (c, s)
    assert {c: i["server"] for c, i in info["clients"].items()} == server_of
    # one web server per server host, started on that host, serving its own address
    for s in ("h_3_1", "h_5_1"):
        starts = [c for c in net[s].cmds if " start --config " in c]
        assert len(starts) == 1 and f"Caddyfile_{s}" in starts[0], (s, starts)
    # leftovers are killed once, before any server starts (all hosts share one process table)
    kills = [(n.name, i) for n in net.values() for i, c in enumerate(n.cmds) if "pkill -f" in c]
    assert kills == [("h_3_1", 0)], kills
    # the reachability probe goes from a client to its own server only
    for c, s in server_of.items():
        other = net["h_3_1" if s == "h_5_1" else "h_5_1"].IP()
        assert not any("curl" in cmd and other in cmd for cmd in net[c].cmds), (c, net[c].cmds)
    # clients run goDASH, servers do not
    assert all(any("godash" in cmd for cmd in net[c].cmds) for c in server_of)
    assert not any("godash --config" in cmd for s in ("h_3_1", "h_5_1") for cmd in net[s].cmds)


@case
def video_run_stops_when_a_server_does_not_answer():
    net = _video_net()
    net["h_5_1"].reply = lambda cmd: "HTTP=000" if "curl" in cmd else ""
    here = os.path.dirname(HERE)
    with tempfile.TemporaryDirectory() as tmp:
        try:
            video_helpers.start_video_streaming(
                net, video_dir=tmp, pid_dir=tmp, godash_bin="/opt/godash/godash",
                godash_config=os.path.join(here, "godash_configure.json"),
                server_hosts=["h_3_1", "h_5_1"], vod_client_hosts=["h_7_1"], lll_client_hosts=[],
                client_server={"h_7_1": "h_5_1"})
            assert False, "expected RuntimeError"
        except RuntimeError as e:
            assert "h_5_1" in str(e) and "does not serve" in str(e), e
    assert not any("godash" in cmd for cmd in net["h_7_1"].cmds), "no client may start against a dead server"


@case
def video_refuses_a_server_without_a_web_server():
    net = _video_net()
    here = os.path.dirname(HERE)
    with tempfile.TemporaryDirectory() as tmp:
        try:
            video_helpers.start_video_streaming(
                net, video_dir=tmp, pid_dir=tmp, godash_bin="/opt/godash/godash",
                godash_config=os.path.join(here, "godash_configure.json"),
                server_hosts=["h_3_1"], vod_client_hosts=["h_7_1"], lll_client_hosts=[],
                client_server={"h_7_1": "h_5_1"})
            assert False, "expected ValueError"
        except ValueError as e:
            assert "h_5_1 is not among the video servers" in str(e), e


# ── reachability ─────────────────────────────────────────────────────────────
@case
def wait_reachable_returns_when_every_pair_answers():
    net = small_net()
    rounds = {"n": 0}

    def reply(cmd):
        rounds["n"] += 1
        ips = re.findall(r"10\.0\.\d+\.1", cmd.split(";")[0])
        # the first round answers for the first address only, later rounds for all
        return "\n".join(f"REACHED {ip}" for ip in (ips[:1] if rounds["n"] == 1 else ips))
    net["h_3_1"].reply = reply
    net["h_5_1"].reply = lambda cmd: "\n".join(f"REACHED {ip}" for ip in re.findall(r"10\.0\.\d+\.1", cmd.split(";")[0]))
    waited, left = helpers.wait_reachable(net, [("h_3_1", "h_3_2"), ("h_3_1", "h_7_2"), ("h_5_1", "h_7_1"),
                                                ("h_5_1", "h_5_1")], timeout_s=30)
    assert left == [] and rounds["n"] == 2, (left, rounds)
    assert len(net["h_5_1"].cmds) == 1 and net["h_5_1"].IP() not in net["h_5_1"].cmds[0], "a host does not ping itself"
    assert net["h_3_2"].cmds == [] and net["h_7_1"].cmds == [], "only the sources ping"


@case
def wait_reachable_reports_who_stays_silent():
    net = small_net()
    net["h_3_1"].reply = lambda cmd: f"REACHED {net['h_3_2'].IP()}"
    waited, left = helpers.wait_reachable(net, [("h_3_1", "h_3_2"), ("h_3_1", "h_7_2"), ("h_5_1", "h_7_1")], timeout_s=0)
    assert left == [("h_3_1", "h_7_2"), ("h_5_1", "h_7_1")], left
    assert helpers.wait_reachable(net, [], timeout_s=5)[1] == []


# ── congestion surge ─────────────────────────────────────────────────────────
@case
def hosts_of_lists_the_hosts_on_a_router():
    net = small_net()
    assert helpers.hosts_of(net, "3") == ["h_3_1", "h_3_2", "h_3_3"]
    assert helpers.hosts_of(net, "5") == ["h_5_1"] and helpers.hosts_of(net, "7") == ["h_7_1", "h_7_2", "h_7_3"]
    assert helpers.router_neighbors(net, "5") == ["3", "7", "h_5_1"]


@case
def congestion_surge_hosts_must_sit_on_the_link_ends():
    net = small_net()
    with tempfile.TemporaryDirectory() as tmp:
        os.makedirs(os.path.join(tmp, "events"))
        ev = os.path.join(tmp, "events", "events.csv")
        for bad, frag in ((["h_3_2", "h_7_1"], "h_7_1 is not attached to router 5"),
                          (["h_5_1", "h_3_2"], "h_5_1 is not attached to router 3"),
                          (["h_3_2"], "two hosts"), (["h_3_9", "h_5_1"], "not in network")):
            try:
                helpers.schedule_congestion_fault(net, "3", "5", start_s=100, duration_s=5, events_file=ev,
                                                  surge_hosts=bad)
                assert False, f"expected ValueError for {bad}"
            except ValueError as e:
                assert frag in str(e), (bad, e)
        f = helpers.schedule_congestion_fault(net, "3", "5", start_s=100, duration_s=5, events_file=ev,
                                              surge_hosts=["h_3_3", "h_5_1"])
        f.cancel(); f.wait(timeout=5)
        assert f.params["surge_hosts"] == "h_3_3 h_5_1"
        # without names: the first host on each end
        f = helpers.schedule_congestion_fault(net, "5", "7", start_s=100, duration_s=5, events_file=ev)
        f.cancel(); f.wait(timeout=5)
        assert f.params["surge_hosts"] == "h_5_1 h_7_1"
        log = open(ev).read()
        assert "surge_hosts=h_3_3 h_5_1" in log and "," not in log.split("congestion_fault_scheduled,")[1].split("\n")[0]
        # a router without any host cannot take part
        lonely = Net(["1", "2"], {"h_1_1": "1"}, edges=[("1", "2")])
        try:
            helpers.schedule_congestion_fault(lonely, "1", "2", start_s=100, duration_s=5, events_file=ev)
            assert False, "expected ValueError"
        except ValueError as e:
            assert "router 2 has no host" in str(e), e


def _read_ts_map():
    """gaming_client.py runs on import (it needs GStreamer and five arguments), so take the one function out of its source."""
    import ast
    src = open(os.path.join(os.path.dirname(HERE), "gaming_client.py")).read()
    fn = next(n for n in ast.parse(src).body if isinstance(n, ast.FunctionDef) and n.name == "read_ts_map")
    ns = {}
    exec(compile(ast.Module(body=[fn], type_ignores=[]), "gaming_client.py", "exec"), ns)
    return ns["read_ts_map"]


@case
def gaming_send_times_survive_a_read_that_ends_inside_a_line():
    read = _read_ts_map()
    lines = [f"{1000 + i},{5_000_000_000 + i}\n" for i in range(200)]
    # wherever the server is inside a line when the client reads: before the comma (the old reader stopped for good
    # here), after it, inside the key, inside the value, right before the newline
    for cut in (4, 5, 2, 9, len(lines[50]) - 1):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "map.txt")
            open(path, "w").close()
            pos, cache = 0, {}
            assert read(path, pos, cache) == 0                      # an empty file
            with open(path, "a") as f:
                f.write("".join(lines[:50]))
            pos = read(path, pos, cache)
            with open(path, "a") as f:
                f.write(lines[50][:cut])                            # half a line is visible ...
            assert read(path, pos, cache) == pos and len(cache) == 50, cut
            with open(path, "a") as f:
                f.write(lines[50][cut:])                            # ... then the rest
            pos = read(path, pos, cache)
            for line in lines[51:]:
                with open(path, "a") as f:
                    f.write(line)
                pos = read(path, pos, cache)
            assert cache == {1000 + i: 5_000_000_000 + i for i in range(200)}, cut
            assert pos == os.path.getsize(path)
    # a malformed line costs that line only; a missing file costs nothing
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "map.txt")
        with open(path, "w") as f:
            f.write("1,10\n,20\nx,30\n4,\n\nnonsense\n5,50\n6,6")
        cache = {}
        pos = read(path, 0, cache)
        assert cache == {1: 10, 5: 50} and pos == os.path.getsize(path) - 3, (cache, pos)
        assert read(os.path.join(d, "missing.txt"), 7, cache) == 7


if __name__ == "__main__":
    bad = 0
    for name, err in results:
        print(f"  {'ok  ' if err is None else 'FAIL'} {name}" + (f": {err}" if err else ""))
        bad += err is not None
    print(f"\n{len(results) - bad}/{len(results)} passed")
    sys.exit(1 if bad else 0)
