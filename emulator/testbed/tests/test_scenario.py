"""
Unit tests for scenario.py (no Mininet). Run inside the container:
    ./run.sh python3 -B tests/test_scenario.py
"""
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import scenario  # noqa: E402

PASSED = []


def test(fn):
    PASSED.append(fn)
    return fn


def errors_of(data, topo_keys=("gabriel/15/0",)):
    """Validate a dict scenario, return the list of (where, got, msg) or [] if valid."""
    data = dict(data)
    data.setdefault("topology", list(topo_keys))
    try:
        cfg = scenario.from_dict(data, source="t")
        scenario.validate(cfg, "t")
    except scenario.ScenarioError as e:
        return e.errors
    return []


def wheres(errs):
    return [w for w, _, _ in errs]


@test
def defaults_are_valid():
    assert errors_of({}) == []


@test
def default_yaml_file_is_valid():
    cfg, _ = scenario.load(os.path.join(os.path.dirname(__file__), "..", "scenarios", "default.yaml"))
    scenario.validate(cfg, "default.yaml")


@test
def unknown_top_key():
    errs = errors_of({"topolgy": "gabriel/15/0"})
    assert wheres(errs) == ["topolgy"], errs


@test
def servers_per_type_forms():
    assert scenario.DEFAULTS["hosts"]["servers"] == {"iperf": 1, "video": 1, "gaming": 1}
    assert scenario.typed_servers(scenario.from_dict({})) and not scenario.typed_servers(scenario.from_dict({"hosts": {"servers": 3}}))
    # a type left out keeps its default; one count or list replaces the whole thing with shared servers
    assert scenario.from_dict({"hosts": {"servers": {"video": 2}}})["hosts"]["servers"] == {"iperf": 1, "video": 2, "gaming": 1}
    assert scenario.from_dict({"hosts": {"servers": 4}})["hosts"]["servers"] == 4
    assert scenario.from_dict({"hosts": {"servers": {"range": [2, 5]}}})["hosts"]["servers"] == {"range": [2, 5]}
    ok = [{"servers": {"iperf": 1, "video": 1, "gaming": 1}}, {"servers": {"video": 10}},
          {"servers": {"iperf": [3], "video": {"range": [1, 3]}, "gaming": ["h_5_1"]}},
          {"servers": {"iperf": {"count": 2}, "video": {"hosts": [3, 3]}}},
          {"servers": {"gaming": 0}, "clients": {"gaming": 0}},
          {"servers": {"video": 0}, "clients": {"vod": 0, "lll": 0}},
          {"servers": {"iperf": 0, "video": 0, "gaming": 0}, "clients": {"iperf": 0, "vod": 0, "lll": 0, "gaming": 0}},
          {"clients": {"iperf": 0, "vod": 0, "lll": 0, "gaming": 0}}]            # servers without clients are allowed
    for hosts in ok:
        assert errors_of({"hosts": hosts}) == [], (hosts, errors_of({"hosts": hosts}))
    bad = [({"servers": {"web": 1}}, "hosts.servers"), ({"servers": {"iperf": 1, "count": 2}}, "hosts.servers.count"),
           ({"servers": {"video": -1}}, "hosts.servers.video"), ({"servers": {"video": {"weight": [1, 2]}}}, "hosts.servers.video"),
           ({"servers": {"gaming": "random"}}, "hosts.servers.gaming"), ({"servers": {"iperf": [99]}}, "hosts.servers.iperf"),
           ({"servers": {"iperf": ["h_3_1"], "video": ["h_3_1"]}}, "hosts.servers.video"),
           ({"servers": {"iperf": 400, "video": 100, "gaming": 100}}, "hosts")]
    for hosts, where in bad:
        ws = wheres(errors_of({"hosts": hosts}))
        assert where in ws, (hosts, ws)
    assert "{iperf: 1, video: 1, gaming: 1}" in errors_of({"hosts": {"servers": {"web": 1}}})[0][2]
    # clients need a server of their kind
    for hosts, where, frag in (({"servers": {"video": 0}}, "hosts.servers.video", "vod and lll clients need at least one video server"),
                               ({"servers": {"iperf": 0}}, "hosts.servers.iperf", "iperf clients need at least one iperf server"),
                               ({"servers": {"gaming": {"range": [0, 2]}}}, "hosts.servers.gaming", "gaming clients need"),
                               ({"servers": {"video": 0}, "clients": {"vod": 0}}, "hosts.servers.video", "lll clients need")):
        errs = errors_of({"hosts": hosts})
        assert wheres(errs) == [where] and frag in errs[0][2], (hosts, errs)


@test
def typed_servers_serve_their_own_kind():
    view = scenario.load_topology("gabriel/15/0")
    cfg = scenario.from_dict({"hosts": {"servers": {"iperf": 2, "video": 3, "gaming": 2},
                                        "clients": {"iperf": 30, "vod": 10, "lll": 10, "gaming": 10}}})
    scenario.validate(cfg, "t")
    used = set()
    for seed in range(30):
        a = scenario.assign_hosts(view, cfg, random.Random(seed))
        assert [a["server_type"][s] for s in a["servers"]] == ["iperf"] * 2 + ["video"] * 3 + ["gaming"] * 2
        assert len({a["host_router"][s] for s in a["servers"]}) == 7             # different routers, whatever the type
        assert set(a["server_of"]) == set(scenario.all_clients(a))
        for c, srv in a["server_of"].items():
            assert a["server_type"][srv] == scenario.SERVER_TYPE_OF[scenario.client_type(a, c)], (c, srv)
        used |= {(a["servers"].index(s)) for s in a["server_of"].values()}
        assert scenario.serves_text(a, a["servers"][0]).startswith("serves ") and "vod" not in scenario.serves_text(a, a["servers"][0])
        assert "vod" in scenario.serves_text(a, a["servers"][2]) and "iperf" not in scenario.serves_text(a, a["servers"][2])
    assert used == set(range(7))                                                 # every server of a type gets clients
    # shared servers: every server can serve every type
    cfg = scenario.from_dict({"hosts": {"servers": 3, "clients": {"iperf": 30, "vod": 10, "lll": 10, "gaming": 10}}})
    seen = set()
    for seed in range(30):
        a = scenario.assign_hosts(view, cfg, random.Random(seed))
        assert set(a["server_type"].values()) == {"any"}
        seen |= {(a["servers"].index(s), scenario.client_type(a, c)) for c, s in a["server_of"].items()}
    assert len(seen) == 12, seen
    # pinned, per type: names in the order iperf, video, gaming; a name written out is never given away
    cfg = scenario.from_dict({"hosts": {"servers": {"iperf": [3], "video": [3, "h_3_1"], "gaming": [5]},
                                        "clients": {"iperf": [3, 5], "vod": 0, "lll": [7], "gaming": 1}}})
    scenario.validate(cfg, "t")
    assert scenario.pinned_placement(cfg)["servers"] == [("h_3_2", "3"), ("h_3_3", "3"), ("h_3_1", "3"), ("h_5_1", "5")]
    assert scenario.pinned_server_types(cfg) == {"h_3_2": "iperf", "h_3_3": "video", "h_3_1": "video", "h_5_1": "gaming"}
    a = scenario.assign_hosts(view, cfg, random.Random(1))
    assert a["servers"] == ["h_3_2", "h_3_3", "h_3_1", "h_5_1"] and a["iperf_clients"] == ["h_3_4", "h_5_2"]
    assert a["server_of"]["h_3_4"] == "h_3_2" and a["server_of"]["h_7_1"] in ("h_3_3", "h_3_1")
    assert a["server_of"][a["gaming_clients"][0]] == "h_5_1"


@test
def server_of_respects_server_types():
    hosts = {"servers": {"iperf": [0], "video": [1, 2], "gaming": [3]},
             "clients": {"iperf": [5, 6], "vod": [7], "lll": [8], "gaming": [9]}}
    view = scenario.load_topology("gabriel/15/0")
    good = {"vod": "h_2_1", "h_8_1": "h_1_1", "iperf": ["h_0_1"], "default": "random"}
    assert errors_of({"hosts": {**hosts, "server_of": good}}) == []
    a = scenario.assign_hosts(view, scenario.from_dict({"hosts": {**hosts, "server_of": good}}), random.Random(1))
    assert a["server_of"] == {"h_5_1": "h_0_1", "h_6_1": "h_0_1", "h_7_1": "h_2_1", "h_8_1": "h_1_1", "h_9_1": "h_3_1"}
    for so, where, frag in (({"h_7_1": "h_0_1"}, "hosts.server_of.h_7_1", "h_0_1 is an iperf server and cannot serve vod clients"),
                            ({"gaming": "h_1_1"}, "hosts.server_of.gaming", "is a video server and cannot serve gaming"),
                            ({"iperf": ["h_0_1", "h_3_1"]}, "hosts.server_of.iperf", "h_3_1 is a gaming server"),
                            ({"default": "h_1_1"}, "hosts.server_of.default", "cannot serve iperf or gaming clients"),
                            ({"default": "h_1_1", "iperf": "h_0_1"}, "hosts.server_of.default", "cannot serve gaming clients")):
        errs = errors_of({"hosts": {**hosts, "server_of": so}})
        assert wheres(errs) == [where] and frag in errs[0][2], (so, errs)
    # a default that only the video clients are left to use is fine
    assert errors_of({"hosts": {**hosts, "server_of": {"default": "h_1_1", "iperf": "h_0_1", "gaming": "h_3_1"}}}) == []
    # the run-time check behind the validation
    cfg = scenario.from_dict({"hosts": {**hosts, "server_of": {"h_9_1": "h_0_1"}}})
    try:
        scenario.assign_hosts(view, cfg, random.Random(1))
        assert False, "expected ValueError"
    except ValueError as e:
        assert "h_0_1 is an iperf server and h_9_1 is a gaming client" in str(e), e


@test
def placement_setting():
    for pl in ("edge", "uniform", "core", {"clients": "uniform"}, {"servers": "core", "clients": "edge"}):
        assert errors_of({"hosts": {"placement": pl}}) == [], pl
    for pl, where in (("rim", "hosts.placement"), (3, "hosts.placement"), (["edge"], "hosts.placement"),
                      ({"routers": "edge"}, "hosts.placement.routers"), ({"clients": 3}, "hosts.placement.clients"),
                      ({"servers": "random"}, "hosts.placement.servers")):
        assert wheres(errors_of({"hosts": {"placement": pl}})) == [where], pl
    d = scenario.DEFAULTS["hosts"]["placement"]
    assert scenario.placement_of(scenario.from_dict({}), "clients") == d["clients"] == "edge"
    assert scenario.placement_of(scenario.from_dict({}), "servers") == d["servers"]
    cfg = scenario.from_dict({"hosts": {"placement": {"clients": "uniform"}}})
    assert scenario.placement_of(cfg, "clients") == "uniform" and scenario.placement_of(cfg, "servers") == d["servers"]
    cfg = scenario.from_dict({"hosts": {"placement": "core"}})
    assert scenario.placement_of(cfg, "clients") == scenario.placement_of(cfg, "servers") == "core"


@test
def servers_keep_off_dead_end_routers():
    topo = scenario.load_topology("gabriel/20/1")
    dead = {r for r in topo.routers if len(topo.neighbors(r)) == 1}
    assert dead == {"3", "6", "18"}, dead
    for mode in ("edge", "uniform", "core"):
        w = dict(zip(topo.routers, topo.server_weights(mode)))
        assert all(w[r] == 0 for r in dead) and all(w[r] > 0 for r in topo.routers if r not in dead), (mode, w)
        assert [x for x, r in zip(topo.placement_weights(mode), topo.routers) if r not in dead] == \
               [w[r] for r in topo.routers if r not in dead]
        on_dead_clients = 0
        keep_off = {"servers": mode, "clients": mode, "servers_on_dead_ends": False}
        for n in (3, 17):                                     # 17 = every router that is not a dead end
            cfg = scenario.from_dict({"topology": "gabriel/20/1", "hosts": {"placement": keep_off, "servers": {"iperf": n - 2}}})
            for seed in range(60):
                a = scenario.assign_hosts(topo, cfg, random.Random(seed))
                at = [a["host_router"][s] for s in a["servers"]]
                assert len(at) == len(set(at)) == n and not (set(at) & dead), (mode, n, seed, at)
                on_dead_clients += sum(a["host_router"][c] in dead for c in scenario.all_clients(a))
        assert on_dead_clients > 0 or mode == "core"          # clients may sit there: it is where edge puts most of them
        # more servers than other routers: the dead ends are used last, before any router gets a second server
        cfg = scenario.from_dict({"topology": "gabriel/20/1", "hosts": {"placement": keep_off, "servers": 19}})
        cfg41 = scenario.from_dict({"topology": "gabriel/20/1", "hosts": {"placement": keep_off, "servers": 41}})
        for seed in range(20):
            a = scenario.assign_hosts(topo, cfg, random.Random(seed))
            at = [a["host_router"][s] for s in a["servers"]]
            assert len(set(at)) == 19 and not (set(at[:17]) & dead) and set(at[17:]) < dead, (mode, seed, at)
            a = scenario.assign_hosts(topo, cfg41, random.Random(seed))
            per = {}
            for s in a["servers"]:
                per[a["host_router"][s]] = per.get(a["host_router"][s], 0) + 1
            assert sorted(per.values()) == [2] * 19 + [3], (mode, seed, per)
    # a pinned server stays where the file puts it, dead end or not
    cfg = scenario.from_dict({"topology": "gabriel/20/1", "hosts": {"servers": {"iperf": [6]},
                                                                    "placement": {"servers_on_dead_ends": False}}})
    scenario.validate(cfg, "t")
    assert scenario.assign_hosts(topo, cfg, random.Random(1))["servers"][0] == "h_6_1"
    assert scenario.placement_of(cfg, "servers") == "edge" and not scenario.servers_on_dead_ends(cfg)
    # the default allows dead ends (a server behind one link is a network that exists), and so does a placement
    # given as one word; with edge placement they are even likely
    assert scenario.DEFAULTS["hosts"]["placement"]["servers_on_dead_ends"] is True
    for pl, expect_some in (({}, True), ("edge", True), ({"servers": "uniform"}, True), ({"servers_on_dead_ends": True}, True)):
        cfg = scenario.from_dict({"topology": "gabriel/20/1", "hosts": {"placement": pl}})
        assert scenario.servers_on_dead_ends(cfg)
        hits = sum(a["host_router"][s] in dead for seed in range(200)
                   for a in [scenario.assign_hosts(topo, cfg, random.Random(seed))] for s in a["servers"])
        assert hits > 20, (pl, hits)                           # of 600 servers; 3 of the 20 routers are dead ends
    for bad in ("yes", 1, None, "edge", [True]):
        errs = errors_of({"topology": "gabriel/20/1", "hosts": {"placement": {"servers_on_dead_ends": bad}}})
        assert wheres(errs) == ["hosts.placement.servers_on_dead_ends"], (bad, errs)
    # nothing but dead ends (two routers, one link): every router is as good as the other
    t = _graph([("a", "b")])
    assert t.server_weights("edge") == t.placement_weights("edge") and all(x > 0 for x in t.server_weights("edge"))


def _graph(edges):
    nodes = sorted({x for e in edges for x in e})
    return scenario.Topology("hand", {"nodes": [{"id": n} for n in nodes],
                                      "edges": [{"source": a, "target": b} for a, b in edges]})


@test
def centrality_on_graphs_worked_out_by_hand():
    # a chain a-b-c-d-e: c is on 4 of the 6 paths between two other routers, b and d on 3, the ends on none
    t = _graph([("a", "b"), ("b", "c"), ("c", "d"), ("d", "e")])
    c = t.centrality()
    assert [round(c[r][0], 4) for r in "abcde"] == [0.0, 0.5, 0.6667, 0.5, 0.0], c
    assert [round(c[r][1], 2) for r in "abcde"] == [2.5, 1.75, 1.5, 1.75, 2.5], c
    assert t.centre_to_rim() == ["c", "b", "d", "a", "e"]
    # a ring of four: the two equal-cost paths between opposite corners count half each
    t = _graph([("a", "b"), ("b", "c"), ("c", "d"), ("d", "a")])
    assert [round(v[0], 4) for v in t.centrality().values()] == [0.1667] * 4
    # a star: only the hub carries transit, and all of it
    t = _graph([("hub", "a"), ("hub", "b"), ("hub", "c"), ("hub", "d")])
    assert t.centrality()["hub"][0] == 1.0 and t.centre_to_rim()[0] == "hub"
    # a hub with a tail: hub - x - y. The tail's end is the rim, x carries the tail's traffic
    t = _graph([("hub", "a"), ("hub", "b"), ("hub", "x"), ("x", "y")])
    assert t.centre_to_rim()[:2] == ["hub", "x"]
    # weights: uniform is flat; edge grows from the centre outwards; core is its mirror image
    t = _graph([("a", "b"), ("b", "c"), ("c", "d"), ("d", "e")])
    assert t.placement_weights("uniform") == [1.0] * 5
    w = dict(zip(t.routers, t.placement_weights("edge")))
    assert [round(w[r], 2) for r in t.centre_to_rim()] == [0.01, 0.09, 0.25, 0.49, 0.81], w
    wc = dict(zip(t.routers, t.placement_weights("core")))
    assert [round(wc[r], 2) for r in t.centre_to_rim()] == [0.81, 0.49, 0.25, 0.09, 0.01], wc
    assert _graph([("a", "a")]).placement_weights("edge") == [1.0]                 # a single router


@test
def edge_placement_puts_most_clients_on_the_rim():
    for key in ("gabriel/15/0", "gabriel/30/4", "gabriel/50/7"):
        topo = scenario.load_topology(key)
        order = topo.centre_to_rim()
        n = len(order)
        assert sorted(order) == sorted(topo.routers)
        third = {r: (0 if i < n / 3 else 1 if i < 2 * n / 3 else 2) for i, r in enumerate(order)}
        shares = {}
        for mode in ("edge", "uniform", "core"):
            cfg = scenario.from_dict({"hosts": {"placement": mode}})
            cnt, srv = [0, 0, 0], [0, 0, 0]
            for seed in range(150):
                a = scenario.assign_hosts(topo, cfg, random.Random(seed))
                assert len({a["host_router"][s] for s in a["servers"]}) == 3      # servers never share a router here
                for c in scenario.all_clients(a):
                    cnt[third[a["host_router"][c]]] += 1
                for s_ in a["servers"]:
                    srv[third[a["host_router"][s_]]] += 1
            shares[mode] = ([x / sum(cnt) for x in cnt], [x / sum(srv) for x in srv])
        for role in (0, 1):
            e, u, c = (shares[m][role] for m in ("edge", "uniform", "core"))
            assert e[0] < 0.10 and e[2] > 0.60, (key, role, e)
            assert c[2] < 0.10 and c[0] > 0.60, (key, role, c)
            assert all(0.22 < x < 0.45 for x in u), (key, role, u)
    # per role, and the same seed gives the same plan
    topo = scenario.load_topology("gabriel/30/4")
    cfg = scenario.from_dict({"hosts": {"placement": {"servers": "core", "clients": "edge"}}})
    a = scenario.assign_hosts(topo, cfg, random.Random(5))
    assert a == scenario.assign_hosts(topo, cfg, random.Random(5))
    core = set(topo.centre_to_rim()[:15])
    hits = sum(a_["host_router"][s] in core for seed in range(100)
               for a_ in [scenario.assign_hosts(topo, cfg, random.Random(seed))] for s in a_["servers"])
    assert hits > 250, hits                                                        # of 300 servers
    # pinned hosts sit where the file says, whatever the placement
    cfg = scenario.from_dict({"hosts": {"placement": "edge", "servers": {"iperf": [topo.centre_to_rim()[0]]},
                                        "clients": {"iperf": [topo.centre_to_rim()[0]] * 3}}})
    a = scenario.assign_hosts(topo, cfg, random.Random(5))
    assert {a["host_router"][h] for h in a["iperf_clients"] + a["servers"][:1]} == {topo.centre_to_rim()[0]}


@test
def server_and_client_forms():
    ok = [{"servers": 1}, {"servers": 7}, {"servers": {"range": [2, 5]}}, {"servers": [3, "4", "h_5_2"]},
          {"servers": {"count": 2}}, {"servers": {"hosts": [3]}},
          {"clients": {"iperf": 40, "vod": 0, "lll": 0, "gaming": 0}}, {"clients": {"iperf": {"range": [5, 9]}}},
          {"clients": {"iperf": [3, 3, 3, "h_3_9"]}}, {"clients": {"iperf": {"count": 3}}},
          {"clients": {"total": 60}}, {"clients": {"total": "routers"}},
          {"servers": 0, "clients": {"iperf": 0, "vod": 0, "lll": 0, "gaming": 0}}]
    for hosts in ok:
        assert errors_of({"hosts": hosts}) == [], (hosts, errors_of({"hosts": hosts}))
    bad = [({"servers": -1}, "hosts.servers"), ({"servers": 2.5}, "hosts.servers"), ({"servers": "random"}, "hosts.servers"),
           ({"servers": None}, "hosts.servers"), ({"servers": []}, "hosts.servers"), ({"servers": True}, "hosts.servers"),
           ({"servers": {"weight": [1, 2]}}, "hosts.servers"), ({"servers": ["h_3"]}, "hosts.servers"),
           ({"servers": ["h_3_0"]}, "hosts.servers"), ({"servers": ["h_3_01"]}, "hosts.servers"),
           ({"servers": [-3]}, "hosts.servers"), ({"servers": [None]}, "hosts.servers"),
           ({"servers": ["h_3_1234567"]}, "hosts.servers"),
           ({"servers": {"range": [5, 2]}}, "hosts.servers"), ({"servers": {"range": [1.5, 2]}}, "hosts.servers"),
           ({"servers": 5000}, "hosts.servers"),
           ({"clients": {"iperf": "random"}}, "hosts.clients.iperf"), ({"clients": {"iperf": -1}}, "hosts.clients.iperf"),
           ({"clients": {"iperf": {"count": 1, "weight": [1, 2]}}}, "hosts.clients.iperf"),
           ({"clients": {"voip": 2}}, "hosts.clients.voip"), ({"clients": {"total": "many"}}, "hosts.clients.total"),
           ({"clients": {"total": -1}}, "hosts.clients.total"), ({"clients": {"total": 2.5}}, "hosts.clients.total"),
           ({"clients": {"total": {"range": [1, 2]}}}, "hosts.clients.total"), ({"clients": [1, 2]}, "hosts.clients"),
           ({"server_of": "nearest"}, "hosts.server_of"), ({"server_of": {}}, "hosts.server_of"),
           ({"servers_of": "random"}, "hosts.servers_of")]
    for hosts, where in bad:
        ws = wheres(errors_of({"hosts": hosts}))
        assert where in ws, (hosts, ws)


@test
def host_names_say_where_a_host_is():
    assert scenario.host_name("12", 3) == "h_12_3" and scenario.host_router("h_12_3") == "12"
    for bad in ("h_12", "h_12_0", "h_12_03", "12", "h__1", "h_1_2_3", "x_1_1", "h_1_1 ", 5, None, "h_1_-1"):
        assert scenario.host_router(bad) is None, bad


@test
def pinned_placement_names_hosts_without_any_randomness():
    cfg = scenario.from_dict({"hosts": {"servers": [3, "h_3_1", 5],
                                        "clients": {"iperf": [3, "h_3_4", 3, 3], "vod": ["h_5_1", 5], "lll": 2, "gaming": 0}}})
    p = scenario.pinned_placement(cfg)
    # explicit names keep their number; routers get the lowest free one, servers first
    assert p["servers"] == [("h_3_2", "3"), ("h_3_1", "3"), ("h_5_2", "5")], p
    assert p["iperf"] == [("h_3_3", "3"), ("h_3_4", "3"), ("h_3_5", "3"), ("h_3_6", "3")], p
    assert p["vod"] == [("h_5_1", "5"), ("h_5_3", "5")] and p["lll"] == [] and p["gaming"] == [], p
    view = scenario.load_topology("gabriel/15/0")
    for seed in (1, 2, 3):
        a = scenario.assign_hosts(view, cfg, random.Random(seed))
        assert a["servers"] == ["h_3_2", "h_3_1", "h_5_2"] and a["iperf_clients"] == ["h_3_3", "h_3_4", "h_3_5", "h_3_6"]
        assert a["vod_clients"] == ["h_5_1", "h_5_3"] and len(a["lll_clients"]) == 2 and a["gaming_clients"] == []
        # hosts placed at random never take a name that is already in use
        names = scenario.all_hosts(a)
        assert len(set(names)) == len(names) == 11
        assert all(a["host_router"][h] == scenario.host_router(h) for h in names)


@test
def a_name_may_be_used_once():
    errs = errors_of({"hosts": {"servers": ["h_3_1"], "clients": {"vod": ["h_3_1"]}}})
    assert any("already used" in m for _, _, m in errs), errs
    errs = errors_of({"hosts": {"clients": {"iperf": ["h_3_1", "h_3_1"]}}})
    assert any("listed twice" in m for _, _, m in errs), errs
    # the same router any number of times is the whole point
    assert errors_of({"hosts": {"clients": {"iperf": [3, 3, 3, 3, 3]}}}) == []


@test
def pinned_routers_must_exist():
    errs = errors_of({"hosts": {"clients": {"vod": ["h_3_1", "h_99_1"]}}})
    assert wheres(errs) == ["hosts.clients.vod"] and errs[0][1] == "h_99_1", errs
    errs = errors_of({"hosts": {"servers": [99]}})
    assert wheres(errs) == ["hosts.servers"] and "no router 99" in errs[0][2], errs


@test
def clients_need_a_server():
    errs = errors_of({"hosts": {"servers": 0}})
    assert wheres(errs) == ["hosts.servers"] and "at least one server" in errs[0][2], errs
    errs = errors_of({"hosts": {"servers": {"range": [0, 2]}, "clients": {"iperf": 3, "vod": 0, "lll": 0, "gaming": 0}}})
    assert wheres(errs) == ["hosts.servers"], errs
    assert errors_of({"hosts": {"servers": 0, "clients": {"iperf": 0, "vod": 0, "lll": 0, "gaming": 0}}}) == []


@test
def disabling_a_type_is_fine():
    assert errors_of({"hosts": {"clients": {"gaming": 0}}}) == []
    view = scenario.load_topology("gabriel/15/0")
    a = scenario.assign_hosts(view, scenario.from_dict({"hosts": {"clients": {"gaming": 0}}}), random.Random(1))
    assert a["gaming_clients"] == [] and len(scenario.all_clients(a)) == 15


@test
def client_totals():
    # default: as many clients as routers, every weighted type gets at least one
    assert errors_of({}) == []
    # counts only: any number, more than one per router
    assert errors_of({"hosts": {"clients": {"iperf": 40, "vod": 10, "lll": 10, "gaming": 5}}}) == []
    # weighted types must fit in what the counts leave of the total
    assert errors_of({"hosts": {"clients": {"iperf": 12}}}) == []            # 12 + 3 = 15 routers
    errs = errors_of({"hosts": {"clients": {"iperf": 13}}})
    assert wheres(errs) == ["hosts.clients"] and "need 16" in errs[0][2], errs
    assert errors_of({"hosts": {"clients": {"total": 100, "iperf": 13}}}) == []
    errs = errors_of({"hosts": {"clients": {"total": 3}}})
    assert wheres(errs) == ["hosts.clients"], errs
    # a range counts with its upper end; pinned lists count too
    errs = errors_of({"hosts": {"clients": {"iperf": {"range": [1, 13]}}}})
    assert wheres(errs) == ["hosts.clients"], errs
    errs = errors_of({"hosts": {"clients": {"iperf": [1] * 13}}})
    assert wheres(errs) == ["hosts.clients"], errs
    # a total that the counts contradict
    errs = errors_of({"hosts": {"clients": {"total": 30, "iperf": 20, "vod": 5, "lll": 5, "gaming": 3}}})
    assert wheres(errs) == ["hosts.clients.total"] and "33" in errs[0][2], errs
    assert errors_of({"hosts": {"clients": {"total": 33, "iperf": 20, "vod": 5, "lll": 5, "gaming": 3}}}) == []
    # sanity bound on the size of a run
    errs = errors_of({"hosts": {"clients": {"iperf": 400, "vod": 100, "lll": 0, "gaming": 0}}})
    assert wheres(errs) == ["hosts"] and str(scenario.MAX_HOSTS) in errs[0][2], errs


@test
def names_used_elsewhere_must_be_pinned():
    # a host placed at random has no name the file could know
    errs = errors_of({"transport": {"cc": {"default": "cubic", "h_3_1": "bbr"}}})
    assert wheres(errs) == ["transport.cc.h_3_1"] and "not a host this scenario pins" in errs[0][2], errs
    assert errors_of({"transport": {"cc": {"default": "cubic", "h_3_1": "bbr"}},
                      "hosts": {"clients": {"iperf": [3]}}}) == []
    errs = errors_of({"routers": {"aqm": {"default": "pfifo", "3:h_3_1": "codel"}}})
    assert wheres(errs) == ["routers.aqm.3:h_3_1"], errs
    errs = errors_of({"routers": {"aqm": {"default": "pfifo", "4:h_3_1": "codel"}}, "hosts": {"servers": [3]}})
    assert wheres(errs) == ["routers.aqm.4:h_3_1"] and "not a host on router 4" in errs[0][2], errs
    assert errors_of({"routers": {"aqm": {"default": "pfifo", "3:h_3_1": "codel"}}, "hosts": {"servers": [3]}}) == []
    # old-style names are told what a name looks like
    errs = errors_of({"transport": {"cc": {"h_3": "bbr"}}})
    assert wheres(errs) == ["transport.cc.h_3"] and "h_3_1" in errs[0][2], errs


@test
def server_of_map():
    hosts = {"servers": [0, 1], "clients": {"iperf": [3, 4], "vod": 0, "lll": 0, "gaming": 0}}
    good = {"hosts": {**hosts, "server_of": {"h_3_1": "h_1_1", "default": "h_0_1"}}}
    assert errors_of(good) == []
    view = scenario.load_topology("gabriel/15/0")
    a = scenario.assign_hosts(view, scenario.from_dict(good), random.Random(1))
    assert a["server_of"] == {"h_3_1": "h_1_1", "h_4_1": "h_0_1"}, a["server_of"]
    for so, frag in (({"h_3_1": "h_9_1"}, "not a host this scenario pins"), ({"h_3_1": "h_4_1"}, "not a server"),
                     ({"h_0_1": "h_1_1"}, "is a server"), ({"h_7_1": "h_0_1"}, "not a host this scenario pins"),
                     ({"h_3_1": "nearest"}, "server host name"), ({"router3": "h_0_1"}, "keys must be")):
        errs = errors_of({"hosts": {**hosts, "server_of": so}})
        assert errs and all(w.startswith("hosts.server_of") for w in wheres(errs)) and frag in errs[0][2], (so, errs)
    # by client type: a server, or a list to pick from; a client's own entry wins over its type, a type over default
    hosts2 = {"servers": [0, 1, 2], "clients": {"iperf": [3, 4, 5, 6, 7, 8], "vod": [9, 9], "lll": [10], "gaming": [11, 12]},
              "server_of": {"iperf": ["h_0_1", "h_1_1"], "gaming": "h_2_1", "h_12_1": "h_0_1", "default": "h_1_1"}}
    assert errors_of({"hosts": hosts2}) == []
    seen = set()
    for seed in range(40):
        a = scenario.assign_hosts(view, scenario.from_dict({"hosts": hosts2}), random.Random(seed))
        so_ = a["server_of"]
        assert all(so_[c] in ("h_0_1", "h_1_1") for c in a["iperf_clients"]) and so_["h_11_1"] == "h_2_1"
        assert so_["h_12_1"] == "h_0_1" and all(so_[c] == "h_1_1" for c in a["vod_clients"] + a["lll_clients"])
        seen |= {so_[c] for c in a["iperf_clients"]}
    assert seen == {"h_0_1", "h_1_1"}
    for so, frag in (({"gaming": []}, "a list must name servers"), ({"gaming": ["h_0_1", 3]}, "a list must name servers"),
                     ({"gaming": ["h_0_1", "h_14_1"]}, "not a host this scenario pins"),
                     ({"gaming": ["h_3_1"]}, "not a server"), ({"voip": "h_0_1"}, "keys must be")):
        errs = errors_of({"hosts": {**hosts2, "server_of": so}})
        assert errs and all(w.startswith("hosts.server_of") for w in wheres(errs)) and frag in errs[0][2], (so, errs)
    # random: every client gets one of the servers, and each server is used over many draws
    cfg = scenario.from_dict({"hosts": {"servers": 3, "clients": {"iperf": 60, "vod": 0, "lll": 0, "gaming": 0}}})
    a = scenario.assign_hosts(view, cfg, random.Random(2))
    assert set(a["server_of"]) == set(a["iperf_clients"]) and set(a["server_of"].values()) == set(a["servers"])


def _non_neighbours(view):
    """Two routers of view that share no link."""
    for a in view.routers:
        for b in view.routers:
            if a != b and not view.has_link(a, b):
                return a, b
    raise AssertionError("fully connected graph")


@test
def bad_cc_and_aqm():
    a, b = _non_neighbours(scenario.load_topology("gabriel/15/0"))
    errs = errors_of({"transport": {"cc": ["cubic", "vegas"]},
                      "routers": {"aqm": {"default": "pfifo", f"{a}:{b}": "red", "x": "codel"}}})
    ws = wheres(errs)
    assert "transport.cc[1]" in ws, errs
    assert f"routers.aqm.{a}:{b}" in ws, errs
    assert f"router {a} connects to" in [m for w, _, m in errs if w == f"routers.aqm.{a}:{b}"][0]
    assert "routers.aqm.x" in ws, errs


@test
def aqm_key_for_host_side_interface():
    assert errors_of({"routers": {"aqm": {"default": "pfifo", "3:h_3_2": "codel", "0:1": "red"}},
                      "hosts": {"clients": {"iperf": [3, 3]}}}) == []


@test
def fault_unknown_kind_and_param():
    errs = errors_of({"faults": [{"kind": "congestoin"}, {"kind": "flap", "speed": 1}]})
    ws = wheres(errs)
    assert "faults[0].kind" in ws and "faults[1].speed" in ws, errs


@test
def fault_missing_link():
    a, b = _non_neighbours(scenario.load_topology("gabriel/15/0"))
    errs = errors_of({"faults": [{"kind": "loss", "link": [a, b]}]})
    assert wheres(errs) == ["faults[0].link"], errs
    assert f"Links touching router {a}" in errs[0][2], errs[0][2]
    errs = errors_of({"faults": [{"kind": "loss", "link": ["2", "17"]}]})
    assert "17 is not a router" in errs[0][2], errs


@test
def fault_too_long_for_run():
    errs = errors_of({"duration_s": 60, "faults": [{"kind": "delay", "start_s": 30, "duration_s": 40}]})
    assert wheres(errs) == ["faults[0]"] and "70" in errs[0][2], errs
    # random draws are allowed to be clamped
    assert errors_of({"duration_s": 60, "faults": [{"kind": "delay", "start_s": 30}]}) == []


@test
def fault_param_bounds():
    errs = errors_of({"faults": [{"kind": "loss", "loss_pct": 150, "burst_len": 0.5},
                                 {"kind": "congestion", "proto": "sctp", "n_flows": "random"}]})
    ws = wheres(errs)
    assert "faults[0].loss_pct" in ws and "faults[0].burst_len" in ws and "faults[1].proto" in ws, errs
    assert len(errs) == 3, errs


@test
def direction_must_match_link():
    errs = errors_of({"faults": [{"kind": "loss", "link": ["2", "7"], "direction": "2->9"}]})
    assert wheres(errs) == ["faults[0].direction"], errs
    assert errors_of({"faults": [{"kind": "loss", "link": ["2", "7"], "direction": "7->2"}]}) == []
    errs = errors_of({"faults": [{"kind": "loss", "direction": "7->2"}]})
    assert "needs an explicit link" in errs[0][2], errs


@test
def overlapping_explicit_faults_rejected():
    base = [{"kind": "delay", "link": ["2", "7"], "start_s": 20, "duration_s": 10}]
    overlap = base + [{"kind": "flap", "link": ["7", "2"], "start_s": 25, "duration_s": 10}]
    errs = errors_of({"faults": overlap})
    assert wheres(errs) == ["faults[1]"] and "overlaps faults[0]" in errs[0][2], errs
    # same link, disjoint windows: fine
    seq = base + [{"kind": "flap", "link": ["7", "2"], "start_s": 31, "duration_s": 10}]
    assert errors_of({"faults": seq}) == []
    # router fault covering link 2<->7 overlapping a link fault: rejected
    rtr = base + [{"kind": "router", "router": "7", "start_s": 25, "duration_s": 5}]
    errs = errors_of({"faults": rtr})
    assert wheres(errs) == ["faults[1]"], errs
    # explicit ranges count with their extreme values
    rng = base + [{"kind": "delay", "link": ["2", "7"], "start_s": {"range": [28, 40]}, "duration_s": 5}]
    assert wheres(errors_of({"faults": rng})) == ["faults[1]"]


@test
def router_fault_on_pinned_server():
    errs = errors_of({"hosts": {"servers": [5, 6]},
                      "faults": [{"kind": "router", "router": "5"}]})
    assert wheres(errs) == ["faults[0].router"] and "h_5_1" in errs[0][2], errs
    assert errors_of({"hosts": {"servers": [5, 6]}, "faults": [{"kind": "router", "router": "7"}]}) == []


@test
def random_topology_checks_every_candidate():
    # router 40 exists in gabriel/50/x but not in gabriel/15/x
    errs = errors_of({"hosts": {"clients": {"vod": ["h_40_1"]}}}, topo_keys=("gabriel/15/0", "gabriel/50/0"))
    assert wheres(errs) == ["hosts.clients.vod"] and "gabriel/15/0" in errs[0][2], errs
    assert errors_of({"hosts": {"clients": {"vod": ["h_40_1"]}}}, topo_keys=("gabriel/50/0",)) == []
    # total: routers is checked against the smallest candidate
    errs = errors_of({"hosts": {"clients": {"iperf": 30}}}, topo_keys=("gabriel/15/0", "gabriel/50/0"))
    assert wheres(errs) == ["hosts.clients"] and "gabriel/15/0" in errs[0][2], errs


@test
def assign_hosts_respects_spec():
    cfg = scenario.from_dict({"hosts": {"servers": [0, 1, 1],
                                        "clients": {"iperf": {"weight": [8, 12]}, "vod": 2, "lll": 1, "gaming": 1}}})
    topo = scenario.load_topology("gabriel/15/0")
    a = scenario.assign_hosts(topo, cfg, random.Random(1))
    assert a["servers"] == ["h_0_1", "h_1_1", "h_1_2"]
    assert len(a["vod_clients"]) == 2 and len(a["lll_clients"]) == 1 and len(a["gaming_clients"]) == 1
    assert len(a["iperf_clients"]) == 15 - 4, a                      # total: routers = 15 clients
    hosts = scenario.all_hosts(a)
    assert len(set(hosts)) == len(hosts) == 18 and set(a["host_router"]) == set(hosts)
    assert all(a["host_router"][h] == scenario.host_router(h) and a["host_router"][h] in topo.routers for h in hosts)
    assert set(a["server_of"]) == set(scenario.all_clients(a)) and set(a["server_of"].values()) <= set(a["servers"])
    assert scenario.topo_hosts(a) == [(h, a["host_router"][h]) for h in hosts]
    assert sum(len(v) for v in scenario.hosts_at(a).values()) == 18
    # deterministic
    assert scenario.assign_hosts(topo, cfg, random.Random(1)) == a
    assert scenario.assign_hosts(topo, cfg, random.Random(2)) != a


@test
def servers_given_as_a_count_go_on_different_routers():
    topo = scenario.load_topology("gabriel/15/0")
    for n in (1, 3, 15, 16, 31):
        cfg = scenario.from_dict({"hosts": {"servers": n}})
        for seed in range(20):
            a = scenario.assign_hosts(topo, cfg, random.Random(seed))
            per = {}
            for s in a["servers"]:
                per[a["host_router"][s]] = per.get(a["host_router"][s], 0) + 1
            assert len(a["servers"]) == n and max(per.values()) == -(-n // 15), (n, seed, per)
    cfg = scenario.from_dict({"hosts": {"servers": {"range": [2, 5]}}})
    seen = {len(scenario.assign_hosts(topo, cfg, random.Random(seed))["servers"]) for seed in range(80)}
    assert seen == {2, 3, 4, 5}, seen


@test
def clients_can_share_a_router():
    topo = scenario.load_topology("gabriel/15/0")
    cfg = scenario.from_dict({"hosts": {"clients": {"iperf": 60, "vod": 10, "lll": 10, "gaming": 10}}})
    a = scenario.assign_hosts(topo, cfg, random.Random(4))
    at = scenario.hosts_at(a)
    assert len(scenario.all_clients(a)) == 90 and max(len(v) for v in at.values()) >= 5
    for r, hs in at.items():                       # numbering on a router is 1..n without gaps
        assert sorted(int(h.rsplit("_", 1)[1]) for h in hs) == list(range(1, len(hs) + 1)), (r, hs)
        assert all(h.startswith(f"h_{r}_") for h in hs)
    # every router can be drawn: over many clients no router stays empty
    cfg = scenario.from_dict({"hosts": {"servers": 1, "placement": "uniform",
                                        "clients": {"iperf": 400, "vod": 0, "lll": 0, "gaming": 0}}})
    a = scenario.assign_hosts(topo, cfg, random.Random(4))
    assert {a["host_router"][c] for c in a["iperf_clients"]} == set(topo.routers)


@test
def weighted_types_each_get_a_host_and_use_the_budget():
    topo = scenario.load_topology("gabriel/15/0")
    cfg = scenario.from_dict({})
    for seed in range(200):
        a = scenario.assign_hosts(topo, cfg, random.Random(seed))
        for k in ("iperf_clients", "vod_clients", "lll_clients", "gaming_clients"):
            assert a[k], f"seed {seed}: {k} empty"
        assert len(scenario.all_clients(a)) == 15 and len(a["servers"]) == 3
    # tiny budget: 4 weighted types, a total of exactly 4
    cfg2 = scenario.from_dict({"hosts": {"clients": {"total": 4}}})
    a = scenario.assign_hosts(topo, cfg2, random.Random(1))
    assert all(len(a[k]) == 1 for k in ("iperf_clients", "vod_clients", "lll_clients", "gaming_clients"))
    # an explicit total with counts and weights mixed
    cfg3 = scenario.from_dict({"hosts": {"clients": {"total": 50, "vod": 5, "lll": [3, 3], "gaming": 0}}})
    for seed in range(20):
        a = scenario.assign_hosts(topo, cfg3, random.Random(seed))
        assert len(a["iperf_clients"]) == 43 and len(scenario.all_clients(a)) == 50


@test
def counts_only_give_exactly_those_clients():
    cfg = scenario.from_dict({"hosts": {"servers": 2, "clients": {"iperf": 2, "vod": 1, "lll": 1, "gaming": 1}}})
    topo = scenario.load_topology("gabriel/15/0")
    a = scenario.assign_hosts(topo, cfg, random.Random(3))
    assert [len(a[k]) for k in ("servers", "iperf_clients", "vod_clients", "lll_clients", "gaming_clients")] == [2, 2, 1, 1, 1]


@test
def resolve_cc_and_aqm():
    topo = scenario.load_topology("gabriel/15/0")
    cfg = scenario.from_dict({"topology": "gabriel/15/0", "transport": {"cc": {"default": "cubic", "h_2_1": "bbr"}},
                              "routers": {"aqm": {"default": "pfifo", "2:7": "codel", "3:h_3_2": "red"}},
                              "hosts": {"servers": [0], "clients": {"iperf": [2, 3, 3], "vod": 0, "lll": 0, "gaming": 0}}})
    assert scenario.validate(cfg, "t")
    a = scenario.assign_hosts(topo, cfg, random.Random(0))
    cc = scenario.resolve_cc(scenario.all_hosts(a), cfg, random.Random(0))
    assert cc == {"h_0_1": "cubic", "h_2_1": "bbr", "h_3_1": "cubic", "h_3_2": "cubic"}
    aqm = scenario.resolve_aqm(topo, cfg, random.Random(0), a)
    assert aqm["2:7"] == "codel" and aqm["7:2"] == "pfifo" and aqm["2:h_2_1"] == "pfifo" and aqm["3:h_3_2"] == "red"
    assert len(aqm) == 4 + 2 * 25           # one per host + both ends of every edge
    cfg0 = scenario.from_dict({})
    a0 = scenario.assign_hosts(topo, cfg0, random.Random(0))
    rnd = scenario.resolve_aqm(topo, cfg0, random.Random(0), a0)
    assert set(rnd.values()) <= set(scenario.AQM_ALGORITHMS) and len(set(rnd.values())) > 1
    assert len(rnd) == 18 + 2 * 25


class _FakeTopo:
    """Mimics the built ipmininet topo: link_configs + node_roles + host_router."""
    def __init__(self, view, assignment, bw=15, host_bw=None):
        self.name = view.key
        self.node_roles = {r: "router" for r in view.routers}
        self.link_configs = []
        self.host_router = dict(assignment["host_router"])
        for h in scenario.all_hosts(assignment):
            self.node_roles[h] = "host"
            self.link_configs.append({"src": h, "dst": assignment["host_router"][h],
                                      "bw_mbps": (host_bw or {}).get(h, bw + 5), "delay_ms": 2})
        for a, b in view.edges:
            self.link_configs.append({"src": a, "dst": b, "bw_mbps": bw, "delay_ms": 3})


def _plan(data, seed=1, traffic=None, host_bw=None, spread=True):
    """Plan the faults of `data`. spread: unless the test sets hosts itself, one client on every router and
    servers on routers 0, 1, 3 (like the layout the fault tests were written for)."""
    data = dict(data)
    view = scenario.load_topology("gabriel/15/0")
    if spread and "hosts" not in data:
        data["hosts"] = {"servers": [0, 1, 3], "clients": {"iperf": [r for r in view.routers if r not in ("0", "1", "3")],
                                                           "vod": 0, "lll": 0, "gaming": 0}}
    cfg = scenario.from_dict(data)
    scenario.validate_static(cfg)
    scenario.validate_topology(cfg, [view])
    a = scenario.assign_hosts(view, cfg, random.Random(seed))
    topo = _FakeTopo(view, a, host_bw=host_bw)
    return scenario.plan_faults(topo, cfg, seed, a, traffic), a


@test
def plan_explicit_faults():
    plans, _ = _plan({"faults": [
        {"kind": "loss", "link": ["2", "7"], "start_s": 20, "duration_s": 30, "loss_pct": 3.0,
         "burst_len": 8, "direction": "both"},
        {"kind": "delay", "link": ["2", "7"], "start_s": 55, "duration_s": 10, "extra_delay_ms": 100,
         "jitter_ms": 10, "ramp_s": 0, "direction": "7->2"}]})
    assert [p["kind"] for p in plans] == ["loss", "delay"]
    assert plans[0]["params"] == {"loss_pct": 3.0, "burst_len": 8, "direction": "both"}
    assert plans[1]["params"] == {"extra_delay_ms": 100, "jitter_ms": 10, "ramp_s": 0.0, "direction": "7->2"}
    assert plans[0]["args"] == ("2", "7") or plans[0]["args"] == ("7", "2")
    assert plans[1]["start_s"] == 55 and plans[1]["duration_s"] == 10


@test
def plan_random_avoids_occupied_link():
    # 25 router links; first fault explicit on 2<->7 for the whole run, 30 random ones at the same time
    faults = [{"kind": "loss", "link": ["2", "7"], "start_s": 10, "duration_s": 80}]
    faults += [{"kind": "delay", "start_s": 20, "duration_s": 10} for _ in range(24)]
    plans, _ = _plan({"faults": faults})
    links = [frozenset(p["args"]) for p in plans]
    assert len(set(links)) == 25, "every fault landed on a distinct link"
    # one more and there is nothing left
    try:
        _plan({"faults": faults + [{"kind": "delay", "start_s": 20, "duration_s": 10}]})
        assert False, "expected FaultPlanError"
    except scenario.FaultPlanError as e:
        assert "no link available" in str(e) and "occupied" in str(e), e


@test
def plan_busiest_uses_traffic():
    traffic = {("2", "7"): 5, ("0", "1"): 1}
    plans, _ = _plan({"faults": [{"kind": "congestion", "link": "busiest", "start_s": 30, "duration_s": 10}]},
                     traffic=traffic)
    p = plans[0]
    # 0<->1 has only servers on its ends, so the busiest link that can be congested is 2<->7
    assert set(p["args"]) == {"2", "7"}, p
    assert p["info"]["flows_on_link"] == 5
    assert p["params"]["surge_hosts"] == [f"h_{p['args'][0]}_1", f"h_{p['args'][1]}_1"], p


@test
def plan_random_kind_is_deterministic_and_clamped():
    data = {"duration_s": 40, "faults": "random"}
    p1, _ = _plan(data, seed=9)
    p2, _ = _plan(data, seed=9)
    assert p1 == p2 and len(p1) == 1
    assert p1[0]["start_s"] + p1[0]["duration_s"] <= 40


@test
def plan_router_fault_excludes_servers():
    for seed in range(30):
        plans, a = _plan({"faults": [{"kind": "router", "start_s": 30, "duration_s": 10}]}, seed=seed, spread=False)
        assert plans[0]["router"] not in {a["host_router"][s] for s in a["servers"]}
    # every router has a server: nothing to kill
    try:
        _plan({"hosts": {"servers": 15}, "faults": [{"kind": "router", "start_s": 30, "duration_s": 10}]})
        assert False, "expected FaultPlanError"
    except scenario.FaultPlanError as e:
        assert "no router available" in str(e), e
    # an explicit router that got a server at random is refused at planning (and at preflight)
    view = scenario.load_topology("gabriel/15/0")
    cfg = scenario.from_dict({"topology": "gabriel/15/0", "hosts": {"servers": 15},
                              "faults": [{"kind": "router", "router": 4, "start_s": 30, "duration_s": 10}]})
    scenario.validate(cfg, "t")
    a = scenario.assign_hosts(view, cfg, random.Random(1))
    assert any("router 4 has a server" in e for e in scenario.preflight(_FakeTopo(view, a), cfg, a))


@test
def pinned_scenario_round_trips():
    view = scenario.load_topology("gabriel/15/0")
    for seed, data in ((5, {"topology": "gabriel/15/0", "faults": [{"kind": "loss", "start_s": 30, "duration_s": 30}]}),
                       (7, {"topology": "gabriel/15/0", "hosts": {"servers": {"iperf": 2, "video": {"range": [1, 3]}, "gaming": 0},
                                                                  "clients": {"iperf": 20, "vod": 6, "lll": 4, "gaming": 0}},
                            "faults": [{"kind": "delay", "start_s": 30, "duration_s": 10}]}),
                       (6, {"topology": "gabriel/15/0", "hosts": {"servers": {"range": [2, 4]},
                                                                  "clients": {"iperf": 30, "vod": 6, "lll": 4, "gaming": 5}},
                            "faults": [{"kind": "congestion", "start_s": 30, "duration_s": 10},
                                       {"kind": "router", "start_s": 30, "duration_s": 10}]})):
        plans, a = _plan(data, seed=seed, spread=False)
        cfg = scenario.from_dict(data)
        hosts = scenario.all_hosts(a)
        cc = scenario.resolve_cc(hosts, cfg, random.Random(5))
        aqm = scenario.resolve_aqm(view, cfg, random.Random(5), a)
        vid = scenario.resolve_video(a, cfg, random.Random(5))
        pinned = scenario.pinned_scenario(cfg, seed, "gabriel/15/0", a, cc, aqm, vid, plans)
        if scenario.typed_servers(cfg):
            assert pinned["hosts"]["servers"] == {t: [s for s in a["servers"] if a["server_type"][s] == t] or 0
                                                  for t in scenario.SERVER_TYPES}, pinned["hosts"]
        else:
            assert pinned["hosts"]["servers"] == a["servers"]
        assert pinned["hosts"]["server_of"] == a["server_of"]
        import yaml
        cfg2 = scenario.from_dict(yaml.safe_load(yaml.safe_dump(pinned)))      # through a file, as a re-run would
        scenario.validate(cfg2, "pinned")
        a2 = scenario.assign_hosts(view, cfg2, random.Random(123))             # any rng: everything is pinned
        assert a2 == a, (a, a2)
        assert scenario.all_hosts(a2) == hosts                                # same creation order -> same link draws
        assert scenario.resolve_cc(hosts, cfg2, random.Random(9)) == cc
        assert scenario.resolve_aqm(view, cfg2, random.Random(9), a2) == aqm
        plans2 = scenario.plan_faults(_FakeTopo(view, a2), cfg2, 77, a2, None)
        assert len(plans2) == len(plans)
        for p, q in zip(plans, plans2):
            assert q["kind"] == p["kind"] and q["target"] == p["target"], (p, q)
            assert q["params"] == p["params"] and q["start_s"] == p["start_s"], (p, q)


@test
def congestion_needs_a_fast_host_that_is_not_a_server_on_each_end():
    view = scenario.load_topology("gabriel/15/0")
    link = {"kind": "congestion", "link": ["2", "7"], "start_s": 30, "duration_s": 10}
    # several hosts on a router: the fastest one that is not a server is used
    hosts = {"servers": ["h_2_1"], "clients": {"iperf": ["h_2_2", "h_2_3", "h_7_1", "h_7_2"], "vod": 0, "lll": 0, "gaming": 0}}
    plans, a = _plan({"hosts": hosts, "faults": [link]}, host_bw={"h_2_1": 100, "h_2_2": 17, "h_2_3": 19, "h_7_1": 30, "h_7_2": 18})
    p = plans[0]
    assert dict(zip(p["args"], p["params"]["surge_hosts"])) == {"2": "h_2_3", "7": "h_7_1"}, p
    assert p["info"]["uplinks_mbps"] in ("19 30", "30 19")
    # named surge hosts are used as given, whatever the order of the link's ends
    for named in (["h_2_2", "h_7_2"], ["h_7_2", "h_2_2"]):
        plans, _ = _plan({"hosts": hosts, "faults": [{**link, "surge_hosts": named}]},
                         host_bw={"h_2_1": 100, "h_2_2": 17, "h_2_3": 19, "h_7_1": 30, "h_7_2": 18})
        p = plans[0]
        assert dict(zip(p["args"], p["params"]["surge_hosts"])) == {"2": "h_2_2", "7": "h_7_2"}, p

    def refused(hosts, frag, host_bw=None, fault=link):
        cfg = scenario.from_dict({"topology": "gabriel/15/0", "hosts": hosts, "faults": [fault]})
        scenario.validate(cfg, "t")
        a = scenario.assign_hosts(view, cfg, random.Random(1))
        topo = _FakeTopo(view, a, host_bw=host_bw)
        pre = scenario.preflight(topo, cfg, a)
        assert pre and frag in pre[0], (frag, pre)
        try:
            scenario.plan_faults(topo, cfg, 1, a, None)
            assert False, "expected FaultPlanError"
        except scenario.FaultPlanError as e:
            assert frag in str(e), (frag, e)
    cl = lambda lst: {"iperf": lst, "vod": 0, "lll": 0, "gaming": 0}
    refused({"servers": [0], "clients": cl([7])}, "router 2 has no host")
    refused({"servers": [2], "clients": cl([7])}, "the only host on router 2 (h_2_1) is a server")
    refused({"servers": [2, 2], "clients": cl([7])}, "are servers")
    refused({"servers": [0], "clients": cl([2, 7])}, "not faster than the link", host_bw={"h_2_1": 16})
    refused({"servers": [0], "clients": cl([2, 2, 7])}, "h_2_2", host_bw={"h_2_1": 15, "h_2_2": 16})
    refused({"servers": [0], "clients": cl([2, 2, 7])}, "surge host h_2_1 has a 15 Mbps uplink",
            host_bw={"h_2_1": 15}, fault={**link, "surge_hosts": ["h_2_1", "h_7_1"]})
    # validation of named surge hosts
    for sh, frag in ((["h_2_1"], "two host names"), (["h_2_1", "h_2_2"], "two host names"), ("h_2_1 h_7_1", "two host names"),
                     (["h_2_1", "h_9_1"], "one host on each end"), (["h_2_9", "h_7_1"], "not a host this scenario pins")):
        errs = errors_of({"hosts": {"servers": [0], "clients": cl([2, 2, 7, 9])}, "faults": [{**link, "surge_hosts": sh}]})
        assert errs and frag in errs[0][2], (sh, errs)
    errs = errors_of({"hosts": {"servers": [2], "clients": cl([7])}, "faults": [{**link, "surge_hosts": ["h_2_1", "h_7_1"]}]})
    assert errs and "is a server" in errs[0][2], errs
    errs = errors_of({"hosts": {"servers": [0], "clients": cl([2, 7])},
                      "faults": [{"kind": "congestion", "surge_hosts": ["h_2_1", "h_7_1"]}]})
    assert errs and "explicit link" in errs[0][2], errs
    # random link: only links that can be congested are candidates; none at all is an error that says why
    for seed in range(30):
        plans, a = _plan({"hosts": {"servers": [0], "clients": cl([2, 7, 5, 12])},
                          "faults": [{"kind": "congestion", "start_s": 30, "duration_s": 10}]}, seed=seed)
        ends = set(plans[0]["args"])
        assert ends <= {"2", "7", "5", "12"} and plans[0]["params"]["surge_hosts"] == [f"h_{e}_1" for e in plans[0]["args"]]
    try:
        _plan({"hosts": {"servers": [0], "clients": cl([2])}, "faults": [{"kind": "congestion", "start_s": 30, "duration_s": 10}]})
        assert False, "expected FaultPlanError"
    except scenario.FaultPlanError as e:
        assert "each end needs a host" in str(e), e
    # kind: random falls back to a kind that can be placed
    kinds = {_plan({"hosts": {"servers": [0], "clients": cl([2])}, "faults": "random"}, seed=s)[0][0]["kind"] for s in range(40)}
    assert "congestion" not in kinds and len(kinds) >= 3, kinds


@test
def loss_minimum_duration():
    errs = errors_of({"faults": [{"kind": "loss", "duration_s": 10}]})
    assert wheres(errs) == ["faults[0].duration_s"] and "30" in errs[0][2], errs
    errs = errors_of({"faults": [{"kind": ["loss", "delay"], "duration_s": {"range": [10, 40]}}]})
    assert wheres(errs) == ["faults[0].duration_s"], errs
    # kind random with a short duration is fine: loss is simply never drawn
    assert errors_of({"faults": [{"kind": "random", "duration_s": 10}]}) == []
    # a run too short for a loss fault
    errs = errors_of({"duration_s": 20, "faults": [{"kind": "loss"}]})
    assert wheres(errs) == ["faults[0]"] and "20" in errs[0][2], errs
    errs = errors_of({"fault_defaults": {"loss": {"loss_pct": [1, 5], "burst_len": [4, 16], "duration_s": [5, 10]}}})
    assert wheres(errs) == ["fault_defaults.loss.duration_s"], errs
    # explicit 30 s is accepted; defaults give a loss fault 30..50 s
    assert errors_of({"faults": [{"kind": "loss", "duration_s": 30}]}) == []
    for seed in range(40):
        plans, _ = _plan({"faults": [{"kind": "loss"}]}, seed=seed)
        assert 30 <= plans[0]["duration_s"] <= 50 and plans[0]["start_s"] + plans[0]["duration_s"] <= 100, plans[0]
    # random kind with a short explicit duration never yields loss
    kinds = set()
    for seed in range(60):
        plans, _ = _plan({"faults": [{"kind": "random", "duration_s": 10, "start_s": 20}]}, seed=seed)
        kinds.add(plans[0]["kind"])
    assert "loss" not in kinds and len(kinds) >= 3, kinds
    # random kind in a 100 s run still draws loss sometimes, with its own duration
    for seed in range(60):
        plans, _ = _plan({"faults": [{"kind": "random"}]}, seed=seed)
        if plans[0]["kind"] == "loss":
            assert plans[0]["duration_s"] >= 30, plans[0]
            break
    else:
        assert False, "loss never drawn in 60 seeds"


@test
def video_per_host_map():
    good = {"applications": {"video": {"vod": {"abr": {"default": "conventional", "h_7_1": "arbiter"},
                                               "max_buffer_s": {"default": 60, "h_7_1": 30}}}},
            "hosts": {"clients": {"vod": ["h_7_1", "h_7_2"], "lll": ["h_9_1"]}}}
    assert errors_of(good) == []
    bad = {"applications": {"video": {"vod": {"abr": {"default": "conventional", "h_99_1": "arbiter", "x": "bba",
                                                      "h_7_1": "nope", "h_9_1": "bba", "h_7": "bba"}}}},
           "hosts": good["hosts"]}
    errs = errors_of(bad)
    ws = wheres(errs)
    assert "applications.video.vod.abr" in ws and "applications.video.vod.abr.x" in ws \
        and "applications.video.vod.abr.h_7_1" in ws and "applications.video.vod.abr.h_7" in ws, ws
    assert any("h_9_1 is one of the lll clients, not a vod client" in m for _, _, m in errs), errs
    assert any(g == "h_99_1" and "not a host this scenario pins" in m for _, g, m in errs), errs
    # a map on hosts that are placed at random cannot work
    errs = errors_of({"applications": {"video": {"vod": {"abr": {"default": "bba", "h_7_1": "arbiter"}}}}})
    assert wheres(errs) == ["applications.video.vod.abr"], errs
    # resolution: mapped host gets its value, others the default; max_buffer_s likewise
    cfg = scenario.from_dict(good)
    view = scenario.load_topology("gabriel/15/0")
    a = scenario.assign_hosts(view, cfg, random.Random(1))
    vid = scenario.resolve_video(a, cfg, random.Random(1))
    assert vid["h_7_1"]["abr"] == "arbiter" and vid["h_7_2"]["abr"] == "conventional"
    assert vid["h_7_1"]["max_buffer_s"] == 30 and vid["h_7_2"]["max_buffer_s"] == 60
    # pinning: a list that produced different ABRs becomes a per-host map, uniform stays scalar
    vid2 = dict(vid); vid2["h_7_2"] = {**vid["h_7_2"], "abr": "bba"}
    pinned = scenario.pinned_scenario(cfg, 1, "gabriel/15/0", a, {}, {}, vid2, [])
    assert pinned["applications"]["video"]["vod"]["abr"] == {"h_7_1": "arbiter", "h_7_2": "bba"}, pinned["applications"]
    assert pinned["applications"]["video"]["lll"]["abr"] == "conventional"
    cfg2 = scenario.from_dict(pinned)
    assert scenario.validate(cfg2, "pinned")
    assert scenario.resolve_video(a, cfg2, random.Random(5))["h_7_2"]["abr"] == "bba"
    # a map without default: unmapped hosts take the schema default
    cfg3 = scenario.from_dict({"applications": {"video": {"lll": {"abr": {"h_9_1": "lol"}}}},
                               "hosts": {"clients": {"vod": ["h_7_1"], "lll": ["h_9_1", "h_10_1"]}}})
    scenario.validate(cfg3, "t")
    a3 = scenario.assign_hosts(view, cfg3, random.Random(1))
    v3 = scenario.resolve_video(a3, cfg3, random.Random(1))
    assert v3["h_9_1"]["abr"] == "lol" and v3["h_10_1"]["abr"] == "conventional"


@test
def ospf_priority_flag():
    assert errors_of({"routers": {"ospf_priority": False}}) == []
    assert wheres(errors_of({"routers": {"ospf_priority": "yes"}})) == ["routers.ospf_priority"]


@test
def queue_packets_is_a_positive_integer():
    assert scenario.DEFAULTS["routers"]["queue_packets"] == 1000
    assert errors_of({"routers": {"queue_packets": 200}}) == []
    for bad in (0, -5, 1.5, "200", [100, 200], {"range": [100, 200]}, "random", None, True):
        assert wheres(errors_of({"routers": {"queue_packets": bad}})) == ["routers.queue_packets"], bad


@test
def yaml_error_is_reported():
    import tempfile
    with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False) as f:
        f.write("faults: [kind: loss\n")
    try:
        scenario.load(f.name)
        assert False
    except scenario.ScenarioError as e:
        assert "not valid YAML" in str(e)
    os.unlink(f.name)


@test
def server_link_capacity_is_validated_and_pinned():
    assert errors_of({}) == [] and scenario.DEFAULTS["hosts"]["server_link_mbps"] == 100
    assert errors_of({"hosts": {"server_link_mbps": "same"}}) == []
    assert errors_of({"hosts": {"server_link_mbps": 40.5}}) == []
    for bad in (0, -5, 5000, "fast", [50, 100], {"range": [50, 100]}):
        assert wheres(errors_of({"hosts": {"server_link_mbps": bad}})) == ["hosts.server_link_mbps"], bad
    cfg = scenario.from_dict({"hosts": {"server_link_mbps": 250}}, source="t")
    asg = {"servers": ["h_3_1", "h_5_1"], "iperf_clients": ["h_1_1"], "vod_clients": [], "lll_clients": [],
           "gaming_clients": [], "host_router": {"h_3_1": "3", "h_5_1": "5", "h_1_1": "1"}, "server_of": {"h_1_1": "h_5_1"},
           "server_type": {"h_3_1": "video", "h_5_1": "iperf"}}
    assert scenario.server_link_bw(cfg, asg) == {"h_3_1": 250, "h_5_1": 250}
    pinned = scenario.pinned_scenario(cfg, 1, "gabriel/15/0", asg, {}, {}, {}, [])
    assert pinned["hosts"] == {"server_link_mbps": 250, "servers": {"iperf": ["h_5_1"], "video": ["h_3_1"], "gaming": 0},
                               "placement": scenario.DEFAULTS["hosts"]["placement"],
                               "clients": {"iperf": ["h_1_1"], "vod": 0, "lll": 0, "gaming": 0},
                               "server_of": {"h_1_1": "h_5_1"}}, pinned["hosts"]
    cfg["hosts"]["server_link_mbps"] = "same"
    assert scenario.server_link_bw(cfg, asg) == {}


@test
def link_capacity_and_delay_forms():
    assert scenario.DEFAULTS["links"] == {"capacity_mbps": {"range": [10, 20]}, "delay_ms": {"range": [1, 5]}}
    for ok in ({"capacity_mbps": 50}, {"delay_ms": 0}, {"capacity_mbps": [10, 100], "delay_ms": [1, 20]},
               {"capacity_mbps": {"range": [2.5, 8]}, "delay_ms": {"range": [0.5, 2]}},
               {"capacity_mbps": 1000, "delay_ms": 500}, {"delay_ms": [0.1, 2.5, 20]}):
        assert errors_of({"links": ok}) == [], ok
    # a key left out keeps its default
    assert scenario.from_dict({"links": {"capacity_mbps": 50}})["links"] == {"capacity_mbps": 50, "delay_ms": {"range": [1, 5]}}
    for bad in (0, 0.5, 1001, "fast", "random", [], {"range": [20, 10]}, {"range": [10]}, {"min": 10, "max": 20}):
        assert wheres(errors_of({"links": {"capacity_mbps": bad}})) == ["links.capacity_mbps"], bad
    assert wheres(errors_of({"links": {"capacity_mbps": [10, "x"]}})) == ["links.capacity_mbps[1]"]
    for bad in (-1, 501, "slow", {"range": [-1, 5]}, 1.44, [1, 2.25], {"range": [0.55, 2]}):
        assert wheres(errors_of({"links": {"delay_ms": bad}})) == ["links.delay_ms"], bad
    assert wheres(errors_of({"links": {"capacity": 50}})) == ["links.capacity"]
    assert wheres(errors_of({"links": 50})) == ["links"]
    assert scenario.link_values(scenario.from_dict({"links": {"capacity_mbps": 50}})) == \
        {"link_capacity": 50, "link_delay": {"range": [1, 5]}}


@test
def link_values_are_drawn_per_link_and_the_default_draw_is_unchanged():
    import ip_topohub
    # the default range draws what random.randint(10, 20) / randint(1, 5) drew before the key existed
    random.seed(7)
    old = [(random.randint(10, 20), random.randint(1, 5)) for _ in range(50)]
    random.seed(7)
    new = [(ip_topohub.draw_link_value({"range": [10, 20]}), ip_topohub.draw_link_value({"range": [1, 5]}))
           for _ in range(50)]
    assert new == old and all(isinstance(x, int) for pair in new for x in pair)
    # a number takes no draw, so the delays of a seed do not move when only the capacity is fixed
    random.seed(7)
    fixed = [(ip_topohub.draw_link_value(50), ip_topohub.draw_link_value({"range": [1, 5]})) for _ in range(50)]
    random.seed(7)
    assert [d for _, d in fixed] == [random.randint(1, 5) for _ in range(50)] and {c for c, _ in fixed} == {50}
    random.seed(7)
    assert {ip_topohub.draw_link_value([10, 100]) for _ in range(50)} == {10, 100}
    vals = [ip_topohub.draw_link_value({"range": [2.5, 8]}) for _ in range(200)]
    assert all(2.5 <= v <= 8 for v in vals) and any(not float(v).is_integer() for v in vals)
    delays = [ip_topohub.draw_link_value({"range": [0.5, 2.5]}, decimals=1) for _ in range(200)]
    assert all(0.5 <= v <= 2.5 and abs(v * 10 - round(v * 10)) < 1e-9 for v in delays) and len(set(delays)) > 10
    assert ip_topohub.draw_link_value(15.0) == 15 and isinstance(ip_topohub.draw_link_value(15.0), int)
    # the topology class: values on every link, server links overridden
    view = scenario.load_topology("gabriel/15/0")
    cfg = scenario.from_dict({"links": {"capacity_mbps": [10, 100], "delay_ms": 0}})
    a = scenario.assign_hosts(view, cfg, random.Random(3))
    random.seed(3)
    topo = ip_topohub.TOPO_CLS["gabriel/15/0"](hosts=scenario.topo_hosts(a), host_bw=scenario.server_link_bw(cfg, a),
                                               **scenario.link_values(cfg))
    servers = set(a["servers"])
    others = [lc for lc in topo.link_configs if lc["src"] not in servers]
    assert {lc["bw_mbps"] for lc in others} == {10, 100} and {lc["delay_ms"] for lc in topo.link_configs} == {0}
    assert all(lc["bw_mbps"] == 100 for lc in topo.link_configs if lc["src"] in servers)
    # same seed, same links
    random.seed(3)
    again = ip_topohub.TOPO_CLS["gabriel/15/0"](hosts=scenario.topo_hosts(a), host_bw=scenario.server_link_bw(cfg, a),
                                                **scenario.link_values(cfg))
    assert again.link_configs == topo.link_configs
    assert ip_topohub.describe_link_value({"range": [10, 20]}, "Mbit/s") == "10–20 Mbit/s"
    assert ip_topohub.describe_link_value([10, 100], "Mbit/s") == "one of 10, 100 Mbit/s"
    assert ip_topohub.describe_link_value(0, "ms") == "0 ms"


@test
def tc_log_delay_is_read_in_every_unit_tc_prints():
    import helpers, tempfile, csv
    def delay_of(netem_line):
        with tempfile.TemporaryDirectory() as d:
            log, out = os.path.join(d, "x.log"), os.path.join(d, "x.csv")
            with open(log, "w") as f:
                f.write("1700000000000\n" + netem_line + "\n"
                        " Sent 1500 bytes 1 pkt (dropped 0, overlimits 0 requeues 0)\n"
                        " backlog 0b 0p requeues 0\n"
                        "class htb 5:1 root leaf 10: prio 0 rate 15Mbit ceil 15Mbit burst 15Kb cburst 1598b\n"
                        " Sent 1500 bytes 1 pkt (dropped 0, overlimits 0 requeues 0)\n"
                        " backlog 0b 0p requeues 0\n")
            helpers.convert_tc_log_to_csv(log, out)
            return float(next(csv.DictReader(open(out)))["delay_ms"])
    assert delay_of("qdisc netem 10: parent 5:1 limit 1000 delay 3ms") == 3.0
    assert delay_of("qdisc netem 10: parent 5:1 limit 1000 delay 500us") == 0.5
    assert delay_of("qdisc netem 10: parent 5:1 limit 1000 delay 1s") == 1000.0
    assert delay_of("qdisc netem 10: parent 5:1 limit 1000 delay 53ms  10ms") == 53.0
    assert delay_of("qdisc netem 10: parent 5:1 limit 1000") == 0.0


@test
def reachability_ping_waits_for_the_longest_round_trip():
    import helpers
    links = [{"src": "h_0_1", "dst": "0", "delay_ms": 5}, {"src": "0", "dst": "1", "delay_ms": 100},
             {"src": "1", "dst": "2", "delay_ms": 20}, {"src": "0", "dst": "2", "delay_ms": 20},
             {"src": "h_2_1", "dst": "2", "delay_ms": 5}, {"src": "h_1_1", "dst": "1", "delay_ms": 5}]
    # h_0_1 -> h_2_1 is 3 links by the direct route; every link counted at the largest delay, 100 ms
    assert abs(helpers.slowest_round_trip_s(links, [("h_0_1", "h_2_1")]) - 0.6) < 1e-9
    assert abs(helpers.slowest_round_trip_s(links, [("h_0_1", "h_2_1"), ("h_1_1", "h_2_1")]) - 0.6) < 1e-9
    assert helpers.slowest_round_trip_s(links, []) == 0
    assert helpers.slowest_round_trip_s([dict(l, delay_ms=0) for l in links], [("h_0_1", "h_2_1")]) == 0


@test
def iperf_port_must_not_be_the_surge_port_when_congestion_can_happen():
    port = scenario.CONGESTION_SURGE_PORT
    app = {"applications": {"iperf": {"port": port}}}
    assert errors_of({**app, "faults": "none"}) == []
    assert errors_of({**app, "faults": [{"kind": "link"}]}) == []
    for faults in ("random", [{"kind": "congestion"}], [{"kind": ["loss", "congestion"]}], [{"kind": "random"}]):
        assert "applications.iperf.port" in wheres(errors_of({**app, "faults": faults})), faults


if __name__ == "__main__":
    failed = 0
    for fn in PASSED:
        try:
            fn()
            print(f"  ok   {fn.__name__}")
        except Exception as e:  # noqa: BLE001
            failed += 1
            import traceback
            print(f"  FAIL {fn.__name__}: {e!r}")
            traceback.print_exc()
    print(f"\n{len(PASSED) - failed}/{len(PASSED)} passed")
    sys.exit(1 if failed else 0)
