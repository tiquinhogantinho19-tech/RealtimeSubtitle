"""Headless test: play test wavs through speakers, capture via loopback, print recognized text."""
import sys, time, winsound, wave
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from PySide6.QtCore import QCoreApplication, QTimer
import realtime_subtitle as rs

app = QCoreApplication(sys.argv)
w = rs.AsrWorker("loopback", "auto")
t0 = time.time()
w.status.connect(lambda s: print(f"[{time.time()-t0:5.1f}] STATUS {s}", flush=True))
w.partial.connect(lambda s: print(f"[{time.time()-t0:5.1f}] partial {s}", flush=True))
w.final.connect(lambda s: print(f"[{time.time()-t0:5.1f}] FINAL   {s}", flush=True))
w.start()

wavs = sorted((Path(rs.find_models()[1]).parent / "test_wavs").glob("*.wav"))
wavs = [p for p in wavs if p.name.startswith(("zh", "en"))]
queue = list(wavs)

def play_next():
    if not queue:
        QTimer.singleShot(2500, lambda: (w.stop(), app.quit()))
        return
    p = queue.pop(0)
    with wave.open(str(p)) as f:
        dur = f.getnframes() / f.getframerate()
    print(f"[{time.time()-t0:5.1f}] >>> playing {p.name} ({dur:.1f}s)", flush=True)
    winsound.PlaySound(str(p), winsound.SND_FILENAME | winsound.SND_ASYNC)
    QTimer.singleShot(int(dur * 1000) + 1500, play_next)

QTimer.singleShot(4000, play_next)
app.exec()
w.wait(2000)
import os; os._exit(0)
