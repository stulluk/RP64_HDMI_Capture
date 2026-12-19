# RP64 HDMI Capture

The RockPro64 (`rp64`, 192.168.1.36) as a network HDMI capture box for the MacroSilicon
MS2109 capture sticks of the lab. Each stick that is plugged in becomes a live MJPEG video
stream and a WAV audio stream on the LAN. Any PC or session reads them over HTTP; nobody
has to own the USB device.

Why: the sticks deliver MJPEG, so nothing is transcoded (µStreamer passes the frames
through). The box keeps each stick open all the time, which removes the colour bars a stick
shows after it has been idle, and the "device busy" conflicts between readers.

## Use it (from any PC on the LAN)

| Stick | USB id | Source on 2026-12-20 | Video | Audio |
|---|---|---|---|---|
| ms1 | `534d:2101` | V10 satellite receiver | `http://192.168.1.36:8081/stream` | `http://192.168.1.36:8091/audio.wav` |
| ms2 | `534d:2102` | (not plugged in) | `http://192.168.1.36:8082/stream` | `http://192.168.1.36:8092/audio.wav` |
| ms3 | `534d:2103` | Turbo4K satellite receiver | `http://192.168.1.36:8083/stream` | `http://192.168.1.36:8093/audio.wav` |

Per stick, video port `808N`, audio port `809N`:

- `/stream` MJPEG (multipart), 1920x1080, 25 fps
- `/snapshot` one JPEG, the current frame (answers in about 10 ms)
- `/state` JSON (video: online, resolution, fps, clients; audio: clients, level of the last
  second, seconds captured)
- `/audio.wav` endless WAV, PCM s16le, 48000 Hz, stereo, 1.54 Mbit/s

There is no login: everybody on the LAN can read the streams.

With the helper `tools/hdmi_client.sh` (needs `curl`, and `ffmpeg` for `record`):

```bash
tools/hdmi_client.sh snapshot ms3 picture.jpg
```

```bash
tools/hdmi_client.sh record ms3 10 clip.mkv
```

```bash
tools/hdmi_client.sh state ms1
```

```bash
tools/hdmi_client.sh urls ms1
```

Without the helper:

```bash
curl -s -o picture.jpg http://192.168.1.36:8083/snapshot
```

```bash
mpv http://192.168.1.36:8083/stream
```

```bash
ffplay -f mpjpeg http://192.168.1.36:8083/stream
```

```bash
ffmpeg -f mpjpeg -i http://192.168.1.36:8083/stream -frames:v 1 picture.jpg
```

```bash
curl -s --max-time 5 -o sound.wav http://192.168.1.36:8093/audio.wav
```

Is there sound? Read `peak_dbfs_last_second` in `http://192.168.1.36:8093/state`
(no download needed; `null` or below about -60 means silence).

Notes for scripts that used the sticks on amdpc before (`/dev/hdmi-msN`):

- A picture grabbed from the box is live at once. The waits for colour bars
  (5 to 8 s, grabbing 120 frames and using the last one) are not needed.
- To record video and audio together, read both streams at the same time with two
  processes and join the files afterwards (this is what `hdmi_client.sh record` does). One
  `ffmpeg` process with both URLs as inputs falls behind on the audio stream; the box
  disconnects an audio client that is 2 s behind.
- The device names on the box are the same as on amdpc: `/dev/hdmi-msN`,
  `/dev/hdmi-msN-audio`, ALSA `hw:CARD=hdmi_msN,DEV=0`. They are held by the stream
  services, so read the HTTP streams instead of the devices.

## How it works

```
HDMI source -> MS2109 stick -> USB hub -> rp64
  udev rule (product id)  -> /dev/hdmi-msN        -> hdmi-video@msN.service (uStreamer)
                          -> /dev/hdmi-msN-audio  -> hdmi-audio@msN.service (arecord + Python)
```

- `board/files/98-hdmi-capture.rules`: the sticks have no serial number; their EEPROM was
  patched to a product id of their own (2101, 2102, 2103). The rule names the capture node
  `/dev/hdmi-msN`, the sound card `hdmi_msN` and the PCM node `/dev/hdmi-msN-audio`, and
  asks systemd to start the two services (`SYSTEMD_WANTS`).
- The services are bound to these device names: they start when a stick is plugged in and
  stop when it is removed. Nothing has to be enabled.
- Video: µStreamer 5.4 (Debian package) with `--encoder=HW`: the MJPEG frames of the stick
  are passed through, not re-encoded.
- Audio: `board/files/hdmi_audio_httpd.py` runs one `arecord` per stick and copies the
  samples to every HTTP client. The MS2109 announces "96000 Hz mono"; the data is 48000 Hz
  stereo, interleaved, and the stereo pairs start at the second sample. The server reads
  the stream as announced, drops the first sample and serves it as 48000 Hz stereo.
- Settings per stick: `/etc/rp64-hdmi-capture/msN.env` on the box (ports, resolution,
  frame rate). After a change: `systemctl restart hdmi-video@msN hdmi-audio@msN`.
- Both run as the system user `hdmicap` (groups `video`, `audio`).

## Installation

On the PC, with `ssh rp64` working (DietPi / Debian 13 on the board):

```bash
ssh rp64 bash -s < board/10_packages.sh
```

```bash
tools/deploy.sh
```

`10_packages.sh` installs `ustreamer`, `v4l-utils` and `alsa-utils` on the board
(`ffmpeg` and `python3` are there already). `deploy.sh` copies `board/files/` to the board
and runs `board/20_install.sh` there: user, rules, units, settings; existing settings files
are kept. Run `tools/deploy.sh` again after any change in `board/files/`.

Plug the sticks in; nothing else is needed. Check:

```bash
ssh rp64 'ls -l /dev/hdmi-ms*; systemctl list-units "hdmi-*"'
```

```bash
python3 tools/measure_streams.py --seconds 20 ms1 ms3
```

```bash
ssh rp64 bash -s -- 20 < tools/board_cpu.sh
```

## Measured on 2026-12-20

Setup: two sticks on the USB 2.0 side of one USB hub on the board's Type-C port, Gigabit
Ethernet, client = amdpc. Raw output: `logs/measure_2026-12-20.log`.

| | ms1 | ms3 |
|---|---|---|
| Video | 1920x1080, 25.0 fps | 1920x1080, 24.8 fps |
| Video bit rate | 37-48 Mbit/s | 54-63 Mbit/s |
| Frame size | 183-240 kB | 271-317 kB |
| First frame after connect | 8-23 ms | 12-27 ms |
| Delay box to client (frame received by the box until it is at the client) | median 4 ms, max 9 ms | median 6 ms, max 8 ms |
| Audio | 192.0 kB/s = 1.54 Mbit/s, real time | same |
| CPU of the box, one client per stream | video 8 %, audio 9 % of one core | video 14 %, audio 9 % |
| CPU of the box, no client | video 3 %, audio 6 % | video 3 %, audio 6 % |

- **Two 1080p streams at 30 fps do not fit on one USB 2.0 bus.** At 30 fps a stick asks for
  its largest USB reservation (3 x 1024 bytes per microframe); the second stick then fails
  with `Not enough bandwidth for altsetting 3`. At 25 fps and below each stick asks for less
  and both run together without errors. The sources are 50 Hz receivers, so 25 fps is the
  natural rate. For 30 or 60 fps on both, put one stick on another USB port of the board
  (the two USB 2.0 ports and the USB 3.0 port are separate buses and were free).
- **Colour bars.** A stick that has been closed for more than 2 s is put to sleep by USB
  autosuspend. The next open then shows colour bars for about 1 s (frames 1-21 of a 25 fps
  capture were bars, frame 31 was the picture). Reproduced with 45 s closed; after 5 s
  closed there were no bars, only one stale first frame. The stream services keep the
  sticks open, so a client never sees this.
- **Hotplug and reboot.** Unbinding and binding a stick stops and starts its two services;
  the other stick keeps streaming. After a reboot all four services are up by themselves
  (SSH back after 24 s).
- ms1 dropped off the USB bus three times in the first 14 minutes after it was plugged in
  (seen in the kernel log), then not again during this work. Cause not found; a loose plug
  is possible.

Not measured:

- The delay inside the stick (HDMI in to USB frame). The 4-6 ms above is only the box and
  the network.
- Which of the two audio channels is left and which is right (no test signal).
- Why ms3 runs at 24.8 fps instead of 25.

## Things to know

- The board is also the cold standby of khadas (repository `ROCKPRO64`). The capture
  services run in both roles and do not touch the standby tools. They are installed on the
  eMMC system only.
- ALSA card numbers change between boots (ms3 was card 2, then card 1). Use the names.
- USB bus numbers change between boots too.
- `tasmota-12` powers the board; the sources have their own relays (see the lab file).

## Repository layout

| Path | Content |
|---|---|
| `board/10_packages.sh` | packages for the board |
| `board/20_install.sh` | installs rules, units and settings on the board |
| `board/files/` | udev rules, systemd units, audio server, default settings |
| `tools/deploy.sh` | PC: send `board/files/` to the board and install |
| `tools/hdmi_client.sh` | PC: snapshot, record, state, urls |
| `tools/measure_streams.py` | PC: frame rate, bit rate, delay of the streams |
| `tools/board_cpu.sh` | board: CPU use per stream service |
| `rp64_hdmi_capture-lab-setup.json` | lab wiring: board, hub, sticks, sources, relays |
| `logs/` | measurement output |

## Contributing

Personal project. Bash scripts pass `shellcheck`; Python 3 with type hints and docstrings,
2-space indent. Board packages are installed with script files piped over ssh. Commit
messages carry a `Purpose:` line.
