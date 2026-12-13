#!/usr/bin/env python3
"""Standalone match recorder for a GitHub Actions runner.

Records a YouTube live stream to 1 fps JPEGs, keeps a small rolling set of
frames plus a JSON state file in ./state, and pushes the state to git so a
static dashboard can follow along. No sandbox, no tunnel.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import yt_dlp

FFMPEG = shutil.which("ffmpeg") or "ffmpeg"


def utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def log(msg: str) -> None:
    print(f"[{utc()}] {msg}", flush=True)


def _extract(url: str, fmt: str) -> dict:
    opts = {
        "quiet": True, "no_warnings": True, "noplaylist": True,
        "socket_timeout": 25, "js_runtimes": {"node": {}}, "format": fmt,
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)
    if info.get("entries"):
        info = info["entries"][0]
    return info


def _media_url(info: dict) -> str:
    for fmt in info.get("requested_formats") or []:
        if fmt.get("vcodec") not in (None, "none") and fmt.get("url"):
            return fmt["url"]
    return info.get("url") or ""


FORMATS = (
    "bestvideo[height<=540]+bestaudio/best[height<=540]/best",
    "best[height<=540]/best",
    "best",
    "worst",
)


def resolve(url: str, wait_minutes: int) -> tuple[str, str, bool]:
    """Return (media_url, title, is_live). Waits for a scheduled stream."""
    deadline = time.time() + wait_minutes * 60
    last = ""
    while True:
        for fmt in FORMATS:
            try:
                info = _extract(url, fmt)
                media = _media_url(info)
                if media:
                    return media, info.get("title") or "Live stream", bool(info.get("is_live"))
                last = "no media url"
            except Exception as exc:  # scheduled streams raise until they start
                last = str(exc).splitlines()[0][:200]
        if time.time() >= deadline:
            raise RuntimeError(last or "stream not available")
        log(f"waiting for stream: {last}")
        time.sleep(30)


def write_state(state_dir: Path, data: dict) -> None:
    state_dir.mkdir(parents=True, exist_ok=True)
    tmp = state_dir / "state.json.tmp"
    tmp.write_text(json.dumps(data, indent=1))
    tmp.replace(state_dir / "state.json")


def push(state_dir: Path, message: str) -> None:
    if os.environ.get("PUSH_STATE", "1") != "1":
        return
    try:
        subprocess.run(["git", "add", "-A", str(state_dir)], check=True)
        if subprocess.run(["git", "diff", "--cached", "--quiet"]).returncode == 0:
            return
        subprocess.run(["git", "-c", "user.name=match-bot",
                        "-c", "user.email=match-bot@users.noreply.github.com",
                        "commit", "-q", "-m", message], check=True)
        subprocess.run(["git", "push", "-q"], check=True)
    except subprocess.CalledProcessError as exc:
        log(f"git push failed: {exc}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--stream", required=True)
    ap.add_argument("--fixture", default="mcfc-ebfc-20261213")
    ap.add_argument("--duration", type=int, default=11400)
    ap.add_argument("--fps", type=float, default=1.0)
    ap.add_argument("--width", type=int, default=640)
    ap.add_argument("--wait-minutes", type=int, default=25)
    ap.add_argument("--fallback", default="")
    ap.add_argument("--commit-every", type=int, default=120)
    ap.add_argument("--work", default="work")
    ap.add_argument("--state", default="state")
    args = ap.parse_args()

    work = Path(args.work); state_dir = Path(args.state)
    frames = work / "frames"
    frames.mkdir(parents=True, exist_ok=True)
    state_dir.mkdir(parents=True, exist_ok=True)

    base = {"fixture": args.fixture, "stream": args.stream, "status": "starting",
            "started_utc": utc(), "updated_utc": utc(), "frames": 0,
            "fps": args.fps, "width": args.width, "message": ""}
    write_state(state_dir, base)

    log("resolving stream")
    try:
        media, title, is_live = resolve(args.stream, args.wait_minutes)
    except Exception as exc:
        log(f"primary resolve failed: {exc}")
        if not args.fallback:
            base.update(status="error", message=f"resolve failed: {exc}", updated_utc=utc())
            write_state(state_dir, base); push(state_dir, "state: resolve failed")
            return 2
        log(f"trying fallback {args.fallback}")
        try:
            media, title, is_live = resolve(args.fallback, args.wait_minutes)
        except Exception as exc2:
            base.update(status="error", message=f"both streams failed: {exc2}", updated_utc=utc())
            write_state(state_dir, base); push(state_dir, "state: resolve failed")
            return 2

    base.update(title=title, is_live=is_live, status="recording", updated_utc=utc())
    write_state(state_dir, base)
    log(f"recording: {title} (live={is_live})")

    cmd = [FFMPEG, "-hide_banner", "-loglevel", "error", "-nostdin", "-re",
           "-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_delay_max", "5",
           "-i", media, "-map", "0:v:0",
           "-vf", f"fps={args.fps},scale={args.width}:-2",
           "-q:v", "5", "-start_number", "1",
           "-f", "image2", str(frames / "%06d.jpg")]

    started = time.time()
    proc = subprocess.Popen(cmd)
    last_push = 0.0
    count = 0
    try:
        while time.time() - started < args.duration:
            time.sleep(5)
            if proc.poll() is not None:
                base.update(status="stream-ended", updated_utc=utc(),
                            message="ffmpeg exited; stream may have ended")
                log("ffmpeg exited")
                break
            now = time.time()
            if now - last_push >= args.commit_every:
                last_push = now
                files = sorted(frames.glob("*.jpg"))
                count = len(files)
                if files:
                    for idx, src in enumerate(files[-3:], start=1):
                        shutil.copyfile(src, state_dir / f"frame_{idx}.jpg")
                base.update(frames=count, updated_utc=utc(),
                            elapsed=int(now - started),
                            last_frame=files[-1].name if files else "",
                            message=f"recording, {count} frames")
                write_state(state_dir, base)
                push(state_dir, f"state: {count} frames")
                log(f"{count} frames")
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                proc.kill()

    files = sorted(frames.glob("*.jpg"))
    base.update(status="finished", frames=len(files), updated_utc=utc(),
                elapsed=int(time.time() - started), message="capture window complete")
    write_state(state_dir, base)
    push(state_dir, "state: finished")
    log(f"finished with {len(files)} frames")
    return 0


if __name__ == "__main__":
    sys.exit(main())
