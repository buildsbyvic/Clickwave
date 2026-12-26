<p align="center">
  <img src="assets/logo_256.png" width="128" alt="Clickwave logo">
</p>

<h1 align="center">Clickwave</h1>

<p align="center"><b>Clean, real-time click sounds for your keyboard and mouse - built for gamers and streamers.</b><br>
Windows 10/11 · free · no install</p>

<p align="center"><a href="https://github.com/buildsbyvic/Clickwave/releases/latest"><b>Download the latest version</b></a></p>

<p align="center"><img src="docs/play.png" width="780" alt="The Play page: live click waveform, CPS, keys and volume"></p>

---

## Why it exists

Streamers run noise suppression (NVIDIA Broadcast, RNNoise, noise gates) so their voice sounds clean - and those
filters erase key clicks, because a click is exactly the kind of sharp noise they're designed to remove. Turning the
filters off makes your mic sound bad.

Clickwave plays a click the instant you press a key, on its own clean audio path that OBS captures straight from Clickwave (or through a virtual cable), so
viewers hear your clicks again without your mic ever being involved.

## Features

<p align="center"><img src="docs/sounds.png" width="780" alt="The Sounds page: built-in clicks and the tuner"></p>

**Sounds**
- Nine built-in clicks made for Clickwave, from deep and thocky (*Butter*, *Thock*, *Marble*) to barely there (*Cloud*), plus the original *Classic*
- **Tuner:** thock, softness, length and pitch for any sound. Save the result as your own
- Every sound plays at the same loudness, so switching never blasts your ears
- **Record your own keyboard:** Clickwave finds every click, splits presses from key-ups, and lets you trim by hand
- Import **GD clickpacks**, **Mechvibes packs** or plain audio files, and share yours as a `.zip`
- **Real soft and hard clicks:** fast taps play a light press and a press after a pause plays a full one, each made as its own sound
- **Each key can have its own tone,** and you can set a separate sound, level and side per key

**Games**
- Give a profile its games: open one, and Clickwave switches to that profile and starts. Close it, and it stops
- Or only click while the game is in front

**Streaming**
- **"Can OBS hear you?"** checks your setup and tells you what to fix: missing, muted or doubled sources, an old OBS, the wrong device. It only reads, it never changes OBS
- **Sync test:** tap a key 10 times in OBS, click your character, and it tells you how late your clicks are and the exact
  Sync Offset to type into OBS
- App capture needs no virtual cable. Cable routing (VB-CABLE, Voicemeeter) is still there
- **OBS dock:** Clickwave's controls as a panel inside OBS. Turn it on under *Stream*, copy the link, then in OBS use
  *Docks > Custom Browser Docks*

  <img src="docs/dock.png" width="560" alt="The OBS dock: start and stop, profile, sound, waveform, CPS and volume">

- **Key overlay:** your keys and CPS as an OBS Browser source, with a drag-and-drop designer

**History**
- Every session with its CPS graph and clicks per key. It stays on your PC

<p align="center"><img src="docs/history.png" width="780" alt="The History page: clicks per day and a session's CPS graph"></p>

**The rest**
- About 10 ms engine latency (WASAPI device period), hotkeys that work in game, a CPS test, tray mode, light and dark

## Fair play

Clickwave is built to make it hard to fake a run by accident or on purpose:

- **Software-simulated input is ignored** (macros, bots, AutoHotkey, `SendInput`): no sound, no overlay key,
  no CPS. Hardware macro pads that send real key presses work normally.
- **No delay is possible.** There's no offset setting, and silence before a clip's attack is trimmed when a pack
  loads, so a pack can't hide a delay in its own files. (The sound then takes the audio engine's ~10 ms, see below.)
- **Previews never reach the stream.** Test buttons and pack previews play on your speakers only; the stream device
  test is limited to one click per second. (With app capture there is no separate stream device: OBS records everything
  Clickwave plays, previews included.)

Hotkeys still accept macro input (a Stream Deck toggling Clickwave isn't cheating).

**Limits, stated plainly:** Windows marks software-injected input, which is what Clickwave filters on. Input
injected by a hardware device or a kernel driver looks like a real keyboard and can't be told apart. Clickwave is
also only an audio source: how well clicks line up with your video depends on the sync offset in OBS. The sync test
measures the right one, but you set it in OBS yourself.

## FAQ

**Is this a clickbot?** No. It only reacts to real presses and never creates input. Geometry Dash bots don't touch
OS-level input, so Clickwave stays silent for them.

**Why does my antivirus warn about it?** Warnings on unsigned, PyInstaller-packaged apps that listen to the keyboard
are usually heuristic ("looks like a keylogger"), not a match against known malware. You can't take that on trust,
so check it: the SHA256 is attached to every release, GitHub's build attestation proves which commit and workflow
produced the file, and the whole source is here. Code signing is planned.

```
gh attestation verify Clickwave.exe -R buildsbyvic/Clickwave
```

(The exe is built by GitHub Actions; PyInstaller builds aren't bit-for-bit reproducible, so an exe you build yourself
will have a different hash.)

**Does it slow my input?** No. Clickwave only observes presses and passes them straight through; it never changes
them. Starting a click is done inside the input hook and costs well under a millisecond (about 0.4 ms measured per
press), and the audio engine itself runs at about 10 ms (the WASAPI device period; the figure doesn't include your
audio driver or OBS).

## Download & run

**[⬇ Download Clickwave.exe](https://github.com/buildsbyvic/Clickwave/releases/latest/download/Clickwave.exe)**
(latest version) - or browse all versions on the [Releases page](https://github.com/buildsbyvic/Clickwave/releases).

Run it - no installer. Settings and packs live in `%APPDATA%\Clickwave`. Clickwave can tell you when a new version
is out (*Settings*; it only asks GitHub for the latest version number, and you can turn it off).

> **Coming from version 4?** Your settings, sounds and profiles carry over, and a backup of the old settings is kept. If
> OBS captures the app directly, open that source once and pick `Clickwave.exe` again. Virtual cable setups need nothing.

> Windows SmartScreen or antivirus may warn about a new, unsigned app that listens to the keyboard (it has to, to
> click when you press a key). The full source is here to inspect, and you can build the exe yourself.

**OGG files** use Windows' Vorbis decoder from Microsoft's free *Web Media Extensions* (Microsoft Store) -
Clickwave tells you if it's missing.

## Build from source

Requires Python 3.10 to 3.13 on Windows (Qt 6.8 LTS doesn't support 3.14).

```bash
py -3.13 -m pip install -r requirements-dev.txt
py -3.13 clickwave.py                                  # run from source
py -3.13 -m unittest discover -s tests -t .            # run the tests
py -3.13 tests\smoke_launch.py                         # build the whole window without showing it
py -3.13 -m PyInstaller --noconfirm Clickwave.spec     # build dist\Clickwave.exe
```

`tools\make_sounds.py` (needs numpy) re-creates the built-in sounds and `tools\make_icon.py` the logo.

Two runtime packages, both pinned: `pynput` (key and mouse hooks) and `PySide6-Essentials` (Qt, the window). Audio output
(WASAPI / waveOut), decoding (Media Foundation), the tuner and the overlay server use only Python's standard library.

## Project layout

| Path | What's there |
|---|---|
| `clickwave/engine.py` | input hooks, fair-play filtering, hotkeys, spam dynamics, playback |
| `clickwave/wasapi.py`, `winmm.py`, `audio.py` | low-latency and compatibility output, device management |
| `clickwave/sounds.py`, `tuner.py` | sounds, importers, tuning and loudness matching |
| `clickwave/decode.py`, `ogg.py`, `slicer.py` | audio decoding, click detection for recordings |
| `clickwave/games.py`, `obs.py`, `history.py` | per-game switching, the OBS check, session history |
| `clickwave/overlay.py`, `dock.py` | OBS key overlay, OBS control dock (both local only) |
| `clickwave/ui/` | the window: `app.py` (controller), one `page_*.py` per page, the pop-up tools |

## Troubleshooting

- **No sound:** did you press *Start*? Volume above 0? If *Only click inside these games* is on, is the game in front?
  Use the play button next to the device in *Settings*.
- **OBS doesn't hear it:** open the *Stream* page. It checks each step and says what to fix.
- **A macro-remapped key doesn't click:** by design - see *Fair play*.
- Errors explain themselves; the log is under *Settings*.

## Reporting a problem

In Clickwave, open **Settings > Report a problem**. A short form opens on GitHub with your version and audio
setup already filled in (your Windows user name is hidden) - just describe what happened and submit.
Ideas are welcome too: [suggest a feature](https://github.com/buildsbyvic/Clickwave/issues/new?template=feature_request.yml).

## License

Copyright © 2026 buildsbyvic

Clickwave is free software: you can use, share and modify it under the terms of the
[GNU General Public License v3.0](LICENSE). Modified versions must stay open source under the same license and keep
this copyright notice.

Uses [Qt for Python](https://www.qt.io/qt-for-python) (LGPL v3), [pynput](https://github.com/moses-palmer/pynput) (LGPL v3)
and icons from [Lucide](https://lucide.dev) (ISC).
