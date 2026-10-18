"""外观设置：实时预览，保存持久化，取消恢复上次应用的主题。"""
from __future__ import annotations

from copy import deepcopy
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QColorDialog, QComboBox, QDialog, QDialogButtonBox,
                              QFormLayout, QLabel, QPushButton, QTabWidget, QVBoxLayout, QWidget)

from .theme import (COLOR_LABELS, SYNTAX_LABELS, PRESETS, contrasting_text,
                    load_theme, normalize_theme, save_theme)


class AppearanceDialog(QDialog):
    def __init__(self, settings, apply_theme, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.apply_theme = apply_theme
        self.saved = load_theme(settings)
        self.draft = deepcopy(self.saved)
        self.setWindowTitle("外观与主题")
        self.setMinimumWidth(510)
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(12)
        note = QLabel("选择预设或点击色块自定义。修改即时预览，保存后下次启动继续使用。")
        note.setWordWrap(True)
        note.setObjectName("mutedLabel")
        root.addWidget(note)
        self.presets = QComboBox()
        for key, (label, _colors) in PRESETS.items():
            self.presets.addItem(label, key)
        self.presets.setCurrentIndex(self.presets.findData(self.draft["preset"]))
        form = QFormLayout()
        form.addRow("基础主题", self.presets)
        root.addLayout(form)
        tabs = QTabWidget()
        self.color_buttons = {}
        for title, labels in (("界面颜色", COLOR_LABELS), ("代码高亮", SYNTAX_LABELS)):
            page = QWidget()
            fields = QFormLayout(page)
            fields.setContentsMargins(16, 16, 16, 16)
            fields.setSpacing(10)
            for key, label in labels.items():
                button = QPushButton()
                button.setMinimumWidth(170)
                button.setToolTip("点击选择颜色，也可在颜色窗口输入十六进制色值")
                button.clicked.connect(lambda _checked=False, name=key: self.choose_color(name))
                self.color_buttons[key] = button
                fields.addRow(label, button)
            tabs.addTab(page, title)
        root.addWidget(tabs)
        reset = QPushButton("恢复当前预设配色")
        reset.setObjectName("ghostButton")
        reset.clicked.connect(self.reset_preset)
        root.addWidget(reset)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save |
                                   QDialogButtonBox.StandardButton.Apply |
                                   QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText("保存并关闭")
        buttons.button(QDialogButtonBox.StandardButton.Apply).setText("应用")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        buttons.button(QDialogButtonBox.StandardButton.Apply).clicked.connect(self.save)
        root.addWidget(buttons)
        self.presets.currentIndexChanged.connect(self.reset_preset)
        self.update_swatches()

    def update_swatches(self):
        for key, button in self.color_buttons.items():
            color = self.draft["colors"][key]
            button.setText(color)
            button.setStyleSheet(f"background: {color}; color: {contrasting_text(color)};"
                                "border: 1px solid #808080; border-radius: 6px; padding: 7px;")

    def reset_preset(self, *_args):
        self.draft = normalize_theme({"preset": self.presets.currentData()})
        self.preview()

    def choose_color(self, key):
        color = QColorDialog.getColor(QColor(self.draft["colors"][key]), self, "选择颜色",
                                      QColorDialog.ColorDialogOption.DontUseNativeDialog)
        if color.isValid():
            self.set_color(key, color.name())

    def set_color(self, key, value):
        self.draft["colors"][key] = value
        self.draft = normalize_theme(self.draft)
        self.preview()

    def preview(self):
        self.apply_theme(self.draft)
        self.update_swatches()

    def save(self):
        save_theme(self.settings, self.draft)
        self.saved = deepcopy(self.draft)
        self.apply_theme(self.saved)

    def accept(self):
        self.save()
        super().accept()

    def reject(self):
        self.apply_theme(self.saved)
        super().reject()
