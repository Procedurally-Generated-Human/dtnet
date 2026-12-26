---
description: "Two datasets made with dtnet, ready for training: 100 runs of normal traffic, and 100 runs with four labelled faults each."
---

# Datasets

dtnet comes with two datasets, made with the emulator and ready for training
models. One has no faults, for learning how a network behaves under normal
traffic. The other has four faults in every run, with labels, for learning to
detect and diagnose them. Both use the same networks, traffic and file format,
so a model can be trained on one and tested on the other.

<div class="grid cards" markdown>

-   :lucide-activity: **dtnet-normal**

    100 runs of 100 s, no faults. Everything that changes comes from the
    traffic.

    [Details](#dtnet-normal) · [Download](https://github.com/Procedurally-Generated-Human/dtnet/releases/download/datasets-v1/dtnet-normal.tar.gz) (740 MB)

-   :lucide-zap: **dtnet-faulty**

    100 runs of 100 s, four faults per run: link cuts, congestion or extra
    delay, and a link flap.

    [Details](#dtnet-faulty) · [Download](https://github.com/Procedurally-Generated-Human/dtnet/releases/download/datasets-v1/dtnet-faulty.tar.gz) (580 MB)

</div>

## Download

Both datasets are files of the
[datasets release](https://github.com/Procedurally-Generated-Human/dtnet/releases/tag/datasets-v1) on GitHub.

```bash
curl -LO https://github.com/Procedurally-Generated-Human/dtnet/releases/download/datasets-v1/dtnet-normal.tar.gz
curl -LO https://github.com/Procedurally-Generated-Human/dtnet/releases/download/datasets-v1/dtnet-faulty.tar.gz
tar -xzf dtnet-normal.tar.gz
tar -xzf dtnet-faulty.tar.gz
```

| Dataset | Download | Unpacked |
|---|---|---|
| dtnet-normal | 740 MB | 5.2 GB |
| dtnet-faulty | 580 MB | 4.0 GB |

## What both have in common

Each run is a folder with every log already cleaned into CSV files:
interfaces, TCP connections, routes, bulk downloads, video segments and gaming
streams, all time-aligned. It is a [run folder](data/run-folder.md) without
the raw logs.

- **Networks.** Gabriel graphs of 15, 20, 25 or 30 routers from
  [TopoHub](https://www.topohub.org). Router links have 10 to 20 Mbit/s,
  1 to 5 ms of delay and a queue of 200 packets, with tail drop, RED or CoDel per
  interface. Server links have 100 Mbit/s.
- **Load.** Light, normal or heavy: 1, 1.5 or 2 clients per router.
- **Traffic.** About half the clients receive bulk downloads, on for 1 to
  20 s and off for 1 to 20 s. The others watch video on demand or low-latency
  live video, or receive gaming traffic. TCP congestion control is
  cubic, bbr or reno, drawn per host.
- **One row per run** in `runs.csv`: topology, load, seed, number of clients
  of each type, number of samples and drops.
- **A README** in each dataset lists every file and the columns you will
  most likely use.

To test on networks a model has not seen, split the runs by graph number:
for example graphs 0 to 6 for training, 7 for validation and 8 to 9 for
testing.

## dtnet-normal

100 runs on 36 different graphs, 25 runs for each network size. 20 runs are
light, 40 normal and 40 heavy. With no faults, every change in the data comes
from the traffic itself, as bulk downloads start and stop, video players switch quality and queues fill and drain.

Use it to train models that forecast the state of the network, such as link load, queue length, packet drops, round-trip times or video quality.

## dtnet-faulty

100 runs on 40 different graphs, with the same number of runs per network size
and load as dtnet-normal. Graphs with the same name as in dtnet-normal are
the same graphs, with other link capacities, hosts and traffic. Every run has
the same plan of four faults on links between routers:

| Fault | Kind | Target | Starts | Lasts |
|---|---|---|---|---|
| 1 | Link cut | The link carrying the most flows | 22 to 28 s | 8 to 14 s |
| 2 | Congestion (74 runs) or delay (26 runs) | A random link | 38 to 46 s | 10 to 16 s |
| 3 | Link cut | A random link | 58 to 64 s | 8 to 14 s |
| 4 | Link flap | A random link | 76 to 80 s | 14 to 18 s |

Times are seconds after the start of the run, and nothing is injected
before 22 s. `faults.csv` has one row per fault. Each row gives its kind, the two routers of the link, when it was applied and removed, how many flows crossed the link, and its parameters. These are the labels.

Use it to train models that detect a fault, tell its kind, or find where it
is. It can also be used for forecasting, like dtnet-normal.

## Before you train

- Keep the rows between `run_start` and `run_end` in `clean/events.csv`. The
  logs start well before the run and end after it.
- Samples are not on a regular grid, and each file has its own sample times.
  Resample before stacking interfaces.
- In dtnet-normal, about 38 % of the links between routers carry almost nothing. Many are the
  reverse direction of a busy link and carry only acknowledgements.
