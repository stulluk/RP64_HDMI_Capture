#!/usr/bin/env python3
"""Measure the MJPEG and audio streams of the capture box from a client PC.

For every video stream: frames per second, bit rate, frame sizes, and the delay between
the time the box received a frame (the X-Timestamp header of uStreamer) and the time the
frame arrived here. For every audio stream: byte rate and time to the first audio bytes.

The delay needs the clock difference between this PC and the box; the audio server of the
box reports its clock in /state, so the difference is known to about a millisecond.

Usage: measure_streams.py [--host 192.168.1.36] [--seconds 20] ms1 ms3
"""

import argparse
import json
import socket
import statistics
import threading
import time
import urllib.request

VIDEO_BASE = 8080
AUDIO_BASE = 8090


def clock_offset(host: str, name: str) -> tuple[float, float]:
  """Return (board clock minus PC clock, round trip) in seconds.

  The audio server of the box reports its clock in /state; the best of 15 HTTP round
  trips (about 1 ms on the LAN) is used.
  """
  port = AUDIO_BASE + int(name[-1])
  best: tuple[float, float] | None = None
  for _ in range(15):
    t0 = time.time()
    with urllib.request.urlopen(f"http://{host}:{port}/state", timeout=5) as reply:
      server_time = json.load(reply)["server_time"]
    t1 = time.time()
    rtt = t1 - t0
    if best is None or rtt < best[1]:
      best = (server_time - (t0 + t1) / 2, rtt)
  assert best is not None
  return best


def http_get(host: str, port: int, path: str) -> socket.socket:
  """Open a TCP connection and send a GET request; return the socket."""
  sock = socket.create_connection((host, port), timeout=10)
  sock.sendall(f"GET {path} HTTP/1.0\r\nHost: {host}\r\n\r\n".encode())
  return sock


def measure_video(host: str, name: str, seconds: float, offset: float, out: dict) -> None:
  """Read the MJPEG stream of one stick and collect frame statistics."""
  port = VIDEO_BASE + int(name[-1])
  sock = http_get(host, port, "/stream")
  buf = b""
  sizes: list[int] = []
  delays: list[float] = []
  total = 0
  start = time.time()
  first_frame_after = None
  need = 0
  stamp = 0.0
  while time.time() - start < seconds:
    data = sock.recv(262144)
    if not data:
      break
    total += len(data)
    buf += data
    while True:
      if need == 0:
        end = buf.find(b"\r\n\r\n")
        if end < 0:
          break
        head = buf[:end].decode("latin-1")
        buf = buf[end + 4 :]
        length = 0
        for line in head.split("\r\n"):
          key, _, value = line.partition(":")
          if key.lower() == "content-length":
            length = int(value)
          elif key.lower() == "x-timestamp":
            stamp = float(value)
        need = length
        if need == 0:
          continue
      if len(buf) < need:
        break
      now = time.time()
      if first_frame_after is None:
        first_frame_after = now - start
      sizes.append(need)
      delays.append((now + offset) - stamp)
      buf = buf[need:]
      need = 0
  sock.close()
  elapsed = time.time() - start
  out[name] = {
    "frames": len(sizes),
    "fps": len(sizes) / elapsed,
    "mbit": total * 8 / elapsed / 1e6,
    "size_mean_kb": statistics.mean(sizes) / 1000 if sizes else 0,
    "size_min_kb": min(sizes) / 1000 if sizes else 0,
    "size_max_kb": max(sizes) / 1000 if sizes else 0,
    "first_frame_ms": (first_frame_after or 0) * 1000,
    "delay_median_ms": statistics.median(delays) * 1000 if delays else 0,
    "delay_p95_ms": sorted(delays)[int(len(delays) * 0.95)] * 1000 if delays else 0,
    "delay_max_ms": max(delays) * 1000 if delays else 0,
  }


def measure_audio(host: str, name: str, seconds: float, out: dict) -> None:
  """Read the WAV stream of one stick and measure its byte rate."""
  port = AUDIO_BASE + int(name[-1])
  start = time.time()
  sock = http_get(host, port, "/audio.wav")
  total = 0
  first = None
  while time.time() - start < seconds:
    data = sock.recv(65536)
    if not data:
      break
    if first is None:
      first = time.time() - start
    total += len(data)
  sock.close()
  elapsed = time.time() - start
  out[name + "-audio"] = {
    "first_bytes_ms": (first or 0) * 1000,
    "kbyte_per_s": total / elapsed / 1000,
    "mbit": total * 8 / elapsed / 1e6,
    "realtime_ratio": total / elapsed / 192000,
  }


def main() -> None:
  """Measure all named streams at the same time and print one line per stream."""
  parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
  parser.add_argument("names", nargs="+", help="stream names, e.g. ms1 ms3")
  parser.add_argument("--host", default="192.168.1.36")
  parser.add_argument("--seconds", type=float, default=20.0)
  parser.add_argument("--no-audio", action="store_true")
  args = parser.parse_args()

  offset, rtt = clock_offset(args.host, args.names[0])
  print(f"clock: board - pc = {offset * 1000:+.1f} ms (HTTP round trip {rtt * 1000:.1f} ms)")
  results: dict[str, dict[str, float]] = {}
  threads = []
  for name in args.names:
    threads.append(threading.Thread(
      target=measure_video, args=(args.host, name, args.seconds, offset, results),
    ))
    if not args.no_audio:
      threads.append(threading.Thread(
        target=measure_audio, args=(args.host, name, args.seconds, results),
      ))
  for thread in threads:
    thread.start()
  for thread in threads:
    thread.join()
  for name in sorted(results):
    r = results[name]
    if name.endswith("-audio"):
      print(
        f"{name}: {r['kbyte_per_s']:.1f} kB/s = {r['mbit']:.2f} Mbit/s, "
        f"{r['realtime_ratio']:.3f} x real time, first bytes after {r['first_bytes_ms']:.0f} ms",
      )
    else:
      print(
        f"{name}: {r['fps']:.2f} fps, {r['mbit']:.1f} Mbit/s, frame {r['size_mean_kb']:.0f} kB "
        f"(min {r['size_min_kb']:.0f}, max {r['size_max_kb']:.0f}), first frame after "
        f"{r['first_frame_ms']:.0f} ms, box-to-client delay median {r['delay_median_ms']:.0f} ms, "
        f"p95 {r['delay_p95_ms']:.0f} ms, max {r['delay_max_ms']:.0f} ms ({r['frames']} frames)",
      )


if __name__ == "__main__":
  main()
