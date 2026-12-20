# RP64 HDMI Capture

The RockPro64 (`rp64`, 192.168.1.36) as a network HDMI capture box for the MacroSilicon
capture sticks of the lab (three MS2109 sticks and one MS2130 stick). Each stick that is plugged in becomes a live MJPEG video
stream and a WAV audio stream on the LAN. Any PC or session reads them over HTTP; nobody
has to own the USB device.

Why: the sticks deliver MJPEG, so nothing is transcoded (µStreamer passes the frames
through). This is a decision, not a stopgap: capturing uncompressed YUV and encoding it on
the board was tried and dropped on 2026-12-20, see "Decision: MJPEG from the stick, no YUV"
below. The box keeps each stick open all the time, which removes the colour bars a stick
shows after it has been idle, and the "device busy" conflicts between readers.

## Use it (from any PC on the LAN)

| Stick | USB id | Source on 2026-12-20 | Video | Audio |
|---|---|---|---|---|
| ms1 | `534d:2101` | no HDMI source (colour bars) | `http://192.168.1.36:8081/stream` | `http://192.168.1.36:8091/audio.wav` |
| ms2 | `534d:2102` | (not plugged in) | `http://192.168.1.36:8082/stream` | `http://192.168.1.36:8092/audio.wav` |
| ms3 | `534d:2103` | V10 satellite receiver | `http://192.168.1.36:8083/stream` | `http://192.168.1.36:8093/audio.wav` |
| ms4 | `345f:2130` | Turbo4K satellite receiver | `http://192.168.1.36:8084/stream` | `http://192.168.1.36:8094/audio.wav` |

The sources are those of the evening of 2026-12-20 (the board and the sticks were moved to
another table that day; before, ms1 had the V10 and ms3 the Turbo4K). ms1 to ms3 are MS2109
sticks; ms4 is an MS2130 stick, added on 2026-12-20, see "ms4, the MS2130 stick" below.

Per stick, video port `808N`, audio port `809N`:

- `/stream` MJPEG (multipart); resolution and frame rate are the mode set for the stick
  (on 2026-12-20: ms1 720p60, ms3 1080p30, ms4 1080p50)
- `/snapshot` one JPEG, the current frame (answers in about 10 ms)
- `/state` JSON (video: online, resolution, fps, clients; audio: clients, capturing or
  not, seconds captured)
- `/audio.wav` endless WAV, PCM s16le, 48000 Hz, stereo, 1.54 Mbit/s
- `/level` (audio port) JSON: captures one second and returns its peak level

Audio is captured on demand: the box reads the sound of a stick only while at least one
client reads `/audio.wav` or `/level`, and stops 3 s after the last one has left. The first
bytes come a few milliseconds after the request.

There is no login: everybody on the LAN can read the streams and switch the modes.

### Control page: watch a stream and switch its mode

`http://192.168.1.36:8080/` lists the sticks; `http://192.168.1.36:8080/ms3` shows the live
picture of ms3, what the stick delivers (resolution, frames per second), the audio level,
a "Sound on" button with a volume slider, and one button per mode:

| Button | Mode |
|---|---|
| 1080p50 | 1920x1080, 50 fps (ms4 only) |
| 1080p30 | 1920x1080, 30 fps |
| 1080p25 | 1920x1080, 25 fps |
| 720p50 | 1280x720, 50 fps |
| 720p60 | 1280x720, 60 fps |

Each stick page shows only the modes that stick really delivers: ms1 to ms3 the four below
1080p50, ms4 all five. A request for another mode is refused.

A click on the picture shows it on the full screen, scaled to the screen with its 16:9
shape kept; one more click or Esc goes back. The sound goes on and no second stream
connection is opened, because it is the same picture of the same page. The link "Open the
stream alone in a new tab" below the picture opens `http://192.168.1.36:808N/stream`, the
bare stream without the page (a second reader of the stream; Chrome does not enlarge it
beyond its own size).

A button writes the mode into `/etc/rp64-hdmi-capture/msN.env` and restarts the video
stream of that stick. Every reader of that stream is cut off for a moment (the picture was
back 0.4 s after the request in the test) and then gets the new resolution. The audio
stream keeps running. The setting stays after a reboot. The same from a shell:

```bash
tools/hdmi_client.sh mode ms3 720p60
```

```bash
tools/hdmi_client.sh mode ms3
```

If motion looks jerky (a news ticker that moves in steps), check the refresh rate of the
monitor before blaming the stream: 50 fps is smooth only on a 50 Hz (or 100 Hz) display.
See "Jerky motion comes from the display, not from the stream" below.

Tell the other users of a stick before you switch it: a script that compares pictures gets
another resolution.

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

Is there sound? Ask for the level; the box captures one second and answers after about
one second (`peak_dbfs` is `null` or below about -60 for silence):

```bash
curl -s http://192.168.1.36:8093/level
```

```bash
tools/hdmi_client.sh level ms3
```

`peak_dbfs_last_second` in `/state` is filled only while somebody is reading the stream;
without a reader it is `null` and `capturing` is `false`. (Until 2026-12-20 the box captured
all the time and `/state` always had the level.)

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
HDMI source -> capture stick -> USB port or hub -> rp64
  udev rule (product id)  -> /dev/hdmi-msN        -> hdmi-video@msN.service (uStreamer)
                          -> /dev/hdmi-msN-audio  -> hdmi-audio@msN.service (arecord + Python)
```

- `board/files/98-hdmi-capture.rules`: the sticks have no serial number; their EEPROM was
  patched to a product id of their own (2101, 2102, 2103); ms4 keeps its stock id
  `345f:2130`. The rule names the capture node
  `/dev/hdmi-msN`, the sound card `hdmi_msN` and the PCM node `/dev/hdmi-msN-audio`, and
  asks systemd to start the two services (`SYSTEMD_WANTS`).
- The services are bound to these device names: they start when a stick is plugged in and
  stop when it is removed. Nothing has to be enabled.
- Video: µStreamer 5.4 (Debian package) with `--encoder=HW`: the MJPEG frames of the stick
  are passed through, not re-encoded.
- Audio: `board/files/hdmi_audio_httpd.py` runs one `arecord` per stick, only while a
  client reads, and copies the samples to every HTTP client. On the control page the
  sound is off until "Sound on" is pressed; "Sound off" closes the connection, so the
  capture stops too. The page plays the stream with Web Audio and keeps about 0.1 s of
  sound buffered (see "Sound delay on the control page"). A client that stops reading
  without closing is cut off after about 2 s. The MS2109 announces "96000 Hz mono"; the data is 48000 Hz
  stereo, interleaved, and the stereo pairs start at the second sample. The server reads
  the stream as announced, drops the first sample and serves it as 48000 Hz stereo.
- Settings per stick: `/etc/rp64-hdmi-capture/msN.env` on the box (ports, resolution,
  frame rate). After a change: `systemctl restart hdmi-video@msN hdmi-audio@msN`.
  Two optional lines describe a stick that is not an MS2109: `AUDIO_SOURCE=stereo48` (audio
  is read as announced, no MS2109 correction) and `MODES=...` (the mode buttons of that
  stick). Without them a stick is treated as an MS2109.
- Both run as the system user `hdmicap` (groups `video`, `audio`).
- Control page: `board/files/hdmi_control_httpd.py` (`hdmi-control.service`, port 8080,
  enabled at boot). It runs as root because it restarts `hdmi-video@msN.service`; it can
  write only `/etc/rp64-hdmi-capture`, knows only the modes above, and takes a mode
  change only as a POST with the header `X-Requested-With: hdmi-control`.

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

Setup of the first run: two sticks on the USB 2.0 side of one USB hub on the board's Type-C
port, both at 25 fps, Gigabit Ethernet, client = amdpc. Raw output: `logs/measure_2026-12-20.log`.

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

### Both sticks at 30 fps, one USB bus each (2026-12-20, later)

ms1 was moved to a USB 2.0 Type-A port of the board (its own bus), ms3 stayed on the hub.
Both set to `FPS=30` in `/etc/rp64-hdmi-capture/msN.env`:

| | ms1 | ms3 |
|---|---|---|
| Video | 1920x1080, 29.99 fps | 1920x1080, 29.95 fps |
| Video bit rate | 53.7 Mbit/s | 67.0 Mbit/s |
| Delay box to client | median 5 ms, max 10 ms | median 6 ms, max 8 ms |
| CPU of the box, one client per stream | video 13 %, audio 9 % | video 18 %, audio 7 % |

No USB bandwidth error, no disconnect. The sources are 50 Hz receivers: at 30 fps the stick
has to repeat or drop source frames, 25 or 50 fps match them.

### Which modes are real (2026-12-20, each stick on its own USB bus)

The sticks list 1920x1080 MJPEG at 10, 20, 25, 30 and 60 fps (no 50), and 1280x720 at up to
60 fps.

| Mode asked | What arrives |
|---|---|
| 1920x1080 @25 | 25 fps |
| 1920x1080 @30 | 30 fps (ms1 30.0, ms3 29.9) |
| 1920x1080 @50 | not offered; the driver turns it into the 60 fps mode |
| 1920x1080 @60 | **30 real frames per second.** The stick sends 60 buffers per second, every second one is an empty frame of 4 bytes. uStreamer drops them, clients get 30 fps |
| 1280x720 @50 | 50 fps (ms1 49.97, ms3 49.64) |
| 1280x720 @60 | 60 fps (ms1 60.01, ms3 59.45) |

So 1080p goes up to 30 fps; a true 50 or 60 fps needs 720p. A plain frame counter on the
device is fooled by the 1080p60 mode (it counts the empty frames too): count frames larger
than a few bytes.

### ms4, the MS2130 stick (2026-12-20)

A fourth stick, USB id `345f:2130`, "MACROSILICON USB3.0 UHD". The `ms-tools` program
detects an MS2130 (the case was not opened). It is the only stick of its kind here, so its
stock USB id is enough for the udev rule; nothing was written to it.

What it offers depends on the USB port:

| | On a USB 3 port (5 Gbit/s) | On a USB 2.0 port (480 Mbit/s) |
|---|---|---|
| Format | uncompressed YUYV only | MJPEG only |
| 1920x1080 | 60, 50, 30, 20, 10 fps | 50, 30, 25, 20, 10 fps |
| 1280x720 | 60, 50, 30, 20, 10 fps | 60, 50, 30, 20, 10 fps |
| Data rate at 1080p | about 2 Gbit/s at 60 fps | 61-74 Mbit/s at 50 fps, 35 at 30 fps |
| Largest mode | 1920x1080 (and 1600x1200); no 4K capture mode | same |

- **Keep ms4 on a USB 2.0 port of the board.** There it delivers MJPEG and the box passes
  the frames through like those of the other sticks. On a USB 3 port it delivers YUYV only:
  1080p60 is about 2 Gbit/s, more than the Gigabit Ethernet of the board, and it would have
  to be encoded on the board. That is not implemented.
- **The udev rule tells the two cases apart** by the USB speed of the stick (`speed` is
  480 on a USB 2.0 port). On a USB 2.0 port the capture node is `/dev/hdmi-ms4` and the
  video stream starts. On any other speed the node is named `/dev/hdmi-ms4-yuv-only`, no
  video stream is started, and the control page says that the stick is on a USB 3 port and
  has to be moved. The audio stream runs in both cases. The USB 2.0 case was tested on the
  board; the USB 3 case was tested only with a placeholder link for the control page.
- **A USB 3 port does not always mean USB 3 speed.** On 2026-12-20 Sertac moved ms4 to the
  USB 3.0 Type-A port of the board: it came up as a high-speed (480 Mbit/s) device there,
  delivered MJPEG and streamed as `/dev/hdmi-ms4`, like on a USB 2.0 port. Why the link
  did not become SuperSpeed was not found (the same stick was SuperSpeed on amdpc). So the
  `yuv-only` case has still not been seen with the real stick on this board.
- **Its frame rates are real.** Checked with a 25 frames per second source: at 1080p50 every
  picture arrives exactly twice, at 1080p30 five new pictures are followed by one repeat,
  at 720p60 the repeats follow a 2-3 pattern. No empty frames. So ms4 gives a true 1080p50,
  which the MS2109 sticks cannot.
- **Audio is announced correctly:** 48000 Hz stereo. `AUDIO_SOURCE=stereo48` in `ms4.env`
  makes the audio server read it as it is.
- **Through the box (ms4 on the board's USB 2.0 port, 1080p50):** 49.99 fps, 74.0 Mbit/s,
  frames 172-201 kB, delay box to client median 5 ms (max 13 ms), audio in real time. All
  five modes switch with the picture back 0.2 s after the request. With ms1 (720p60) and
  ms3 (1080p30) running at the same time: no USB error, each stick is on its own controller.
- **Damaged frames.** In direct captures 7 of 3600 frames at 1080p had no JPEG end marker,
  and the first frame after a mode change can be damaged. In the stream of the box 1 of 500
  frames was damaged. A reader should skip a frame that does not decode.
- **Idle.** Like the other sticks it is put to sleep after 2 s without a reader, and the
  next open then starts with about 2 s of black frames (colour bars on the MS2109). The
  stream service keeps it open, so clients do not see this.
- Unplug and replug (driver unbind and bind) stops and starts its two services; after a
  reboot of the board all three sticks stream again by themselves (control page back 24 s
  after the reboot command).
- CPU of the box with no client: video 3-5 %, audio 7 % of one core per stick.

### Audio on demand (2026-12-20)

Capturing audio all the time cost 6-7 % of one core per stick with nobody listening: the
Python server was woken 50 times per second (20 ms periods from `arecord`) on a Cortex-A53
core that runs slowly at low load. Since then `arecord` runs only while a client reads.

| State | CPU of the audio server, per stick | `arecord` |
|---|---|---|
| No listener | 0.0 % of one core (measured over 20 s) | not running |
| One listener | 5.6-6.3 % of one core | running, plus 0.8 % |

- A client that reads for 12 s and closes: first byte after 5 ms, 48000 Hz stereo with
  sound, capture off again 3 s after the close.
- A client that connects and then stops reading (what a paused player does): cut off by
  the box after a few seconds, capture off.
- `/level` answers after about one second (ms4 -6.6 dBFS, ms3 -9.1 dBFS in the test).
- Control page in Chrome, real clicks: "Sound on" starts the capture (1 client, sound
  plays), "Sound off" and pause on the player both end it (0 clients after 1 s, capture off
  after 5 s). A first version re-armed an idle player with the stream address: Chrome
  downloads such an address at once, even with `preload="none"`, and the capture never
  stopped while the page was open. That is why the idle player now has no address at all.
- Full screen by a click on the picture (2026-12-21, a separate headless Chrome driven
  with real mouse events, ms4 at 1080p50): the click makes the picture frame the full
  screen element and the picture fills the window with black bars where the shape differs;
  a second click leaves full screen and the page is as before. Esc leaves it too (checked
  by hand in desktop Chrome; the browser handles that key itself, not the page, so the
  automated test cannot send it). In a browser tab that is not the front
  tab of its window Chrome refuses full screen ("not granted"); the page then stays as it is.

### Sound delay on the control page (2026-12-20)

Observation: on the control page the sound came about one second after the picture.

Video and audio are two independent HTTP streams. Nothing in the box aligns them and
there is no setting for it; each is simply sent as soon as it is captured. The picture is
drawn by the browser as each frame arrives. The delay was in how the page played the sound:

| Player on the page | Sound starts after "Sound on" | Sound behind the newest data received |
|---|---|---|
| `<audio>` element (until 2026-12-20) | 1.27 s | 1.32 s, constant (1.0-1.2 s of data waiting in the player) |
| Web Audio, 0.1 s target buffer (now) | 0.10 s | 0.11-0.14 s buffered, plus about 0.05 s output delay of the browser |

Measured in Chrome on amdpc with ms4, 20 s each; with Web Audio the buffer stayed between
108 and 140 ms without a jump, and the sound stops the capture on the box as before
(0 clients after 1 s, capture off after 5 s).

How the page plays sound now: it reads `/audio.wav` with `fetch`, turns each piece of
16-bit stereo data into an audio buffer and schedules it 0.1 s ahead of the speaker. If the
buffer ever runs empty or grows beyond 0.35 s (clock drift between the stick and the sound
card, a network stall) it jumps to the newest sound; the page shows the buffer, the output
delay and the number of jumps next to the button.

Not measured:

- The real offset between picture and sound at the viewer. That needs a source event that
  is visible and audible at the same instant (a test clip with a flash and a beep). Only
  the delay of the sound path in the browser was measured, and that fell from 1.3 s to
  about 0.2 s.
- The offset between picture and sound inside the capture stick.
- Runs longer than 20 s (how often a jump happens through clock drift), and other browsers.

Other players (mpv, ffplay, a plain `<audio>` element) buffer on their own: with them the
sound delay depends on their settings, not on the box.

### Jerky motion comes from the display, not from the stream (2026-12-20)

Observation: a 50 Hz source (Turbo4K set to 1080p50, a news channel with a scrolling
ticker) looked less fluid in the browser and in mpv than on a TV, also with ms4 at 1080p50.
The ticker moved in small jerks.

Measured on the ms4 stream at 1080p50 (6 s read from the box, capture time of each frame
from the `X-Timestamp` header of uStreamer, ticker position found by shifting the ticker
strip of each frame against the next one):

| | |
|---|---|
| Frames | 300 in 5.98 s = 49.98 fps |
| Repeated frames | 0 of 299 frame pairs |
| Ticker movement | exactly 3 pixels per frame in 299 of 299 pairs |
| Time between frames at capture | median 20.0 ms |
| Time between frames at the client | median 20.5 ms, standard deviation 1.7 ms |

So the receiver sends 50 different frames per second, the stick captures all of them and
the box passes all of them on at an even pace. MJPEG is not the cause.

The cause was the monitor: both monitors of the PC ran at 74.91 Hz. 75 refreshes cannot
show 50 frames evenly: the frames stay on screen for one refresh (13 ms) and two refreshes
(27 ms) in turn, and the ticker moves "3 pixels, wait, 3 pixels, wait". Confirmed by Sertac
with two identical monitors, one at 74.97 Hz and one at 50 Hz: the same Chrome window
with the ms4 page is jerky on the 74.97 Hz monitor and fluid after dragging it to the 50 Hz
monitor.

Decision (Sertac, 2026-12-20): the monitor used for viewing the streams is set to 50 Hz.
That gave the best result. Nothing is changed on the box or on the control page for this,
and player-side tricks (frame blending in mpv, variable refresh rate, 1080p25 on a 75 Hz
display) are not pursued.

What follows:

- For fluid motion from a 50 Hz source, view the stream on a display that runs at 50 Hz
  (or 100 Hz), and use a mode with 50 frames per second: 1080p50 on ms4, 720p50 on the
  MS2109 sticks.
- The MS2109 sticks at 1080p add a jerk of their own: 30 fps from a 50 Hz source drops
  frames unevenly, and 25 fps is even but shows only every second motion step. That part
  does not depend on the display.
- A browser shows an MJPEG `<img>` as the frames arrive, not in step with the display,
  and a player gets no time stamps from an MJPEG stream. Neither can hide a mismatch
  between frame rate and refresh rate.

### Decision: MJPEG from the stick, no YUV (Sertac, 2026-12-20)

The YUV path is dropped completely. The box takes MJPEG from the sticks and passes it on.

- **MJPEG from the sticks is good enough.** The sticks compress at about JPEG quality 75
  in 4:2:2; in the experiment below the board's own encoders were not visibly or
  measurably ahead at a comparable frame size.
- **No hardware encoder is needed.** The RK3399 JPEG encoder works (64 fps at 1080p), but
  nothing in this box uses it, and uStreamer cannot drive it anyway.
- **The RockPro64 does the job with very little load.** Passing one 1080p stream on costs
  3-5 % of one core and about 20 MB of memory per stick; audio costs nothing until somebody
  listens. With three sticks streaming the six-core board is almost idle (load average
  0.1-0.7, 46 C in the tests), next to its standby role.
- A stick therefore belongs on a port where it delivers MJPEG. For ms4 that is a USB 2.0
  link; the `hdmi-ms4-yuv-only` name and the note on the control page stay as a warning,
  not as a feature to build on.

The experiment that led to this is kept below as a record.

### Encoding YUV on the board instead of taking MJPEG from the stick (experiment, 2026-12-20)

Question: if a stick delivers uncompressed YUV (ms4 on a real USB 3 link), what does it cost
to compress it on the RK3399, and is the result better than the stick's own MJPEG?

Test clip: 40 frames of real uncompressed 1920x1080 YUYV from ms3 (its YUYV mode gives only
5 fps, so the clip was stored in RAM and fed to the encoders at full speed). Quality is
measured against that clip (PSNR over all planes, SSIM). The board ran its normal streams
meanwhile.

| Encoder on the board | Speed at 1080p | CPU | Memory | Frame size | PSNR / SSIM |
|---|---|---|---|---|---|
| Hardware JPEG (`rockchip,rk3399-vpu-enc`), quality 50 | 64 fps | 53 % of one core | 36 MB | 92 kB | 43.1 dB / 0.979 |
| Hardware JPEG, quality 80 | 64 fps | 53 % of one core | 36 MB | 162 kB | 46.4 dB / 0.988 |
| Hardware JPEG, quality 90 | 64 fps | 54 % of one core | 36 MB | 253 kB | 48.8 dB / 0.992 |
| Hardware JPEG, quality 95 | 64 fps | 54 % of one core | 36 MB | 405 kB | 50.6 dB / 0.994 |
| Software JPEG (ffmpeg), 4:2:2, about quality 86, one A72 core | 15.6 fps | 99 % of one core | 184 MB | 146 kB | 47.8 dB / 0.989 |
| Software JPEG (ffmpeg), same, all six cores | 42 fps | 448 % | 293 MB | 146 kB | 47.8 dB / 0.989 |
| Software JPEG (uStreamer CPU encoder, libjpeg-turbo), quality 80 | 55 ms CPU per frame: about 18 fps per core | | 20 MB | 172 kB | not measured |
| Software H.264 (x264 ultrafast, crf 18), all cores | 24 fps | 331 % | 189 MB | 95 kB | 46.7 dB / 0.985 |
| Software H.264 (x264 ultrafast, crf 23), all cores | 24.5 fps | 339 % | 187 MB | 48 kB | 44.2 dB / 0.979 |
| Software H.264 (x264 veryfast, crf 23), all cores | 9.6 fps | 329 % | 197 MB | 34 kB | 43.5 dB / 0.982 |

For comparison, the MJPEG of the stick itself (ms3, same programme, seconds before and
after the clip): 4:2:2, quantisation table of about JPEG quality 75, 193 kB and 263 kB per
frame in the two takes. The stick delivers it at no CPU cost; the box only passes it on
(3-5 % of one core).

What this says:

- **The hardware JPEG encoder is the only one that keeps up.** 64 fps at 1080p with half a
  core, and most of that half core is copying the 4 MB raw frames, not encoding. Software
  JPEG needs all six cores for 42 fps; software H.264 does not reach 30 fps at 1080p.
- **Quality is not the argument.** At quality 80 the hardware encoder is already as close
  to the uncompressed picture as the software encoders, with frames of 162 kB. Its output
  is 4:2:0 (half the vertical colour resolution of the stick's 4:2:2).
- **Bandwidth:** hardware JPEG at quality 80 is about 39 Mbit/s at 30 fps and 78 Mbit/s at
  60 fps. H.264 would be 3-4 times smaller for the same quality but costs 3.3 cores, adds
  latency, and a browser cannot show it in a plain `<img>` like MJPEG.
- **The price of the YUV path is the USB side.** 1080p60 YUYV is 2 Gbit/s over USB 3, it
  needs a SuperSpeed link (ms4 came up at 480 Mbit/s on this board), and one such stick
  fills the bus. An MJPEG stick needs 35-75 Mbit/s, so three fit on the board at once.
- **So:** for these sticks MJPEG from the stick is the better way: no CPU, no extra
  memory, any USB port. Encoding on the board would pay off only for what the stick cannot
  do in MJPEG (1080p60 from ms4, or a chosen quality and bit rate), and that was judged not
  worth it: see the decision above.

What it would take, and what went wrong on the way:

- uStreamer 5.4 cannot use the RK3399 encoder: `--encoder=M2M-IMAGE --m2m-device=<vpu-enc>`
  fails with "Compression failed" and falls back to the CPU encoder. A small program of
  our own (or GStreamer) would have to drive the encoder.
- The encoder works on 16-line blocks: a 1080-line picture is handled as 1088 lines.
- With `v4l2-ctl` the size of the JPEG output buffer has to be given
  (`--set-fmt-video=...,pixelformat=JPEG,sizeimage=4177920`). Without it the buffer keeps
  the size of the 96x32 default, the encoder writes past it, the kernel logs
  `rk_iommu ... Page fault` and the encoder hangs until the driver is rebound
  (`hantro-vpu`, device `ff650000.video-codec`).
- The comparison of the same picture between the stick's MJPEG and the encoders is not
  exact: the stick cannot send YUV and MJPEG at the same time. A static region (news
  banner) was tried, but its background is animated, so its numbers are not used.
- Not measured: the real pipeline with a full-rate YUV stick (USB capture of 2 Gbit/s plus
  encoding), and picture quality of the stick's MJPEG against uncompressed truth.

Not measured for ms4: picture quality against the MS2109 at the same source (it compresses
more: 35 Mbit/s at 1080p30, the MS2109 54-67), a 4K source at its input, and the delay
inside the stick.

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
- Power: the relay `tasmota-10` powers the board since 2026-12-20 (`tasmota-12` before the
  move to another table). The board stays on; it is switched off only together with the PC
  or the lab, and then with a clean `poweroff` first. The 12 V adapter discharges slowly:
  the board's power LED went out almost one minute after the relay had switched off. After
  a clean shutdown, off times of 6 s and 25 s did not start the board again; keep the relay
  off for 120 s before switching it on. The sources have their own relays.
- The USB id of ms4 can be changed if a second MS2130 stick ever turns up: its firmware
  sits in a 64 KiB SPI flash that `ms-tools` reads and writes, and both USB device
  descriptors are plain data in it. This was only read, never written.

## Repository layout

| Path | Content |
|---|---|
| `board/10_packages.sh` | packages for the board |
| `board/20_install.sh` | installs rules, units and settings on the board |
| `board/files/` | udev rules, systemd units, audio server, control page server, default settings |
| `tools/deploy.sh` | PC: send `board/files/` to the board and install |
| `tools/hdmi_client.sh` | PC: snapshot, record, state, mode, urls |
| `tools/measure_streams.py` | PC: frame rate, bit rate, delay of the streams |
| `tools/board_cpu.sh` | board: CPU use per stream service |
| `rp64_hdmi_capture-lab-setup.json` | lab wiring: board, hub, sticks, sources, relays |
| `logs/` | measurement output |

## Contributing

Personal project. Bash scripts pass `shellcheck`; Python 3 with type hints and docstrings,
2-space indent. Board packages are installed with script files piped over ssh. Commit
messages carry a `Purpose:` line.
