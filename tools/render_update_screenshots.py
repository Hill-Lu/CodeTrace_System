"""任务 A 的界面自验脚本：渲染更新状态条与辅助程序阶段窗口的截图。

用法（Windows + 系统字体环境）：

    python tools/render_update_screenshots.py [输出目录]

默认输出到 ``docs/images/task-a-update``。脚本只读当前仓库代码，使用临时
数据库与临时 QSettings，不接触用户项目和真实更新站点。
"""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.pop("QT_QPA_PLATFORM", None)

from PySide6.QtCore import QRect, QSettings
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QApplication

from app.storage.database import Repository
import main as main_module
from ui.theme import apply_application_theme, load_theme
from ui.update_progress_dialog import UpdateProgressWindow

OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "docs" / "images" / "task-a-update"
OUT.mkdir(parents=True, exist_ok=True)


def save_status_bar(window, name: str) -> None:
    """只截状态栏右侧区域，便于评审检查文案与状态样式。"""
    full = window.grab()
    bar_height = window.statusBar().height()
    rect = QRect(full.width() - 700, full.height() - bar_height - 2, 700, bar_height + 2)
    crop = full.copy(rect)
    crop.scaled(crop.width() * 2, crop.height() * 2).save(str(OUT / name))


def save_window(window, name: str) -> None:
    pixmap = window.grab()
    pixmap.scaled(pixmap.width() * 2, pixmap.height() * 2).save(str(OUT / name))


app = QApplication.instance() or QApplication([])
temp = tempfile.TemporaryDirectory()
settings = QSettings(str(Path(temp.name) / "settings.ini"), QSettings.Format.IniFormat)
settings.setValue("guide/seen", True)
settings.setValue("embedding/wizard_seen", "true")
repository = Repository(Path(temp.name) / "demo.sqlite3")
main_module.QSettings = lambda *a, **k: settings
main_module.Repository = lambda *a, **k: repository
apply_application_theme(app, load_theme(settings))
window = main_module.CodeLensWindow()
window.resize(1440, 900)
window.show()
app.processEvents()

window.updates.check_started.emit()
window.updates.busy_changed.emit(True)
app.processEvents()
app.processEvents()
save_status_bar(window, "01_checking.png")

window.updates.busy_changed.emit(False)
window.updates.check_finished.emit("available", "1.0.8")
app.processEvents()
save_status_bar(window, "02_available.png")

window.updates.check_finished.emit("latest", "1.0.7")
app.processEvents()
save_status_bar(window, "03_latest.png")

window.updates.check_finished.emit("failed", "网络不可达")
app.processEvents()
save_status_bar(window, "04_failed.png")

window.updates.check_finished.emit("ready", "1.0.8")
app.processEvents()
save_status_bar(window, "05_ready.png")

progress = UpdateProgressWindow(version="1.0.8", previous="1.0.7")
progress.show()
for index, stage in ((6, "waiting"), (7, "verifying"), (8, "switching"), (9, "starting")):
    progress.set_stage(stage)
    app.processEvents()
    save_window(progress, f"0{index}_helper_{stage}.png")
progress.fail("更新文件完整性校验失败，旧版本仍在，可重新下载后再试。")
app.processEvents()
save_window(progress, "10_helper_error.png")

# 深色主题下同一组状态需要保持可读性。
apply_application_theme(app, {"preset": "dark", "colors": {}})
app.processEvents()
window.updates.check_started.emit()
app.processEvents()
app.processEvents()
save_status_bar(window, "11_dark_checking.png")
window.updates.check_finished.emit("available", "1.0.8")
app.processEvents()
save_status_bar(window, "12_dark_available.png")
window.updates.check_finished.emit("failed", "网络不可达")
app.processEvents()
save_status_bar(window, "13_dark_failed.png")
apply_application_theme(app, load_theme(settings))

window.close()
app.processEvents()
temp.cleanup()
print("已生成截图：", sorted(p.name for p in OUT.glob("*.png")))
