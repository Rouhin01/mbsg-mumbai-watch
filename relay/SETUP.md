# Opti Relay — Android / Termux

YouTube blocks live streams to cloud machines ("Sign in to confirm you're not a bot").
Your phone's connection is not blocked. The relay runs on the phone, reads the
stream, and hands frames to the dashboard — either straight over loopback
(instant, nothing uploaded) or as a low-res frame on the public desk.

## One-time install (about 6 minutes)
1. Install **Termux from F-Droid** — https://f-droid.org/packages/com.termux/
   The Play Store build is abandoned and will fail.
2. Open Termux and paste this whole block:

```
pkg update -y && pkg install -y python ffmpeg
pip install -q yt-dlp
curl -sL https://raw.githubusercontent.com/Rouhin01/mbsg-mumbai-watch/main/relay/relay.py -o relay.py
termux-wake-lock
```
3. Turn off battery optimisation for Termux (Android Settings -> Apps -> Termux -> Battery -> Unrestricted).

## Every match
```
python relay.py --url "https://www.youtube.com/watch?v=YOUR_ISL_STREAM" --token ghp_yourtoken --every 60 --light
```
`--light` drops the 25 fps tier so the phone keeps up. Leave the window open.

## What you get
- `http://127.0.0.1:8080/latest.jpg` — fresh frame every 3 s. The dashboard picks
  this up automatically on the same phone: badge changes to **LIVE RELAY**.
- A 960 px frame uploaded every 60 s so the desk also works away from the phone.
- `relay-work/proof/` — 2 fps stills on the device, for pulling exact moments later.

## If the stream will not resolve
Check the URL is the live video, not the channel page. Try the Hindi feed as a
fallback. `--no-upload` keeps everything on the device if you do not want frames
on the public desk at all.

## Token
Fine grained token, repository access only `mbsg-mumbai-watch`, permission
Contents: Read and write. Revoke any token that has been pasted into a chat.

## Stop
Ctrl-C, or close Termux. The dashboard falls back to the data desk on its own
within three minutes.
