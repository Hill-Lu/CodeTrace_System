"""Independent update jobs; business tasks are never cancelled for an update."""
from pathlib import Path
import json
import os
import subprocess
import time

from PySide6.QtCore import QObject, QTimer
from PySide6.QtWidgets import QMessageBox, QProgressDialog

from app.release import VERSION, UPDATE_ORIGIN, UPDATE_PUBLIC_KEY, SCHEMA_VERSION
from app.installation import install_root
from app.storage_paths import application_data_dir
from app.task_control import TaskController
from app.update_core import MAX_MANIFEST, UpdateError, assemble, atomic_json, download_size, network_open, verify_manifest, version_tuple


class UpdateManager(QObject):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.jobs = TaskController(self)
        self.jobs.result.connect(self._result)
        self.jobs.event.connect(self._event)
        self.jobs.settled.connect(self._settled)
        self.manual = False
        self.manifest = None
        self.envelope = None
        self.progress = None
        self.ready = False
        self.restart_pending = False
        self.download_pending = False
        self.window.tasks.settled.connect(self._business_settled)

    def check(self, manual=True):
        if not self.jobs.available:
            return
        self.manual = manual
        if not UPDATE_PUBLIC_KEY or not install_root():
            if manual:
                QMessageBox.information(self.window, "检查更新", "当前为开发版本，或尚未配置正式发布公钥。请安装正式发行包后检查更新。")
            return
        last = float(self.window.settings.value("updates/last_check", 0) or 0)
        if not manual and time.time() - last < 86400:
            return
        self.window.settings.setValue("updates/last_check", time.time())
        def operation(token, send):
            with network_open(UPDATE_ORIGIN + "/stable.json") as response:
                envelope = response.read(MAX_MANIFEST + 1)
            token.check()
            if len(envelope) > MAX_MANIFEST:
                raise UpdateError("版本清单超过安全大小")
            m = verify_manifest(envelope, UPDATE_PUBLIC_KEY)
            if m["schema_version"] < SCHEMA_VERSION:
                raise UpdateError("发布版本数据库不兼容")
            root = install_root()
            cache = application_data_dir() / "updates" / m["version"] / "cache"
            size = download_size(m, root / "versions" / VERSION, cache, token.check)
            return {"manifest": m, "envelope": envelope, "download_size": size}
        self.jobs.start("update-check", operation)

    def _result(self, kind, status, payload):
        if self.window._closing:
            return
        if status != "success":
            if self.manual or kind == "update-download":
                QMessageBox.information(self.window, "更新", "已取消下载，已校验文件可复用。" if status == "cancelled" else "更新未完成，现有程序不受影响。\n" + str(payload))
            return
        if kind == "update-check":
            self.manifest, self.envelope = payload["manifest"], payload["envelope"]
            if version_tuple(self.manifest["version"]) <= version_tuple(VERSION):
                if self.manual:
                    QMessageBox.information(self.window, "检查更新", "当前已是最新版本 " + VERSION)
                return
            if not self.manual and self.window.settings.value("updates/ignored") == self.manifest["version"]:
                return
            message = QMessageBox(self.window)
            message.setWindowTitle("CodeTrace 有可用更新")
            message.setText(f"{VERSION} → {self.manifest['version']}\n需要下载 {payload['download_size'] / 1024**2:.1f} MB\n\n{self.manifest['notes']}")
            message.setTextFormat(__import__('PySide6.QtCore', fromlist=['Qt']).Qt.TextFormat.PlainText)
            if self.manifest["database_policy"] == "reset_confirmed":
                message.setInformativeText("此版本需要清除项目、聊天和向量数据，仅保留模型配置；启动新版时还需确认。")
            download = message.addButton("下载更新", QMessageBox.ButtonRole.AcceptRole)
            ignore = message.addButton("忽略此版本", QMessageBox.ButtonRole.ActionRole)
            message.addButton("稍后再说", QMessageBox.ButtonRole.RejectRole)
            message.exec()
            if message.clickedButton() == ignore:
                self.window.settings.setValue("updates/ignored", self.manifest["version"])
            elif message.clickedButton() == download:
                # result arrives before QThread exits; start next job on settlement.
                self.download_pending = True
                # A modal exec() can already have delivered the thread's finished signal.
                if self.jobs.available:
                    self.download_pending = False
                    QTimer.singleShot(0, self.download)
        else:
            self.ready = True
            if QMessageBox.question(self.window, "更新已准备好", "新版已完整校验。是否等待当前业务任务结束后重启并更新？") == QMessageBox.StandardButton.Yes:
                self.restart_pending = True
                self.window.setEnabled(False)
                self.window.statusBar().showMessage("已阻止新任务，等待当前任务正常结束后更新…")
                QTimer.singleShot(0, self._business_settled)

    def _settled(self, kind):
        if self.progress:
            self.progress.close()
            self.progress = None
        if self.download_pending:
            self.download_pending = False
            QTimer.singleShot(0, self.download)
        if self.restart_pending:
            self._business_settled()
        if self.window._closing:
            self.window.close()

    def download(self):
        if not self.jobs.available or not self.manifest:
            return
        m, envelope = self.manifest, self.envelope
        self.progress = QProgressDialog("正在下载并校验更新，现有任务可以继续使用。", "取消下载", 0, 100, self.window)
        self.progress.setAutoClose(False)
        self.progress.canceled.connect(self.jobs.cancel)
        self.progress.show()
        def operation(token, send):
            release = application_data_dir() / "updates" / m["version"]
            release.mkdir(parents=True, exist_ok=True)
            wrapper = json.loads(envelope)
            atomic_json(release / "manifest.json", wrapper)
            assemble(m, install_root() / "versions" / VERSION, release / "staged", release / "cache", token.check,
                     lambda done, total: send("progress", int(done * 100 / max(total, 1))))
            return m["version"]
        self.jobs.start("update-download", operation)

    def _event(self, kind, name, payload):
        if self.progress and name == "progress":
            self.progress.setValue(payload)

    def _business_settled(self, *_):
        if not self.restart_pending or self.window.tasks.busy or self.jobs.busy:
            return
        self.restart_pending = False
        self.window.setEnabled(False)
        helper = install_root() / "CodeTraceUpdater.exe"
        try:
            subprocess.Popen([str(helper), "--pid", str(os.getpid()), "--version", self.manifest["version"]], cwd=helper.parent)
        except OSError:
            self.window.setEnabled(True)
            QMessageBox.warning(self.window, "更新", "更新辅助程序不可用，请使用完整安装包修复。")
            return
        self.window.close()
