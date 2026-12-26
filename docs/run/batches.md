---
description: "Build a dataset by running one scenario many times: seeds, reproducing a run, the batch summary, failed runs, stopping, and run time and disk use."
---

# Batches and seeds

The examples so far ran a single scenario once. A dataset for machine learning
needs many runs, each on a different network with different traffic. dtnet
does this with its built-in batches, which run one [scenario](../scenario/overview.md) many times, each run with its own seed. This page shows how to run a
batch, what the seed controls, and how to turn a batch into a training table.

## Run a scenario many times

```bash
./run.sh python3 run_exps.py scenarios/default.yaml --seed 1000 --runs 200
```

Run `i` uses seed `1000 + i - 1`, so the seeds are 1000 to 1199. Every random
value in the scenario is sampled again for each run. The file can hold both
values (`seed: 1000` and `runs: 200`), and the command line overrides them.
Without a seed (`seed: clock`, the default) each run takes a new seed from the
clock when it starts. Several files run one after the other, each from its own
seed, or all from `--seed` if you give it.

## Example: a fault dataset

`scenarios/fault_dataset.yaml` describes 200 runs of 90 s. Each run has a new
network, four bulk and eight video clients, and one fault on a link that carries traffic, either packet loss, delay or a link cut.

```yaml
--8<-- "emulator/testbed/scenarios/fault_dataset.yaml"
```

To start generating the dataset, run:

```bash
./run.sh --data /mnt/big/dtnet-data python3 run_exps.py scenarios/fault_dataset.yaml
```

## Batch summary

Every run of every batch appends one row to `network_data/batch_summary.csv`.

| Column | Meaning |
|---|---|
| `batch_id`, `started` | Times the command and the run started, in UTC like the run folder names. `batch_id` is the same for all rows of one batch. |
| `scenario` | The scenario file as given, or `(default)` without a file. |
| `run_index`, `seed` | Number of the run within its file, from 1, and the seed it used. |
| `folder` | The run folder, as the container sees it. Empty if the run failed before the folder existed. |
| `topology`, `faults`, `wall_s` | Filled for a finished run. `faults` has one `kind@target` per fault, or `none`. |
| `status` | `ok`, `failed` or `aborted`. |
| `error` | For a failed run, the stage in brackets and the cause. |

## What the seed determines

| Part of the run | Determined by the seed |
|---|---|
| Topology | Which one, when the file gives a list or `random`. |
| Links | Capacity and delay of every link. |
| Hosts | The number of each type, the router of each host, the server of each client. |
| Transport | The TCP congestion control of each host. |
| Queues | The queue discipline of each router interface. |
| Video clients | Bitrate adaptation algorithm and buffer size, when random. |
| Bulk transfers | The on and off periods of each client. |
| Faults | Kind, start, duration and parameters of each fault. |

Topology, hosts, congestion control, queue disciplines, video settings and
each fault use separate random streams. Changing `transport.cc` in the
file leaves the topology, the links and the hosts of a seed as they were, so
you can compare two settings on the same network.

A seed does not determine packet-level timing: the routers, the kernel network
stacks and the applications are real programs running in real time. Nor does
it determine a fault target written as `random` or `busiest`, which is selected
from the routes of the flows in the running network.
