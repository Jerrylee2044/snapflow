"""X11 全局快捷键：优先 XRecord 监听，失败时退回 XGrabKey。

XRecord 直接从服务器的设备事件流里观察按键，不依赖被动 grab，因此当
菜单、弹窗等客户端持有键盘 grab 时（例如按下菜单键弹出右键菜单）依然
能收到快捷键。XRecord 不可用时退回 XGrabKey（会被活动 grab 挡住）。

整个热键线程自己持有 X 连接，避免跨线程使用同一个 Display。

Wayland 协议不允许客户端自行抓取全局按键，Wayland 下本模块不可用；
请在桌面环境设置里把快捷键绑定到 ``snapflow capture``（见 README）。
"""

from __future__ import annotations

import ctypes
import ctypes.util
import logging
import os
import select

from PyQt6.QtCore import QObject, QThread, pyqtSignal

log = logging.getLogger(__name__)

_MOD_MAP = {
    "ctrl": 1 << 2,    # ControlMask
    "control": 1 << 2,
    "shift": 1 << 0,   # ShiftMask
    "alt": 1 << 3,     # Mod1Mask
    "mod1": 1 << 3,
    "super": 1 << 6,   # Mod4Mask
    "meta": 1 << 6,
    "win": 1 << 6,
}


def _load_x11():
    path = ctypes.util.find_library("X11")
    if not path:
        raise RuntimeError("未找到 libX11")
    x11 = ctypes.CDLL(path)
    x11.XOpenDisplay.restype = ctypes.c_void_p
    x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
    x11.XDefaultRootWindow.restype = ctypes.c_ulong
    x11.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
    x11.XStringToKeysym.restype = ctypes.c_ulong
    x11.XStringToKeysym.argtypes = [ctypes.c_char_p]
    x11.XKeysymToKeycode.restype = ctypes.c_uint8
    x11.XKeysymToKeycode.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    x11.XGrabKey.restype = ctypes.c_int
    x11.XGrabKey.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_uint,
                             ctypes.c_ulong, ctypes.c_int, ctypes.c_int,
                             ctypes.c_int]
    x11.XNextEvent.restype = ctypes.c_int
    x11.XNextEvent.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    x11.XPending.restype = ctypes.c_int
    x11.XPending.argtypes = [ctypes.c_void_p]
    x11.XSync.restype = ctypes.c_int
    x11.XSync.argtypes = [ctypes.c_void_p, ctypes.c_int]
    x11.XFlush.restype = ctypes.c_int
    x11.XFlush.argtypes = [ctypes.c_void_p]
    x11.XConnectionNumber.restype = ctypes.c_int
    x11.XConnectionNumber.argtypes = [ctypes.c_void_p]
    x11.XUngrabKey.restype = ctypes.c_int
    x11.XUngrabKey.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_uint,
                               ctypes.c_ulong]
    x11.XCloseDisplay.restype = ctypes.c_int
    x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
    return x11


class _XEvent(ctypes.Structure):
    _fields_ = [("type", ctypes.c_int),
                ("pad", ctypes.c_ulong * 24)]  # 192 字节足够容纳任何 XEvent


KEY_PRESS = 2
KEY_RELEASE = 3
LOCK_MASK = 1 << 1     # CapsLock
MOD2_MASK = 1 << 4     # NumLock
GRAB_MODE_ASYNC = 1
# 锁键会改变 modifier 组合，标准做法是连同 Lock/Mod2 的四种组合一起抓取
_GRAB_EXTRAS = (0, LOCK_MASK, MOD2_MASK, LOCK_MASK | MOD2_MASK)

# ---- XRecord 常量与结构（libXtst） ----
_RECORD_FROM_SERVER = 0
_RECORD_ALL_CLIENTS = 3
# XRecordInterceptData.data_len 的单位是 4 字节；一个 XEvent 恒为 32 字节
_RECORD_EVENT_UNITS = 8


class _Range8(ctypes.Structure):
    _fields_ = [("first", ctypes.c_ubyte), ("last", ctypes.c_ubyte)]


class _ExtRange(ctypes.Structure):
    _fields_ = [("major_first", ctypes.c_ubyte),
                ("major_last", ctypes.c_ubyte),
                ("minor_first", ctypes.c_ushort),
                ("minor_last", ctypes.c_ushort)]


class _RecordRange(ctypes.Structure):
    _fields_ = [
        ("core_requests", _Range8),
        ("core_replies", _Range8),
        ("ext_requests", _ExtRange),
        ("ext_replies", _ExtRange),
        ("delivered_events", _Range8),
        ("device_events", _Range8),
        ("errors", _Range8),
        ("client_started", ctypes.c_int),
        ("client_died", ctypes.c_int),
    ]


class _InterceptData(ctypes.Structure):
    _fields_ = [
        ("id_base", ctypes.c_ulong),
        ("server_time", ctypes.c_ulong),
        ("client_seq", ctypes.c_ulong),
        ("category", ctypes.c_int),
        ("client_swapped", ctypes.c_int),
        ("data", ctypes.POINTER(ctypes.c_ubyte)),
        ("data_len", ctypes.c_size_t),
    ]


_RecordCallback = ctypes.CFUNCTYPE(None, ctypes.c_void_p,
                                   ctypes.POINTER(_InterceptData))


def _load_xtst():
    path = ctypes.util.find_library("Xtst")
    if not path:
        return None
    try:
        xtst = ctypes.CDLL(path)
        xtst.XRecordQueryVersion.restype = ctypes.c_int
        xtst.XRecordQueryVersion.argtypes = [
            ctypes.c_void_p, ctypes.POINTER(ctypes.c_int),
            ctypes.POINTER(ctypes.c_int)]
        xtst.XRecordAllocRange.restype = ctypes.POINTER(_RecordRange)
        xtst.XRecordAllocRange.argtypes = []
        xtst.XRecordCreateContext.restype = ctypes.c_ulong
        xtst.XRecordCreateContext.argtypes = [
            ctypes.c_void_p, ctypes.c_int, ctypes.POINTER(ctypes.c_ulong),
            ctypes.c_int, ctypes.POINTER(ctypes.POINTER(_RecordRange)),
            ctypes.c_int]
        xtst.XRecordEnableContextAsync.restype = ctypes.c_int
        xtst.XRecordEnableContextAsync.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, _RecordCallback, ctypes.c_void_p]
        xtst.XRecordProcessReplies.restype = None
        xtst.XRecordProcessReplies.argtypes = [ctypes.c_void_p]
        xtst.XRecordFreeData.restype = None
        xtst.XRecordFreeData.argtypes = [ctypes.POINTER(_InterceptData)]
        xtst.XRecordDisableContext.restype = ctypes.c_int
        xtst.XRecordDisableContext.argtypes = [ctypes.c_void_p,
                                               ctypes.c_ulong]
        xtst.XRecordFreeContext.restype = None
        xtst.XRecordFreeContext.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        return xtst
    except (AttributeError, OSError):
        log.debug("libXtst 不可用，退回 XGrabKey", exc_info=True)
        return None


class _HotkeyWorker(QThread):
    """在独立线程里持有 X 连接，监听一个按键组合。"""

    triggered = pyqtSignal()

    def __init__(self, key_name: str, modifiers: int, label: str,
                 parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._key_name = key_name
        self._modifiers = modifiers
        self._label = label
        self._keycode = 0
        self._down = False
        self._hit = False
        self._mode = "none"
        self._xtst = None
        # 必须持有回调引用，否则会被 GC 回收导致崩溃
        self._callback = None

    # ---- XRecord ----

    def _on_record(self, closure, data_ptr) -> None:
        try:
            data = data_ptr.contents
            if data.category != _RECORD_FROM_SERVER or not data.data:
                return
            if data.data_len < _RECORD_EVENT_UNITS:
                return
            raw = ctypes.string_at(data.data, 32)
            event_type, keycode = raw[0], raw[1]
            if keycode != self._keycode:
                return
            if event_type == KEY_RELEASE:
                self._down = False
                return
            if event_type != KEY_PRESS or self._down:
                return
            self._down = True
            state = raw[28] | (raw[29] << 8)
            state &= ~(LOCK_MASK | MOD2_MASK)
            if state == self._modifiers:
                self._hit = True
        finally:
            self._xtst.XRecordFreeData(data_ptr)

    def _create_record_context(self, xtst, display) -> int:
        major, minor = ctypes.c_int(), ctypes.c_int()
        if not xtst.XRecordQueryVersion(
                display, ctypes.byref(major), ctypes.byref(minor)):
            return 0
        record_range = xtst.XRecordAllocRange()
        if not record_range:
            return 0
        record_range.contents.device_events.first = KEY_PRESS
        record_range.contents.device_events.last = KEY_RELEASE
        clients = (ctypes.c_ulong * 1)(_RECORD_ALL_CLIENTS)
        return xtst.XRecordCreateContext(
            display, 0, clients, 1, ctypes.byref(record_range), 1)

    def _run_record(self, x11, xtst, display, context: int) -> None:
        self._mode = "record"
        self._xtst = xtst
        self._callback = _RecordCallback(self._on_record)
        xtst.XRecordEnableContextAsync(
            display, context, self._callback, None)
        x11.XFlush(display)
        fd = x11.XConnectionNumber(display)
        try:
            while not self.isInterruptionRequested():
                ready, _, _ = select.select([fd], [], [], 0.2)
                if not ready:
                    continue
                xtst.XRecordProcessReplies(display)
                if self._hit:
                    self._hit = False
                    self.triggered.emit()
        finally:
            xtst.XRecordDisableContext(display, context)
            xtst.XRecordFreeContext(display, context)
            x11.XFlush(display)

    # ---- XGrabKey 回退 ----

    def _run_grab(self, x11, display, keycode: int) -> None:
        self._mode = "grab"
        root = x11.XDefaultRootWindow(display)
        for extra in _GRAB_EXTRAS:
            x11.XGrabKey(display, keycode, self._modifiers | extra, root,
                         True, GRAB_MODE_ASYNC, GRAB_MODE_ASYNC)
        # 请求是缓冲发送的，必须 Sync 后才能确保抓取在服务器端生效
        x11.XSync(display, False)
        event = _XEvent()
        fd = x11.XConnectionNumber(display)
        while not self.isInterruptionRequested():
            ready, _, _ = select.select([fd], [], [], 0.2)
            if not ready:
                continue
            while (not self.isInterruptionRequested()
                    and x11.XPending(display)):
                x11.XNextEvent(display, ctypes.byref(event))
                if event.type == KEY_PRESS:
                    self.triggered.emit()
        for extra in _GRAB_EXTRAS:
            x11.XUngrabKey(display, keycode, self._modifiers | extra, root)
        x11.XSync(display, False)

    def run(self) -> None:
        x11 = _load_x11()
        display = x11.XOpenDisplay(None)
        if not display:
            log.error("无法打开 X display，全局热键不可用")
            return
        try:
            keysym = x11.XStringToKeysym(self._key_name.encode())
            keycode = x11.XKeysymToKeycode(display, keysym) if keysym else 0
            if not keycode:
                log.error("无法解析热键按键：%s", self._label)
                return
            self._keycode = keycode
            xtst = _load_xtst()
            context = (self._create_record_context(xtst, display)
                       if xtst is not None else 0)
            if context:
                log.info("已注册全局热键 %s（XRecord，菜单打开时同样有效）",
                         self._label)
                self._run_record(x11, xtst, display, context)
            else:
                log.info("XRecord 不可用，退回 XGrabKey：%s", self._label)
                self._run_grab(x11, display, keycode)
        finally:
            # XRecord 连接不主动关闭：仍有记录数据未读完时 CloseDisplay 会阻塞，
            # 交给进程退出回收。
            if self._mode == "grab":
                x11.XCloseDisplay(display)


class X11Hotkey(QObject):
    """监听一个全局快捷键，触发时发出 ``triggered`` 信号（Qt 队列连接）。"""

    triggered = pyqtSignal()

    def __init__(self, hotkey: str = "Ctrl+Shift+A",
                 parent: QObject | None = None) -> None:
        super().__init__(parent)
        if not os.environ.get("DISPLAY"):
            raise RuntimeError("无 DISPLAY，X11 热键不可用")
        if os.environ.get("XDG_SESSION_TYPE", "").lower() == "wayland":
            raise RuntimeError("Wayland 会话不支持应用级全局热键，请绑定 CLI")

        modifiers, key_name = self._parse(hotkey)
        x11 = _load_x11()
        display = x11.XOpenDisplay(None)
        if not display:
            raise RuntimeError("XOpenDisplay 失败")
        try:
            keysym = x11.XStringToKeysym(key_name.encode())
            if not keysym or not x11.XKeysymToKeycode(display, keysym):
                raise RuntimeError(f"无法识别按键名：{key_name}")
        finally:
            x11.XCloseDisplay(display)

        self._worker = _HotkeyWorker(key_name, modifiers, hotkey, self)
        self._worker.triggered.connect(self.triggered)
        self._worker.start()

    @staticmethod
    def _parse(hotkey: str) -> tuple[int, str]:
        parts = [p.strip() for p in hotkey.split("+") if p.strip()]
        if not parts:
            raise RuntimeError("热键不能为空")
        modifiers = 0
        for part in parts[:-1]:
            mask = _MOD_MAP.get(part.lower())
            if mask is None:
                raise RuntimeError(f"无法识别修饰键：{part}")
            modifiers |= mask
        return modifiers, parts[-1]

    def stop(self) -> None:
        worker = getattr(self, "_worker", None)
        if worker is not None:
            worker.requestInterruption()
            worker.wait(1500)
            self._worker = None
