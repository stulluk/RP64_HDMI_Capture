#!/usr/bin/env python3
"""Control page of the HDMI capture box: watch a stream and switch its video mode.

uStreamer cannot change resolution or frame rate while it runs. This small server offers
one page per capture stick with the live picture and a button for each allowed mode. A
button writes the mode into the stick's settings file and restarts its video service; the
stream is interrupted for one or two seconds, the audio stream is not touched.

Pages and API (port 8080 by default):
  /                      list of the sticks
  /msN                   page of one stick: live picture, state, mode buttons; a click on
                         the picture shows it on the full screen, a link opens the bare
                         stream in a new tab
  GET  /api/state?stick=msN   JSON: configured mode, uStreamer state, audio level
  POST /api/mode         JSON {"stick": "msN", "mode": "720p60"}; needs the header
                         "X-Requested-With: hdmi-control" (a web page of another site
                         cannot send it, so it cannot switch modes behind your back)

Only the modes in MODES can be set, and per stick only those its settings file lists in
"MODES=" (a stick without that line gets DEFAULT_MODES, the real modes of the MS2109).
Only the Python standard library is used.
"""

import argparse
import json
import os
import re
import subprocess
import tempfile
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

CONF_DIR = "/etc/rp64-hdmi-capture"
STICKS = ("ms1", "ms2", "ms3", "ms4")
# Every mode the page can set.
MODES = {
  "1080p50": ("1920x1080", 50),
  "1080p30": ("1920x1080", 30),
  "1080p25": ("1920x1080", 25),
  "720p50": ("1280x720", 50),
  "720p60": ("1280x720", 60),
}
# The modes of the MS2109 that deliver what they promise (see the README: its 1080p60 mode
# sends 30 real frames per second, and it has no 1080p50). The MS2130 stick lists its own
# modes in its settings file.
DEFAULT_MODES = ("1080p30", "1080p25", "720p50", "720p60")

PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>HDMI capture __STICK__</title>
<style>
  :root { color-scheme: light; }
  body { margin: 0; font: 15px/1.45 system-ui, sans-serif; background: #f6f7f9; color: #1c2430; }
  main { max-width: 1100px; margin: 0 auto; padding: 16px; }
  h1 { font-size: 20px; margin: 0 0 4px; }
  nav a { margin-right: 12px; color: #1d5fbf; text-decoration: none; }
  nav a.here { font-weight: 600; color: #1c2430; }
  .video { background: #000; border-radius: 8px; overflow: hidden; margin: 12px 0; aspect-ratio: 16 / 9; }
  .video img { width: 100%; height: 100%; object-fit: contain; display: block; cursor: zoom-in; }
  .video:fullscreen { border-radius: 0; margin: 0; aspect-ratio: auto; width: 100vw; height: 100vh; }
  .video:fullscreen img { cursor: zoom-out; }
  .note a { color: #1d5fbf; }
  .row { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin: 10px 0; }
  button { font: inherit; padding: 9px 16px; border: 1px solid #b9c2cf; border-radius: 8px;
           background: #fff; cursor: pointer; }
  button:hover { border-color: #1d5fbf; }
  button.active { background: #1d5fbf; border-color: #1d5fbf; color: #fff; }
  button:disabled { opacity: .5; cursor: wait; }
  table { border-collapse: collapse; margin: 6px 0; }
  td { padding: 2px 14px 2px 0; }
  td.k { color: #5b6675; }
  .bad { color: #b3261e; font-weight: 600; }
  .note { color: #5b6675; font-size: 13px; }
  audio { height: 34px; }
</style>
</head>
<body>
<main>
  <nav id="nav"></nav>
  <h1>HDMI capture __STICK__</h1>
  <div class="video" id="frame"><img id="video" alt="live picture of __STICK__"
    title="click: full screen"></div>
  <div class="note">Click the picture for full screen (Esc or one more click leaves it).
    <a id="bare" target="_blank" rel="noopener">Open the stream alone in a new tab</a></div>
  <div class="row" id="buttons"></div>
  <table>
    <tr><td class="k">Mode set</td><td id="mode">...</td></tr>
    <tr><td class="k">Stick delivers</td><td id="delivers">...</td></tr>
    <tr><td class="k">Audio level, last second</td><td id="audio">...</td></tr>
    <tr><td class="k">Stream clients</td><td id="clients">...</td></tr>
  </table>
  <div class="row"><button id="listen">Sound on</button>
    <input id="volume" type="range" min="0" max="100" value="100" aria-label="volume">
    <span class="note" id="soundnote">sound of this stick; the box captures audio only while somebody listens</span></div>
  <p class="note">A mode button restarts the video stream of this stick: every reader of
  the stream is cut off for one or two seconds and then gets the new resolution. The
  setting stays after a reboot. __LIMITS__</p>
</main>
<script>
const STICK = "__STICK__";
const N = STICK.slice(-1);
const HOST = location.hostname;
const VIDEO = "http://" + HOST + ":808" + N;
const AUDIO = "http://" + HOST + ":809" + N;
const MODES = __MODES__;
const STICKS = __STICKS__;
const img = document.getElementById("video");
let busy = false;

document.getElementById("nav").innerHTML = STICKS.map(
  s => '<a href="/' + s + '"' + (s === STICK ? ' class="here"' : '') + '>' + s + '</a>').join("");
// Sound. The box captures audio only while somebody listens, so this page holds no audio
// connection while the sound is off. The stream is played with Web Audio, not with an
// <audio> element: that element collects more than a second of data before it plays (1.3 s
// behind the picture, measured), and it downloads its address even while it is idle.
// Here the WAV stream is read with fetch and every piece is scheduled a short time ahead.
const listen = document.getElementById("listen");
const volume = document.getElementById("volume");
const soundNote = document.getElementById("soundnote");
const SOUND_NOTE = soundNote.textContent;
const AUDIO_TARGET = 0.10;  // seconds of sound kept ahead of the speaker
const AUDIO_MAX = 0.35;     // more than this ahead (clock drift, a stall): jump to the newest sound
const snd = {ctx: null, gain: null, abort: null, next: 0, resyncs: 0};
window.hdmiSound = snd;     // for measurements from the browser console

function soundOff() {
  if (snd.abort) snd.abort.abort();
  if (snd.ctx) snd.ctx.close();
  snd.ctx = snd.gain = snd.abort = null;
  listen.textContent = "Sound on";
  listen.classList.remove("active");
  soundNote.textContent = SOUND_NOTE;
}

async function soundOn() {
  const ctx = new AudioContext({sampleRate: 48000, latencyHint: "interactive"});
  const gain = ctx.createGain();
  gain.gain.value = volume.value / 100;
  gain.connect(ctx.destination);
  const abort = new AbortController();
  Object.assign(snd, {ctx: ctx, gain: gain, abort: abort, next: 0, resyncs: -1});
  listen.textContent = "Sound off";
  listen.classList.add("active");
  try {
    const reply = await fetch(AUDIO + "/audio.wav?t=" + Date.now(), {signal: abort.signal, cache: "no-store"});
    const reader = reply.body.getReader();
    let rest = new Uint8Array(0);
    let header = 44;  // WAV header of the stream
    while (snd.ctx === ctx) {
      const {done, value} = await reader.read();
      if (done) break;
      let bytes = value;
      if (rest.length) {
        bytes = new Uint8Array(rest.length + value.length);
        bytes.set(rest);
        bytes.set(value, rest.length);
      }
      if (header) {
        const skip = Math.min(header, bytes.length);
        bytes = bytes.subarray(skip);
        header -= skip;
      }
      const frames = bytes.length >> 2;  // 16-bit stereo: 4 bytes per sample pair
      rest = bytes.slice(frames * 4);
      if (!frames) continue;
      const view = new DataView(bytes.buffer, bytes.byteOffset, frames * 4);
      const buffer = ctx.createBuffer(2, frames, 48000);
      const left = buffer.getChannelData(0);
      const right = buffer.getChannelData(1);
      for (let i = 0; i < frames; i++) {
        left[i] = view.getInt16(i * 4, true) / 32768;
        right[i] = view.getInt16(i * 4 + 2, true) / 32768;
      }
      const now = ctx.currentTime;
      if (snd.next < now + 0.01 || snd.next > now + AUDIO_MAX) {
        snd.next = now + AUDIO_TARGET;
        snd.resyncs++;
      }
      const node = ctx.createBufferSource();
      node.buffer = buffer;
      node.connect(gain);
      node.start(snd.next);
      snd.next += frames / 48000;
    }
  } catch (e) { /* switched off, or the box closed the stream */ }
  if (snd.ctx === ctx) soundOff();
}
listen.addEventListener("click", () => (snd.ctx ? soundOff() : soundOn()));
volume.addEventListener("input", () => { if (snd.gain) snd.gain.gain.value = volume.value / 100; });
setInterval(() => {
  if (!snd.ctx) return;
  const ahead = Math.max(0, snd.next - snd.ctx.currentTime);
  const out = (snd.ctx.outputLatency || 0) + (snd.ctx.baseLatency || 0);
  soundNote.textContent = "sound on: " + Math.round(ahead * 1000) + " ms buffered, " +
    Math.round(out * 1000) + " ms output, " + snd.resyncs + " jumps";
}, 500);

function loadVideo() { img.src = VIDEO + "/stream?t=" + Date.now(); }

// Full screen: the picture of this page is enlarged, so the sound goes on and no second
// stream connection is opened. The link is for a tab that shows nothing but the stream.
const frame = document.getElementById("frame");
document.getElementById("bare").href = VIDEO + "/stream";
img.addEventListener("click", () => {
  if (document.fullscreenElement) document.exitFullscreen();
  else frame.requestFullscreen().catch(() => {});
});
img.addEventListener("error", () => setTimeout(loadVideo, 1500));

const buttons = document.getElementById("buttons");
for (const mode of MODES) {
  const b = document.createElement("button");
  b.textContent = mode;
  b.dataset.mode = mode;
  b.addEventListener("click", () => setMode(mode));
  buttons.appendChild(b);
}

async function setMode(mode) {
  if (busy) return;
  busy = true;
  for (const b of buttons.children) b.disabled = true;
  document.getElementById("mode").textContent = "switching to " + mode + " ...";
  try {
    const reply = await fetch("/api/mode", {
      method: "POST",
      headers: {"Content-Type": "application/json", "X-Requested-With": "hdmi-control"},
      body: JSON.stringify({stick: STICK, mode: mode}),
    });
    const data = await reply.json();
    if (!reply.ok) alert(data.error || "mode change failed");
  } catch (e) {
    alert("mode change failed: " + e);
  }
  setTimeout(() => { loadVideo(); busy = false; for (const b of buttons.children) b.disabled = false; }, 2500);
}

async function refresh() {
  try {
    const data = await (await fetch("/api/state?stick=" + STICK)).json();
    for (const b of buttons.children) b.classList.toggle("active", b.dataset.mode === data.mode);
    if (!busy) document.getElementById("mode").textContent =
      (data.mode || "other") + " (" + data.resolution + " at " + data.fps + " fps)";
    const d = document.getElementById("delivers");
    if (data.yuv_only) { d.textContent = "stick is on a USB 3 port: it delivers uncompressed video only, no stream. Move it to a USB 2.0 port"; d.className = "bad"; }
    else if (!data.plugged) { d.textContent = "stick not plugged in"; d.className = "bad"; }
    else if (!data.video || !data.video.online) { d.textContent = "no picture from the stick"; d.className = "bad"; }
    else { d.textContent = data.video.width + "x" + data.video.height + ", " + data.video.captured_fps + " fps"; d.className = ""; }
    document.getElementById("clients").textContent = data.video ? data.video.clients : "-";
    const a = data.audio;
    document.getElementById("audio").textContent =
      !a ? "-" : (!a.capturing ? "not captured (nobody is listening; press Sound on)"
        : (a.peak_dbfs_last_second === null ? "silence" : a.peak_dbfs_last_second + " dBFS"));
  } catch (e) { /* the box may be restarting a service */ }
}
loadVideo();
refresh();
setInterval(refresh, 1000);
</script>
</body>
</html>
"""

INDEX = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>HDMI capture box</title>
<style>body { font: 16px/1.6 system-ui, sans-serif; margin: 32px; color: #1c2430; }
a { color: #1d5fbf; } li { margin: 4px 0; } .off { color: #8a94a3; }</style></head>
<body><h1>HDMI capture box</h1><ul>__ITEMS__</ul>
<p>Streams per stick msN: video port 808N (/stream, /snapshot, /state), audio port 809N
(/audio.wav, /state).</p></body></html>
"""


def read_settings(stick: str) -> dict[str, str]:
  """Return the KEY=value pairs of a stick's settings file."""
  settings: dict[str, str] = {}
  with open(os.path.join(CONF_DIR, f"{stick}.env"), encoding="utf-8") as handle:
    for line in handle:
      match = re.fullmatch(r"([A-Z_]+)=(.*)", line.strip())
      if match:
        settings[match.group(1)] = match.group(2)
  return settings


def stick_modes(settings: dict[str, str]) -> list[str]:
  """Return the mode names a stick may use: its MODES= line, else the MS2109 defaults."""
  listed = [name.strip() for name in settings.get("MODES", "").split(",")]
  modes = [name for name in listed if name in MODES]
  return modes or list(DEFAULT_MODES)


def limits_text(modes: list[str]) -> str:
  """Describe the highest frame rate per resolution among a stick's modes."""
  best: dict[str, int] = {}
  for name in modes:
    height = name.split("p", 1)[0] + "p"
    best[height] = max(best.get(height, 0), MODES[name][1])
  return "On this stick " + ", ".join(f"{h} goes up to {f} fps" for h, f in best.items()) + "."


def write_mode(stick: str, resolution: str, fps: int) -> None:
  """Replace RESOLUTION and FPS in the settings file, keeping every other line."""
  path = os.path.join(CONF_DIR, f"{stick}.env")
  with open(path, encoding="utf-8") as handle:
    lines = handle.read().splitlines()
  out = []
  for line in lines:
    if line.startswith("RESOLUTION="):
      line = f"RESOLUTION={resolution}"
    elif line.startswith("FPS="):
      line = f"FPS={fps}"
    out.append(line)
  fd, tmp = tempfile.mkstemp(dir=CONF_DIR, prefix=f".{stick}.")
  with os.fdopen(fd, "w", encoding="utf-8") as handle:
    handle.write("\n".join(out) + "\n")
  os.chmod(tmp, 0o644)
  os.replace(tmp, path)


def fetch_json(url: str) -> dict | None:
  """GET a local JSON document; None when the service does not answer."""
  try:
    with urllib.request.urlopen(url, timeout=1.5) as reply:
      return json.load(reply)
  except (OSError, ValueError):
    return None


def stick_state(stick: str) -> dict[str, object]:
  """Collect the configured mode and the live state of one stick."""
  settings = read_settings(stick)
  resolution = settings.get("RESOLUTION", "?")
  fps = int(settings.get("FPS", "0") or 0)
  mode = next((name for name, value in MODES.items() if value == (resolution, fps)), None)
  state: dict[str, object] = {
    "stick": stick,
    "plugged": os.path.exists(f"/dev/hdmi-{stick}"),
    "yuv_only": os.path.exists(f"/dev/hdmi-{stick}-yuv-only"),
    "mode": mode,
    "modes": stick_modes(settings),
    "resolution": resolution,
    "fps": fps,
    "video": None,
    "audio": None,
  }
  video = fetch_json(f"http://127.0.0.1:{settings.get('VIDEO_PORT', '0')}/state")
  if video and video.get("ok"):
    source = video["result"]["source"]
    state["video"] = {
      "online": source["online"],
      "width": source["resolution"]["width"],
      "height": source["resolution"]["height"],
      "captured_fps": source["captured_fps"],
      "clients": video["result"]["stream"]["clients"],
    }
  audio = fetch_json(f"http://127.0.0.1:{settings.get('AUDIO_PORT', '0')}/state")
  if audio:
    state["audio"] = {
      "capturing": audio.get("capturing"),
      "peak_dbfs_last_second": audio.get("peak_dbfs_last_second"),
      "clients": audio.get("clients"),
    }
  return state


def index_item(stick: str) -> str:
  """Return the list entry of one stick for the index page."""
  if os.path.exists(f"/dev/hdmi-{stick}"):
    return f'<li><a href="/{stick}">{stick}</a></li>'
  if os.path.exists(f"/dev/hdmi-{stick}-yuv-only"):
    return (f'<li><a href="/{stick}">{stick}</a> (on a USB 3 port: no video stream, '
            "move it to a USB 2.0 port)</li>")
  return f'<li class="off">{stick} (not plugged in)</li>'


class Handler(BaseHTTPRequestHandler):
  """HTTP handler of the control page."""

  server_version = "hdmi-control/1"

  def log_message(self, fmt: str, *args: object) -> None:
    """Log only mode changes (done in do_POST), not every state poll."""

  def _send(self, code: int, body: bytes, content_type: str) -> None:
    """Send one complete response."""
    self.send_response(code)
    self.send_header("Content-Type", content_type)
    self.send_header("Content-Length", str(len(body)))
    self.send_header("Cache-Control", "no-store")
    self.end_headers()
    self.wfile.write(body)

  def _json(self, code: int, data: object) -> None:
    """Send a JSON response."""
    self._send(code, json.dumps(data).encode(), "application/json")

  def do_GET(self) -> None:  # noqa: N802 (name given by http.server)
    """Serve the index, a stick page or the state API."""
    url = urlparse(self.path)
    name = url.path.strip("/")
    if url.path == "/":
      items = "".join(index_item(s) for s in STICKS)
      self._send(200, INDEX.replace("__ITEMS__", items).encode(), "text/html; charset=utf-8")
    elif name in STICKS:
      modes = stick_modes(read_settings(name))
      page = (
        PAGE.replace("__STICK__", name)
        .replace("__MODES__", json.dumps(modes))
        .replace("__LIMITS__", limits_text(modes))
        .replace("__STICKS__", json.dumps(list(STICKS)))
      )
      self._send(200, page.encode(), "text/html; charset=utf-8")
    elif url.path == "/api/state":
      stick = parse_qs(url.query).get("stick", [""])[0]
      if stick not in STICKS:
        self._json(400, {"error": "unknown stick"})
      else:
        self._json(200, stick_state(stick))
    else:
      self._json(404, {"error": "not found"})

  def do_POST(self) -> None:  # noqa: N802 (name given by http.server)
    """Change the mode of one stick."""
    if urlparse(self.path).path != "/api/mode":
      self._json(404, {"error": "not found"})
      return
    if self.headers.get("X-Requested-With") != "hdmi-control":
      self._json(403, {"error": "header X-Requested-With: hdmi-control is required"})
      return
    try:
      length = int(self.headers.get("Content-Length", "0"))
      data = json.loads(self.rfile.read(min(length, 4096)) or b"{}")
      stick, mode = data.get("stick"), data.get("mode")
    except (ValueError, AttributeError):
      self._json(400, {"error": "body must be JSON with stick and mode"})
      return
    if stick not in STICKS:
      self._json(400, {"error": f"stick must be one of {list(STICKS)}"})
      return
    allowed = stick_modes(read_settings(stick))
    if mode not in allowed:
      self._json(400, {"error": f"mode of {stick} must be one of {allowed}"})
      return
    resolution, fps = MODES[mode]
    write_mode(stick, resolution, fps)
    result = subprocess.run(
      ["systemctl", "try-restart", f"hdmi-video@{stick}.service"],
      capture_output=True, text=True, timeout=20, check=False,
    )
    print(f"mode of {stick} set to {mode} by {self.client_address[0]}, "
          f"restart exit {result.returncode}", flush=True)
    if result.returncode != 0:
      self._json(500, {"error": "settings written, but the restart failed: " + result.stderr.strip()})
      return
    self._json(200, {"stick": stick, "mode": mode, "resolution": resolution, "fps": fps})


def main() -> None:
  """Parse the arguments and serve forever."""
  parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
  parser.add_argument("--host", default="0.0.0.0")
  parser.add_argument("--port", type=int, default=8080)
  args = parser.parse_args()
  server = ThreadingHTTPServer((args.host, args.port), Handler)
  print(f"hdmi control page on http://{args.host}:{args.port}/", flush=True)
  server.serve_forever()


if __name__ == "__main__":
  main()
