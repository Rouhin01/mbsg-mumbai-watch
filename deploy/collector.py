#!/usr/bin/env python3
"""Poll the ESPN summary feed and write a compact match state for the desk."""
from __future__ import annotations

import argparse
import json
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

URL = "https://site.api.espn.com/apis/site/v2/sports/soccer/ind.1/summary?event={event}"
SCOREBOARD = "https://site.api.espn.com/apis/site/v2/sports/soccer/ind.1/scoreboard?dates={date}"
UA = "Mozilla/5.0 (compatible; OptiAnalyse/1.0)"

KEEP = {
    "possessionPct": "Possession",
    "totalShots": "Shots",
    "shotsOnTarget": "On target",
    "wonCorners": "Corners",
    "foulsCommitted": "Fouls",
    "yellowCards": "Yellows",
    "saves": "Saves",
    "totalPasses": "Passes",
    "passPct": "Pass %",
    "expectedGoals": "xG",
}


def utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def fetch(event: str) -> dict:
    req = urllib.request.Request(URL.format(event=event), headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode("utf-8"))


def resolve_event(date: str) -> str:
    """Find the FC Goa match id on the given ESPN date (YYYYMMDD)."""
    req = urllib.request.Request(SCOREBOARD.format(date=date),
                                 headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as r:
        data = json.loads(r.read().decode("utf-8"))
    for ev in data.get("events") or []:
        for comp in ev.get("competitions") or []:
            for c in comp.get("competitors") or []:
                name = ((c.get("team") or {}).get("displayName") or "").lower()
                if name in ("fc goa", "goa") or name.startswith("fc goa"):
                    return str(ev.get("id"))
    raise SystemExit(f"no FC Goa match found on ESPN for {date} - pass --event manually")


def num(v):
    try:
        return float(str(v).replace("%", "").strip())
    except Exception:
        return None


def parse(payload: dict) -> dict:
    comp = (payload.get("header", {}).get("competitions") or [{}])[0]
    st = comp.get("status", {}) or {}
    typ = st.get("type", {}) or {}
    state = typ.get("state", "pre")

    sides = {}
    for c in comp.get("competitors", []) or []:
        team = c.get("team", {}) or {}
        sides[c.get("homeAway")] = {
            "name": team.get("shortDisplayName") or team.get("displayName") or "",
            "abbr": team.get("abbreviation") or "",
            "score": c.get("score"),
            "logo": (team.get("logos") or [{}])[0].get("href", ""),
        }

    stats = {"home": {}, "away": {}}
    box = (payload.get("boxscore") or {}).get("teams") or []
    for team in box:
        side = team.get("homeAway")
        if side not in stats:
            continue
        raw = {s.get("name"): s for s in team.get("statistics", []) or []}
        for key, label in KEEP.items():
            item = raw.get(key)
            if item is not None:
                stats[side][label] = item.get("displayValue") or item.get("value")

    events = []
    for ev in (payload.get("keyEvents") or [])[-14:]:
        clock = (ev.get("clock") or {}).get("displayValue") or ""
        typ_ = ev.get("type") or {}
        team = ((ev.get("team") or {}).get("abbreviation")) or ""
        events.append({"minute": clock, "type": typ_.get("text") or "", "text": ev.get("text") or "", "team": team})

    return {
        "updated_utc": utc(),
        "state": state,
        "status_text": typ.get("shortDetail") or typ.get("description") or "Scheduled",
        "detail": typ.get("detail") or "",
        "clock": st.get("displayClock") or "",
        "home": sides.get("home", {}),
        "away": sides.get("away", {}),
        "stats": stats,
        "events": events,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--event", default="auto", help="ESPN event id, or 'auto' to find the FC Goa match on --date")
    ap.add_argument("--date", default="20261222", help="ESPN date filter YYYYMMDD used when --event is auto")
    ap.add_argument("--fixture", default="fcgoa-mbg-20261222")
    ap.add_argument("--state-dir", default="state")
    ap.add_argument("--interval", type=int, default=30)
    ap.add_argument("--duration", type=int, default=8400)
    args = ap.parse_args()
    if str(args.event).strip().lower() in ("", "auto"):
        args.event = resolve_event(args.date)

    out = Path(args.state_dir)
    out.mkdir(parents=True, exist_ok=True)
    target = out / "match.json"
    started = time.time()
    last_error = ""

    while time.time() - started < args.duration:
        try:
            data = parse(fetch(args.event))
            data["fixture"] = args.fixture
            tmp = target.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, indent=1))
            tmp.replace(target)
            last_error = ""
        except Exception as exc:
            last_error = str(exc)[:180]
            try:
                if target.exists():
                    old = json.loads(target.read_text())
                    old["error"] = last_error
                    old["updated_utc"] = utc()
                    target.write_text(json.dumps(old, indent=1))
            except Exception:
                pass
        time.sleep(max(10, args.interval))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
