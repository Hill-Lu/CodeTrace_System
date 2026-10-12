"""Fixed shortcut entry, frozen separately from the versioned app."""
from pathlib import Path
import subprocess
import sys
from app.installation import read_pointer
from app.update_core import controlled_file


def maintenance(root):
    import argparse
    import ctypes
    parser = argparse.ArgumentParser()
    parser.add_argument("--maintenance-only", action="store_true")
    parser.add_argument("--wait-pid", type=int, required=True)
    args = parser.parse_args()
    kernel = ctypes.windll.kernel32
    kernel.OpenProcess.restype = ctypes.c_void_p
    kernel.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    handle = kernel.OpenProcess(0x00100000, False, args.wait_pid)
    if handle:
        try:
            if kernel.WaitForSingleObject(handle, 120000) != 0:
                raise RuntimeError("更新辅助程序尚未退出")
        finally:
            kernel.CloseHandle(handle)
    import os
    pending = root / "CodeTraceUpdater.pending.exe"
    if pending.is_file():
        os.replace(pending, root / "CodeTraceUpdater.exe")

if __name__ == "__main__":
    try:
        root = Path(sys.executable).resolve().parent
        if "--maintenance-only" in sys.argv:
            maintenance(root)
            raise SystemExit(0)
        pointer = read_pointer(root)
        binary = controlled_file(root / "versions" / pointer["version"], pointer["entrypoint"])
        subprocess.Popen([str(binary), *sys.argv[1:]], cwd=binary.parent)
    except Exception:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, "启动文件缺失或版本信息损坏，请重新运行完整安装包修复。", "CodeTrace System", 16)
