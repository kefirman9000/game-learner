"""Go live: stream the AI to YouTube, Twitch, or any RTMP server (or into OBS).

The broadcaster builds a 16:9 "broadcast" picture: the game on the left and a
stats panel on the right (steps, scores, a live score chart, what the AI is
pressing). It sends that to ffmpeg at a steady frame rate. Nothing is saved
to disk, so streaming costs no storage.

Sources:
  training - game copy #1 of the run that's training (shown sped up: training
             runs faster than real time, so the stream samples it)
  session  - whatever the Watch or Play screen is running
"""

from __future__ import annotations

import json
import shutil
import subprocess
import threading
import time
from collections import deque
from pathlib import Path

import cv2
import numpy as np

from . import media

PLATFORMS = {
    "youtube": ("YouTube", "rtmp://a.rtmp.youtube.com/live2"),
    "twitch": ("Twitch", "rtmp://live.twitch.tv/app"),
    "kick": ("Kick", ""),  # Kick shows each streamer their own server URL
    "facebook": ("Facebook", "rtmps://live-api-s.facebook.com:443/rtmp"),
    "custom": ("Custom server", ""),
}
QUALITY = {
    "480p": (854, 480, "1500k"),
    "720p": (1280, 720, "3000k"),
    "1080p": (1920, 1080, "5000k"),
}

BG = (18, 19, 21)
PANEL = (27, 28, 31)
INK = (239, 239, 239)
INK2 = (160, 164, 170)
BLUE = (51, 140, 237)
DOT = (23, 87, 172)
GREEN = (43, 189, 69)
RED = (235, 70, 71)


def ffmpeg_exe() -> str:
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


class Broadcaster:
    def __init__(self):
        self.lock = threading.Lock()
        self.proc: subprocess.Popen | None = None
        self.running = False
        self.cfg: dict = {}
        self.started = 0.0
        self.frames_sent = 0
        self.error: str | None = None
        self.log: deque[str] = deque(maxlen=40)
        self.preview: bytes | None = None
        self.preview_id = 0
        self._game_frame: np.ndarray | None = None
        self._side: dict = {}
        self._chart: list[float] = []
        self._threads: list[threading.Thread] = []
        self.run_dir: Path | None = None
        self.sessions = None
        self.size = QUALITY["720p"][:2]
        self.audio_sock = None  # local socket ffmpeg reads game audio from
        self.t0 = 0.0
        self.clock = threading.Event()

    # ------------------------------------------------------------ control
    def start(self, cfg: dict, sessions, run_dir: Path | None, to_server=True):
        self.stop()
        self.cfg = dict(cfg)
        self.sessions, self.run_dir = sessions, run_dir
        self.error, self.frames_sent, self.started = None, 0, time.time()
        self._game_frame, self._side, self._chart = None, {}, []
        self.log.clear()
        self.running = True
        # video and audio are both timed from the moment ffmpeg takes the first frame
        self.t0 = time.time()
        self.clock = threading.Event()
        w, h, rate = QUALITY.get(cfg.get("quality", "720p"), QUALITY["720p"])
        self.size = (w, h)
        if run_dir and cfg.get("source") == "training":
            (run_dir / "STREAMING").write_text("1")  # ask game copy #1 for a faster live feed
        if to_server:
            import socket
            url = cfg["url"].rstrip("/")
            key = cfg.get("key", "").strip()
            target = f"{url}/{key}" if key else url
            fps = int(cfg.get("fps", 30))
            # game audio goes to ffmpeg over a socket only this PC can reach (named pipes from
            # os.mkfifo don't exist on Windows); silence fills any gaps
            self.audio_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            self.audio_sock.bind(("127.0.0.1", 0))
            self.audio_sock.listen(1)
            audio_in = f"tcp://127.0.0.1:{self.audio_sock.getsockname()[1]}"
            cmd = [ffmpeg_exe(), "-hide_banner", "-loglevel", "warning",
                   "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-r", str(fps),
                   "-thread_queue_size", "64", "-i", "-",
                   "-f", "s16le", "-ar", "48000", "-ac", "2", "-thread_queue_size", "1024", "-i", audio_in,
                   "-c:v", "libx264", "-preset", "veryfast", "-tune", "zerolatency",
                   "-b:v", rate, "-maxrate", rate, "-bufsize", str(int(rate[:-1]) * 2) + "k",
                   "-pix_fmt", "yuv420p", "-g", str(fps * 2), "-keyint_min", str(fps * 2),
                   "-c:a", "aac", "-b:a", "160k", "-ar", "48000",
                   "-f", "flv", target]
            self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE,
                                         stdout=subprocess.DEVNULL)
            for fn in (self._read_log, self._audio_loop):
                t = threading.Thread(target=fn, daemon=True)
                t.start()
                self._threads.append(t)
        for fn in (self._feed_loop, self._send_loop):
            t = threading.Thread(target=fn, daemon=True)
            t.start()
            self._threads.append(t)

    def switch(self, source: str, run_dir: Path | None):
        """Change the source while streaming; the feed and audio loops pick it up on their next pass."""
        if self.run_dir is not None:
            try:
                (self.run_dir / "STREAMING").unlink()
            except OSError:
                pass
        self._game_frame, self._chart = None, []
        self._side = {}
        self.run_dir = run_dir
        if run_dir and source == "training":
            (run_dir / "STREAMING").write_text("1")
        self.cfg["source"] = source

    def stop(self):
        self.running = False
        if self.run_dir is not None:
            try:
                (self.run_dir / "STREAMING").unlink()
            except OSError:
                pass
        p, self.proc = self.proc, None
        sock, self.audio_sock = self.audio_sock, None
        if sock:  # unblocks the audio thread right away
            try:
                sock.close()
            except OSError:
                pass
        if p:
            try:
                p.stdin.close()
            except OSError:
                pass
            try:
                p.wait(timeout=2)  # lets ffmpeg send the end of the stream cleanly
            except subprocess.TimeoutExpired:
                p.kill()
        deadline = time.time() + 2
        for t in self._threads:
            t.join(timeout=max(0.05, deadline - time.time()))
        self._threads = []

    def status(self):
        alive = self.proc is not None and self.proc.poll() is None
        return {
            "live": self.running and (alive or self.proc is None),
            "to_server": self.proc is not None or (self.running and self.cfg.get("url")),
            "seconds": int(time.time() - self.started) if self.running else 0,
            "frames": self.frames_sent, "error": self.error, "log": list(self.log)[-8:],
            "source": self.cfg.get("source"), "platform": self.cfg.get("platform"),
            "quality": self.cfg.get("quality"),
        }

    # ------------------------------------------------------------ inputs
    def _read_log(self):
        p = self.proc
        for raw in iter(p.stderr.readline, b""):
            line = raw.decode(errors="replace").strip()
            if line:
                self.log.append(line)
        p.wait()
        if self.running:
            last = " / ".join(list(self.log)[-3:])
            self.error = ("The streaming server closed the connection. Check the stream key and that "
                          "live streaming is enabled on your account. " + (f"({last})" if last else ""))
            self.running = False

    def _audio_loop(self):
        """Feed 48 kHz stereo to ffmpeg in real time: session audio when there is some, else silence."""
        import socket
        listener, conn = self.audio_sock, None
        if listener is None:
            return
        listener.settimeout(0.5)
        while self.running and conn is None:  # wait for ffmpeg to connect
            try:
                conn, _ = listener.accept()
            except socket.timeout:
                if self.proc is not None and self.proc.poll() is not None:
                    return  # ffmpeg gave up (bad URL/key); _read_log reports why
            except OSError:
                return
        if conn is None:
            return
        conn.settimeout(None)
        conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        while self.running and not self.clock.wait(0.2):  # start with the video's clock
            pass
        hub_q, hub_session = None, None
        rate = 48000
        pending = np.zeros((0, 2), np.int16)
        sent = 0  # samples, counted on the same clock as the video
        try:
            while self.running:
                s = self.sessions.current if (self.sessions and self.cfg.get("source") == "session") else None
                if s is not hub_session:
                    if hub_session is not None and hub_q is not None:
                        hub_session.audio.unsubscribe(hub_q)
                    hub_session, hub_q = s, (s.audio.subscribe() if s else None)
                while hub_q:
                    pending = np.concatenate([pending, hub_q.popleft()])
                if len(pending) > rate // 8:  # never let game sound lag the picture by more than ~0.1 s
                    pending = pending[-rate // 20:]
                need = int((time.time() - self.t0 + 0.02) * rate) - sent
                if need <= 0:
                    time.sleep(0.005)
                    continue
                out = pending[:need]
                pending = pending[need:]
                if len(out) < need:  # nothing playing (or the game is slower than real time): silence
                    out = np.concatenate([out, np.zeros((need - len(out), 2), np.int16)])
                conn.sendall(out.tobytes())
                sent += need
                time.sleep(0.01)
        except (OSError, ValueError):
            pass
        finally:
            if hub_session is not None and hub_q is not None:
                hub_session.audio.unsubscribe(hub_q)
            try:
                conn.close()
            except OSError:
                pass

    def _feed_loop(self):
        """Collect the latest game frame and stats from the chosen source."""
        last_stats = 0.0
        while self.running:
            src = self.cfg.get("source")
            if src == "training" and self.run_dir:
                live = self.run_dir / "live.jpg"
                try:
                    img = cv2.imread(str(live))
                    if img is not None:
                        self._game_frame = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
                    lj = json.loads((self.run_dir / "live.json").read_text())
                    self._side.update(score=lj.get("score"), action=lj.get("action"), screens=lj.get("screens"),
                                      solving=bool(lj.get("solving")) and time.time() - lj.get("t", 0) < 5)
                except (OSError, json.JSONDecodeError, cv2.error):
                    pass
                if time.time() - last_stats > 5:
                    last_stats = time.time()
                    self._load_run_stats()
            else:
                s = self.sessions.current
                if s and s.jpeg:
                    with s.lock:
                        data = s.jpeg
                    img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
                    if img is not None:
                        self._game_frame = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
                    info = s.info or {}
                    game = getattr(s, "game", None) or getattr(s, "cfg", {}).get("game")
                    self._side.update(game=game, score=info.get("score"), action=info.get("action"),
                                      screens=info.get("screens"), probs=info.get("probs"),
                                      attempt=info.get("attempt"), mode=s.kind)
                    if s.kind == "watch" and time.time() - last_stats > 5:
                        last_stats = time.time()
                        self.run_dir = s.run_dir
                        self._load_run_stats()
            time.sleep(1 / 30)

    def _load_run_stats(self):
        try:
            st = json.loads((self.run_dir / "status.json").read_text())
            cfg = json.loads((self.run_dir / "config.json").read_text())
        except (OSError, json.JSONDecodeError):
            return
        rows = media.read_episodes(str(self.run_dir))
        n_envs = cfg.get("n_envs", 1) or 1
        y = [r["game_score"] if cfg.get("reward") == "game" or any(rr["game_score"] for rr in rows[-50:])
             else r["unique_screens"] for r in rows]
        window = max(5, len(y) // 25)
        self._chart = list(media._rolling(np.array(y, float), window)[:: max(1, len(y) // 300)]) if y else []
        recent = y[-50:]
        self._side.update(
            game=cfg.get("game"), steps=max(st.get("steps") or 0, cfg.get("trained_steps", 0)),
            target=st.get("target") or cfg.get("target_steps"), attempts=len(rows),
            best=cfg.get("best_score"), avg=(sum(recent) / len(recent)) if recent else None,
            rate=st.get("steps_per_sec"), state=st.get("state"),
            chart_label="score" if cfg.get("reward") == "game" else "new screens",
            total_steps_x=(rows[-1]["steps"] * n_envs) if rows else 0)

    # ------------------------------------------------------------ output
    def _send_loop(self):
        fps = int(self.cfg.get("fps", 30))
        period = 1 / fps
        nxt = time.time()
        last_preview = 0.0
        sent = 0
        while self.running:
            frame = self.compose()
            # ffmpeg times video by frame count, so if drawing fell behind, repeat this frame
            # to keep the video clock on real time (otherwise it slowly drifts from the audio)
            due = int((time.time() - self.t0) * fps) + 1 if self.clock.is_set() else 1
            n = min(max(1, due - sent), fps)  # catch up gradually (at most a second's worth per pass)
            if self.proc:
                try:
                    data = frame.tobytes()
                    for _ in range(n):
                        self.proc.stdin.write(data)
                    if not self.clock.is_set():  # ffmpeg is up and reading: start the shared clock now
                        self.t0 = time.time() - 1 / fps
                        self.clock.set()
                except (BrokenPipeError, OSError, ValueError):
                    if self.running:
                        self.error = self.error or "Lost the connection to the streaming server."
                    self.running = False
                    break
            sent += n
            self.frames_sent += n
            now = time.time()
            if now - last_preview > 0.1:
                last_preview = now
                ok, jpg = cv2.imencode(".jpg", cv2.cvtColor(frame, cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, 80])
                if ok:
                    self.preview = jpg.tobytes()
                    self.preview_id += 1
            nxt += period
            delay = nxt - time.time()
            if delay > 0:
                time.sleep(delay)
            else:
                nxt = time.time()  # fell behind; don't try to catch up

    def compose(self) -> np.ndarray:
        """Draw one broadcast frame (RGB, stream resolution)."""
        W, H = self.size
        k = H / 720
        img = np.full((H, W, 3), BG, np.uint8)
        panel = self.cfg.get("panel", True)
        gw = int(W * (0.68 if panel else 1.0))
        g = self._game_frame
        if g is not None:
            s = min((gw - 40 * k) / g.shape[1], (H - 40 * k) / g.shape[0])
            nw, nh = int(g.shape[1] * s), int(g.shape[0] * s)
            gi = cv2.resize(g, (nw, nh), interpolation=cv2.INTER_NEAREST)
            x0, y0 = (gw - nw) // 2, (H - nh) // 2
            img[y0:y0 + nh, x0:x0 + nw] = gi
        else:
            _text(img, "Waiting for the game...", (int(gw / 2 - 150 * k), H // 2), 0.9 * k, INK2)
        if self.cfg.get("badge", True):
            _pill(img, int(20 * k), int(20 * k), "LIVE", RED, k)
            label = ("AI SOLVING" if self._side.get("solving") else "AI TRAINING") if self.cfg.get("source") == "training" else \
                ("YOU PLAYING" if self._side.get("mode") == "play" else "AI PLAYING")
            _pill(img, int(92 * k), int(20 * k), label, (60, 62, 68), k)
        if panel:
            self._draw_panel(img, gw, W, H, k)
        return img

    def _draw_panel(self, img, x0, W, H, k):
        img[:, x0:] = PANEL
        x = x0 + int(28 * k)
        pw = W - x - int(28 * k)
        y = int(56 * k)
        side = self._side
        title = self.cfg.get("title") or _pretty(side.get("game") or "")
        _text(img, title[:28], (x, y), 0.95 * k, INK, 2)
        y += int(30 * k)
        sub = self.cfg.get("subtitle") or ("Playing it myself" if side.get("mode") == "play"
                                           else "Searching for a way through" if side.get("solving")
                                           else "An AI teaching itself to play")
        _text(img, sub[:40], (x, y), 0.5 * k, INK2)
        y += int(42 * k)
        rows = []
        if side.get("steps") is not None and self.cfg.get("source") == "training":
            pct = (side["steps"] / side["target"] * 100) if side.get("target") else None
            rows.append(("Training steps", media.human_steps(int(side["steps"])) + (f"  ({pct:.0f}%)" if pct else "")))
            rows.append(("Attempts so far", f"{side.get('attempts', 0):,}"))
        if side.get("attempt") is not None:
            rows.append(("Attempt", str(side["attempt"])))
        if side.get("score") is not None:
            rows.append(("Furthest reached" if side.get("solving") else "Score right now", f"{side['score']:g}"))
        if side.get("screens"):
            rows.append(("New screens found", str(side["screens"])))
        if side.get("best") is not None:
            rows.append(("Best recorded score", f"{side['best']:g}"))
        if side.get("avg") is not None:
            rows.append((f"Recent average {side.get('chart_label', 'score')}", f"{side['avg']:.0f}"))
        for lbl, val in rows:
            _text(img, lbl, (x, y), 0.48 * k, INK2)
            _text(img, val, (x + pw - _tw(val, 0.62 * k, 2), y), 0.62 * k, INK, 2)
            y += int(34 * k)
        if side.get("action"):
            y += int(6 * k)
            _text(img, "Pressing", (x, y), 0.48 * k, INK2)
            _text(img, str(side["action"])[:22], (x + pw - _tw(str(side["action"])[:22], 0.62 * k, 2), y), 0.62 * k, BLUE, 2)
            y += int(34 * k)
        probs = side.get("probs") if self.cfg.get("thinking", True) else None
        if probs:
            y += int(8 * k)
            _text(img, "AI is thinking", (x, y), 0.48 * k, INK2)
            y += int(14 * k)
            for name, p in probs[:4]:
                y += int(22 * k)
                _text(img, name[:16], (x, y), 0.45 * k, INK)
                bx = x + int(130 * k)
                bw = pw - int(130 * k) - int(44 * k)
                cv2.rectangle(img, (bx, y - int(9 * k)), (bx + bw, y - int(1 * k)), (55, 57, 62), -1)
                cv2.rectangle(img, (bx, y - int(9 * k)), (bx + max(1, int(bw * p)), y - int(1 * k)), BLUE, -1)
                _text(img, f"{p * 100:.0f}%", (x + pw - int(36 * k), y), 0.42 * k, INK2)
            y += int(10 * k)
        if self.cfg.get("chart", True) and len(self._chart) > 2:
            ch_top = max(y + int(30 * k), H - int(230 * k))
            ch_h = H - ch_top - int(40 * k)
            if ch_h > 60 * k:
                _text(img, f"Learning curve (average {side.get('chart_label', 'score')})", (x, ch_top - int(10 * k)), 0.48 * k, INK2)
                ys = np.array(self._chart, float)
                lo, hi = min(0.0, ys.min()), ys.max() if ys.max() > ys.min() else ys.min() + 1
                pts = np.stack([x + np.linspace(0, pw, len(ys)),
                                ch_top + int(10 * k) + (1 - (ys - lo) / (hi - lo)) * (ch_h - int(10 * k))], 1).astype(np.int32)
                cv2.line(img, (x, ch_top + ch_h), (x + pw, ch_top + ch_h), (55, 57, 62), 1)
                cv2.polylines(img, [pts], False, BLUE, max(2, int(2 * k)), cv2.LINE_AA)
                _text(img, f"{hi:.0f}", (x, ch_top + int(22 * k)), 0.4 * k, INK2)


def _text(img, s, org, scale, color, thick=1):
    cv2.putText(img, s, (int(org[0]), int(org[1])), cv2.FONT_HERSHEY_SIMPLEX, scale, color, thick, cv2.LINE_AA)


def _tw(s, scale, thick=1):
    return cv2.getTextSize(s, cv2.FONT_HERSHEY_SIMPLEX, scale, thick)[0][0]


def _pill(img, x, y, text, color, k):
    w = _tw(text, 0.5 * k, 2) + int(20 * k)
    h = int(28 * k)
    cv2.rectangle(img, (x, y), (x + w, y + h), color, -1)
    _text(img, text, (x + int(10 * k), y + int(19 * k)), 0.5 * k, (255, 255, 255), 2)


def _pretty(game):
    import re
    base = re.sub(r"-v\d+$", "", game)
    base = re.sub(r"-Custom$", "", base)
    name = base.rsplit("-", 1)[0]
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", name)
