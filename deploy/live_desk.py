#!/usr/bin/env python3
"""Opti Analyse live desk.

Polls the ESPN summary feed and publishes a small JSON state that the static
dashboard reads. Runs where the venue feed is reachable (no video access).
Writes state/state.json, state/match.json and an append-only timeline.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ESPN = "https://site.api.espn.com/apis/site/v2/sports/soccer/ind.1/summary?event={event}"
SCOREBOARD = "https://site.api.espn.com/apis/site/v2/sports/soccer/ind.1/scoreboard?dates={date}"
UA = {"User-Agent": "OptiAnalyse/1.0 (+internal match desk)"}


def utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def log(msg: str) -> None:
    print(f"[{utc()}] {msg}", flush=True)


def fetch(event: str) -> dict:
    req = urllib.request.Request(ESPN.format(event=event), headers=UA)
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.load(r)


def resolve_event(date: str) -> str:
    """Find the FC Goa match id on the given ESPN date (YYYYMMDD)."""
    req = urllib.request.Request(SCOREBOARD.format(date=date), headers=UA)
    with urllib.request.urlopen(req, timeout=20) as r:
        data = json.load(r)
    for ev in data.get("events") or []:
        for comp in ev.get("competitions") or []:
            for c in comp.get("competitors") or []:
                name = ((c.get("team") or {}).get("displayName") or "").lower()
                if name in ("fc goa", "goa") or name.startswith("fc goa"):
                    return str(ev.get("id"))
    raise SystemExit(f"no FC Goa match found on ESPN for {date} - pass --event manually")


def num(v):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


def parse(data: dict) -> dict:
    comp = (data.get("header", {}).get("competitions") or [{}])[0]
    st = comp.get("status", {}) or {}
    kind = (st.get("type") or {}).get("name", "")
    detail = (st.get("type") or {}).get("detail", "")
    clock = st.get("displayClock") or ""
    period = st.get("period")

    teams = {t.get("homeAway"): t for t in comp.get("competitors", [])}
    home = teams.get("home", {})
    away = teams.get("away", {})

    if kind.startswith("STATUS_POST") or "FULL_TIME" in kind:
        phase, live = "full-time", False
    elif kind in ("STATUS_HALFTIME", "STATUS_END_PERIOD"):
        phase, live = "half-time", True
    elif "FIRST_HALF" in kind:
        phase, live = "first half", True
    elif "SECOND_HALF" in kind:
        phase, live = "second half", True
    elif kind.startswith("STATUS_SCHEDULED") or kind.startswith("STATUS_PRE"):
        phase, live = "pre-match", False
    else:
        phase, live = (detail or "unknown"), False

    if kind in ("STATUS_HALFTIME", "STATUS_END_PERIOD"):
        clock = "HT"

    stats = {"home": {}, "away": {}}
    for side in (data.get("boxscore", {}).get("teams") or []):
        key = side.get("homeAway")
        if key not in stats:
            continue
        for s in side.get("statistics", []):
            name = s.get("name")
            if name in ("possessionPct", "totalShots", "shotsOnTarget", "wonCorners",
                        "foulsCommitted", "yellowCards", "redCards", "offsides",
                        "accuratePasses", "totalPasses", "passPct", "saves"):
                v = s.get("displayValue")
                if name in ("passPct", "crossPct", "longballPct"):
                    try:
                        f = float(v)
                        v = f"{f*100:.0f}" if f <= 1 else f"{f:.0f}"
                    except (TypeError, ValueError):
                        pass
                if v not in (None, "", "0"):
                    stats[key][name] = v
    if not stats["home"]:
        stats = {"home": {}, "away": {}}

    events = []
    for ev in data.get("keyEvents") or []:
        events.append({
            "clock": (ev.get("clock") or {}).get("displayValue", ""),
            "type": (ev.get("type") or {}).get("text", ""),
            "text": ev.get("text", ""),
            "short": ev.get("shortText", ""),
            "team": (ev.get("team") or {}).get("displayName", ""),
        })

    return {
        "phase": phase,
        "live": live,
        "clock": clock,
        "period": period,
        "detail": detail,
        "home": {"name": (home.get("team", {}).get("shortDisplayName") or home.get("team", {}).get("displayName") or "FC Goa").strip(),
                 "abbr": home.get("team", {}).get("abbreviation") or "FCG",
                 "score": num(home.get("score"))},
        "away": {"name": (away.get("team", {}).get("shortDisplayName") or away.get("team", {}).get("displayName") or "Mohun Bagan").strip(),
                 "abbr": away.get("team", {}).get("abbreviation") or "MBG",
                 "score": num(away.get("score"))},
        "stats": stats,
        "events": events,
    }


def write(path: Path, payload: dict) -> bool:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, indent=1)
    if path.exists() and path.read_text() == text:
        return False
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text)
    tmp.replace(path)
    return True


def _api(method: str, path: str, payload: dict | None = None) -> dict:
    token = os.environ.get("GITHUB_TOKEN", "")
    repo = os.environ.get("GITHUB_REPOSITORY", "Rouhin01/mbsg-mumbai-watch")
    url = f"https://api.github.com/repos/{repo}/{path}"
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={
        **UA, "Authorization": f"token {token}", "Accept": "application/vnd.github+json",
        "Content-Type": "application/json",
    })
    with urllib.request.urlopen(req, timeout=25) as r:
        body = r.read()
    return json.loads(body) if body else {}


def publish(files: dict[str, str], message: str) -> None:
    """Publish through the contents API so concurrent pushes never conflict."""
    import base64
    for name, text in files.items():
        path = f"contents/state/{name}"
        sha = None
        try:
            sha = _api("GET", f"{path}?ref=main").get("sha")
        except Exception:
            pass
        body = {"message": f"{message} [{name}]", "content": base64.b64encode(text.encode()).decode(),
                "branch": "main"}
        if sha:
            body["sha"] = sha
        for attempt in range(3):
            try:
                _api("PUT", path, body)
                break
            except Exception as exc:
                log(f"publish {name} attempt {attempt+1}: {exc}")
                time.sleep(2)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--event", default="auto", help="ESPN event id, or 'auto' to find the FC Goa match on --date")
    ap.add_argument("--date", default="20261222", help="ESPN date filter YYYYMMDD used when --event is auto")
    ap.add_argument("--fixture", default="fcgoa-mbg-20261222")
    ap.add_argument("--minutes", type=int, default=180)
    ap.add_argument("--interval", type=int, default=25)
    ap.add_argument("--commit-every", type=int, default=240)
    ap.add_argument("--state", default="state")
    args = ap.parse_args()

    if str(args.event).strip().lower() in ("", "auto"):
        args.event = resolve_event(args.date)
        log(f"resolved ESPN event {args.event} for {args.date}")

    state = Path(args.state)
    deadline = time.time() + args.minutes * 60
    last_commit = 0.0
    last_phase = ""
    last_score = None
    failures = 0

    while time.time() < deadline:
        try:
            parsed = parse(fetch(args.event))
            failures = 0
        except Exception as exc:
            failures += 1
            log(f"feed error ({failures}): {exc}")
            if failures >= 8:
                log("feed unreachable, exiting")
                return 1
            time.sleep(args.interval)
            continue

        phase = parsed["phase"]
        score = (parsed["home"]["score"], parsed["away"]["score"])
        started = "started_utc" if phase != "pre-match" else ""
        payload = {
            "fixture": args.fixture,
            "status": "live-data",
            "mode": "live-data",
            "phase": phase,
            "clock": parsed["clock"],
            "score": {"home": parsed["home"]["score"], "away": parsed["away"]["score"]},
            "frames": 0,
            "fps": 0,
            "width": 0,
            "title": "FC Goa vs Mohun Bagan Super Giant",
            "updated_utc": utc(),
            "kickoff_utc": "2026-12-22T14:00:00Z",
            "events": parsed["events"][-3:],
            "message": f"{phase.title()} {parsed['clock']} - score and event desk live. Video ingest runs on the replay feed.",
        }
        if started:
            payload["started_utc"] = ""

        changed = write(state / "state.json", payload)
        write(state / "match.json", {
            "fixture": args.fixture,
            "updated_utc": utc(),
            "state": "post" if phase == "full-time" else ("in" if parsed["live"] else "pre"),
            "status_text": phase.title(),
            "clock": parsed["clock"],
            "home": parsed["home"],
            "away": parsed["away"],
            "stats": parsed["stats"],
            "events": parsed["events"],
        })

        tl_path = state / "timeline.json"
        timeline = json.loads(tl_path.read_text()) if tl_path.exists() else []
        if phase != "pre-match" and (score != last_score or phase != last_phase):
            timeline.append({"utc": utc(), "minute": parsed["clock"], "phase": phase,
                             "score": f"{score[0]}-{score[1]}",
                             "events": len(parsed["events"])})
            write(tl_path, timeline)
            changed = True

        if changed and time.time() - last_commit > args.commit_every:
            publish({"state.json": (state / "state.json").read_text(),
                     "match.json": (state / "match.json").read_text(),
                     "timeline.json": (state / "timeline.json").read_text() if (state / "timeline.json").exists() else "[]"},
                    f"live desk {parsed['clock']} {score[0]}-{score[1]}")
            log(f"published {parsed['clock']} {score[0]}-{score[1]}")
            last_commit = time.time()

        if score != last_score:
            log(f"score {score[0]}-{score[1]} at {parsed['clock']}")
        last_score, last_phase = score, phase

        if phase == "full-time":
            log("full time reached")
            publish({"state.json": (state / "state.json").read_text(),
                     "match.json": (state / "match.json").read_text()}, "live desk full time")
            return 0

        time.sleep(args.interval)

    log("window closed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
