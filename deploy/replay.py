#!/usr/bin/env python3
"""Post-match replay ingest.

Downloads the finished match video, builds timestamped contact sheets every
four minutes, detects camera cuts, and pulls full-resolution stills at the
exact moments requested. Everything it produces is addressable by match clock,
so a report can cite a frame instead of a memory.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import yt_dlp

FFMPEG = shutil.which("ffmpeg") or "ffmpeg"
FFPROBE = shutil.which("ffprobe") or "ffprobe"


def utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def log(msg: str) -> None:
    print(f"[{utc()}] {msg}", flush=True)


def download(url: str, out: Path) -> Path:
    out.parent.mkdir(parents=True, exist_ok=True)
    opts = {
        "quiet": True, "no_warnings": True, "noplaylist": True,
        "format": "bestvideo[height<=720]+bestaudio/best[height<=720]/best",
        "outtmpl": str(out.with_suffix("")) + ".%(ext)s",
        "merge_output_format": "mp4",
        "socket_timeout": 30,
        "retries": 5,
        "js_runtimes": {"node": {}},
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True)
    if info.get("is_live"):
        raise SystemExit("stream is still live; replay is not published yet")
    produced = out.with_suffix(".mp4")
    if produced.exists():
        return produced
    for candidate in out.parent.glob(out.stem + ".*"):
        if candidate.suffix in (".mp4", ".mkv", ".webm"):
            return candidate
    raise SystemExit("download produced no video file")


def duration(video: Path) -> float:
    out = subprocess.run([FFPROBE, "-v", "error", "-show_entries", "format=duration",
                          "-of", "default=nw=1:nk=1", str(video)],
                         capture_output=True, text=True, check=True)
    return float(out.stdout.strip())


def sheets(video: Path, out: Path, every_s: int = 10, span_s: int = 240) -> list[dict]:
    """One contact sheet per span_s of video, tiles sampled every every_s."""
    out.mkdir(parents=True, exist_ok=True)
    total = duration(video)
    tiles = max(1, span_s // every_s)
    cols = 6
    rows = max(1, -(-tiles // cols))
    made = []
    start = 0.0
    idx = 1
    while start < total:
        target = out / f"sheet_{idx:02d}.jpg"
        vf = (f"fps=1/{every_s},scale=320:-2,tile={cols}x{rows}:padding=4:margin=4")
        cmd = [FFMPEG, "-y", "-v", "error", "-ss", f"{start:.1f}", "-t", f"{span_s}",
               "-i", str(video), "-vf", vf, "-frames:v", "1", "-q:v", "4", str(target)]
        subprocess.run(cmd, check=False)
        if target.exists() and target.stat().st_size > 2000:
            made.append({"file": target.name, "start_s": round(start, 1),
                         "end_s": round(min(start + span_s, total), 1),
                         "span_s": span_s, "sample_s": every_s})
        start += span_s
        idx += 1
    return made


def cuts(video: Path, threshold: float = 0.32) -> list[float]:
    cmd = [FFMPEG, "-v", "info", "-i", str(video), "-vf",
           f"select='gt(scene,{threshold})',showinfo", "-f", "null", "-"]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    times = [round(float(t), 2) for t in re.findall(r"pts_time:([0-9.]+)", proc.stderr)]
    return times


def still(video: Path, seconds: float, out: Path) -> Path:
    out.parent.mkdir(parents=True, exist_ok=True)
    stamp = f"{int(seconds)//60:03d}m{int(seconds)%60:02d}s"
    target = out / f"still_{stamp}.jpg"
    subprocess.run([FFMPEG, "-y", "-v", "error", "-ss", f"{seconds:.2f}", "-i", str(video),
                    "-frames:v", "1", "-q:v", "2", str(target)], check=True)
    return target


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True)
    ap.add_argument("--match-start", type=float, default=0.0,
                    help="seconds of pre-match video before kickoff")
    ap.add_argument("--at", default="", help="comma separated match minutes, e.g. 12:30,67:10")
    ap.add_argument("--work", default="work")
    ap.add_argument("--state", default="state")
    ap.add_argument("--keep-video", action="store_true")
    args = ap.parse_args()

    work = Path(args.work)
    state = Path(args.state)
    video = download(args.url, work / "match.mp4")
    total = duration(video)
    log(f"downloaded {video.name}, {total/60:.1f} min")

    sheet_dir = state / "sheets"
    if sheet_dir.exists():
        shutil.rmtree(sheet_dir)
    made = sheets(video, sheet_dir)
    log(f"{len(made)} contact sheets")

    cut_list = cuts(video)
    log(f"{len(cut_list)} camera cuts")

    stills = []
    for token in filter(None, (t.strip() for t in args.at.split(","))):
        match_min, _, sec = token.partition(":")
        seconds = args.match_start + int(match_min) * 60 + int(sec or 0)
        if seconds >= total:
            log(f"skip {token}: past end")
            continue
        p = still(video, seconds, state / "stills")
        stills.append({"match": token, "file": p.name, "video_s": round(seconds, 1)})

    payload = {
        "fixture": "fcgoa-mbg-20261222",
        "source": args.url,
        "built_utc": utc(),
        "video_minutes": round(total / 60, 1),
        "match_start_s": args.match_start,
        "sheets": made,
        "stills": stills,
        "cut_count": len(cut_list),
        "cuts_s": cut_list[:400],
    }
    state.mkdir(parents=True, exist_ok=True)
    (state / "replay.json").write_text(json.dumps(payload, indent=1))
    log(f"wrote {state/'replay.json'} with {len(stills)} stills")

    if not args.keep_video:
        video.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
