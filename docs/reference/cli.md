---
description: "Every option of run.sh and run_exps.py, the environment variables they read, and their exit codes."
---

# Command line

This page lists every option of the two commands you use to run dtnet.
`run.sh` starts the container, and `run_exps.py` runs the experiments inside
it. Run both from `dtnet/emulator`:

```bash
./run.sh [run.sh options] python3 run_exps.py [scenario files] [run_exps.py options]
```

Options of `run.sh` come before `python3`. Everything from `python3` on runs
inside the container.

## Examples

```bash
# Check a scenario file and print the plan of its first run. Nothing is started.
./run.sh python3 run_exps.py scenarios/two_faults.yaml --check
# A batch: 200 runs with seeds 1000 to 1199.
./run.sh python3 run_exps.py scenarios/default.yaml --seed 1000 --runs 200
# Keep the run folders under /mnt/big instead of inside the checkout.
./run.sh --data /mnt/big python3 run_exps.py scenarios/first_run.yaml
# No file: the built-in default scenario, with one packet loss fault, 3 runs.
./run.sh python3 run_exps.py --fault loss --seed 500 --runs 3
# Repeat a finished run from the file it wrote.
./run.sh --data /mnt/big python3 run_exps.py /data/network_data/2026-12-13-04-11-53/setup/scenario_resolved.yaml
# A shell in the container.
./run.sh
```

## run.sh

| Option | Meaning | Default |
|---|---|---|
| `--image TAG` | Docker image to start. Downloaded first if it is not on the machine. | `$DTNET_IMAGE`, else `ghcr.io/procedurally-generated-human/dtnet:v5` |
| `--data DIR` | Folder on the host where runs are stored. Created if missing. With the snap package of Docker it must be under `/home`, `/mnt` or `/media`. | `$DTNET_DATA_DIR`, else `emulator/testbed/` |
| `--webroot DIR` | Serve the video content from `DIR` instead of the videos built into the image. `DIR` needs the folders `tos_4sec_main` and `bbb_2sec_main`. | the image's videos |
| `--name NAME` | Name of the container. Not a way to run two at once: both would build their networks in the same kernel. | `dtnet` |
| `-h`, `--help` | Print the options and exit. | |
| `--` | End of the launcher options. | |

The container runs with `--privileged` and `--network host` and is removed
when the command ends. Without a command, `run.sh` opens a shell in it.

### Mounts

| On the host | In the container |
|---|---|
| `emulator/` | `/opt/scripts/`, read and write |
| `emulator/testbed/` | `/opt/scripts/testbed/`, the working directory |
| the `--data` folder | `/data/` |
| the `--webroot` folder | `/var/www/html/`, read only |

Paths in a command and in the output are paths in the container. A scenario
file must be under `emulator/` or in the data folder. Runs go to
`network_data/` in the data folder: `/data/network_data/` in the container
with `--data`, `/opt/scripts/testbed/network_data/` without.

## run_exps.py

| Argument | Meaning |
|---|---|
| `FILE ...` | Scenario files. They run one after the other. Without a file, the built-in default scenario runs 500 times. |
| `--config FILE` | The same as a file given by position. May be repeated. |
| `--seed SEED` | Seed of the first run of every file. Run `i` uses `SEED + i - 1`. Overrides `seed:` in the files. |
| `--runs RUNS` | Runs per scenario file, at least 1. Overrides `runs:` in the files. |
| `--fault KIND` | Replace the faults of every file with one fault of this kind: `link`, `router`, `loss`, `delay`, `flap`, `congestion`, `random` (a random kind per run) or `none`. |
| `--no-fault` | The same as `--fault none`. |
| `--check` | Validate the files and print the plan of the first run of each, without starting the network. For a file with `seed: clock` the plan uses the example seed 12345. |
| `--stop-on-error` | Stop the batch at the first failed run. Without it, a failed run is recorded and the batch continues. |
| `-h`, `--help` | Print the options and exit. |

All files are validated before anything runs. If one is rejected, nothing runs.

## Exit codes

| Code of `run_exps.py` | Meaning |
|---|---|
| 0 | Every run finished. With `--check`: every file is valid. |
| 1 | At least one run failed. |
| 2 | A scenario file was rejected, or an option was invalid. Nothing ran. |
| 130 | The batch was interrupted with Ctrl-C or a termination signal. |

`run.sh` ends with 1 when `docker` is missing or the image cannot be downloaded and with 2 for an
unknown launcher option. Otherwise it passes on the exit code of the command
in the container.

## Environment variables

| Variable | Read by | Meaning |
|---|---|---|
| `DTNET_IMAGE` | `run.sh`, on the host | Image to start when `--image` is not given. |
| `DTNET_DATA_DIR` | `run.sh`, on the host | Data folder when `--data` is not given. |
| `DTNET_SEED` | `run_exps.py`, in the container | Seed when `--seed` is not given. `run.sh` does not pass it on, so setting it on the host has no effect: use `--seed`. |

`run.sh` sets these in the container:

| Variable | Value | Purpose |
|---|---|---|
| `DTNET_IMAGE` | The image in use. | Recorded under `manifest.environment` in `scenario_resolved.yaml`, the resolved scenario each run writes to its folder. |
| `DTNET_GIT_COMMIT` | Short commit id of the checkout, with `-dirty` if it has uncommitted changes. | Recorded in the same place. |
| `DTNET_DATA_DIR` | `/data`, when a data folder is given. | Where the programs in the container write. |
| `PYTHONHASHSEED` | `0` | Keeps the iteration order of Python sets and dictionaries of strings the same from run to run. |
| `PYTHONUNBUFFERED` | `1` | Keeps the printed output complete if the container is killed. |
