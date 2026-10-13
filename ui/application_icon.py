"""Application identity shared by Qt windows and dialogs, including frozen builds."""
from pathlib import Path
from PySide6.QtGui import QIcon


def application_icon():
    root = Path(__file__).resolve().parents[1]
    for path in (root / "assets" / "CodeTrace_System.ico", root / "packaging" / "assets" / "CodeTrace_System.ico"):
        if path.is_file():
            icon = QIcon(str(path))
            if not icon.isNull():
                return icon
    raise RuntimeError("应用图标资源缺失，请使用完整安装包修复")


def apply_application_icon(app):
    app.setWindowIcon(application_icon())
