# snapflow

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Release](https://img.shields.io/github/v/release/Jerrylee2044/snapflow)](https://github.com/Jerrylee2044/snapflow/releases)

Ubuntu 桌面截图与录屏工具：**X11 优先（mss），Wayland 经 XDG Portal / grim 兜底**。

单层交互——按下快捷键后，覆盖层顶部正中央显示「截屏 / 录屏」模式按钮，
**默认截屏**：截屏模式直接框选并进入内联标注工具条（矩形、箭头、文字、马赛克）；
录屏模式先选「录屏」再框选，随后通过「开始 / 位置 / 分辨率」准备条开始录制，
录制中支持暂停/继续、停止。

```
Alt+A（可自定义） → 顶部「截屏 / 录屏」模式按钮（默认截屏）
  截屏：拖拽框选 → 标注 → Enter 复制 / Ctrl+Enter 保存
  录屏：点「录屏」→ 拖拽框选 → 开始（可选位置/分辨率）
        → 录制中支持 暂停/继续/停止
```

## 特性

- **单层交互**：按下 Alt+A 即在屏幕顶部正中央显示固定「截屏 / 录屏」模式按钮，
  默认截屏；截屏框选后直接进入内联标注工具条（矩形 / 箭头 / 文字 / 马赛克，
  6 色预选，撤销），没有独立编辑窗口；所有功能栏统一扁平暗色风格
- **区域录屏**：点「录屏」后框选区域，出现「开始 / 位置 / 分辨率」准备条；
  开始后选区外侧显示红色边界框（点击穿透、不会被录进视频），悬浮控制条支持
  暂停/继续/停止，并显示计时与输出分辨率
- **录制中实时标注**：录屏时提供与截屏一致的矩形 / 箭头 / 文字 / 马赛克工具条
  （6 色、撤销、清空）；默认「鼠标」模式点击穿透桌面，选择工具后即可在选区
  实时绘制并写入视频，按 V 或点「鼠标」随时切回桌面操作
- **分辨率与位置**：分辨率支持 原始 / 1080p / 720p / 480p（等比缩小、不放大），
  保存位置可在准备条中选择并自动记住；默认可选 `~/Videos/录屏/`
- **顺手操作**：R / A / T / M 切工具、右键取消、双击选区内直接复制、
  拖角随时改选区，文字框 Esc 放弃输入
- **即时响应**：截图先预缩放缓存，拖动选区时只重绘变化区域，
  1080p 下整帧绘制约 1 ms（原来约 3.5 ms），标注不再有拖影感
- **Enter 复制到剪贴板**：wl-copy（Wayland）/ xclip（X11）/ Qt 三级兜底，
  主程序退出后剪贴板内容仍然可用
- **Ctrl+Enter 直接保存**：无弹窗，按时间戳落到 `~/Pictures/截图/`
- **Wayland 可用**：GNOME/KDE 经 XDG Portal（先静默、失败自动回退交互模式），
  wlroots 系合成器（sway / Hyprland）用 grim，X11 用 mss，运行期失败自动降级
- **全局快捷键**：X11 内置热键守护（零额外依赖的 XGrabKey 实现）；
  Wayland 绑定桌面自定义快捷键（README 附 gsettings 一键配置）
- **插件接口**：`on_captured` / `on_edited` / `before_save` 三个钩子，
  为 OCR、自动打码等能力预留，单个插件出错自动隔离

## 安装

### deb 包（推荐）

从 [Releases](https://github.com/Jerrylee2044/snapflow/releases) 下载
`snapflow_x.y.z-1_all.deb`：

```bash
sudo apt install ./snapflow_0.4.0-1_all.deb   # 自动处理依赖
```

安装后 `snapflow` 命令可用，应用菜单中也能找到 Snapflow 图标。

### 从源码运行

```bash
sudo apt install python3-pyqt6 python3-dbus-next python3-pip grim wl-clipboard xclip \
  gstreamer1.0-tools gstreamer1.0-plugins-base gstreamer1.0-plugins-good
pip install --user mss        # mss 不在 apt 源中；遇 PEP 668 报错加 --break-system-packages

git clone https://github.com/Jerrylee2044/snapflow.git && cd snapflow
python3 main.py capture       # 立即截一次
```

## 使用

```bash
snapflow trigger              # 通知常驻 daemon 截图（桌面快捷键绑定这个，响应最快）
snapflow daemon               # 常驻：本地 socket + X11 全局热键
snapflow daemon --hotkey Print  # X11 换成 PrintScreen
snapflow capture              # 立即截一次（进程内完成，适合测试/无 daemon 环境）
python3 -m snapflow capture   # 源码方式运行
```

安装 deb 后，登录时会通过 `/etc/xdg/autostart/snapflow.desktop` 自动拉起
`snapflow daemon`。快捷键只发一条本地 socket 消息（~1ms），截图立即开始，
省掉每次冷启动 Python/Qt 的 300–500ms。

### 操作与快捷键

| 操作 | 说明 |
| --- | --- |
| Alt+A | 打开覆盖层，顶部正中央显示「截屏 / 录屏」，默认截屏模式 |
| 顶部「截屏 / 录屏」 | 随时切换模式；已有选区时保留选区 |
| 截屏模式拖拽 | 直接框选并进入标注工具条 |
| 录屏模式拖拽 | 框选后显示录屏准备条（开始 / 位置 / 分辨率） |
| 录屏「开始」/ Enter | 开始录制选区，显示选区红框与悬浮控制条 |
| 录屏「位置」 | 选择保存目录，并写入配置记住 |
| 录屏「分辨率」 | 原始 / 1080p / 720p / 480p（等比缩小、不放大） |
| 录制中「暂停 / 继续」/ 空格 | 暂停或继续录制，暂停时间不计入视频 |
| 录制中标注工具栏 | 鼠标 / 矩形 / 箭头 / 文字 / 马赛克，6 色、撤销、清空 |
| 录制中 R / A / T / M、V | 切换矩形 / 箭头 / 文字 / 马赛克，V 或 Esc 回到鼠标穿透 |
| 录制中「停止」/ Esc | 停止并保存 WebM |
| 录制中再按 Alt+A | 停止并保存（再次触发快捷键） |
| 拖拽选区边框/角 | 调整选区大小（8 个手柄） |
| 在选区外拖拽 | 重新框选（截屏清空已有标注；录屏回到准备条） |
| 工具条 | 矩形 / 箭头 / 文字 / 马赛克，6 色预选，撤销、保存、完成 |
| **R / A / T / M** | 切换到矩形 / 箭头 / 文字 / 马赛克 |
| 文字工具 | 点击选区后直接输入，回车确认；Esc 放弃本次输入 |
| **Enter**（截屏） | 复制到剪贴板并退出 |
| **Ctrl+Enter**（截屏） | 直接保存到 `~/Pictures/截图/` 并退出（无弹窗） |
| Alt+S | 同 Ctrl+Enter |
| Ctrl+C | 同 Enter |
| Ctrl+Z | 撤销上一笔标注 |
| 双击选区内 | 直接复制到剪贴板并退出 |
| 工具条"完成" / "保存" | 等同 Enter / Ctrl+Enter |
| 右键 / Esc | 取消当前操作并关闭覆盖层 |

### 录屏

按下 Alt+A 后点击顶部「● 录屏」，拖拽选定区域，选区旁出现准备条：
「开始」「位置」「分辨率」。选择保存目录和输出分辨率后点击「开始」（或按 Enter）
开始录制；选区外侧会显示一圈红色边界框提示录制范围，同时出现悬浮控制条
（红点闪烁、状态、计时、输出分辨率、「暂停/继续」「停止」）和实时标注工具栏
（鼠标 / 矩形 / 箭头 / 文字 / 马赛克，6 色、撤销、清空）。默认「鼠标」模式
点击穿透，可正常操作被录制桌面；选择任一绘图工具后即可在选区实时绘制，
标注会直接写入录制视频；按 V 或点「鼠标」恢复穿透。边界框点击穿透且画在选区
外侧，不会被录进视频。暂停期间不抓帧、不计入视频时长，继续后接着录。
默认输出 `~/Videos/录屏/snapflow_YYYYmmdd_HHMMSS.webm`
（VP8 + WebM），停止时弹出桌面通知告知保存路径。

编码优先使用 `gst-launch-1.0`（GStreamer，`vp8enc + webmmux`），没有时
退回 `ffmpeg`（`libvpx`）。两者都不可用时会提示安装：

```bash
sudo apt install gstreamer1.0-tools gstreamer1.0-plugins-base gstreamer1.0-plugins-good
# 或 sudo apt install ffmpeg
```

录屏参数可在 `~/.config/snapflow/config.json` 调整：

```jsonc
{
  "record_dir": "~/Videos/录屏",  // 保存目录，在准备条中点击「位置」选择后自动写入
  "record_fps": 15                // 帧率
}
```

### 绑定全局快捷键

**GNOME（Wayland 推荐）**，把 `Alt+A` 绑定到 `snapflow trigger`：

```bash
gsettings set org.gnome.settings-daemon.plugins.media-keys custom-keybindings \
  "['/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/custom1/']"
gsettings set org.gnome.settings-daemon.plugins.media-keys.custom-keybinding:/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/custom1/ \
  name 'Snapflow 截图'
gsettings set org.gnome.settings-daemon.plugins.media-keys.custom-keybinding:/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/custom1/ \
  command 'snapflow trigger'
gsettings set org.gnome.settings-daemon.plugins.media-keys.custom-keybinding:/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/custom1/ \
  binding '<Alt>a'
```

也可以走 GUI：设置 → 键盘 → 查看及自定义快捷键 → 自定义快捷键。
KDE：系统设置 → 快捷键 → 自定义快捷键。

**X11** 用内置守护即可：`snapflow daemon --hotkey "Alt+A"`。
守护优先用 XRecord 观察设备事件，不占用被动 grab，所以哪怕当前
有菜单/弹窗打开了键盘 grab（例如按菜单键弹出右键菜单），Alt+A
依然能唤起截图；XRecord 不可用时才退回 XGrabKey。

## Wayland 支持

后端按 **portal → grim → mss** 顺序组成候选链，运行期失败自动降级：

| 后端 | 适用场景 | 行为 |
| --- | --- | --- |
| `xdg-portal` | GNOME / KDE Wayland | 先 `interactive: false` 静默截全屏，失败回退系统截图 UI |
| `grim` | sway / Hyprland 等 wlroots 合成器 | 静默、无弹窗；GNOME 桌面自动跳过 |
| `mss` | X11 原生 | Wayland 下经 XWayland 只能抓到黑图，会被黑图守卫拒绝 |

无论走哪个后端，拿到全屏图后一律进入 snapflow 自己的框选层。

### 关于 GNOME 的截图快门闪光

GNOME 的 Portal 截图实现把 flash 参数硬编码为 `TRUE`
（[screenshotdialog.c](https://github.com/GNOME/xdg-desktop-portal-gnome/blob/main/src/screenshotdialog.c)），
Portal 协议没有关闭选项，所以快门的**音效**无法从应用侧阻止——它是系统事件音。

**但闪光和窗口打开动画可以跳过**：它们是 St 的 `ease` 动画，而 St 在
`org.gnome.desktop.interface enable-animations=false` 时把动画时长归零。
snapflow 默认在截图瞬间临时关闭系统动画，覆盖层出现 150ms 后自动恢复，
因此看不到快门闪光和窗口缩放。该行为可关闭：

```jsonc
// ~/.config/snapflow/config.json
{ "suppress_shutter_flash": false }
```

实现带 `atexit` 兜底，即使进程异常退出也会恢复动画设置。
如果你需要真正零闪烁且零延迟，X11 会话下的 mss 后端仍是首选。

snapflow 还会把闪光前后的等待压到最短：常驻 daemon 让触发只需一条
本地消息，授权缓存后跳过焦点窗口等待，实测按 `Alt+A` 到可框选约 0.5–0.6 秒。

### GNOME 首次使用的授权弹窗

GNOME 会把快捷键启动的 snapflow 识别为独立 app_id `snapflow`。首次使用时
可能弹出"允许截图？"授权框，**这是桌面环境的正常安全行为，不是 snapflow 的缺陷**，
点允许一次即可，之后静默截图。

快捷键启动的进程没有前台窗口，GNOME 会拒绝展示授权框（
`Only the focused app is allowed to show a system access dialog`）。
snapflow 会先显示一个 1×1 透明窗口取得焦点，保证授权框能弹出。
也可以直接预授予权限：

```bash
# 查看授权（screenshot 表）
gdbus call --session --dest org.freedesktop.impl.portal.PermissionStore \
  --object-path /org/freedesktop/impl/portal/PermissionStore \
  --method org.freedesktop.impl.portal.PermissionStore.Lookup screenshot screenshot
```

GNOME 48+ 的 Portal `interactive: true` 存在已知问题（xdg-desktop-portal-gnome
可能直接失败），"先静默后交互"的顺序正是为此设计。两种模式都失败时会给出
明确提示，而不是弹出黑屏。

## 插件接口

在 `~/.config/snapflow/plugins/` 放一个 `.py` 文件，定义名为 `PLUGIN` 的对象，
实现以下任意钩子（全部可选）：

```python
class MyPlugin:
    def on_captured(self, image):        # 全屏截图后，可返回替换图像
        return image

    def on_edited(self, image):          # 编辑完成后（复制/保存前）
        return image                     # OCR / 自动打码挂这里

    def before_save(self, image, path):  # 写盘前通知
        pass

PLUGIN = MyPlugin()
```

所有钩子在 GUI 线程同步调用，耗时操作请自行转后台；单个插件异常会被隔离。
示例见 `examples/plugins/mirror_save.py`。

## 架构

```
snapflow/
├── backends/          # 截图后端：portal.py（dbus-next）、wayland_grim.py、x11_mss.py
│   └── __init__.py    # 候选链与降级策略
├── ui/overlay.py      # 全屏覆盖层：模式按钮 + 框选 + 标注工具条 + 录屏准备条
├── ui/recording_bar.py # 录屏悬浮控制条（计时/暂停/停止）+ 选区边界框
├── ui/recording_annotations.py # 录屏实时标注层（透明覆盖）+ 标注工具栏
├── annotations.py     # 矩形 / 箭头 / 文字 / 马赛克的图元与绘制
├── recording.py       # 选区录屏：mss 抓帧 → GStreamer/ffmpeg 编码 WebM
├── app.py             # 流程控制器：抓屏 → 覆盖层 → 复制/保存 / 录屏
├── clipboard.py       # wl-copy / xclip / Qt 三级兜底
├── hotkey.py          # X11 全局热键（ctypes 直调 XGrabKey）
├── ipc.py             # 常驻 daemon 的本地 socket 触发器（快捷键 → daemon）
├── plugins/           # 插件协议与注册表
└── __main__.py        # CLI：capture / daemon
```

设计取舍：

- 截图与标注同层完成，避免窗口切换导致的焦点与光标状态问题
- 标注统一存图像像素坐标，HiDPI 下按缩放系数换算，输出始终是原分辨率
- Portal 调用前先 AddMatch 订阅 `Response` 信号，再发请求，消除竞态
- 后端失败即降级，但用户主动取消（Portal code=1）不降级，避免取消失败后
  又弹出黑屏

## 构建 deb

```bash
./scripts/build-deb.sh        # 输出 dist/snapflow_<version>-1_all.deb
```

脚本自动 vendor mss（apt 源中没有该包）、生成图标与桌面文件，
重新构建时记得同步 `snapflow/__init__.py` 中的版本号。

## 开发

```bash
QT_QPA_PLATFORM=offscreen python3 test/smoke_test.py
```

冒烟测试覆盖：候选链顺序、Portal mock（请求路径 / Response 信号 /
file:// URI 解码）、覆盖层的框选与截屏/录屏菜单、三类标注、马赛克像素验证、
工具快捷键 / 右键取消 / 双击复制 / 文字框 Esc、缓存渲染像素校验、
选区像素坐标换算、模式优先流程、录屏准备条参数、分辨率缩放、
录屏编码输出 WebM 与时长/帧率元数据、暂停/继续、录屏控制条与选区边界框、
录屏实时标注（四类工具、撤销/清空、鼠标穿透）、插件钩子、Wayland 热键拒绝。

## 多显示器

按下快捷键后，**每块屏幕都会显示一个覆盖层**（各自是这块屏的裁剪图），
在哪个屏幕上拖拽就截哪个屏幕；一旦你在某块屏上开始操作，其它屏的覆盖层
会自动关闭。图像按单屏比例显示，不会把多屏拼成一张图压进单屏而变形。

不依赖"鼠标在哪块屏"的检测：Wayland 下应用无法可靠获取全局光标位置
（XWayland 的指针坐标只随 X11 窗口更新，读到的是过期值），多覆盖层方案
彻底绕开了这个坑。

## 已知限制

- 录屏无音频，也不含鼠标指针（mss 抓帧）；默认 15 fps，高帧率可在配置中调整
- 录屏中的马赛克基于绘制瞬间的屏幕快照像素化，是静态遮罩
- Wayland 下录屏走截图后端逐帧抓取，portal 帧率较低；高帧率录屏建议 X11
- 文字标注暂不支持选中后二次编辑，Ctrl+Z 可回退
- Wayland 下每块屏幕各有一个全屏覆盖层，但窗口落到哪块屏由合成器决定
  （Qt/Wayland 不允许应用自由定位窗口）；X11 多屏正常
- 无 OCR、无自动打码（插件接口已预留）
- Wayland 下应用无法自行注册全局热键，需桌面环境绑定

## 许可

[MIT](LICENSE)。打包内置的 [mss](https://github.com/BoboTiG/python-mss) 同为 MIT。
