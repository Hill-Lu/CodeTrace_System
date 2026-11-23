"""生成任务 D 的交互效果截图（停止回答、悬停时间复制、窄宽度可读性）。

脚本使用 offscreen 平台和临时数据库，不读写用户的真实项目数据：
    python tools/render_chat_screenshots.py
输出目录：docs/images/task-d/
"""
from __future__ import annotations

import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import QApplication, QPushButton

from app.projects.project_service import ProjectService
from app.storage.database import Repository
from main import CodeLensWindow
from ui.chat_panel import ChatPanel
from ui.theme import apply_application_theme

OUTPUT = ROOT / "docs" / "images" / "task-d"


def settle(app: QApplication, times: int = 10) -> None:
    for _ in range(times):
        app.processEvents()


def save(widget, name: str) -> None:
    widget.show()
    path = OUTPUT / name
    widget.grab().save(str(path))
    print(f"saved {path}")


def stop_button_shot(app: QApplication) -> None:
    panel = ChatPanel()
    panel.resize(560, 620)
    panel.clear()
    panel.add_user("这个项目的用户登录流程在哪里实现？",
                   datetime.now(timezone.utc).isoformat())
    panel.set_busy(True, "正在检索代码并生成回答…")
    panel.append_stream("登录流程从 `login_view` 开始，校验逻辑位于 `auth_service`……")
    panel._flush_stream()
    panel.scroll_to_bottom()
    settle(app)
    save(panel, "01_inplace_stop.png")
    panel.close()


def hover_time_copy_shot(app: QApplication) -> None:
    panel = ChatPanel()
    panel.resize(560, 430)
    panel.clear()
    local = datetime.now().astimezone()
    same_year = (local - timedelta(days=20)).replace(microsecond=0)
    cross_year = local.replace(year=local.year - 1, month=12, day=31,
                               hour=23, minute=30, second=0, microsecond=0)
    panel.add_user("登录失败时，错误码是在哪里生成的？", same_year.isoformat())
    panel.add_user("这个函数的调用链是什么？", cross_year.isoformat())
    panel.scroll_to_bottom()
    settle(app)
    from ui.chat_panel import UserBubble
    bubbles = panel.findChildren(UserBubble)
    for bubble in bubbles:
        bubble.meta.show()
    panel.scroll_to_bottom()
    settle(app)
    save(panel, "02_hover_time_and_copy.png")
    panel.close()


def narrow_evidence_shot(app: QApplication) -> None:
    panel = ChatPanel()
    panel.setFixedWidth(420)
    panel.resize(420, 760)
    # 先按窄宽度完成一次布局，再加入消息，避免复用宽面板时的气泡固定宽度。
    panel.show()
    settle(app)
    panel.clear()
    panel.add_user("请说明这个超长路径文件里的处理逻辑，并给出引用。",
                   datetime.now(timezone.utc).isoformat())
    panel.add_assistant(
        "回答摘要：入口在 `handle_request`，随后调用 `_validate_token`。\n\n"
        "```python\n"
        "def handle_request(request, *, timeout=30, retries=3):\n"
        "    return _validate_token(request.headers.get('Authorization'), timeout=timeout)\n"
        "```\n\n"
        "具体实现见 [1]。")
    long_path = ("src/main/java/com/example/platform/authentication/"
                 "controller/UserAuthenticationController.java")
    panel.add_evidence([{
        "number": 1, "path": long_path, "symbol": "handleRequestWithLongMethodName",
        "start_line": 128, "end_line": 196, "final_score": 0.86,
        "evidence_role": "direct", "reason": "直接实现请求校验与令牌解析。",
    }])
    settle(app)
    heading = next(button for button in panel.findChildren(QPushButton)
                   if button.text().startswith("代码证据"))
    heading.click()
    toggle = panel.findChild(QPushButton, "evidenceToggle")
    toggle.click()
    settle(app)
    panel._apply_widths()
    panel.scroll_to_bottom()
    settle(app)
    save(panel, "03_narrow_evidence_card.png")
    panel.close()


def chunk_table_shot(app: QApplication) -> None:
    """真实主窗口中的代码块表头，压缩到窄面板宽度。"""
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        repository = Repository(root / "data.sqlite3")
        project = root / "demo"
        nested = project / "src" / "main" / "java" / "com" / "example" / "platform" / "auth"
        nested.mkdir(parents=True)
        (nested / "UserAuthenticationController.java").write_text(
            "class UserAuthenticationController {\n"
            "    void handleRequest() {}\n"
            "}\n", encoding="utf-8")
        version = ProjectService(repository, root / "storage").import_directory(project)
        settings = QSettings(str(root / "settings.ini"), QSettings.Format.IniFormat)
        settings.setValue("guide/seen", True)
        with patch("main.QSettings", return_value=settings), \
             patch("main.Repository", return_value=repository):
            window = CodeLensWindow()
        window.updates.check = lambda **kwargs: None
        window.current_project_id = version.project_id
        window.current_version_id = version.version_id
        window.populate_chunks(version.version_id)
        window.resize(window.minimumWidth(), 760)
        window.show()
        settle(app)
        window.main_splitter.setSizes([240, 480, 360])
        settle(app)
        window.chunk_panel.setFixedWidth(420)
        settle(app)
        window.chunk_table.setFixedHeight(220)
        settle(app)
        save(window.chunk_table, "04_narrow_chunk_table.png")
        window.close()
        window.deleteLater()


def main() -> int:
    app = QApplication.instance() or QApplication([])
    for name in (r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\simsun.ttc"):
        if Path(name).is_file():
            QFontDatabase.addApplicationFont(name)
    families = set(QFontDatabase.families())
    for family in ("Microsoft YaHei UI", "Microsoft YaHei", "SimSun", "Segoe UI"):
        if family in families:
            app.setFont(QFont(family, 9))
            break
    apply_application_theme(app, {})
    OUTPUT.mkdir(parents=True, exist_ok=True)
    stop_button_shot(app)
    hover_time_copy_shot(app)
    narrow_evidence_shot(app)
    chunk_table_shot(app)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
