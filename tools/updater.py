"""Frozen helper: wait for normal exit, verify, switch, and recover. No process killing."""
from pathlib import Path
import argparse
import ctypes
import json
import os
import shutil
import subprocess
import sys
import time
from uuid import uuid4

from app.release import UPDATE_PUBLIC_KEY
from app.installation import read_pointer
from app.database_upgrade import database_version
from app.storage_paths import application_data_dir, DATABASE_FILENAME
from app.update_core import atomic_json, controlled_file, verify_directory, verify_manifest, version_tuple


def wait_process(pid, timeout=900):
    kernel = ctypes.windll.kernel32
    kernel.OpenProcess.restype = ctypes.c_void_p
    kernel.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    handle = kernel.OpenProcess(0x00100000, False, pid)
    if not handle:
        return
    try:
        if kernel.WaitForSingleObject(handle, timeout * 1000) != 0:
            raise RuntimeError("程序未正常退出，更新未切换")
    finally:
        kernel.CloseHandle(handle)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--pid", type=int, required=True)
    parser.add_argument("--version", required=True)
    args = parser.parse_args()
    version_tuple(args.version)
    root = Path(sys.executable).resolve().parent
    data = application_data_dir()
    release = data / "updates" / args.version
    manifest = verify_manifest((release / "manifest.json").read_bytes(), UPDATE_PUBLIC_KEY)
    if manifest["version"] != args.version:
        raise RuntimeError("版本不匹配")
    stage = release / "staged"
    verify_directory(manifest, stage)
    wait_process(args.pid)
    from PySide6.QtCore import QLockFile
    lock = QLockFile(str(data / "instance.lock"))
    if not lock.tryLock(0):
        raise RuntimeError("还有其他实例运行，更新未切换")
    old = read_pointer(root)
    if version_tuple(args.version) <= version_tuple(old["version"]):
        raise RuntimeError("拒绝降级或重复安装")
    target = root / "versions" / args.version
    if target.exists():
        verify_directory(manifest, target)
    else:
        shutil.copytree(stage, target)
        verify_directory(manifest, target)
    old_schema = max(1, database_version(data / "data" / DATABASE_FILENAME))
    nonce = uuid4().hex
    marker = root / ("startup-" + nonce + ".json")
    atomic_json(root / "current.json", {"version": args.version, "entrypoint": manifest["entrypoint"]})
    lock.unlock()
    env = dict(os.environ, CODETRACE_UPDATE_NONCE=nonce)
    try:
        child = subprocess.Popen([str(controlled_file(target, manifest["entrypoint"]))], cwd=target, env=env)
    except OSError:
        atomic_json(root / "current.json", old)
        subprocess.Popen([str(controlled_file(root / "versions" / old["version"], old["entrypoint"]))])
        raise RuntimeError("新版进程无法启动，已恢复旧版本")
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline and child.poll() is None and not marker.exists():
        time.sleep(0.2)
    if marker.exists() and json.loads(marker.read_text(encoding="utf-8")).get("version") == args.version:
        marker.unlink(missing_ok=True)
        # The launcher has exited. Replace it now; defer the running helper until exit.
        bootstrap = target / ".bootstrap"
        if (bootstrap / "CodeTrace_System.exe").is_file():
            shutil.copyfile(bootstrap / "CodeTrace_System.exe", root / "CodeTrace_System.next.exe")
            os.replace(root / "CodeTrace_System.next.exe", root / "CodeTrace_System.exe")
        if (bootstrap / "CodeTraceUpdater.exe").is_file():
            shutil.copyfile(bootstrap / "CodeTraceUpdater.exe", root / "CodeTraceUpdater.pending.exe")
            # A onefile helper has a bootloader parent that still maps its .exe after
            # the Python child exits. Wait for that parent before replacing the image.
            image_pid = os.getppid() if getattr(sys, "frozen", False) else os.getpid()
            subprocess.Popen([str(root / "CodeTrace_System.exe"), "--maintenance-only", "--wait-pid", str(image_pid)], cwd=root)
        previous = root / "versions" / old["version"]
        if previous != target and previous.is_dir() and not previous.is_symlink():
            shutil.rmtree(previous)
        shutil.rmtree(release)
        return
    if database_version(data / "data" / DATABASE_FILENAME) <= old_schema:
        atomic_json(root / "current.json", old)
        if child.poll() is None:
            # Restore the next launch target, but never run concurrent old/new processes.
            raise RuntimeError("新版未确认启动成功，已恢复旧版入口；请正常关闭新版后再启动，未强制结束程序")
        subprocess.Popen([str(controlled_file(root / "versions" / old["version"], old["entrypoint"]))])
        raise RuntimeError("新版启动失败，已恢复旧版本")
    raise RuntimeError("数据库已升级，不能启动旧版，请用新版安装包修复")


if __name__ == "__main__":
    ctypes.windll.kernel32.CreateMutexW.restype = ctypes.c_void_p
    installation_mutex = ctypes.windll.kernel32.CreateMutexW(None, False, "CodeTraceSystem.Running")
    try:
        main()
    except Exception as exc:
        ctypes.windll.user32.MessageBoxW(None, str(exc), "CodeTrace 更新未完成", 16)
        raise SystemExit(1)
