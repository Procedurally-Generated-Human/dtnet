---
description: "What dtnet needs, how to install it with one clone, how to check the install, and where runs are stored."
---

# Install

dtnet runs inside a Docker container, so installing it means cloning the code
and letting the first run download the container. To see a run before
installing, open the [run viewer](../viewer/app/index.html) on this site. It
includes three recorded runs.

## Requirements

| | |
|---|---|
| System | Linux on x86-64 |
| Docker | Installed, with permission to start privileged containers |
| Disk | About 6 GB for the container image, plus the runs. A 60-second run on 50 routers takes about 460 MB. |

The container needs privileges because dtnet builds its network in the host
kernel ([Mounts](../reference/cli.md#mounts)).

## Install and check

```bash
git clone https://github.com/Procedurally-Generated-Human/dtnet.git
cd dtnet/emulator
./run.sh python3 run_exps.py scenarios/default.yaml --check
```

The last command checks the install. The first time you run it, `run.sh`
downloads the container image, about 5.6 GB, and shows Docker's progress.
Later commands start at once.

`--check` then reads the default scenario and prints the plan of its run
without starting a network. After a few start-up lines from the container,
the output begins with:

```text
scenarios/default.yaml: OK (1 run; run 1 shown with seed 12345 (clock (example seed 12345 for --check)); run i uses seed+i-1)
Scenario   : default
...
```

`OK` means the install works. Every command in this documentation runs from
`dtnet/emulator` in the same way, through `run.sh`.

## The code and the image

The clone holds dtnet itself, the Python code that builds the network, runs
it and writes the logs, along with the example scenarios and the viewer. The
image holds the software dtnet drives, such as FRR, Open vSwitch, iperf,
goDASH and GStreamer, and the videos.

Each time, `run.sh` starts a container from the image and mounts your clone
into it, so the container always runs the code in your clone. A change to the
code or a new scenario file takes effect on the next run.

```mermaid
flowchart LR
  A["your clone<br>emulator/"] -- "mounted into" --> C["container"]
  B["image<br>ghcr.io/procedurally-generated-human/dtnet:v5"] -- "started by run.sh" --> C
  C -- "run folders" --> D["data folder"]
```

## Where runs are stored

Each run writes one folder, named after the time it started (in UTC). By
default the folders go next to the code:

```text
emulator/testbed/network_data/
├── 2026-12-13-04-11-53/     one run
└── batch_summary.csv        one row per run
```

To keep runs elsewhere, for example on a larger disk, pass `--data` before
the command:

```bash
./run.sh --data /mnt/big/dtnet-data python3 run_exps.py scenarios/first_run.yaml
```

Runs then go to `/mnt/big/dtnet-data/network_data/`. Inside the container this
folder is `/data`, so the paths dtnet prints start with `/data/network_data/`.

!!! note "Two things to know about the data folder"
    The container runs as root, so run folders belong to root and deleting one
    needs `sudo`. With Docker installed as a snap, the data folder must be under
    `/home`, `/mnt` or `/media`. A folder anywhere else is mounted empty,
    without an error.

If a step fails, see [Troubleshooting](../run/troubleshooting.md).
