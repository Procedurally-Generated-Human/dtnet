# video_helpers.py
# Adds DASH video streaming (HTTP/2 over TCP via Caddy + goDASH) to the IPMininet testbed.
# Supports two streaming types:
#   VoD  — Video on Demand   : Tears of Steel,  maxBuffer=60, adapt=conventional
#   LLL  — Low-Latency Live  : Big Buck Bunny,   maxBuffer=6,  adapt=conventional
# Both types share the same Caddy server(s). Several servers can run at once, one Caddy per server host.
import os
import random
import re
import json
from time import sleep

CADDY = "/usr/bin/caddy"

# MPD paths served by the Caddy server
MPD_VOD = "tos_4sec_main/x264/tearsofsteel/DASH_Files/main/tearsofsteel_enc_x264_dash.mpd"
MPD_LLL = "bbb_2sec_main/x264/bbb/DASH_Files/main/bbb_enc_x264_dash.mpd"

# Per-type goDASH settings (from the reference code)
VOD_SETTINGS = {
    "adapt":           "conventional",
    "max_buffer":      60,
    "stream_duration": 200,
}
LLL_SETTINGS = {
    "adapt":           "conventional",
    "max_buffer":      6,
    "stream_duration": 200,
}

# ─────────────────────────────────────────────
# Internal helpers
# ─────────────────────────────────────────────
def _write_caddyfile(server_ip: str, video_root: str, access_log: str, out_path: str):
    content = f"""{{
\tauto_https disable_redirects
}}
{server_ip}:443 {{
\ttls internal
\tencode gzip
\troot * {video_root}
\tfile_server
\tlog {{
\t\toutput file {access_log}
\t\tformat json
\t}}
}}
"""
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w") as f:
        f.write(content)


def _write_godash_config(template_path: str, out_path: str, url: str,
                          output_folder: str, log_file: str,
                          adapt: str = "conventional",
                          max_buffer: int = 60,
                          stream_duration: int = 200,
                          debug: str = "on",
                          terminal_print: str = "on"):
    with open(template_path) as f:
        cfg = json.load(f)
    for k in list(cfg.keys()):
        if k == "url":
            cfg[k] = url
        elif k == "outputFolder":
            cfg[k] = output_folder
        elif k == "logFile":
            cfg[k] = log_file
        elif k == "adapt":
            cfg[k] = adapt
        elif k == "maxBuffer":
            cfg[k] = max_buffer
        elif k == "streamDuration":
            cfg[k] = stream_duration
        elif k == "debug":
            cfg[k] = debug
        elif k == "terminalPrint":
            cfg[k] = terminal_print
        elif k == "quic":
            cfg[k] = "off"
        elif k == "useTestbed":
            cfg[k] = "on"
        elif k == "serveraddr":
            cfg[k] = "off"
        elif k == "QoE":
            cfg[k] = "off"
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w") as f:
        json.dump(cfg, f, indent=2)


def _start_ss_logger(node, port: int, duration: int, interval: float,
                     out_path: str, pid_dir: str):
    pidfile = os.path.join(pid_dir, f"ss_video_{node.name}.pid")
    cmd = (
        "sh -lc '"
        f"( START=$(date +%s); END=$((START+{duration})); "
        f"while [ $(date +%s) -lt $END ]; do "
        f'  echo "===== $(date +%s%3N) ====="; '
        f"  ss -ti state established \"( sport = :{port} )\" 2>/dev/null || true; "
        f'  echo ""; '
        f"  sleep {interval}; "
        f"done > \"{out_path}\" ) & "
        f"echo $! > \"{pidfile}\""
        "'"
    )
    node.cmd(cmd)


def _launch_godash_client(client, srv_ip, mpd_path, settings, label,
                           video_dir, config_dir, pid_dir, godash_bin, godash_config):
    """
    Launch one goDASH client process on *client* node.
    label is 'vod' or 'lll' — used in log/config filenames.

    goDASH appends its own internal folder structure to whatever outputFolder
    is set to, so we cd into the target log dir and set outputFolder to just
    "./" — that way logs land in:
        <client_log_dir>/files/ (goDASH appends files/ itself)
    instead of the deeply nested mess you get when passing an absolute path.
    """
    url = f"https://{srv_ip}/{mpd_path}"
    client_log_dir = os.path.join(video_dir, "godash_logs", f"{client.name}_{label}")
    os.makedirs(client_log_dir, exist_ok=True)

    cfg_path = os.path.join(config_dir, f"config_{client.name}_{label}.json")
    _write_godash_config(
        template_path=godash_config,
        out_path=cfg_path,
        url=url,
        # Use a simple relative path — goDASH is launched with cwd=client_log_dir
        # so logs end up at <client_log_dir>/files/ (goDASH appends files/ itself) with no nesting madness
        output_folder="./",
        log_file=f"log_{client.name}_{label}",
        adapt=settings["adapt"],
        max_buffer=settings["max_buffer"],
        stream_duration=settings["stream_duration"],
    )

    client.cmd(
        f"cd {client_log_dir} && {godash_bin} --config {cfg_path} "
        f"> {client_log_dir}/stdout.log 2>&1 &"
    )
    pidfile = os.path.join(pid_dir, f"video_client_{client.name}_{label}.pid")
    client.cmd(f"echo $! > {pidfile}")

    print(f"[VIDEO/{label.upper()}] goDASH on {client.name} -> {url}")
    print(f"[VIDEO/{label.upper()}] logs -> {client_log_dir}/files/")
    return {
        "url":     url,
        "config":  cfg_path,
        "log_dir": client_log_dir,
        "label":   label,
    }


# ─────────────────────────────────────────────
# Public API
# ─────────────────────────────────────────────
def start_video_streaming(
    net,
    video_dir: str,
    pid_dir: str,
    godash_bin: str,
    godash_config: str,
    video_root: str = "/var/www/html",
    ss_interval: float = 0.1,
    experiment_duration: int = 120,
    # server pinning
    server_hosts: list = None,
    # VoD client pinning
    vod_client_hosts: list = None,
    # LLL client pinning
    lll_client_hosts: list = None,
    # legacy fallback counts (used only when pinned lists are not provided)
    num_video_servers: int = 1,
    num_vod_clients: int = 1,
    num_lll_clients: int = 1,
    rng=None,
    # per-client goDASH overrides: {host: {"adapt", "max_buffer", "stream_duration", "mpd"}}
    client_settings: dict = None,
    # {client host: server host}: which server each client streams from
    client_server: dict = None,
):
    """
    Start Caddy server(s) and goDASH clients for both VoD and LLL streaming.

    VoD clients  : Tears of Steel, maxBuffer=60, adapt=conventional
    LLL clients  : Big Buck Bunny,  maxBuffer=6,  adapt=conventional

    Both types connect to the same Caddy server(s).

    Parameters
    ----------
    server_hosts      : list of host name strings for video servers
    vod_client_hosts  : list of host name strings for VoD clients
    lll_client_hosts  : list of host name strings for LLL clients
    client_server     : {client: server} pairing; a client missing from it
                        gets a server picked with rng
    rng               : random.Random used for that pick
                        (defaults to the global random module)

    If the pinned lists are not provided, the first N hosts from net are used
    as a fallback (original behaviour).

    Returns
    -------
    dict with keys: servers, vod_clients, lll_clients, clients, video_dir
    """
    os.makedirs(video_dir, exist_ok=True)
    os.makedirs(pid_dir, exist_ok=True)

    # ── Resolve host objects ──────────────────────────────────────────────────
    if server_hosts is not None:
        video_servers = [net[h] for h in server_hosts]
    else:
        all_hosts = [n for n in net.values() if n.name.startswith("h_")]
        video_servers = all_hosts[:num_video_servers]

    if vod_client_hosts is not None:
        vod_clients = [net[h] for h in vod_client_hosts]
    else:
        all_hosts = [n for n in net.values() if n.name.startswith("h_")]
        start = len(video_servers)
        vod_clients = all_hosts[start:start + num_vod_clients]

    if lll_client_hosts is not None:
        lll_clients = [net[h] for h in lll_client_hosts]
    else:
        all_hosts = [n for n in net.values() if n.name.startswith("h_")]
        start = len(video_servers) + len(vod_clients)
        lll_clients = all_hosts[start:start + num_lll_clients]

    print(f"\n[VIDEO] Servers     : {[s.name for s in video_servers]}")
    print(f"[VIDEO] VoD clients : {[c.name for c in vod_clients]}")
    print(f"[VIDEO] LLL clients : {[c.name for c in lll_clients]}")

    # ── Start Caddy on each server ────────────────────────────────────────────
    server_info = {}
    caddyfile_dir = os.path.join(video_dir, "caddyfiles")
    os.makedirs(caddyfile_dir, exist_ok=True)

    # Leftovers from an earlier run go first, once. All hosts share one process
    # table, so a pkill issued on one server would also end the Caddy that was
    # just started on another.
    if video_servers:
        video_servers[0].cmd(f"pkill -f {CADDY} 2>/dev/null || true")
        sleep(0.5)
        video_servers[0].cmd(f"sudo setcap CAP_NET_BIND_SERVICE=+eip {CADDY} 2>/dev/null || true")
    for srv in video_servers:
        srv_ip = srv.IP()
        caddyfile = os.path.join(caddyfile_dir, f"Caddyfile_{srv.name}")
        access_log = os.path.join(video_dir, f"{srv.name}_caddy_access.log")
        _write_caddyfile(srv_ip, video_root, access_log, caddyfile)
        caddy_log = os.path.join(video_dir, f"{srv.name}_caddy.log")
        result = srv.cmd(
            f"{CADDY} start --config {caddyfile} --adapter caddyfile "
            f"> {caddy_log} 2>&1"
        )
        print(f"[VIDEO] Caddy on {srv.name} ({srv_ip}): {result.strip() or 'started'}")
        ss_log = os.path.join(video_dir, f"{srv.name}_ss.log")
        _start_ss_logger(srv, port=443, duration=experiment_duration,
                         interval=ss_interval, out_path=ss_log, pid_dir=pid_dir)
        print(f"[VIDEO] ss logger on {srv.name}:443 -> {ss_log}")
        server_info[srv.name] = {
            "ip":         srv_ip,
            "caddyfile":  caddyfile,
            "access_log": access_log,
            "ss_log":     ss_log,
        }

    # ── Every server must answer ──────────────────────────────────────────────
    # Asked on the server host itself, so the answer says whether that Caddy is
    # up and serving, whatever the state of the network. A server that does not
    # answer would leave its clients without video for the whole run, with
    # nothing in the data to show why: that run is stopped here instead.
    for srv in video_servers:
        srv_ip = server_info[srv.name]["ip"]
        mpd_url = f"https://{srv_ip}/{MPD_VOD}"
        code = ""
        for _ in range(10):
            out = srv.cmd(f"curl -k -s -o /dev/null -w 'HTTP=%{{http_code}}' --max-time 3 {mpd_url}")
            m = re.search(r"HTTP=(\d{3})", out or "")
            code = m.group(1) if m else ""
            if code == "200":
                break
            sleep(1)
        print(f"[VIDEO] {srv.name} answers on {srv_ip}:443: HTTP {code or '?'}")
        if code != "200":
            raise RuntimeError(f"video server {srv.name} ({srv_ip}) does not serve {MPD_VOD} "
                               f"(HTTP {code or 'no answer'}); see {server_info[srv.name]['caddyfile']} "
                               f"and {os.path.join(video_dir, srv.name + '_caddy.log')}")

    config_dir = os.path.join(video_dir, "configs")
    os.makedirs(config_dir, exist_ok=True)

    if rng is None:
        rng = random
    client_server = client_server or {}
    by_name = {s.name: s for s in video_servers}

    def server_for(client):
        name = client_server.get(client.name)
        if name is None:
            return rng.choice(video_servers)
        if name not in by_name:
            raise ValueError(f"video client {client.name}: its server {name} is not among the video servers "
                             f"{sorted(by_name)}")
        return by_name[name]

    # ── Reachability from a client (information only) ─────────────────────────
    # Each server is asked by one of its own clients, so no server sees a
    # request from a client it does not serve.
    all_clients = vod_clients + lll_clients
    if client_server:
        for srv in video_servers:
            mine = [c for c in all_clients if client_server.get(c.name) == srv.name]
            if not mine:
                continue
            mpd_url = f"https://{server_info[srv.name]['ip']}/{MPD_VOD}"
            result = mine[0].cmd(f"curl -k -s -o /dev/null -w '%{{http_code}}' --max-time 3 {mpd_url}")
            print(f"[VIDEO] Sanity check {mine[0].name} -> {srv.name}: HTTP {result.strip()}")
    elif all_clients:
        probe_client = all_clients[0]
        for srv in video_servers:
            mpd_url = f"https://{server_info[srv.name]['ip']}/{MPD_VOD}"
            result = probe_client.cmd(f"curl -k -s -o /dev/null -w '%{{http_code}}' --max-time 3 {mpd_url}")
            print(f"[VIDEO] Sanity check {probe_client.name} -> {srv.name}: HTTP {result.strip()}")

    # ── Launch VoD clients ────────────────────────────────────────────────────
    vod_client_info = {}
    client_settings = client_settings or {}
    for client in vod_clients:
        srv = server_for(client)
        srv_ip = server_info[srv.name]["ip"]
        settings = {**VOD_SETTINGS, **client_settings.get(client.name, {})}
        info = _launch_godash_client(
            client=client,
            srv_ip=srv_ip,
            mpd_path=settings.get("mpd", MPD_VOD),
            settings=settings,
            label="vod",
            video_dir=video_dir,
            config_dir=config_dir,
            pid_dir=pid_dir,
            godash_bin=godash_bin,
            godash_config=godash_config,
        )
        info["server"] = srv.name
        info["settings"] = {k: settings[k] for k in ("adapt", "max_buffer", "stream_duration")}
        vod_client_info[client.name] = info

    # ── Launch LLL clients ────────────────────────────────────────────────────
    lll_client_info = {}
    for client in lll_clients:
        srv = server_for(client)
        srv_ip = server_info[srv.name]["ip"]
        settings = {**LLL_SETTINGS, **client_settings.get(client.name, {})}
        info = _launch_godash_client(
            client=client,
            srv_ip=srv_ip,
            mpd_path=settings.get("mpd", MPD_LLL),
            settings=settings,
            label="lll",
            video_dir=video_dir,
            config_dir=config_dir,
            pid_dir=pid_dir,
            godash_bin=godash_bin,
            godash_config=godash_config,
        )
        info["server"] = srv.name
        info["settings"] = {k: settings[k] for k in ("adapt", "max_buffer", "stream_duration")}
        lll_client_info[client.name] = info

    return {
        "servers":     server_info,
        "vod_clients": vod_client_info,
        "lll_clients": lll_client_info,
        # combined key so path tracking / log collection can iterate all clients
        "clients":     {**vod_client_info, **lll_client_info},
        "video_dir":   video_dir,
    }


def stop_video_streaming(net, pid_dir: str):
    print("\n[VIDEO] Stopping video streaming...")
    if not os.path.isdir(pid_dir):
        return
    nodes = {n.name: n for n in net.values()}
    for pidname in os.listdir(pid_dir):
        if not pidname.endswith(".pid"):
            continue
        if not (pidname.startswith("video_client_") or pidname.startswith("ss_video_")):
            continue
        if pidname.startswith("video_client_"):
            node_name = pidname[len("video_client_"):-4]
            # strip _vod / _lll suffix to get the actual node name
            for suffix in ("_vod", "_lll"):
                if node_name.endswith(suffix):
                    node_name = node_name[:-len(suffix)]
                    break
        else:
            node_name = pidname[len("ss_video_"):-4]
        node = nodes.get(node_name)
        if not node:
            continue
        pidpath = os.path.join(pid_dir, pidname)
        node.cmd(f"sh -lc 'kill $(cat \"{pidpath}\") 2>/dev/null || true'")
    for node in net.values():
        node.cmd(f"pkill -f {CADDY} 2>/dev/null || true")
    print("[VIDEO] Stopped.")


def collect_godash_logs(video_info: dict, video_dir: str):
    print("\n[VIDEO] goDASH log locations:")
    for label, client_dict in [("VoD", video_info["vod_clients"]),
                                ("LLL", video_info["lll_clients"])]:
        print(f"\n  [{label}]")
        for client_name, info in client_dict.items():
            log_dir = os.path.join(info["log_dir"], "files")
            if os.path.isdir(log_dir):
                files = os.listdir(log_dir)
                print(f"    {client_name} -> {log_dir} ({len(files)} files)")
                for f in files:
                    print(f"      {f}")
            else:
                print(f"    {client_name} -> {log_dir} (not found)")
    print("\n[VIDEO] Server logs:")
    for srv_name, info in video_info["servers"].items():
        print(f"  {srv_name} caddy access log -> {info['access_log']}")
        print(f"  {srv_name} ss log           -> {info['ss_log']}")