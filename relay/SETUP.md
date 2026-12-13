# Opti Relay — laptop side of Opti Analyse

## Why this exists
YouTube refuses live streams to cloud machines ("Sign in to confirm you're not a bot").
Your home or office connection is not blocked. This agent runs there, pulls the
stream, and pushes one frame every few seconds into the Opti Analyse dashboard.

Tiers captured locally:
- live:  1 frame every 20 s, uploaded → becomes the dashboard picture
- proof: 2 frames per second, kept on disk for stills
- full:  25 frames per second, kept on disk for clip review

## Windows (5 minutes)
1. Install Python 3.11+ from python.org (tick "Add python to PATH").
2. Install ffmpeg: open PowerShell and run
   `winget install Gyan.FFmpeg`
3. Install the one dependency:
   `pip install yt-dlp`
4. Run it (replace the URL and token):
   `python relay.py --url "https://www.youtube.com/watch?v=BFg89hcudy4" --token ghp_yourtoken`

## macOS / Linux
```
brew install ffmpeg          # or: sudo apt install ffmpeg
pip install yt-dlp
python relay.py --url "https://www.youtube.com/watch?v=BFg89hcudy4" --token ghp_yourtoken
```

## Android (Termux, advanced)
```
pkg install python ffmpeg
pip install yt-dlp
python relay.py --url "..." --token "..."
```

## Token
Use a fine grained personal access token: Repository access = only
`mbsg-mumbai-watch`, Permission = Contents: Read and write.
Do not reuse a token that has been pasted into a chat. Revoke that one.

## What you should see
```
[17:34:02] resolved: Mumbai City vs East Bengal (live=True)
[17:34:02] live tier started
[17:34:02] proof tier started
[17:34:03] full tier started
[17:35:02] running 60s, uploaded 3, live frames 3
```
The dashboard badge switches from `LIVE · DATA DESK` to `LIVE RELAY` and the
match picture appears under the score.

## Notes
- Frames are ~960 px wide, watermarked by the dashboard, internal use only.
- `--no-upload` keeps everything local if you do not want frames leaving the laptop.
- Close the window to stop; the dashboard falls back to the data desk by itself.
- Disk: proof ~40 MB/hour, full ~250 MB/hour. Delete `relay-work` after the match.
