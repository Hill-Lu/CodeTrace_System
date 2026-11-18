"""Packaged runtime acceptance without opening user data or calling a paid API."""
def run(report_path):
    import json
    from pathlib import Path
    import ssl
    import sqlite3
    import numpy as np
    import faiss
    from tree_sitter import Parser
    from app.projects.parser_service import GRAMMARS
    from PySide6.QtWidgets import QApplication, QWidget
    from app.updates.release import VERSION, UPDATE_PUBLIC_KEY
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    import openai
    samples = {"python": b"def f(): return 1", "java": b"class A { int f(){return 1;} }",
               "javascript": b"function f(){return 1;}", "typescript": b"function f(): number {return 1;}",
               "tsx": b"const A = () => <div/>;"}
    results = {language: not Parser(GRAMMARS[language]).parse(source).root_node.has_error for language, source in samples.items()}
    matrix = np.array([[1, 0]], dtype="float32")
    index = faiss.IndexFlatIP(2); index.add(matrix)
    results["faiss_numpy"] = int(index.search(matrix, 1)[1][0][0]) == 0
    app = QApplication.instance() or QApplication([])
    widget = QWidget(); widget.resize(320, 200); widget.show(); app.processEvents(); widget.close()
    results["qt_widgets"] = True
    from ui.application_icon import apply_application_icon
    from PySide6.QtWidgets import QMessageBox
    apply_application_icon(app)
    results["application_icon"] = not app.windowIcon().isNull()
    dialog = QMessageBox()
    results["dialog_icon"] = not dialog.windowIcon().isNull()
    dialog.close()
    results["ssl"] = bool(ssl.create_default_context())
    results["sqlite"] = bool(sqlite3.sqlite_version)
    results["openai_sdk"] = bool(openai.__version__)
    key = Ed25519PrivateKey.generate(); key.public_key().verify(key.sign(b"test"), b"test")
    results["ed25519"] = True
    results["release_public_key"] = bool(UPDATE_PUBLIC_KEY)
    Path(report_path).write_text(json.dumps({"version": VERSION, "checks": results, "passed": all(results.values())}, indent=2), encoding="utf-8")
    return 0 if all(results.values()) else 1
