"""Run in the pinned Windows x64 build environment; no secrets or user data collected."""
import argparse
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.updates.release import VERSION


def run(*args):
    environment = dict(os.environ)
    windows = Path(environment.get("SystemRoot", r"C:\Windows"))
    # Build hosts may carry Poppler/ICU/old API-forwarder DLLs on PATH (e.g. IDE tools).
    # Qt uses Windows ICU; collecting an unrelated ICU DLL produces error 127 at startup.
    environment["PATH"] = os.pathsep.join(map(str, (Path(sys.executable).parent, windows / "System32", windows)))
    for name in ("PYTHONPATH", "QT_PLUGIN_PATH", "QT_QPA_PLATFORM_PLUGIN_PATH"):
        environment.pop(name, None)
    subprocess.run(list(map(str, args)), check=True, cwd=ROOT, env=environment)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--public-key", type=Path)
    parser.add_argument("--iscc", type=Path, help="Inno Setup compiler path")
    parser.add_argument("--development", action="store_true", help="Unsigned-development build with updates disabled")
    parser.add_argument("--refresh-layout", action="store_true", help="Replace this build's generated version folder, not user installations")
    parser.add_argument("--assemble-only", action="store_true", help="Assemble already built dist executables and compile Setup")
    args = parser.parse_args()
    if platform.system() != "Windows" or platform.machine().lower() not in ("amd64", "x86_64"):
        raise RuntimeError("必须在 Windows x64 构建")
    if sys.version_info[:3] != (3, 13, 12):
        raise RuntimeError("锁定构建环境为 Python 3.13.12 x64")
    if not args.public_key and not args.development:
        raise RuntimeError("正式构建必须配置发布公钥，开发构建请明确 --development")
    hook = ROOT / "build" / "release_key_hook.py"
    hook.parent.mkdir(parents=True, exist_ok=True)
    key = args.public_key.read_text(encoding="ascii").strip() if args.public_key else ""
    if key:
        import base64
        if len(base64.b64decode(key, validate=True)) != 32:
            raise ValueError("发布公钥格式错误")
    hook.write_text("from app.updates import release\nrelease.UPDATE_PUBLIC_KEY = " + repr(key) + "\n", encoding="utf-8")
    common = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--noupx", "--windowed", "--paths", ROOT,
              "--runtime-hook", hook, "--distpath", ROOT / "dist", "--workpath", ROOT / "build", "--specpath", ROOT / "build"]
    targets = [("main.py", "CodeTraceApp", False), ("tools/launcher.py", "CodeTrace_System", True), ("tools/updater.py", "CodeTraceUpdater", True)]
    for script, name, onefile in ([] if args.assemble_only else targets):
        command = [*common, "--name", name, "--onefile" if onefile else "--onedir"]
        if name in ("CodeTraceApp", "CodeTrace_System", "CodeTraceUpdater"):
            command += ["--icon", ROOT / "packaging" / "assets" / "CodeTrace_System.ico"]
        if script in ("main.py", "tools/updater.py"):
            command += ["--add-data", str(ROOT / "packaging" / "assets" / "CodeTrace_System.ico") + os.pathsep + "assets"]
        if script == "main.py":
            for package in ("tree_sitter", "tree_sitter_python", "tree_sitter_java", "tree_sitter_javascript", "tree_sitter_typescript", "faiss", "numpy", "cryptography"):
                command += ["--collect-all", package]
        command += ["--exclude-module", "PySide6.QtWebEngineCore", "--exclude-module", "PySide6.QtWebEngineWidgets", ROOT / script]
        run(*command)
    layout = ROOT / "release-output" / "install"
    app = layout / "versions" / VERSION
    if app.exists():
        marker = layout / "codetrace-install.marker"
        if not args.refresh_layout or not marker.is_file() or marker.read_text(encoding="ascii") != "CodeTrace_System" or app.is_symlink() or not app.resolve().is_relative_to((ROOT / "release-output").resolve()):
            raise RuntimeError("已有组装目录，请明确 --refresh-layout 后重试")
        shutil.rmtree(app)
    shutil.copytree(ROOT / "dist" / "CodeTraceApp", app)
    for name in ("CodeTrace_System.exe", "CodeTraceUpdater.exe"):
        shutil.copyfile(ROOT / "dist" / name, layout / name)
    (layout / "current.json").write_text(json.dumps({"version": VERSION, "entrypoint": "CodeTraceApp.exe"}), encoding="utf-8")
    (layout / "codetrace-install.marker").write_text("CodeTrace_System", encoding="ascii")
    if args.iscc:
        run(args.iscc, f"/DAppVersion={VERSION}", f"/DSourceDir={layout}", ROOT / "packaging" / "CodeTrace_System.iss")
    else:
        print("程序目录已生成。安装包还需安装 Inno Setup，并用 --iscc 指定 ISCC.exe 后编译。")


if __name__ == "__main__":
    main()
