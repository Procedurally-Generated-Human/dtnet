---
description: "Error messages and symptoms, their causes and fixes: the launcher, the data folder, rejected scenario files and failed runs."
---

# Troubleshooting

When something goes wrong, look for the message or symptom you see below.
Each entry says what causes it and how to fix it.

## The container does not start

### `run.sh: could not download 'ghcr.io/procedurally-generated-human/dtnet:v5'.`

The image was not on this machine, and `run.sh` could not download it. Check
that the machine is online and that `docker pull` works for your user. If you
have the image under another name, pass `--image NAME` or set `DTNET_IMAGE`.

### `run.sh: unknown option --runs (options go before the command)`

An option of `run_exps.py` came before `python3`. Options of `run.sh`
(`--image`, `--data`, `--webroot`, `--name`) go before `python3`, and options
of `run_exps.py` after it:
`./run.sh --data DIR python3 run_exps.py FILE --runs 5`.

### Docker reports that the container name `/dtnet` is already in use

Another run is still going (`docker ps` shows its container). Wait for it,
or stop it with Ctrl-C in its terminal. Only
one batch can run on a machine.

## Data folder problems

### The folder printed at the end of a run does not exist

The run prints the path as the container sees it. `/data/network_data/` is
`network_data/` in the folder you gave with `--data`, and
`/opt/scripts/testbed/network_data/` is `emulator/testbed/network_data/`.

### The data folder is empty after a run

Docker installed with snap can only reach folders under `/home`, `/mnt` and
`/media`. Any other `--data` folder, such as one under `/tmp`, silently stays
empty. Use a folder under one of the three.

### `Permission denied` when deleting a run folder or reading a file in it

The container runs as root, so the files it writes belong to root, and some
can only be read by root. Use `sudo`, or take ownership of the folders with
`sudo chown -R "$(id -u):$(id -g)" testbed/network_data`.

## A scenario file is rejected

### `[Errno 2] No such file or directory`

The container only sees `emulator/` and the `--data` folder, and paths start
from `emulator/testbed/`. A file in `emulator/testbed/scenarios/` is
`scenarios/my.yaml`, and a file in the data folder is `/data/my.yaml`.

### `run_exps: 1 scenario file(s) rejected, nothing was run.`

The file has mistakes, and nothing was started. Above this line is one entry
per mistake, giving the key, its value, what is wrong and what is allowed
([example](../scenario/overview.md#validation-errors)). Fix them and check the
file again with `--check`.

An entry ending in `is not a host this scenario pins` means the file names a host
that it places at random, so its name is not known in advance. Place it by
hand to name it ([Hosts](../scenario/hosts.md#fixed-random-or-placed-by-hand)).

## A run fails

When a run fails, its row in `network_data/batch_summary.csv` says `failed`,
and its run folder holds `error.txt` with the stage it failed in and why:

```text
stage: fault planning
faults[0]: no link available for a congestion fault (25 router links, 0 occupied by overlapping faults, each end needs a host that is not a server with an uplink faster than the link)

Traceback (most recent call last):
...
```

The stage tells you where it went wrong, from `host plan` and `network start`
through `convergence` and `fault planning` to `convert logs`. A run that
fails before its folder is created has only the row in the summary. The batch
then moves on to the next run, unless you gave `--stop-on-error`.

To try a failed run again, run the original file with the seed from its row
in the summary, for example `--seed 4243 --runs 1`. Do not use its
`scenario_resolved.yaml`: a run that failed early wrote no faults into it.

### `client(s) cannot be reached from their server` (stage `convergence`)

Some clients still could not reach their server 60 s after the network was
built. The message lists up to ten of them. Run the same seed again: if it
fails again, the problem is in the setup, otherwise it was that one attempt.

### `cannot be congested from its hosts` or `no link available for a congestion fault`

No link in this network can be congested. Only a few links can, and
[Faults](../scenario/faults.md#congestion) says which.

### A run folder has no `error.txt` and its `scenario_resolved.yaml` says `status: running`

The container was killed before the run could record how it ended. Treat the
folder as incomplete.
