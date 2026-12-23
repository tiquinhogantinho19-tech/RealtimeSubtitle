# -*- coding: utf-8 -*-
"""
实时字幕 (Realtime Subtitle)
- 采集: 系统播放声音 (WASAPI 回环) / 麦克风  —— PyAudioWPatch
- 识别: Silero VAD + SenseVoice (离线, 中/英/日/韩/粤, 自带标点) —— sherpa-onnx
- 显示: 置顶半透明悬浮字幕条 (可拖动、调字号、调透明度、鼠标穿透) —— PySide6
"""
import ctypes
import ctypes.wintypes as wt
import datetime as _dt
import os
import sys
import time
import traceback
from collections import deque
from pathlib import Path

import numpy as np
from PySide6.QtCore import QEvent, QPoint, QRect, QSettings, Qt, QThread, QTimer, Signal
from PySide6.QtGui import (QAction, QActionGroup, QColor, QCursor, QFont, QFontMetrics,
                           QIcon, QPainter, QPen, QPixmap)
from PySide6.QtWidgets import (QApplication, QCheckBox, QHBoxLayout, QLabel, QMenu,
                               QPushButton, QSlider, QSystemTrayIcon, QVBoxLayout, QWidget)

APP_NAME = "实时字幕"
SAMPLE_RATE = 16000

# Win32 常量：防止悬浮窗抢占焦点（避免全屏视频时点击弹出系统任务栏）
_user32 = ctypes.windll.user32
_user32.GetWindowLongW.argtypes = [wt.HWND, ctypes.c_int]
_user32.GetWindowLongW.restype = ctypes.c_long
_user32.SetWindowLongW.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_long]
_user32.SetWindowLongW.restype = ctypes.c_long
_user32.SetWindowPos.argtypes = [
    wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint
]
_user32.SetWindowPos.restype = wt.BOOL
_user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
_user32.GetAsyncKeyState.restype = ctypes.c_short
_user32.GetWindow.argtypes = [wt.HWND, ctypes.c_uint]
_user32.GetWindow.restype = wt.HWND
_user32.IsWindowVisible.argtypes = [wt.HWND]
_user32.IsWindowVisible.restype = wt.BOOL
_user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
_user32.GetWindowRect.restype = wt.BOOL
_user32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
_user32.GetClassNameW.restype = ctypes.c_int

_GWL_EXSTYLE = -20
_GW_HWNDPREV = 3
_WS_EX_TOPMOST = 0x00000008
_WS_EX_TRANSPARENT = 0x00000020
_WS_EX_TOOLWINDOW = 0x00000080
_WS_EX_NOACTIVATE = 0x08000000
_WM_MOUSEACTIVATE = 0x0021
_WM_WINDOWPOSCHANGED = 0x0047
_MA_NOACTIVATE = 3
_HWND_TOPMOST = wt.HWND(-1)
_SWP_NOSIZE = 0x0001
_SWP_NOMOVE = 0x0002
_SWP_NOACTIVATE = 0x0010
_SWP_FRAMECHANGED = 0x0020
_VK_LBUTTON = 0x01
_VK_RBUTTON = 0x02
_VK_MBUTTON = 0x04
_VK_ESCAPE = 0x1B

# 系统级临时弹出层（如托盘溢出面板、开始菜单、输入法候选框），字幕不抢盖它们
_TOPMOST_EXEMPT_CLASSES = frozenset({
    "TopLevelWindowForOverflowXamlIsland",
    "NotifyIconOverflowWindow",
    "Xaml_WindowedPopupClass",
    "Windows.UI.Core.CoreWindow",
    "Shell_InputSwitchTopLevelWindow",
    "ThumbnailDeviceHelperWnd",
    "IME",
    "MSCTFIME UI",
    "Microsoft.UI.Content.PopupWindowSiteBridge",
})


def _get_class_name(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(128)
    n = _user32.GetClassNameW(hwnd, buf, 128)
    return buf.value[:n] if n > 0 else ""

_EDGE_L, _EDGE_R, _EDGE_T, _EDGE_B = 1, 2, 4, 8
_RESIZE_MARGIN = 10


def _apply_win_exstyle(widget: QWidget, click_through: bool = False):
    """设置不抢占焦点、不占任务栏、置顶（以及可选鼠标穿透）的 Win32 扩展样式。"""
    hwnd = int(widget.winId())
    ex = _user32.GetWindowLongW(hwnd, _GWL_EXSTYLE)
    ex |= _WS_EX_NOACTIVATE | _WS_EX_TOOLWINDOW | _WS_EX_TOPMOST
    if click_through:
        ex |= _WS_EX_TRANSPARENT
    else:
        ex &= ~_WS_EX_TRANSPARENT
    _user32.SetWindowLongW(hwnd, _GWL_EXSTYLE, ex)
    _user32.SetWindowPos(
        hwnd, _HWND_TOPMOST, 0, 0, 0, 0,
        _SWP_NOMOVE | _SWP_NOSIZE | _SWP_NOACTIVATE | _SWP_FRAMECHANGED,
    )


def base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def find_models():
    mdir = base_dir() / "models"
    vad = mdir / "silero_vad.onnx"
    sv_model = sv_tokens = None
    # 优先使用 2024-07-17 版（带标点、多语种效果更好）
    dirs = sorted(mdir.glob("*sense-voice*"), key=lambda p: ("2024-07-17" not in p.name, p.name))
    for d in dirs:
        for name in ("model.int8.onnx", "model.onnx"):
            if (d / name).exists() and (d / "tokens.txt").exists():
                sv_model, sv_tokens = d / name, d / "tokens.txt"
                break
        if sv_model:
            break
    return vad, sv_model, sv_tokens


# --------------------------------------------------------------------------- #
#                               识别工作线程                                   #
# --------------------------------------------------------------------------- #
class AsrWorker(QThread):
    partial = Signal(str)
    final = Signal(str)
    status = Signal(str)

    def __init__(self, source="loopback", language="zh_en", parent=None):
        super().__init__(parent)
        self.source = source
        self.language = language
        self._running = True

    def stop(self):
        self._running = False

    # -- helpers -------------------------------------------------------------
    def _build(self):
        import sherpa_onnx

        vad_path, sv_model, sv_tokens = find_models()
        if not vad_path.exists() or sv_model is None:
            raise FileNotFoundError(
                f"未找到模型文件，请确认 {base_dir() / 'models'} 下有 silero_vad.onnx 和 SenseVoice 模型目录")

        cfg = sherpa_onnx.VadModelConfig()
        cfg.silero_vad.model = str(vad_path)
        cfg.silero_vad.threshold = 0.45
        cfg.silero_vad.min_silence_duration = 0.4
        cfg.silero_vad.min_speech_duration = 0.2
        cfg.silero_vad.max_speech_duration = 12
        cfg.sample_rate = SAMPLE_RATE
        cfg.num_threads = 1
        vad = sherpa_onnx.VoiceActivityDetector(cfg, buffer_size_in_seconds=60)

        sv_lang = "zh" if self.language == "zh_en" else self.language
        rec = sherpa_onnx.OfflineRecognizer.from_sense_voice(
            model=str(sv_model),
            tokens=str(sv_tokens),
            num_threads=max(2, min(6, (os.cpu_count() or 4) // 2)),
            use_itn=True,
            language=sv_lang,
        )
        return vad, rec

    def _decode(self, rec, samples: np.ndarray) -> str:
        s = rec.create_stream()
        s.accept_waveform(SAMPLE_RATE, samples)
        rec.decode_stream(s)
        return s.result.text.strip()

    # -- 音频采集 (PyAudioWPatch / WASAPI) ------------------------------------
    def _open_stream(self, pa, q):
        import pyaudiowpatch as pyaudio
        if self.source == "mic":
            info = pa.get_host_api_info_by_type(pyaudio.paWASAPI)
            dev = pa.get_device_info_by_index(info["defaultInputDevice"])
            label = "麦克风: " + dev["name"]
        else:
            dev = pa.get_default_wasapi_loopback()
            label = "系统声音: " + dev["name"].replace(" [Loopback]", "")
        sr = int(dev["defaultSampleRate"])
        ch = max(1, int(dev["maxInputChannels"]))
        resampler = Resampler(sr, SAMPLE_RATE)

        def callback(data, frame_count, time_info, status):
            x = np.frombuffer(data, dtype=np.float32)
            if ch > 1:
                x = x.reshape(-1, ch).mean(axis=1)
            q.put(resampler.process(x))
            return (None, pyaudio.paContinue)

        stream = pa.open(format=pyaudio.paFloat32, channels=ch, rate=sr, input=True,
                         input_device_index=dev["index"], frames_per_buffer=int(sr * 0.05),
                         stream_callback=callback)
        stream.start_stream()
        return stream, label

    @staticmethod
    def _default_endpoint_ids():
        """返回 (默认扬声器, 默认麦克风) 名称，用于检测设备切换。"""
        try:
            import soundcard as sc
            return sc.default_speaker().name, sc.default_microphone().name
        except Exception:
            return None

    # -- main loop -----------------------------------------------------------
    def run(self):
        try:
            import queue
            import warnings
            warnings.filterwarnings("ignore")
            # soundcard 仅用于查询默认设备名（需 COM MTA）。
            if "soundcard" in sys.modules:
                ctypes.windll.ole32.CoInitializeEx(None, 0)
            try:
                import soundcard  # noqa: F401
                warnings.filterwarnings("ignore")
            except Exception:
                pass
            import pyaudiowpatch as pyaudio

            self.status.emit("正在加载识别模型…")
            vad, rec = self._build()
            self._decode(rec, np.zeros(SAMPLE_RATE // 2, dtype=np.float32))  # 预热

            while self._running:
                q = queue.Queue()
                pa = pyaudio.PyAudio()
                stream = None
                try:
                    stream, label = self._open_stream(pa, q)
                    self.status.emit(f"正在聆听 · {label}")
                    self._loop(q, vad, rec)
                except Exception as e:
                    traceback.print_exc()
                    self.status.emit(f"音频设备打开失败，2 秒后重试: {e}")
                    time.sleep(2)
                finally:
                    try:
                        if stream is not None:
                            stream.stop_stream()
                            stream.close()
                    except Exception:
                        pass
                    pa.terminate()
                    vad.reset()
        except Exception as e:  # noqa
            traceback.print_exc()
            self.status.emit(f"出错: {e}")

    def _loop(self, q, vad, rec):
        import queue
        window = 512
        pending = np.zeros(0, dtype=np.float32)
        preroll = deque(maxlen=int(0.5 * SAMPLE_RATE / window))
        speech_chunks = []
        in_speech = False
        last_partial_t = 0.0
        last_partial_len = 0
        last_dev_check = time.time()
        cur_default = self._default_endpoint_ids()
        silence = np.zeros(SAMPLE_RATE // 10, dtype=np.float32)

        while self._running:
            # 回环设备在没有声音播放时不产生数据，此时补零让 VAD 能正常断句
            try:
                data = q.get(timeout=0.1)
                while not q.empty() and len(data) < SAMPLE_RATE:
                    data = np.concatenate([data, q.get_nowait()])
            except queue.Empty:
                data = silence
            pending = np.concatenate([pending, data])

            while len(pending) >= window:
                chunk = pending[:window]
                pending = pending[window:]
                vad.accept_waveform(chunk)
                if in_speech:
                    speech_chunks.append(chunk)
                else:
                    preroll.append(chunk)
                    if vad.is_speech_detected():
                        in_speech = True
                        speech_chunks = list(preroll)
                        preroll.clear()
                        last_partial_len = 0

            # 完整语音段 -> 最终结果
            got_final = False
            while not vad.empty():
                seg = np.array(vad.front.samples, dtype=np.float32)
                vad.pop()
                text = self._decode(rec, seg)
                if text:
                    self.final.emit(text)
                got_final = True
            if got_final:
                speech_chunks = []
                last_partial_len = 0
                in_speech = vad.is_speech_detected()

            # 进行中的语音 -> 临时结果（周期性重解码）
            now = time.time()
            n = len(speech_chunks) * window
            if in_speech and n >= int(0.4 * SAMPLE_RATE) and now - last_partial_t >= 0.3 \
                    and n - last_partial_len >= int(0.2 * SAMPLE_RATE):
                text = self._decode(rec, np.concatenate(speech_chunks))
                if text:
                    self.partial.emit(text)
                last_partial_t = now
                last_partial_len = n

            # 默认设备变化（插拔耳机等）时重新打开
            if now - last_dev_check > 2.0:
                last_dev_check = now
                ids = self._default_endpoint_ids()
                if ids and cur_default and ids != cur_default:
                    return


class Resampler:
    """流式重采样：FIR 低通抗混叠 + 线性插值。"""

    def __init__(self, sr_in: int, sr_out: int, taps: int = 63):
        self.sr_in, self.sr_out = sr_in, sr_out
        self.ratio = sr_in / sr_out
        if sr_in != sr_out:
            fc = 0.92 * (min(sr_in, sr_out) / 2) / sr_in
            n = np.arange(taps) - (taps - 1) / 2
            h = 2 * fc * np.sinc(2 * fc * n) * np.hamming(taps)
            self.h = (h / h.sum()).astype(np.float32)
            self.hist = np.zeros(taps - 1, dtype=np.float32)
            self.buf = np.zeros(0, dtype=np.float32)
            self.pos = 0.0

    def process(self, x: np.ndarray) -> np.ndarray:
        x = x.astype(np.float32, copy=False)
        if self.sr_in == self.sr_out:
            return x.copy()
        xin = np.concatenate([self.hist, x])
        self.hist = xin[-(len(self.h) - 1):]
        y = np.convolve(xin, self.h, mode="valid").astype(np.float32)
        self.buf = np.concatenate([self.buf, y])
        last = len(self.buf) - 1
        if last <= self.pos:
            return np.zeros(0, dtype=np.float32)
        cnt = int((last - self.pos) // self.ratio) + 1
        idx = self.pos + self.ratio * np.arange(cnt)
        out = np.interp(idx, np.arange(len(self.buf)), self.buf).astype(np.float32)
        nxt = self.pos + self.ratio * cnt
        drop = int(nxt)
        self.buf = self.buf[drop:]
        self.pos = nxt - drop
        return out


# --------------------------------------------------------------------------- #
#                                 字幕悬浮窗                                   #
# --------------------------------------------------------------------------- #
def make_icon() -> QIcon:
    pm = QPixmap(64, 64)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(QColor(30, 136, 229))
    p.setPen(Qt.NoPen)
    p.drawRoundedRect(2, 2, 60, 60, 14, 14)
    p.setPen(QColor("white"))
    f = QFont("Microsoft YaHei", 30, QFont.Bold)
    p.setFont(f)
    p.drawText(QRect(0, 0, 64, 64), Qt.AlignCenter, "字")
    p.end()
    return QIcon(pm)


class NoActivateMenu(QMenu):
    """不抢占焦点的右键菜单，避免在全屏视频上右键调出菜单时弹出系统任务栏。"""

    def __init__(self, title: str = "", parent=None, root=None):
        super().__init__(title, parent)
        self._root = root or self
        self._submenus = []
        self._wait_release = False
        self._prev_down = False
        self.setWindowFlags(
            Qt.Tool
            | Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setMouseTracking(True)
        self.hovered.connect(self._on_hovered)
        self.triggered.connect(self._on_triggered)
        if self._root is self:
            self._watch = QTimer(self)
            self._watch.setInterval(30)
            self._watch.timeout.connect(self._check_outside)

    def add_sub_menu(self, title: str) -> "NoActivateMenu":
        sub = NoActivateMenu(title, parent=self, root=self._root)
        self.addMenu(sub)
        self._submenus.append(sub)
        return sub

    def _hide_submenus(self, keep=None):
        for sub in self._submenus:
            if sub is not keep and sub.isVisible():
                sub._hide_submenus()
                sub.hide()

    def close_all(self):
        self._hide_submenus()
        if self._root is self:
            self._watch.stop()
        self.hide()

    def _all_visible_menus(self):
        res = []
        if self.isVisible():
            res.append(self)
            for sub in self._submenus:
                res.extend(sub._all_visible_menus())
        return res

    def popup_no_activate(self, pos: QPoint):
        self.close_all()
        self.aboutToShow.emit()
        sz = self.sizeHint()
        scr = QApplication.screenAt(pos) or QApplication.primaryScreen()
        sg = scr.geometry()
        x = max(sg.left(), min(pos.x(), sg.right() - sz.width()))
        y = max(sg.top(), min(pos.y(), sg.bottom() - sz.height()))
        _apply_win_exstyle(self)
        self.move(x, y)
        self.show()
        _apply_win_exstyle(self)
        self._wait_release = True
        self._prev_down = True
        self._watch.start()

    def _on_hovered(self, action: QAction):
        sub = action.menu() if action is not None else None
        if isinstance(sub, NoActivateMenu):
            self._hide_submenus(keep=sub)
            if not sub.isVisible():
                sub.aboutToShow.emit()
                ag = self.actionGeometry(action)
                sz = sub.sizeHint()
                top_right = self.mapToGlobal(QPoint(ag.right() + 1, ag.top()))
                scr = QApplication.screenAt(top_right) or QApplication.primaryScreen()
                sg = scr.geometry()
                x = top_right.x()
                if x + sz.width() > sg.right():
                    x = self.mapToGlobal(QPoint(ag.left(), ag.top())).x() - sz.width()
                x = max(sg.left(), min(x, sg.right() - sz.width()))
                y = max(sg.top(), min(top_right.y(), sg.bottom() - sz.height()))
                _apply_win_exstyle(sub)
                sub.move(x, y)
                sub.show()
                _apply_win_exstyle(sub)
        else:
            self._hide_submenus()

    def _on_triggered(self, action: QAction):
        if action is not None and action.menu() is None:
            self._root.close_all()

    def _check_outside(self):
        if not self.isVisible():
            self._watch.stop()
            return
        if _user32.GetAsyncKeyState(_VK_ESCAPE) & 0x8000:
            self.close_all()
            return
        down = any(_user32.GetAsyncKeyState(vk) & 0x8000
                   for vk in (_VK_LBUTTON, _VK_RBUTTON, _VK_MBUTTON))
        if self._wait_release:
            if not down:
                self._wait_release = False
            self._prev_down = down
            return
        if down and not self._prev_down:
            cur = QCursor.pos()
            if not any(m.geometry().contains(cur) for m in self._all_visible_menus()):
                self.close_all()
                return
        self._prev_down = down

    def showEvent(self, e):
        _apply_win_exstyle(self)
        super().showEvent(e)

    def paintEvent(self, e):
        super().paintEvent(e)
        p = QPainter(self)
        p.setPen(QColor(150, 150, 150))
        p.setBrush(Qt.NoBrush)
        p.drawRect(self.rect().adjusted(0, 0, -1, -1))

    def nativeEvent(self, event_type, message):
        if event_type == b"windows_generic_MSG":
            msg = wt.MSG.from_address(int(message))
            if msg.message == _WM_MOUSEACTIVATE:
                return True, _MA_NOACTIVATE
        return super().nativeEvent(event_type, message)


_BG_PRESETS = [
    ("#000000", "纯黑"), ("#1E1E24", "深灰"), ("#0F1E36", "藏蓝"), ("#0F2922", "墨绿"),
    ("#261433", "深紫"), ("#331818", "暗红"), ("#E5E7EB", "浅灰"), ("#FFFFFF", "纯白"),
]
_TEXT_PRESETS = [
    ("#FFFFFF", "纯白"), ("#FFE066", "亮黄"), ("#7DD3FC", "天蓝"), ("#6EE7B7", "薄荷绿"),
    ("#FDA4AF", "珊瑚粉"), ("#FDBA74", "暖橙"), ("#D8B4FE", "淡紫"), ("#111111", "纯黑"),
]


class NoActivateSlider(QSlider):
    """不抢焦点滑块：支持点击直达 + 轮询光标拖拽，在 WS_EX_NOACTIVATE 窗口内依然丝滑。"""

    def __init__(self, minimum: int, maximum: int, parent=None):
        super().__init__(Qt.Horizontal, parent)
        self.setRange(minimum, maximum)
        self.setFocusPolicy(Qt.NoFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(22)
        self.setStyleSheet(
            "QSlider::groove:horizontal { height: 5px; background: rgba(255,255,255,45); border-radius: 2px; }"
            "QSlider::sub-page:horizontal { background: #3b9eff; border-radius: 2px; }"
            "QSlider::handle:horizontal { width: 14px; height: 14px; margin: -5px 0; "
            "  border-radius: 7px; background: white; border: 1px solid rgba(0,0,0,70); }"
            "QSlider::handle:horizontal:hover { background: #e6f2ff; }"
        )
        self._dragging = False
        self._can_poll = True
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._poll_drag)

    def _set_from_local_x(self, x: float):
        pad = 7
        span = max(1, self.width() - pad * 2)
        ratio = max(0.0, min(1.0, (x - pad) / span))
        val = round(self.minimum() + ratio * (self.maximum() - self.minimum()))
        if val != self.value():
            self.setValue(val)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._dragging = True
            self._set_from_local_x(e.position().x())
            # 前台为管理员权限窗口时，UIPI 会令 GetAsyncKeyState 返回 0；仅在可用时启用轮询
            self._can_poll = bool(_user32.GetAsyncKeyState(_VK_LBUTTON) & 0x8000)
            if self._can_poll:
                self._timer.start()
            e.accept()
            return
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        if self._dragging:
            if not (e.buttons() & Qt.LeftButton):
                self._dragging = False
                self._timer.stop()
                return
            self._set_from_local_x(e.position().x())
            e.accept()
            return
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self._dragging:
            self._dragging = False
            self._timer.stop()
            e.accept()
            return
        super().mouseReleaseEvent(e)

    def _poll_drag(self):
        if not self._dragging or not self._can_poll:
            self._timer.stop()
            return
        if not (_user32.GetAsyncKeyState(_VK_LBUTTON) & 0x8000):
            self._dragging = False
            self._timer.stop()
            return
        local_x = self.mapFromGlobal(QCursor.pos()).x()
        self._set_from_local_x(local_x)


class ColorPickerRow(QWidget):
    """色块预设 + 可展开的内联 RGB 调色滑块（无需模态弹窗，不弹任务栏）。"""

    colorChanged = Signal(QColor)
    layoutChanged = Signal()

    def __init__(self, presets, parent=None):
        super().__init__(parent)
        self._color = QColor("#000000")
        self._syncing = False
        self._buttons = []

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(6)

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        for hex_c, tip in presets:
            b = QPushButton()
            b.setFixedSize(24, 24)
            b.setFocusPolicy(Qt.NoFocus)
            b.setCursor(Qt.PointingHandCursor)
            b.setToolTip(tip)
            b.clicked.connect(lambda _=False, hc=hex_c: self._pick_preset(hc))
            row.addWidget(b)
            self._buttons.append((b, hex_c.lower()))

        self._custom_btn = QPushButton("调")
        self._custom_btn.setFixedSize(26, 24)
        self._custom_btn.setFocusPolicy(Qt.NoFocus)
        self._custom_btn.setCursor(Qt.PointingHandCursor)
        self._custom_btn.setToolTip("自定义 RGB 颜色")
        self._custom_btn.clicked.connect(self._toggle_rgb)
        row.addWidget(self._custom_btn)
        row.addStretch(1)
        root.addLayout(row)

        # 可折叠内联 RGB 滑块区
        self._rgb_box = QWidget()
        rgb_lay = QVBoxLayout(self._rgb_box)
        rgb_lay.setContentsMargins(6, 6, 6, 6)
        rgb_lay.setSpacing(4)
        self._rgb_box.setStyleSheet(
            "QWidget { background: rgba(255,255,255,14); border-radius: 6px; }"
            "QLabel { background: transparent; color: #cccccc; font-size: 11px; }"
        )
        self._rgb_sliders = {}
        self._rgb_vals = {}
        for ch, label, accent in (("r", "R", "#ef4444"), ("g", "G", "#22c55e"), ("b", "B", "#3b82f6")):
            r_lay = QHBoxLayout()
            r_lay.setContentsMargins(0, 0, 0, 0)
            r_lay.setSpacing(6)
            lb = QLabel(label)
            lb.setFixedWidth(14)
            sl = NoActivateSlider(0, 255)
            sl.setStyleSheet(
                "QSlider::groove:horizontal { height: 4px; background: rgba(255,255,255,40); border-radius: 2px; }"
                f"QSlider::sub-page:horizontal {{ background: {accent}; border-radius: 2px; }}"
                "QSlider::handle:horizontal { width: 12px; height: 12px; margin: -4px 0; "
                "  border-radius: 6px; background: white; border: 1px solid rgba(0,0,0,70); }"
            )
            vl = QLabel("0")
            vl.setFixedWidth(26)
            vl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            sl.valueChanged.connect(self._on_rgb_changed)
            r_lay.addWidget(lb)
            r_lay.addWidget(sl, 1)
            r_lay.addWidget(vl)
            rgb_lay.addLayout(r_lay)
            self._rgb_sliders[ch] = sl
            self._rgb_vals[ch] = vl

        foot = QHBoxLayout()
        foot.setContentsMargins(0, 2, 0, 0)
        self._preview = QLabel()
        self._preview.setFixedSize(36, 14)
        self._hex_label = QLabel("#000000")
        foot.addWidget(self._preview)
        foot.addWidget(self._hex_label)
        foot.addStretch(1)
        rgb_lay.addLayout(foot)

        self._rgb_box.hide()
        root.addWidget(self._rgb_box)
        self._refresh_visuals()

    def set_color(self, color: QColor):
        self._syncing = True
        self._color = QColor(color)
        self._rgb_sliders["r"].setValue(self._color.red())
        self._rgb_sliders["g"].setValue(self._color.green())
        self._rgb_sliders["b"].setValue(self._color.blue())
        self._syncing = False
        self._refresh_visuals()

    def _pick_preset(self, hex_c: str):
        self.set_color(QColor(hex_c))
        self.colorChanged.emit(QColor(self._color))

    def _toggle_rgb(self):
        self._rgb_box.setVisible(not self._rgb_box.isVisible())
        self._refresh_visuals()
        self.layoutChanged.emit()

    def _on_rgb_changed(self):
        if self._syncing:
            return
        self._color = QColor(
            self._rgb_sliders["r"].value(),
            self._rgb_sliders["g"].value(),
            self._rgb_sliders["b"].value(),
        )
        self._refresh_visuals()
        self.colorChanged.emit(QColor(self._color))

    def _refresh_visuals(self):
        cur_hex = self._color.name().lower()
        for b, hc in self._buttons:
            selected = (hc == cur_hex)
            border = "2px solid #3b9eff" if selected else "1px solid rgba(255,255,255,80)"
            b.setStyleSheet(
                f"QPushButton {{ background: {hc}; border: {border}; border-radius: 5px; }}"
                "QPushButton:hover { border: 2px solid white; }"
            )
        active_rgb = self._rgb_box.isVisible()
        self._custom_btn.setStyleSheet(
            f"QPushButton {{ background: {'#3b9eff' if active_rgb else 'rgba(255,255,255,28)'}; "
            "color: white; border: 1px solid rgba(255,255,255,80); border-radius: 5px; "
            "font-family: 'Microsoft YaHei'; font-size: 11px; padding: 0; }}"
            "QPushButton:hover { border: 1px solid white; }"
        )
        self._rgb_vals["r"].setText(str(self._color.red()))
        self._rgb_vals["g"].setText(str(self._color.green()))
        self._rgb_vals["b"].setText(str(self._color.blue()))
        self._hex_label.setText(self._color.name().upper())
        self._preview.setStyleSheet(
            f"background: {self._color.name()}; border: 1px solid rgba(255,255,255,110); border-radius: 3px;"
        )


class ToggleSwitch(QCheckBox):
    """简洁圆角开关控件，ON/OFF 状态一目了然且不抢焦点。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(40, 22)
        self.setFocusPolicy(Qt.NoFocus)
        self.setCursor(Qt.PointingHandCursor)

    def hitButton(self, pos):
        return self.rect().contains(pos)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#3b9eff") if self.isChecked() else QColor(255, 255, 255, 58))
        p.drawRoundedRect(1, 1, self.width() - 2, self.height() - 2, 10, 10)
        d = self.height() - 6
        x = self.width() - d - 3 if self.isChecked() else 3
        p.setBrush(QColor("white"))
        p.drawEllipse(x, 3, d, d)


class SettingsPanel(QWidget):
    """不抢焦点的悬浮外观设置面板（窗口颜色/透明度、字幕大小/颜色、显示前一句话）。"""

    def __init__(self, owner: "SubtitleWindow"):
        super().__init__()
        self._owner = owner
        self._syncing = False
        self._wait_release = False
        self._prev_down = False

        self.setWindowFlags(
            Qt.Tool
            | Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setFixedWidth(320)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)

        # 顶栏
        hdr = QHBoxLayout()
        hdr.setContentsMargins(0, 0, 0, 0)
        title = QLabel("字幕外观设置")
        title.setStyleSheet("color: white; font-family: 'Microsoft YaHei'; font-size: 14px; font-weight: bold;")
        hdr.addWidget(title)
        hdr.addStretch(1)

        btn_reset = QPushButton("恢复默认")
        btn_reset.setFocusPolicy(Qt.NoFocus)
        btn_reset.setCursor(Qt.PointingHandCursor)
        btn_reset.setStyleSheet(
            "QPushButton { background: transparent; color: #93c5fd; border: none; "
            "font-family: 'Microsoft YaHei'; font-size: 12px; padding: 2px 6px; }"
            "QPushButton:hover { color: white; text-decoration: underline; }"
        )
        btn_reset.clicked.connect(self._on_reset)
        hdr.addWidget(btn_reset)

        btn_close = QPushButton("×")
        btn_close.setFixedSize(22, 22)
        btn_close.setFocusPolicy(Qt.NoFocus)
        btn_close.setCursor(Qt.PointingHandCursor)
        btn_close.setStyleSheet(
            "QPushButton { background: transparent; color: #bbbbbb; border: none; "
            "font-size: 16px; border-radius: 4px; padding: 0; }"
            "QPushButton:hover { background: rgba(255,255,255,30); color: white; }"
        )
        btn_close.clicked.connect(self.close_panel)
        hdr.addWidget(btn_close)
        lay.addLayout(hdr)

        def sec_label(txt: str) -> QLabel:
            lb = QLabel(txt)
            lb.setStyleSheet("color: #d4d4d8; font-family: 'Microsoft YaHei'; font-size: 12px;")
            return lb

        # 1. 窗口颜色
        lay.addWidget(sec_label("窗口颜色"))
        self.bg_picker = ColorPickerRow(_BG_PRESETS)
        self.bg_picker.colorChanged.connect(self._on_bg_color)
        self.bg_picker.layoutChanged.connect(self._refit)
        lay.addWidget(self.bg_picker)

        # 2. 窗口透明度
        op_hdr = QHBoxLayout()
        op_hdr.addWidget(sec_label("窗口不透明度"))
        op_hdr.addStretch(1)
        self.alpha_val = QLabel("59%")
        self.alpha_val.setStyleSheet("color: #93c5fd; font-family: 'Microsoft YaHei'; font-size: 12px;")
        op_hdr.addWidget(self.alpha_val)
        lay.addLayout(op_hdr)

        self.alpha_slider = NoActivateSlider(0, 100)
        self.alpha_slider.valueChanged.connect(self._on_alpha)
        lay.addWidget(self.alpha_slider)

        # 3. 字幕大小
        sz_hdr = QHBoxLayout()
        sz_hdr.addWidget(sec_label("字幕大小"))
        sz_hdr.addStretch(1)
        self.size_val = QLabel("26 px")
        self.size_val.setStyleSheet("color: #93c5fd; font-family: 'Microsoft YaHei'; font-size: 12px;")
        sz_hdr.addWidget(self.size_val)
        lay.addLayout(sz_hdr)

        sz_row = QHBoxLayout()
        sz_row.setSpacing(6)
        btn_minus = QPushButton("−")
        btn_plus = QPushButton("+")
        for b, delta in ((btn_minus, -2), (btn_plus, 2)):
            b.setFixedSize(24, 22)
            b.setFocusPolicy(Qt.NoFocus)
            b.setCursor(Qt.PointingHandCursor)
            b.setStyleSheet(
                "QPushButton { background: rgba(255,255,255,24); color: white; border: none; "
                "border-radius: 4px; font-size: 14px; font-weight: bold; }"
                "QPushButton:hover { background: rgba(255,255,255,48); }"
            )
            b.clicked.connect(lambda _=False, d=delta: self._owner.change_font(d))
        self.size_slider = NoActivateSlider(12, 72)
        self.size_slider.valueChanged.connect(self._on_font_size)
        sz_row.addWidget(btn_minus)
        sz_row.addWidget(self.size_slider, 1)
        sz_row.addWidget(btn_plus)
        lay.addLayout(sz_row)

        # 4. 字幕颜色
        lay.addWidget(sec_label("字幕颜色"))
        self.text_picker = ColorPickerRow(_TEXT_PRESETS)
        self.text_picker.colorChanged.connect(self._on_text_color)
        self.text_picker.layoutChanged.connect(self._refit)
        lay.addWidget(self.text_picker)

        # 5. 是否显示前一句话
        prev_row = QHBoxLayout()
        prev_row.setContentsMargins(0, 4, 0, 0)
        prev_lb = QLabel("显示前一句话")
        prev_lb.setStyleSheet("color: #f4f4f5; font-family: 'Microsoft YaHei'; font-size: 13px;")
        self.chk_prev = ToggleSwitch()
        self.chk_prev.toggled.connect(self._on_show_prev)
        prev_row.addWidget(prev_lb)
        prev_row.addStretch(1)
        prev_row.addWidget(self.chk_prev)
        lay.addLayout(prev_row)

        self._watch = QTimer(self)
        self._watch.setInterval(30)
        self._watch.timeout.connect(self._check_outside)

    def sync_from_owner(self):
        self._syncing = True
        self.bg_picker.set_color(self._owner.bg_color)
        pct = round(self._owner.bg_alpha * 100 / 255)
        self.alpha_slider.setValue(pct)
        self.alpha_val.setText(f"{pct}%")
        self.size_slider.setValue(max(12, min(72, self._owner.font_size)))
        self.size_val.setText(f"{self._owner.font_size} px")
        self.text_picker.set_color(self._owner.text_color)
        self.chk_prev.setChecked(self._owner.show_prev)
        self._syncing = False

    def _on_bg_color(self, color: QColor):
        if not self._syncing:
            self._owner.set_bg_color(color)

    def _on_alpha(self, pct: int):
        self.alpha_val.setText(f"{pct}%")
        if not self._syncing:
            self._owner.set_bg_alpha(round(pct * 255 / 100))

    def _on_font_size(self, size: int):
        self.size_val.setText(f"{size} px")
        if not self._syncing:
            self._owner.set_font_size(size)

    def _on_text_color(self, color: QColor):
        if not self._syncing:
            self._owner.set_text_color(color)

    def _on_show_prev(self, checked: bool):
        if not self._syncing:
            self._owner.set_show_prev(checked)

    def _on_reset(self):
        self._owner.reset_appearance()
        self.sync_from_owner()

    def _position_near_owner(self):
        self.adjustSize()
        sz = self.size()
        og = self._owner.geometry()
        scr = QApplication.screenAt(og.topRight()) or QApplication.primaryScreen()
        sg = scr.geometry()
        x = og.right() - sz.width() + 1
        y = og.top() - sz.height() - 8
        if y < sg.top():
            y = og.bottom() + 8
        x = max(sg.left() + 4, min(x, sg.right() - sz.width() - 4))
        y = max(sg.top() + 4, min(y, sg.bottom() - sz.height() - 4))
        self.move(x, y)

    def _refit(self):
        if self.isVisible():
            self._position_near_owner()

    def open_panel(self):
        self.sync_from_owner()
        self._position_near_owner()
        _apply_win_exstyle(self)
        self.show()
        _apply_win_exstyle(self)
        self._wait_release = True
        self._prev_down = True
        self._watch.start()
        self._owner._update_settings_btn_style()

    def close_panel(self):
        self._watch.stop()
        if self.isVisible():
            self.hide()
        self._owner._update_settings_btn_style()

    def toggle_panel(self):
        if self.isVisible():
            self.close_panel()
        else:
            self.open_panel()

    def _check_outside(self):
        if not self.isVisible():
            self._watch.stop()
            return
        if _user32.GetAsyncKeyState(_VK_ESCAPE) & 0x8000:
            self.close_panel()
            return
        down = any(_user32.GetAsyncKeyState(vk) & 0x8000
                   for vk in (_VK_LBUTTON, _VK_RBUTTON, _VK_MBUTTON))
        if self._wait_release:
            if not down:
                self._wait_release = False
            self._prev_down = down
            return
        if down and not self._prev_down:
            cur = QCursor.pos()
            btn = self._owner.btn_settings
            btn_rect = QRect(btn.mapToGlobal(QPoint(0, 0)), btn.size())
            if not self.geometry().contains(cur) and not btn_rect.contains(cur):
                self.close_panel()
                return
        self._prev_down = down

    def showEvent(self, e):
        _apply_win_exstyle(self)
        super().showEvent(e)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setBrush(QColor(26, 28, 34, 242))
        p.setPen(QPen(QColor(255, 255, 255, 55), 1))
        p.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 12, 12)

    def nativeEvent(self, event_type, message):
        if event_type == b"windows_generic_MSG":
            msg = wt.MSG.from_address(int(message))
            if msg.message == _WM_MOUSEACTIVATE:
                return True, _MA_NOACTIVATE
        return super().nativeEvent(event_type, message)


class SubtitleWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.settings = QSettings("RealtimeSubtitle", "RealtimeSubtitle")
        self.font_size = int(self.settings.value("font_size", 26))
        self.bg_alpha = int(self.settings.value("bg_alpha", 150))
        self.bg_color = self._load_color("bg_color", "#000000")
        self.text_color = self._load_color("text_color", "#FFFFFF")
        self.show_prev = str(self.settings.value("show_prev", "true")) != "false"
        # 默认识别语言为“中 + 英文”（首次升级自动将旧默认 auto/zh 迁移为 zh_en）
        if not self.settings.value("lang_default_zhen_v1"):
            if str(self.settings.value("language", "auto")) in ("auto", "zh"):
                self.settings.setValue("language", "zh_en")
            self.settings.setValue("lang_default_zhen_v1", "1")
        self.language = str(self.settings.value("language", "zh_en"))
        if self.language not in ("zh_en", "auto", "en", "yue", "ja", "ko"):
            self.language = "zh_en"
        self.source = str(self.settings.value("source", "loopback"))
        self.save_log = str(self.settings.value("save_log", "false")) == "true"
        self.locked = False
        self.paused = False
        self.lines = deque(maxlen=50)
        self.partial_text = ""
        self.status_text = ""
        self.worker = None

        # 拖拽移动 & 八方向缩放状态
        self._drag_mode = None      # None | "move" | "resize"
        self._drag_edges = 0
        self._drag_start_pos = QPoint()
        self._drag_start_rect = QRect()
        self._can_poll_mouse = True
        self._hovered = False
        self._hover_edges = 0
        self._drag_timer = QTimer(self)
        self._drag_timer.setInterval(16)
        self._drag_timer.timeout.connect(self._update_drag)

        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(make_icon())
        self.setWindowFlags(
            Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.Tool
            | Qt.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setMouseTracking(True)
        self.setMinimumSize(240, 60)

        self.prev_label = QLabel()
        self.cur_label = QLabel()
        for lb in (self.prev_label, self.cur_label):
            lb.setWordWrap(True)
            lb.setAlignment(Qt.AlignHCenter | Qt.AlignVCenter)
            lb.setAttribute(Qt.WA_TransparentForMouseEvents)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 8, 18, 8)
        lay.setSpacing(2)
        lay.addWidget(self.prev_label)
        lay.addWidget(self.cur_label, 1)

        # 右上角设置按钮
        self.btn_settings = QPushButton("⚙ 设置", self)
        self.btn_settings.setFixedSize(58, 24)
        self.btn_settings.setFocusPolicy(Qt.NoFocus)
        self.btn_settings.setCursor(Qt.PointingHandCursor)
        self.btn_settings.setToolTip("字幕外观设置")
        self.btn_settings.installEventFilter(self)
        self.btn_settings.clicked.connect(self._on_settings_clicked)

        self.settings_panel = SettingsPanel(self)
        self.apply_style()

        geo = self.settings.value("geometry")
        if geo is not None:
            self.restoreGeometry(geo)
            self._clamp_into_screen()
        else:
            self.reset_position(save=False)
        self._layout_overlay_controls()

        self.menu = self.build_menu(no_activate=True)
        self.tray_menu = self.build_menu(no_activate=False)
        self.tray = QSystemTrayIcon(make_icon(), self)
        self.tray.setToolTip(APP_NAME)
        self.tray.setContextMenu(self.tray_menu)
        self.tray.activated.connect(self.on_tray)
        self.tray.show()

        # 最高层置顶守护：当其他置顶窗口（如钉在桌面的视频播放器）或任务栏盖住字幕时立即回到最顶层
        self._topmost_pending = False
        self._topmost_timer = QTimer(self)
        self._topmost_timer.setInterval(250)
        self._topmost_timer.timeout.connect(self._ensure_topmost)
        self._topmost_timer.start()

        _apply_win_exstyle(self, click_through=self.locked)
        self._log_file = None
        self.start_worker()
        self.refresh()

    def _load_color(self, key: str, default: str) -> QColor:
        c = QColor(str(self.settings.value(key, default)))
        return c if c.isValid() else QColor(default)

    def _is_light_bg(self) -> bool:
        if self.bg_alpha < 40:
            return False
        c = self.bg_color
        return (0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue()) > 150

    def _layout_overlay_controls(self):
        self.btn_settings.move(max(12, self.width() - self.btn_settings.width() - 12), 10)
        self.btn_settings.raise_()

    def _update_settings_btn_style(self):
        light = self._is_light_bg()
        panel_open = self.settings_panel.isVisible()
        active = panel_open or self._hovered
        if light:
            bg = "rgba(0,0,0,34)" if active else "rgba(0,0,0,16)"
            bg_h = "rgba(0,0,0,58)"
            fg = "rgba(20,20,20,235)" if active else "rgba(30,30,30,150)"
            bd = "rgba(0,0,0,70)" if panel_open else "rgba(0,0,0,35)"
        else:
            bg = "rgba(255,255,255,36)" if active else "rgba(255,255,255,18)"
            bg_h = "rgba(255,255,255,62)"
            fg = "rgba(255,255,255,240)" if active else "rgba(255,255,255,155)"
            bd = "rgba(96,165,250,180)" if panel_open else "rgba(255,255,255,40)"
        self.btn_settings.setStyleSheet(
            f"QPushButton {{ background: {bg}; color: {fg}; border: 1px solid {bd}; "
            "border-radius: 6px; font-family: 'Microsoft YaHei'; font-size: 11px; padding: 0 4px; }"
            f"QPushButton:hover {{ background: {bg_h}; color: {'black' if light else 'white'}; }}"
        )

    def _on_settings_clicked(self):
        self.menu.close_all()
        self.settings_panel.toggle_panel()

    def eventFilter(self, obj, ev):
        if obj is self.btn_settings and ev.type() == QEvent.Enter:
            self._hover_edges = 0
            self.update()
        return super().eventFilter(obj, ev)

    # ---------------- 菜单 ----------------
    def build_menu(self, no_activate: bool = False) -> QMenu:
        m = NoActivateMenu() if no_activate else QMenu()
        m.addAction("外观设置…", self.settings_panel.open_panel)
        act_lock = QAction("锁定 (鼠标穿透)", m, checkable=True)
        act_lock.triggered.connect(self.set_locked)
        m.addAction(act_lock)
        m.aboutToShow.connect(lambda a=act_lock: a.setChecked(self.locked))

        act_pause = QAction("暂停识别", m, checkable=True)
        act_pause.triggered.connect(self.set_paused)
        m.addAction(act_pause)
        m.aboutToShow.connect(lambda a=act_pause: a.setChecked(self.paused))

        act_prev = QAction("显示前一句话", m, checkable=True)
        act_prev.triggered.connect(self.set_show_prev)
        m.addAction(act_prev)
        m.aboutToShow.connect(lambda a=act_prev: a.setChecked(self.show_prev))
        m.addSeparator()

        src = m.add_sub_menu("音频来源") if no_activate else m.addMenu("音频来源")
        g = QActionGroup(src)
        for key, label in (("loopback", "系统播放声音"), ("mic", "麦克风")):
            a = QAction(label, src, checkable=True)
            a.setChecked(self.source == key)
            a.triggered.connect(lambda _=False, k=key: self.set_source(k))
            g.addAction(a)
            src.addAction(a)
        self._src_groups = getattr(self, "_src_groups", []) + [g]

        lang = m.add_sub_menu("识别语言") if no_activate else m.addMenu("识别语言")
        g2 = QActionGroup(lang)
        for key, label in (("zh_en", "中 + 英文（默认）"), ("auto", "自动 (中/英/日/韩/粤)"),
                           ("en", "英文"), ("yue", "粤语"), ("ja", "日语"), ("ko", "韩语")):
            a = QAction(label, lang, checkable=True)
            a.setChecked(self.language == key)
            a.triggered.connect(lambda _=False, k=key: self.set_language(k))
            g2.addAction(a)
            lang.addAction(a)
        self._lang_groups = getattr(self, "_lang_groups", []) + [g2]

        m.addSeparator()
        m.addAction("字号 +", lambda: self.change_font(2))
        m.addAction("字号 −", lambda: self.change_font(-2))
        m.addAction("背景更深", lambda: self.change_alpha(30))
        m.addAction("背景更透明", lambda: self.change_alpha(-30))
        m.addSeparator()
        act_log = QAction("保存字幕记录", m, checkable=True)
        act_log.triggered.connect(self.set_save_log)
        m.addAction(act_log)
        m.aboutToShow.connect(lambda a=act_log: a.setChecked(self.save_log))
        m.addAction("打开记录文件夹", self.open_log_dir)
        m.addAction("重置窗口位置", self.reset_position)
        m.addAction("清空字幕", self.clear_text)
        m.addSeparator()
        m.addAction("退出", self.quit_app)
        return m

    def sync_menu_checks(self):
        for groups, cur, keys in ((self._src_groups, self.source, ("loopback", "mic")),
                                  (self._lang_groups, self.language,
                                   ("zh_en", "auto", "en", "yue", "ja", "ko"))):
            for g in groups:
                for a, k in zip(g.actions(), keys):
                    a.setChecked(k == cur)

    # ---------------- 设置项 ----------------
    def apply_style(self):
        tc = self.text_color
        pf = QFont("Microsoft YaHei")
        pf.setPixelSize(max(10, int(self.font_size * 0.72)))
        self.prev_label.setFont(pf)
        self.prev_label.setStyleSheet(f"color: rgba({tc.red()}, {tc.green()}, {tc.blue()}, 190);")

        cf = QFont("Microsoft YaHei")
        cf.setPixelSize(self.font_size)
        cf.setBold(True)
        self.cur_label.setFont(cf)
        self.cur_label.setStyleSheet(f"color: rgb({tc.red()}, {tc.green()}, {tc.blue()});")
        self._update_settings_btn_style()
        self.update()

    def set_font_size(self, size: int):
        self.font_size = max(12, min(80, int(size)))
        self.settings.setValue("font_size", self.font_size)
        self.apply_style()
        self.refresh()
        if self.settings_panel.isVisible():
            self.settings_panel.sync_from_owner()

    def change_font(self, d):
        self.set_font_size(self.font_size + d)

    def set_bg_alpha(self, alpha: int):
        self.bg_alpha = max(0, min(255, int(alpha)))
        self.settings.setValue("bg_alpha", self.bg_alpha)
        self._update_settings_btn_style()
        self.update()
        if self.settings_panel.isVisible():
            self.settings_panel.sync_from_owner()

    def change_alpha(self, d):
        self.set_bg_alpha(self.bg_alpha + d)

    def set_bg_color(self, color: QColor):
        if color.isValid():
            self.bg_color = QColor(color)
            self.settings.setValue("bg_color", self.bg_color.name())
            self._update_settings_btn_style()
            self.update()

    def set_text_color(self, color: QColor):
        if color.isValid():
            self.text_color = QColor(color)
            self.settings.setValue("text_color", self.text_color.name())
            self.apply_style()
            self.refresh()

    def set_show_prev(self, on: bool):
        self.show_prev = bool(on)
        self.settings.setValue("show_prev", "true" if self.show_prev else "false")
        self.refresh()
        if self.settings_panel.isVisible():
            self.settings_panel.sync_from_owner()

    def reset_appearance(self):
        self.bg_color = QColor("#000000")
        self.bg_alpha = 150
        self.font_size = 26
        self.text_color = QColor("#FFFFFF")
        self.show_prev = True
        self.settings.setValue("bg_color", "#000000")
        self.settings.setValue("bg_alpha", 150)
        self.settings.setValue("font_size", 26)
        self.settings.setValue("text_color", "#FFFFFF")
        self.settings.setValue("show_prev", "true")
        self.apply_style()
        self.refresh()

    def set_locked(self, on):
        self.locked = bool(on)
        if self.locked:
            self._finish_drag(save=False)
            self._hovered = False
            self._hover_edges = 0
            self.unsetCursor()
            self.menu.close_all()
            self.settings_panel.close_panel()
        self.btn_settings.setVisible(not self.locked)
        _apply_win_exstyle(self, click_through=self.locked)
        self.update()
        if self.locked:
            self.tray.showMessage(APP_NAME, "已锁定，鼠标可穿透字幕。点击或右键托盘图标可解锁。",
                                  QSystemTrayIcon.Information, 2500)

    def set_paused(self, on):
        self.paused = bool(on)
        if self.paused:
            self.stop_worker()
            self.partial_text = ""
            self.on_status("已暂停识别（右键菜单或托盘可恢复）")
        else:
            self.start_worker()

    def set_source(self, key):
        if key != self.source:
            self.source = key
            self.settings.setValue("source", key)
            self.sync_menu_checks()
            if not self.paused:
                self.start_worker()

    def set_language(self, key):
        if key != self.language:
            self.language = key
            self.settings.setValue("language", key)
            self.sync_menu_checks()
            if not self.paused:
                self.start_worker()

    def set_save_log(self, on):
        self.save_log = bool(on)
        self.settings.setValue("save_log", "true" if on else "false")

    def log_dir(self) -> Path:
        d = base_dir() / "字幕记录"
        d.mkdir(exist_ok=True)
        return d

    def open_log_dir(self):
        os.startfile(str(self.log_dir()))

    def clear_text(self):
        self.lines.clear()
        self.partial_text = ""
        self.refresh()

    # ---------------- 工作线程 ----------------
    def start_worker(self):
        self.stop_worker()
        self.partial_text = ""
        self.worker = AsrWorker(self.source, self.language)
        self.worker.partial.connect(self.on_partial)
        self.worker.final.connect(self.on_final)
        self.worker.status.connect(self.on_status)
        self.worker.start()

    def stop_worker(self):
        w = self.worker
        if w is not None:
            for sig in (w.partial, w.final, w.status):
                try:
                    sig.disconnect()
                except Exception:
                    pass
            w.stop()
            if not w.wait(1500):
                # 录音可能阻塞在无声的回环设备上；放弃等待，线程结束后自行回收
                self._orphans = getattr(self, "_orphans", []) + [w]
        self.worker = None

    def on_partial(self, text):
        self.partial_text = text
        self.refresh()

    def on_final(self, text):
        self.lines.append(text)
        self.partial_text = ""
        self.refresh()
        if self.save_log:
            try:
                fn = self.log_dir() / f"{_dt.date.today():%Y-%m-%d}.txt"
                with open(fn, "a", encoding="utf-8") as f:
                    f.write(f"[{_dt.datetime.now():%H:%M:%S}] {text}\n")
            except Exception:
                pass

    def on_status(self, text):
        self.status_text = text
        self.tray.setToolTip(f"{APP_NAME}\n{text}")
        self.refresh()

    # ---------------- 显示 ----------------
    def fit_tail(self, text, label: QLabel, max_lines: int) -> str:
        """文本太长时只保留结尾能放下的部分（字幕总是显示最新内容）"""
        if not text:
            return ""
        fm = QFontMetrics(label.font())
        width = label.width() if label.width() >= 50 else max(50, self.width() - 36)
        limit = fm.lineSpacing() * max_lines + 2

        def fits(t):
            return fm.boundingRect(QRect(0, 0, width, 100000), Qt.TextWordWrap, t).height() <= limit

        if fits(text):
            return text
        lo, hi = 0, len(text)
        while lo < hi:
            mid = (lo + hi) // 2
            if fits("…" + text[mid:]):
                hi = mid
            else:
                lo = mid + 1
        return "…" + text[lo:]

    def refresh(self):
        tc = self.text_color
        cur_fm = QFontMetrics(self.cur_label.font())
        prev_fm = QFontMetrics(self.prev_label.font())
        cur_lh = max(1, cur_fm.lineSpacing())
        prev_lh = max(1, prev_fm.lineSpacing())
        avail_h = max(cur_lh, self.height() - 16)
        width = max(50, self.width() - 36)

        has_speech = bool(self.partial_text or self.lines)
        if self.partial_text:
            cur = self.partial_text
            hist = list(self.lines)
            self.cur_label.setStyleSheet(f"color: rgb({tc.red()}, {tc.green()}, {tc.blue()});")
        elif self.lines:
            cur = self.lines[-1]
            hist = list(self.lines)[:-1]
            self.cur_label.setStyleSheet(f"color: rgb({tc.red()}, {tc.green()}, {tc.blue()});")
        else:
            hist = [self.status_text] if self.status_text else []
            cur = "等待语音…（拖动边缘调大小 · 左键移动 · 右上角设置）"
            self.cur_label.setStyleSheet(f"color: rgba({tc.red()}, {tc.green()}, {tc.blue()}, 170);")

        # 关闭“显示前一句话”或窗口压扁时，仅显示当前字幕（空闲时仍保留状态提示）
        if (has_speech and not self.show_prev) or avail_h < cur_lh + prev_lh + 6:
            self.prev_label.hide()
            cur_lines = max(1, avail_h // cur_lh)
            self.cur_label.setText(self.fit_tail(cur, self.cur_label, cur_lines))
            return

        self.prev_label.show()
        cur_needed = cur_fm.boundingRect(QRect(0, 0, width, 100000), Qt.TextWordWrap, cur).height() if cur else cur_lh
        max_cur_h = max(cur_lh, avail_h - prev_lh - 2)
        cur_h = min(max(cur_lh, cur_needed), max_cur_h)
        cur_lines = max(1, cur_h // cur_lh)
        prev_lines = max(1, (avail_h - cur_h - 2) // prev_lh)

        prev_text = "\n".join(hist[-prev_lines:]) if hist else ""
        self.prev_label.setText(self.fit_tail(prev_text, self.prev_label, prev_lines))
        self.cur_label.setText(self.fit_tail(cur, self.cur_label, cur_lines))

    # ---------------- 八方向缩放 & 拖动（不抢焦点） ----------------
    def _hit_edges(self, pos: QPoint) -> int:
        if self.locked:
            return 0
        m = _RESIZE_MARGIN
        edges = 0
        if pos.x() <= m:
            edges |= _EDGE_L
        elif pos.x() >= self.width() - m:
            edges |= _EDGE_R
        if pos.y() <= m:
            edges |= _EDGE_T
        elif pos.y() >= self.height() - m:
            edges |= _EDGE_B
        return edges

    @staticmethod
    def _cursor_for_edges(edges: int):
        if edges in (_EDGE_L | _EDGE_T, _EDGE_R | _EDGE_B):
            return Qt.SizeFDiagCursor
        if edges in (_EDGE_R | _EDGE_T, _EDGE_L | _EDGE_B):
            return Qt.SizeBDiagCursor
        if edges & (_EDGE_L | _EDGE_R):
            return Qt.SizeHorCursor
        if edges & (_EDGE_T | _EDGE_B):
            return Qt.SizeVerCursor
        return Qt.OpenHandCursor

    def _virtual_desktop_rect(self) -> QRect:
        rect = QRect()
        for s in QApplication.screens():
            rect = rect.united(s.geometry())
        return rect if not rect.isNull() else QApplication.primaryScreen().geometry()

    def _clamp_into_screen(self):
        """防止窗口被完全拖出屏幕边界之外，始终保留可抓回的可见区域。"""
        v = self._virtual_desktop_rect()
        g = self.geometry()
        keep_x = min(80, g.width())
        keep_y = min(36, g.height())
        nx = max(v.left() - g.width() + keep_x, min(g.x(), v.right() - keep_x + 1))
        ny = max(v.top(), min(g.y(), v.bottom() - keep_y + 1))
        if nx != g.x() or ny != g.y():
            self.move(nx, ny)

    def reset_position(self, save: bool = True):
        scr = QApplication.primaryScreen().availableGeometry()
        w, h = int(scr.width() * 0.6), 140
        self.setGeometry(scr.x() + (scr.width() - w) // 2, scr.bottom() - h - 60, w, h)
        self._layout_overlay_controls()
        if save:
            self.settings.setValue("geometry", self.saveGeometry())
        self._ensure_topmost(force=True)

    def _schedule_topmost(self):
        if self._topmost_pending:
            return
        self._topmost_pending = True
        QTimer.singleShot(25, self._run_scheduled_topmost)

    def _run_scheduled_topmost(self):
        self._topmost_pending = False
        self._ensure_topmost()

    def _ensure_topmost(self, force: bool = False):
        """确保字幕始终位于钉选置顶视频窗口与系统任务栏之上（同时不遮挡系统托盘弹窗及自身设置面板）。"""
        if not self.isVisible():
            return
        if self.tray_menu.isVisible():
            return
        hwnd = int(self.winId())
        own_popups = []
        if self.settings_panel.isVisible():
            own_popups.append(int(self.settings_panel.winId()))
        if self.menu.isVisible():
            own_popups.extend(int(m.winId()) for m in self.menu._all_visible_menus())
        own_set = set(own_popups) | {hwnd}

        # 从当前窗口向上扫描排在我们前面的所有窗口
        need_raise = force
        lowest_exempt_above_blocker = None
        if not force:
            seen_blocker = False
            prev = _user32.GetWindow(hwnd, _GW_HWNDPREV)
            while prev:
                if prev not in own_set and _user32.IsWindowVisible(prev):
                    r = wt.RECT()
                    if _user32.GetWindowRect(prev, ctypes.byref(r)) and (r.right - r.left) > 2 and (r.bottom - r.top) > 2:
                        cls = _get_class_name(prev)
                        if cls in _TOPMOST_EXEMPT_CLASSES:
                            if seen_blocker and lowest_exempt_above_blocker is None:
                                lowest_exempt_above_blocker = prev
                        else:
                            seen_blocker = True
                            need_raise = True
                prev = _user32.GetWindow(prev, _GW_HWNDPREV)

        if not need_raise:
            return

        insert_after = wt.HWND(lowest_exempt_above_blocker) if lowest_exempt_above_blocker else _HWND_TOPMOST
        _user32.SetWindowPos(
            hwnd, insert_after, 0, 0, 0, 0,
            _SWP_NOMOVE | _SWP_NOSIZE | _SWP_NOACTIVATE,
        )
        # 保持自身弹出的设置面板与右键菜单位于字幕条正上方
        for ph in own_popups:
            _user32.SetWindowPos(
                ph, insert_after, 0, 0, 0, 0,
                _SWP_NOMOVE | _SWP_NOSIZE | _SWP_NOACTIVATE,
            )

    def _apply_drag_to(self, cur: QPoint):
        if not self._drag_mode:
            return
        dx = cur.x() - self._drag_start_pos.x()
        dy = cur.y() - self._drag_start_pos.y()
        r = self._drag_start_rect
        if self._drag_mode == "move":
            v = self._virtual_desktop_rect()
            keep_x = min(80, r.width())
            keep_y = min(36, r.height())
            nx = max(v.left() - r.width() + keep_x, min(r.x() + dx, v.right() - keep_x + 1))
            ny = max(v.top(), min(r.y() + dy, v.bottom() - keep_y + 1))
            self.move(nx, ny)
        else:
            min_w, min_h = self.minimumWidth(), self.minimumHeight()
            left, right, top, bottom = r.left(), r.right(), r.top(), r.bottom()
            if self._drag_edges & _EDGE_L:
                left = min(right - min_w + 1, left + dx)
            if self._drag_edges & _EDGE_R:
                right = max(left + min_w - 1, right + dx)
            if self._drag_edges & _EDGE_T:
                top = min(bottom - min_h + 1, top + dy)
            if self._drag_edges & _EDGE_B:
                bottom = max(top + min_h - 1, bottom + dy)
            self.setGeometry(QRect(QPoint(left, top), QPoint(right, bottom)))

    def _update_drag(self):
        if not self._drag_mode or not self._can_poll_mouse:
            self._drag_timer.stop()
            return
        if not (_user32.GetAsyncKeyState(_VK_LBUTTON) & 0x8000):
            self._finish_drag(save=True)
            return
        self._apply_drag_to(QCursor.pos())

    def _finish_drag(self, save: bool = True):
        self._drag_timer.stop()
        if not self._drag_mode:
            return
        self._drag_mode = None
        self._drag_edges = 0
        local = self.mapFromGlobal(QCursor.pos())
        if not self.locked and self.rect().contains(local):
            self._hover_edges = self._hit_edges(local)
            self.setCursor(self._cursor_for_edges(self._hover_edges))
        else:
            self._hover_edges = 0
            self.unsetCursor()
        self.update()
        if save:
            self.settings.setValue("geometry", self.saveGeometry())

    def showEvent(self, e):
        _apply_win_exstyle(self, click_through=self.locked)
        super().showEvent(e)

    def nativeEvent(self, event_type, message):
        if event_type == b"windows_generic_MSG":
            msg = wt.MSG.from_address(int(message))
            if msg.message == _WM_MOUSEACTIVATE:
                return True, _MA_NOACTIVATE
            if msg.message == _WM_WINDOWPOSCHANGED and self.isVisible():
                self._schedule_topmost()
        return super().nativeEvent(event_type, message)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        # alpha 至少为 1，保证未锁定时整个区域都能被鼠标拖动与缩放
        c = self.bg_color
        p.setBrush(QColor(c.red(), c.green(), c.blue(), max(1, self.bg_alpha)))
        p.drawRoundedRect(self.rect(), 12, 12)
        if not self.locked and (self._hovered or self._drag_mode):
            edge_active = bool(self._hover_edges or self._drag_mode == "resize")
            bc = (0, 0, 0) if self._is_light_bg() else (255, 255, 255)
            pen = QPen(QColor(*bc, 150 if edge_active else 80), 1.5)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 11, 11)

    def resizeEvent(self, e):
        self._layout_overlay_controls()
        self.refresh()
        super().resizeEvent(e)

    def enterEvent(self, e):
        if not self.locked:
            self._hovered = True
            self._update_settings_btn_style()
            self.update()
        super().enterEvent(e)

    def leaveEvent(self, e):
        if self._drag_mode and not self._can_poll_mouse:
            # 高权限前台窗口下 UIPI 屏蔽了 GetAsyncKeyState：快速拖出边缘时立即追上光标
            cur = QCursor.pos()
            self._apply_drag_to(cur)
            if self.rect().adjusted(-3, -3, 3, 3).contains(self.mapFromGlobal(cur)):
                self.update()
                super().leaveEvent(e)
                return
            self._finish_drag(save=True)
        self._hovered = False
        if not self._drag_mode:
            self._hover_edges = 0
            self.unsetCursor()
        self._update_settings_btn_style()
        self.update()
        super().leaveEvent(e)

    def mousePressEvent(self, e):
        if self.locked:
            return
        if e.button() == Qt.LeftButton:
            self.menu.close_all()
            self.settings_panel.close_panel()
            edges = self._hit_edges(e.position().toPoint())
            self._drag_edges = edges
            self._drag_mode = "resize" if edges else "move"
            self._drag_start_pos = e.globalPosition().toPoint()
            self._drag_start_rect = self.geometry()
            # 检测当前前台是否为高权限窗口（UIPI 会使 GetAsyncKeyState 恒返回 0）
            self._can_poll_mouse = bool(_user32.GetAsyncKeyState(_VK_LBUTTON) & 0x8000)
            self.setCursor(self._cursor_for_edges(edges) if edges else Qt.ClosedHandCursor)
            if self._can_poll_mouse:
                self._drag_timer.start()
            self.update()

    def mouseMoveEvent(self, e):
        if self.locked:
            return
        if self._drag_mode:
            if not (e.buttons() & Qt.LeftButton):
                self._finish_drag(save=True)
                return
            self._apply_drag_to(e.globalPosition().toPoint())
            return
        edges = self._hit_edges(e.position().toPoint())
        if edges != self._hover_edges:
            self._hover_edges = edges
            self.setCursor(self._cursor_for_edges(edges))
            self.update()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self._drag_mode:
            self._finish_drag(save=True)

    def contextMenuEvent(self, e):
        if not self.locked:
            self.settings_panel.close_panel()
            self.menu.popup_no_activate(e.globalPos())

    def wheelEvent(self, e):
        if e.modifiers() & Qt.ControlModifier:
            self.change_font(2 if e.angleDelta().y() > 0 else -2)

    def on_tray(self, reason):
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            if self.locked:
                self.set_locked(False)
            self.show()
            if reason == QSystemTrayIcon.DoubleClick:
                self.reset_position()
            else:
                self._clamp_into_screen()
                _apply_win_exstyle(self, click_through=self.locked)
                self._ensure_topmost(force=True)

    def quit_app(self):
        self.settings.setValue("geometry", self.saveGeometry())
        self.settings.sync()
        self.settings_panel.close_panel()
        self.menu.close_all()
        self.tray.hide()
        if self.worker:
            self.worker.stop()
            self.worker.wait(800)
        os._exit(0)


def main():
    # 防止多开
    ctypes.windll.kernel32.CreateMutexW(None, False, "RealtimeSubtitle_SingleInstance")
    if ctypes.windll.kernel32.GetLastError() == 183:
        ctypes.windll.user32.MessageBoxW(None, "实时字幕已经在运行（见右下角托盘图标）。", APP_NAME, 0x40)
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("RealtimeSubtitle")
    except Exception:
        pass
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    w = SubtitleWindow()
    w.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
