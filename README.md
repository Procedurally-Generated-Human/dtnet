# dtnet

dtnet emulates a network of routers on one machine, runs real applications
over it, injects faults at scheduled times, and logs the queues, the TCP
connections and the applications. The output is labelled cross-layer data for
analysis and model training.

**[Documentation](https://procedurally-generated-human.github.io/dtnet/)** · **[Watch a recorded run in your browser](https://procedurally-generated-human.github.io/dtnet/viewer/app/index.html#six-faults)** · **[Datasets](https://procedurally-generated-human.github.io/dtnet/datasets/)**

[![The run viewer showing an emulated network of 50 routers with six faults in place](docs/assets/viewer-map.png)](https://procedurally-generated-human.github.io/dtnet/viewer/app/index.html#six-faults)

## What it does

- **Network.** Any [TopoHub](https://www.topohub.org) topology, OSPF routing
  with FRR, a queue discipline on each router interface.
- **Traffic.** Bulk TCP downloads (iperf), adaptive video (goDASH players and
  a Caddy server) and gaming, real-time video over RTP/UDP.
- **Faults.** Link cut, router down, packet loss, delay, link flap and
  congestion, each logged with its target, start and end.
- **Data.** Every interface, TCP connection, route and application, as
  time-aligned CSV files and as temporal graphs.
- **Run viewer.** A web page that plays a run back on the network map.
- **Datasets.** Two ready-made datasets of 100 runs each, one of normal traffic and one with 400 labelled faults.

## Quick start

dtnet needs Linux on x86-64 and Docker. The first command downloads the
container image, about 5.6 GB.

```bash
git clone https://github.com/Procedurally-Generated-Human/dtnet.git
cd dtnet/emulator
./run.sh python3 run_exps.py scenarios/default.yaml --check   # checks the install
./run.sh python3 run_exps.py scenarios/first_run.yaml         # a 40 s run, about 80 s
```

The run is described by one YAML file,
[`first_run.yaml`](emulator/testbed/scenarios/first_run.yaml). The
[documentation](https://procedurally-generated-human.github.io/dtnet/get-started/first-run/) goes
through it step by step.

## Repository

| path | what it is |
|---|---|
| `emulator/run.sh` | Starts the container. Every command runs through it. |
| `emulator/testbed/` | The emulator, with the example scenarios in `scenarios/`. |
| `emulator/viewer/` | The run viewer. |
| `docs/` | The documentation site. |

## Licence

dtnet is released under the [GNU General Public License v3.0](LICENSE). The
container image also holds third-party software under its own licences,
including a modified [goDASH](https://github.com/uccmisl/godash) (GPL-3.0)
with its source in `/opt/godash`.
