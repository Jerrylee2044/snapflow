"""录屏中的悬浮控制条：计时、红点闪烁、停止按钮（Esc 同样停止并保存）。"""

from __future__ import annotations

import time

from PyQt6.QtCore import QRect, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QRegion, QScreen
from PyQt6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget,
)


class RecordingControl(QWidget):
    stop_requested = pyqtSignal()

    def __init__(self, started_at: float | None = None) -> None:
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

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        bar = QFrame(self)
        bar.setObjectName("recordBar")
        bar.setStyleSheet(
            "QFrame#recordBar { background: rgba(30,30,30,240);"
            "  border: 1px solid rgba(255,255,255,45); border-radius: 8px; }"
            "QLabel { color: #ddd; font-size: 12px; background: transparent; }"
            "QLabel#recordTime { color: white; font-size: 13px; font-weight: 600; }"
            "QPushButton { color: white; background: #ff3b30; border: none;"
            "  border-radius: 4px; padding: 4px 12px; font-size: 12px; }"
            "QPushButton:hover { background: #ff5a4f; }"
            "QPushButton:disabled { background: #7a3b36; color: #ccc; }")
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

        self._stop_btn = QPushButton("停止")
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
        color = "#ff3b30" if on else "#7a1e18"
        self._dot.setStyleSheet(
            f"background: {color}; border-radius: 5px;")

    def elapsed(self) -> float:
        return max(0.0, time.monotonic() - self._started)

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
        self._set_dot(int(elapsed * 2) % 2 == 0)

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
        painter.fillRect(self.rect(), QColor("#ff3b30"))
        painter.end()
