"""Qt 主题：配色、字体、半透明参数与 Fusion 样式表。

Theme 只保存数据；apply_theme 负责把深色配色应用到 QApplication。画布使用的
颜色以 QColor 传入，空域 / 禁区 / 轨道高亮的填充使用真正的 alpha 通道。
"""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtWidgets import QApplication

import config


@dataclass(frozen=True)
class Theme:
    # 基础
    bg: str = "#000000"
    panel: str = "#000000"
    panel_alt: str = "#141414"
    play_bg: str = "#000000"
    pane_bg: str = "#050505"
    lane_alt: str = "#000000"
    lane_alt2: str = "#0a0a0a"
    lane_border: str = "#2f2f2f"
    lane_border_strong: str = "#4d4d4d"
    lane_side_highlight: str = "#5b2d91"
    lane_temp_absent: str = "#3a0f0f"
    lane_temp_fading: str = "#66520e"
    lane_temp_highlight: str = "#9aa7bd"

    # 中性细分线（非 2/3/4 倍数位置）保持清晰可见，但更淡。
    grid_sub: str = "#676767"
    grid_sub_red: str = "#c46a6a"
    grid_sub_blue: str = "#6c90cc"
    grid_sub_green: str = "#69b57f"
    grid_beat: str = "#909090"
    grid_bar: str = "#bdbdbd"
    grid_label: str = "#808080"
    hgrid: str = "#333333"
    legal_border: str = "#7fa8ff"

    judge_line: str = "#ffffff"
    judge_glow: str = "#7aa2ff"

    note_white: str = "#ffffff"
    note_blue: str = "#4da6ff"
    note_line_width: int = 3

    region_fill: str = "#2f6df6"
    region_edge: str = "#3f8bff"
    forbidden_fill: str = "#e0392b"
    forbidden_edge: str = "#ff5140"
    slide_fill: str = "#25c06b"
    slide_edge: str = "#25e07f"
    slide_left_fill: str = "#e8c24a"
    slide_left_edge: str = "#ffd666"

    select: str = "#ffd166"
    pending: str = config.PENDING_COLOR
    rubber: str = "#8fb4ff"
    text: str = "#e8e8e8"
    text_dim: str = "#909090"
    text_warn: str = "#ffb454"
    accent: str = "#59b0ff"

    # 真半透明参数（0..1）。多个区域重叠时由 Qt 的 SourceOver 合成。
    slide_fill_alpha: float = 0.52
    pending_fill_alpha: float = 0.26
    clipboard_region_alpha: float = 0.34
    region_select_alpha: float = 0.24
    lane_highlight_alpha: float = 0.22
    lane_temp_highlight_alpha: float = 0.26
    rubber_alpha: float = 0.18
    grid_sub_alpha: float = 0.72
    grid_sub_width: float = 0.75
    grid_beat_width: float = 1.35
    grid_bar_width: float = 2.25
    # 叠加视图焦点图层：非焦点图层的整体不透明度（隐约可见）。
    focus_dim_alpha: float = 0.18

    # 字号（逻辑像素，QFont 按像素指定，保证不同 DPI 下布局一致）
    font_family: str = "Microsoft YaHei UI"
    font_small: int = 12
    font_normal: int = 13
    font_title: int = 18

    def font(self, size: int | None = None, bold: bool = False) -> QFont:
        """返回画布与控件使用的 QFont（字号单位为逻辑像素）。"""
        font = QFont(self.font_family)
        font.setPixelSize(int(size or self.font_normal))
        if bold:
            font.setBold(True)
        return font


DARK = Theme()


def with_alpha(color: str | QColor, alpha: float) -> QColor:
    """返回带 alpha 的 QColor；alpha 是 0..1。"""
    value = QColor(color)
    value.setAlphaF(max(0.0, min(1.0, float(alpha))))
    return value


def apply_theme(app: QApplication, theme: Theme) -> None:
    """把深色 Fusion 主题应用到整个 QApplication。"""
    app.setStyle("Fusion")
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor(theme.bg))
    palette.setColor(QPalette.ColorRole.WindowText, QColor(theme.text))
    palette.setColor(QPalette.ColorRole.Base, QColor(theme.panel_alt))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor(theme.panel))
    palette.setColor(QPalette.ColorRole.ToolTipBase, QColor(theme.panel_alt))
    palette.setColor(QPalette.ColorRole.ToolTipText, QColor(theme.text))
    palette.setColor(QPalette.ColorRole.Text, QColor(theme.text))
    palette.setColor(QPalette.ColorRole.Button, QColor(theme.panel_alt))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor(theme.text))
    palette.setColor(QPalette.ColorRole.BrightText, QColor(theme.note_white))
    palette.setColor(QPalette.ColorRole.Highlight, QColor(theme.accent))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor(theme.bg))
    palette.setColor(QPalette.ColorRole.PlaceholderText, QColor(theme.text_dim))
    palette.setColor(QPalette.ColorRole.Link, QColor(theme.accent))
    palette.setColor(QPalette.ColorRole.Mid, QColor(theme.lane_border))
    palette.setColor(QPalette.ColorRole.Dark, QColor(theme.lane_border))
    palette.setColor(QPalette.ColorRole.Light, QColor(theme.lane_border_strong))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, QColor(theme.text_dim))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, QColor(theme.text_dim))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText, QColor(theme.text_dim))
    app.setPalette(palette)
    app.setStyleSheet(_stylesheet(theme))


def _stylesheet(t: Theme) -> str:
    return f"""
    QMainWindow, QDialog, QWidget {{
        background-color: {t.panel};
        color: {t.text};
    }}
    QWidget#canvasHost {{ background-color: {t.panel}; }}
    QLabel[dim="true"] {{ color: {t.text_dim}; }}
    QLabel[heading="true"] {{ color: {t.accent}; font-weight: bold; }}
    QLabel[warn="true"] {{ color: {t.text_warn}; }}
    QToolBar {{
        background-color: {t.panel};
        border: none;
        border-bottom: 1px solid {t.lane_border};
        spacing: 4px;
        padding: 3px 6px;
    }}
    QToolBar::separator {{
        background: {t.lane_border};
        width: 1px;
        margin: 4px 4px;
    }}
    QToolButton, QPushButton {{
        background-color: {t.panel_alt};
        color: {t.text};
        border: 1px solid {t.lane_border};
        border-radius: 2px;
        padding: 5px 9px;
    }}
    QToolButton:hover, QPushButton:hover {{ background-color: {t.lane_border}; }}
    QToolButton:pressed, QPushButton:pressed {{ background-color: {t.accent}; color: {t.bg}; }}
    QToolButton:checked {{ background-color: {t.accent}; color: {t.bg}; }}
    QToolButton:disabled, QPushButton:disabled {{ color: {t.text_dim}; background-color: {t.panel}; }}
    QToolButton#playButton {{
        background-color: {t.accent};
        color: {t.bg};
        font-weight: bold;
        padding: 5px 11px;
    }}
    QToolButton#playButton:hover {{ background-color: {t.judge_glow}; }}
    QToolButton::menu-indicator {{ width: 9px; margin-left: 3px; }}
    QMenu {{
        background-color: {t.panel_alt};
        color: {t.text};
        border: 1px solid {t.lane_border};
        padding: 4px;
    }}
    QMenu::item {{ padding: 5px 30px 5px 12px; background: transparent; }}
    QMenu::item:selected {{ background-color: {t.accent}; color: {t.bg}; }}
    QMenu::item:disabled {{ color: {t.text_dim}; }}
    QMenu::separator {{ height: 1px; background: {t.lane_border}; margin: 4px 8px; }}
    QLineEdit, QSpinBox, QDoubleSpinBox, QPlainTextEdit, QTextEdit,
    QListWidget, QTableWidget, QTreeWidget, QComboBox {{
        background-color: {t.bg};
        color: {t.text};
        border: 1px solid {t.lane_border};
        selection-background-color: {t.accent};
        selection-color: {t.bg};
        padding: 3px;
    }}
    QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QPlainTextEdit:focus,
    QTextEdit:focus, QListWidget:focus, QTableWidget:focus, QComboBox:focus {{
        border: 1px solid {t.accent};
    }}
    QComboBox QAbstractItemView, QListWidget, QTableWidget {{
        background-color: {t.bg};
        alternate-background-color: {t.panel_alt};
    }}
    QTableWidget {{ gridline-color: {t.lane_border}; }}
    QHeaderView::section {{
        background-color: {t.panel_alt};
        color: {t.text};
        border: 1px solid {t.lane_border};
        padding: 4px;
        font-weight: bold;
    }}
    QGroupBox {{
        border: 1px solid {t.lane_border};
        border-radius: 2px;
        margin-top: 9px;
        padding-top: 8px;
    }}
    QGroupBox::title {{
        subcontrol-origin: margin;
        left: 8px;
        padding: 0 4px;
        color: {t.accent};
    }}
    QCheckBox, QRadioButton {{ spacing: 6px; color: {t.text}; }}
    QScrollBar:vertical, QScrollBar:horizontal {{
        background: {t.bg};
        border: none;
        margin: 0;
    }}
    QScrollBar:vertical {{ width: 13px; }}
    QScrollBar:horizontal {{ height: 13px; }}
    QScrollBar::handle:vertical, QScrollBar::handle:horizontal {{
        background: #f0f0f0;
        min-height: 24px;
        min-width: 24px;
        border: 2px solid {t.bg};
        border-radius: 3px;
    }}
    QScrollBar::handle:vertical:hover, QScrollBar::handle:horizontal:hover {{ background: #ffffff; }}
    QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
    QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
    QScrollBar#vscroll {{ width: 13px; background: {t.panel}; }}
    QSplitter::handle {{ background: transparent; }}
    QStatusBar {{
        background-color: {t.panel};
        color: {t.text};
        border-top: 1px solid {t.lane_border};
    }}
    QStatusBar::item {{ border: none; }}
    QStatusBar QLabel {{ padding: 0 5px; }}
    QProgressBar {{
        background-color: {t.bg};
        border: 1px solid {t.lane_border};
        border-radius: 2px;
        text-align: center;
        color: {t.text};
    }}
    QProgressBar::chunk {{ background-color: {t.accent}; }}
    QToolTip {{ background-color: {t.panel_alt}; color: {t.text}; border: 1px solid {t.lane_border}; }}
    """
