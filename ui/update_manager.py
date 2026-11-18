"""Independent update jobs; business tasks are never cancelled for an update.

检查更新在后台线程执行，界面必须在点击后立即得到反馈，因此这里通过
``check_started`` / ``check_finished`` 信号把状态交给状态栏展示；
下载与重启沿用原有的进度对话框和升级辅助程序。
"""
import json
import os
import subprocess
import time

from PySide6.QtCore import QObject, QTimer, Signal, Qt
from PySide6.QtWidgets import QMessageBox, QProgressDialog

from app.updates.release import VERSION, UPDATE_ORIGIN, UPDATE_PUBLIC_KEY, SCHEMA_VERSION
from app.updates.installation import install_root
from app.storage.storage_paths import application_data_dir
from app.runtime.task_control import TaskController
from app.updates.update_core import MAX_MANIFEST, UpdateError, assemble, atomic_json, download_size, network_open, verify_manifest, version_tuple


class UpdateManager(QObject):
    # 状态栏反馈：检查开始 / 结果（latest、available、ignored、failed）。
    check_started = Signal()
    check_finished = Signal(str, str)
    busy_changed = Signal(bool)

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
        self.payload = None
        self.progress = None
        self.ready = False
        self.restart_pending = False
        self.download_pending = False
        self.window.tasks.settled.connect(self._business_settled)

    # ------------------------------------------------------------------ 检查
    def check(self, manual=True):
        """启动一次更新检查；返回是否真正开始了后台任务。"""
        if not self.jobs.available:
            if manual:
                self.window.statusBar().showMessage("更新任务正在进行，请稍候…")
            return False
        if not UPDATE_PUBLIC_KEY or not install_root():
            if manual:
                QMessageBox.information(self.window, "检查更新", "当前为开发版本，或尚未配置正式发布公钥。请安装正式发行包后检查更新。")
            return False
        self.manual = manual
        # 每次进入应用都检查；时间戳只用于诊断，不再作为 24 小时限流条件。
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
        if not self.jobs.start("update-check", operation):
            return False
        self.busy_changed.emit(True)
        self.check_started.emit()
        return True

    def _result(self, kind, status, payload):
        if self.window._closing:
            return
        if kind == "update-check":
            self._check_result(status, payload)
        else:
            self._download_result(status, payload)

    def _check_result(self, status, payload):
        if status != "success":
            if status == "cancelled":
                return
            message = str(payload)
            self.check_finished.emit("failed", message)
            if self.manual:
                QMessageBox.information(self.window, "检查更新", "检查更新失败：" + message + "\n现有程序不受影响，可稍后重试。")
            return
        self.payload = payload
        self.manifest, self.envelope = payload["manifest"], payload["envelope"]
        version = self.manifest["version"]
        if version_tuple(version) <= version_tuple(VERSION):
            self.check_finished.emit("latest", VERSION)
            if self.manual:
                QMessageBox.information(self.window, "检查更新", "当前已是最新版本 " + VERSION)
            return
        if not self.manual and self.window.settings.value("updates/ignored") == version:
            self.check_finished.emit("ignored", version)
            return
        self.check_finished.emit("available", version)
        if self.manual:
            self._offer()

    def _offer(self):
        """展示更新说明；状态栏的“发现新版本”入口复用同一段逻辑。"""
        manifest, payload = self.manifest, self.payload
        if not manifest or not payload:
            return
        message = QMessageBox(self.window)
        message.setWindowTitle("CodeTrace 有可用更新")
        message.setText(f"{VERSION} → {manifest['version']}\n需要下载 {payload['download_size'] / 1024**2:.1f} MB\n\n{manifest['notes']}")
        message.setTextFormat(Qt.TextFormat.PlainText)
        if manifest["database_policy"] == "reset_confirmed":
            message.setInformativeText("此版本需要清除项目、聊天和向量数据，仅保留模型配置；启动新版时还需确认。")
        download = message.addButton("下载更新", QMessageBox.ButtonRole.AcceptRole)
        ignore = message.addButton("忽略此版本", QMessageBox.ButtonRole.ActionRole)
        message.addButton("稍后再说", QMessageBox.ButtonRole.RejectRole)
        message.exec()
        if message.clickedButton() == ignore:
            self.window.settings.setValue("updates/ignored", manifest["version"])
            self.check_finished.emit("ignored", manifest["version"])
        elif message.clickedButton() == download:
            # result arrives before QThread exits; start next job on settlement.
            self.download_pending = True
            # A modal exec() can already have delivered the thread's finished signal.
            if self.jobs.available:
                self.download_pending = False
                QTimer.singleShot(0, self.download)

    def open_offer(self):
        """状态栏“发现新版本”的点击入口；检查或下载进行中时忽略。"""
        if self.jobs.busy or not self.manifest or not self.payload:
            if self.jobs.busy:
                self.window.statusBar().showMessage("更新任务正在进行，请稍候…")
            return False
        if version_tuple(self.manifest["version"]) <= version_tuple(VERSION):
            return False
        self._offer()
        return True

    def _download_result(self, status, payload):
        if status != "success":
            QMessageBox.information(self.window, "更新", "已取消下载，已校验文件可复用。" if status == "cancelled" else "更新下载未完成，现有程序不受影响。\n" + str(payload))
            return
        self.ready = True
        self.check_finished.emit("ready", self.manifest["version"])
        if QMessageBox.question(self.window, "更新已准备好", "新版已完整校验。是否等待当前业务任务结束后重启并更新？") == QMessageBox.StandardButton.Yes:
            self.restart_pending = True
            self.window.setEnabled(False)
            self.window.statusBar().showMessage("已阻止新任务，等待当前任务正常结束后更新…")
            QTimer.singleShot(0, self._business_settled)

    def _settled(self, kind):
        if self.progress:
            self.progress.close()
            self.progress = None
        if not self.download_pending and not self.jobs.busy:
            self.busy_changed.emit(False)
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
        self.window.statusBar().showMessage("正在交给更新程序，随后会自动校验并启动新版本…")
        try:
            subprocess.Popen([str(helper), "--pid", str(os.getpid()), "--version", self.manifest["version"]], cwd=helper.parent)
        except OSError:
            self.window.setEnabled(True)
            QMessageBox.warning(self.window, "更新", "更新辅助程序不可用，请使用完整安装包修复。")
            return
        self.window.close()
