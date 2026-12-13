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


def next_frame(frames: Path) -> int:
    highest = 0
    for f in frames.glob("*.jpg"):
        try:
            highest = max(highest, int(f.stem))
        except ValueError:
            pass
    return highest + 1


def _stop(proc: subprocess.Popen) -> None:
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()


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
    ap.add_argument("--until", default="")
    ap.add_argument("--commit-every", type=int, default=120)
    ap.add_argument("--work", default="work")
    ap.add_argument("--state", default="state")
    args = ap.parse_args()

    work = Path(args.work); state_dir = Path(args.state)

    if args.until:
        try:
            stop_at = datetime.strptime(args.until, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
            args.duration = min(args.duration, int((stop_at - datetime.now(timezone.utc)).total_seconds()))
        except ValueError:
            pass
        if args.duration <= 60:
            log("capture window already closed")
            return 0

    prev = state_dir / "state.json"
    if prev.exists():
        try:
            old = json.loads(prev.read_text())
            status = old.get("status")
            stamp = datetime.strptime(old.get("updated_utc", ""), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
            age = (datetime.now(timezone.utc) - stamp).total_seconds()
            if status == "finished":
                log("another run already completed this window; exiting")
                return 0
            if status == "recording" and age < 360:
                log("another run is already recording; exiting")
                return 0
        except Exception:
            pass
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

    def cmd_direct(source: str, headers: dict) -> list[str]:
        cmd = [FFMPEG, "-hide_banner", "-loglevel", "error", "-nostdin", "-re",
               "-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_delay_max", "5"]
        ua = headers.get("User-Agent") or ""
        if ua:
            cmd += ["-user_agent", ua]
        extra = "".join(f"{k}: {v}\r\n" for k, v in headers.items() if k != "User-Agent")
        if extra:
            cmd += ["-headers", extra]
        cmd += ["-i", source, "-map", "0:v:0",
                "-vf", f"fps={args.fps},scale={args.width}:-2",
                "-q:v", "5", "-start_number", str(next_frame(frames)),
                "-f", "image2", str(frames / "%06d.jpg")]
        return cmd

    def cmd_pipe(url: str) -> tuple[list[subprocess.Popen], callable]:
        fmt = "best[height<=540]/best"
        p1 = subprocess.Popen(
            [sys.executable, "-m", "yt_dlp", "-q", "--no-warnings", "--no-part",
             "-f", fmt, "-o", "-", url],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        p2 = subprocess.Popen(
            [FFMPEG, "-hide_banner", "-loglevel", "error", "-nostdin", "-i", "pipe:0",
             "-map", "0:v:0", "-vf", f"fps={args.fps},scale={args.width}:-2",
             "-q:v", "5", "-start_number", str(next_frame(frames)),
             "-f", "image2", str(frames / "%06d.jpg")],
            stdin=p1.stdout)
        p1.stdout.close()

        def stop():
            for proc in (p2, p1):
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        proc.kill()
        return [p1, p2], stop

    headers = {}
    try:
        headers = _extract(args.stream, FORMATS[0]).get("http_headers") or {}
    except Exception:
        pass

    started = time.time()
    deadline = started + args.duration
    last_push = 0.0
    restarts = 0
    mode = "direct"
    failures = 0

    while time.time() < deadline:
        remaining = max(1, int(deadline - time.time()))
        if mode == "direct":
            proc = subprocess.Popen(cmd_direct(media, headers))
            stop = lambda: _stop(proc)
        else:
            procs, stop = cmd_pipe(args.stream)
            proc = procs[-1]

        attempt_start = time.time()
        produced = 0
        died = False
        while time.time() < deadline:
            time.sleep(5)
            now = time.time()
            alive = proc.poll() is None
            count = len(list(frames.glob("*.jpg")))
            produced = max(produced, count)
            if not alive:
                died = True
                break
            if count == 0 and now - attempt_start > 45 and mode == "direct":
                log("direct fetch produced nothing; switching to yt-dlp pipe")
                break
            if now - last_push >= args.commit_every:
                last_push = now
                files = sorted(frames.glob("*.jpg"))
                if files:
                    for idx, src in enumerate(files[-3:], start=1):
                        shutil.copyfile(src, state_dir / f"frame_{idx}.jpg")
                base.update(frames=len(files), updated_utc=utc(),
                            elapsed=int(now - started), mode=mode,
                            last_frame=files[-1].name if files else "",
                            message=f"recording, {len(files)} frames")
                write_state(state_dir, base)
                push(state_dir, f"state: {len(files)} frames")
                log(f"{len(files)} frames ({mode})")

        stop() if not died else None

        if mode == "direct" and produced == 0:
            mode = "pipe"
            continue

        if time.time() >= deadline:
            break

        if produced == 0:
            failures += 1
        else:
            failures = 0
        restarts += 1
        if failures >= 3 or restarts > 10:
            log("too many failed attempts, stopping")
            base.update(status="stream-ended", updated_utc=utc(),
                        message="capture stopped after repeated stream failures")
            write_state(state_dir, base)
            break

        log(f"stream dropped after {produced} frames; reconnecting in 8s")
        time.sleep(8)
        mode = "direct"
        try:
            media, _title, _live = resolve(args.stream, 2)
            headers = _extract(args.stream, FORMATS[0]).get("http_headers") or {}
        except Exception as exc:
            log(f"re-resolve failed: {exc}")

    files = sorted(frames.glob("*.jpg"))
    base.update(status="finished", frames=len(files), updated_utc=utc(),
                elapsed=int(time.time() - started), message="capture window complete")
    write_state(state_dir, base)
    push(state_dir, "state: finished")
    log(f"finished with {len(files)} frames")
    return 0


if __name__ == "__main__":
    sys.exit(main())
