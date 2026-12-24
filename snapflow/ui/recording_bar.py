"""录屏中的悬浮控制条：计时、红点闪烁、停止按钮（Esc 同样停止并保存）。"""

from __future__ import annotations

import time

from PyQt6.QtCore import QRect, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QRegion, QScreen
from PyQt6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget,
)

from .style import (
    BUTTON_RADIUS, DANGER, DANGER_HOVER, MUTED, NEUTRAL_BTN_BG,
    NEUTRAL_BTN_HOVER, PANEL_QSS, TEXT,
)


class RecordingControl(QWidget):
    stop_requested = pyqtSignal()
    pause_requested = pyqtSignal()

    def __init__(self, started_at: float | None = None, info: str = "") -> None:
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("Snapflow 录屏")
        self._started = started_at if started_at is not None else time.monotonic()
        self._stopped = False
        self._paused = False
        self._paused_at: float | None = None
        self._paused_total = 0.0

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        bar = QFrame(self)
        bar.setObjectName("recordBar")
        bar.setStyleSheet(
            f"QFrame#recordBar {{ {PANEL_QSS} }}"
            f"QLabel {{ color: {MUTED}; font-size: 12px;"
            " background: transparent; border: none; }"
            f"QLabel#recordTime {{ color: {TEXT}; font-size: 13px;"
            " font-weight: 600; }"
            f"QLabel#recordInfo {{ color: {MUTED}; font-size: 11px; }}"
            f"QPushButton {{ color: {TEXT}; background: {NEUTRAL_BTN_BG};"
            "  border: none;"
            f"  border-radius: {BUTTON_RADIUS}px; padding: 5px 10px;"
            "  font-size: 12px; }"
            f"QPushButton:hover {{ background: {NEUTRAL_BTN_HOVER}; }}"
            f"QPushButton#stopBtn {{ background: {DANGER}; }}"
            f"QPushButton#stopBtn:hover {{ background: {DANGER_HOVER}; }}"
            "QPushButton:disabled { background: #2a2d31; color: #6b7075; }")
        outer.addWidget(bar)

        layout = QHBoxLayout(bar)
        layout.setContentsMargins(10, 6, 8, 6)
        layout.setSpacing(8)

        self._dot = QLabel()
        self._dot.setFixedSize(10, 10)
        self._set_dot(True)
        layout.addWidget(self._dot)

        self._state_label = QLabel("录制中")
        layout.addWidget(self._state_label)

        self._time_label = QLabel("00:00")
        self._time_label.setObjectName("recordTime")
        layout.addWidget(self._time_label)

        self._info_label = QLabel(info)
        self._info_label.setObjectName("recordInfo")
        if info:
            layout.addWidget(self._info_label)

        self._pause_btn = QPushButton("暂停")
        self._pause_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._pause_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._pause_btn.setToolTip("暂停 / 继续录制 (Space)")
        self._pause_btn.clicked.connect(self._request_pause)
        layout.addWidget(self._pause_btn)

        self._stop_btn = QPushButton("停止")
        self._stop_btn.setObjectName("stopBtn")
        self._stop_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._stop_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._stop_btn.setToolTip("停止并保存 (Esc)")
        self._stop_btn.clicked.connect(self._request_stop)
        layout.addWidget(self._stop_btn)

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(200)
        self._tick()

    def _set_dot(self, on: bool) -> None:
        color = DANGER if on else "#5f6368"
        self._dot.setStyleSheet(
            f"background: {color}; border-radius: 5px;")

    def elapsed(self) -> float:
        now = time.monotonic()
        paused = self._paused_total
        if self._paused and self._paused_at is not None:
            paused += now - self._paused_at
        return max(0.0, now - self._started - paused)

    @staticmethod
    def format_time(seconds: float) -> str:
        total = int(seconds)
        hours, rem = divmod(total, 3600)
        minutes, secs = divmod(rem, 60)
        if hours:
            return f"{hours}:{minutes:02d}:{secs:02d}"
        return f"{minutes:02d}:{secs:02d}"

    def _tick(self) -> None:
        elapsed = self.elapsed()
        self._time_label.setText(self.format_time(elapsed))
        if self._paused:
            self._dot.setStyleSheet(
                "background: #5f6368; border-radius: 5px;")
        else:
            self._set_dot(int(elapsed * 2) % 2 == 0)

    def set_paused(self, paused: bool) -> None:
        if paused == self._paused:
            return
        now = time.monotonic()
        if paused:
            self._paused = True
            self._paused_at = now
        else:
            if self._paused_at is not None:
                self._paused_total += now - self._paused_at
            self._paused_at = None
            self._paused = False
        self._pause_btn.setText("继续" if paused else "暂停")
        self._state_label.setText("已暂停" if paused else "录制中")
        self._tick()

    def _request_pause(self) -> None:
        if self._stopped:
            return
        self.pause_requested.emit()

    def _request_stop(self) -> None:
        if self._stopped:
            return
        self._stopped = True
        self._stop_btn.setText("保存中…")
        self._stop_btn.setEnabled(False)
        self._state_label.setText("正在保存")
        self.stop_requested.emit()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self._request_stop()
            return
        if event.key() == Qt.Key.Key_Space:
            self._request_pause()
            return
        super().keyPressEvent(event)

    def place_near(self, global_rect: QRect, screen: QScreen | None) -> None:
        self.adjustSize()
        w, h = self.width(), self.height()
        area = (screen.availableGeometry() if screen is not None
                else global_rect)
        gap = 10
        x = global_rect.center().x() - w // 2
        y = global_rect.bottom() + gap
        if y + h > area.bottom() - 4:
            y = global_rect.top() - h - gap
        if y < area.top() + 4:
            y = area.top() + 8
            x = area.right() - w - 8
        x = min(max(x, area.left() + 4), area.right() - w - 4)
        y = min(max(y, area.top() + 4), area.bottom() - h - 4)
        self.move(x, y)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.raise_()
        self.activateWindow()
        self.setFocus()


class RecordingFrame(QWidget):
    """录制期间显示选区边界：点击穿透，框线画在选区外侧避免被录进去。"""

    BORDER = 3

    def __init__(self, global_rect: QRect) -> None:
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("Snapflow 录屏选区")
        self._selection = QRect(global_rect)
        b = self.BORDER
        self.setGeometry(global_rect.adjusted(-b, -b, b, b))
        # 用窗口 mask 只保留选区外侧的边框环，无需合成器也能透出中间画面
        outer = QRegion(self.rect())
        inner = QRect(b, b, max(0, self.width() - 2 * b),
                      max(0, self.height() - 2 * b))
        self.setMask(outer.subtracted(QRegion(inner)))

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(DANGER))
        painter.end()
