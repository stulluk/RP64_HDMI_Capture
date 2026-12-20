#!/usr/bin/env python3
"""Serve the audio of one HDMI capture stick as an endless WAV stream over HTTP.

uStreamer carries video only, so audio is a stream of its own. This server keeps the
capture device open all the time (one `arecord` process) and copies the samples to every
connected client, so several readers never fight over the device.

The MS2109 announces "96000 Hz, mono, S16_LE". That is wrong: the data is 48000 Hz stereo
with left and right samples interleaved. The stream is read as announced and labelled as
what it really is. The stereo pairs do not start at the first sample but at the second
one (measured on ms1 and ms3: the pairing shifted by one sample correlates better), so the
first sample is dropped. Linux has the same fix for the stock product id 534d:2109; these
sticks carry the product ids 2101-2103, so the kernel does not apply it.

The MS2130 stick (ms4) announces what it sends, 48000 Hz stereo, and is read as it is. The
kind of stick comes from --source, or from AUDIO_SOURCE in the stick's settings file
(SOURCES below; default "ms2109").

Endpoints:
  /audio.wav  endless WAV (PCM s16le, 48000 Hz, stereo), about 1.5 Mbit/s
  /state      JSON: clients, seconds captured, peak level of the last second, server time

Only the Python standard library is used.
"""

import argparse
import asyncio
import json
import math
import os
import re
import struct
import sys
import time
from array import array

RATE = 48000
CHANNELS = 2
BYTES_PER_SECOND = RATE * CHANNELS * 2
CHUNK_BYTES = 7680  # 40 ms of audio
# How each kind of stick is read: (rate asked from ALSA, channels asked, bytes dropped at the
# start). The MS2109 drops one 16-bit sample to align its stereo pairs (see above).
SOURCES = {
  "ms2109": (96000, 1, 2),
  "stereo48": (48000, 2, 0),
}
CLIENT_QUEUE_CHUNKS = 50  # a client that falls 2 s behind is dropped


def wav_header() -> bytes:
  """Return a WAV header for a stream of unknown length."""
  fmt = struct.pack("<IHHIIHH", 16, 1, CHANNELS, RATE, BYTES_PER_SECOND, CHANNELS * 2, 16)
  return b"RIFF" + struct.pack("<I", 0xFFFFFFFF) + b"WAVEfmt " + fmt + b"data" + struct.pack(
    "<I", 0xFFFFFFFF,
  )


def alsa_device(pcm_path: str) -> str:
  """Turn a PCM node (or a symlink to one) into an ALSA name like hw:3,0."""
  node = os.path.basename(os.path.realpath(pcm_path))
  match = re.fullmatch(r"pcmC(\d+)D(\d+)c", node)
  if not match:
    raise ValueError(f"{pcm_path} is not a PCM capture node ({node})")
  return f"hw:{match.group(1)},{match.group(2)}"


class Hub:
  """Fan the captured chunks out to all connected clients and keep simple statistics."""

  def __init__(self, name: str, device: str, source: str) -> None:
    """Remember the stream name, the ALSA device and the kind of stick for /state."""
    self.name = name
    self.device = device
    self.source = source
    self.clients: set[asyncio.Queue[bytes | None]] = set()
    self.started = time.time()
    self.bytes_captured = 0
    self.dropped_clients = 0
    self._peak_now = 0
    self._peak_last_second = 0
    self._peak_mark = time.monotonic()

  def publish(self, chunk: bytes) -> None:
    """Give one chunk to every client; a client with a full queue is disconnected."""
    self.bytes_captured += len(chunk)
    samples = array("h")
    samples.frombytes(chunk)
    part = samples[::16]
    self._peak_now = max(self._peak_now, max(part), -min(part))
    now = time.monotonic()
    if now - self._peak_mark >= 1.0:
      self._peak_last_second = self._peak_now
      self._peak_now = 0
      self._peak_mark = now
    for queue in list(self.clients):
      if queue.full():
        self.clients.discard(queue)
        self.dropped_clients += 1
        while not queue.empty():
          queue.get_nowait()
        queue.put_nowait(None)
      else:
        queue.put_nowait(chunk)

  def state(self) -> dict[str, object]:
    """Return the statistics shown by /state."""
    peak = self._peak_last_second
    return {
      "instance": self.name,
      "alsa_device": self.device,
      "source": self.source,
      "format": f"wav pcm_s16le {RATE} Hz {CHANNELS} channels",
      "clients": len(self.clients),
      "dropped_clients": self.dropped_clients,
      "server_time": time.time(),
      "uptime_s": round(time.time() - self.started, 1),
      "seconds_captured": round(self.bytes_captured / BYTES_PER_SECOND, 1),
      "peak_last_second": peak,
      "peak_dbfs_last_second": round(20 * math.log10(peak / 32768), 1) if peak else None,
    }


async def capture(hub: Hub) -> None:
  """Run arecord and publish its output; return when arecord ends."""
  rate, channels, skip_bytes = SOURCES[hub.source]
  proc = await asyncio.create_subprocess_exec(
    "arecord", "-q", "-D", hub.device, "-f", "S16_LE", "-c", str(channels), "-r", str(rate),
    "-t", "raw", "--buffer-time=200000", "--period-time=20000",
    stdout=asyncio.subprocess.PIPE,
  )
  assert proc.stdout is not None
  try:
    if skip_bytes:
      await proc.stdout.readexactly(skip_bytes)
    while True:
      chunk = await proc.stdout.readexactly(CHUNK_BYTES)
      hub.publish(chunk)
  except asyncio.IncompleteReadError:
    pass
  finally:
    if proc.returncode is None:
      proc.terminate()
    await proc.wait()


async def handle(hub: Hub, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
  """Answer one HTTP request."""
  queue: asyncio.Queue[bytes | None] | None = None
  try:
    request = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=5)
    parts = request.split(b"\r\n", 1)[0].decode("latin-1").split()
    method, path = (parts + ["", ""])[:2]
    path = path.split("?", 1)[0]
    common = "Cache-Control: no-store\r\nAccess-Control-Allow-Origin: *\r\nConnection: close\r\n"
    if method not in ("GET", "HEAD"):
      writer.write(b"HTTP/1.1 405 Method Not Allowed\r\nConnection: close\r\n\r\n")
    elif path == "/state":
      body = json.dumps(hub.state()).encode()
      head = f"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {len(body)}\r\n"
      writer.write((head + common + "\r\n").encode() + (body if method == "GET" else b""))
    elif path in ("/audio.wav", "/audio"):
      writer.write(("HTTP/1.1 200 OK\r\nContent-Type: audio/wav\r\n" + common + "\r\n").encode())
      if method == "GET":
        writer.write(wav_header())
        queue = asyncio.Queue(maxsize=CLIENT_QUEUE_CHUNKS)
        hub.clients.add(queue)
        while True:
          chunk = await queue.get()
          if chunk is None:
            break
          writer.write(chunk)
          await writer.drain()
    else:
      body = (
        f"HDMI capture audio {hub.name}\n/audio.wav  endless WAV, s16le {RATE} Hz stereo\n"
        "/state      JSON statistics\n"
      ).encode()
      head = f"HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\nContent-Length: {len(body)}\r\n"
      writer.write((head + common + "\r\n").encode() + (body if method == "GET" else b""))
    await writer.drain()
  except (asyncio.TimeoutError, asyncio.IncompleteReadError, ConnectionError, OSError):
    pass
  finally:
    if queue is not None:
      hub.clients.discard(queue)
    try:
      writer.close()
      await writer.wait_closed()
    except (ConnectionError, OSError):
      pass


async def main_async(args: argparse.Namespace) -> int:
  """Start the HTTP server and the capture; end when the capture ends."""
  hub = Hub(args.name, alsa_device(args.pcm), args.source)
  server = await asyncio.start_server(
    lambda r, w: handle(hub, r, w), host=args.host, port=args.port,
  )
  print(f"audio {args.name}: {hub.device} ({hub.source}) -> "
        f"http://{args.host}:{args.port}/audio.wav", flush=True)
  async with server:
    await capture(hub)
  print(f"audio {args.name}: arecord ended, leaving (systemd restarts the service)", flush=True)
  return 1


def main() -> None:
  """Parse the arguments and run the server."""
  parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
  parser.add_argument("--name", required=True, help="stream name, e.g. ms1")
  parser.add_argument("--pcm", required=True, help="PCM capture node, e.g. /dev/hdmi-ms1-audio")
  parser.add_argument("--host", default="0.0.0.0")
  parser.add_argument("--port", type=int, required=True)
  parser.add_argument(
    "--source", choices=sorted(SOURCES), default=os.environ.get("AUDIO_SOURCE") or "ms2109",
    help="kind of stick (default: AUDIO_SOURCE from the settings file, else ms2109)",
  )
  sys.exit(asyncio.run(main_async(parser.parse_args())))


if __name__ == "__main__":
  main()
