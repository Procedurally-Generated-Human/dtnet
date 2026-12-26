---
description: "Run your first dtnet scenario: a 15-router network with diverse traffic, a link flap and a router failure, and the data it produces."
---

# Your first run

This page walks you through your first run with dtnet, from the scenario file
to the data it produces, and gives you an idea of what the tool can do. The
scenario we will be running is `first_run.yaml`, found in the
`emulator/testbed/scenarios/` folder of the repository.

## The idea

We want to see how two faults, a flapping link and a router outage, affect a
network that carries a mix of traffic, with bulk downloads, video streaming
and gaming.

## The scenario

In dtnet, the scenario you emulate is described by a YAML file. YAML is a
plain text format for settings, written as `key: value` pairs, with
indentation for the settings that belong together. A scenario file follows a
fixed structure, with one block for the network, one for the hosts, one for
the faults, and so on ([The scenario file](../scenario/overview.md) lists them all).
Here is the file for this scenario.

```yaml
--8<-- "emulator/testbed/scenarios/first_run.yaml"
```

- **Topology.** `gabriel/15/0` is a network of 15 routers, given by its key on
  [TopoHub](https://www.topohub.org). Any other topology on TopoHub can be used
  instead.
- **Duration.** Traffic runs for 40 seconds.
- **Servers.** One for bulk downloads (`iperf`), one for video and one for
  gaming, each placed on a different router at random.
- **Clients.** 8 bulk downloads, 2 video on demand (`vod`), 2 low-latency live
  video (`lll`) and 2 gaming, also placed at random, mostly on routers at
  the edge of the network. Each one connects to the server of its type.
- **Faults.** The first fault starts at second 10: the busiest link flaps for
  12 seconds (down about 2 seconds, then up about 3 seconds). The second fault
  happens at second 25, when a random router fails for 8 seconds.

Anything the file leaves out takes its default value. The seed makes the
random choices the same every time you run the file.

[![The network of the first run: 15 routers, 3 servers and 14 clients](../assets/first-run-network.png)](../viewer/app/index.html#first-run)

*The 15 routers of this run and their hosts. Servers are purple, bulk download
clients blue, video clients orange and gaming clients green.*

[:lucide-play: Watch the finished run](../viewer/app/index.html#first-run){ .md-button .md-button--primary .dt-big }

## 1. Run it

Once dtnet is [installed](install.md) successfully, run the scenario from
`dtnet/emulator`.

```bash
./run.sh python3 run_exps.py scenarios/first_run.yaml
```

It takes about 80 seconds. 40 of them are traffic, and the rest is spent
starting the network and converting the logs. While it runs, it prints what it is doing. These are
the most relevant lines of the output.

```text
...
RUN 1 — scenarios/first_run.yaml — Topology: gabriel/15/0
...
  servers              ['h_3_1', 'h_1_1', 'h_4_1']
...
Fault [0]          : FlapFault(3<->13, start=10.0s, duration=12.0s, down_s=2.0, up_s=3.0, jitter=0.3)  {'bw_mbps': 18, 'delay_ms': 1, 'flows_on_link': 9, 'picked': 'busiest of 25 candidate links'}
Fault [1]          : RouterFault(5, start=25.0s, duration=8.0s)  {'neighbors': '1 12 14 8 9', 'hosts': 'none'}
...
Run 1 done! -> /data/network_data/2026-12-13-04-11-53
...
[batch 2026-12-13-04-11-41] finished: 1 ok, 0 failed -> /data/network_data/batch_summary.csv
```

- **Hosts.** In dtnet, a host is named after the router it is attached to,
  as `h_<router>_<number>`. For example, `h_3_1` is the first host on
  router 3.
- **Faults.** dtnet picks the targets once traffic is running. The busiest
  link was the one between routers 3 and 13, carrying 9 of the 14 flows. The
  failed router, selected at random, is router 5, which has five neighbours
  and no hosts.
- **Run folder.** `Run 1 done!` names the folder where the run's data was
  saved. The path is printed from inside the container, so it differs from
  the path on your machine. There, the folder is in
  `emulator/testbed/network_data/`, or, if you started the run with
  `--data DIR`, in `DIR/network_data/`.

## 2. Look at the run folder

Everything recorded about one run is stored in its run folder. The folder is
named after the time it was created, so yours has a different name. It holds
three folders. `setup/` describes the run, with the scenario's random choices filled in, the network, and which client talks to which server.
`clean/` holds the data, as CSV files, and is the folder you will work with.
`raw/` keeps the output of the measuring tools, from which `clean/` was made.

```text
network_data/2026-12-13-04-11-53/
├── setup/
│   └── ...
├── clean/
│   ├── events.csv          what happened when: run start and end, every fault
│   ├── interfaces/         each interface: traffic, drops and queue length
│   ├── transport/          each host: its TCP connections (RTT, congestion window, ...)
│   ├── paths/              each client: the route its traffic takes
│   └── applications/       each client: its downloads, video or game stream
└── raw/
    └── ...
```

Files in `clean/interfaces/` are named after interfaces. For example,
`3-eth3.csv` is interface `eth3` of router 3, and `h_3_1-eth0.csv` is the
interface of host `h_3_1`. [The run folder](../data/run-folder.md) goes
through every file.

`clean/events.csv` has one row for everything that happened during the run.
These are its main lines.

```text
ts_ms,event_type,details
...
1797135137999,run_start,duration_s=40;faults=2
...
1797135147999,link_cut_request,3<->13
1797135148002,link_cut_done,3<->13;downed=3:3-eth3;13:13-eth1
1797135149848,link_restore_request,intfs=3:3-eth3;13:13-eth1
1797135149859,link_restore_done,intfs=3:3-eth3;13:13-eth1
...
1797135163016,router_cut_done,5;downed=5:5-eth0;1:1-eth3;5:5-eth3;12:12-eth1;5:5-eth4;14:14-eth0;5:5-eth1;8:8-eth2;5:5-eth2;9:9-eth1
...
1797135178039,run_end,elapsed_s=40.0
```

Reading it from the top, the run starts, and 10 seconds later (the timestamps
are in milliseconds) the link between routers 3 and 13 goes down, by taking
down the interface at each end. 1.9 seconds later it is back up. The flap
repeats until second 22. At second 25 router 5 fails, taking all ten
interfaces between it and its neighbours down with it. The run ends at second
40.
