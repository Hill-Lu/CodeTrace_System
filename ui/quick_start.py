"""可随时重开的新手指南；说明与实际操作入口共用主窗口已有流程。"""
from __future__ import annotations

from PySide6.QtCore import QSize, QTimer, Signal, Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QHBoxLayout, QLabel,
                              QListWidget, QPushButton, QTextBrowser, QVBoxLayout, QWidget)

from .theme import current_colors


EXAMPLE_QUESTIONS = (
    "这个项目的程序入口在哪里？启动时执行了哪些步骤？",
    "项目中哪个函数负责读取文件？它是如何处理读取失败的？",
    "项目使用了哪些数据库操作？相关代码在哪里？",
)

PAGES = (
    ("认识工作台", "从读懂一个项目开始", """
### 这个程序能帮你做什么？
导入一个代码项目，用自然语言寻找相关代码，再让模型结合源码解释实现。回答附带引用，你可以点击引用回到源码核对。

### 先认识三个区域
- **左侧 · 项目文件**：导入目录或 ZIP，浏览文件，选择项目版本。
- **中间 · 代码预览**：阅读源码；下方的 AST 表格把源码按类、函数等结构拆成代码块。单击一行可定位源码。
- **右侧 · 代码问答**：输入问题，选择“语义检索”查找代码，或“问答并引用”生成解释。

### 第一次使用，按这条路线走
**导入项目 → 配置模型 → 生成向量 → 提问 → 点击证据核对。**

没有 API 密钥也可以先导入、浏览源码和查看代码块。检索与问答需要配置相应模型。

指南中的“下一步”只切换说明页，不会自动执行操作。你可以随时关闭，通过顶部 **新手指南** 或 **F1** 回到这里。
""", ()),
    ("导入项目", "第 1 步：打开你想了解的代码", """
### 怎么操作
1. 点击下方 **打开项目目录**，选择项目根文件夹；如果拿到的是压缩包，选择 **导入 ZIP**。
2. 等待扫描和解析完成。进度区域会显示处理情况，完成后显示文件数和代码块数。
3. 点击左侧文件查看源码，再点击中间下方的代码块查看函数或类的位置。

### 什么项目可以解析？
当前支持 **Python、Java、JavaScript、TypeScript / TSX**。依赖目录和构建产物会自动跳过。

### 遇到问题怎么办？
- **代码块数量为 0**：检查是否选对目录，以及是否包含支持的源码文件。
- **出现失败文件**：点击进度区域的“查看失败文件”了解原因。
- **看到 fixed / fallback**：部分文件无法按语法结构解析，程序改用按行分块，仍可查看。

点击操作按钮后指南会收起，方便选择项目；随时按 **F1** 回来继续。
""", (("打开项目目录", "directory"), ("导入 ZIP", "zip"))),
    ("配置模型", "第 2 步：配置检索与回答所需的模型", """
### 两种模型，各做一件事
- **Embedding（向量模型）**：把代码和问题转换为可比较的数值，用来找到相关代码。语义检索需要它。
- **Chat（对话模型）**：读取检索到的代码证据，生成中文解释。“问答并引用”还需要它。

### 怎么填写
1. 点击 **打开模型配置**。
2. Embedding 指定使用 **阿里云百炼 text-embedding-v4**，需要填写你自己的 **阿里云百炼 API 地址和 API Key**，不是其他平台的密钥。模型、向量维度（1024）和批大小（10）由系统固定；没有 WorkspaceId 时留空，填写 WorkspaceId 也不会自动生成 API 地址。
3. Chat 模型**不限平台**，但服务需要支持本系统使用的 **OpenAI 兼容 Chat 接口**。填写该平台提供的 **API 地址、模型名和 API Key**，不要求使用阿里云。Chat 模型与 Embedding 模型不要填反。
4. 分别点击 **测试连接**，根据提示修正后，点击 **保存配置**。

### 需要知道
密钥从你使用的模型服务平台获取，不是本软件的登录密码。模型服务可能按用量计费；向量化和问答会把相应的代码内容发送到你配置的服务。

指南显示“已填写”只表示配置项已填好，不代表连接测试已通过。暂时没有密钥，可以稍后从 **设置 → 模型与 API 配置** 补齐。

系统不会提供默认请求地址；输入框中的引导文字不属于配置。地址或密钥未填完整时不能发起请求。问答区会保留你发送的问题并提示缺少配置，不会自动弹出设置或自动重发。请手动打开设置，保存配置后重新提问。
""", (("打开模型配置", "settings"),)),
    ("生成向量", "第 3 步：让代码可以被语义检索", """
### 开始前确认
已经导入项目，并完成 Embedding 配置。建议先在模型设置里测试连接。

### 怎么操作
1. 点击 **生成当前版本向量**，也可以使用主界面代码区的“生成向量”按钮。
2. 等待进度完成。代码较多时需要更长时间，可以在任务进度区域取消。
3. 看到 **向量：已完成** 后，就可以开始检索和问答。

### 什么时候需要再生成？
索引对应具体项目版本、Embedding 模型和维度。切换到未生成索引的版本，或更换模型 / 维度后，应再次点击“生成向量”。匹配的现有索引会被复用。

### 如果失败
先检查密钥、模型、维度和网络，再在设置里测试 Embedding 连接。取消或失败后，先解决提示中的原因，再重新生成。

只修改 Chat 模型或界面颜色，不需要重新生成向量。
""", (("生成当前版本向量", "embedding"),)),
    ("提问与核对", "第 4 步：提问，并沿着证据读源码", """
### 先试一个具体问题
选择下方示例并点击 **填入问题**，程序会把它放入右侧输入框，**不会自动发送**。可以根据你的项目修改后再提交。

### 两个按钮有什么区别？
- **语义检索**：查找相关代码块，适合想自己阅读源码时使用。只需要 Embedding 配置和当前版本索引。
- **问答并引用 / Enter**：在检索基础上生成解释，还需要 Chat 配置。**Ctrl+Enter** 在输入框中换行。

### 回答怎么读？
回答会逐段出现。完成后，点击下方的 **引用证据卡片**，可以打开对应文件并定位源码行。正文中的 [1] 等编号对应证据卡片。

证据可信度来自检索相似度，反映相关程度，**不等于回答正确率**；重要结论请结合源码核对。

若显示“未保存”，说明回答中断、被截断或保存失败。不要把半截答案视为完整结论，可以根据错误提示处理后重新提问。
""", (("填入问题", "question"),)),
    ("常用操作与排错", "准备好了，开始探索你的项目", """
### 记住这几个入口
- **Ctrl+O**：打开项目目录。
- **F1 / 顶部新手指南**：再次打开本指南，继续上次阅读的位置。
- **Enter / Ctrl+Enter**：发送问题 / 换行。
- **顶部外观与主题**：选择浅色、深色或自定义配色，保存后自动记住。
- **顶部项目 / 代码 / 问答开关**：显示或隐藏对应区域；拖动分隔条调整宽度。

### 代码改了怎么办？
使用“重新扫描当前版本”。源码变化后会生成新版本，再为新版本生成向量。你也可以用左下方版本下拉框切换已有版本。

### 常见卡点
- **提示未生成向量**：先完成当前版本的向量化，确认“向量：已完成”。
- **接口请求失败**：到模型配置分别测试连接，检查服务地址、密钥、模型权限和网络。
- **回答不相关**：提问时补充函数名、文件名或具体行为，查看检索到的代码是否匹配。
- **按钮暂时不可用**：所有后台任务共用一个执行位置，不排队；任务结束前不能导入、切换版本、修改模型配置或清空对话。仍可浏览源码、调整主题和阅读指南。
- **停止回答**：点击问答区“停止回答”，已显示片段保留并标注“已停止，未保存”，不写入历史与证据。等待“正在停止…”结束后即可重新提问。语义检索也可停止，导入与向量化在进度区域取消。
- **任务中关闭窗口**：程序自动取消任务并显示退出状态，等待后台线程和资源清理后退出，不弹确认框。连接测试窗口同样先停止测试再关闭。本地保存操作若已开始，会等待完成，请勿强制结束进程。

导入与浏览源码不需要模型服务。先从一个小项目和一个具体问题开始，比一次问整个项目更容易上手。
""", (("调整外观", "appearance"),)),
)


def should_show_guide(settings) -> bool:
    return (not settings.value("guide/seen", False, type=bool)
            or settings.value("guide/show_on_start", False, type=bool))


class QuickStartDialog(QDialog):
    action_requested = Signal(str, str)

    def __init__(self, settings, state_provider, parent=None):
        super().__init__(parent)
        self._completed = False
        self.setWindowFlag(Qt.WindowType.WindowCloseButtonHint, False)
        self.settings = settings
        self.state_provider = state_provider
        self.setWindowTitle("新手指南 · 代码语义检索工作台")
        self.resize(860, 650)
        self.setMinimumSize(680, 480)
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 16)
        heading = QLabel("新手指南")
        heading.setObjectName("pageTitle")
        root.addWidget(heading)
        self.status = QLabel()
        self.status.setObjectName("mutedLabel")
        self.status.setWordWrap(True)
        root.addWidget(self.status)
        content = QHBoxLayout()
        self.navigation = QListWidget()
        self.navigation.setObjectName("guideNavigation")
        self.navigation.setFixedWidth(170)
        self.navigation.setSpacing(3)
        self.navigation.setMouseTracking(True)
        for index, page in enumerate(PAGES):
            self.navigation.addItem(f"{index + 1:02d}  {page[0]}")
        content.addWidget(self.navigation)
        right = QVBoxLayout()
        self.title = QLabel()
        self.title.setObjectName("sectionTitle")
        self.title.setWordWrap(True)
        right.addWidget(self.title)
        self.body = QTextBrowser()
        self.body.setObjectName("guideBody")
        self.body.setOpenExternalLinks(False)
        right.addWidget(self.body, 1)
        self.examples = QComboBox()
        self.examples.addItems(EXAMPLE_QUESTIONS)
        self.examples.setMinimumContentsLength(12)
        self.examples.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.examples.setToolTip("示例只填入输入框，不会自动发送")
        right.addWidget(self.examples)
        self.action_hint = QLabel()
        self.action_hint.setObjectName("mutedLabel")
        self.action_hint.setWordWrap(True)
        right.addWidget(self.action_hint)
        self.actions = QHBoxLayout()
        right.addLayout(self.actions)
        content.addLayout(right, 1)
        root.addLayout(content, 1)
        self.show_on_start = QCheckBox("每次启动时显示指南")
        self.show_on_start.setChecked(settings.value("guide/show_on_start", False, type=bool))
        self.show_on_start.toggled.connect(self._save_preference)
        root.addWidget(self.show_on_start)
        footer = QHBoxLayout()
        self.progress = QLabel()
        self.progress.setObjectName("mutedLabel")
        footer.addWidget(self.progress)
        footer.addStretch()
        self.previous = QPushButton("上一步")
        self.previous.setObjectName("ghostButton")
        self.previous.clicked.connect(lambda: self.navigation.setCurrentRow(self.navigation.currentRow() - 1))
        self.next = QPushButton("下一步")
        self.next.clicked.connect(self._next)
        for button in (self.previous, self.next):
            button.setAutoDefault(False)
            footer.addWidget(button)
        root.addLayout(footer)
        self.action_buttons = {}
        self.navigation.currentRowChanged.connect(self._change_page)
        try:
            page = int(settings.value("guide/page", 0))
        except (TypeError, ValueError):
            page = 0
        self.navigation.setCurrentRow(max(0, min(page, len(PAGES) - 1)))
        self.refresh_theme()
        self.refresh_timer = QTimer(self)
        self.refresh_timer.setInterval(1000)
        self.refresh_timer.timeout.connect(self.refresh_state)

    def _change_page(self, index):
        if index < 0:
            return
        self.settings.setValue("guide/page", index)
        self.title.setText(PAGES[index][1])
        self.body.setMarkdown(PAGES[index][2])
        self.body.verticalScrollBar().setValue(0)
        self.progress.setText(f"阅读进度 {index + 1} / {len(PAGES)}")
        self.previous.setEnabled(index > 0)
        self.next.setText("完成指南" if index == len(PAGES) - 1 else "下一步")
        self.examples.setVisible(index == 4)
        while self.actions.count():
            item = self.actions.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self.action_buttons = {}
        for text, action in PAGES[index][3]:
            button = QPushButton(text)
            button.setAutoDefault(False)
            button.clicked.connect(lambda _checked=False, key=action: self._request(key))
            self.action_buttons[action] = button
            self.actions.addWidget(button)
        self.actions.addStretch()
        self.refresh_state()

    def refresh_state(self):
        state = self.state_provider()
        self.status.setText("  ·  ".join((
            "项目：已导入" if state.get("project") else "项目：待导入",
            "向量配置：已填写" if state.get("embedding") else "向量配置：待填写",
            "当前索引：已就绪" if state.get("index") else "当前索引：未就绪",
            "Chat 配置：已填写" if state.get("chat") else "Chat 配置：待填写",
        )))
        for action, button in self.action_buttons.items():
            hint = self.action_block_reason(action, state)
            button.setEnabled(not hint)
            button.setToolTip(hint)
        hints = [self.action_block_reason(action, state) for action in self.action_buttons]
        self.action_hint.setText(next((hint for hint in hints if hint), ""))

    @staticmethod
    def action_block_reason(action, state):
        if state.get("busy") and action != "appearance":
            return "当前任务正在运行，可继续阅读；请等待任务结束后再执行操作。"
        if action in {"embedding", "question"} and not state.get("project"):
            return "请先在“导入项目”步骤打开一个项目。"
        if action in {"embedding", "question"} and not state.get("embedding"):
            return "请先在“配置模型”步骤填写 Embedding 配置。"
        if action == "question" and not state.get("index"):
            return "请先完成当前版本的向量生成。"
        return ""

    def _request(self, action):
        if self.action_block_reason(action, self.state_provider()):
            self.refresh_state()
            return
        question = self.examples.currentText() if action == "question" else ""
        self.action_requested.emit(action, question)

    def _next(self):
        index = self.navigation.currentRow()
        if index == len(PAGES) - 1:
            self._completed = True
            self.accept()
        else:
            self.navigation.setCurrentRow(index + 1)

    def reject(self) -> None:
        """指南只能通过最后一页的“完成指南”结束。"""
        if self._completed:
            super().reject()

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt API name
        if self._completed:
            event.accept()
        else:
            event.ignore()

    def _save_preference(self, checked):
        self.settings.setValue("guide/show_on_start", checked)
        self.settings.sync()

    def refresh_theme(self):
        # 显式分配整行高度，避免 Windows 原生样式的行布局与 QSS
        # 垂直 padding 不一致，导致悬停背景覆盖相邻条目。
        metrics = self.navigation.fontMetrics()
        row_height = max(42, metrics.height() + 24)
        width = 170
        for index in range(self.navigation.count()):
            item = self.navigation.item(index)
            item.setSizeHint(QSize(0, row_height))
            width = max(width, metrics.horizontalAdvance(item.text()) + 42)
        self.navigation.setFixedWidth(width)
        self.navigation.doItemsLayout()
        colors = current_colors()
        self.body.document().setDefaultStyleSheet(
            f"body {{ color: {colors['text']}; }} "
            "h3 { margin-top: 14px; margin-bottom: 6px; } p, li { line-height: 150%; }"
        )
        index = max(0, self.navigation.currentRow())
        scroll = self.body.verticalScrollBar().value()
        self.body.setMarkdown(PAGES[index][2])
        self.body.verticalScrollBar().setValue(scroll)

    def showEvent(self, event):
        super().showEvent(event)
        self.settings.setValue("guide/seen", True)
        self.settings.sync()
        self.refresh_state()
        self.refresh_timer.start()

    def hideEvent(self, event):
        self.refresh_timer.stop()
        self.settings.sync()
        super().hideEvent(event)
