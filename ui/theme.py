"""应用配色、预设主题和样式生成。"""
from __future__ import annotations

import json
import re
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QWidget

ACCENT = "#2563EB"

STYLE_TEMPLATE = """
/* 只给窗口本身刷画布底色。之前写成 "QMainWindow, QWidget" 会给每个控件都刷一遍，
   导致白色卡片里的容器控件和标签被涂成灰色，设置页「测试连接」那一行就是典型症状。 */
QMainWindow { background: @canvas; }
QWidget { color: @text; }
QLabel { background: transparent; }
/* 白色卡片内部的容器控件保持透明，避免出现灰色横条。 */
#testRow, #testRow QLabel, #chunkPanel, #secretEdit { background: transparent; }
QToolTip { background: @surface; color: @text; border: none; border-radius: 6px; padding: 5px 8px; }

/* ---------- 菜单与状态栏 ---------- */
QMenuBar { background: @surface; border-bottom: 1px solid @border; padding: 1px 6px; }
QMenuBar::item { padding: 4px 10px; border-radius: 6px; background: transparent; }
QMenuBar::item:selected { background: @hover; color: @accent_hover; }
QMenu { background: @surface; border: 1px solid @border; border-radius: 10px; padding: 6px; }
QMenu::item { padding: 7px 20px 7px 12px; border-radius: 7px; }
QMenu::item:selected { background: @hover; color: @accent_hover; }
QMenu::separator { height: 1px; background: @border; margin: 5px 8px; }
QStatusBar { background: @surface; border-top: 1px solid @border; color: @muted; padding: 2px 4px; }
QStatusBar::item { border: none; }
#statusDot { color: @muted; padding-right: 12px; }
/* 状态栏更新入口：检查中、最新、可更新、失败共用一个位置。 */
#updateChip { background: transparent; border: 1px solid transparent; border-radius: 8px; }
#updateChip:hover { background: @hover; }
#updateChip[state="available"] { border-color: @hover; background: @hover; }
#updateChip[state="error"] { border-color: @border; }
#updateChipText { color: @muted; }
#updateChipBar { background: @border; border: none; border-radius: 3px; }
#updateChipBar::chunk { background: @accent; border-radius: 3px; }

/* ---------- 顶部装饰与品牌区 ---------- */
#accentStrip { background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 @accent, stop:0.55 @accent, stop:1 @accent); }
#workspace { background: @canvas; }
#workspaceToolbar { background: transparent; }
#workspaceToolbar QLabel { background: transparent; }
#mutedLabel { color: @muted; }
#projectBadge { background: @hover; color: @accent_hover; border: 1px solid @hover; border-radius: 11px; padding: 3px 9px; font-weight: 600; }

#panelSegment { background: @raised; border: 1px solid @border; border-radius: 9px; }
#panelToggle { background: transparent; color: @muted; border: 1px solid transparent; border-radius: 7px; padding: 1px; }
#panelToggle:hover { background: @hover; color: @accent_hover; }
#panelToggle:checked { background: @surface; color: @accent_hover; border-color: @hover; }
#panelToggle:focus { border-color: @accent; }

/* ---------- 三栏卡片 ---------- */
#panel, #chatPanel { background: @surface; border: 1px solid @border; border-radius: 8px; }
#sectionTitle { font-size: 13px; font-weight: 600; color: @text; }
#emptyStateTitle { font-size: 22px; font-weight: 600; color: @text; }
#sectionHeading, #sectionHeading QLabel, #sectionIcon { background: transparent; }
QFrame#panelDivider { background: @border; border: none; }

/* ---------- 按钮 ---------- */
QPushButton { background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 @accent, stop:1 @accent); color: @on_accent; border: none; border-radius: 8px; padding: 7px 14px; font-weight: 500; }
QPushButton:hover { background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 @accent_hover, stop:1 @accent_hover); }
QPushButton:pressed { background: @accent_hover; }
QPushButton:disabled { background: @border; color: @on_accent; }
#evidenceToggle { text-align: left; }
#ghostButton, #evidenceToggle { background: @raised; color: @muted; border: 1px solid @border; font-weight: 500; }
#ghostButton:hover, #evidenceToggle:hover { background: @hover; color: @accent_hover; border-color: @hover; }
#ghostButton:pressed, #evidenceToggle:pressed { background: @hover; }
#ghostButton:disabled, #evidenceToggle:disabled { background: @raised; color: @muted; border-color: @border; }

/* ---------- 分隔条与滚动条 ---------- */
#mainSplitter::handle { background: @border; width: 3px; margin: 0; border-radius: 0; }
#mainSplitter::handle:hover { background: @accent; }
#codeSplitter::handle { background: @border; height: 8px; margin: 3px 0; border-radius: 4px; }
#codeSplitter::handle:hover { background: @scroll; }
QScrollBar:vertical { background: transparent; width: 12px; margin: 3px; border-radius: 6px; }
QScrollBar::handle:vertical { background: @scroll; min-height: 38px; border-radius: 6px; }
QScrollBar::handle:vertical:hover { background: @scroll; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; }
QScrollBar:horizontal { background: transparent; height: 12px; margin: 3px; border-radius: 6px; }
QScrollBar::handle:horizontal { background: @scroll; min-width: 38px; border-radius: 6px; }
QScrollBar::handle:horizontal:hover { background: @scroll; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0px; }

/* ---------- 树、编辑器与表格 ---------- */
QTreeWidget, QPlainTextEdit { background: @editor; border: 1px solid @border; border-radius: 10px; }
QTreeWidget { padding: 6px; outline: none; }
QTreeWidget::item { padding: 3px 1px; border-radius: 6px; }
QTreeWidget::item:hover { background: @hover; }
QTreeWidget::item:selected { background: @selection; color: @text_selected; }
QPlainTextEdit { padding: 10px; selection-background-color: @selection; }
QTableWidget { background: @editor; border: 1px solid @border; border-radius: 10px; gridline-color: @border; alternate-background-color: @raised; }
QTableWidget::item { padding: 3px 6px; }
QTableWidget::item:selected { background: @selection; color: @text_selected; }
QHeaderView::section { background: @raised; color: @muted; border: none; border-right: 1px solid @border; border-bottom: 1px solid @border; padding: 7px 8px; font-weight: 600; }
QLineEdit { background: @surface; border: 1px solid @border; border-radius: 8px; padding: 6px 9px; }
QLineEdit:focus { border-color: @accent; }
QComboBox#versionSelector { background: @editor; color: @text; border: 1px solid @border; border-radius: 10px; padding: 7px 28px 7px 10px; min-height: 18px; }
QComboBox#versionSelector:hover, QComboBox#versionSelector:focus { border-color: @accent; }
QComboBox#versionSelector:disabled { background: @raised; color: @muted; border-color: @border; }
QComboBox#versionSelector::drop-down { subcontrol-origin: padding; subcontrol-position: top right; width: 24px; border: none; border-top-right-radius: 10px; border-bottom-right-radius: 10px; }
QComboBox#versionSelector QAbstractItemView { background: @surface; color: @text; border: 1px solid @border; padding: 4px; selection-background-color: @selection; selection-color: @text_selected; outline: none; }
QComboBox#analysisModeSelector { background: @surface; color: @text; border: 1px solid @border; border-radius: 10px; padding: 7px 26px 7px 10px; min-height: 18px; }
QComboBox#analysisModeSelector:hover, QComboBox#analysisModeSelector:focus { border-color: @accent; }
QComboBox#analysisModeSelector:disabled { background: @raised; color: @muted; border-color: @border; }
QComboBox#analysisModeSelector::drop-down { subcontrol-origin: padding; subcontrol-position: top right; width: 22px; border: none; border-top-right-radius: 10px; border-bottom-right-radius: 10px; }
QComboBox#analysisModeSelector QAbstractItemView { background: @surface; color: @text; border: 1px solid @border; padding: 4px; selection-background-color: @selection; selection-color: @text_selected; outline: none; }
QComboBox#analysisModeSelector::down-arrow, QComboBox#versionSelector::down-arrow { image: none; width: 0px; height: 0px; }

/* ---------- 问答区 ---------- */
#chatScroll, #chatWelcomeScroll, #chatWelcomePage { background: @surface; border: none; }
#chatFeed, #chatRow, #evidenceGroup, #systemReplyGroup { background: transparent; }
#chatBubbleUser { background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 @accent, stop:1 @accent); border-radius: 12px; }
#chatBubbleUserText { background: transparent; color: @on_accent; }
#chatBubbleAssistant { background: @surface; border: 1px solid @border; border-radius: 12px; }
#systemReplyIcon { background: @raised; border: 1px solid @border; border-radius: 14px; }
#chatBubbleAssistantText { background: transparent; color: @text; }
#chatBubbleAssistant[noticeTone="warning"] { border-color: @warning; }
#chatBubbleAssistant[noticeTone="error"] { border-color: @error; }
QPushButton#chatSessionButton { background: transparent; border: none; border-radius: 7px; padding: 0; }
QPushButton#chatSessionButton:hover, QPushButton#chatSessionButton:pressed { background: @hover; }
QPushButton#chatSessionButton:disabled { background: transparent; }
QPushButton#chatSessionButton::menu-indicator { image: none; width: 0px; }
#questionComposer { background: @editor; border: 1px solid @border; border-radius: 10px; }
QPlainTextEdit#questionInput { background: transparent; border: none; padding: 8px 8px 4px; }
#chatModelLabel { background: transparent; color: @muted; }
#chatWelcomeCard, #chatUserMessage { background: transparent; border: none; }
#chatWelcomeIcon { background: @hover; border: 1px solid @border; border-radius: 23px; }
#chatWelcomeTitle { color: @text; font-size: 16px; font-weight: 700; }
#chatWelcomeItem { color: @muted; padding: 1px 0; }
#chatSystemNote { background: transparent; color: @muted; }
#chatSystemNoteError { background: transparent; color: @error; }
#chatUserMeta { background: transparent; }
#chatUserTime { background: transparent; color: @muted; font-size: 11px; }
QPushButton#chatUserAction { background: transparent; border: none; border-radius: 5px; padding: 0; }
QPushButton#chatUserAction:hover { background: @hover; }
/* 问答主按钮：生成期间在原位置切换为“停止回答”，失败或结束后恢复主色。 */
QPushButton#chatAskButton[role="stop"] { background: @raised; color: @error; border: 1px solid @error; }
QPushButton#chatAskButton[role="stop"]:hover { background: @hover; }
QPushButton#chatAskButton[role="stop"]:disabled { background: @raised; color: @muted; border-color: @border; }
#answerStatisticsCard { background: @raised; border: 1px solid @border; border-radius: 9px; }
#answerStatsHeading { color: @muted; font-weight: 600; }
#answerStatsValue { color: @text; font-weight: 600; }
#answerStatsDivider { background: @border; border: none; }
#chatAnalysisNote { background: @raised; color: @muted; border-radius: 7px; padding: 6px 8px; }
#reliabilityCard { background: @raised; border: 1px solid @hover; border-radius: 12px; }
#coverageItem { background: @surface; border: 1px solid @hover; border-radius: 8px; }
#coverageSummary { color: @muted; padding: 3px 0; }
#reliabilityBar { border: none; background: @hover; border-radius: 2px; }
#reliabilityBar::chunk { background: @accent; border-radius: 2px; }
#evidenceCard { background: @raised; border: 1px solid @hover; border-radius: 10px; }
#evidenceCard:hover { background: @hover; border-color: @scroll; }
#evidenceCard:focus { border-color: @accent; }
#evidenceBadge { background: @accent; color: @on_accent; border-radius: 8px; padding: 1px 7px; font-weight: 600; }
#evidenceSymbol { background: transparent; color: @text; font-weight: 600; }
#evidenceScore { background: transparent; color: @muted; }
#evidencePath { background: transparent; color: @muted; }
#evidenceBar, #busyBar { background: @border; border: none; border-radius: 2px; }
#evidenceBar::chunk { background: @accent; border-radius: 2px; }
#busyBar::chunk { background: @accent; border-radius: 2px; }

/* ---------- 对话框与表单 ---------- */
QDialog { background: @canvas; }
#noticeDialog { background: transparent; }
#noticeCard { background: @surface; border: 1px solid @border; border-radius: 14px; }
#noticeTitle { color: @text; font-size: 15px; font-weight: 700; }
#noticeMessage { color: @text; font-size: 14px; }
#noticeIcon { background: @accent; color: @on_accent; border-radius: 21px; font-size: 22px; font-weight: 700; }
#noticeClose { background: transparent; color: @muted; border: none; border-radius: 7px; padding: 0; font-size: 20px; font-weight: 400; }
#noticeClose:hover { background: @hover; color: @text; }
QGroupBox { background: @surface; border: 1px solid @border; border-radius: 12px; margin-top: 12px; padding: 12px 12px 9px 12px; }
QGroupBox::title { subcontrol-origin: margin; subcontrol-position: top left; left: 14px; padding: 0 7px; color: @text; font-weight: 600; background: @surface; }
QGroupBox QLabel { background: transparent; }
#fieldError { color: @error; }
#lockedField { background: @raised; color: @muted; border-color: @border; }
#lockedField:focus { border-color: @border; }

/* ---------- 任务进度面板 ---------- */
#progressPanel { background: @surface; background-color: @surface; border: 1px solid @border; border-radius: 12px; }
#progressHeader { background: @border; border-top-left-radius: 11px; border-top-right-radius: 11px; }
#progressBody { background: transparent; }
#progressPanel QLabel { background: transparent; }
#progressTitle { font-weight: 600; color: @text; }
#progressCollapseButton { background: transparent; color: @muted; border: none; font-size: 18px; font-weight: 400; padding: 0; min-width: 38px; max-width: 38px; min-height: 22px; max-height: 22px; }
#progressCollapseButton:hover { color: @text; background: @hover; border-radius: 6px; }
#progressPeek { background: @surface; background-color: @surface; color: @text; border: 1px solid @border; border-radius: 9px; padding: 5px 10px; text-align: left; }
#progressPeek:hover { background: @hover; border-color: @accent; }
#progressDragHandle { background: @border; border-radius: 3px; }
#taskBar { background: @border; border: none; border-radius: 3px; }
#taskBar::chunk { background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 @accent, stop:1 @accent); border-radius: 3px; }
"""

COLOR_LABELS = {
    "accent": "强调色（按钮、进度条）", "canvas": "窗口背景", "surface": "面板背景",
    "editor": "源码与输入区背景", "text": "正文文字", "muted": "辅助文字",
    "border": "边框", "selection": "选中背景",
}
SYNTAX_LABELS = {"keyword": "关键字", "builtin": "内置名称", "definition": "函数与类名",
                 "string": "字符串", "comment": "注释", "number": "数字", "decorator": "装饰器"}
LIGHT = dict(accent="#2563EB", canvas="#EEF2F7", surface="#FFFFFF", editor="#FCFDFF",
             text="#1F2937", muted="#6B7A90", border="#E2E8F0", selection="#DCEAFF",
             keyword="#0550AE", builtin="#8250DF", definition="#953800", string="#0A7B3E",
             comment="#6E7781", number="#B2540A", decorator="#B2540A")
DARK = dict(accent="#6C8CFF", canvas="#1E1F22", surface="#2B2D30", editor="#232428",
            text="#DFE1E5", muted="#A0A5AF", border="#43454A", selection="#394E73",
            keyword="#CF8E6D", builtin="#C77DBB", definition="#56A8F5", string="#6AAB73",
            comment="#92969C", number="#2AACB8", decorator="#B3AE60")
PRESETS = {
    "light": ("经典浅色", LIGHT), "dark": ("经典深色", DARK),
    "ocean": ("深海蓝", dict(DARK, accent="#38BDF8", canvas="#0F172A", surface="#1E293B",
                               editor="#111C30", border="#334155", selection="#244768")),
    "forest": ("护眼浅绿", dict(LIGHT, accent="#287858", canvas="#E7EFE8", surface="#F3F8F1",
                                 editor="#EDF5E9", border="#CADBCB", selection="#C7E5CF")),
}


def normalize_theme(value):
    value = value if isinstance(value, dict) else {}
    preset = value.get("preset", "light")
    if not isinstance(preset, str) or preset not in PRESETS:
        preset = "light"
    defaults = PRESETS[preset][1]
    supplied = value.get("colors", {})
    supplied = supplied if isinstance(supplied, dict) else {}
    colors = {key: (supplied[key].upper() if isinstance(supplied.get(key), str)
                    and re.fullmatch(r"#[0-9a-fA-F]{6}", supplied[key]) else default)
              for key, default in defaults.items()}
    return {"preset": preset, "colors": colors}


def load_theme(settings):
    try:
        return normalize_theme(json.loads(str(settings.value("appearance/theme", "{}"))))
    except (ValueError, TypeError):
        return normalize_theme({})


def save_theme(settings, theme):
    settings.setValue("appearance/theme", json.dumps(normalize_theme(theme)))
    settings.sync()


def mix(first, second, amount):
    a, b = QColor(first), QColor(second)
    return QColor(*(round(x + (y - x) * amount) for x, y in zip(a.getRgb()[:3], b.getRgb()[:3]))).name()


def contrasting_text(background):
    rgb = [v / 255 for v in QColor(background).getRgb()[:3]]
    linear = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in rgb]
    luminance = sum(v * w for v, w in zip(linear, (0.2126, 0.7152, 0.0722)))
    return "#18202B" if luminance > 0.179 else "#FFFFFF"


def theme_colors(theme):
    colors = normalize_theme(theme)["colors"]
    colors.update(raised=mix(colors["surface"], colors["canvas"], 0.5),
                  hover=mix(colors["surface"], colors["accent"], 0.16),
                  accent_hover=mix(colors["accent"], colors["text"], 0.18),
                  scroll=mix(colors["surface"], colors["muted"], 0.55),
                  on_accent=contrasting_text(colors["accent"]),
                  text_selected=contrasting_text(colors["selection"]),
                  error="#F28B82" if QColor(colors["surface"]).lightness() < 128 else "#B91C1C",
                  success="#83D6A4" if QColor(colors["surface"]).lightness() < 128 else "#0F7B3F",
                  warning="#E8C46A" if QColor(colors["surface"]).lightness() < 128 else "#9A6400")
    for role in ("success", "warning", "error"):
        colors[role + "_background"] = mix(colors["surface"], colors[role], 0.14)
    return colors


_active_theme = normalize_theme({})


def current_colors():
    return theme_colors(_active_theme)


def stylesheet(theme):
    colors = theme_colors(theme)
    extra = """
    QComboBox, QSpinBox { background: @editor; color: @text; border: 1px solid @border; border-radius: 6px; padding: 6px; }
    QComboBox QAbstractItemView { background: @surface; color: @text; selection-background-color: @selection; selection-color: @text_selected; }
    QTabWidget::pane { border: 1px solid @border; background: @surface; }
    QTabBar::tab { background: @canvas; color: @muted; padding: 8px 18px; }
    QTabBar::tab:selected { background: @surface; color: @text; }
    QPlainTextEdit { selection-color: @text_selected; }
    #codeEditor { background: @editor; }
    #statusDot[busy="true"] { color: @accent; }
    QLabel[tone="success"] { color: @success; background: transparent; }
    QLabel[tone="warning"] { color: @warning; background: transparent; }
    QLabel[tone="error"] { color: @error; background: transparent; }
    QLabel[tone="muted"] { color: @muted; background: transparent; }
    #confidenceBadge { border-radius: 8px; padding: 5px 9px; font-weight: 600; }
    #confidenceBadge[tone="success"] { color: @success; background: @success_background; }
    #confidenceBadge[tone="warning"] { color: @warning; background: @warning_background; }
    #confidenceBadge[tone="error"] { color: @error; background: @error_background; }
    #guideNavigation { background: @surface; color: @text; border: 1px solid @border; border-radius: 10px; padding: 6px; outline: none; }
    #guideNavigation::item { padding: 0px 8px; border-radius: 6px; }
    #guideNavigation::item:selected { background: @selection; color: @text_selected; }
    #guideNavigation::item:hover:!selected { background: @hover; color: @text; }
    #guideNavigation::item:selected:hover { background: @selection; color: @text_selected; }
    #guideBody { background: @surface; color: @text; border: 1px solid @border; border-radius: 10px; padding: 12px; selection-background-color: @selection; selection-color: @text_selected; }
    """
    return re.sub(r"@(\w+)", lambda match: colors[match[1]], STYLE_TEMPLATE + extra)


def set_tone(widget, tone):
    widget.setProperty("tone", tone)
    widget.style().unpolish(widget)
    widget.style().polish(widget)


def apply_application_theme(app, theme):
    global _active_theme
    _active_theme = normalize_theme(theme)
    colors = current_colors()
    palette = QPalette()
    roles = {"Window": "canvas", "WindowText": "text", "Base": "editor", "AlternateBase": "raised",
             "Text": "text", "Button": "surface", "ButtonText": "text", "Highlight": "selection",
             "HighlightedText": "text_selected", "ToolTipBase": "surface", "ToolTipText": "text",
             "Link": "accent", "PlaceholderText": "muted"}
    for role, color in roles.items():
        palette.setColor(getattr(QPalette.ColorRole, role), QColor(colors[color]))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, QColor(colors["muted"]))
    app.setPalette(palette)
    app.setStyleSheet(stylesheet(_active_theme))
    for widget in app.allWidgets():
        if widget.property("themeIcon"):
            from .icons import icon
            widget.setPixmap(icon(widget.property("themeIcon"), colors["accent"], 15).pixmap(15, 15))
        if callable(getattr(widget, "refresh_theme", None)):
            widget.refresh_theme()
        # PySide6 6.7/6.8 把 QHeaderView、QTableWidget 等子类的 update() 解析成
        # QAbstractItemView.update(QModelIndex)，直接调用会抛 TypeError，导致
        # 主窗口在应用主题时启动失败。显式调用基类方法可避开该重载歧义。
        QWidget.update(widget)
