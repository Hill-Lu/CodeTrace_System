"""模型与 API 配置对话框：分区表单、字段校验和连接测试。

密钥只写入本机 SQLite，不落盘到项目文件；测试连接在后台线程执行，
避免网络请求阻塞界面，并且返回信息会先做脱敏处理。
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from app.storage.model_settings import ModelSettings
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QCheckBox,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from .icons import icon
from .theme import set_tone
from app.runtime.task_control import TaskController
from app.workflows import test_connection


# text-embedding-v4 官方支持的向量维度。
DIMENSION_CHOICES = (64, 128, 256, 512, 768, 1024, 1536, 2048)
CHAT_URL_PLACEHOLDER = "请输入 Chat API 地址"


class SecretEdit(QWidget):
    """带“显示/隐藏”切换的密钥输入框。"""

    def __init__(self, value: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("secretEdit")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        self.edit = QLineEdit(value)
        self.edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.toggle = QPushButton("显示")
        self.toggle.setObjectName("ghostButton")
        self.toggle.setCheckable(True)
        self.toggle.setFixedWidth(58)
        self.toggle.toggled.connect(self._on_toggled)
        layout.addWidget(self.edit, 1)
        layout.addWidget(self.toggle)

    def _on_toggled(self, shown: bool) -> None:
        self.edit.setEchoMode(QLineEdit.EchoMode.Normal if shown else QLineEdit.EchoMode.Password)
        self.toggle.setText("隐藏" if shown else "显示")

    def text(self) -> str:
        return self.edit.text()


class SettingsDialog(QDialog):
    """模型与 API 配置对话框。

    保存事务成功后发出 ``settings_saved``；跳过配置不写入任何配置。
    """

    settings_saved = Signal(dict)

    def __init__(self, settings: ModelSettings, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.settings = settings
        self.tasks = getattr(parent, "tasks", None) or TaskController(self)
        self._test_id = None
        self._close_pending = False
        self.tasks.result.connect(self._task_result)
        self.tasks.settled.connect(self._task_settled)
        self._errors: dict[str, QLabel] = {}
        self._fields: dict[str, QLineEdit] = {}
        self._secrets: dict[str, SecretEdit] = {}
        self._focus_targets: dict[str, QWidget] = {}
        self._test_results: dict[str, QLabel] = {}
        self._history_enabled: QCheckBox | None = None
        self._history_turns: QSpinBox | None = None
        self._history_budget: QSpinBox | None = None
        self._test_kind: str | None = None
        self._busy = False

        self.setWindowTitle("模型与 API 设置")
        self.setMinimumWidth(620)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 12, 16, 12)
        root.setSpacing(8)

        intro = QLabel("配置 Embedding 与 Chat 模型后，可进行代码检索和带引用的问答。")
        intro.setObjectName("mutedLabel")
        intro.setWordWrap(True)
        root.addWidget(intro)
        root.addWidget(self._build_chat_group())
        root.addWidget(self._build_embedding_group())

        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        root.addWidget(self.status_label)

        note = QLabel("配置保存在本机 SQLite 数据库中，API 密钥在 Windows 上使用当前用户凭据加密存储，不写入项目代码或日志。")
        note.setObjectName("mutedLabel")
        note.setWordWrap(True)
        root.addWidget(note)

        footer = QHBoxLayout()
        self.skip_button = QPushButton("稍后配置")
        self.skip_button.setObjectName("ghostButton")
        self.skip_button.clicked.connect(self.skip)
        footer.addWidget(self.skip_button)
        footer.addStretch()
        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        save_button = self.buttons.button(QDialogButtonBox.StandardButton.Save)
        if save_button is not None:
            save_button.setText("保存配置")
            save_button.setIcon(icon("check", "#FFFFFF", 15))
        cancel_button = self.buttons.button(QDialogButtonBox.StandardButton.Cancel)
        if cancel_button is not None:
            cancel_button.setText("取消")
            cancel_button.setObjectName("ghostButton")
        self.buttons.accepted.connect(self.save)
        self.buttons.rejected.connect(self.reject)
        footer.addWidget(self.buttons)
        root.addLayout(footer)

    # ------------------------------------------------------------------ 布局

    def _build_chat_group(self) -> QGroupBox:
        group = QGroupBox("Chat 模型（生成带引用的回答）")
        form = self._new_form(group)
        self._add_field(form, "chat/url", "Chat API 地址",
                        self.settings.value("chat/url", ""), CHAT_URL_PLACEHOLDER)
        self._add_field(form, "chat/model", "Chat 模型",
                        self.settings.value("chat/model", ""), "请输入服务平台提供的 Chat 模型名称")
        self._add_secret(form, "chat/key", "Chat API 密钥", self.settings.value("chat/key", ""))
        self._history_enabled = QCheckBox("允许将近期已完成问答发送给 Chat API，用于理解连续追问")
        self._history_enabled.setChecked(str(self.settings.value("chat/history_enabled", "false")).lower()
                                         in {"1", "true", "yes"})
        form.addRow("多轮上下文", self._history_enabled)
        self._history_turns = QSpinBox()
        self._history_turns.setRange(0, 20)
        self._history_turns.setValue(max(0, min(20, int(self.settings.value("chat/history_turns", "3") or 3))))
        self._history_turns.setSuffix(" 轮")
        self._history_turns.setToolTip("仅在启用多轮上下文后生效；0 表示不带入历史")
        form.addRow("历史轮数上限", self._history_turns)
        self._history_budget = QSpinBox()
        self._history_budget.setRange(0, 30000)
        self._history_budget.setSingleStep(500)
        self._history_budget.setValue(max(0, min(30000, int(self.settings.value("chat/history_char_budget", "6000") or 6000))))
        self._history_budget.setSuffix(" 字符")
        self._history_budget.setToolTip("仅在启用多轮上下文后生效；0 表示不带入历史")
        form.addRow("历史输入预算", self._history_budget)
        history_hint = QLabel("历史只用于理解指代；项目事实仍以当前版本检索到的源码证据为准。未完成或取消的回答不会发送。")
        history_hint.setWordWrap(True)
        history_hint.setObjectName("mutedLabel")
        form.addRow(history_hint)
        form.addRow(self._build_test_row("chat"))
        return group

    def _build_embedding_group(self) -> QGroupBox:
        group = QGroupBox("Embedding 模型（代码向量化与语义检索）")
        form = self._new_form(group)
        stored_url = str(self.settings.value("embedding/url", "") or "")
        self._add_field(form, "embedding/url", "Embedding API 地址", stored_url,
                        "请输入阿里云百炼 Embedding API 地址")
        model_field = self._add_field(form, "embedding/model", "Embedding 模型",
                        "text-embedding-v4")
        model_field.setReadOnly(True)
        model_field.setObjectName("lockedField")
        self._add_secret(form, "embedding/key", "Embedding API 密钥",
                         self.settings.value("embedding/key", ""))
        dimensions_field = self._add_field(form, "embedding/dimensions", "向量维度",
                        "1024", "text-embedding-v4 支持 64 到 2048")
        dimensions_field.setReadOnly(True)
        dimensions_field.setObjectName("lockedField")
        batch_field = self._add_field(form, "embedding/batch_size", "批大小",
                        "10", "接口单批最多 10 个文本")
        batch_field.setReadOnly(True)
        batch_field.setObjectName("lockedField")
        hint = QLabel("问答会自动按项目规模检索，并分批评估代码证据；无需配置模型上下文长度。")
        hint.setWordWrap(True)
        hint.setObjectName("mutedLabel")
        form.addRow(hint)
        form.addRow(self._build_test_row("embedding"))
        return group

    def _new_form(self, group: QGroupBox) -> QFormLayout:
        form = QFormLayout(group)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        form.setContentsMargins(14, 16, 14, 10)
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(7)
        return form

    def _add_field(self, form: QFormLayout, key: str, label: str, value, placeholder: str = "") -> QLineEdit:
        field = QLineEdit(str(value or ""))
        if placeholder:
            field.setPlaceholderText(placeholder)
        form.addRow(label, field)
        self._fields[key] = field
        self._register_error_row(form, key, field)
        return field

    def _add_secret(self, form: QFormLayout, key: str, label: str, value) -> SecretEdit:
        secret = SecretEdit(str(value or ""))
        secret.edit.setPlaceholderText(f"请输入{label}")
        form.addRow(label, secret)
        self._secrets[key] = secret
        self._register_error_row(form, key, secret.edit)
        return secret

    def _register_error_row(self, form: QFormLayout, key: str, focus_target: QWidget) -> None:
        error = QLabel("")
        error.setObjectName("fieldError")
        error.setWordWrap(True)
        error.hide()
        form.addRow(error)
        self._errors[key] = error
        self._focus_targets[key] = focus_target

    def _build_test_row(self, kind: str) -> QWidget:
        row = QWidget()
        row.setObjectName("testRow")
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 4, 0, 0)
        layout.setSpacing(8)
        button = QPushButton("测试连接")
        button.setObjectName("ghostButton")
        button.setIcon(icon("sparkle", "#46566E", 15))
        button.clicked.connect(lambda: self.run_connection_test(kind))
        layout.addWidget(button)
        result = QLabel("")
        result.setWordWrap(True)
        # 保持可见但内容为空：测试结果出现时行高不变，对话框不会整体位移。
        layout.addWidget(result, 1)
        setattr(self, f"{kind}_test_button", button)
        self._test_results[kind] = result
        return row

    # -------------------------------------------------------------- 数据收集

    def _collect(self) -> dict[str, str]:
        # 空地址就是未配置，不推导或补全请求地址。
        embedding_url = self._fields["embedding/url"].text().strip()
        return {
            "chat/url": self._fields["chat/url"].text().strip(),
            "chat/model": self._fields["chat/model"].text().strip(),
            "chat/key": self._secrets["chat/key"].text().strip(),
            "embedding/url": embedding_url,
            "embedding/model": "text-embedding-v4",
            "embedding/key": self._secrets["embedding/key"].text().strip(),
            "embedding/dimensions": "1024",
            "embedding/batch_size": "10",
            "chat/history_enabled": "true" if self._history_enabled and self._history_enabled.isChecked() else "false",
            "chat/history_turns": str(self._history_turns.value() if self._history_turns else 3),
            "chat/history_char_budget": str(self._history_budget.value() if self._history_budget else 6000),
        }

    # ------------------------------------------------------------------ 校验

    def _validate(self, values: dict[str, str]) -> bool:
        for label in self._errors.values():
            label.hide()
        problems: dict[str, str] = {}

        for key, title in (("chat/url", "Chat API 地址"), ("embedding/url", "Embedding API 地址")):
            url = values[key]
            if url and not url.lower().startswith(("http://", "https://")):
                problems[key] = f"{title}需要以 http:// 或 https:// 开头"

        dimensions = values["embedding/dimensions"]
        if not dimensions.isdigit() or int(dimensions) <= 0:
            problems["embedding/dimensions"] = "向量维度必须是大于 0 的整数"

        batch_size = values["embedding/batch_size"]
        if not batch_size.isdigit() or not 1 <= int(batch_size) <= 10:
            problems["embedding/batch_size"] = "批大小必须是 1 到 10 之间的整数"

        for key, message in problems.items():
            self._errors[key].setText(message)
            self._errors[key].show()

        if problems:
            self._set_status(f"有 {len(problems)} 项配置需要修正后再保存。", error=True)
            first_key = next(iter(problems))
            target = self._focus_targets.get(first_key)
            if target is not None:
                target.setFocus()
            return False

        if dimensions.isdigit() and int(dimensions) not in DIMENSION_CHOICES:
            self._set_status(
                f"提示：维度 {dimensions} 不在 text-embedding-v4 常用维度"
                f"（{'、'.join(str(item) for item in DIMENSION_CHOICES)}）中，"
                "模型或维度变化后需要重建索引。",
                error=False,
            )
        elif not values["embedding/key"]:
            self._set_status("提示：尚未填写 Embedding API 密钥，生成向量和代码问答前需要补齐。", error=False)
        elif not all((values["chat/key"], values["chat/url"], values["chat/model"])):
            self._set_status("提示：Chat 配置不完整，暂时无法生成带引用的回答；补齐后即可使用“回答并引用”。", error=False)
        else:
            self._set_status("")
        return True

    def _set_status(self, message: str, error: bool = True) -> None:
        self.status_label.setText(message)
        if not message:
            return
        set_tone(self.status_label, "error" if error else "warning")

    # ------------------------------------------------------------------ 动作

    def save(self) -> None:
        if self._busy or not self.tasks.available:
            return
        values = self._collect()
        if not self._validate(values):
            return
        try:
            self.settings.save(values)
        except Exception:
            self._set_status("配置保存失败，请检查数据库是否可写后重试。")
            return
        self.settings_saved.emit(values)
        self.accept()

    def skip(self) -> None:
        """暂时跳过，不写入配置。"""
        if self._busy or not self.tasks.available:
            return
        self.reject()

    def reject(self) -> None:
        if self._busy:
            self._close_pending = True
            self.tasks.cancel()
            self._set_status("正在停止连接测试，结束后自动关闭…", error=False)
            return
        super().reject()

    def closeEvent(self, event):
        if self._busy:
            event.ignore()
            self.reject()
            return
        super().closeEvent(event)

    def run_connection_test(self, kind: str) -> None:
        if self._busy or not self.tasks.available:
            return
        values = self._collect()
        if not self._validate(values):
            return
        if kind == "chat":
            if not all((values["chat/url"], values["chat/model"], values["chat/key"])):
                self._show_test_result(kind, False, "请先填写 Chat API 地址、模型和密钥")
                return
            config = {"api_key": values["chat/key"], "base_url": values["chat/url"], "model": values["chat/model"]}
        else:
            embedding_url = values["embedding/url"]
            if not all((embedding_url, values["embedding/model"], values["embedding/key"])):
                self._show_test_result(kind, False, "请先填写 Embedding API 地址、模型和密钥")
                return
            config = {
                "api_key": values["embedding/key"],
                "base_url": embedding_url,
                "model": values["embedding/model"],
                "dimensions": values["embedding/dimensions"],
            }

        self._show_test_result(kind, None, "正在测试连接…")
        self._set_busy(True, kind)
        self._test_kind = kind
        if self.tasks.start("connection", lambda token, emit: test_connection(kind, config)):
            self._test_id = self.tasks.task_id
        else:
            self._set_busy(False, kind)

    def _task_result(self, kind, status, payload):
        if kind != "connection" or self.tasks.task_id != self._test_id:
            return
        message = "连接测试已停止" if status == "cancelled" else str(payload)
        for secret in self._secrets.values():
            key = secret.text()
            if key:
                message = message.replace(key, "***")
        self._on_test_finished(status == "success", message[:300])

    def _on_test_finished(self, ok: bool, message: str) -> None:
        self._show_test_result(self._test_kind or "chat", ok, message)

    def _task_settled(self, kind):
        if kind != "connection" or self._test_id is None:
            return
        self._test_id = None
        self._set_busy(False, self._test_kind)
        self._test_kind = None
        if self._close_pending:
            self._close_pending = False
            self.reject()

    def _set_busy(self, busy: bool, kind: str | None = None) -> None:
        self._busy = busy
        for name in ("chat", "embedding"):
            button = getattr(self, f"{name}_test_button")
            # 禁用当前获得焦点的按钮会让 Qt 自动跳到下一组输入框。
            # 保留当前测试按钮可聚焦，由 run_connection_test 的 _busy
            # 守卫阻止重复请求；完成后不主动抢走用户已移动的焦点。
            button.setEnabled(not busy or name == kind)
            button.setText("测试中…" if busy and name == kind else "测试连接")
        for key, field in self._fields.items():
            field.setReadOnly(busy or key in {
                "embedding/model", "embedding/dimensions", "embedding/batch_size"
            })
        for secret in self._secrets.values():
            secret.edit.setReadOnly(busy)
        self.buttons.button(QDialogButtonBox.StandardButton.Save).setEnabled(not busy)
        self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("停止并关闭" if busy else "取消")
        self.skip_button.setEnabled(not busy)

    def _show_test_result(self, kind: str, ok: bool | None, message: str) -> None:
        label = self._test_results[kind]
        set_tone(label, "muted" if ok is None else "success" if ok else "error")
        label.setText(message)
