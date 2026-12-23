"""Automated UI, Win32 no-activate, Z-order, UIPI drag, resize, and settings regression tests."""
import ctypes
import sys
from pathlib import Path

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication, QWidget

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import realtime_subtitle as rs  # noqa: E402


def _send_mouse(widget, typ, local_pt, global_pt, btn, btns):
    ev = QMouseEvent(typ, QPointF(local_pt), QPointF(global_pt), btn, btns, Qt.NoModifier)
    QApplication.sendEvent(widget, ev)


def run_all():
    app = QApplication(sys.argv)
    orig_qs = rs.QSettings
    test_org = "RealtimeSubtitle_UnitTest"
    rs.QSettings = lambda *a: orig_qs(test_org, test_org)
    test_s = orig_qs(test_org, test_org)
    test_s.clear()
    test_s.setValue("language", "auto")
    rs.SubtitleWindow.start_worker = lambda self: None

    try:
        # 1. Default language migration to zh_en + Win32 no-activate styles
        w = rs.SubtitleWindow()
        w.setGeometry(300, 400, 640, 140)
        w.show()
        assert w.language == "zh_en", f"Expected zh_en, got {w.language}"

        u = ctypes.windll.user32
        hw = int(w.winId())
        ex = u.GetWindowLongW(hw, rs._GWL_EXSTYLE)
        assert (ex & rs._WS_EX_NOACTIVATE) and (ex & rs._WS_EX_TOPMOST) and (ex & rs._WS_EX_TOOLWINDOW)
        assert u.SendMessageW(hw, rs._WM_MOUSEACTIVATE, 0, 0) == rs._MA_NOACTIVATE

        # 2. Lock / unlock preserves HWND and WS_EX_NOACTIVATE
        w.set_locked(True)
        assert int(w.winId()) == hw
        assert (u.GetWindowLongW(hw, rs._GWL_EXSTYLE) & rs._WS_EX_TRANSPARENT) != 0
        assert not w.btn_settings.isVisible()
        w.set_locked(False)
        assert (u.GetWindowLongW(hw, rs._GWL_EXSTYLE) & rs._WS_EX_TRANSPARENT) == 0
        assert w.btn_settings.isVisible()

        # 3. Eight-direction hit test & cursors
        assert w._hit_edges(QPoint(2, 70)) == rs._EDGE_L
        assert w._hit_edges(QPoint(638, 70)) == rs._EDGE_R
        assert w._hit_edges(QPoint(320, 2)) == rs._EDGE_T
        assert w._hit_edges(QPoint(320, 138)) == rs._EDGE_B
        assert w._hit_edges(QPoint(2, 2)) == (rs._EDGE_L | rs._EDGE_T)
        assert w._hit_edges(QPoint(638, 138)) == (rs._EDGE_R | rs._EDGE_B)
        assert w._hit_edges(QPoint(320, 70)) == 0
        assert w._cursor_for_edges(rs._EDGE_L | rs._EDGE_T) == Qt.SizeFDiagCursor
        assert w._cursor_for_edges(rs._EDGE_R | rs._EDGE_T) == Qt.SizeBDiagCursor

        # 4. Appearance settings panel + no-activate + persistence
        w.lines.append("上一句字幕")
        w.partial_text = "当前实时字幕"
        w.refresh()
        w.btn_settings.click()
        sp = w.settings_panel
        assert sp.isVisible()
        hsp = int(sp.winId())
        assert u.SendMessageW(hsp, rs._WM_MOUSEACTIVATE, 0, 0) == rs._MA_NOACTIVATE
        sp.bg_picker._pick_preset("#0F1E36")
        sp.text_picker._pick_preset("#FFE066")
        sp.alpha_slider.setValue(75)
        sp.size_slider.setValue(32)
        sp.chk_prev.setChecked(False)
        assert w.bg_color.name().lower() == "#0f1e36"
        assert w.text_color.name().lower() == "#ffe066"
        assert w.font_size == 32
        assert not w.show_prev and not w.prev_label.isVisible()
        sp.chk_prev.setChecked(True)
        assert w.show_prev and w.prev_label.isVisible()
        sp.close_panel()

        # 5. Simulated UIPI (GetAsyncKeyState == 0): drag, resize, slider still work
        orig_u32 = rs._user32

        class _FakeUser32:
            def __getattr__(self, name):
                if name == "GetAsyncKeyState":
                    return lambda vk: 0
                return getattr(orig_u32, name)

        rs._user32 = _FakeUser32()
        try:
            w.setGeometry(300, 400, 500, 120)
            _send_mouse(w, QEvent.MouseButtonPress, QPoint(250, 60), QPoint(550, 460), Qt.LeftButton, Qt.LeftButton)
            _send_mouse(w, QEvent.MouseMove, QPoint(250, 60), QPoint(620, 490), Qt.NoButton, Qt.LeftButton)
            assert (w.x(), w.y()) == (370, 430), f"UIPI move failed: {(w.x(), w.y())}"
            _send_mouse(w, QEvent.MouseButtonRelease, QPoint(250, 60), QPoint(620, 490), Qt.LeftButton, Qt.NoButton)

            w.setGeometry(300, 400, 500, 120)
            _send_mouse(w, QEvent.MouseButtonPress, QPoint(496, 116), QPoint(796, 516), Qt.LeftButton, Qt.LeftButton)
            _send_mouse(w, QEvent.MouseMove, QPoint(496, 116), QPoint(866, 556), Qt.NoButton, Qt.LeftButton)
            assert (w.width(), w.height()) == (570, 160), f"UIPI resize failed: {(w.width(), w.height())}"
            _send_mouse(w, QEvent.MouseButtonRelease, QPoint(566, 156), QPoint(866, 556), Qt.LeftButton, Qt.NoButton)
        finally:
            rs._user32 = orig_u32

        # 6. Topmost Z-order beats competing WS_EX_TOPMOST window
        comp = QWidget()
        comp.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool | Qt.WindowDoesNotAcceptFocus)
        comp.setGeometry(200, 200, 300, 200)
        comp.show()
        hc = int(comp.winId())
        u.SetWindowPos(hc, rs._HWND_TOPMOST, 0, 0, 0, 0, rs._SWP_NOMOVE | rs._SWP_NOSIZE | rs._SWP_NOACTIVATE)
        w._ensure_topmost()
        order = []
        p = u.GetTopWindow(None)
        while p:
            if p in (hw, hc):
                order.append(p)
            p = u.GetWindow(p, 2)
        assert order[0] == hw, f"Subtitle did not stay above competing topmost window: {order}"
        comp.close()

        # 7. Screen clamp & reset position
        v = w._virtual_desktop_rect()
        w.move(500, v.bottom() + 400)
        w._clamp_into_screen()
        assert w.y() <= v.bottom() - 35
        w.reset_position(save=False)

        w.tray.hide()
        w.close()
        print("ALL AUTOMATED TESTS PASSED!")
    finally:
        test_s.clear()
        rs.QSettings = orig_qs


if __name__ == "__main__":
    run_all()
