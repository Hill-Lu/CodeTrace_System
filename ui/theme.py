"""界面主题：集中存放全局样式表和配色常量。

颜色约定：

- 画布 #EEF2F7，卡片 #FFFFFF，卡片描边 #E2E8F0
- 主色 #2563EB，品牌渐变 #2563EB → #7C3AED
- 正文 #1F2937，次要文字 #6B7A90
"""

from __future__ import annotations


BRAND_START = "#2563EB"
BRAND_END = "#7C3AED"
ACCENT = "#2563EB"
TEXT_MUTED = "#6B7A90"
TEXT_STRONG = "#16233D"
SURFACE = "#FFFFFF"
CANVAS = "#EEF2F7"
BORDER = "#E2E8F0"


APP_STYLESHEET = """
/* 只给窗口本身刷画布底色。之前写成 "QMainWindow, QWidget" 会给每个控件都刷一遍，
   导致白色卡片里的容器控件和标签被涂成灰色，设置页「测试连接」那一行就是典型症状。 */
QMainWindow { background: #EEF2F7; }
QWidget { color: #1F2937; }
QLabel { background: transparent; }
/* 白色卡片内部的容器控件保持透明，避免出现灰色横条。 */
#testRow, #testRow QLabel, #astPanel, #secretEdit { background: transparent; }
QToolTip { background: #16233D; color: #FFFFFF; border: none; border-radius: 6px; padding: 5px 8px; }

/* ---------- 菜单与状态栏 ---------- */
QMenuBar { background: #FFFFFF; border-bottom: 1px solid #E2E8F0; padding: 3px 6px; }
QMenuBar::item { padding: 6px 12px; border-radius: 6px; background: transparent; }
QMenuBar::item:selected { background: #EAF1FE; color: #1D4ED8; }
QMenu { background: #FFFFFF; border: 1px solid #E2E8F0; border-radius: 10px; padding: 6px; }
QMenu::item { padding: 7px 20px 7px 12px; border-radius: 7px; }
QMenu::item:selected { background: #EAF1FE; color: #1D4ED8; }
QMenu::separator { height: 1px; background: #EDF1F6; margin: 5px 8px; }
QStatusBar { background: #FFFFFF; border-top: 1px solid #E2E8F0; color: #52627A; padding: 2px 4px; }
QStatusBar::item { border: none; }
#statusDot { color: #94A3B8; padding-right: 12px; }

/* ---------- 顶部装饰与品牌区 ---------- */
#accentStrip { background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #2563EB, stop:0.55 #4F46E5, stop:1 #7C3AED); }
#workspace { background: #EEF2F7; }
#appHeader { background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #FFFFFF, stop:1 #F7FAFF); border: 1px solid #E2E8F0; border-radius: 14px; }
#appHeader QLabel { background: transparent; }
#appLogo { background: transparent; }
#pageTitle { font-size: 21px; font-weight: 700; color: #16233D; }
#mutedLabel { color: #6B7A90; }
#projectBadge { background: #EAF1FE; color: #1D4ED8; border: 1px solid #D8E6FD; border-radius: 13px; padding: 6px 13px; font-weight: 600; }

#panelSegment { background: #EDF1F7; border: 1px solid #E2E8F0; border-radius: 11px; }
#panelToggle { background: transparent; color: #52627A; border: 1px solid transparent; border-radius: 8px; padding: 6px 15px; font-weight: 500; }
#panelToggle:hover { background: #E2E9F4; color: #1D4ED8; }
#panelToggle:checked { background: #FFFFFF; color: #1D4ED8; border-color: #D8E6FD; font-weight: 600; }

/* ---------- 三栏卡片 ---------- */
#panel, #chatPanel { background: #FFFFFF; border: 1px solid #E2E8F0; border-radius: 14px; }
#sectionTitle { font-size: 13px; font-weight: 600; color: #16233D; }
#sectionHeading, #sectionHeading QLabel, #sectionIcon { background: transparent; }
QFrame#panelDivider { background: #EDF1F6; border: none; }

/* ---------- 按钮 ---------- */
QPushButton { background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #3070F2, stop:1 #2563EB); color: #FFFFFF; border: none; border-radius: 8px; padding: 7px 14px; font-weight: 500; }
QPushButton:hover { background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #3D7DFF, stop:1 #1D4ED8); }
QPushButton:pressed { background: #1E40AF; }
QPushButton:disabled { background: #C7D3E3; color: #F1F5F9; }
#ghostButton { background: #F1F5FA; color: #46566E; border: 1px solid #E2E8F0; font-weight: 500; }
#ghostButton:hover { background: #E6EEFB; color: #1D4ED8; border-color: #CCDEFB; }
#ghostButton:pressed { background: #D8E6FA; }
#ghostButton:disabled { background: #F4F7FB; color: #A8B4C4; border-color: #EDF1F6; }

/* ---------- 分隔条与滚动条 ---------- */
#mainSplitter::handle { background: #DCE4EF; width: 8px; margin: 8px 2px; border-radius: 4px; }
#mainSplitter::handle:hover { background: #8FB3E8; }
#codeSplitter::handle { background: #E4EAF2; height: 8px; margin: 3px 0; border-radius: 4px; }
#codeSplitter::handle:hover { background: #8FB3E8; }
QScrollBar:vertical { background: transparent; width: 12px; margin: 3px; border-radius: 6px; }
QScrollBar::handle:vertical { background: #C3CFDF; min-height: 38px; border-radius: 6px; }
QScrollBar::handle:vertical:hover { background: #8FA6C4; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; }
QScrollBar:horizontal { background: transparent; height: 12px; margin: 3px; border-radius: 6px; }
QScrollBar::handle:horizontal { background: #C3CFDF; min-width: 38px; border-radius: 6px; }
QScrollBar::handle:horizontal:hover { background: #8FA6C4; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0px; }

/* ---------- 树、编辑器与表格 ---------- */
QTreeWidget, QPlainTextEdit { background: #FCFDFF; border: 1px solid #E4EAF2; border-radius: 10px; }
QTreeWidget { padding: 6px; outline: none; }
QTreeWidget::item { padding: 4px 3px; border-radius: 6px; }
QTreeWidget::item:hover { background: #F1F6FE; }
QTreeWidget::item:selected { background: #E7F0FF; color: #1456B8; }
QPlainTextEdit { padding: 10px; selection-background-color: #DCEAFF; }
QTableWidget { background: #FCFDFF; border: 1px solid #E4EAF2; border-radius: 10px; gridline-color: #EEF3F9; alternate-background-color: #F4F8FD; }
QTableWidget::item { padding: 3px 6px; }
QTableWidget::item:selected { background: #E7F0FF; color: #1456B8; }
QHeaderView::section { background: #F7FAFD; color: #46566E; border: none; border-right: 1px solid #EDF1F6; border-bottom: 1px solid #E4EAF2; padding: 7px 8px; font-weight: 600; }
QLineEdit { background: #FFFFFF; border: 1px solid #E4EAF2; border-radius: 8px; padding: 6px 9px; }
QLineEdit:focus { border-color: #2563EB; }

/* ---------- 问答区 ---------- */
#chatScroll { background: #F8FAFD; border: none; border-radius: 10px; }
#chatFeed, #chatRow, #evidenceGroup { background: transparent; }
#chatBubbleUser { background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #2E6BF0, stop:1 #2563EB); border-radius: 12px; }
#chatBubbleUserText { background: transparent; color: #FFFFFF; }
#chatBubbleAssistant { background: #FFFFFF; border: 1px solid #E4EAF2; border-radius: 12px; }
#chatBubbleAssistantText { background: transparent; color: #1F2937; }
#chatSystemNote { background: transparent; color: #6B7A90; }
#chatSystemNoteError { background: transparent; color: #B91C1C; }
#evidenceCard { background: #F8FAFF; border: 1px solid #DCE6F5; border-radius: 10px; }
#evidenceCard:hover { background: #EEF5FF; border-color: #8FB3E8; }
#evidenceCard:focus { border-color: #2563EB; }
#evidenceBadge { background: #2563EB; color: #FFFFFF; border-radius: 8px; padding: 1px 7px; font-weight: 600; }
#evidenceSymbol { background: transparent; color: #16233D; font-weight: 600; }
#evidenceScore { background: transparent; color: #6B7A90; }
#evidencePath { background: transparent; color: #5A6B82; }
#evidenceBar, #busyBar { background: #E2E8F0; border: none; border-radius: 2px; }
#evidenceBar::chunk { background: #6EA0E8; border-radius: 2px; }
#busyBar::chunk { background: #2563EB; border-radius: 2px; }

/* ---------- 对话框与表单 ---------- */
QDialog { background: #EEF2F7; }
QGroupBox { background: #FFFFFF; border: 1px solid #E2E8F0; border-radius: 12px; margin-top: 14px; padding: 14px 12px 10px 12px; }
QGroupBox::title { subcontrol-origin: margin; subcontrol-position: top left; left: 14px; padding: 0 6px; color: #16233D; font-weight: 600; background: transparent; }
QGroupBox QLabel { background: transparent; }
#fieldError { color: #B91C1C; }

/* ---------- 任务进度面板 ---------- */
#progressPanel { background: #FFFFFF; border: 1px solid #E2E8F0; border-radius: 12px; }
#progressPanel QLabel { background: transparent; }
#progressTitle { font-weight: 600; color: #16233D; }
#taskBar { background: #E2E8F0; border: none; border-radius: 3px; }
#taskBar::chunk { background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #2563EB, stop:1 #7C3AED); border-radius: 3px; }
"""
