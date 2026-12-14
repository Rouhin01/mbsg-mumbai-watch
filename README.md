# mbsg-mumbai-watch

FC Goa live match desk — capture & analysis (Opti Analyse), internal use.

**Next fixture:** FC Goa vs Mohun Bagan Super Giant · **22 Dec 2026, 19:30 IST** · Fatorda
**Latest analysis:** [fcgoa-report.html](./fcgoa-report.html) — FC Goa's five matches after
15 Nov 2026 (3W-1D-1L, 12:8 goals) with weaknesses, strengths and a scouting checklist.

## What's here

| Path | Purpose |
| --- | --- |
| `index.html` | PWA live desk — score, clock, stats, frames, reads `state/*.json` |
| `fcgoa-report.html` | Window report: matches after 15 Nov 2026 + weakness analysis |
| `review-20261213.html` | Archive: Mumbai City 0-2 East Bengal match report |
| `deploy/live_desk.py` | ESPN feed → `state/` JSON (auto-resolves the FC Goa event id) |
| `deploy/collector.py` | ESPN box-score poller used alongside the video capture |
| `deploy/capture.py` | Records the YouTube stream to 1 fps frames |
| `deploy/replay.py` | Post-match ingest: contact sheets, cut detection, timed stills |
| `deploy/standby_card.py` | Regenerates the standby frames (needs `pillow`) |
| `relay/` | Android/Termux relay for watching the stream where cloud VMs are blocked |
| `.github/workflows/` | `live-desk` (scheduled), `match-capture`, `replay-ingest` |

## Match day (FC Goa vs Mohun Bagan, 22 Dec)

1. **Live desk** — fires automatically at 19:10 IST, or run manually. It finds the ESPN
   event id itself (`--event auto --date 20261222`), no editing needed.
2. **Video capture** — dispatch `match-capture` with the YouTube stream URL
   (inputs: `stream`, optional `fallback`). Frames land in `state/` and push to git.
3. **Replay ingest** — after full time, dispatch `replay-ingest` with the finished video
   URL and optional `at` timestamps (e.g. `14:00,68:30`) for full-res stills.

## Local use

```bash
python deploy/live_desk.py --event auto --date 20261222 --minutes 170
python deploy/standby_card.py        # refresh standby frames (pip install pillow)
```
Serve the root (`python -m http.server`) and open `index.html`.

Data today. Better football tomorrow.
