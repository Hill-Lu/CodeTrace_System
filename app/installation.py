"""Controlled install layout and startup handshake shared by launcher/UI/helper."""
from pathlib import Path
import json
import os
import sys

from .update_core import atomic_json, controlled_file, version_tuple


def install_root():
    if not getattr(sys, "frozen", False):
        return None
    exe = Path(sys.executable).resolve()
    # app binary resides in root/versions/<version>/CodeTraceApp.exe
    if exe.parent.parent.name != "versions":
        return None
    root = exe.parent.parent.parent
    return root if (root / "current.json").is_file() else None


def read_pointer(root):
    pointer = json.loads((Path(root) / "current.json").read_text(encoding="utf-8"))
    version_tuple(pointer["version"])
    controlled_file(Path(root) / "versions" / pointer["version"], pointer["entrypoint"])
    return pointer


def report_startup_success():
    root = install_root()
    nonce = os.environ.pop("CODETRACE_UPDATE_NONCE", "")
    if root and nonce and len(nonce) == 32 and all(c in "0123456789abcdef" for c in nonce):
        atomic_json(root / ("startup-" + nonce + ".json"), {"version": Path(sys.executable).parent.name})
