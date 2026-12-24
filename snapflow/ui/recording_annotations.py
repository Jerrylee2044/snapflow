"""录屏实时标注：选区上的透明绘制层 + 录制中的标注工具条。

录制期间标注直接画在选区透明覆盖层上，mss 抓屏时会一起进视频。
默认是「鼠标」模式（点击穿透），选择矩形/箭头/文字/马赛克后覆盖层才
接收鼠标；按 V / Esc 或点「鼠标」可恢复桌面操作。
"""

from __future__ import annotations

from dataclasses import dataclass

from PyQt6.QtCore import QEvent, QPointF, QRect, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import (
    QColor, QGuiApplication, QImage, QPainter, QPen, QScreen,
)
from PyQt6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget,
)

from ..annotations import (
    Annotation, ArrowAnnotation, RectAnnotation, TextAnnotation,
)
from .overlay import (
    PRESET_COLORS, TOOL_ARROW, TOOL_HINTS, TOOL_MOSAIC, TOOL_RECT,
    TOOL_SHORTCUTS, TOOL_TEXT, TOOLS,
)
from .style import BUTTON_QSS, HINT_QSS, PANEL_QSS

POINTER_TOOL = "pointer"
POINTER_SHORTCUT = Qt.Key.Key_V


@dataclass
class LiveMosaic:
    """实时标注层的马赛克：保存绘制时的像素化屏幕快照。"""

    rect: QRectF
    image: QImage

    def paint(self, painter: QPainter, base=None) -> None:
        rect = self.rect.normalized()
        if not rect.isEmpty() and not self.image.isNull():
            painter.drawImage(rect, self.image)


class RecordingAnnotationLayer(QWidget):
    """覆盖录制选区的透明标注层，绘制内容会出现在录制视频中。"""

    tool_requested = pyqtSignal(str)

    def __init__(self, global_rect: QRect, screen: QScreen | None = None) -> None:
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("Snapflow 录屏标注")
        self._global_rect = QRect(global_rect)
        self._screen = screen or QGuiApplication.primaryScreen()
        self.setGeometry(self._global_rect)
        self.setMouseTracking(True)
        self._clickthrough = True

        self.tool = POINTER_TOOL
        self.color = QColor(PRESET_COLORS[0])
        self.pen_width = 3
        self.font_size = 18
        self.annotations: list = []
        self._draft: Annotation | None = None
        self._press: QPointF | None = None
        self._mosaic_base: QImage | None = None

        self._text_edit: QLineEdit | None = None
        self._text_pos: QPointF | None = None

    # ================= 工具与交互模式 =================

    def set_tool(self, tool: str) -> None:
        valid = {POINTER_TOOL, TOOL_RECT, TOOL_ARROW, TOOL_TEXT, TOOL_MOSAIC}
        if tool not in valid:
            return
        self._commit_text_edit()
        self.tool = tool
        clickthrough = tool == POINTER_TOOL
        if clickthrough != self._clickthrough:
            self._clickthrough = clickthrough
            self.setWindowFlag(
                Qt.WindowType.WindowTransparentForInput, clickthrough)
            self.setGeometry(self._global_rect)
            self.show()
        if clickthrough:
            self.setCursor(Qt.CursorShape.ArrowCursor)
        elif tool == TOOL_TEXT:
            self.setCursor(Qt.CursorShape.IBeamCursor)
        else:
            self.setCursor(Qt.CursorShape.CrossCursor)
        self.update()

    def set_color(self, hexcolor: str) -> None:
        self.color = QColor(hexcolor)

    def _clamp(self, pos: QPointF) -> QPointF:
        return QPointF(min(max(pos.x(), 0.0), float(self.width())),
                       min(max(pos.y(), 0.0), float(self.height())))

    # ================= 绘制 =================

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        for ann in self.annotations:
            ann.paint(painter, None)
        if self._draft is not None:
            self._draft.paint(painter, None)
        painter.end()

    def _make_draft(self, a: QPointF, b: QPointF) -> Annotation:
        common = dict(color=QColor(self.color), width=self.pen_width)
        if self.tool == TOOL_ARROW:
            return ArrowAnnotation(start=a, end=b, **common)
        if self.tool == TOOL_MOSAIC:
            return RectAnnotation(
                rect=QRectF(a, b), color=QColor("#0a84ff"), width=2)
        return RectAnnotation(rect=QRectF(a, b), **common)

    @staticmethod
    def _is_meaningful(a: Annotation) -> bool:
        if isinstance(a, RectAnnotation):
            r = a.rect.normalized()
            return r.width() >= 2 and r.height() >= 2
        if isinstance(a, ArrowAnnotation):
            return (a.end - a.start).manhattanLength() >= 4
        return True

    # ================= 鼠标事件 =================

    def mousePressEvent(self, event) -> None:
        if self.tool == POINTER_TOOL or event.button() != Qt.MouseButton.LeftButton:
            return
        pos = self._clamp(event.position())
        if self.tool == TOOL_TEXT:
            self._start_text_edit(pos)
            return
        self._press = pos
        if self.tool == TOOL_MOSAIC:
            # 在拖拽草稿出现前抓取背景，避免把草稿边框像素化进去
            self._mosaic_base = self._grab_region_image()
        self._draft = self._make_draft(pos, pos)
        self.update()

    def mouseMoveEvent(self, event) -> None:
        if self._press is None or self.tool == TOOL_TEXT:
            return
        pos = self._clamp(event.position())
        self._draft = self._make_draft(self._press, pos)
        self.update()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        if self._press is None or self._draft is None:
            return
        pos = self._clamp(event.position())
        if self.tool == TOOL_MOSAIC:
            rect = QRectF(self._press, pos).normalized()
            if rect.width() >= 2 and rect.height() >= 2:
                image = self._pixelated_region(rect)
                self.annotations.append(LiveMosaic(rect=rect, image=image))
            self._mosaic_base = None
        else:
            draft = self._make_draft(self._press, pos)
            if self._is_meaningful(draft):
                self.annotations.append(draft)
        self._draft = None
        self._press = None
        self.update()

    # ================= 马赛克快照 =================

    def _grab_region_image(self) -> QImage:
        try:
            screen_geo = self._screen.geometry()
            rel_x = self.x() - screen_geo.x()
            rel_y = self.y() - screen_geo.y()
            pix = self._screen.grabWindow(
                0, rel_x, rel_y, self.width(), self.height())
            image = pix.toImage()
        except Exception:  # noqa: BLE001
            image = QImage()
        if image.isNull():
            image = QImage(max(1, self.width()), max(1, self.height()),
                           QImage.Format.Format_ARGB32)
            image.fill(QColor("#3a3d41"))
        return image.convertToFormat(QImage.Format.Format_ARGB32)

    def _pixelated_region(self, rect: QRectF) -> QImage:
        base = self._mosaic_base
        if base is None or base.isNull():
            base = self._grab_region_image()
        sx = base.width() / max(1, self.width())
        sy = base.height() / max(1, self.height())
        pixel_rect = QRect(
            round(rect.x() * sx), round(rect.y() * sy),
            max(1, round(rect.width() * sx)),
            max(1, round(rect.height() * sy)),
        ).intersected(base.rect())
        if pixel_rect.isEmpty():
            return QImage()
        region = base.copy(pixel_rect)
        block = max(4, round(12 * sx))
        small = region.scaled(
            max(1, region.width() // block),
            max(1, region.height() // block),
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.FastTransformation,
        )
        return small.scaled(
            region.width(), region.height(),
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.FastTransformation,
        )

    # ================= 文字输入 =================

    def _start_text_edit(self, pos: QPointF) -> None:
        self._commit_text_edit()
        self._text_pos = pos
        edit = QLineEdit(self)
        edit.setPlaceholderText("输入文字，回车确认")
        edit.setStyleSheet(
            f"color: {self.color.name()}; font-size: {self.font_size}px;"
            "background: rgba(255,255,255,230);")
        width, height = 220, 32
        x = min(max(pos.x(), 0.0), max(0.0, self.width() - width))
        y = min(max(pos.y(), 0.0), max(0.0, self.height() - height))
        edit.move(round(x), round(y))
        edit.resize(width, height)
        edit.returnPressed.connect(self._commit_text_edit)
        edit.editingFinished.connect(self._commit_text_edit)
        edit.installEventFilter(self)
        edit.show()
        edit.setFocus()
        self._text_edit = edit

    def _commit_text_edit(self) -> None:
        edit, pos = self._text_edit, self._text_pos
        if edit is None:
            return
        self._text_edit = None
        self._text_pos = None
        text = edit.text().strip()
        edit.hide()
        edit.deleteLater()
        if text and pos is not None:
            baseline = QPointF(pos.x(), pos.y() + self.font_size * 0.8)
            self.annotations.append(TextAnnotation(
                color=QColor(self.color), width=self.pen_width,
                pos=baseline, text=text, font_size=self.font_size))
        self.setFocus()
        self.update()

    def _discard_text_edit(self) -> None:
        edit = self._text_edit
        if edit is None:
            return
        self._text_edit = None
        self._text_pos = None
        edit.hide()
        edit.deleteLater()
        self.setFocus()

    def eventFilter(self, obj, event) -> bool:
        if obj is self._text_edit and event.type() == QEvent.Type.KeyPress:
            if event.key() == Qt.Key.Key_Escape:
                self._discard_text_edit()
                return True
        return super().eventFilter(obj, event)

    # ================= 编辑操作 =================

    def undo(self) -> None:
        self._commit_text_edit()
        if self.annotations:
            self.annotations.pop()
            self.update()

    def clear(self) -> None:
        self._discard_text_edit()
        self.annotations.clear()
        self._draft = None
        self._press = None
        self._mosaic_base = None
        self.update()

    # ================= 键盘 =================

    def keyPressEvent(self, event) -> None:
        key = event.key()
        mods = event.modifiers()
        ctrl = bool(mods & Qt.KeyboardModifier.ControlModifier)
        if key == Qt.Key.Key_Escape:
            self.tool_requested.emit(POINTER_TOOL)
            return
        if ctrl and key == Qt.Key.Key_Z:
            self.undo()
            return
        if not mods and key == POINTER_SHORTCUT:
            self.tool_requested.emit(POINTER_TOOL)
            return
        if not mods and key in TOOL_SHORTCUTS:
            self.tool_requested.emit(TOOL_SHORTCUTS[key])
            return
        super().keyPressEvent(event)


class RecordingAnnotationBar(QWidget):
    """录制期间的标注工具条，与截屏标注工具条保持一致的工具和配色。"""

    tool_requested = pyqtSignal(str)
    color_changed = pyqtSignal(str)
    undo_requested = pyqtSignal()
    clear_requested = pyqtSignal()

    def __init__(self) -> None:
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("Snapflow 录屏标注工具")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        bar = QFrame(self)
        bar.setObjectName("annotBar")
        bar.setStyleSheet(f"QFrame#annotBar {{ {PANEL_QSS} }}" + BUTTON_QSS)
        outer.addWidget(bar)

        layout = QHBoxLayout(bar)
        layout.setContentsMargins(8, 4, 8, 4)
        layout.setSpacing(2)

        self._tool_buttons: dict[str, QPushButton] = {}
        pointer_btn = QPushButton("鼠标")
        pointer_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        pointer_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        pointer_btn.setToolTip("鼠标模式：点击穿透桌面 (V / Esc)")
        pointer_btn.clicked.connect(lambda: self._select(POINTER_TOOL))
        layout.addWidget(pointer_btn)
        self._tool_buttons[POINTER_TOOL] = pointer_btn

        for tool, label in TOOLS:
            btn = QPushButton(label)
            btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setToolTip(TOOL_HINTS[tool])
            btn.clicked.connect(lambda _=False, t=tool: self._select(t))
            layout.addWidget(btn)
            self._tool_buttons[tool] = btn
        self._tool_buttons[POINTER_TOOL].setProperty("active", "true")

        layout.addSpacing(8)
        self._color_buttons: list[QPushButton] = []
        for hexcolor in PRESET_COLORS:
            swatch = QPushButton()
            swatch.setFixedSize(18, 18)
            swatch.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            swatch.setCursor(Qt.CursorShape.PointingHandCursor)
            swatch.setStyleSheet(
                f"background: {hexcolor}; border: 1px solid #5f6368;"
                "border-radius: 9px; padding: 0;")
            swatch.clicked.connect(
                lambda _=False, c=hexcolor: self.color_changed.emit(c))
            layout.addWidget(swatch)
            self._color_buttons.append(swatch)

        layout.addSpacing(8)
        self._undo_btn = QPushButton("撤销")
        self._undo_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._undo_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._undo_btn.setToolTip("撤销上一笔标注 (Ctrl+Z)")
        self._undo_btn.clicked.connect(lambda: self.undo_requested.emit())
        layout.addWidget(self._undo_btn)

        self._clear_btn = QPushButton("清空")
        self._clear_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._clear_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._clear_btn.setToolTip("清空本次录屏的全部标注")
        self._clear_btn.clicked.connect(lambda: self.clear_requested.emit())
        layout.addWidget(self._clear_btn)

        hint = QLabel("V 鼠标 · R/A/T/M 工具")
        hint.setStyleSheet(HINT_QSS)
        layout.addWidget(hint)

        self.adjustSize()

    def _select(self, tool: str) -> None:
        self.set_active_tool(tool, emit=False)
        self.tool_requested.emit(tool)

    def set_active_tool(self, tool: str, emit: bool = False) -> None:
        for name, btn in self._tool_buttons.items():
            btn.setProperty("active", "true" if name == tool else "false")
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        if emit:
            self.tool_requested.emit(tool)

    def place_near(self, global_rect: QRect, screen: QScreen | None,
                   avoid: QRect | None = None) -> None:
        self.adjustSize()
        w, h = self.width(), self.height()
        area = (screen.availableGeometry() if screen is not None
                else global_rect)
        gap = 10
        raw_candidates = [
            (global_rect.left(), global_rect.top() - h - gap),
            (global_rect.left(), global_rect.bottom() + gap),
            (global_rect.right() - w, global_rect.top() - h - gap),
            (global_rect.right() - w, global_rect.bottom() + gap),
            (area.left() + 8, area.top() + 8),
            (area.right() - w - 8, area.top() + 8),
            (area.left() + 8, area.bottom() - h - 8),
            (area.right() - w - 8, area.bottom() - h - 8),
        ]
        chosen = None
        for x, y in raw_candidates:
            fits = (x >= area.left() + 4 and y >= area.top() + 4
                    and x + w <= area.right() - 4
                    and y + h <= area.bottom() - 4)
            if not fits:
                continue
            qr = QRect(x, y, w, h)
            if avoid is not None and avoid.intersects(qr):
                continue
            chosen = qr
            break
        if chosen is None:
            x, y = raw_candidates[0]
            x = min(max(x, area.left() + 4), area.right() - w - 4)
            y = min(max(y, area.top() + 4), area.bottom() - h - 4)
            chosen = QRect(x, y, w, h)
        self.move(chosen.topLeft())
