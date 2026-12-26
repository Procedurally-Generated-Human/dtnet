---
description: "The structure of a scenario file, the forms a value can take, the defaults, and how to validate a file before running it."
---

# The scenario file

A scenario is one YAML file that describes an experiment. It sets the network, the hosts, the traffic, the faults and how long the run lasts. This page explains how the file is put together, the forms a value can take, and how to check a file before running it. Here is a small one:

```yaml
name: my-first-scenario
seed: 1
duration_s: 60

topology: gabriel/20/3

hosts:
  servers: {iperf: 1, video: 1, gaming: 1}
  clients: {iperf: 8, vod: 2, lll: 2, gaming: 1}

transport: {cc: [cubic, bbr]}
routers: {aqm: codel}

faults:
  - {kind: link, link: busiest, start_s: 20, duration_s: 10}
```

This defines a 20-router network with three servers and 13 clients, run for 60 seconds. From second 20 to second 30, the router link carrying the most flows is down. Save the file as `emulator/testbed/scenarios/my_scenario.yaml` and run it from `dtnet/emulator`:

```bash
./run.sh python3 run_exps.py scenarios/my_scenario.yaml
```

## Blocks

A scenario file is made of a few blocks, each responsible for one part of
the experiment. All of them are optional. From top to bottom, the blocks a
file can have:

| Block | What it sets | More |
|---|---|---|
| `name`, `seed`, `runs`, `duration_s` | Run label, seed, number of runs, duration | [Batches and seeds](../run/batches.md) |
| `topology` | The graph of routers and links | [Topology and links](topology.md) |
| `hosts` | Servers and clients: how many of each type, on which routers | [Hosts](hosts.md) |
| `transport` | TCP congestion control of each host | [Traffic](traffic.md) |
| `routers` | Queue discipline of each router interface, OSPF protection | [Topology and links](topology.md) |
| `applications` | Settings of bulk transfer, video and gaming | [Traffic](traffic.md) |
| `faults`, `fault_defaults` | Fault kinds, targets and times, and the ranges of random fault parameters | [Faults](faults.md) |
| `logging` | Sampling intervals of interfaces, TCP sockets and paths | [Defaults](#defaults) |

## Defaults

Every key is optional and takes its default when omitted. `scenarios/default.yaml` lists every key with its default and a comment. Blocks merge key by key: `routers: {aqm: codel}` keeps every other router setting.

??? example "`scenarios/default.yaml`: every key and its default"

    ```yaml
    --8<-- "emulator/testbed/scenarios/default.yaml"
    ```

An empty file is valid. It gives 100 seconds on a random topology of 15 to 50 routers, one server of each type, as many clients as routers, random congestion control and queue disciplines, and one fault of a random kind.

## Value forms: fixed, list, range, random

A value can be fixed, or left to chance in a controlled way. It can be a list of options to pick from, a range to draw a number from, or `random`. Here is
each form in use:

```yaml
topology: [gabriel/20/3, gabriel/25/0]   # a list: one entry, chosen per run
transport:
  cc: random                             # random: cubic, bbr or reno, chosen per host
routers:
  aqm: [pfifo, codel]                    # a list: one of the two, chosen per interface
faults:
  - kind: delay                          # a fixed value
    start_s: {range: [20, 40]}           # a range: a number between 20 and 40
    duration_s: 15
    extra_delay_ms: [50, 100, 200]       # a list: one of the three
```

For a fault field, `random` samples the matching range in `fault_defaults`. All random values derive from the run's seed: see [Batches and seeds](../run/batches.md). The run folder keeps a copy of the scenario with every random value filled in, `scenario_resolved.yaml`.

Not every key accepts every form. Categorical keys such as `topology`, `transport.cc`, `routers.aqm`, a video client's `abr` and a fault's `kind` accept a list or `random`. Numeric keys, which are a fault's times and parameters and the host counts, accept a range. `seed`, `runs`, `duration_s` and `logging` take one fixed value.

The meaning of a list depends on the key:

| Key | A list is | Example |
|---|---|---|
| `topology`, `transport.cc`, `routers.aqm`, `abr`, a fault's `kind` | A choice: one entry at random. | `cc: [cubic, bbr]` |
| A fault's time or setting | A choice. A range is written `{range: [lo, hi]}`. | `extra_delay_ms: [50, 200]` is 50 or 200 |
| A host count under `hosts` | A placement: one host per entry, on that router. | `iperf: [2, 5, 5]` |
| `fault_defaults`, `applications.iperf` | A range `[min, max]`. | `on_s: [10, 30]` is 10 to 30 s |

A map sets a value per host or per interface. A host can be named in a map only if the file pins it to a router, by listing that router under `hosts`:

```yaml
topology: gabriel/15/0
hosts:
  clients: {iperf: [2, 5, 5], vod: 2, lll: 2, gaming: 1}
transport:
  cc: {default: cubic, h_2_1: bbr}
routers:
  aqm: {default: pfifo, "2:7": codel}
```

`iperf: [2, 5, 5]` pins three bulk-transfer clients, one on router 2 and two on router 5. Pinned hosts take the first numbers on their router, so they are `h_2_1`, `h_5_1` and `h_5_2` in every run, and the map can name `h_2_1`. `"2:7"` is router 2's interface towards router 7. `--check` on this file prints:

```text
  iperf_servers   h_11_1
  video_servers   h_7_1
  gaming_servers  h_6_1
  iperf_clients   h_2_1 h_5_1 h_5_2
  vod_clients     h_6_2 h_10_1
...
TCP CC     : {'cubic': 10, 'bbr': 1}
AQM        : {'pfifo': 60, 'codel': 1} over 61 router interfaces
```

The other hosts are placed at random and get their names per run, so the file cannot name them.

## Validate a file

`--check` validates the file and prints the plan of its first run without starting the network.

```bash
./run.sh python3 run_exps.py scenarios/first_run.yaml --check
```

```text
scenarios/first_run.yaml: OK (1 run; run 1 shown with seed 77 (scenario seed 77); run i uses seed+i-1)
...
Topology   : gabriel/15/0
Hosts      : 17 on 8 routers
  iperf_servers   h_3_1
  video_servers   h_1_1
  gaming_servers  h_4_1
  iperf_clients   h_1_2 h_10_1 h_6_1 h_13_1 h_10_2 h_6_2 h_6_3 h_11_1
...
  h_3_1 serves 8 iperf
  h_1_1 serves 2 vod, 2 lll
  h_4_1 serves 2 gaming
Links      : capacity 10–20 Mbit/s, delay 1–5 ms
Server links: 100 Mbit/s each
TCP CC     : {'bbr': 10, 'cubic': 2, 'reno': 5}
AQM        : {'red': 25, 'codel': 20, 'pfifo': 22} over 67 router interfaces
...
Faults     : 2
  [0] kind=flap target=busiest {'start_s': 10, 'duration_s': 12, 'down_s': 2, 'up_s': 3}
  [1] kind=router target=random {'start_s': 25, 'duration_s': 8}
  (random targets and parameters are drawn at run time, after traffic starts)
```

The plan names every host and counts the assigned congestion controls and queue disciplines. It has neither link capacities nor fault targets: a `busiest` or `random` target is selected in the running network. With `seed: clock` the plan uses the example seed 12345, so a real run differs.

## Validation errors

`scenarios/bad_example.yaml` is intentionally invalid. Three of its lines:

```yaml
hosts:
  servers: {iperf: 1, video: 0}
transport:
  cc: [cubic, vegas]
routers:
  aqm: {default: pfifo, "3:9": red}
```

`--check` reports 13 errors, among them:

```text
scenarios/bad_example.yaml: 13 errors
  hosts.servers.video = 0
      vod and lll clients need at least one video server (set the client counts to 0 to turn them off)
  transport.cc[1] = 'vegas'
      not allowed. Allowed: cubic, bbr, reno
...
  routers.aqm.3:9
      no interface 3:9 in gabriel/15/0. router 3 connects to: 13, 7.
...

run_exps: 1 scenario file(s) rejected, nothing was run.
```

Each entry gives the key path (list indices from 0), the value, and the allowed values. Routers, links and interfaces you name must exist in the topology. With a list of topologies or `random`, they must exist in every candidate. Validation also runs before every real run: if any file on the command line is rejected, nothing starts and the exit code is 2.
