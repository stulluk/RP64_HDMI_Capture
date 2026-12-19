#!/bin/bash
# Client side helper for the RP64 HDMI capture box: grab a picture, record a clip, or read
# the state of a stream from any PC on the LAN. Needs curl; "record" also needs ffmpeg.
#
# Usage:
#   hdmi_client.sh snapshot <ms1|ms2|ms3> <out.jpg>
#   hdmi_client.sh record   <ms1|ms2|ms3> <seconds> <out.mkv>   (MJPEG and PCM, no re-encode)
#   hdmi_client.sh state    <ms1|ms2|ms3>
#   hdmi_client.sh urls     <ms1|ms2|ms3>
# Environment: HDMI_BOX (default 192.168.1.36)
set -euo pipefail

CMD="${1:-}"
NAME="${2:-}"
BOX="${HDMI_BOX:-192.168.1.36}"
case "$NAME" in
  ms1 | ms2 | ms3) N="${NAME#ms}" ;;
  *) sed -n '2,11p' "$0" | sed 's/^# \{0,1\}//'; exit 2 ;;
esac
VIDEO="http://$BOX:808$N"
AUDIO="http://$BOX:809$N"

case "$CMD" in
  snapshot)
    curl -fsS --max-time 10 -o "$3" "$VIDEO/snapshot"
    ;;
  record)
    # Video and audio are two live streams. They are read at the same time by two
    # processes and joined afterwards: one ffmpeg process reading both falls behind on
    # the audio stream and gets disconnected by the box.
    SECS="$3"
    OUT="$4"
    TMP="$(mktemp -d)"
    trap 'rm -rf "$TMP"' EXIT
    ffmpeg -hide_banner -loglevel error -y -use_wallclock_as_timestamps 1 \
      -probesize 1000000 -analyzeduration 0 -f mpjpeg -t "$SECS" -i "$VIDEO/stream" \
      -c copy "$TMP/video.mkv" &
    # curl ends with code 28 when the time is up: that is the normal end here.
    curl -s --max-time "$SECS" -o "$TMP/audio.wav" "$AUDIO/audio.wav" || [ $? = 28 ]
    wait
    ffmpeg -hide_banner -loglevel error -y -i "$TMP/video.mkv" -i "$TMP/audio.wav" \
      -map 0:v -map 1:a -c copy -shortest "$OUT"
    ;;
  state)
    curl -fsS --max-time 5 "$VIDEO/state"
    echo
    curl -fsS --max-time 5 "$AUDIO/state"
    echo
    ;;
  urls)
    echo "video stream : $VIDEO/stream"
    echo "snapshot     : $VIDEO/snapshot"
    echo "video state  : $VIDEO/state"
    echo "audio stream : $AUDIO/audio.wav"
    echo "audio state  : $AUDIO/state"
    ;;
  *)
    sed -n '2,11p' "$0" | sed 's/^# \{0,1\}//'
    exit 2
    ;;
esac
