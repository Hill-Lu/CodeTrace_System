"""单任务调度：取消由工作线程协作处理，GUI 只发送请求并接收带编号的事件。"""
from __future__ import annotations

import asyncio
import inspect
from threading import Event
from uuid import uuid4

from PySide6.QtCore import QObject, QThread, Qt, Signal, Slot


class TaskCancelled(Exception):
    pass


class CancellationToken:
    def __init__(self):
        self._event = Event()

    @property
    def cancelled(self):
        return self._event.is_set()

    def cancel(self):
        self._event.set()

    def check(self):
        if self.cancelled:
            raise TaskCancelled("任务已停止")

    async def run_async(self, awaitable):
        task = asyncio.ensure_future(awaitable)

        async def watch():
            while not task.done():
                if self.cancelled:
                    task.cancel()
                    return
                await asyncio.sleep(0.03)

        watcher = asyncio.create_task(watch())
        try:
            result = await task
            self.check()
            return result
        except asyncio.CancelledError as exc:
            raise TaskCancelled("任务已停止") from exc
        finally:
            watcher.cancel()
            await asyncio.gather(watcher, return_exceptions=True)


class TaskWorker(QObject):
    event = Signal(str, str, object)
    outcome = Signal(str, str, object)
    done = Signal()

    def __init__(self, task_id, token, operation):
        super().__init__()
        self.task_id, self.token, self.operation = task_id, token, operation

    def send(self, name, payload):
        self.token.check()
        self.event.emit(self.task_id, name, payload)

    @Slot()
    def run(self):
        try:
            self.token.check()
            result = self.operation(self.token, self.send)
            if inspect.isawaitable(result):
                result = asyncio.run(self.token.run_async(result))
            self.token.check()
            self.outcome.emit(self.task_id, "success", result)
        except TaskCancelled:
            self.outcome.emit(self.task_id, "cancelled", "任务已停止")
        except Exception as exc:
            self.outcome.emit(self.task_id, "failed", str(exc))
        finally:
            self.done.emit()


class TaskController(QObject):
    state_changed = Signal()
    event = Signal(str, str, object)  # kind, event name, payload
    result = Signal(str, str, object)  # kind, terminal status, payload
    settled = Signal(str)  # 在线程彻底退出之后发出
    shutdown_ready = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.state = "idle"
        self.kind = None
        self.task_id = None
        self.token = None
        self.thread = None
        self.worker = None
        self._terminal = False

    @property
    def busy(self):
        return self.thread is not None

    @property
    def available(self):
        return self.state == "idle" and not self.busy

    def start(self, kind, operation):
        if not self.available:
            return False
        self.kind, self.task_id = kind, str(uuid4())
        self.token = CancellationToken()
        self._terminal = False
        self.thread = QThread(self)
        self.worker = TaskWorker(self.task_id, self.token, operation)
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        self.worker.event.connect(self._event)
        self.worker.outcome.connect(self._outcome)
        self.worker.done.connect(self.worker.deleteLater)
        # quit 是线程安全的，不依赖 GUI 先处理退出请求。
        self.worker.done.connect(self.thread.quit, Qt.ConnectionType.DirectConnection)
        self.thread.finished.connect(self._finished)
        self.thread.finished.connect(self.thread.deleteLater)
        self.state = "running"
        self.state_changed.emit()
        self.thread.start()
        return True

    def cancel(self):
        if self.busy and not self._terminal:
            self.token.cancel()
            if self.state != "exiting":
                self.state = "stopping"
            self.state_changed.emit()

    def shutdown(self):
        self.state = "exiting"
        self.cancel()
        self.state_changed.emit()
        if not self.busy:
            self.shutdown_ready.emit()

    @Slot(str, str, object)
    def _event(self, task_id, name, payload):
        if task_id == self.task_id and not self._terminal and not self.token.cancelled:
            self.event.emit(self.kind, name, payload)

    @Slot(str, str, object)
    def _outcome(self, task_id, status, payload):
        if task_id != self.task_id or self._terminal:
            return
        if self.token.cancelled:
            status, payload = "cancelled", "任务已停止"
        self._terminal = True
        self.result.emit(self.kind, status, payload)

    @Slot()
    def _finished(self):
        if self.sender() is not self.thread:
            return
        kind = self.kind
        self.thread, self.worker = None, None
        self.kind, self.task_id, self.token = None, None, None
        if self.state != "exiting":
            self.state = "idle"
        self.state_changed.emit()
        self.settled.emit(kind)
        if self.state == "exiting":
            self.shutdown_ready.emit()
