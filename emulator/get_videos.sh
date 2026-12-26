#!/usr/bin/env bash
# Fetch the DASH content into webroot/. The Dockerfile copies webroot/ into the
# image (/var/www/html), so run this once before `docker build` on a machine
# that doesn't have the videos yet.
#
#   ./get_videos.sh            VoD (Tears of Steel, 4 s segments) + low-latency
#                              (Big Buck Bunny, 2 s segments), up to 1080p  (~3.3 GB)
#   ./get_videos.sh --with-4k  also fetch the 3840x2160 ladders              (+12.7 GB)
#
# Source: UCC MISL 4K non-copyright DASH dataset, https://cs1dev.ucc.ie/misl/
# (Quinlan & Sreenan, "Multi-profile ultra high definition (UHD) AVC and HEVC
#  4K DASH datasets", MMSys 2018).
#
# The 4K representations are never requested with the default client config
# (godash_configure.json caps maxHeight at 1080 and goDASH clamps every ABR
# choice to it), so they are skipped by default. Manifests are used unmodified.
#
# Re-running is cheap: files already present are skipped.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WEBROOT="${DTNET_WEBROOT:-$HERE/webroot}"
BASE="https://cs1dev.ucc.ie/misl/4K_non_copyright_dataset"
WITH_4K=0
for a in "$@"; do
  case "$a" in
    --with-4k) WITH_4K=1 ;;
    -h|--help) sed -n '2,18p' "$0"; exit 0 ;;
    *) echo "get_videos.sh: unknown option $a" >&2; exit 2 ;;
  esac
done
command -v wget >/dev/null || { echo "get_videos.sh: wget is required" >&2; exit 1; }

EXCLUDE=()
[[ $WITH_4K -eq 1 ]] || EXCLUDE=(-X '*/3840x2160')

# fetch <remote subpath under $BASE> <local dir under $WEBROOT>
fetch() {
  local remote="$1" local_dir="$WEBROOT/$2"
  local depth; depth=$(awk -F/ '{print NF}' <<<"misl/4K_non_copyright_dataset/$remote")
  mkdir -p "$local_dir"
  echo ">> $BASE/$remote/  ->  $local_dir"
  local progress=()
  [[ -t 1 ]] && progress=(--show-progress --progress=bar:force:noscroll)
  ( cd "$local_dir" && wget -q "${progress[@]}" \
      -r -np -nH -nc --cut-dirs="$depth" -l 4 \
      -R 'index.html*' -A '*.m4s,*.mp4,*.mpd' "${EXCLUDE[@]}" \
      "$BASE/$remote/" )
  find "$local_dir" -type d -empty -delete   # wget leaves empty dirs for excluded ladders
}

fetch "4_sec/x264/tearsofsteel/DASH_Files/main" "tos_4sec_main/x264/tearsofsteel/DASH_Files/main"
fetch "2_sec/x264/bbb/DASH_Files/main"          "bbb_2sec_main/x264/bbb/DASH_Files/main"

echo "done. webroot content:"
du -sh "$WEBROOT"/tos_4sec_main "$WEBROOT"/bbb_2sec_main
