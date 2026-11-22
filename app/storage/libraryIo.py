"""
整库导出与导入（单文件 zip）。

导出内容为配置文件、素材与缩略图，全部平铺在压缩包内，不含备份、日志
与临时文件。导入按内容哈希去重，`id` 冲突时重新分配编码。
"""

from __future__ import annotations

import json
import logging
import shutil
import tempfile
import uuid
import zipfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import app.config as appConfig
from app.models.material import Material
from app.storage.fileVault import FileVault

logger = logging.getLogger(__name__)

STORED_SUFFIXES = (".jpg", ".jpeg", ".png", ".webp", ".gif", ".mp4", ".mov", ".mkv", ".mp3", ".wav", ".flac", ".m4a")
EXCLUDED_PREFIXES = ("library.backup-", "library.corrupt-", "app.log")


@dataclass
class LibraryIoResult:
    """
    整库导入导出的统计结果。

    :ivar exported: 导出的文件数量
    :ivar imported: 导入的素材数量
    :ivar skipped: 因重复而跳过的素材数量
    :ivar failed: 失败数量
    """

    exported: int = 0
    imported: int = 0
    skipped: int = 0
    failed: int = 0
    errors: list[str] = field(default_factory=list)

    def addError(self, message: str) -> None:
        """
        记录一条失败原因，最多保留 20 条。

        :param message: 原因描述
        """
        if len(self.errors) < 20:
            self.errors.append(message)


def buildDefaultZipName() -> str:
    """
    生成默认的导出文件名。

    :return: 形如「素材库-20261121-091500.zip」的文件名
    """
    return f"素材库-{datetime.now().strftime('%Y%m%d-%H%M%S')}.zip"


def exportLibrary(root: Path, targetZip: Path) -> int:
    """
    把整个素材库打包为单个 zip。

    :param root: 库根目录
    :param targetZip: 目标 zip 路径
    :return: 打包的文件数量（含配置文件）
    :raises OSError: 读写失败
    """
    libraryPath = root / appConfig.LIBRARY_FILENAME
    if not libraryPath.is_file():
        raise OSError("素材库配置文件不存在，无法导出")

    count = 0
    with zipfile.ZipFile(targetZip, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.write(libraryPath, appConfig.LIBRARY_FILENAME)
        count += 1
        for entry in sorted(root.iterdir()):
            if not entry.is_file():
                continue
            if entry.name == appConfig.LIBRARY_FILENAME:
                continue
            if any(entry.name.startswith(prefix) for prefix in EXCLUDED_PREFIXES):
                continue
            compression = zipfile.ZIP_STORED if entry.suffix.lower() in STORED_SUFFIXES else zipfile.ZIP_DEFLATED
            archive.write(entry, entry.name, compress_type=compression)
            count += 1
    return count


def importLibrary(zipPath: Path, repository) -> LibraryIoResult:
    """
    从 zip 导入素材库并与现有库合并。

    合并规则：`sha256` 相同即视为重复并跳过；`id` 与现有记录冲突但内容
    不同时，重新分配编码后导入。

    :param zipPath: zip 文件路径
    :param repository: 素材仓储，导入结果会并入其中
    :return: 导入统计
    """
    result = LibraryIoResult()
    vault = FileVault(repository.getLibraryRoot())
    existingHashes = repository.getExistingHashes()
    existingIds = {material.id for material in repository.getMaterials()}

    with tempfile.TemporaryDirectory(prefix="sucai-import-") as tempName:
        tempDir = Path(tempName)
        try:
            with zipfile.ZipFile(zipPath) as archive:
                archive.extractall(tempDir)
        except (OSError, zipfile.BadZipFile) as error:
            result.failed += 1
            result.addError(f"压缩包无法读取：{error}")
            return result

        libraryPath = tempDir / appConfig.LIBRARY_FILENAME
        if not libraryPath.is_file():
            result.failed += 1
            result.addError("压缩包内没有 library.json，可能不是本软件的整库导出")
            return result

        try:
            payload = json.loads(libraryPath.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            result.failed += 1
            result.addError(f"配置无法解析：{error}")
            return result

        records = payload.get("materials") or []
        materials: list[Material] = []
        for record in records:
            if not isinstance(record, dict):
                result.failed += 1
                continue
            try:
                material = Material.fromDict(record)
            except (ValueError, TypeError) as error:
                result.failed += 1
                result.addError(f"记录非法：{error}")
                continue

            if material.sha256 and material.sha256 in existingHashes:
                result.skipped += 1
                continue

            if material.id in existingIds:
                material.id = uuid.uuid4().hex

            if material.isFileKind():
                if not _importMaterialFiles(material, tempDir, vault):
                    result.failed += 1
                    result.addError(f"{material.name}：文件缺失")
                    continue

            existingIds.add(material.id)
            if material.sha256:
                existingHashes.add(material.sha256)
            materials.append(material)
            result.imported += 1

    if materials:
        repository.addMaterials(materials)
    return result


def _importMaterialFiles(material: Material, tempDir: Path, vault: FileVault) -> bool:
    """
    把一条文件型素材的文件与缩略图复制进库。

    :param material: 素材
    :param tempDir: 解压目录
    :param vault: 库内文件管理器
    :return: 成功返回 True
    """
    sourceFile = tempDir / (material.file or "")
    if not material.file or not sourceFile.is_file():
        return False

    newFileName = vault.buildFileName(material.id, material.ext or sourceFile.suffix)
    try:
        shutil.copyfile(sourceFile, vault.resolve(newFileName))
    except OSError as error:
        logger.warning("导入素材文件失败：%s（%s）", material.file, error)
        return False
    material.file = newFileName

    if material.thumb:
        sourceThumb = tempDir / material.thumb
        if sourceThumb.is_file():
            newThumbName = vault.buildThumbName(material.id)
            try:
                shutil.copyfile(sourceThumb, vault.resolve(newThumbName))
                material.thumb = newThumbName
            except OSError as error:
                logger.warning("导入缩略图失败：%s（%s）", material.thumb, error)
                material.thumb = None
        else:
            material.thumb = None
    return True
