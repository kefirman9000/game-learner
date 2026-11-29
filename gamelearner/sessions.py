"""Interactive sessions shown in the app: watch the AI play, or play yourself.

One session at a time; it runs in a background thread of the app server and
publishes JPEG frames that the browser shows as a live video stream.
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import cv2
import numpy as np

from . import demos, games, media
from .recorder import ClipWriter, DEFAULT_REC, render


OUT_RATE = 48000


class AudioHub:
    """Fans game audio out to listeners (app speakers, live stream), resampled to 48 kHz."""

    def __init__(self):
        self.lock = threading.Lock()
        self.listeners: list = []

    def subscribe(self, max_seconds=1.5):
        from collections import deque
        q = deque(maxlen=int(max_seconds * OUT_RATE / 400) + 1)  # chunks are ~400 samples or more
        with self.lock:
            self.listeners.append(q)
        return q

    def unsubscribe(self, q):
        with self.lock:
            if q in self.listeners:
                self.listeners.remove(q)

    def publish(self, chunk: np.ndarray | None, rate: float | None):
        if chunk is None or not len(chunk) or not rate or not self.listeners:
            return
        n_out = max(1, int(round(len(chunk) * OUT_RATE / rate)))
        x = np.linspace(0, len(chunk) - 1, n_out)
        res = np.stack([np.interp(x, np.arange(len(chunk)), chunk[:, c]) for c in (0, 1)], 1)
        res = res.astype(np.int16)
        with self.lock:
            for q in self.listeners:
                q.append(res)


class Session:
    kind = "none"

    def __init__(self):
        self.lock = threading.Lock()
        self.jpeg: bytes | None = None
        self.frame_id = 0
        self.running = False
        self.error: str | None = None
        self.info: dict = {}
        self.recording: ClipWriter | None = None
        self.saved: list[str] = []
        self.speed = 1.0
        self.paused = False
        self.last_saved_run = None
        self.audio = AudioHub()
        self._thread = None

    # -- lifecycle
    def start(self):
        self.running = True
        self._thread = threading.Thread(target=self._safe_run, daemon=True)
        self._thread.start()

    def stop(self):
        self.running = False
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout=10)
        self.stop_recording()

    def _safe_run(self):
        try:
            self.run()
        except Exception as e:  # shown in the app
            import traceback
            traceback.print_exc()
            self.error = f"{type(e).__name__}: {e}"
        finally:
            self.running = False

    # -- frames
    def publish(self, frame_rgb: np.ndarray):
        ok, jpg = cv2.imencode(".jpg", cv2.cvtColor(frame_rgb, cv2.COLOR_RGB2BGR),
                               [cv2.IMWRITE_JPEG_QUALITY, 88])
        if ok:
            with self.lock:
                self.jpeg = jpg.tobytes()
                self.frame_id += 1

    # -- recording
    def recording_target(self) -> tuple[Path, str, dict]:
        raise NotImplementedError

    def start_recording(self):
        if self.recording is None:
            run, name, meta = self.recording_target()
            self.recording = ClipWriter(str(run), name, meta, {**DEFAULT_REC})

    def stop_recording(self) -> str:
        rec, self.recording = self.recording, None
        if rec is None or len(rec) < 5:
            return ""
        rec.meta["score"] = self.info.get("score", 0)
        rec.save()
        self.saved.append(rec.name)
        self.last_saved_run = Path(rec.run_dir).name
        return rec.name

    def status(self):
        return {"kind": self.kind, "running": self.running, "error": self.error,
                "info": self.info, "recording": self.recording is not None,
                "recorded_seconds": round(len(self.recording) / 30, 1) if self.recording else 0,
                "saved": self.saved[-5:], "paused": self.paused, "speed": self.speed}


class WatchSession(Session):
    """The trained AI plays; you watch (and can record)."""
    kind = "watch"

    def __init__(self, run: Path, model_name: str = "best", deterministic=False, speed=1.0):
        super().__init__()
        self.smart = model_name == "smartest"   # newest brain, mostly its top choice, refreshed as it trains
        if self.smart:
            model_name, deterministic = "latest", "mostly"
        self.run_dir, self.model_name, self.deterministic = Path(run), model_name, deterministic
        self.speed = speed
        self.cfg = json.loads((self.run_dir / "config.json").read_text())
        if self.cfg.get("campaign"):
            self.cfg["_cursor"] = {"i": 0}  # whole-game runs play their levels in order here
        self.attempt = 0

    def recording_target(self):
        stamp = time.strftime("%Y%m%d-%H%M%S")
        return self.run_dir, f"watch_{stamp}", {
            "kind": "watch", "steps": self.cfg.get("trained_steps", 0),
            "title": f"Watching the AI ({self.model_name} brain)"}

    def run(self):
        from stable_baselines3 import PPO
        from .train import AgentPlayer, pick_model
        path = pick_model(self.run_dir, self.model_name)
        self.info = {"status": "loading the AI...", "model": path.stem}
        model = PPO.load(path, device="cpu")
        loaded = path.stat().st_mtime
        while self.running:
            if self.smart:  # training saves a fresh brain every few minutes: pick it up between attempts
                try:
                    newest = pick_model(self.run_dir, "latest")
                    if newest.stat().st_mtime > loaded + 1:
                        model, path, loaded = PPO.load(newest, device="cpu"), newest, newest.stat().st_mtime
                except Exception:
                    pass  # keep playing with the brain it has
            self.attempt += 1
            player = AgentPlayer(self.cfg, model)
            try:
                while self.running:
                    if self.paused:
                        time.sleep(0.05)
                        continue
                    t0 = time.time()
                    frames, info, vision, done = player.step(self.deterministic)
                    info["label"] = f"{info['level']} · attempt {self.attempt}" if info.get("level") else f"attempt {self.attempt}"
                    self.info = {**info, "attempt": self.attempt, "model": "smartest" if self.smart else path.stem,
                                 "decisions": player.decisions}
                    if self.recording is not None:
                        for f in frames:
                            self.recording.add(f, info, vision)
                        self.recording.add_audio(player.last_audio, player.tap.audio_rate)
                        self.recording.fps = player.fps
                    if abs(self.speed - 1.0) < 1e-3:  # sped-up or slowed audio just sounds broken
                        self.audio.publish(player.last_audio, player.tap.audio_rate)
                    shown = render(frames[-1], info, {"score": True, "buttons": True, "steps": True,
                                                      "brain": False, "vision": False}, 2)
                    self.publish(shown)
                    delay = (4 / 60) / max(0.25, self.speed) - (time.time() - t0)
                    if delay > 0:
                        time.sleep(delay)
                    if done or player.decisions > self.cfg.get("max_steps", 4500) + 10:
                        break
            finally:
                player.close()


class PlaySession(Session):
    """You play with the keyboard (or a gamepad through the browser)."""
    kind = "play"

    def __init__(self, game: str, state: str | None):
        super().__init__()
        self.game, self.state = game, state
        self.held: set[str] = set()
        self.reset_flag = False
        self.save_requests: list[str] = []
        self.buttons: list = []
        self.demo_on = False                     # "Record for the AI"
        from . import radar
        self._radar = radar.supported(game)      # also save enemy positions with recordings
        self.demo: demos.DemoRecorder | None = None

    def recording_target(self):
        run = games.PROJECT_DIR / "runs" / f"You-playing-{self.game}"
        (run / "clips").mkdir(parents=True, exist_ok=True)
        cfgp = run / "config.json"
        if not cfgp.exists():
            cfgp.write_text(json.dumps({"game": self.game, "human": True, "n_envs": 1,
                                        "reward": "game", "trained_steps": 0}, indent=2))
        stamp = time.strftime("%Y%m%d-%H%M%S")
        return run, f"you_{stamp}", {"kind": "human", "steps": 0, "title": "You playing"}

    def set_input(self, held):
        self.held = set(held)

    def request_save(self, name):
        self.save_requests.append(name)

    def set_demo(self, on: bool):
        self.demo_on = bool(on)

    def status(self):
        out = super().status()
        out["demo"] = self.demo_on
        out["demo_seconds"] = round(self.demo.seconds, 1) if self.demo else 0
        out["demo_total_seconds"] = demos.summary(self.game)["seconds"] + \
            (round(len(self.demo.frames) * demos.FRAME_SKIP / 60, 1) if self.demo else 0)
        return out

    def _demo_tick(self, obs, mask, marks=None):
        if self.demo_on and self.demo is None:
            self.demo = demos.DemoRecorder(self.game, self.state, self.buttons)
        elif not self.demo_on and self.demo is not None:
            self.demo.flush()
            self.demo = None
        if self.demo is not None and not self.paused:
            self.demo.add(obs, mask, marks)

    def run(self):
        env = games.make_base_env(self.game, self.state)
        try:
            raw = env.unwrapped
            self.buttons = list(raw.buttons)
            try:
                rate = float(raw.em.get_audio_rate())
                fps = float(raw.em.get_screen_rate()) / 2
            except Exception:
                rate, fps = None, 30.0
            obs, _ = env.reset()
            score = 0.0
            n = 0
            while self.running:
                t0 = time.time()
                if self.reset_flag:
                    self.reset_flag = False
                    obs, _ = env.reset()
                    score = 0.0
                    if self.demo:
                        self.demo.new_attempt()
                while self.save_requests:
                    name = self.save_requests.pop(0)
                    games.save_state(self.game, name, raw.em.get_state())
                    self.info["saved_state"] = name
                    self.info["saved_at"] = time.time()
                if self.paused:
                    time.sleep(0.05)
                    continue
                mask = np.array([1 if (b and b in self.held) else 0 for b in self.buttons], np.int8)
                shown = obs  # the screen you reacted to when pressing these buttons
                marks = None
                if self.demo_on and self._radar:
                    from . import radar
                    marks = radar.boxes(self.game, env.unwrapped.data.memory)
                obs, rew, term, trunc, _ = env.step(mask)
                self._demo_tick(shown, mask, marks)
                score += float(rew)
                chunk = None
                if rate:
                    try:
                        chunk = np.array(raw.em.get_audio(), dtype=np.int16).reshape(-1, 2)
                    except Exception:
                        rate = None
                if abs(self.speed - 1.0) < 1e-3:
                    self.audio.publish(chunk, rate)
                if self.recording is not None:
                    self.recording.fps = fps
                    self.recording.add_audio(chunk, rate)
                n += 1
                pressed = "+".join(b for b in self.buttons if b and b in self.held) or "-"
                info = {"score": round(score, 2), "action": pressed, "label": "you"}
                self.info.update(info)
                if self.recording is not None and n % 2 == 0:
                    self.recording.add(obs.copy(), info)
                if n % 2 == 0:
                    self.publish(media.upscale(obs))
                if term or trunc:
                    obs, _ = env.reset()
                    score = 0.0
                    if self.demo:
                        self.demo.new_attempt()
                delay = (1 / 60) / max(0.25, self.speed) - (time.time() - t0)
                if delay > 0:
                    time.sleep(delay)
        finally:
            if self.demo is not None:
                self.demo.flush()
                self.demo = None
            env.close()
            del env
            import gc
            gc.collect()


class SessionManager:
    def __init__(self):
        self.current: Session | None = None
        self.lock = threading.Lock()

    def replace(self, sess: Session):
        with self.lock:
            if self.current:
                self.current.stop()
            self.current = sess
            sess.start()
        return sess

    def stop(self):
        with self.lock:
            if self.current:
                self.current.stop()
            self.current = None

    def status(self):
        s = self.current
        return s.status() if s else {"kind": "none", "running": False}
