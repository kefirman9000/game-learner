# Game Learner

An AI that teaches itself to play SNES, GBA, Game Boy, NES, Genesis and other
console games, plus the tools to record it, export it and stream it live.

It starts out mashing random buttons. Over millions of attempts it learns what
gets results, using PPO, a standard deep reinforcement learning method. You
watch it improve on a live dashboard, and every step of the way gets recorded.

---

## Install (Windows 10 / 11)

1. Download **GameLearner-Windows-*.zip** from the
   [latest release](https://github.com/kefirman9000/game-learner/releases/latest)
   and unzip it anywhere.
2. Double-click **`Install Game Learner.bat`**.
   - If you see "Windows protected your PC", click **More info → Run anyway**.
   - No administrator rights, restarts or BIOS changes are needed.
3. Wait. The first install takes 5–15 minutes and downloads about 500 MB
   (about 3 GB if you have an NVIDIA graphics card, for GPU training).
4. Open **Game Learner** from your Desktop or Start menu.

Everything runs natively on Windows. Setup puts the app, its own private copy
of Python and your games and runs in `%LOCALAPPDATA%\GameLearner`, and doesn't
touch any other Python you may have installed. You can delete the unzipped
download afterwards.

The emulator engine is [stable-retro](https://github.com/Farama-Foundation/stable-retro).
It has no official Windows release, so Game Learner builds its own Windows
version (GitHub builds and tests it on Windows for every release).

**To update:** when a new version is on GitHub, an **Update available** button
appears in the sidebar. Click it, then **Update now** in Settings. The app
downloads the newest code from
[github.com/kefirman9000/game-learner](https://github.com/kefirman9000/game-learner),
installs it and restarts in a few seconds. Your games, runs, recordings and
settings are kept, and training that's running keeps going. If the new version
fails to start, the previous one is restored automatically. (Running
`Install Game Learner.bat` from a fresh download also works, and repairs the
install.)

**Requirements:** 64-bit Windows 10 (version 1809 or newer) or Windows 11,
8 GB RAM or more, and about 5 GB free space. An NVIDIA GPU makes training several times faster, but it's
optional.

---

## Using it

### Games
Drag ROM files or `.zip` files onto the window, or click **Add ROMs**. Use dumps
of games you own.
- **Learns from score:** about 1,000 SNES / NES / Genesis / Master System /
  Game Boy games are supported out of the box. The AI sees the real in-game
  score. The ROM must be the exact version the engine expects (usually the
  original USA release).
- **Learns by exploring:** everything else, **including all GBA games**. With no
  score to read, the AI is rewarded for reaching screens it hasn't seen before.

### Play it yourself
Play any game with the keyboard or a **gamepad**, with sound. Use it to:
- **Save a starting point.** Get past the title screen and menus, then click
  **Save here**. The AI starts every attempt from that exact moment. This is
  important for exploring games, which otherwise start at power-on.
- **Record your own run**, or set the library cover image.

Keys: arrows = D-pad, **X** = A, **Z** = B, **S** = X, **A** = Y, **Q/W** = L/R,
**Enter** = Start, **Backspace** = Select.

### New training
Pick a game, starting point, goal (score / explore / both) and length. Choose
how many game copies to play at once; the app suggests a number for your PC.
Then choose what to record (below) and press **Start training**. You can close
the window: training keeps going in the background. Use **Stop & save** on the
Dashboard to stop cleanly, and **Continue training** later to pick up where it
left off.

### Dashboard
- Live view of the AI playing, plus a progress bar with time remaining.
- Score and attempt-length charts (hover for details).
- "Under the hood" charts: how decisive it's getting, how well it predicts its
  own score, and training speed.
- A journal of every milestone and new best.

### Watch the AI
Load any saved version of its "brain" (best so far, or any milestone: watching
the 250K version next to the 5M version is great), with game sound. A side
panel shows its top choices and how sure it is. Hit **Record** any time.

### Recordings & export
Everything is recorded as clean master footage plus game audio, so you can
re-export at any time with different settings:

| Export | Options |
|---|---|
| **Any clip** | MP4 / WebM / GIF · 1×–4× size · ½× slow-mo to 8× speed · trim start/end · overlays (score, buttons, progress label, "AI is thinking" panel, AI's-eye view) · game audio on/off |
| **Highlight reel** | All milestones back to back with title cards; optionally includes best-moment catches |
| **Training timelapse** | The whole learning process, sped up |
| **Charts** | PNG / SVG / PDF, light or dark |
| **Data** | Every attempt and training stat as CSV (opens in Excel / Google Sheets) |
| **AI brain** | The trained model at any milestone |
| **Full backup** | The whole run as one .zip |

Exports are copied to **Videos\Game Learner** automatically (change this in
Settings) and can also be downloaded in the app.

**What gets recorded during training** (chosen when you start):
- **Milestone videos:** one full attempt every 250K steps (adjustable).
- **Best-moment catches:** game copy #1's new personal bests, as they happen.
- **Training timelapse:** a frame every 100 decisions.
- **Live view** for the dashboard.

To save disk space, switch milestones and the timelapse off. Streaming (next)
doesn't need them.

### Go live (YouTube, Twitch, Kick, Facebook, any RTMP server)
Stream instead of (or as well as) recording. Nothing is saved to disk.
1. Choose what to stream:
   - **AI training:** game copy #1, sped up, beside a stats panel with the live
     learning curve. Silent, because training runs faster than real time.
   - **Watch / Play screen:** real time, with game audio.
2. Pick the site and paste your **stream key**.
   - YouTube: Studio → Create → Go live → Stream.
   - Twitch: Creator Dashboard → Settings → Stream.
3. Choose 480p / 720p / 1080p and 30 or 60 fps, tweak the layout, and press
   **Preview**, then **● Go live**.

Prefer OBS? Add a **Browser Source** with `http://localhost:8765/broadcast`
(1280×720) and press **Preview** in the app.

---

## Tips
- **Start simple.** Side-scrollers and platformers with a clear
  score show progress fastest. RPGs and racing games
  are much harder for this kind of AI.
- **Use a starting point** at the beginning of a level instead of the title
  screen.
- **Expect hours, not minutes.** Visible improvement usually shows within
  1–2M steps; real skill takes 10M+.
- **Don't train two runs at once.** Each one uses every CPU core.

## Troubleshooting
- **My antivirus flagged a file:** Game Learner contains no PowerShell or
  hidden scripts any more; the shortcuts run its own Python
  (`pythonw.exe windows\launcher.pyw`). If an antivirus still quarantines
  something, it's a false positive on an unsigned download. You can check every
  file on GitHub, and report it to your antivirus as a false positive.
- **"Engine didn't start":** Start menu → **Stop Game Learner engine**, then open
  it again. If it still fails, run `Install Game Learner.bat` again to repair.
- **My ROM shows "Learns by exploring" but the game is supported:** it's a
  different revision (e.g. "Rev 1") from the one the engine has data for. It
  still works, just by exploring.
- **Stream won't connect:** double-check the stream key, and on YouTube make
  sure live streaming is enabled for your account (the first time can take
  24 hours). The **Stream log** on the Go live page shows the server's reply.
- **Where are my files?** Exports go to `Videos\Game Learner`. Everything else
  is in `%LOCALAPPDATA%\GameLearner\app` (paste that into File Explorer's
  address bar); training runs are in its `runs` folder. The engine's log is
  `server.log` there.

## Uninstall
Start menu → Game Learner → **Uninstall Game Learner**. This removes the app and
everything inside it. Your exported files in `Videos\Game Learner` are kept.

---

<details><summary>For tinkerers: command line and how it works</summary>

The app is a normal Python project in `%LOCALAPPDATA%\GameLearner\app`:

```
cd %LOCALAPPDATA%\GameLearner\app
.venv\Scripts\python learner.py list
.venv\Scripts\python learner.py train "<game name>" --steps 10000000
.venv\Scripts\python learner.py gui
```

On Linux or macOS, `pip install -r requirements.txt` and run `python learner.py gui`.

- **Sees:** the screen shrunk to 84×84 grayscale, last 4 frames.
- **Acts:** every 4 frames, choosing from about 25 button combos for the
  console. Occasionally its previous input "sticks" for a frame, which keeps it
  from learning brittle frame-perfect tricks.
- **Learns:** PPO via Stable-Baselines3.
- **Explores:** each screen gets a rough fingerprint, and rarely seen
  fingerprints pay a bonus. An attempt ends if nothing new appears for 600
  decisions.

**Giving a custom game a real score:** edit `games/<Name>-<System>-Custom/`
`data.json` and `scenario.json` with the RAM address of the score (see the
stable-retro docs on game integration).
</details>
