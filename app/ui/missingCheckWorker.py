"""
后台磁盘检查线程：扫描库内文件是否存在，避免主线程被数千次 stat 卡死。
"""

from __future__ import annotations

import logging
from pathlib import Path

from PyQt5.QtCore import QThread, pyqtSignal

logger = logging.getLogger(__name__)


class MissingCheckWorker(QThread):
    """在子线程中逐个检查库内文件是否存在。"""

    finishedWithResult = pyqtSignal(set)

    def __init__(self, libraryRoot: Path, entries: list[tuple[str, str]], parent=None) -> None:
        """
        构造检查线程。

        :param libraryRoot: 库根目录
        :param entries: (素材编码, 文件名) 列表
        :param parent: 父对象
        """
        super().__init__(parent)
        self._libraryRoot = Path(libraryRoot)
        self._entries = list(entries)

    def run(self) -> None:
        """执行检查并发出缺失编码集合。"""
        missing: set[str] = set()
        root = self._libraryRoot
        for materialId, fileName in self._entries:
            if self.isInterruptionRequested():
                return
            try:
                if not (root / fileName).exists():
                    missing.add(materialId)
            except OSError as error:
                logger.warning("检查文件失败：%s（%s）", fileName, error)
                missing.add(materialId)
        self.finishedWithResult.emit(missing)
