#!/usr/bin/env python3
"""Opti Relay - runs on a normal internet connection and forwards a YouTube
stream into Opti Analyse.

Why this exists: YouTube refuses live streams to datacenter IPs, so the cloud
recorder can never see them. Your own connection is fine. This agent resolves
the stream locally, samples it at three rates, and pushes a compact frame to
the Opti Analyse dashboard every few seconds.

Tiers
  live   1 frame every N seconds  -> uploaded, becomes the dashboard hero
  proof  2 frames per second      -> kept locally, for incident stills
  full   25 frames per second     -> kept locally, for clip review

Usage
  python relay.py --url "https://www.youtube.com/watch?v=XXXX" \
                  --repo Rouhin01/mbsg-mumbai-watch \
                  --token ghp_xxx
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import queue
import shutil
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import subprocess
import sys
import threading
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import yt_dlp

FFMPEG = shutil.which("ffmpeg") or "ffmpeg"
UA = {"User-Agent": "OptiRelay/1.0"}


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
                media = media or info.get("url") or ""
                if media:
                    return media, info.get("title") or "stream", bool(info.get("is_live"))
                last = "no media url"
            except Exception as exc:
                last = str(exc).splitlines()[0][:180]
        if time.time() >= deadline:
            raise SystemExit(f"could not resolve stream: {last}")
        log(f"waiting for stream: {last}")
        time.sleep(20)


class Uploader(threading.Thread):
    """Uploads the newest live frame to the dashboard through the contents API."""

    def __init__(self, repo: str, token: str, frames: Path, every: int, width: int):
        super().__init__(daemon=True)
        self.repo, self.token = repo, token
        self.frames, self.every, self.width = frames, every, width
        self.queue: queue.Queue[Path] = queue.Queue(maxsize=2)
        self.stop = threading.Event()
        self.sent = 0
        self.failed = 0
        self.last_error = ""

    def _api(self, method: str, path: str, payload: dict | None = None) -> dict:
        url = f"https://api.github.com/repos/{self.repo}/{path}"
        data = json.dumps(payload).encode() if payload else None
        req = urllib.request.Request(url, data=data, method=method, headers={
            **UA, "Authorization": f"token {self.token}",
            "Accept": "application/vnd.github+json", "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as r:
            body = r.read()
        return json.loads(body) if body else {}

    def _put(self, name: str, content: bytes, message: str) -> None:
        path = f"contents/state/{name}"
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

    def heartbeat(self, extra: dict) -> None:
        payload = {"utc": utc(), "sent": self.sent, "failed": self.failed,
                   "last_error": self.last_error, **extra}
        self._put("relay.json", json.dumps(payload, indent=1).encode(), "relay heartbeat")

    def run(self) -> None:
        while not self.stop.is_set():
            try:
                frame = self.queue.get(timeout=1)
            except queue.Empty:
                continue
            try:
                self._put("live.jpg", frame.read_bytes(), f"relay frame {utc()}")
                self.sent += 1
            except Exception as exc:
                self.failed += 1
                self.last_error = str(exc)[:160]
                log(f"upload failed: {exc}")
            time.sleep(self.every)

    def offer(self, path: Path) -> None:
        try:
            self.queue.put_nowait(path)
        except queue.Full:
            pass


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True)
    ap.add_argument("--repo", default="Rouhin01/mbsg-mumbai-watch")
    ap.add_argument("--token", default=os.environ.get("GITHUB_TOKEN", ""))
    ap.add_argument("--every", type=int, default=8, help="seconds between live uploads")
    ap.add_argument("--width", type=int, default=960)
    ap.add_argument("--work", default="relay-work")
    ap.add_argument("--minutes", type=int, default=200)
    ap.add_argument("--no-upload", action="store_true")
    ap.add_argument("--live-fps", type=int, default=1, help="frames per second shown on the desk")
    ap.add_argument("--light", action="store_true", help="skip the 25 fps tier (phones)")
    ap.add_argument("--serve", type=int, default=8080, help="serve frames on this port for the phone")
    args = ap.parse_args()

    work = Path(args.work)
    live_dir = work / "live"
    for d in (live_dir, work / "proof", work / "full"):
        d.mkdir(parents=True, exist_ok=True)

    for stale in list(live_dir.glob("live_*.jpg")) + [work / "latest.jpg", work / "latest.stamp"]:
        try:
            stale.unlink()
        except OSError:
            pass

    media, title, is_live = resolve(args.url)
    log(f"resolved: {title} (live={is_live})")

    uploader = Uploader(args.repo, args.token, live_dir, args.every, args.width)
    if not args.no_upload and args.token:
        uploader.heartbeat({"title": title, "live": is_live, "state": "starting"})
        uploader.start()
    else:
        log("upload disabled (no token or --no-upload); frames stay local")

    if args.serve:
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

            def log_message(self, *a):
                pass

        srv = ThreadingHTTPServer(("127.0.0.1", args.serve), Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        latest = work / "latest.jpg"
        stamp = work / "latest.stamp"
        def promote():
            while not uploader.stop.is_set():
                files = sorted(live_dir.glob("live_*.jpg"))
                if files:
                    newest = files[-1]
                    try:
                        if not stamp.exists() or stamp.read_text().strip() != newest.name:
                            tmp = work / "latest.tmp.jpg"
                            shutil.copyfile(newest, tmp)
                            os.replace(tmp, latest)
                            stamp.write_text(newest.name)
                    except Exception:
                        pass
                    cutoff = time.time() - 90
                    for old in files[:-120]:
                        try:
                            if old.stat().st_mtime < cutoff:
                                old.unlink()
                        except Exception:
                            pass
                time.sleep(0.4)
        threading.Thread(target=promote, daemon=True).start()
        log(f"phone link ready: http://127.0.0.1:{args.serve}/latest.jpg")

    tiers = {
        "live": (f"fps={args.live_fps},scale={args.width}:-2", live_dir, "live_%06d.jpg", "4"),
        "proof": ("fps=2,scale=640:-2", work / "proof", "proof_%06d.jpg", "6"),
    }
    if not args.light:
        tiers["full"] = ("fps=25,scale=480:-2", work / "full", "full_%06d.jpg", "10")
    procs: dict[str, subprocess.Popen] = {}
    for name, (vf, out, pattern, q) in tiers.items():
        cmd = [FFMPEG, "-hide_banner", "-loglevel", "error", "-i", media,
               "-vf", vf, "-q:v", q, "-f", "image2", "-y", str(out / pattern)]
        procs[name] = subprocess.Popen(cmd, stdin=subprocess.DEVNULL,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        log(f"{name} tier started")

    started = time.time()
    last_beat = 0.0
    seen: set[str] = set()
    try:
        while time.time() - started < args.minutes * 60:
            if all(p.poll() is not None for p in procs.values()):
                log("all capture tiers exited (stream ended)")
                break
            newest = None
            for f in sorted(live_dir.glob("live_*.jpg")):
                if f.name not in seen:
                    seen.add(f.name)
                    newest = f
            if newest:
                if uploader.is_alive():
                    uploader.offer(newest)
                if len(seen) > 400:
                    for old in sorted(live_dir.glob("live_*.jpg"))[:-40]:
                        old.unlink(missing_ok=True)
                    seen = set(p.name for p in live_dir.glob("live_*.jpg"))
            if time.time() - last_beat > 60:
                if uploader.is_alive():
                    uploader.heartbeat({"title": title, "live": is_live, "state": "running",
                                        "uptime_s": int(time.time() - started),
                                        "local_frames": len(seen)})
                log(f"running {int(time.time()-started)}s, uploaded {uploader.sent}, "
                    f"live frames {len(seen)}")
                last_beat = time.time()
            time.sleep(1)
    except KeyboardInterrupt:
        log("stopping")
    finally:
        uploader.stop.set()
        for p in procs.values():
            if p.poll() is None:
                p.terminate()
        if uploader.is_alive():
            try:
                uploader.heartbeat({"title": title, "live": is_live, "state": "stopped"})
            except Exception:
                pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
