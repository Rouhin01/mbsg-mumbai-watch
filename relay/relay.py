#!/usr/bin/env python3
"""Opti Relay - forwards a YouTube stream into Opti Analyse from a normal connection.

YouTube refuses live streams to datacenter IPs. This runs on your phone or
laptop, decodes the stream, and hands frames to the dashboard: one per second
over a local link, plus a low-res frame every minute for the public desk.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from datetime import datetime, timezone
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import yt_dlp

FFMPEG = shutil.which("ffmpeg") or "ffmpeg"
UA = {"User-Agent": "OptiRelay/1.1"}


def utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def log(msg: str) -> None:
    print(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}", flush=True)


def resolve(url: str, wait_minutes: int = 20) -> tuple[str, str, bool]:
    deadline = time.time() + wait_minutes * 60
    last = ""
    while True:
        for fmt in ("bestvideo[height<=720]+bestaudio/best[height<=720]/best", "best"):
            try:
                with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "noplaylist": True,
                                       "socket_timeout": 25, "format": fmt,
                                       "js_runtimes": {"node": {}}}) as ydl:
                    info = ydl.extract_info(url, download=False)
                if info.get("entries"):
                    info = info["entries"][0]
                media = ""
                for f in info.get("requested_formats") or []:
                    if f.get("vcodec") not in (None, "none") and f.get("url"):
                        media = f["url"]
                        break
                if media or info.get("url"):
                    return media or info["url"], info.get("title") or "stream", bool(info.get("is_live"))
                last = "no media url"
            except Exception as exc:
                last = str(exc).splitlines()[0][:180]
        if time.time() >= deadline:
            raise SystemExit(f"could not resolve stream: {last}")
        log(f"waiting for stream: {last}")
        time.sleep(20)


class Frame:
    """Newest decoded frame, shared between the decoder and the uploader."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.data: bytes | None = None
        self.count = 0
        self.stamp = ""

    def set(self, data: bytes, stamp: str) -> None:
        with self.lock:
            self.data = data
            self.count += 1
            self.stamp = stamp

    def get(self) -> tuple[bytes | None, str]:
        with self.lock:
            return self.data, self.stamp


class Uploader(threading.Thread):
    def __init__(self, repo: str, token: str, frame: Frame, every: int):
        super().__init__(daemon=True)
        self.repo, self.token, self.frame, self.every = repo, token, frame, every
        self.stop = threading.Event()
        self.sent = 0
        self.failed = 0
        self.last_error = ""
        self.state = "starting"

    def _api(self, method: str, path: str, payload: dict | None = None) -> dict:
        url = f"https://api.github.com/repos/{self.repo}/{path}"
        data = json.dumps(payload).encode() if payload is not None else None
        req = urllib.request.Request(url, data=data, method=method, headers={
            **UA, "Authorization": f"token {self.token}",
            "Accept": "application/vnd.github+json", "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as r:
            body = r.read()
        return json.loads(body) if body else {}

    def _put(self, name: str, content: bytes, message: str) -> None:
        path = f"contents/state/{name}"
        last = ""
        for attempt in range(3):
            try:
                sha = None
                try:
                    sha = self._api("GET", f"{path}?ref=main").get("sha")
                except Exception:
                    pass
                body = {"message": message, "branch": "main",
                        "content": base64.b64encode(content).decode()}
                if sha:
                    body["sha"] = sha
                self._api("PUT", path, body)
                return
            except Exception as exc:
                last = str(exc)[:120]
                time.sleep(1.5 + attempt)
        raise RuntimeError(last or "upload failed")

    def heartbeat(self) -> None:
        payload = {"utc": utc(), "sent": self.sent, "failed": self.failed,
                   "last_error": self.last_error, "state": self.state,
                   "frames": self.frame.count}
        try:
            self._put("relay.json", json.dumps(payload, indent=1).encode(), "relay heartbeat")
        except Exception as exc:
            self.last_error = str(exc)[:120]

    def run(self) -> None:
        self.state = "running"
        last_sent, last_beat = 0.0, 0.0
        while not self.stop.is_set():
            now = time.time()
            if now - last_beat > 60:
                self.heartbeat()
                last_beat = now
            if now - last_sent >= self.every:
                data, stamp = self.frame.get()
                if data and stamp != getattr(self, "_last_stamp", ""):
                    try:
                        self._put("live.jpg", data, f"relay frame {utc()}")
                        self.sent += 1
                        self._last_stamp = stamp
                    except Exception as exc:
                        self.failed += 1
                        self.last_error = str(exc)[:120]
                        log(f"upload failed: {exc}")
                last_sent = now
            time.sleep(1)


def decode_live(media: str, width: int, fps: int, frame: Frame, latest: Path) -> None:
    cmd = [FFMPEG, "-hide_banner", "-loglevel", "error", "-i", media,
           "-vf", f"fps={fps},scale={width}:-2", "-q:v", "4", "-f", "mjpeg", "-"]
    proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL)
    buf = b""
    tmp = latest.with_suffix(".tmp")
    try:
        while True:
            chunk = proc.stdout.read(65536)
            if not chunk:
                break
            buf += chunk
            while True:
                start = buf.find(b"\xff\xd8")
                end = buf.find(b"\xff\xd9", start + 2) if start >= 0 else -1
                if start < 0 or end < 0:
                    break
                jpeg = buf[start:end + 2]
                buf = buf[end + 2:]
                try:
                    tmp.write_bytes(jpeg)
                    os.replace(tmp, latest)
                except OSError:
                    pass
                frame.set(jpeg, utc())
    finally:
        if proc.poll() is None:
            proc.terminate()


def local_server(work: Path, port: int) -> None:
    class Handler(SimpleHTTPRequestHandler):
        def __init__(self, *a, **kw):
            super().__init__(*a, directory=str(work), **kw)

        def end_headers(self):
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
            self.send_header("Access-Control-Allow-Private-Network", "true")
            self.send_header("Cache-Control", "no-store")
            super().end_headers()

        def do_OPTIONS(self):
            self.send_response(204)
            self.end_headers()

        def copyfile(self, source, outputfile):
            try:
                super().copyfile(source, outputfile)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def log_message(self, *a):
            pass

    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True)
    ap.add_argument("--repo", default="Rouhin01/mbsg-mumbai-watch")
    ap.add_argument("--token", default=os.environ.get("GITHUB_TOKEN", ""))
    ap.add_argument("--every", type=int, default=60, help="seconds between uploads")
    ap.add_argument("--live-fps", type=int, default=1)
    ap.add_argument("--width", type=int, default=960)
    ap.add_argument("--serve", type=int, default=8080)
    ap.add_argument("--minutes", type=int, default=200)
    ap.add_argument("--light", action="store_true", help="accepted for compatibility; no effect")
    ap.add_argument("--no-upload", action="store_true")
    args = ap.parse_args()

    work = Path("relay-work")
    work.mkdir(parents=True, exist_ok=True)
    latest = work / "latest.jpg"
    for stale in (latest, work / "relay.stamp"):
        try:
            stale.unlink()
        except OSError:
            pass

    media, title, is_live = resolve(args.url)
    log(f"resolved: {title} (live={is_live})")

    threading.Thread(target=local_server, args=(work, args.serve), daemon=True).start()
    log(f"phone link ready: http://127.0.0.1:{args.serve}/latest.jpg")

    frame = Frame()
    uploader = None
    if not args.no_upload and args.token:
        uploader = Uploader(args.repo, args.token, frame, args.every)
        uploader.start()

    decoder = threading.Thread(target=decode_live,
                               args=(media, args.width, args.live_fps, frame, latest),
                               daemon=True)
    decoder.start()

    started = time.time()
    last_report = 0.0
    try:
        while time.time() - started < args.minutes * 60:
            if not decoder.is_alive():
                log("stream ended")
                break
            if time.time() - last_report > 30:
                sent = uploader.sent if uploader else 0
                log(f"running {int(time.time() - started)}s, frames {frame.count}, uploaded {sent}")
                last_report = time.time()
            time.sleep(1)
    except KeyboardInterrupt:
        log("stopping")
    return 0


if __name__ == "__main__":
    sys.exit(main())
