#!/usr/bin/env python3
"""Cut a match replay into a timestamped highlight package.

Runs on the device that holds the video (Termux, laptop) so only the small
clips need to travel. Times come from the official event feed and the kickoff
offset in the video, not from guesswork.
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

FFMPEG = shutil.which("ffmpeg") or "ffmpeg"

EVENTS = [
    {"clock": 1129, "minute": "19'", "type": "GOAL", "who": "Dani Ramírez", "team": "EBFC"},
    {"clock": 1394, "minute": "24'", "type": "GOAL", "who": "Łukasz Zwoliński", "team": "EBFC"},
    {"clock": 2700, "minute": "45'", "type": "SUBS", "who": "Majcen, Panwar on", "team": "MCFC"},
    {"clock": 3120, "minute": "52'", "type": "CARD", "who": "Hardik Bhatt", "team": "EBFC"},
    {"clock": 3540, "minute": "59'", "type": "CARD", "who": "Jeakson Singh", "team": "EBFC"},
    {"clock": 3720, "minute": "62'", "type": "CARD", "who": "Farukh Choudhary", "team": "MCFC"},
    {"clock": 3960, "minute": "66'", "type": "SUB", "who": "Raynier Fernandes on", "team": "EBFC"},
    {"clock": 4500, "minute": "75'", "type": "SUBS", "who": "Danu, Lalhlansanga on; Noufal on", "team": "both"},
    {"clock": 4860, "minute": "81'", "type": "SUB", "who": "Danish Farooq on", "team": "EBFC"},
    {"clock": 5400, "minute": "90+2'", "type": "CARD", "who": "Sergio Llamas", "team": "MCFC"},
]


def hms(seconds: float) -> str:
    seconds = max(0, seconds)
    return f"{int(seconds // 3600):02d}:{int(seconds % 3600 // 60):02d}:{seconds % 60:06.3f}"


def cut(video: Path, start: float, dur: float, out: Path) -> bool:
    cmd = [FFMPEG, "-y", "-v", "error", "-ss", f"{start:.2f}", "-t", f"{dur:.2f}",
           "-i", str(video), "-c", "copy", "-avoid_negative_ts", "make_zero", str(out)]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0 or not out.exists() or out.stat().st_size < 1000:
        cmd = [FFMPEG, "-y", "-v", "error", "-ss", f"{start:.2f}", "-t", f"{dur:.2f}",
               "-i", str(video), "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
               "-c:a", "aac", str(out)]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode != 0:
            sys.stderr.write(proc.stderr[-600:])
            return False
    return True


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--video", required=True)
    ap.add_argument("--kickoff", required=True, help="mm:ss in the video where the match kicked off")
    ap.add_argument("--second-half", default="", help="mm:ss in the video where the second half restarted")
    ap.add_argument("--ht", type=float, default=15, help="half-time break in minutes (ignored if --second-half given)")
    ap.add_argument("--pre", type=float, default=8)
    ap.add_argument("--post", type=float, default=6)
    ap.add_argument("--out", default="highlights")
    args = ap.parse_args()

    def parse(t: str) -> float:
        mm, _, ss = t.partition(":")
        return int(mm) * 60 + float(ss or 0)

    kickoff = parse(args.kickoff)
    ht_seconds = args.ht * 60
    if args.second_half:
        ht_seconds = parse(args.second_half) - (kickoff + 2700)
        print(f"half-time offset from second-half anchor: {ht_seconds/60:.1f} min")
    video = Path(args.video)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    index = []
    for i, ev in enumerate(EVENTS, 1):
        base = kickoff + ev["clock"] + (ht_seconds if ev["clock"] >= 3000 else 0)
        start = max(0, base - args.pre)
        dur = args.pre + args.post
        slug = "".join(c for c in ev["who"].split()[0].lower() if c.isascii() and c.isalnum())
        name = f"{i:02d}_{ev['minute'].replace(chr(39),'')}_{ev['type'].lower()}_{slug}.mp4"
        target = out / name
        ok = cut(video, start, dur, target)
        print(f"{'ok ' if ok else 'FAIL'} {name}  video {hms(start)}")
        index.append({**ev, "file": name, "video_start": round(start, 2), "ok": ok})

    (out / "index.json").write_text(json.dumps(index, indent=1, ensure_ascii=False))
    def row(e: dict) -> str:
        link = '<a href="' + e["file"] + '">clip</a>' if e["ok"] else "failed"
        cells = [e["minute"], e["type"], e["who"], e["team"], hms(e["video_start"]), link]
        return "<tr>" + "".join("<td>" + c + "</td>" for c in cells) + "</tr>"

    rows = "\n".join(row(e) for e in index)
    (out / "index.html").write_text(f"""<!doctype html><meta charset="utf-8">
<title>Opti Analyse — Mumbai 0-2 East Bengal — clips</title>
<style>body{{background:#05070a;color:#eef3f8;font:14px system-ui;padding:24px}}
h1{{font-size:18px;letter-spacing:2px}}td,th{{padding:8px 12px;border-bottom:1px solid #1c242e;text-align:left}}
th{{font-size:10px;letter-spacing:2px;color:#7b8794}}a{{color:#25e06e}}</style>
<h1>OPTI ANALYSE — MATCH CLIPS</h1><p>Mumbai City 0-2 East Bengal · 13 Dec 2026</p>
<table><tr><th>Min</th><th>Type</th><th>Who</th><th>Team</th><th>Video</th><th></th></tr>{rows}</table>""")
    print(f"\n{len(index)} clips in {out.resolve()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
