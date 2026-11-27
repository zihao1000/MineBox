"""
后台感知哈希计算线程。

首次为整库补齐哈希时，3000 张缩略图按 13 ms/张计约 40 秒；
放在主线程会让界面完全冻结，因此与缺失检查同样交给工作线程，
计算完成后再一次性写回索引。
"""

from __future__ import annotations

import logging
from pathlib import Path

from PyQt5.QtCore import QThread, pyqtSignal

from app.media.perceptualHash import computeSignature

logger = logging.getLogger(__name__)

PROGRESS_STEP = 25


class HashWorker(QThread):
    """在子线程中为素材计算 8×8 RGB 签名。"""

    progressChanged = pyqtSignal(int, int)
    finishedWithHashes = pyqtSignal(dict)

    def __init__(
        self, libraryRoot: Path, entries: list[tuple[str, str]], parent=None
    ) -> None:
        """
        构造哈希计算线程。

        :param libraryRoot: 库根目录
        :param entries: (素材编码, 缩略图文件名) 列表
        :param parent: 父对象
        """
        super().__init__(parent)
        self._libraryRoot = Path(libraryRoot)
        self._entries = list(entries)

    def run(self) -> None:
        """逐个计算哈希，按批发出进度，结束时发出完整结果。"""
        results: dict[str, str] = {}
        total = len(self._entries)
        root = self._libraryRoot
        for index, (materialId, thumbName) in enumerate(self._entries, start=1):
            if self.isInterruptionRequested():
                return
            digest = computeSignature(root / thumbName)
            if digest:
                results[materialId] = digest
            if index % PROGRESS_STEP == 0 or index == total:
                self.progressChanged.emit(index, total)
        logger.info("感知哈希计算完成：%d / %d", len(results), total)
        self.finishedWithHashes.emit(results)
