"""
素材库配置文件（library.json）的读写。

负责原子写入、写前备份、备份轮转，以及损坏文件的隔离。
不涉及媒体文件本身的操作，也不做任何业务校验。
"""

from __future__ import annotations

import json
import logging
import os
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import app.config as appConfig
from app.models.material import Material
from app.models.folderNode import normalizePath

logger = logging.getLogger(__name__)


class LibraryError(Exception):
    """素材库相关错误的基类。"""


class LibrarySourceError(LibraryError):
    """库目录不可访问，例如所在磁盘未连接。"""


class LibraryFormatError(LibraryError):
    """库文件存在但内容无法解析，或版本高于本程序支持的版本。"""


@dataclass
class LibraryData:
    """
    一份素材库的完整内容。

    :ivar libraryId: 库的唯一标识，用于区分不同库
    :ivar folders: 用户显式创建过的分类路径集合
    :ivar materials: 全部素材
    """

    libraryId: str
    folders: list[list[str]] = field(default_factory=list)
    materials: list[Material] = field(default_factory=list)


class LibraryStore:
    """
    素材库配置文件的读写器。

    库是**单一扁平文件夹**：素材文件、缩略图、配置文件、日志全部平铺在
    库根目录下，不创建任何子目录。
    """

    def __init__(self, root: Path, backupCount: int | None = None) -> None:
        """
        绑定到指定库根目录。

        :param root: 库根目录，可能尚不存在
        :param backupCount: 保留的备份份数，None 表示用默认值
        """
        self._root = Path(root)
        self._backupCount = (
            appConfig.MAX_BACKUP_COUNT if backupCount is None else max(1, int(backupCount))
        )

    def setBackupCount(self, backupCount: int) -> None:
        """
        调整保留的备份份数，下一次写盘起生效。

        :param backupCount: 份数
        """
        self._backupCount = max(1, int(backupCount))

    def getRoot(self) -> Path:
        """
        返回库根目录。

        :return: 库根目录路径
        """
        return self._root

    def getLibraryPath(self) -> Path:
        """
        返回配置文件路径。

        :return: library.json 的完整路径
        """
        return self._root / appConfig.LIBRARY_FILENAME

    def exists(self) -> bool:
        """
        判断该目录下是否已有素材库配置文件。

        :return: 存在返回 True
        """
        return self.getLibraryPath().is_file()

    def ensureRoot(self) -> None:
        """
        确保库根目录存在且可写。

        :raises LibrarySourceError: 目录无法创建或不可写
        """
        try:
            self._root.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            raise LibrarySourceError(f"库目录无法创建：{self._root}（{error}）") from error
        if not os.access(self._root, os.W_OK):
            raise LibrarySourceError(f"库目录不可写：{self._root}")
        staleTemp = self.getLibraryPath().with_suffix(".json.tmp")
        if staleTemp.exists():
            logger.info("清理上次残留的临时文件：%s", staleTemp.name)
            staleTemp.unlink(missing_ok=True)

    def load(self) -> LibraryData:
        """
        读取素材库。

        文件不存在时返回空库；内容损坏时把原文件隔离保留并抛出异常，
        绝不覆盖原文件。

        :return: 素材库内容
        :raises LibrarySourceError: 库目录不可访问
        :raises LibraryFormatError: 内容损坏或版本过高
        """
        if not self._root.exists():
            raise LibrarySourceError(f"库目录不存在：{self._root}")

        path = self.getLibraryPath()
        if not path.is_file():
            return LibraryData(libraryId=uuid.uuid4().hex)

        try:
            raw = path.read_text(encoding="utf-8")
        except OSError as error:
            raise LibrarySourceError(f"库文件无法读取：{path}（{error}）") from error

        try:
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise ValueError("根节点不是对象")
        except ValueError as error:
            quarantine = self._quarantineCorrupt()
            raise LibraryFormatError(
                f"库文件内容损坏，已保留为 {quarantine.name}，将以空库启动"
            ) from error

        schemaVersion = int(data.get("schemaVersion") or 0)
        if schemaVersion > appConfig.SCHEMA_VERSION:
            raise LibraryFormatError(
                f"库文件版本为 {schemaVersion}，高于本程序支持的 {appConfig.SCHEMA_VERSION}"
            )

        materials: list[Material] = []
        failedCount = 0
        for record in data.get("materials") or []:
            if not isinstance(record, dict):
                failedCount += 1
                continue
            try:
                materials.append(Material.fromDict(record))
            except (ValueError, TypeError) as error:
                failedCount += 1
                logger.warning("跳过一条无法解析的素材记录：%s", error)

        folders: list[list[str]] = []
        for record in data.get("folders") or []:
            if isinstance(record, list):
                folders.append(normalizePath(record))

        if failedCount:
            logger.warning("本次加载跳过 %d 条非法记录", failedCount)

        return LibraryData(
            libraryId=str(data.get("libraryId") or uuid.uuid4().hex),
            folders=folders,
            materials=materials,
        )

    def save(self, data: LibraryData) -> None:
        """
        写回素材库。

        写入顺序为：备份现有文件 → 写临时文件并落盘 → 替换正式文件 → 轮转备份。

        :param data: 要写入的素材库内容
        :raises LibrarySourceError: 目录不可写
        :raises OSError: 替换正式文件连续失败
        """
        self.writeSnapshot(self.buildPayload(data))

    def buildPayload(self, data: LibraryData) -> dict:
        """
        把库数据转成可直接序列化的纯字典快照。

        在**主线程**完成：`toDict()` 依赖素材对象，之后写盘可交给后台线程，
        不再改动任何内存对象。

        :param data: 库数据
        :return: 可交给 `writeSnapshot` 的字典
        """
        return {
            "schemaVersion": appConfig.SCHEMA_VERSION,
            "libraryId": data.libraryId,
            "folders": [list(path) for path in data.folders],
            "materials": [material.toDict() for material in data.materials],
        }

    def writeSnapshot(self, payload: dict) -> None:
        """
        把字典快照写入库文件（可在后台线程执行）。

        写入顺序为：备份现有文件 → 写临时文件并落盘 → 替换正式文件 → 轮转备份。

        大库下 `fsync` 会被杀软扫描拖到数秒，因此调用方通常把它放到工作线程，
        避免阻塞界面。

        :param payload: `buildPayload` 生成的快照
        :raises LibrarySourceError: 目录不可写
        :raises OSError: 替换正式文件连续失败
        """
        self.ensureRoot()
        self._backupBeforeWrite()

        text = json.dumps(payload, ensure_ascii=False, indent=2)

        path = self.getLibraryPath()
        tempPath = path.with_suffix(".json.tmp")
        with open(tempPath, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())

        self._replaceWithRetry(tempPath, path)
        self._rotateBackups()

    def _replaceWithRetry(self, source: Path, target: Path, attempts: int = 3) -> None:
        """
        执行文件替换，失败时重试。

        Windows 上杀毒软件或搜索索引器可能短暂持有句柄，导致替换抛
        `PermissionError`；此处按 100ms 间隔重试三次。

        :param source: 临时文件
        :param target: 正式文件
        :param attempts: 最大尝试次数
        :raises OSError: 全部尝试均失败
        """
        lastError: OSError | None = None
        for index in range(attempts):
            try:
                os.replace(source, target)
                return
            except OSError as error:
                lastError = error
                logger.warning("库文件替换失败（第 %d 次）：%s", index + 1, error)
                time.sleep(0.1)
        if source.exists():
            source.unlink(missing_ok=True)
        raise lastError if lastError else OSError("库文件替换失败")

    def _backupBeforeWrite(self) -> None:
        """
        在覆盖前把现有库文件复制一份为备份。

        库文件不存在时（首次写入）不做任何事。
        """
        path = self.getLibraryPath()
        if not path.is_file():
            return
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        target = self._root / f"{path.stem}.backup-{stamp}.json"
        try:
            target.write_bytes(path.read_bytes())
        except OSError as error:
            logger.warning("写前备份失败，继续写入：%s", error)

    def _rotateBackups(self) -> None:
        """把备份文件数量控制在配置上限内，超出时删除最旧的。"""
        backups = sorted(self._root.glob("library.backup-*.json"))
        for stale in backups[: max(0, len(backups) - self._backupCount)]:
            stale.unlink(missing_ok=True)

    def _quarantineCorrupt(self) -> Path:
        """
        把损坏的库文件改名保留，并轮转历史损坏副本。

        :return: 隔离后的文件路径
        """
        path = self.getLibraryPath()
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        target = self._root / f"{path.stem}.corrupt-{stamp}.json"
        try:
            path.replace(target)
        except OSError as error:
            logger.error("损坏文件无法隔离，将直接以空库启动：%s", error)
            return path

        corrupts = sorted(self._root.glob("library.corrupt-*.json"))
        for stale in corrupts[: max(0, len(corrupts) - appConfig.MAX_CORRUPT_COUNT)]:
            stale.unlink(missing_ok=True)
        return target
