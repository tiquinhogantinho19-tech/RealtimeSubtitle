"""生成程序图标 app.ico（与托盘图标一致）"""
import sys
from pathlib import Path

from PySide6.QtGui import QGuiApplication

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import realtime_subtitle as rs  # noqa: E402

app = QGuiApplication(sys.argv)
out = Path(__file__).resolve().parent.parent / "app.ico"
pm = rs.make_icon().pixmap(256, 256)
ok = pm.save(str(out), "ICO")
print("icon:", out, ok)
sys.exit(0 if ok else 1)
