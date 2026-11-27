"""Streams for a few seconds to a local .flv file (instead of YouTube) and checks it has video and audio."""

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
time.sleep(6)
status = b.status()
b.stop()
print("status:", status)
probe = subprocess.run([broadcast.ffmpeg_exe(), "-hide_banner", "-i", str(out)], capture_output=True, text=True).stderr
print(probe)
if status.get("error") or "Video:" not in probe or "Audio:" not in probe:
    sys.exit("STREAM FAILED")
print("STREAM OK")
