"""Fixed shortcut entry; tolerate the old onefile helper's delayed image release."""
from pathlib import Path
import os
import subprocess
import sys
import time
import traceback
from app.updates.installation import read_pointer
from app.updates.update_core import controlled_file
from app.storage.storage_paths import application_data_dir
from app.runtime.windows_support import refresh_shell_icon, show_error


def wait_process(pid):
    import ctypes
    kernel = ctypes.windll.kernel32
    kernel.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
    kernel.OpenProcess.restype = ctypes.c_void_p
    kernel.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    handle = kernel.OpenProcess(0x00100000, False, pid)
    if handle:
        try:
            if kernel.WaitForSingleObject(handle, 120000) != 0:
                raise RuntimeError("更新辅助程序尚未退出")
        finally:
            kernel.CloseHandle(handle)


def maintenance(root, wait_pid=None, retry_timeout=15):
    if wait_pid is not None:
        wait_process(wait_pid)
    pending = root / "CodeTraceUpdater.pending.exe"
    if not pending.is_file():
        return
    deadline = time.monotonic() + retry_timeout
    while True:
        try:
            os.replace(pending, root / "CodeTraceUpdater.exe")
            break
        except PermissionError:
            # 1.0.0 passed its Python child PID: its outer bootloader can still
            # map the helper image briefly after that child has exited.
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.25)
    try:
        refresh_shell_icon(root / "CodeTrace_System.exe")
    except Exception:
        pass  # Explorer notification must not invalidate a successful replacement.


def log_error():
    path = application_data_dir() / "updates" / "launcher.log"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as stream:
            stream.write(time.strftime("%Y-%m-%d %H:%M:%S") + "\n" + traceback.format_exc() + "\n")
    except OSError:
        pass
    return path


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--maintenance-only", action="store_true")
    parser.add_argument("--wait-pid", type=int)
    args, forward = parser.parse_known_args(argv)
    root = Path(sys.executable).resolve().parent
    if args.maintenance_only:
        try:
            maintenance(root, args.wait_pid)
            return 0
        except Exception as exc:
            log = log_error()
            show_error(f"更新收尾未完成，已启动的新版本不受影响。下次启动将重试。\n{exc}\n日志：{log}", "CodeTrace 更新收尾")
            return 1
    # Recover a pending helper from an interrupted or older update on next launch.
    try:
        maintenance(root)
    except Exception:
        log_error()
    try:
        pointer = read_pointer(root)
        binary = controlled_file(root / "versions" / pointer["version"], pointer["entrypoint"])
        subprocess.Popen([str(binary), *forward], cwd=binary.parent)
        return 0
    except Exception as exc:
        log = log_error()
        show_error(f"启动文件缺失或版本信息损坏，请重新运行完整安装包修复。\n{exc}\n日志：{log}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
