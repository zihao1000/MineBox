"""
导入工作线程与进度上报。

导入涉及哈希计算、文件复制与缩略图生成，全部在工作线程内完成；
线程只返回新素材与统计结果，由主线程合并入仓储并落盘。
"""

from __future__ import annotations

import logging
from pathlib import Path

from PyQt5.QtCore import QThread, pyqtSignal

from app.core.importer import ImportResult, importFiles, importFolderFiles
from app.storage.fileVault import FileVault

logger = logging.getLogger(__name__)


class ImportWorker(QThread):
    """批量导入工作线程。"""

    progressChanged = pyqtSignal(int, int, str)
    importCompleted = pyqtSignal(object, object)

    def __init__(
        self,
        files: list[Path],
        categoryPath: list[str],
        existingHashes: set[str],
        vault: FileVault,
        maxFileSize: int,
        categories: dict[Path, list[str]] | None = None,
        parent=None,
    ) -> None:
        """
        构造导入线程。

        :param files: 待导入文件
        :param categoryPath: 归属分类路径
        :param existingHashes: 库内已有哈希
        :param vault: 库内文件管理器
        :param maxFileSize: 单文件体积上限
        :param categories: 每个文件的归属分类；为 None 表示按统一分类导入
        :param parent: 父对象
        """
        super().__init__(parent)
        self._files = list(files)
        self._categoryPath = list(categoryPath)
        self._existingHashes = set(existingHashes)
        self._vault = vault
        self._maxFileSize = maxFileSize
        self._categories = dict(categories) if categories else None
        self._cancelled = False

    def cancel(self) -> None:
        """请求取消，当前文件处理完后停止。"""
        self._cancelled = True

    def run(self) -> None:
        """线程主体：执行导入并发出完成信号。"""
        try:
            if self._categories is not None:
                materials, result = importFolderFiles(
                    files=self._files,
                    categories=self._categories,
                    defaultCategoryPath=self._categoryPath,
                    existingHashes=self._existingHashes,
                    vault=self._vault,
                    maxFileSize=self._maxFileSize,
                    onProgress=self._onProgress,
                    shouldCancel=self._isCancelled,
                )
            else:
                materials, result = importFiles(
                    files=self._files,
                    categoryPath=self._categoryPath,
                    existingHashes=self._existingHashes,
                    vault=self._vault,
                    maxFileSize=self._maxFileSize,
                    onProgress=self._onProgress,
                    shouldCancel=self._isCancelled,
                )
        except (OSError, ValueError, RuntimeError) as error:
            logger.exception("导入线程异常终止")
            result = ImportResult(total=len(self._files), failed=len(self._files))
            result.addError(str(error))
            materials = []
        self.importCompleted.emit(materials, result)

    def _onProgress(self, current: int, total: int, fileName: str) -> None:
        """
        转发进度。

        :param current: 已完成数量
        :param total: 总数
        :param fileName: 当前文件名
        """
        self.progressChanged.emit(current, total, fileName)

    def _isCancelled(self) -> bool:
        """
        返回取消标记。

        :return: 已请求取消返回 True
        """
        return self._cancelled
