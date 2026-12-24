"""统一的扁平暗色界面样式：所有功能栏与菜单共用同一套颜色和尺寸。"""

from __future__ import annotations

PANEL_BG = "#202124"
PANEL_BG_ALT = "#2a2d31"
PANEL_BORDER_COLOR = "#3c4043"
PANEL_BORDER = f"1px solid {PANEL_BORDER_COLOR}"
PANEL_RADIUS = 6
BUTTON_RADIUS = 4

TEXT = "#e8eaed"
MUTED = "#9aa0a6"
ACCENT = "#0a84ff"
ACCENT_HOVER = "#2b95ff"
DANGER = "#ff3b30"
DANGER_HOVER = "#ff5a4f"
HOVER_BG = "#3c4043"
PRESSED_BG = "#4a4e53"
NEUTRAL_BTN_BG = "#35383c"
NEUTRAL_BTN_HOVER = "#45494d"

PANEL_QSS = (
    f"background: {PANEL_BG};"
    f" border: {PANEL_BORDER};"
    f" border-radius: {PANEL_RADIUS}px;"
)

BUTTON_QSS = (
    f"QPushButton {{ color: {TEXT}; background: transparent; border: none;"
    f"  padding: 5px 10px; font-size: 13px;"
    f"  border-radius: {BUTTON_RADIUS}px; }}"
    f"QPushButton:hover {{ background: {HOVER_BG}; }}"
    f"QPushButton:pressed {{ background: {PRESSED_BG}; }}"
    f"QPushButton:disabled {{ color: #6b7075; background: transparent; }}"
    f"QPushButton[active=\"true\"] {{ background: {ACCENT}; color: white; }}"
)

HINT_QSS = f"color: {MUTED}; font-size: 11px; padding-left: 6px;"

COMBO_QSS = (
    f"QComboBox {{ color: {TEXT}; background: {PANEL_BG_ALT};"
    f"  border: 1px solid {PANEL_BORDER_COLOR};"
    f"  border-radius: {BUTTON_RADIUS}px; padding: 3px 8px;"
    "  font-size: 12px; min-height: 18px; }"
    "QComboBox:hover { border-color: #5f6368; }"
    f"QComboBox QAbstractItemView {{ background: {PANEL_BG}; color: {TEXT};"
    f"  border: 1px solid {PANEL_BORDER_COLOR}; outline: 0;"
    f"  selection-background-color: {ACCENT}; }}"
)
