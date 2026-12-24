"""主控制器：串起 截图 -> 每屏一个覆盖层 的流程（框选与标注同层完成）。"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
import time
import atexit
from pathlib import Path

from PyQt6.QtCore import QEventLoop, QObject, QRect, QSize, Qt, QTimer
from PyQt6.QtGui import QGuiApplication, QImage
from PyQt6.QtWidgets import QApplication, QMessageBox, QWidget

from .backends import candidate_backends
from .backends.base import CaptureCancelled, CaptureError, ScreenBackend
from . import config
from .plugins import PluginRegistry
from .recording import (
    DEFAULT_RECORD_DIR, Recorder, RecordError, fit_output_size,
)
from .ui import (
    CaptureOverlay, RecordingAnnotationBar, RecordingAnnotationLayer,
    RecordingControl, RecordingFrame,
)

log = logging.getLogger(__name__)


def _noop() -> None:
    return None


def screen_for_physical_point(screens, point) -> str | None:
    """把 X11/XWayland 的物理像素坐标映射到 Qt 屏幕名。

    保留为调试工具：Wayland 下 XWayland 的指针坐标只随 X11 窗口更新，
    不能用于可靠判定光标所在屏幕，正式流程不再使用。
    """
    ordered = sorted(screens, key=lambda s: (s[1], s[2]))
    phys_x = 0.0
    for name, x, y, w, h, dpr in ordered:
        rect = QRect(round(phys_x), round(y * dpr),
                     round(w * dpr), round(h * dpr))
        if rect.contains(point):
            return name
        phys_x += w * dpr
    return None


def selection_to_pixel_rect(screen_geometry: QRect, virtual_geometry: QRect,
                            selection: QRect, shot_size: QSize) -> QRect:
    """把某块屏幕上的选区（逻辑坐标）换算成整屏截图里的像素矩形。

    整屏截图与虚拟桌面逻辑坐标的缩放系数可能不为 1（HiDPI），换算方式
    与 crop_to_screen 保持一致，录屏时直接按这块像素区域抓帧。
    """
    if (virtual_geometry.width() <= 0 or virtual_geometry.height() <= 0
            or selection.isEmpty()):
        return QRect()
    sx = shot_size.width() / virtual_geometry.width()
    sy = shot_size.height() / virtual_geometry.height()
    x = round((screen_geometry.x() - virtual_geometry.x()
               + selection.x()) * sx)
    y = round((screen_geometry.y() - virtual_geometry.y()
               + selection.y()) * sy)
    w = round(selection.width() * sx)
    h = round(selection.height() * sy)
    return QRect(x, y, w, h)


def crop_to_screen(image: QImage, screen_geometry: QRect,
                   virtual_geometry: QRect) -> QImage:
    """把整块虚拟桌面的截图裁成指定屏幕的区域。

    截图后端返回的是全部显示器合并后的图像，尺寸与逻辑坐标未必 1:1
    （GNOME 下实测为统一缩放），因此按图像/虚拟桌面的比例换算。
    """
    if virtual_geometry.width() <= 0 or virtual_geometry.height() <= 0:
        return image
    sx = image.width() / virtual_geometry.width()
    sy = image.height() / virtual_geometry.height()
    rect = QRect(
        round((screen_geometry.x() - virtual_geometry.x()) * sx),
        round((screen_geometry.y() - virtual_geometry.y()) * sy),
        round(screen_geometry.width() * sx),
        round(screen_geometry.height() * sy),
    ).intersected(image.rect())
    if rect.isEmpty():
        return image
    if rect == image.rect():
        return image
    return image.copy(rect)


class SnapflowApp(QObject):
    """一次截图/录屏流程：冻结全屏 -> 覆盖层框选 -> 截屏标注或录制选区。

    ``one_shot=True`` 时流程结束（或取消）即退出进程，供 CLI/快捷键绑定使用；
    否则常驻，等待下一次触发。
    """

    def __init__(self, one_shot: bool = False) -> None:
        super().__init__()
        self.one_shot = one_shot
        self._busy = False
        self._overlay: CaptureOverlay | None = None
        self._overlays: list[CaptureOverlay] = []
        self._portal_permission: bool | None = None
        self._pending_restore = None
        self._config = config.load()
        self._virtual_geometry = QRect()
        self._shot_size = QSize()
        self._recording_active = False
        self._recorder: Recorder | None = None
        self._recording_control: RecordingControl | None = None
        self._recording_frame: RecordingFrame | None = None
        self._annotation_layer: RecordingAnnotationLayer | None = None
        self._annotation_bar: RecordingAnnotationBar | None = None
        self._recording_timer: QTimer | None = None
        atexit.register(self._restore_pending_animations)
        atexit.register(self._discard_recording)

        self._backends: list[ScreenBackend] = candidate_backends()
        log.info("截图后端候选：%s",
                 ", ".join(b.name for b in self._backends))
        self.plugins = PluginRegistry()

    # ---- 流程 ----

    def capture(self) -> None:
        if self._recording_active:
            log.info("录屏中再次触发快捷键：停止并保存")
            self._stop_recording()
            return
        if self._busy:
            log.debug("已有截图流程进行中，忽略本次触发")
            return
        self._busy = True
        started = time.monotonic()
        restore_animations = self._suppress_animations()
        helper = self._focus_helper_for_portal()
        shot = self._grab()
        if helper is not None:
            helper.close()
        if shot is None:
            restore_animations()
            return
        log.info("抓屏完成：%.0f ms", (time.monotonic() - started) * 1000)
        shot = self.plugins.on_captured(shot)
        self._open_overlays(shot)
        # 等覆盖层完成映射后再恢复动画，避免窗口打开动画
        QTimer.singleShot(150, restore_animations)

    # ---- 覆盖层会话 ----

    def _open_overlays(self, shot: QImage) -> None:
        """每块屏幕各一个覆盖层，用户在哪个屏操作就截哪个屏。

        Wayland 下应用拿不到可靠的全局光标位置（XWayland 的指针坐标
        只随 X11 窗口更新），因此不用光标判定屏幕，改为多覆盖层方案。
        """
        virtual = QGuiApplication.primaryScreen().virtualGeometry()
        self._virtual_geometry = virtual
        self._shot_size = shot.size()
        record_dir = self._resolved_record_dir()
        self._overlays = []
        for screen in QGuiApplication.screens():
            image = crop_to_screen(shot, screen.geometry(), virtual)
            overlay = CaptureOverlay(
                image, self.plugins, screen=screen, record_dir=record_dir)
            overlay.claimed.connect(
                lambda ov=overlay: self._claim_overlay(ov))
            overlay.finished.connect(self._end_session)
            overlay.cancelled.connect(self._end_session)
            overlay.record_requested.connect(
                lambda rect, directory, resolution, ov=overlay:
                self._start_recording(ov, rect, directory, resolution))
            overlay.destroyed.connect(
                lambda _obj=None, ov=overlay: self._overlay_destroyed(ov))
            self._overlays.append(overlay)
            log.info("覆盖层：%s %s", screen.name(), screen.geometry())

        for overlay in self._overlays:
            overlay.showFullScreen()
            overlay.raise_()
        if self._overlays:
            self._overlays[0].activateWindow()
            self._overlays[0].setFocus()

    def _claim_overlay(self, winner: CaptureOverlay) -> None:
        for overlay in list(self._overlays):
            if overlay is not winner and overlay.isVisible():
                self._overlays.remove(overlay)
                overlay.close()

    def _overlay_destroyed(self, overlay: CaptureOverlay) -> None:
        if overlay in self._overlays:
            self._overlays.remove(overlay)
        if (not self._overlays and self._busy
                and not self._recording_active):
            self._end_session()

    def _end_session(self, keep_busy: bool = False) -> None:
        if not self._overlays:
            if self._busy and not keep_busy and not self._recording_active:
                self._reset()
            return
        overlays, self._overlays = self._overlays, []
        for overlay in overlays:
            overlay.close()
        if not keep_busy and not self._recording_active:
            self._reset()

    # ---- 录屏 ----

    def _resolved_record_dir(self) -> Path:
        raw_dir = str(self._config.get("record_dir") or "").strip()
        if raw_dir:
            return Path(os.path.expanduser(raw_dir))
        return DEFAULT_RECORD_DIR

    def _start_recording(self, overlay: CaptureOverlay, selection: QRect,
                         record_dir: str = "",
                         resolution_label: str = "原始") -> None:
        if self._recording_active:
            return
        screen = overlay.screen()
        screen_geo = overlay.geometry()
        pixel_rect = selection_to_pixel_rect(
            screen_geo, self._virtual_geometry, selection, self._shot_size)
        global_rect = QRect(
            screen_geo.x() + selection.x(), screen_geo.y() + selection.y(),
            selection.width(), selection.height())
        log.info("开始录屏：选区 %s -> 像素 %s，分辨率 %s，目录 %s",
                 global_rect, pixel_rect, resolution_label, record_dir)
        self._recording_active = True
        self._end_session(keep_busy=True)

        fps = int(self._config.get("record_fps", 15))
        current_dir = self._resolved_record_dir()
        raw_dir = str(record_dir or "").strip()
        output_dir = (Path(os.path.expanduser(raw_dir)) if raw_dir
                      else current_dir)
        if output_dir != current_dir:
            self._config["record_dir"] = str(output_dir)
            config.save(self._config)
        output_size = fit_output_size(
            QSize(pixel_rect.width(), pixel_rect.height()), resolution_label)
        try:
            recorder = Recorder(
                pixel_rect, fps=fps, output_dir=output_dir,
                output_size=output_size, backends=list(self._backends))
            recorder.start()
        except RecordError as exc:
            log.warning("无法开始录屏：%s", exc)
            self._recording_active = False
            QMessageBox.warning(None, "snapflow", f"无法开始录屏：{exc}")
            self._reset()
            return

        self._recorder = recorder
        frame = RecordingFrame(global_rect)
        self._recording_frame = frame
        frame.show()

        layer = RecordingAnnotationLayer(global_rect, screen)
        layer.tool_requested.connect(self._set_annotation_tool)
        self._annotation_layer = layer
        layer.show()

        out = recorder.output_size
        control = RecordingControl(
            started_at=time.monotonic(),
            info=f"{out.width()}×{out.height()}")
        control.setToolTip(f"保存目录：{output_dir}")
        control.place_near(global_rect, screen)
        control.stop_requested.connect(self._stop_recording)
        control.pause_requested.connect(self._toggle_recording_pause)
        self._recording_control = control
        control.show()

        bar = RecordingAnnotationBar()
        bar.tool_requested.connect(self._set_annotation_tool)
        bar.color_changed.connect(self._set_annotation_color)
        bar.undo_requested.connect(self._undo_annotation)
        bar.clear_requested.connect(self._clear_annotations)
        bar.place_near(global_rect, screen, avoid=control.geometry())
        self._annotation_bar = bar
        bar.show()
        self._raise_recording_bars()

        timer = QTimer(self)
        timer.setInterval(300)
        timer.timeout.connect(self._poll_recording)
        timer.start()
        self._recording_timer = timer

    def _set_annotation_tool(self, tool: str) -> None:
        layer = self._annotation_layer
        if layer is None:
            return
        layer.set_tool(tool)
        bar = self._annotation_bar
        if bar is not None:
            bar.set_active_tool(tool)
        if tool != "pointer":
            layer.raise_()
            layer.activateWindow()
            layer.setFocus()
        self._raise_recording_bars()

    def _set_annotation_color(self, hexcolor: str) -> None:
        if self._annotation_layer is not None:
            self._annotation_layer.set_color(hexcolor)

    def _undo_annotation(self) -> None:
        if self._annotation_layer is not None:
            self._annotation_layer.undo()

    def _clear_annotations(self) -> None:
        if self._annotation_layer is not None:
            self._annotation_layer.clear()

    def _raise_recording_bars(self) -> None:
        if self._recording_control is not None:
            self._recording_control.raise_()
        if self._annotation_bar is not None:
            self._annotation_bar.raise_()

    def _close_recording_annotations(self) -> None:
        bar, self._annotation_bar = self._annotation_bar, None
        layer, self._annotation_layer = self._annotation_layer, None
        if bar is not None:
            bar.close()
        if layer is not None:
            layer.close()

    def _toggle_recording_pause(self) -> None:
        recorder = self._recorder
        if recorder is None:
            return
        control = self._recording_control
        if recorder.is_paused:
            recorder.resume()
            if control is not None:
                control.set_paused(False)
            log.info("继续录屏")
        else:
            recorder.pause()
            if control is not None:
                control.set_paused(True)
            log.info("暂停录屏")

    def _poll_recording(self) -> None:
        recorder = self._recorder
        if recorder is None:
            return
        error = recorder.error
        if error:
            self._fail_recording(error)

    def _stop_recording_timer(self) -> None:
        timer, self._recording_timer = self._recording_timer, None
        if timer is not None:
            timer.stop()
            timer.deleteLater()

    def _close_recording_control(self) -> None:
        control, self._recording_control = self._recording_control, None
        if control is not None:
            control.close()

    def _close_recording_frame(self) -> None:
        frame, self._recording_frame = self._recording_frame, None
        if frame is not None:
            frame.close()

    def _stop_recording(self) -> None:
        if not self._recording_active:
            return
        self._stop_recording_timer()
        self._close_recording_control()
        self._close_recording_annotations()
        self._close_recording_frame()
        recorder, self._recorder = self._recorder, None
        self._recording_active = False
        path = None
        error = None
        if recorder is not None:
            try:
                path = recorder.stop()
            except RecordError as exc:
                error = str(exc)
        if error:
            QMessageBox.warning(None, "snapflow", f"录屏保存失败：{error}")
        elif path is not None:
            self._notify_recording_saved(path)
        self._reset()

    def _fail_recording(self, error: str) -> None:
        if not self._recording_active:
            return
        log.warning("录屏失败：%s", error)
        self._stop_recording_timer()
        self._close_recording_control()
        self._close_recording_annotations()
        self._close_recording_frame()
        recorder, self._recorder = self._recorder, None
        self._recording_active = False
        if recorder is not None:
            recorder.discard()
        QMessageBox.warning(None, "snapflow", f"录屏失败：{error}")
        self._reset()

    def _discard_recording(self) -> None:
        self._close_recording_annotations()
        self._close_recording_frame()
        recorder, self._recorder = self._recorder, None
        if recorder is not None:
            recorder.discard()

    def _notify_recording_saved(self, path: Path) -> None:
        log.info("录屏已保存 %s", path)
        if shutil.which("notify-send"):
            try:
                subprocess.Popen(  # noqa: S603 - 固定命令行
                    ["notify-send", "-a", "snapflow", "录屏已保存", str(path)],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except OSError:
                log.debug("notify-send 调用失败", exc_info=True)

    # ---- 快门闪光抑制 ----

    def _suppress_animations(self):
        """截图瞬间临时关闭 GNOME 系统动画，返回恢复函数。

        GNOME 的快门闪光（Flashspot）与窗口打开动画都基于 St 的 ease，
        enable-animations=false 时 St 会把动画时长归零，闪光与缩放动画
        随之跳过。截图完成后恢复原值；即使进程异常也有 atexit 兜底。
        """
        if not self._config.get("suppress_shutter_flash", True):
            return _noop
        import os
        if os.environ.get("XDG_SESSION_TYPE", "").lower() != "wayland":
            return _noop
        try:
            import gi
            gi.require_version("Gio", "2.0")
            from gi.repository import Gio

            settings = Gio.Settings.new("org.gnome.desktop.interface")
            previous = settings.get_boolean("enable-animations")
            if not previous:
                return _noop
            settings.set_boolean("enable-animations", False)
            Gio.Settings.sync()
        except Exception:  # noqa: BLE001 - 非 GNOME 或 gi 缺失时静默跳过
            log.debug("无法临时关闭系统动画", exc_info=True)
            return _noop

        restored = False

        def restore() -> None:
            nonlocal restored
            if restored:
                return
            restored = True
            self._pending_restore = None
            try:
                settings.set_boolean("enable-animations", previous)
                Gio.Settings.sync()
            except Exception:  # noqa: BLE001
                log.warning("恢复系统动画设置失败", exc_info=True)

        self._pending_restore = restore
        return restore

    def _restore_pending_animations(self) -> None:
        if self._pending_restore is not None:
            self._pending_restore()

    def _focus_helper_for_portal(self) -> QWidget | None:
        """Portal 要求调用方持有焦点窗口，否则 GNOME 无法弹授权框。

        由快捷键启动时没有前台窗口，先显示一个 1x1 透明窗口取得焦点，
        截图完成后关闭。授权已缓存时不需要该窗口，直接跳过以省掉等待。
        """
        import os
        if not os.environ.get("WAYLAND_DISPLAY"):
            return None
        if not self._backends or self._backends[0].name != "xdg-portal":
            return None
        if self._portal_permission_cached():
            return None
        helper = QWidget(
            None,
            Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool,
        )
        helper.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        helper.resize(1, 1)
        helper.move(0, 0)
        helper.show()
        helper.raise_()
        helper.activateWindow()
        handle = helper.windowHandle()
        if handle is not None and not helper.isActiveWindow():
            loop = QEventLoop()
            handle.activeChanged.connect(loop.quit)
            QTimer.singleShot(800, loop.quit)
            loop.exec()  # 最多等 800ms，超时也继续
        return helper

    def _grab(self) -> QImage | None:
        """按候选链抓屏，运行期失败自动降级到下一个后端。"""
        errors = []
        while self._backends:
            backend = self._backends[0]
            try:
                return backend.capture_fullscreen()
            except CaptureCancelled:
                log.info("用户取消了截图")
                self._busy = False
                self._maybe_quit()
                return None
            except CaptureError as exc:
                log.warning("后端 %s 失败：%s", backend.name, exc)
                errors.append(f"{backend.name}: {exc}")
                self._backends.pop(0)
                if self._backends:
                    log.info("降级到后端 %s", self._backends[0].name)
        self._busy = False
        QMessageBox.critical(None, "snapflow",
                             "截图失败：\n" + "\n".join(errors))
        self._maybe_quit()
        return None

    # ---- 状态 ----

    def _reset(self) -> None:
        self._busy = False
        self._maybe_quit()

    def _maybe_quit(self) -> None:
        if self.one_shot and not self._recording_active:
            QApplication.quit()

    # ---- Portal 权限缓存 ----

    def _portal_permission_cached(self) -> bool:
        """查询权限存储：snapflow 是否已被授予截图权限（结果进程内缓存）。"""
        if self._portal_permission is not None:
            return self._portal_permission
        try:
            import asyncio

            async def lookup() -> bool:
                from dbus_next import BusType, Message, MessageType
                from dbus_next.aio import MessageBus

                bus = await MessageBus(bus_type=BusType.SESSION).connect()
                try:
                    reply = await bus.call(Message(
                        destination="org.freedesktop.impl.portal.PermissionStore",
                        path="/org/freedesktop/impl/portal/PermissionStore",
                        interface="org.freedesktop.impl.portal.PermissionStore",
                        member="Lookup", signature="ss",
                        body=["screenshot", "screenshot"]))
                finally:
                    bus.disconnect()
                if reply.message_type is not MessageType.METHOD_RETURN:
                    return False
                permissions = reply.body[0] if reply.body else {}
                return "yes" in permissions.get("snapflow", [])

            self._portal_permission = asyncio.run(lookup())
        except Exception:  # noqa: BLE001 - 查询失败就按"未授权"处理
            log.debug("查询 Portal 权限失败", exc_info=True)
            self._portal_permission = False
        log.info("Portal 截图授权已缓存：%s", self._portal_permission)
        return self._portal_permission


def create_qapp() -> QApplication:
    app = QApplication(sys.argv)
    app.setApplicationName("snapflow")
    app.setQuitOnLastWindowClosed(False)
    return app
