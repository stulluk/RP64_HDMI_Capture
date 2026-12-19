#!/bin/bash
# Runs ON THE BOARD: CPU time used by each stream service over a period (default 20 s),
# in percent of one core (systemd CPU accounting of the service's control group).
#
# Usage from the PC: ssh rp64 bash -s -- 20 < tools/board_cpu.sh
set -euo pipefail
SECS="${1:-20}"
UNITS="$(systemctl list-units --plain --no-legend 'hdmi-video@*' 'hdmi-audio@*' | awk '{print $1}')"
declare -A BEFORE
for u in $UNITS; do BEFORE[$u]="$(systemctl show -p CPUUsageNSec --value "$u")"; done
sleep "$SECS"
for u in $UNITS; do
  AFTER="$(systemctl show -p CPUUsageNSec --value "$u")"
  awk -v u="$u" -v a="$AFTER" -v b="${BEFORE[$u]}" -v s="$SECS" \
    'BEGIN { printf "%-24s %5.1f %% of one core\n", u, (a - b) / (s * 1e9) * 100 }'
done
echo "load: $(cut -d' ' -f1-3 /proc/loadavg), temperature: $(($(cat /sys/class/thermal/thermal_zone0/temp) / 1000)) C"
