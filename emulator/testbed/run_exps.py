#!/usr/bin/env python3
"""
run_exps.py — run testbed experiments described by scenario files.

    python3 run_exps.py                                # built-in default scenario (random everything)
    python3 run_exps.py scenarios/default.yaml         # one scenario file
    python3 run_exps.py a.yaml b.yaml --runs 10        # several files, 10 runs each
    python3 run_exps.py a.yaml --check                 # validate + print the resolved plan, no Mininet
    python3 run_exps.py --fault loss --seed 500 --runs 3   # quick override without a file

Each run gets its own network_data/<timestamp>/ folder, laid out as in
layout.py: setup/ (scenario_given.yaml, the file as given, and
scenario_resolved.yaml, every draw pinned, run facts under 'manifest'),
clean/ and raw/. All runs of an invocation are summarised in
network_data/batch_summary.csv.

Scenario schema, validation and resolution live in scenario.py.
"""
from ipmininet.ipnet import IPNet
from ipmininet.clean import cleanup
from time import sleep
import argparse
import csv
import datetime
import os
import random
import signal
import sys
import time
import traceback

import ip_topohub
import helpers
import video_helpers
import scenario
import layout

NUM_RUNS_NO_CONFIG = 500          # runs when invoked without a scenario file (old behaviour)
GODASH_BIN    = "/opt/godash/godash"                        # built into the image from libraries/godash
GODASH_CONFIG = "/opt/scripts/testbed/godash_configure.json"  # editable client template
VIDEO_ROOT    = "/var/www/html"
# Address space of the emulated network. IPMininet gives every link (and every router's loopback) a /24 of
# its own; its default 192.168.0.0/16 holds 256 of them, which a 50-router topology with 150 hosts exceeds.
IP_BASE = "10.0.0.0/8"
CONVERGENCE_TIMEOUT_S = 60
MPD_BY_CONTENT = {"tos": video_helpers.MPD_VOD, "bbb": video_helpers.MPD_LLL}


# ─────────────────────────────────────────────
# Small helpers
# ─────────────────────────────────────────────
def data_root():
    return os.environ.get("DTNET_DATA_DIR", os.path.dirname(os.path.abspath(__file__)))


def schedule_planned_fault(net, plan, events_file):
    """helpers.schedule_<kind>_fault(net, *args, start_s, duration_s, events_file, **params)"""
    fn = getattr(helpers, f"schedule_{plan['kind']}_fault")
    return fn(net, *plan["args"], start_s=plan["start_s"], duration_s=plan["duration_s"],
              events_file=events_file, **plan["params"])


def write_topo_log(experiment_dir, topo_key, topo, assignment, video_info, traffic_info,
                   gaming_info, fault_plans, seed, seed_source, scenario_name=None):
    role_map = {}
    for name in assignment["servers"]:
        stype = assignment["server_type"][name]
        role_map[name] = (f"{'' if stype == scenario.ANY_SERVER else stype + ' '}server on router "
                          f"{assignment['host_router'][name]} ({scenario.serves_text(assignment, name)})")
    for name in assignment["iperf_clients"]:
        srv_ip = traffic_info["client_to_server"].get(name, "?")
        srv = traffic_info.get("client_server_host", {}).get(name, "?")
        role_map[name] = f"iperf client <- {srv} ({srv_ip})"       # the data flows server -> client
    for name, info in video_info["vod_clients"].items():
        s = info.get("settings", {})
        role_map[name] = f"VoD client (goDASH {s.get('adapt', '?')}) -> {info.get('server', '?')} ({info.get('url', '?')})"
    for name, info in video_info["lll_clients"].items():
        s = info.get("settings", {})
        role_map[name] = f"LLL client (goDASH {s.get('adapt', '?')}) -> {info.get('server', '?')} ({info.get('url', '?')})"
    for session in gaming_info["sessions"]:
        role_map[session["client"]] = (
            f"gaming client <- {session['server']} ({session['server_ip']}) rtp={session['rtp_port']}")
    for name, base_role in topo.node_roles.items():
        if name not in role_map:
            role_map[name] = base_role   # routers

    out_path = layout.run_paths(experiment_dir)["topology"]
    with open(out_path, "w") as f:
        f.write(f"Scenario   : {scenario_name or '(default)'}\n")
        f.write(f"Topology   : {topo_key}\n")
        f.write(f"BW range   : {ip_topohub.describe_link_value(topo.link_capacity, 'Mbps')}\n")
        f.write(f"Delay range: {ip_topohub.describe_link_value(topo.link_delay, 'ms')}\n")
        f.write(f"Run seed   : {seed} ({seed_source})\n\n")
        f.write("=" * 52 + "\nNODE ROLES\n" + "=" * 52 + "\n")
        f.write(f"  {'Node':<15} Role\n  {'-'*15} {'-'*35}\n")
        for name, role in sorted(role_map.items()):
            f.write(f"  {name:<15} {role}\n")
        f.write("\n" + "=" * 52 + "\nLINK CONFIGURATIONS\n" + "=" * 52 + "\n")
        f.write(f"  {'Link':<25} {'BW (Mbps)':>10}  {'Delay (ms)':>10}\n  {'-'*25} {'-'*10}  {'-'*10}\n")
        for lc in topo.link_configs:
            f.write(f"  {lc['src'] + ' <-> ' + lc['dst']:<25} {lc['bw_mbps']:>10}  {lc['delay_ms']:>10}\n")
        f.write("\n" + "=" * 52 + f"\nFAULTS ({len(fault_plans)})\n" + "=" * 52 + "\n")
        if not fault_plans:
            f.write("  none\n")
        for p in fault_plans:
            kind = p["kind"]
            f.write(f"  [{p.get('index', 0)}] Kind   : {kind}\n")
            f.write(f"      Target : {p['target']}\n")
            f.write(f"      Start  : t+{p['start_s']}s after the run loop starts ({kind}_fault_scheduled event)\n")
            f.write(f"      Duration: {p['duration_s']}s\n")
            for k, v in p["params"].items():
                f.write(f"      {k:<11}: {v}\n")
            for k, v in p["info"].items():
                f.write(f"      {k:<11}: {v}\n")
        f.write("  Exact timestamps: clean/events.csv and setup/scenario_resolved.yaml (manifest.faults)\n")
    print(f"[Topo] Log written -> {out_path}")


def hard_cleanup():
    """Aggressively kill all known processes that could accumulate across runs."""
    import subprocess
    for proc in ["ospfd", "ospf6d", "zebra", "staticd", "iperf", "iperf3",
                 "godash", "caddy", "traceroute", "ping", "ss"]:
        subprocess.call(["pkill", "-9", proc], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    cleanup()
    sleep(3)


class RunFailed(Exception):
    """A run that failed after validation; .folder may hold partial logs."""
    def __init__(self, stage, cause, folder=None):
        self.stage, self.cause, self.folder = stage, cause, folder
        super().__init__(f"[{stage}] {cause}")


# ─────────────────────────────────────────────
# One run
# ─────────────────────────────────────────────
def run_one(cfg, seed, seed_source, run_index, source_name="(default)", raw_text=None):
    """
    Execute one run of scenario cfg with the given seed. Returns a summary
    dict; raises RunFailed on any error after the folder exists (the manifest
    is written with status: failed first).
    """
    hard_cleanup()
    started = scenario.now_iso()
    t_start = time.monotonic()

    # ── Resolve everything that does not need the live network ─────────────
    random.seed(seed)                                   # ip_topohub draws link bw/delay from the global RNG
    topo_key = scenario.draw(random.Random(f"{seed}-topology"), cfg["topology"],
                             default=scenario.DEFAULT_TOPOLOGIES)
    topo_view = scenario.load_topology(topo_key)
    try:
        assignment = scenario.assign_hosts(topo_view, cfg, random.Random(f"{seed}-hosts"))
    except ValueError as e:                             # validation covers these; a failed run, not a crashed batch
        raise RunFailed("host plan", str(e), None)
    hosts = scenario.all_hosts(assignment)
    server_of = assignment["server_of"]
    cc_map = scenario.resolve_cc(hosts, cfg, random.Random(f"{seed}-cc"))
    aqm_map = scenario.resolve_aqm(topo_view, cfg, random.Random(f"{seed}-aqm"), assignment)
    video_map = scenario.resolve_video(assignment, cfg, random.Random(f"{seed}-video"))
    duration = cfg["duration_s"]
    lg, apps = cfg["logging"], cfg["applications"]

    print(f"\n{'='*52}")
    print(f"RUN {run_index} — {source_name} — Topology: {topo_key}")
    print(f"Seed: {seed} ({seed_source})")
    print(f"{'='*52}")
    print(f"\nHost assignment (seed={seed}):")
    print(f"  {'servers':<20} {assignment['servers']}")
    for key in scenario.ROLE_KEYS.values():
        print(f"  {key:<20} {assignment[key]}")
    for srv in assignment["servers"]:
        stype = assignment["server_type"][srv]
        print(f"  {srv}{'' if stype == scenario.ANY_SERVER else ' (' + stype + ' server)'} serves "
              f"{[c for c in scenario.all_clients(assignment) if server_of[c] == srv]}")

    topo_cls = ip_topohub.TOPO_CLS[topo_key]
    topo = topo_cls(hosts=scenario.topo_hosts(assignment),              # link bw/delay drawn here (seeded)
                    host_bw=scenario.server_link_bw(cfg, assignment), **scenario.link_values(cfg))
    problems = scenario.preflight(topo, cfg, assignment)
    if problems:
        hard_cleanup()
        raise RunFailed("preflight", " | ".join(problems), None)
    net = IPNet(topo=topo, allocate_IPs=True, ipBase=IP_BASE)

    paths = None
    manifest = {
        "scenario_file": source_name, "run_index": run_index, "seed": seed, "seed_source": seed_source,
        "started": started, "status": "running", "environment": scenario.environment_info(),
    }
    pinned = None
    fault_plans, faults = [], []

    def save_manifest():
        if paths is None:
            return
        scenario.write_manifest(paths["layout"]["scenario_resolved"],
                                pinned or scenario.pinned_scenario(cfg, seed, topo_key, assignment, cc_map,
                                                                   aqm_map, video_map, fault_plans),
                                manifest)

    stage = "network start"
    try:
        net.start()
        stage = "queue limit"
        helpers.set_queue_packets(net, cfg["routers"]["queue_packets"])
        if cfg["routers"]["ospf_priority"]:
            stage = "ospf priority"
            done = helpers.protect_ospf(net)
            manifest["ospf_priority"] = {"class": helpers.OSPF_CLASS,
                                         "interfaces": sum(len(v) for v in done.values())}
        else:
            manifest["ospf_priority"] = {"class": None, "interfaces": 0}

        stage = "folders"
        paths = helpers.create_experiment_folders(base_folder="network_data", script_path=__file__)
        events_file = paths["events_file"]
        manifest["folder"] = paths["experiment_dir"]
        global LAST_FOLDER
        LAST_FOLDER = paths["experiment_dir"]
        if raw_text is not None:
            with open(paths["layout"]["scenario_given"], "w") as f:
                f.write(raw_text)
        manifest.update({
            "topology": topo_key,
            "hosts": dict(assignment),
            "cc": cc_map, "aqm": aqm_map, "video": video_map,
            "links": [dict(lc) for lc in topo.link_configs],
        })
        save_manifest()                                   # provisional: survives a crash

        # ── Loggers ──────────────────────────────────────────────────────────
        stage = "loggers"
        helpers.gather_interface_metrics(net, interval=lg["tc_interval_s"],
                                         raw_dir=paths["raw_dir"], pid_dir=paths["pid_dir"])
        helpers.gather_tcp_metrics_ss(net, interval=lg["ss_interval_s"], tcp_dir=paths["tcp_dir"],
                                      pid_dir=paths["pid_dir"], only_hosts=True)
        sleep(1)
        helpers.write_topology_info(net, topo_key=topo_key, links_file=paths["links_file"])
        sleep(6)                                          # OSPF convergence

        # No traffic before every client and its server can reach each other.
        stage = "convergence"
        pairs = [(server_of[c], c) for c in scenario.all_clients(assignment)]
        waited, unreached = helpers.wait_reachable(
            net, pairs, timeout_s=CONVERGENCE_TIMEOUT_S,
            ping_wait_s=2 * helpers.slowest_round_trip_s(topo.link_configs, pairs))   # 1 s with the default delays
        manifest["convergence_wait_s"] = round(waited, 1)
        if unreached:
            raise RunFailed(stage, f"{len(unreached)} client(s) cannot be reached from their server "
                                   f"{CONVERGENCE_TIMEOUT_S} s after the routing wait: "
                                   + ", ".join(f"{a}->{b}" for a, b in unreached[:10])
                                   + (" ..." if len(unreached) > 10 else ""), paths["experiment_dir"])
        print(f"Every client reachable from its server after {waited:.1f} s")

        # ── CC + AQM ─────────────────────────────────────────────────────────
        stage = "cc/aqm"
        helpers.assign_cc(net, cc_map)
        aqm_assignment_file, aqm_by_intf = helpers.assign_aqm_by_link(
            net, aqm_map, aqm_params=cfg["routers"]["aqm_params"], experiment_dir=paths["experiment_dir"])
        manifest["aqm_interfaces"] = aqm_by_intf

        # ── Traffic ──────────────────────────────────────────────────────────
        stage = "iperf"
        traffic_info = {"servers": [], "clients": [], "client_to_server": {}}
        if assignment["iperf_clients"]:
            traffic_info = helpers.start_iperf2_traffic(
                net, traffic_dir=paths["traffic_dir"], plan_file=paths["traffic_plan_file"],
                pid_dir=paths["pid_dir"], seed=seed,
                on_min=apps["iperf"]["on_s"][0], on_max=apps["iperf"]["on_s"][1],
                off_min=apps["iperf"]["off_s"][0], off_max=apps["iperf"]["off_s"][1],
                start_jitter_max=apps["iperf"]["start_jitter_s"], port=apps["iperf"]["port"],
                server_hosts=assignment["servers"], client_hosts=assignment["iperf_clients"],
                cc_map=cc_map, client_server=server_of)

        stage = "video"
        video_info = {"servers": {}, "vod_clients": {}, "lll_clients": {}, "clients": {}}
        video_clients = assignment["vod_clients"] + assignment["lll_clients"]
        if video_clients:
            client_settings = {
                h: {"adapt": v["abr"], "max_buffer": v["max_buffer_s"],
                    "stream_duration": v["stream_duration_s"], "mpd": MPD_BY_CONTENT[v["content"]]}
                for h, v in video_map.items()}
            video_info = video_helpers.start_video_streaming(
                net, video_dir=paths["video_dir"], pid_dir=paths["pid_dir"], godash_bin=GODASH_BIN,
                godash_config=GODASH_CONFIG, video_root=VIDEO_ROOT, experiment_duration=duration,
                server_hosts=[s for s in assignment["servers"]        # Caddy only where a video client needs it
                              if any(server_of[c] == s for c in video_clients)],
                vod_client_hosts=assignment["vod_clients"], lll_client_hosts=assignment["lll_clients"],
                client_settings=client_settings, client_server=server_of)
            for h, info in video_info["clients"].items():
                video_map[h]["server"] = info.get("server")

        stage = "gaming"
        all_gaming_sessions = {"server": [], "sessions": []}
        if assignment["gaming_clients"]:
            all_gaming_sessions = helpers.start_gaming_traffic(
                net, gaming_dir=paths["gaming_dir"], pid_dir=paths["pid_dir"], events_file=events_file,
                pairs=[(server_of[c], c) for c in assignment["gaming_clients"]],
                base_port=apps["gaming"]["base_port"],
                reserved_ports=(apps["iperf"]["port"], scenario.CONGESTION_SURGE_PORT, 443))

        # ── Flows: who sends to whom ─────────────────────────────────────────
        # Every traffic type sends its data from the server to the client. The
        # flow list drives everything that depends on that direction: the
        # links counted as carrying traffic, and where each traceroute starts.
        stage = "flows"
        flows = [helpers.make_flow(net, c, traffic_info["client_server_host"][c], "iperf",
                                   port=traffic_info["port"]) for c in traffic_info["clients"]]
        for c, info in video_info["clients"].items():
            flows.append(helpers.make_flow(net, c, info["server"], "vod" if c in video_info["vod_clients"] else "lll",
                                           port=443))
        for s in all_gaming_sessions["sessions"]:
            flows.append(helpers.make_flow(net, s["client"], s["server"], "gaming", proto="udp",
                                           port=s["rtp_port"]))
        helpers.write_flows(paths["layout"]["flows"], flows)
        # every client got a flow, and it comes from the server the plan gave it
        wrong = [f"{fl['client']}: {fl['server']} instead of {server_of[fl['client']]}"
                 for fl in flows if fl["server"] != server_of.get(fl["client"])]
        missing = sorted(set(scenario.all_clients(assignment)) - {fl["client"] for fl in flows})
        if wrong or missing or len(flows) != len(scenario.all_clients(assignment)):
            raise RunFailed(stage, "traffic does not match the host plan: "
                            + "; ".join(wrong + [f"{c}: no flow started" for c in missing])
                            + ("" if wrong or missing else f"{len(flows)} flows for "
                               f"{len(scenario.all_clients(assignment))} clients"), paths["experiment_dir"])

        # ── Faults: resolve against live traffic paths ───────────────────────
        stage = "fault planning"
        data_paths = helpers.flow_paths(net, flows)
        traffic_links = helpers.links_on_paths(net, flows, paths=data_paths)
        manifest["traffic_links"] = {"<->".join(k): v for k, v in sorted(traffic_links.items())}
        manifest["traffic_paths"] = {c: ">".join(nodes) for c, nodes in sorted(data_paths.items())}
        try:
            fault_plans = scenario.plan_faults(topo, cfg, seed, assignment, traffic_links)
        except scenario.FaultPlanError as e:
            raise RunFailed(stage, str(e), paths["experiment_dir"])
        manifest["faults"] = [{k: v for k, v in p.items() if k != "args"} for p in fault_plans]
        pinned = scenario.pinned_scenario(cfg, seed, topo_key, assignment, cc_map, aqm_map, video_map, fault_plans)
        save_manifest()

        write_topo_log(paths["experiment_dir"], topo_key, topo, assignment, video_info, traffic_info,
                       all_gaming_sessions, fault_plans, seed, seed_source, cfg.get("name") or source_name)

        helpers.gather_path_metrics(net, interval=lg["traceroute_interval_s"], path_dir=paths["path_dir"],
                                    pid_dir=paths["pid_dir"], flows=flows, port=443)

        # ── Run loop ─────────────────────────────────────────────────────────
        stage = "run loop"
        print(f"\nExperiment folder  : {paths['experiment_dir']}")
        print(f"Topology           : {topo_key}")
        print(f"Simulation duration: {duration}s")
        run_t0_ms = helpers._now_ms()                 # t = 0 of every fault start_s
        helpers.log_event(events_file, "run_start", f"duration_s={duration};faults={len(fault_plans)}")
        manifest["run_start_ms"] = run_t0_ms
        for p in fault_plans:
            faults.append(schedule_planned_fault(net, p, events_file))
            print(f"Fault [{p['index']}]          : {faults[-1]}  {p['info']}")
        if not fault_plans:
            print("Faults             : none")
        print("Running...")
        sleep(duration)
        helpers.log_event(events_file, "run_end", f"elapsed_s={(helpers._now_ms() - run_t0_ms) / 1000:.1f}")
        for f in faults:
            f.cancel()                 # no-op if already reverted
        for f in faults:
            f.wait(timeout=30)
        print("\nSimulation complete. Cleaning up...")

        # ── Stop + convert ───────────────────────────────────────────────────
        stage = "stop traffic"
        helpers.stop_gaming_traffic(net, pid_dir=paths["pid_dir"], events_file=events_file)
        video_helpers.stop_video_streaming(net, pid_dir=paths["pid_dir"])
        helpers.stop_iperf2_traffic(net, pid_dir=paths["pid_dir"])
        helpers.stop_path_metrics(net, pid_dir=paths["pid_dir"])
        helpers.stop_tcp_metrics_ss(net, pid_dir=paths["pid_dir"])
        helpers.stop_interface_metrics(net, pid_dir=paths["pid_dir"])
        sleep(0.2)

        stage = "convert logs"
        helpers.convert_all_logs(raw_dir=paths["raw_dir"], clean_dir=paths["clean_dir"],
                                 aqm_assignment_file=aqm_assignment_file)
        helpers.convert_all_tcp_logs(tcp_dir=paths["tcp_dir"], tcp_clean_dir=paths["tcp_clean_dir"])
        helpers.convert_all_path_logs(path_dir=paths["path_dir"], path_clean_dir=paths["path_clean_dir"])
        helpers.convert_all_iperf_client_logs(traffic_dir=paths["traffic_dir"],
                                              traffic_clean_dir=paths["traffic_clean_dir"])
        helpers.convert_all_gaming_logs(gaming_dir=paths["gaming_dir"], gaming_clean_dir=paths["gaming_clean_dir"])
        helpers.convert_all_video_logs(video_dir=paths["video_dir"], video_clean_dir=paths["video_clean_dir"])

        stage = "network stop"
        net.stop()

        # faults that errored inside apply/revert count as a failed run
        for p, f in zip(fault_plans, faults):
            p["timeline"] = f.timeline()
        manifest["faults"] = [{k: v for k, v in p.items() if k != "args"} for p in fault_plans]
        bad = [(p, f) for p, f in zip(fault_plans, faults) if f.apply_error or f.revert_error]
        if bad:
            p, f = bad[0]
            raise RunFailed("fault", f"faults[{p['index']}] {p['kind']} on {p['target']}: "
                            f"apply_error={f.apply_error} revert_error={f.revert_error}", paths["experiment_dir"])

        manifest.update({"status": "ok", "finished": scenario.now_iso(),
                         "wall_s": round(time.monotonic() - t_start, 1)})
        save_manifest()
        print(f"Run {run_index} done! -> {paths['experiment_dir']}")
        return {"status": "ok", "folder": paths["experiment_dir"], "topology": topo_key,
                "faults": " ".join(f"{p['kind']}@{p['target']}" for p in fault_plans) or "none",
                "wall_s": manifest["wall_s"], "error": ""}

    except BaseException as e:            # BaseException: Ctrl-C / SIGTERM must leave a truthful manifest too
        folder = paths["experiment_dir"] if paths else None
        aborted = isinstance(e, KeyboardInterrupt)
        err = e if isinstance(e, RunFailed) else RunFailed(
            stage, "interrupted (SIGINT/SIGTERM)" if aborted else f"{type(e).__name__}: {e}", folder)
        manifest.update({"status": "aborted" if aborted else "failed", "stage": err.stage, "error": err.cause,
                         "finished": scenario.now_iso(), "wall_s": round(time.monotonic() - t_start, 1)})
        if folder:
            with open(layout.run_paths(folder)["error"], "w") as f:
                f.write(f"stage: {err.stage}\n{err.cause}\n\n")
                f.write(traceback.format_exc())
            try:
                save_manifest()
            except Exception as e2:
                print(f"[run_exps] could not write manifest: {e2!r}")
        for f in faults:
            f.cancel()
        if aborted:
            raise                           # stop the whole batch
        raise err from e
    finally:
        hard_cleanup()


# ─────────────────────────────────────────────
# Batch driver
# ─────────────────────────────────────────────
SUMMARY_FIELDS = ["batch_id", "scenario", "run_index", "seed", "folder", "topology", "faults",
                  "status", "started", "wall_s", "error"]


def append_summary(path, row):
    new = not os.path.exists(path)
    with open(path, "a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=SUMMARY_FIELDS)
        if new:
            w.writeheader()
        w.writerow({k: row.get(k, "") for k in SUMMARY_FIELDS})


def load_jobs(args):
    """-> [(source_name, cfg, raw_text)] after validating every file; exits 2 on errors."""
    files = list(args.configs) + list(args.config or [])
    jobs, problems = [], []
    if not files:
        data = {}
        if args.fault is not None:
            data["faults"] = "none" if args.fault == "none" else [{"kind": args.fault}]
        if args.no_fault:
            data["faults"] = "none"
        cfg = scenario.from_dict(data, source="(default)")
        cfg["runs"] = NUM_RUNS_NO_CONFIG
        scenario.validate(cfg, source="(default)")
        jobs.append(("(default)", cfg, None))
    for path in files:
        try:
            cfg, text = scenario.load(path)
            if args.fault is not None or args.no_fault:
                cfg["faults"] = "none" if (args.no_fault or args.fault == "none") else [{"kind": args.fault}]
            scenario.validate(cfg, source=path)
            jobs.append((path, cfg, text))
        except (OSError, scenario.ScenarioError) as e:
            problems.append(str(e) if isinstance(e, scenario.ScenarioError) else f"{path}: {e}")
    if problems:
        print("\n\n".join(problems), file=sys.stderr)
        print(f"\nrun_exps: {len(problems)} scenario file(s) rejected, nothing was run.", file=sys.stderr)
        sys.exit(2)
    return jobs


def check(jobs, args):
    """--check: resolve the pre-network part of run 1 and print it."""
    for source, cfg, _ in jobs:
        base, seed_source = scenario.pick_seed(cfg, args.seed)
        if base is None:
            seed, seed_source = 12345, "clock (example seed 12345 for --check)"
        else:
            seed = base % (2**31)
        topo_key = scenario.draw(random.Random(f"{seed}-topology"), cfg["topology"],
                                 default=scenario.DEFAULT_TOPOLOGIES)
        topo_view = scenario.load_topology(topo_key)
        assignment = scenario.assign_hosts(topo_view, cfg, random.Random(f"{seed}-hosts"))
        cc_map = scenario.resolve_cc(scenario.all_hosts(assignment), cfg, random.Random(f"{seed}-cc"))
        aqm_map = scenario.resolve_aqm(topo_view, cfg, random.Random(f"{seed}-aqm"), assignment)
        video_map = scenario.resolve_video(assignment, cfg, random.Random(f"{seed}-video"))
        runs = args.runs or cfg["runs"]
        print(f"\n{source}: OK ({runs} run{'s' if runs != 1 else ''}; run 1 shown with seed {seed} ({seed_source}); run i uses seed+i-1)")
        print(scenario.describe(cfg, seed, topo_key, assignment, cc_map, aqm_map, video_map,
                                scenario._fault_list(cfg)))
        random.seed(seed)                                   # same draws as run_one -> same link bw
        problems = scenario.preflight(
            ip_topohub.TOPO_CLS[topo_key](hosts=scenario.topo_hosts(assignment),
                                          host_bw=scenario.server_link_bw(cfg, assignment),
                                          **scenario.link_values(cfg)), cfg, assignment)
        for p in problems:
            print(f"  WARNING (run 1 would fail at preflight): {p}")
        if base is None and scenario._fault_list(cfg):
            print("  note: seed is clock, so link bandwidths and random targets differ per run")


def _positive_int(v):
    n = int(v)
    if n < 1:
        raise argparse.ArgumentTypeError(f"must be >= 1, got {v}")
    return n


LAST_FOLDER = None            # folder of the run in progress (for the summary row of an aborted run)


def _sigterm(signum, frame):
    # a second TERM/INT while we are already aborting would interrupt the
    # cleanup (manifest, error.txt): ignore further signals from here on
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    raise KeyboardInterrupt


def main():
    signal.signal(signal.SIGTERM, _sigterm)   # docker stop / kill -TERM behave like Ctrl-C
    signal.signal(signal.SIGINT, _sigterm)
    parser = argparse.ArgumentParser(description="Run testbed experiments from scenario files.",
                                     formatter_class=argparse.RawDescriptionHelpFormatter,
                                     epilog=__doc__.split("Each run gets")[0])
    parser.add_argument("configs", nargs="*", help="scenario YAML file(s); none = built-in default scenario")
    parser.add_argument("--config", action="append", metavar="FILE", help="same as a positional file")
    parser.add_argument("--seed", type=int,
                        default=(int(os.environ["DTNET_SEED"]) if os.environ.get("DTNET_SEED") else None),
                        help="first run's seed; run i uses seed+i-1 (overrides the file; also $DTNET_SEED)")
    parser.add_argument("--runs", type=_positive_int, default=None,
                        help="runs per scenario file (overrides the file's runs:; default without a file: %d)"
                             % NUM_RUNS_NO_CONFIG)
    parser.add_argument("--fault", choices=scenario.FAULT_KINDS + ("random", "none"), default=None,
                        help="replace the file's faults with one fault of this kind (or none)")
    parser.add_argument("--no-fault", action="store_true", help="alias for --fault none")
    parser.add_argument("--check", action="store_true",
                        help="validate the file(s) and print the resolved plan without starting Mininet")
    parser.add_argument("--stop-on-error", action="store_true",
                        help="stop the batch at the first failed run (default: log it and continue)")
    args = parser.parse_args()

    jobs = load_jobs(args)
    if args.check:
        check(jobs, args)
        return 0

    batch_id = datetime.datetime.now().strftime("%Y-%m-%d-%H-%M-%S")
    summary_dir = os.path.join(data_root(), "network_data")
    os.makedirs(summary_dir, exist_ok=True)
    summary_path = os.path.join(summary_dir, "batch_summary.csv")
    total = sum(args.runs or cfg["runs"] for _, cfg, _ in jobs)
    print(f"[batch {batch_id}] {len(jobs)} scenario(s), {total} run(s); summary -> {summary_path}")

    n_done = n_failed = 0
    stop = False
    for source, cfg, text in jobs:
        if stop:
            break
        runs = args.runs or cfg["runs"]
        base, seed_source = scenario.pick_seed(cfg, args.seed)
        for i in range(1, runs + 1):
            if base is None:
                seed, src = int(time.time() * 1000) % (2**31), "clock"
            else:
                seed, src = (base + i - 1) % (2**31), f"{seed_source} + {i - 1}"
            row = {"batch_id": batch_id, "scenario": source, "run_index": i, "seed": seed,
                   "started": scenario.now_iso()}
            try:
                res = run_one(cfg, seed, src, i, source_name=source, raw_text=text)
                row.update(res)
                n_done += 1
            except KeyboardInterrupt:
                row.update({"status": "aborted", "folder": LAST_FOLDER or "", "error": "interrupted (SIGINT/SIGTERM)"})
                append_summary(summary_path, row)
                print(f"\n[run_exps] RUN {i} of {source} interrupted; batch stopped.", file=sys.stderr)
                return 130
            except RunFailed as e:
                n_failed += 1
                row.update({"status": "failed", "folder": e.folder or "", "error": str(e).replace("\n", " ")})
                print(f"\n[run_exps] RUN {i} of {source} FAILED at stage '{e.stage}':\n  {e.cause}", file=sys.stderr)
                if e.folder:
                    print(f"  logs kept in {e.folder} (see error.txt, setup/scenario_resolved.yaml)", file=sys.stderr)
                if args.stop_on_error:
                    print("[run_exps] --stop-on-error: stopping the batch.", file=sys.stderr)
                    stop = True
            append_summary(summary_path, row)
            if stop:
                break
            if i < runs:
                sleep(5)

    print(f"\n[batch {batch_id}] finished: {n_done} ok, {n_failed} failed -> {summary_path}")
    return 1 if n_failed else 0


if __name__ == "__main__":
    sys.exit(main())
