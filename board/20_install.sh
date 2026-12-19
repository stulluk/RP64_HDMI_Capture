#!/bin/bash
# Runs ON THE BOARD: install the udev rules, the stream services and their settings.
# The files come from board/files of the repository (tools/deploy.sh sends them).
# Existing /etc/rp64-hdmi-capture/msN.env files are kept. Safe to run again.
#
# Usage on the board: 20_install.sh <directory-with-the-files>
set -euo pipefail

SRC="$1"
LIB=/usr/local/lib/rp64-hdmi-capture
CONF=/etc/rp64-hdmi-capture

getent passwd hdmicap > /dev/null \
  || useradd -r -M -d /nonexistent -s /usr/sbin/nologin -G video,audio hdmicap

install -d -m 755 "$LIB" "$CONF"
install -m 755 "$SRC/hdmi_audio_httpd.py" "$LIB/hdmi_audio_httpd.py"
install -m 755 "$SRC/hdmi_control_httpd.py" "$LIB/hdmi_control_httpd.py"
install -m 644 "$SRC/README" "$LIB/README"
for f in "$SRC"/ms*.env; do
  [ -f "$CONF/$(basename "$f")" ] || install -m 644 "$f" "$CONF/"
done
install -m 644 "$SRC/hdmi-video@.service" "$SRC/hdmi-audio@.service" \
  "$SRC/hdmi-control.service" /etc/systemd/system/
install -m 644 "$SRC/98-hdmi-capture.rules" /etc/udev/rules.d/98-hdmi-capture.rules

systemctl daemon-reload
udevadm control --reload
# Apply the rules to sticks that are already plugged in.
udevadm trigger --action=add --subsystem-match=sound
udevadm trigger --action=add --subsystem-match=video4linux
udevadm settle
sleep 3
# A changed unit or server file only takes effect after a restart of running streams.
for u in $(systemctl list-units --plain --no-legend 'hdmi-video@*' 'hdmi-audio@*' | awk '{print $1}'); do
  systemctl restart "$u"
done
# The control page (mode buttons) runs all the time.
systemctl enable -q hdmi-control.service
systemctl restart hdmi-control.service
sleep 4

for l in /dev/hdmi-ms*; do [ -e "$l" ] && echo "$l -> $(readlink "$l")"; done
grep -E "hdmi_ms" /proc/asound/cards | sed 's/^ *//'
systemctl list-units --plain --no-legend 'hdmi-video@*' 'hdmi-audio@*' 'hdmi-control*' | awk '{print $1, $3, $4}'
echo "20_install done"
