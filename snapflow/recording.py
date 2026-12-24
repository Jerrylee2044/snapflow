"""选区录屏：后台按固定帧率抓帧并编码为 WebM。

抓帧优先用 mss 直接抓选区（X11，开销约 8ms/帧），其他环境退回截图后端
整屏抓取后裁剪。编码优先走 GStreamer 的 ``gst-launch-1.0``（VP8 + WebM），
没有时退回 ffmpeg（libvpx + WebM）。两者都不可用时在开始前明确报错。
"""

from __future__ import annotations

import collections
import datetime as _dt
import logging
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path

from PyQt6.QtCore import QRect, QSize, Qt
from PyQt6.QtGui import QImage

from .backends.base import CaptureError

log = logging.getLogger(__name__)

DEFAULT_FPS = 15
DEFAULT_RECORD_DIR = Path.home() / "Videos" / "录屏"
RECORD_BITRATE = "6000000"


class RecordError(RuntimeError):
    pass


def _rect_even(rect: QRect) -> QRect:
    """录屏尺寸取偶数（VP8 / yuv420p 要求），至少保留 2×2。"""
    w = max(2, (rect.width() // 2) * 2)
    h = max(2, (rect.height() // 2) * 2)
    return QRect(rect.x(), rect.y(), w, h)


def next_output_path(directory: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    stamp = _dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    base = f"snapflow_{stamp}"
    target = directory / f"{base}.webm"
    index = 1
    while target.exists():
        target = directory / f"{base}_{index}.webm"
        index += 1
    return target


# ================= 抓帧 =================


class MssGrabber:
    """X11：通过 mss 直接抓取绝对像素选区。"""

    pixel_format = "BGRA"          # 供 GStreamer 使用
    ffmpeg_pix_fmt = "bgra"

    def __init__(self, rect: QRect) -> None:
        self._rect = rect
        self._sct = None
        self._offset_x = 0
        self._offset_y = 0

    def _ensure(self) -> None:
        if self._sct is not None:
            return
        import mss

        factory = getattr(mss, "MSS", None) or mss.mss
        self._sct = factory()
        monitors = getattr(self._sct, "monitors", None) or []
        if monitors:
            self._offset_x = int(monitors[0].get("left", 0))
            self._offset_y = int(monitors[0].get("top", 0))

    def grab(self) -> bytes:
        self._ensure()
        region = {
            "left": self._offset_x + self._rect.x(),
            "top": self._offset_y + self._rect.y(),
            "width": self._rect.width(),
            "height": self._rect.height(),
        }
        raw = self._sct.grab(region)
        return raw.bgra

    def close(self) -> None:
        if self._sct is not None:
            try:
                self._sct.close()
            except Exception:  # noqa: BLE001
                pass
            self._sct = None


class BackendGrabber:
    """Wayland / 兜底：用截图后端整屏抓取后裁剪出选区。"""

    pixel_format = "RGBA"
    ffmpeg_pix_fmt = "rgba"

    def __init__(self, rect: QRect, backends: list) -> None:
        self._rect = rect
        self._backends = list(backends)
        self._size = QSize(rect.width(), rect.height())

    def grab(self) -> bytes:
        if not self._backends:
            raise RecordError("没有可用的抓屏后端")
        errors = []
        image = None
        while self._backends:
            backend = self._backends[0]
            try:
                image = backend.capture_fullscreen()
                break
            except CaptureError as exc:
                errors.append(f"{backend.name}: {exc}")
                self._backends.pop(0)
        if image is None:
            raise RecordError("抓屏失败：" + "；".join(errors))
        crop = image.copy(self._rect.intersected(image.rect()))
        if crop.isNull() or crop.isEmpty():
            raise RecordError("录屏选区超出当前屏幕范围")
        if crop.size() != self._size:
            crop = crop.scaled(
                self._size,
                Qt.AspectRatioMode.IgnoreAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        rgba = crop.convertToFormat(QImage.Format.Format_RGBA8888)
        return bytes(rgba.constBits().asstring(rgba.sizeInBytes()))

    def close(self) -> None:
        return None


def create_grabber(rect: QRect, backends: list | None = None):
    wayland = (bool(os.environ.get("WAYLAND_DISPLAY"))
               or os.environ.get("XDG_SESSION_TYPE", "").lower() == "wayland")
    if not wayland:
        try:
            import mss  # noqa: F401
        except ImportError:
            log.warning("未安装 mss，录屏改用截图后端整屏抓帧")
        else:
            return MssGrabber(rect)
    if backends is None:
        try:
            from .backends import candidate_backends
            backends = candidate_backends()
        except Exception as exc:  # noqa: BLE001
            raise RecordError(f"没有可用的抓屏后端：{exc}") from exc
    if not backends:
        raise RecordError("没有可用的抓屏后端")
    return BackendGrabber(rect, backends)


# ================= 编码 =================


class _Encoder:
    def __init__(self, cmd: list[str], path: Path) -> None:
        self._cmd = cmd
        self._path = path
        self._proc: subprocess.Popen | None = None
        self._stderr: collections.deque[str] = collections.deque(maxlen=40)
        self._reader: threading.Thread | None = None

    def start(self) -> None:
        self._proc = subprocess.Popen(  # noqa: S603 - 固定命令行
            self._cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            bufsize=0,
        )
        self._reader = threading.Thread(
            target=self._drain_stderr, daemon=True, name="snapflow-enc-err")
        self._reader.start()

    def _drain_stderr(self) -> None:
        stream = self._proc.stderr if self._proc else None
        if stream is None:
            return
        try:
            while True:
                chunk = stream.readline(4096)
                if not chunk:
                    return
                line = chunk.decode("utf-8", "replace").rstrip()
                if line:
                    self._stderr.append(line)
        except Exception:  # noqa: BLE001
            return

    @property
    def stderr_text(self) -> str:
        return " | ".join(self._stderr)[-500:]

    def write(self, data: bytes) -> None:
        proc = self._proc
        if proc is None or proc.stdin is None:
            raise RecordError("编码器未启动")
        view = memoryview(data)
        stdin = proc.stdin
        while view:
            written = stdin.write(view)
            if written is None:
                raise BrokenPipeError("encoder stdin closed")
            if written <= 0:
                raise BrokenPipeError("encoder stdin closed")
            view = view[written:]

    def poll(self) -> int | None:
        return self._proc.poll() if self._proc is not None else -1

    def finish(self, timeout: float = 20.0) -> int:
        proc = self._proc
        if proc is None:
            return -1
        try:
            if proc.stdin is not None:
                proc.stdin.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            rc = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            rc = proc.wait(timeout=5)
        if self._reader is not None:
            self._reader.join(timeout=2)
        return rc

    def terminate(self) -> None:
        proc = self._proc
        if proc is None or proc.poll() is not None:
            return
        try:
            proc.terminate()
            proc.wait(timeout=3)
        except Exception:  # noqa: BLE001
            try:
                proc.kill()
                proc.wait(timeout=2)
            except Exception:  # noqa: BLE001
                pass


def _gst_command(width: int, height: int, fps: int, path: Path,
                 pix_fmt: str) -> list[str]:
    # 用 rawvideoparse 而不是 fdsrc 直接给 caps：前者会给每帧写入正确的
    # 时间戳/时长，否则 WebM 缺少 Duration 与帧率，播放器当成直播流。
    return [
        "gst-launch-1.0", "-q",
        "fdsrc", "fd=0", "!",
        "rawvideoparse",
        f"width={width}", f"height={height}",
        f"format={pix_fmt.lower()}", f"framerate={fps}/1", "!",
        "videoconvert", "!",
        "vp8enc", "deadline=1", "cpu-used=8",
        f"target-bitrate={RECORD_BITRATE}", "!",
        "webmmux", "!",
        "filesink", f"location={path}",
    ]


def _ffmpeg_command(width: int, height: int, fps: int, path: Path,
                    pix_fmt: str) -> list[str]:
    return [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-f", "rawvideo", "-pix_fmt", pix_fmt,
        "-s", f"{width}x{height}", "-r", str(fps), "-i", "-",
        "-an", "-c:v", "libvpx", "-b:v", RECORD_BITRATE,
        "-deadline", "realtime", "-cpu-used", "8",
        "-pix_fmt", "yuv420p", str(path),
    ]


def create_encoder(width: int, height: int, fps: int, path: Path,
                   pixel_format: str, ffmpeg_pix_fmt: str) -> _Encoder:
    if shutil.which("gst-launch-1.0"):
        return _Encoder(
            _gst_command(width, height, fps, path, pixel_format), path)
    if shutil.which("ffmpeg"):
        return _Encoder(
            _ffmpeg_command(width, height, fps, path, ffmpeg_pix_fmt), path)
    raise RecordError(
        "未找到录屏编码器：请安装 gstreamer1.0-tools（推荐）或 ffmpeg")


# ================= 会话 =================


class Recorder:
    """一次录屏会话：start() 开始，stop() 结束并落盘，discard() 丢弃。"""

    def __init__(self, rect: QRect, fps: int = DEFAULT_FPS,
                 output_dir: Path | None = None,
                 grabber=None, backends: list | None = None) -> None:
        if rect.width() < 2 or rect.height() < 2:
            raise RecordError("选区太小，无法录屏")
        self.rect = _rect_even(rect)
        self.fps = max(1, int(fps))
        self.output_dir = Path(output_dir) if output_dir else DEFAULT_RECORD_DIR
        self.output: Path | None = None
        self._grabber = grabber
        self._backends = backends
        self._encoder: _Encoder | None = None
        self._thread: threading.Thread | None = None
        self._stop_evt = threading.Event()
        self._error: str | None = None
        self._frame_count = 0
        self._started_at: float | None = None
        self._finished = False

    @property
    def error(self) -> str | None:
        if self._error is not None:
            return self._error
        if (not self._finished and self._encoder is not None
                and self._encoder.poll() is not None):
            detail = self._encoder.stderr_text
            return "编码器意外退出" + (f"：{detail}" if detail else "")
        return None

    @property
    def elapsed(self) -> float:
        if self._started_at is None:
            return 0.0
        return max(0.0, time.monotonic() - self._started_at)

    @property
    def frame_count(self) -> int:
        return self._frame_count

    def start(self) -> None:
        if self._thread is not None:
            raise RecordError("录屏已经启动")
        if self._grabber is None:
            self._grabber = create_grabber(self.rect, self._backends)
        try:
            self.output = next_output_path(self.output_dir)
        except OSError as exc:
            raise RecordError(f"无法创建录屏目录：{exc}") from exc
        self._encoder = create_encoder(
            self.rect.width(), self.rect.height(), self.fps, self.output,
            self._grabber.pixel_format, self._grabber.ffmpeg_pix_fmt)
        try:
            self._encoder.start()
        except OSError as exc:
            self.output.unlink(missing_ok=True)
            raise RecordError(f"启动编码器失败：{exc}") from exc
        self._started_at = time.monotonic()
        self._thread = threading.Thread(
            target=self._loop, daemon=True, name="snapflow-recorder")
        self._thread.start()
        log.info("开始录屏：%s (%dx%d, %d fps)", self.output,
                 self.rect.width(), self.rect.height(), self.fps)

    def _set_error(self, message: str) -> None:
        if self._error is None:
            self._error = message
        log.warning("录屏出错：%s", message)

    def _loop(self) -> None:
        assert self._grabber is not None and self._encoder is not None
        period = 1.0 / self.fps
        start = self._started_at or time.monotonic()
        next_idx = 0
        max_fill = max(1, self.fps)   # 卡顿时最多补 1 秒重复帧以保持时长
        while not self._stop_evt.is_set():
            target = start + next_idx * period
            delay = target - time.monotonic()
            if delay > 0 and self._stop_evt.wait(delay):
                break
            if self._stop_evt.is_set():
                break
            try:
                frame = self._grabber.grab()
            except Exception as exc:  # noqa: BLE001
                self._set_error(f"抓取画面失败：{exc}")
                break
            now = time.monotonic()
            due = max(next_idx + 1, int((now - start) * self.fps) + 1)
            count = min(due - next_idx, max_fill)
            try:
                for _ in range(count):
                    self._encoder.write(frame)
                    self._frame_count += 1
            except Exception as exc:  # noqa: BLE001
                self._set_error(f"写入编码器失败：{exc}")
                break
            if self._encoder.poll() is not None:
                detail = self._encoder.stderr_text
                self._set_error("编码器意外退出" + (f"：{detail}" if detail else ""))
                break
            next_idx = due

    def _close_grabber(self) -> None:
        if self._grabber is not None:
            try:
                self._grabber.close()
            except Exception:  # noqa: BLE001
                pass

    def stop(self) -> Path:
        if self._thread is None:
            raise RecordError("录屏尚未启动")
        self._stop_evt.set()
        self._thread.join(timeout=5)
        if self._thread.is_alive():
            self._set_error("录屏线程停止超时")
        if (self._error is None and self._frame_count == 0
                and self._grabber is not None and self._encoder is not None):
            try:
                self._encoder.write(self._grabber.grab())
                self._frame_count += 1
            except Exception as exc:  # noqa: BLE001
                self._set_error(f"抓取首帧失败：{exc}")
        rc = -1
        if self._encoder is not None:
            if self._thread.is_alive():
                self._encoder.terminate()
            rc = self._encoder.finish()
        self._finished = True
        self._close_grabber()
        output = self.output
        if self._error is not None:
            if output is not None:
                output.unlink(missing_ok=True)
            raise RecordError(self._error)
        if (rc != 0 or output is None or not output.is_file()
                or output.stat().st_size == 0):
            detail = self._encoder.stderr_text if self._encoder else ""
            if output is not None:
                output.unlink(missing_ok=True)
            raise RecordError(
                f"录屏编码失败（返回码 {rc}）" + (f"：{detail}" if detail else ""))
        log.info("录屏已保存：%s（%d 帧）", output, self._frame_count)
        return output

    def discard(self) -> None:
        self._stop_evt.set()
        if self._thread is not None:
            self._thread.join(timeout=3)
        if self._encoder is not None:
            self._encoder.terminate()
        self._finished = True
        self._close_grabber()
        if self.output is not None:
            self.output.unlink(missing_ok=True)
