"""模型与 API 配置对话框：分区表单、字段校验和连接测试。

密钥只写入本机 QSettings，不落盘到项目文件；测试连接在后台线程执行，
避免网络请求阻塞界面，并且返回信息会先做脱敏处理。
"""

from __future__ import annotations

from PySide6.QtCore import QObject, QSettings, Qt, QThread, Signal
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .icons import icon


# text-embedding-v4 官方支持的向量维度。
DIMENSION_CHOICES = (64, 128, 256, 512, 768, 1024, 1536, 2048)
CHAT_URL_PLACEHOLDER = "https://dashscope.aliyuncs.com/compatible-mode/v1"


def default_embedding_url(workspace_id: str) -> str:
    """按是否填写 WorkspaceId 给出百炼兼容接口地址。"""
    if workspace_id:
        return f"https://{workspace_id}.cn-beijing.maas.aliyuncs.com/compatible-mode/v1"
    return "https://dashscope.aliyuncs.com/compatible-mode/v1"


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


class ConnectionTestWorker(QObject):
    """在后台线程里测试 Chat 或 Embedding 连接。"""

    finished = Signal(bool, str)

    def __init__(self, kind: str, config: dict[str, str]) -> None:
        super().__init__()
        self.kind = kind
        self.config = config

    def _sanitize(self, message: str) -> str:
        key = self.config.get("api_key", "")
        if key and key in message:
            message = message.replace(key, "***")
        return message

    def run(self) -> None:
        try:
            from openai import OpenAI
        except ImportError:
            self.finished.emit(False, "未安装 openai 依赖，请先执行 pip install -r requirements.txt")
            return
        try:
            client = OpenAI(
                api_key=self.config["api_key"],
                base_url=self.config["base_url"],
                timeout=30.0,
                max_retries=0,
            )
            if self.kind == "chat":
                client.chat.completions.create(
                    model=self.config["model"],
                    messages=[{"role": "user", "content": "连接测试，请回复 ok"}],
                )
                self.finished.emit(True, f"连接成功，模型 {self.config['model']} 可用")
                return
            dimensions = int(self.config["dimensions"])
            response = client.embeddings.create(
                model=self.config["model"],
                input=["连接测试"],
                dimensions=dimensions,
                encoding_format="float",
            )
            actual = len(response.data[0].embedding)
            if actual != dimensions:
                self.finished.emit(False, f"接口返回维度 {actual}，与配置的 {dimensions} 不一致")
            else:
                self.finished.emit(True, f"连接成功，返回维度 {actual}")
        except Exception as exc:
            self.finished.emit(False, self._sanitize(f"{type(exc).__name__}: {exc}")[:300])


class SettingsDialog(QDialog):
    """模型与 API 配置对话框。

    与主窗口的约定保持不变：保存后发出 ``settings_saved``，跳过配置时写入
    ``embedding/wizard_seen``，因此主窗口的配置检查逻辑不需要改动。
    """

    settings_saved = Signal(dict)

    def __init__(self, settings: QSettings, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.settings = settings
        self._errors: dict[str, QLabel] = {}
        self._fields: dict[str, QLineEdit] = {}
        self._secrets: dict[str, SecretEdit] = {}
        self._focus_targets: dict[str, QWidget] = {}
        self._test_results: dict[str, QLabel] = {}
        self._test_thread: QThread | None = None
        self._test_worker: ConnectionTestWorker | None = None
        self._test_kind: str | None = None
        self._busy = False

        self.setWindowTitle("模型与 API 设置")
        self.setMinimumWidth(620)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        intro = QLabel("配置 Embedding 与 Chat 模型后，可进行代码检索和带引用的问答。")
        intro.setObjectName("mutedLabel")
        intro.setWordWrap(True)
        root.addWidget(intro)
        root.addWidget(self._build_chat_group())
        root.addWidget(self._build_embedding_group())

        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        root.addWidget(self.status_label)

        note = QLabel("密钥只保存到本机配置，不写入项目代码，也不会出现在日志里。")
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
                        self.settings.value("chat/model", ""), "例如 qwen-plus 或 gpt-4o-mini")
        self._add_secret(form, "chat/key", "Chat API 密钥", self.settings.value("chat/key", ""))
        form.addRow(self._build_test_row("chat"))
        return group

    def _build_embedding_group(self) -> QGroupBox:
        group = QGroupBox("Embedding 模型（代码向量化与语义检索）")
        form = self._new_form(group)
        workspace = str(self.settings.value("embedding/workspace_id", "") or "")
        stored_url = str(self.settings.value("embedding/url", "") or "")
        self._add_field(form, "embedding/workspace_id", "百炼 WorkspaceId", workspace,
                        "没有工作空间时留空")
        url_field = self._add_field(form, "embedding/url", "Embedding API 地址", stored_url)
        url_field.setPlaceholderText(default_embedding_url(workspace))
        self._fields["embedding/workspace_id"].textChanged.connect(
            lambda text: url_field.setPlaceholderText(default_embedding_url(text.strip()))
        )
        self._add_field(form, "embedding/model", "Embedding 模型",
                        self.settings.value("embedding/model", "text-embedding-v4"))
        self._add_secret(form, "embedding/key", "Embedding API 密钥",
                         self.settings.value("embedding/key", ""))
        self._add_field(form, "embedding/dimensions", "向量维度",
                        self.settings.value("embedding/dimensions", "1024"),
                        "text-embedding-v4 支持 64 到 2048")
        self._add_field(form, "embedding/batch_size", "批大小",
                        self.settings.value("embedding/batch_size", "10"), "接口单批最多 10 个文本")
        self._add_field(form, "embedding/top_k", "检索返回数",
                        self.settings.value("embedding/top_k", "8"), "建议 5 到 10")
        form.addRow(self._build_test_row("embedding"))
        return group

    def _new_form(self, group: QGroupBox) -> QFormLayout:
        form = QFormLayout(group)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        form.setContentsMargins(14, 18, 14, 12)
        form.setSpacing(8)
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
        workspace = self._fields["embedding/workspace_id"].text().strip()
        embedding_url = self._fields["embedding/url"].text().strip() or default_embedding_url(workspace)
        return {
            "chat/url": self._fields["chat/url"].text().strip(),
            "chat/model": self._fields["chat/model"].text().strip(),
            "chat/key": self._secrets["chat/key"].text(),
            "embedding/workspace_id": workspace,
            "embedding/url": embedding_url,
            "embedding/model": self._fields["embedding/model"].text().strip() or "text-embedding-v4",
            "embedding/key": self._secrets["embedding/key"].text(),
            "embedding/dimensions": self._fields["embedding/dimensions"].text().strip() or "1024",
            "embedding/batch_size": self._fields["embedding/batch_size"].text().strip() or "10",
            "embedding/top_k": self._fields["embedding/top_k"].text().strip() or "8",
            "embedding/wizard_seen": "true",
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

        top_k = values["embedding/top_k"]
        if not top_k.isdigit() or not 1 <= int(top_k) <= 50:
            problems["embedding/top_k"] = "检索返回数必须是 1 到 50 之间的整数"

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
            self._set_status("提示：尚未填写 Embedding API 密钥，生成向量和语义检索前需要补齐。", error=False)
        elif not all((values["chat/key"], values["chat/url"], values["chat/model"])):
            self._set_status("提示：Chat 配置不完整，只能使用语义检索，暂时无法生成问答。", error=False)
        else:
            self._set_status("")
        return True

    def _set_status(self, message: str, error: bool = True) -> None:
        self.status_label.setText(message)
        if not message:
            return
        self.status_label.setStyleSheet(
            f"color: {'#B91C1C' if error else '#9A6400'}; background: transparent;"
        )

    # ------------------------------------------------------------------ 动作

    def save(self) -> None:
        if self._busy:
            return
        values = self._collect()
        if not self._validate(values):
            return
        for key, value in values.items():
            self.settings.setValue(key, value)
        self.settings.sync()
        self.settings_saved.emit(values)
        self.accept()

    def skip(self) -> None:
        """记录用户暂时跳过配置，后续在需要向量化时再次提示。"""
        self.settings.setValue("embedding/wizard_seen", "true")
        self.settings.sync()
        self.reject()

    def reject(self) -> None:
        # 连接测试进行中不允许关闭对话框，避免线程对象被提前回收。
        if self._busy:
            return
        super().reject()

    def run_connection_test(self, kind: str) -> None:
        if self._busy:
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
            if not all((values["embedding/url"], values["embedding/model"], values["embedding/key"])):
                self._show_test_result(kind, False, "请先填写 Embedding API 地址、模型和密钥")
                return
            config = {
                "api_key": values["embedding/key"],
                "base_url": values["embedding/url"],
                "model": values["embedding/model"],
                "dimensions": values["embedding/dimensions"],
            }

        self._show_test_result(kind, None, "正在测试连接…")
        self._set_busy(True, kind)
        self._test_kind = kind
        self._test_thread = QThread(self)
        self._test_worker = ConnectionTestWorker(kind, config)
        self._test_worker.moveToThread(self._test_thread)
        self._test_thread.started.connect(self._test_worker.run)
        self._test_worker.finished.connect(self._on_test_finished)
        self._test_worker.finished.connect(self._test_thread.quit)
        self._test_thread.finished.connect(self._test_worker.deleteLater)
        self._test_thread.finished.connect(self._test_thread.deleteLater)
        self._test_thread.start()

    def _on_test_finished(self, ok: bool, message: str) -> None:
        kind = self._test_kind or "chat"
        self._test_kind = None
        self._set_busy(False, kind)
        self._show_test_result(kind, ok, message)

    def _set_busy(self, busy: bool, kind: str | None = None) -> None:
        self._busy = busy
        for name in ("chat", "embedding"):
            button = getattr(self, f"{name}_test_button")
            button.setEnabled(not busy)
            button.setText("测试中…" if busy and name == kind else "测试连接")
        self.buttons.setEnabled(not busy)
        self.skip_button.setEnabled(not busy)

    def _show_test_result(self, kind: str, ok: bool | None, message: str) -> None:
        label = self._test_results[kind]
        if ok is None:
            color = "#6B7280"
        elif ok:
            color = "#0F7B3F"
        else:
            color = "#B91C1C"
        label.setStyleSheet(f"color: {color}; background: transparent;")
        label.setText(message)
