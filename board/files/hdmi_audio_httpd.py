#!/usr/bin/env python3
"""Serve the audio of one HDMI capture stick as an endless WAV stream over HTTP.

uStreamer carries video only, so audio is a stream of its own. This server runs one
`arecord` process per stick and copies the samples to every connected client, so several
readers never fight over the device.

Capture on demand: `arecord` runs only while at least one client reads (/audio.wav or
/level) and stops a few seconds after the last one has left. Without a listener the server
only waits for connections and uses no CPU. (Capturing all the time cost 6-7 % of one core
per stick on this board: 50 small reads per second in Python on a Cortex-A53.)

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
  /level      JSON: captures one second and returns its peak level ("is there sound?")
  /state      JSON: clients, capturing or not, seconds captured, server time; the peak level
              of the last second only while somebody is reading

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
IDLE_STOP_SECONDS = 3.0  # arecord is stopped this long after the last client has left
LEVEL_SECONDS = 1.0  # how much audio /level looks at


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
  """Capture on demand, fan the chunks out to all clients and keep simple statistics."""

  def __init__(self, name: str, device: str, source: str) -> None:
    """Remember the stream name, the ALSA device and the kind of stick for /state."""
    self.name = name
    self.device = device
    self.source = source
    # Reader queue -> its connection (None for /level, which never blocks on a slow reader).
    self.clients: dict[asyncio.Queue[bytes | None], asyncio.StreamWriter | None] = {}
    self.started = time.time()
    self.bytes_captured = 0
    self.dropped_clients = 0
    self.capture_starts = 0
    self._task: asyncio.Task[None] | None = None
    self._stop_timer: asyncio.TimerHandle | None = None
    self._peak_now = 0
    self._peak_last_second = 0
    self._peak_mark = time.monotonic()

  @property
  def capturing(self) -> bool:
    """True while arecord runs."""
    return self._task is not None and not self._task.done()

  def add_client(
    self, writer: asyncio.StreamWriter | None = None,
  ) -> "asyncio.Queue[bytes | None]":
    """Register a reader and start the capture when it is the first one."""
    queue: asyncio.Queue[bytes | None] = asyncio.Queue(maxsize=CLIENT_QUEUE_CHUNKS)
    self.clients[queue] = writer
    if self._stop_timer is not None:
      self._stop_timer.cancel()
      self._stop_timer = None
    if not self.capturing:
      self.capture_starts += 1
      self._peak_now = self._peak_last_second = 0
      self._peak_mark = time.monotonic()
      self._task = asyncio.get_running_loop().create_task(self._capture())
    return queue

  def remove_client(self, queue: "asyncio.Queue[bytes | None]") -> None:
    """Forget a reader; after the last one the capture stops IDLE_STOP_SECONDS later."""
    self.clients.pop(queue, None)
    self._schedule_stop_if_idle()

  def _schedule_stop_if_idle(self) -> None:
    """Arm the stop timer when nobody reads any more."""
    if not self.clients and self.capturing and self._stop_timer is None:
      self._stop_timer = asyncio.get_running_loop().call_later(
        IDLE_STOP_SECONDS, self._stop_if_idle,
      )

  def _stop_if_idle(self) -> None:
    """Stop arecord when no reader came back in the meantime."""
    self._stop_timer = None
    if not self.clients and self._task is not None:
      self._task.cancel()

  def _disconnect(self, queue: "asyncio.Queue[bytes | None]") -> None:
    """End the stream of one reader and cut its connection.

    A reader that stopped reading (a paused player) keeps its handler waiting in a write;
    only cutting the connection ends that handler.
    """
    writer = self.clients.pop(queue, None)
    while not queue.empty():
      queue.get_nowait()
    queue.put_nowait(None)
    if writer is not None and writer.transport is not None:
      writer.transport.abort()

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
        self.dropped_clients += 1
        self._disconnect(queue)
      else:
        queue.put_nowait(chunk)
    self._schedule_stop_if_idle()

  async def _capture(self) -> None:
    """Run arecord and publish its output until it is cancelled or arecord ends."""
    rate, channels, skip_bytes = SOURCES[self.source]
    proc = await asyncio.create_subprocess_exec(
      "arecord", "-q", "-D", self.device, "-f", "S16_LE", "-c", str(channels), "-r", str(rate),
      "-t", "raw", "--buffer-time=200000", "--period-time=20000",
      stdout=asyncio.subprocess.PIPE,
    )
    assert proc.stdout is not None
    try:
      if skip_bytes:
        await proc.stdout.readexactly(skip_bytes)
      while True:
        self.publish(await proc.stdout.readexactly(CHUNK_BYTES))
    except asyncio.IncompleteReadError:
      print(f"audio {self.name}: arecord ended by itself", flush=True)
    finally:
      if proc.returncode is None:
        proc.terminate()
      await proc.wait()
      # Readers that are still there (arecord died, e.g. device busy) get an end of stream.
      for queue in list(self.clients):
        self._disconnect(queue)
      self._peak_now = self._peak_last_second = 0

  def state(self) -> dict[str, object]:
    """Return the statistics shown by /state."""
    peak = self._peak_last_second if self.capturing else 0
    return {
      "instance": self.name,
      "alsa_device": self.device,
      "source": self.source,
      "format": f"wav pcm_s16le {RATE} Hz {CHANNELS} channels",
      "capturing": self.capturing,
      "capture_starts": self.capture_starts,
      "clients": len(self.clients),
      "dropped_clients": self.dropped_clients,
      "server_time": time.time(),
      "uptime_s": round(time.time() - self.started, 1),
      "seconds_captured": round(self.bytes_captured / BYTES_PER_SECOND, 1),
      "peak_last_second": peak,
      "peak_dbfs_last_second": dbfs(peak),
    }


def dbfs(peak: int) -> float | None:
  """Turn a 16-bit peak value into dB relative to full scale; None for digital silence."""
  return round(20 * math.log10(peak / 32768), 1) if peak else None


async def measure_level(hub: Hub, queue: "asyncio.Queue[bytes | None]") -> dict[str, object]:
  """Read LEVEL_SECONDS of audio as a normal client and return its peak level."""
  peak = 0
  got = 0
  try:
    while got < LEVEL_SECONDS * BYTES_PER_SECOND:
      chunk = await asyncio.wait_for(queue.get(), timeout=3)
      if chunk is None:
        break
      samples = array("h")
      samples.frombytes(chunk)
      peak = max(peak, max(samples), -min(samples))
      got += len(chunk)
  except asyncio.TimeoutError:
    pass
  return {
    "instance": hub.name,
    "seconds": round(got / BYTES_PER_SECOND, 2),
    "peak": peak,
    "peak_dbfs": dbfs(peak),
    "error": None if got else "no audio data from the capture device",
  }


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
    elif path == "/level":
      queue = hub.add_client()
      body = json.dumps(await measure_level(hub, queue)).encode()
      head = f"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {len(body)}\r\n"
      writer.write((head + common + "\r\n").encode() + (body if method == "GET" else b""))
    elif path in ("/audio.wav", "/audio"):
      writer.write(("HTTP/1.1 200 OK\r\nContent-Type: audio/wav\r\n" + common + "\r\n").encode())
      if method == "GET":
        writer.write(wav_header())
        queue = hub.add_client(writer)
        while True:
          chunk = await queue.get()
          if chunk is None:
            break
          writer.write(chunk)
          await writer.drain()
    else:
      body = (
        f"HDMI capture audio {hub.name}\n/audio.wav  endless WAV, s16le {RATE} Hz stereo\n"
        "/level      JSON, peak level of one second\n"
        "/state      JSON statistics\n"
      ).encode()
      head = f"HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\nContent-Length: {len(body)}\r\n"
      writer.write((head + common + "\r\n").encode() + (body if method == "GET" else b""))
    await writer.drain()
  except (asyncio.TimeoutError, asyncio.IncompleteReadError, ConnectionError, OSError):
    pass
  finally:
    if queue is not None:
      hub.remove_client(queue)
    try:
      writer.close()
      await writer.wait_closed()
    except (ConnectionError, OSError):
      pass


async def main_async(args: argparse.Namespace) -> int:
  """Start the HTTP server; the capture starts with the first reader."""
  hub = Hub(args.name, alsa_device(args.pcm), args.source)
  server = await asyncio.start_server(
    lambda r, w: handle(hub, r, w), host=args.host, port=args.port,
  )
  print(f"audio {args.name}: {hub.device} ({hub.source}) -> "
        f"http://{args.host}:{args.port}/audio.wav", flush=True)
  async with server:
    await server.serve_forever()
  return 0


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
