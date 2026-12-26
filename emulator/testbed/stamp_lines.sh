#!/bin/bash
# Copies standard input to standard output, each line prefixed with the wall-clock
# time it arrived at (seconds.microseconds). No process is started per line.
# Used for the receiving iperf of a bulk-transfer client: iperf 2.0.13 prints
# times relative to the start of a connection only, and the line that announces
# a connection is the one place that says when that start was.
while IFS= read -r line; do
  printf '%s %s\n' "$EPOCHREALTIME" "$line"
done
