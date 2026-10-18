"""Stable per-user data paths, independent of the executable directory."""
import os
from pathlib import Path


def application_data_dir() -> Path:
    local = os.environ.get("LOCALAPPDATA")
    return (Path(local) if local else Path.home() / "AppData" / "Local") / "CodeTrace_System"


DATABASE_FILENAME = "codetrace_system.sqlite3"
