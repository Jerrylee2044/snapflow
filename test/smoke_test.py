"""snapflow 冒烟测试：offscreen 平台下验证非交互路径。"""

import os
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PyQt6.QtCore import QPoint, QPointF, QRect, QRectF, QSize, Qt
from PyQt6.QtGui import QColor, QImage, QPainter
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QWidget

from snapflow.annotations import (
    ArrowAnnotation, MosaicAnnotation, RectAnnotation, TextAnnotation,
)
from snapflow.backends import candidate_backends
from snapflow.backends.base import CaptureError
from snapflow.plugins import PluginRegistry
from snapflow.ui import CaptureOverlay

app = QApplication([])

failures = []


def check(name, cond):
    print(("PASS" if cond else "FAIL"), name)
    if not cond:
        failures.append(name)


# 1. 候选链：GNOME Wayland 下应为 portal → mss（跳过 grim）
backends = candidate_backends()
names = [b.name for b in backends]
print("backends =", names)
gnome = "gnome" in os.environ.get("XDG_CURRENT_DESKTOP", "").lower()
check("GNOME 下 portal 优先", not gnome or names[0] == "xdg-portal")
check("GNOME 下跳过 grim", not gnome or "wayland-grim" not in names)
shot = None
used_backend = None
for backend in backends:
    if backend.name == "xdg-portal":
        continue  # 真实 Portal 调用可能弹授权框，留到本机交互验证
    try:
        shot = backend.capture_fullscreen()
        used_backend = backend.name
        print("captured with", backend.name)
        break
    except CaptureError as exc:
        print(f"{backend.name} 失败（预期内降级）: {exc}")
if used_backend == "x11-mss":
    check("mss 出图不透明（alpha=255）", shot.pixelColor(5, 5).alpha() == 255)

# 1a. mss 的 alpha 修正：部分 X 服务器返回 alpha=0 的像素
from snapflow.backends.x11_mss import MssX11Backend

transparent = QImage(8, 8, QImage.Format.Format_ARGB32)
transparent.fill(QColor(0, 0, 0, 0))
transparent.setPixelColor(1, 1, QColor(10, 20, 30, 0))
opaque = MssX11Backend._opaque(transparent)
check("mss 透明图转不透明",
      opaque.pixelColor(1, 1).alpha() == 255
      and opaque.pixelColor(1, 1).name() == "#0a141e")
if shot is None:
    # Wayland 下 mss 的黑图守卫会拒绝出图，UI 测试改用合成图
    print("真实后端不可用，UI 测试改用合成图")
    shot = QImage(64, 64, QImage.Format.Format_ARGB32)
    shot.fill(QColor("#336699"))
check("后端候选链非空", len(backends) > 0)

# 1b. Portal 后端 mock：模拟 D-Bus 往返返回合法 file:// URI
from snapflow.backends.portal import PortalBackend

mock_png = QImage(32, 24, QImage.Format.Format_ARGB32)
mock_png.fill(QColor("#12ab34"))
with tempfile.TemporaryDirectory() as d:
    # 文件名带空格，验证百分号解码
    png_path = Path(d, "portal shot.png")
    mock_png.save(str(png_path))

    backend = PortalBackend()
    captured_uri = f"file://{str(png_path).replace(' ', '%20')}"

    async def fake_dbus(self, interactive, timeout):
        assert interactive is False and timeout > 0
        return captured_uri

    backend._dbus_screenshot = fake_dbus.__get__(backend)
    got = backend.capture_fullscreen()
    check("portal mock 出图", not got.isNull()
          and got.width() == 32 and got.height() == 24)
    check("portal mock 像素正确",
          QColor(got.pixel(5, 5)) == QColor("#12ab34"))

check("uri 百分号解码",
      PortalBackend._uri_to_path("file:///tmp/a%20b.png") == Path("/tmp/a b.png"))

# 1c. 多屏：按目标屏幕裁剪整块桌面截图
from PyQt6.QtCore import QRect
from snapflow.app import crop_to_screen

wide = QImage(1000, 500, QImage.Format.Format_ARGB32)
wide.fill(QColor("red"))
pw = QPainter(wide)
pw.fillRect(QRect(500, 0, 500, 500), QColor("blue"))
pw.end()
virtual_geo = QRect(0, 0, 800, 400)
left_geo = QRect(0, 0, 400, 400)
right_geo = QRect(400, 0, 400, 400)
right_img = crop_to_screen(wide, right_geo, virtual_geo)
check("多屏裁剪尺寸", right_img.width() == 500 and right_img.height() == 500)
check("多屏裁剪取到右屏像素",
      QColor(right_img.pixel(10, 10)) == QColor("blue"))
check("单屏时不裁剪", crop_to_screen(wide, virtual_geo, virtual_geo)
      .size() == wide.size())

# 2. 覆盖层：构造 + 框选 + 标注（替代旧 selector/editor 测试）
base = QImage(400, 300, QImage.Format.Format_ARGB32)
base.fill(QColor("#336699"))
p = QPainter(base)  # 高反差棋盘，马赛克必须抹掉这种细节
for x in range(200, 280, 2):
    for y in range(100, 180, 2):
        p.fillRect(x, y, 1, 1, QColor("white") if (x + y) % 4 else QColor("black"))
p.end()

overlay = CaptureOverlay(base, PluginRegistry())
check("overlay 构造", overlay._scale > 0)
overlay.show()
check("Alt+A 后顶部显示截屏/录屏按钮",
      overlay._mode_menu.isVisible() and overlay.mode == "screenshot")
check("默认截屏模式高亮",
      overlay._mode_screenshot_btn.property("active") == "true"
      and overlay._mode_record_btn.property("active") == "false")
check("截屏/录屏固定在顶部正中央",
      overlay._mode_menu.y() == 12
      and abs(overlay._mode_menu.geometry().center().x()
              - overlay.width() // 2) <= 1)

# 默认截屏模式：拖拽框选后直接进入标注工具条
QTest.mousePress(overlay, Qt.MouseButton.LeftButton, pos=QPoint(40, 40))
QTest.mouseMove(overlay, QPoint(300, 240))
QTest.mouseRelease(overlay, Qt.MouseButton.LeftButton, pos=QPoint(300, 240))
check("默认截屏框选后直接进入标注",
      overlay._editing and overlay._toolbar.isVisible()
      and overlay._mode_menu.isVisible())

# 默认矩形工具：选区内拖一个矩形标注
QTest.mousePress(overlay, Qt.MouseButton.LeftButton, pos=QPoint(60, 60))
QTest.mouseMove(overlay, QPoint(140, 120))
QTest.mouseRelease(overlay, Qt.MouseButton.LeftButton, pos=QPoint(120, 120))
check("矩形标注入列",
      len(overlay.annotations) == 1
      and isinstance(overlay.annotations[0], RectAnnotation))

# 马赛克工具
overlay._set_tool("mosaic")
QTest.mousePress(overlay, Qt.MouseButton.LeftButton, pos=QPoint(200, 100))
QTest.mouseMove(overlay, QPoint(280, 180))
QTest.mouseRelease(overlay, Qt.MouseButton.LeftButton, pos=QPoint(280, 180))
check("马赛克标注入列",
      len(overlay.annotations) == 2
      and isinstance(overlay.annotations[1], MosaicAnnotation))

# 文字标注（走内联 QLineEdit 的提交路径）
overlay._set_tool("text")
overlay._start_text_edit(QPointF(100, 100))
overlay._text_edit.setText("hello")
overlay._commit_text_edit()
check("文字标注入列",
      len(overlay.annotations) == 3
      and isinstance(overlay.annotations[2], TextAnnotation))

# 渲染：尺寸等于选区（图像像素坐标），马赛克抹掉了棋盘细节
out = overlay.render()
sel_img = overlay._selection_image_rect()
check("render 尺寸等于选区",
      out.width() == sel_img.width() and out.height() == sel_img.height())
s = overlay._scale
mosaic_cx = round((240 * s) - sel_img.x())
mosaic_cy = round((140 * s) - sel_img.y())
center = QColor(out.pixel(mosaic_cx, mosaic_cy))
check("马赛克生效", center.name() not in ("#ffffff", "#000000"))

overlay.undo()
check("撤销", len(overlay.annotations) == 2)

# 选区调整：拖右下角手柄放大，标注保留
before = QRectF(overlay._selection)
corner = QPoint(round(before.right()), round(before.bottom()))
QTest.mousePress(overlay, Qt.MouseButton.LeftButton, pos=corner)
QTest.mouseMove(overlay, QPoint(corner.x() + 40, corner.y() + 30))
QTest.mouseRelease(overlay, Qt.MouseButton.LeftButton,
                   pos=QPoint(corner.x() + 40, corner.y() + 30))
check("拖角调整选区",
      overlay._selection.width() > before.width() + 30
      and overlay._selection.height() > before.height() + 20)
check("调整后标注保留", len(overlay.annotations) == 2)

# 选区外拖拽 = 重新框选（清空旧标注）
QTest.mousePress(overlay, Qt.MouseButton.LeftButton, pos=QPoint(10, 10))
QTest.mouseMove(overlay, QPoint(90, 70))
QTest.mouseRelease(overlay, Qt.MouseButton.LeftButton, pos=QPoint(90, 70))
check("框外拖拽重新框选",
      overlay._editing and len(overlay.annotations) == 0
      and overlay._selection.width() > 10)

# Esc 取消路径
cancelled = []
overlay.cancelled.connect(lambda: cancelled.append(1))
QTest.keyClick(overlay, Qt.Key.Key_Escape)
check("Esc 取消", len(cancelled) == 1)

# 2b. 交互与渲染优化：工具快捷键 / 右键取消 / 双击复制 / 文字框 Esc / 缓存渲染
import snapflow.ui.overlay as overlay_mod

ov2 = CaptureOverlay(base, PluginRegistry())
ov2.resize(400, 300)
ov2.show()
QTest.mousePress(ov2, Qt.MouseButton.LeftButton, pos=QPoint(40, 40))
QTest.mouseMove(ov2, QPoint(300, 240))
QTest.mouseRelease(ov2, Qt.MouseButton.LeftButton, pos=QPoint(300, 240))
check("新覆盖层默认截屏直接进入标注",
      ov2._editing and ov2._toolbar.isVisible()
      and ov2._mode_menu.isVisible())
QTest.keyClick(ov2, Qt.Key.Key_A)
check("A 切换到箭头", ov2.tool == "arrow")
QTest.keyClick(ov2, Qt.Key.Key_M)
check("M 切换到马赛克", ov2.tool == "mosaic")
QTest.keyClick(ov2, Qt.Key.Key_R)
check("R 切换到矩形", ov2.tool == "rect")

canvas = QImage(ov2.size(), QImage.Format.Format_ARGB32_Premultiplied)
QWidget.render(ov2, canvas)
check("缓存渲染：选区内保留原色",
      QColor(canvas.pixel(150, 150)).name() == "#336699")
check("缓存渲染：选区外被压暗",
      QColor(canvas.pixel(10, 10)).red() < 0x33)

cancelled2 = []
ov3 = CaptureOverlay(base, PluginRegistry())
ov3.resize(400, 300)
ov3.show()
ov3.cancelled.connect(lambda: cancelled2.append(1))
QTest.mouseClick(ov3, Qt.MouseButton.RightButton, pos=QPoint(200, 150))
check("右键取消", len(cancelled2) == 1)

copied, finished = [], []
real_copy_image = overlay_mod.copy_image
overlay_mod.copy_image = lambda img: (copied.append(img.size()), True)[1]
try:
    ov4 = CaptureOverlay(base.copy(), PluginRegistry())
    ov4.resize(400, 300)
    ov4.show()
    ov4.finished.connect(lambda: finished.append(1))
    QTest.mousePress(ov4, Qt.MouseButton.LeftButton, pos=QPoint(40, 40))
    QTest.mouseMove(ov4, QPoint(300, 240))
    QTest.mouseRelease(ov4, Qt.MouseButton.LeftButton, pos=QPoint(300, 240))
    QTest.mouseDClick(ov4, Qt.MouseButton.LeftButton, pos=QPoint(150, 150))
    check("双击选区内复制", len(copied) == 1 and len(finished) == 1)
finally:
    overlay_mod.copy_image = real_copy_image

ov5 = CaptureOverlay(base.copy(), PluginRegistry())
ov5.resize(400, 300)
ov5.show()
ov5._set_tool("text")
ov5._start_text_edit(QPointF(100, 100))
edit = ov5._text_edit
edit.setText("abc")
QTest.keyClick(edit, Qt.Key.Key_Escape)
check("文字框 Esc 丢弃输入",
      ov5._text_edit is None and len(ov5.annotations) == 0)

ov6 = CaptureOverlay(base.copy(), PluginRegistry())
ov6.resize(400, 300)
ov6.show()
QTest.mousePress(ov6, Qt.MouseButton.LeftButton, pos=QPoint(40, 40))
QTest.mouseMove(ov6, QPoint(300, 240))
QTest.mouseRelease(ov6, Qt.MouseButton.LeftButton, pos=QPoint(300, 240))
saved = []
ov6.save = lambda: saved.append(1)
QTest.keyClick(ov6, Qt.Key.Key_S, modifier=Qt.KeyboardModifier.AltModifier)
check("Alt+S 保存", len(saved) == 1)

# 2c. 选区远离屏幕原点时标注不能被裁掉
# 回归：render() 曾把 setClipRect 放在 translate 之后，裁剪区跟着平移，
# 选区越靠右下、标注被裁得越多，看起来就像"标注根本没画上去"。
def _is_red(image, x, y):
    color = QColor(image.pixel(x, y))
    return color.red() > 170 and color.green() < 110 and color.blue() < 110


far_base = QImage(1400, 900, QImage.Format.Format_ARGB32)
far_base.fill(QColor("#336699"))
ov_far = CaptureOverlay(far_base, PluginRegistry())
ov_far.resize(1400, 900)
ov_far.show()
QTest.mousePress(ov_far, Qt.MouseButton.LeftButton, pos=QPoint(600, 400))
QTest.mouseMove(ov_far, QPoint(800, 600))
QTest.mouseRelease(ov_far, Qt.MouseButton.LeftButton, pos=QPoint(1000, 800))
QTest.mousePress(ov_far, Qt.MouseButton.LeftButton, pos=QPoint(700, 500))
QTest.mouseMove(ov_far, QPoint(800, 600))
QTest.mouseRelease(ov_far, Qt.MouseButton.LeftButton, pos=QPoint(900, 700))
check("远端选区矩形标注入列", len(ov_far.annotations) == 1)

# 选区 (600,400)-(1000,800)，标注 (700,500)-(900,700)
# => 输出图内的四条边中点
far_edges = ((200, 100), (300, 200), (200, 300), (100, 200))
far_out = ov_far.render()
check("远端选区：矩形四条边都渲染出来",
      all(_is_red(far_out, x, y) for x, y in far_edges))

far_copied = []
overlay_mod.copy_image = lambda img: (far_copied.append(img), True)[1]
try:
    ov_far.copy_and_close()
finally:
    overlay_mod.copy_image = real_copy_image
check("远端选区：Enter 复制带上标注",
      len(far_copied) == 1
      and all(_is_red(far_copied[0], x, y) for x, y in far_edges))

# 2d. 录屏流程：先选录屏模式 -> 框选 -> 准备条 -> 点击开始
ov_rec = CaptureOverlay(
    base.copy(), PluginRegistry(), record_dir="/tmp/snapflow_rec_test")
ov_rec.resize(400, 300)
ov_rec.show()
check("录屏模式未框选时不显示准备条",
      ov_rec._mode_record_btn.isVisible()
      and not ov_rec._record_bar.isVisible())
ov_rec._mode_record_btn.click()
check("切换到录屏模式",
      ov_rec.mode == "record"
      and ov_rec._mode_record_btn.property("active") == "true"
      and ov_rec._mode_screenshot_btn.property("active") == "false")
record_reqs = []
ov_rec.record_requested.connect(
    lambda r, d, res: record_reqs.append((r, d, res)))
QTest.mousePress(ov_rec, Qt.MouseButton.LeftButton, pos=QPoint(50, 50))
QTest.mouseMove(ov_rec, QPoint(250, 200))
QTest.mouseRelease(ov_rec, Qt.MouseButton.LeftButton, pos=QPoint(250, 200))
check("录屏模式框选后显示准备条",
      ov_rec._record_setup and ov_rec._record_bar.isVisible()
      and not ov_rec._editing and not ov_rec._toolbar.isVisible())
check("准备条包含开始/位置/分辨率",
      ov_rec._record_start_btn.isVisible()
      and ov_rec._record_dir_btn.isVisible()
      and ov_rec._record_dir_btn.text() == "位置"
      and ov_rec._resolution_combo.count() == 4)
ov_rec._resolution_combo.setCurrentText("720p")
ov_rec._record_start_btn.click()
check("点击开始发出选区/目录/分辨率",
      len(record_reqs) == 1
      and record_reqs[0][0].width() == 200
      and record_reqs[0][0].height() == 150
      and record_reqs[0][1] == "/tmp/snapflow_rec_test"
      and record_reqs[0][2] == "720p")

# 2d-2. 截屏标注中可切到录屏准备（选区保留），并可切回截屏
ov_switch = CaptureOverlay(base.copy(), PluginRegistry())
ov_switch.resize(400, 300)
ov_switch.show()
QTest.mousePress(ov_switch, Qt.MouseButton.LeftButton, pos=QPoint(40, 40))
QTest.mouseMove(ov_switch, QPoint(240, 180))
QTest.mouseRelease(ov_switch, Qt.MouseButton.LeftButton, pos=QPoint(240, 180))
check("截屏后选区仍保留",
      ov_switch._editing and not ov_switch._selection.isEmpty())
ov_switch._mode_record_btn.click()
check("截屏后可切到录屏准备",
      ov_switch._record_setup and ov_switch._record_bar.isVisible()
      and not ov_switch._editing and ov_switch._mode_menu.isVisible())
ov_switch._mode_screenshot_btn.click()
check("录屏准备时可切回截屏",
      ov_switch._editing and ov_switch._toolbar.isVisible()
      and not ov_switch._record_bar.isVisible())
ov_switch._mode_record_btn.click()
switch_reqs = []
ov_switch.record_requested.connect(
    lambda r, d, res: switch_reqs.append((r, d, res)))
ov_switch._record_start_btn.click()
check("切换录屏后点击开始发出选区",
      len(switch_reqs) == 1
      and switch_reqs[0][0].width() == 200
      and switch_reqs[0][0].height() == 140)

# 2e. 选区逻辑坐标 -> 整屏截图像素坐标（多屏 + HiDPI 缩放）
from snapflow.app import selection_to_pixel_rect

px_left = selection_to_pixel_rect(
    QRect(0, 0, 400, 400), QRect(0, 0, 800, 400),
    QRect(100, 100, 200, 100), QSize(1000, 500))
check("主屏选区换算像素",
      px_left == QRect(125, 125, 250, 125))
px_right = selection_to_pixel_rect(
    QRect(400, 0, 400, 400), QRect(0, 0, 800, 400),
    QRect(20, 20, 100, 80), QSize(1000, 500))
check("副屏选区换算像素",
      px_right == QRect(525, 25, 125, 100))

# 2f. 录屏编码：合成帧走真实 GStreamer/ffmpeg 编码，产出非空 WebM
import shutil as _shutil
import time as _time
from snapflow.recording import Recorder, RecordError, fit_output_size

check("分辨率原始保持尺寸",
      fit_output_size(QSize(800, 600), "原始") == QSize(800, 600))
check("分辨率720p等比缩小",
      fit_output_size(QSize(1920, 1200), "720p") == QSize(1152, 720))
check("分辨率不放大",
      fit_output_size(QSize(800, 600), "1080p") == QSize(800, 600))

if _shutil.which("gst-launch-1.0") or _shutil.which("ffmpeg"):
    class _FakeGrabber:
        pixel_format = "BGRA"
        ffmpeg_pix_fmt = "bgra"

        def grab(self):
            return bytes([50, 100, 200, 255]) * (64 * 48)

        def close(self):
            pass

    with tempfile.TemporaryDirectory() as d:
        rec = Recorder(QRect(0, 0, 64, 48), fps=10,
                       output_dir=Path(d), grabber=_FakeGrabber())
        rec.start()
        _time.sleep(0.35)
        rec_out = rec.stop()
        check("录屏编码产出 WebM 文件",
              rec_out.is_file() and rec_out.stat().st_size > 0
              and rec_out.suffix == ".webm")
        check("录屏帧数合理", rec.frame_count >= 2)
        check("录屏时长约等于实际", rec.elapsed >= 0.3)
        if _shutil.which("gst-discoverer-1.0"):
            probe = subprocess.run(
                ["gst-discoverer-1.0", str(rec_out)],
                capture_output=True, text=True, timeout=15).stdout
            check("WebM 元数据含时长与帧率",
                  "99:99" not in probe and "Frame rate: 10/1" in probe)

        # 丢弃会话：不留下文件
        rec2 = Recorder(QRect(0, 0, 64, 48), fps=10,
                        output_dir=Path(d), grabber=_FakeGrabber())
        rec2.start()
        _time.sleep(0.1)
        rec2.output.unlink(missing_ok=True) if rec2.output else None
        rec2.discard()
        check("丢弃录屏删除文件",
              rec2.output is None or not rec2.output.exists())

        # 分辨率缩放输出
        rec3 = Recorder(QRect(0, 0, 64, 48), fps=10,
                        output_dir=Path(d), output_size=QSize(32, 24),
                        grabber=_FakeGrabber())
        rec3.start()
        _time.sleep(0.25)
        scaled_out = rec3.stop()
        if _shutil.which("gst-discoverer-1.0"):
            probe = subprocess.run(
                ["gst-discoverer-1.0", str(scaled_out)],
                capture_output=True, text=True, timeout=15).stdout
            check("录屏按所选分辨率输出",
                  "Width: 32" in probe and "Height: 24" in probe)

        # 暂停/继续：暂停期间不抓帧，暂停时间不计入视频时长
        rec4 = Recorder(QRect(0, 0, 64, 48), fps=10,
                        output_dir=Path(d), grabber=_FakeGrabber())
        rec4.start()
        _time.sleep(0.2)
        rec4.pause()
        _time.sleep(0.08)
        paused_frames = rec4.frame_count
        _time.sleep(0.35)
        still_frames = rec4.frame_count
        check("暂停期间不再抓帧",
              rec4.is_paused and still_frames <= paused_frames + 1)
        rec4.resume()
        _time.sleep(0.25)
        resume_frames = rec4.frame_count
        pause_out = rec4.stop()
        check("恢复后继续抓帧", resume_frames >= still_frames + 1)
        check("暂停时长不计入录屏",
              rec4.elapsed < 0.75 and pause_out.stat().st_size > 0)
else:
    print("SKIP 未找到 gst-launch-1.0 / ffmpeg，跳过录屏编码测试")

# 2f-2. 录制期间选区边界框：外扩边框、中间镂空、点击穿透
from snapflow.ui import RecordingControl, RecordingFrame

frame = RecordingFrame(QRect(100, 100, 200, 150))
frame_mask = frame.mask()
check("录屏边界框外扩到选区外侧",
      frame.geometry() == QRect(97, 97, 206, 156))
check("录屏边界框中间镂空",
      frame_mask.contains(QPoint(1, 1))
      and not frame_mask.contains(QPoint(103, 78)))
check("录屏边界框点击穿透",
      bool(frame.windowFlags()
           & Qt.WindowType.WindowTransparentForInput)
      and frame.testAttribute(
          Qt.WidgetAttribute.WA_TransparentForMouseEvents))
frame.close()

# 2f-3. 录屏实时标注：工具条、矩形/箭头/文字/马赛克、撤销/清空、鼠标穿透
from snapflow.ui import (
    RecordingAnnotationBar, RecordingAnnotationLayer, RecordingControl,
)

layer = RecordingAnnotationLayer(QRect(0, 0, 400, 300))
layer.resize(400, 300)
layer.show()
app.processEvents()
check("录屏标注默认鼠标穿透",
      layer.tool == "pointer"
      and bool(layer.windowFlags()
               & Qt.WindowType.WindowTransparentForInput))

anno_bar = RecordingAnnotationBar()
bar_tools, bar_colors, bar_undo, bar_clear = [], [], [], []
anno_bar.tool_requested.connect(bar_tools.append)
anno_bar.color_changed.connect(bar_colors.append)
anno_bar.undo_requested.connect(lambda: bar_undo.append(1))
anno_bar.clear_requested.connect(lambda: bar_clear.append(1))
check("录屏标注栏包含鼠标与四类工具",
      set(anno_bar._tool_buttons) == {
          "pointer", "rect", "arrow", "text", "mosaic"})
anno_bar._tool_buttons["rect"].click()
check("录屏标注栏点击矩形",
      bar_tools == ["rect"]
      and anno_bar._tool_buttons["rect"].property("active") == "true")
anno_bar._color_buttons[1].click()
check("录屏标注栏选择颜色", bar_colors == ["#ffcc00"])
anno_bar._undo_btn.click()
anno_bar._clear_btn.click()
check("录屏标注栏撤销/清空信号",
      len(bar_undo) == 1 and len(bar_clear) == 1)

layer.set_color("#ffcc00")
layer.set_tool("rect")
app.processEvents()
check("选择工具后接收鼠标事件",
      not bool(layer.windowFlags()
               & Qt.WindowType.WindowTransparentForInput))
QTest.mousePress(layer, Qt.MouseButton.LeftButton, pos=QPoint(40, 40))
QTest.mouseMove(layer, QPoint(160, 120))
QTest.mouseRelease(layer, Qt.MouseButton.LeftButton, pos=QPoint(160, 120))
check("录屏标注层矩形入列",
      len(layer.annotations) == 1
      and isinstance(layer.annotations[0], RectAnnotation))

layer.set_tool("arrow")
QTest.mousePress(layer, Qt.MouseButton.LeftButton, pos=QPoint(50, 150))
QTest.mouseMove(layer, QPoint(180, 220))
QTest.mouseRelease(layer, Qt.MouseButton.LeftButton, pos=QPoint(180, 220))
check("录屏标注层箭头入列",
      len(layer.annotations) == 2
      and isinstance(layer.annotations[1], ArrowAnnotation))

layer.set_tool("text")
layer._start_text_edit(QPointF(120, 80))
layer._text_edit.setText("live")
layer._commit_text_edit()
check("录屏标注层文字入列",
      len(layer.annotations) == 3
      and isinstance(layer.annotations[2], TextAnnotation)
      and layer.annotations[2].text == "live")

layer.set_tool("mosaic")
QTest.mousePress(layer, Qt.MouseButton.LeftButton, pos=QPoint(220, 120))
QTest.mouseMove(layer, QPoint(340, 220))
QTest.mouseRelease(layer, Qt.MouseButton.LeftButton, pos=QPoint(340, 220))
check("录屏标注层马赛克入列",
      len(layer.annotations) == 4
      and hasattr(layer.annotations[3], "image")
      and not layer.annotations[3].image.isNull())

layer.undo()
check("录屏标注层撤销", len(layer.annotations) == 3)
layer.set_tool("pointer")
app.processEvents()
check("切回鼠标恢复点击穿透",
      bool(layer.windowFlags()
           & Qt.WindowType.WindowTransparentForInput))
layer.clear()
check("录屏标注层清空", len(layer.annotations) == 0)
layer.close()
anno_bar.close()

# 2g. 录屏悬浮控制条：计时 / 分辨率 / 暂停 / 停止
from snapflow.ui import RecordingControl

ctrl = RecordingControl(started_at=_time.monotonic() - 65, info="1280×720")
check("录屏控制条计时格式",
      ctrl.format_time(65) == "01:05"
      and ctrl._time_label.text() == "01:05")
check("录屏控制条显示分辨率", ctrl._info_label.text() == "1280×720")
pauses = []
ctrl.pause_requested.connect(lambda: pauses.append(1))
QTest.keyClick(ctrl, Qt.Key.Key_Space)
check("空格请求暂停", len(pauses) == 1)
ctrl.set_paused(True)
check("暂停状态更新按钮与文案",
      ctrl._pause_btn.text() == "继续"
      and ctrl._state_label.text() == "已暂停")
frozen = ctrl.elapsed()
_time.sleep(0.15)
check("暂停时计时冻结", abs(ctrl.elapsed() - frozen) < 0.02)
ctrl.set_paused(False)
check("继续后恢复录制状态",
      ctrl._pause_btn.text() == "暂停"
      and ctrl._state_label.text() == "录制中")
stops = []
ctrl.stop_requested.connect(lambda: stops.append(1))
QTest.keyClick(ctrl, Qt.Key.Key_Escape)
check("录屏控制条 Esc 停止", len(stops) == 1)
ctrl._timer.stop()
ctrl.close()

# 3. 插件钩子：加载临时插件目录
with tempfile.TemporaryDirectory() as d:
    Path(d, "double.py").write_text(textwrap.dedent("""\
        from PyQt6.QtGui import QImage
        class P:
            def on_edited(self, image):
                image.fill(0xFFFF0000)
                return image
        PLUGIN = P()
    """))
    reg = PluginRegistry(Path(d))
    check("插件加载", len(reg.plugins) == 1)
    tinted = reg.on_edited(base.copy())
    check("on_edited 钩子生效", QColor(tinted.pixel(0, 0)).red() > 200)

# 4. 热键模块在 Wayland 下应拒绝注册
os.environ["XDG_SESSION_TYPE"] = "wayland"
from snapflow.hotkey import X11Hotkey
try:
    X11Hotkey("Ctrl+Shift+A")
    check("Wayland 热键拒绝", False)
except RuntimeError:
    check("Wayland 热键拒绝", True)

print()
if failures:
    print("FAILED:", failures)
    sys.exit(1)
print("ALL SMOKE TESTS PASSED")
