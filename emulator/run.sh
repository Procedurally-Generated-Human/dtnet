#!/usr/bin/env bash
# dtnet launcher: starts the emulator container with the right flags and mounts.
#
#   ./run.sh                      interactive shell in the container (cwd = testbed)
#   ./run.sh python run_exps.py   run the experiment loop
#   ./run.sh --data /mnt/big ...  keep network_data/ and snapshots under /mnt/big
#
# Options (must come before the command):
#   --image TAG   docker image to use            (default: $DTNET_IMAGE, else the published image)
#   --data DIR    data directory on the host     (default: $DTNET_DATA_DIR, else testbed/)
#   --webroot DIR serve DASH content from DIR instead of the videos built into the image
#   --name NAME   container name                 (default: dtnet)
#   -h, --help    this text
#
# Note: with the snap-packaged Docker, bind mounts must live under /home, /mnt or
# /media (a --data path under /tmp silently mounts an empty directory).
#
# The container needs --privileged and --network host: IPMininet creates network
# namespaces, veth pairs, Open vSwitch bridges and tc qdiscs on the host kernel.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# The image dtnet is published as. A missing image is pulled on first use.
PUBLISHED_IMAGE="ghcr.io/procedurally-generated-human/dtnet:v5"
# The same image under the name it had on machines that built it before it
# was published; used when present so those machines need no download.
PREPUBLISH_IMAGE="dtnet-ipm-all:v5"
IMAGE="${DTNET_IMAGE:-}"
DATA="${DTNET_DATA_DIR:-}"
WEBROOT=""
NAME="dtnet"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --image) IMAGE="$2"; shift 2 ;;
    --data)  DATA="$2";  shift 2 ;;
    --webroot) WEBROOT="$2"; shift 2 ;;
    --name)  NAME="$2";  shift 2 ;;
    -h|--help) sed -n '2,19p' "$0"; exit 0 ;;
    --) shift; break ;;
    -*) echo "run.sh: unknown option $1 (options go before the command)" >&2; exit 2 ;;
    *) break ;;
  esac
done

# ---- sanity checks -----------------------------------------------------------
command -v docker >/dev/null || { echo "run.sh: docker not found" >&2; exit 1; }
have_image() { docker image inspect "$1" >/dev/null 2>&1; }
if [[ -z "$IMAGE" ]]; then
  IMAGE="$PUBLISHED_IMAGE"
  if ! have_image "$IMAGE" && have_image "$PREPUBLISH_IMAGE"; then IMAGE="$PREPUBLISH_IMAGE"; fi
fi
if ! have_image "$IMAGE"; then
  echo "run.sh: image '$IMAGE' is not on this machine; downloading it (about 5.6 GB, only once)." >&2
  if ! docker pull "$IMAGE" >&2; then
    echo "run.sh: could not download '$IMAGE'." >&2
    echo "        check the network and that Docker can reach the registry, or give another image with --image" >&2
    exit 1
  fi
fi

# ---- mounts ------------------------------------------------------------------
MOUNTS=(-v "$HERE:/opt/scripts:rw")
# Fixed hash seed: keeps the iteration order of sets and dicts of strings the
# same from run to run. (It was meant to keep the .1/.2 ends of each link in
# place too, but IPMininet orders those by a set of objects; that is fixed in
# testbed/ip_topohub.py.)
ENVS=(-e PYTHONHASHSEED=0)
# Recorded in each run's scenario_resolved.yaml (manifest.environment).
GIT_COMMIT="$(git -C "$HERE" rev-parse --short HEAD 2>/dev/null || echo unknown)"
[[ -n "$(git -C "$HERE" status --porcelain 2>/dev/null)" ]] && GIT_COMMIT="$GIT_COMMIT-dirty"
ENVS+=(-e "DTNET_IMAGE=$IMAGE" -e "DTNET_GIT_COMMIT=$GIT_COMMIT")
ENVS+=(-e PYTHONUNBUFFERED=1)   # keep the run log complete if the container is killed

if [[ -n "$WEBROOT" ]]; then
  # override the videos baked into the image
  for d in tos_4sec_main bbb_2sec_main; do
    [[ -d "$WEBROOT/$d" ]] || echo "run.sh: warning: $WEBROOT/$d missing, DASH clients will have nothing to stream" >&2
  done
  MOUNTS+=(-v "$(cd "$WEBROOT" && pwd):/var/www/html:ro")
fi

if [[ -n "$DATA" ]]; then
  # explicit data dir: mount it and tell the scripts where it is
  mkdir -p "$DATA"
  DATA="$(cd "$DATA" && pwd)"
  MOUNTS+=(-v "$DATA:/data:rw")
  ENVS+=(-e DTNET_DATA_DIR=/data)
elif [[ -L "$HERE/testbed/network_data" ]]; then
  # testbed/network_data is a symlink (local convenience): mount its target's
  # parent at the same absolute path so the link resolves inside the container
  TARGET="$(readlink -f "$HERE/testbed/network_data")"
  MOUNTS+=(-v "$(dirname "$TARGET"):$(dirname "$TARGET"):rw")
fi
# else: data lands in testbed/network_data inside the mounted repo

# ---- go ----------------------------------------------------------------------
TTY=()
[[ -t 0 && -t 1 ]] && TTY=(-it)

if [[ $# -eq 0 ]]; then set -- /bin/bash; fi

# --init: PID 1 reaps the processes the emulated hosts leave behind. Without it
# they stay as zombies, about 800 per run, until the container cannot fork.
exec docker run --rm --init "${TTY[@]}" --privileged --network host \
  --name "$NAME" \
  -w /opt/scripts/testbed \
  "${MOUNTS[@]}" "${ENVS[@]}" \
  "$IMAGE" "$@"
