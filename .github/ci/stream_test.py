"""Streams for a while to a local .flv file (instead of YouTube) and checks it has video and
audio, and that the two tracks stay in sync with each other and with real time."""

import re
import subprocess
import sys
import tempfile
import time
import types
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))
from gamelearner import broadcast  # noqa: E402

out = Path(tempfile.mkdtemp()) / "stream_test.flv"
b = broadcast.Broadcaster()
b.start({"url": str(out), "key": "", "source": "session", "quality": "720p", "fps": 30},
        types.SimpleNamespace(current=None), None)
time.sleep(15)
streamed = time.time() - b.t0
status = b.status()
t = time.time()
b.stop()
print("status:", status, f"| stop took {time.time() - t:.2f}s")


def length(stream):
    err = subprocess.run([broadcast.ffmpeg_exe(), "-hide_banner", "-i", str(out), "-map", stream, "-f", "null", "-"],
                         capture_output=True, text=True).stderr
    found = re.findall(r"time=(\d+):(\d+):([\d.]+)", err)
    if not found:
        print(err)
        return 0.0
    h, m, s = found[-1]
    return int(h) * 3600 + int(m) * 60 + float(s)


v, a = length("0:v"), length("0:a")
print(f"video {v:.2f}s, audio {a:.2f}s, streamed {streamed:.2f}s")
if status.get("error") or not v or not a:
    sys.exit("STREAM FAILED")
if abs(v - a) > 0.15 or abs(v - streamed) > 0.5:
    sys.exit("STREAM OUT OF SYNC")
print("STREAM OK")
