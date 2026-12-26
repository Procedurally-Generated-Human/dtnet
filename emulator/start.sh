#!/usr/bin/env bash
set -euo pipefail

# Make sure FRR daemons are in PATH (Ubuntu puts them in /usr/lib/frr)
export PATH="/usr/lib/frr:${PATH}"

# --------------------------------------------------
# Fix FRR "root not in frrvty" issue (container-proof)
# - Ensure group exists
# - Ensure root is in it (for future shells)
# - MOST IMPORTANT: run the user's command under group frrvty NOW
#   so current process actually has the group (no re-login needed)
# --------------------------------------------------
if ! getent group frrvty >/dev/null 2>&1; then
  groupadd -r frrvty || true
fi

# Add root to group (persistent across sessions)
usermod -aG frrvty root || true

# FRR runtime dirs
mkdir -p /var/run/frr /var/log/frr || true
chown -R frr:frr /var/run/frr /var/log/frr || true

# --------------------------------------------------
# Start OVS (Mininet needs it)
# --------------------------------------------------
service openvswitch-switch start || true
ovs-vsctl show || true

# --------------------------------------------------
# Start Apache on 8080 (won't crash if host already uses 80)
# --------------------------------------------------
service apache2 start || true

# --------------------------------------------------
# Execute user's command under group frrvty *in this process*
# so FRR config checks stop complaining about group membership.
# --------------------------------------------------
CMD_STR="$(printf '%q ' "$@")"
exec sg frrvty -c "${CMD_STR}"
