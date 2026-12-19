#!/bin/bash
# Runs ON THE BOARD (rp64, DietPi / Debian 13): packages for the HDMI capture service.
#   ustreamer  MJPEG pass-through HTTP streamer (PiKVM)
#   v4l-utils  v4l2-ctl, to inspect the capture devices
#   alsa-utils arecord, to read the audio of the dongles
# ffmpeg is already there (khadas standby base packages).
#
# Usage from the PC: ssh rp64 bash -s < board/10_packages.sh
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq --no-install-recommends ustreamer v4l-utils alsa-utils \
  > /tmp/hdmi_capture_apt.log 2>&1 || { tail -20 /tmp/hdmi_capture_apt.log; exit 1; }
dpkg-query -W -f='${Package} ${Version}\n' ustreamer v4l-utils alsa-utils ffmpeg
