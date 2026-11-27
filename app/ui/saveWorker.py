"""
后台保存线程：把库快照写盘的动作移出主线程。

为什么需要它：大库（3000+ 条、索引 2 MB+）在 Windows 上写盘时，
`fsync` 会被安全软件实时扫描拖到 4–5 秒，备份复制再占 0.8 秒。
这些耗时若发生在主线程，用户每次改评分、拖分类都会卡住界面。

设计：
- 主线程只做 `buildPayload`（`toDict()` 快照，约 5 ms）；
- 本线程负责序列化与写盘（备份、fsync、替换、轮转备份）；
- 连续请求只保留**最后一次**快照（合并写），避免排队堆积；
- `flushAndWait()` 供关闭窗口时确保落盘。
"""

from __future__ import annotations

import logging
from threading import Condition, Lock

from PyQt5.QtCore import QThread, pyqtSignal

logger = logging.getLogger(__name__)


class SaveWorker(QThread):
    """串行执行库文件写入的工作线程。"""

    saved = pyqtSignal(bool, str)

    def __init__(self, store, parent=None) -> None:
        """
        构造保存线程。

        :param store: `LibraryStore` 实例
        :param parent: 父对象
        """
        super().__init__(parent)
        self._store = store
        self._lock = Lock()
        # 用条件变量而不是定时轮询：没有保存请求时线程完全睡眠，
        # 不会每隔几十毫秒抢一次 GIL 拖慢主线程滚动。
        self._condition = Condition(self._lock)
        self._pending: dict | None = None
        self._hasPending = False
        self._stopping = False

    def request(self, payload: dict) -> None:
        """
        提交一份快照（主线程调用，覆盖尚未写入的旧快照）。

        :param payload: `LibraryStore.buildPayload` 的结果
        """
        with self._condition:
            self._pending = payload
            self._hasPending = True
            self._condition.notify()
        if not self.isRunning():
            self.start()

    def run(self) -> None:
        """循环消费待写快照，直到收到停止信号且队列为空。"""
        while True:
            with self._condition:
                if not self._hasPending and not self._stopping:
                    # 500ms 超时只是兜底，正常情况下由 request() 唤醒
                    self._condition.wait(0.5)
                payload = self._pending
                self._pending = None
                hasPending = self._hasPending
                self._hasPending = False
                stopping = self._stopping
            if hasPending and payload is not None:
                try:
                    self._store.writeSnapshot(payload)
                    self.saved.emit(True, "")
                except Exception as error:  # noqa: BLE001 - 写盘异常需反馈到界面
                    logger.error("素材库写入失败：%s", error)
                    self.saved.emit(False, str(error))
                continue
            if stopping:
                return

    def flushAndWait(self, timeoutMs: int = 8000) -> bool:
        """
        停止线程并等待剩余快照写完（关闭窗口时调用）。

        :param timeoutMs: 最长等待毫秒数
        :return: 全部写完返回 True
        """
        with self._condition:
            self._stopping = True
            busy = self._hasPending
            self._condition.notify()
        if self.isRunning():
            self.wait(timeoutMs)
            return not self.isRunning()
        return not busy
