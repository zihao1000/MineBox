"""
批量导入编排：类型判定、哈希去重、入库与缩略图。

本模块在工作线程中执行，只做文件 IO 与对象构造，不回写界面；
导入完成的素材集合由调用方合并入仓储并落盘。
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import app.config as appConfig
from app.media.probe import computeSha256, computeTextSha256, probeImageSize, probeVideoInfo
from app.media.thumbnail import buildThumbnail
from app.models.material import Material, createMaterialId
from app.storage.fileVault import FileVault, FileVaultError

logger = logging.getLogger(__name__)

ProgressCallback = Callable[[int, int, str], None]
CancelCallback = Callable[[], bool]


@dataclass
class ImportPlan:
    """
    导入前的扫描结果。

    :ivar known: 按扩展名即可判定类型的文件
    :ivar unknown: 扩展名未收录、但可解码为文本的文件，需用户确认是否按代码导入
    :ivar oversized: 超过单文件上限的文件
    :ivar unreadable: 无法访问的文件
    """

    known: list[Path] = field(default_factory=list)
    unknown: list[Path] = field(default_factory=list)
    oversized: list[Path] = field(default_factory=list)
    unreadable: list[Path] = field(default_factory=list)


@dataclass
class ImportResult:
    """
    导入结果统计。

    :ivar errors: 失败原因的简短描述，最多保留 20 条
    """

    total: int = 0
    imported: int = 0
    duplicated: int = 0
    skipped: int = 0
    failed: int = 0
    errors: list[str] = field(default_factory=list)

    def addError(self, message: str) -> None:
        """
        记录一条失败原因。

        :param message: 原因描述
        """
        if len(self.errors) < 20:
            self.errors.append(message)

    def getSummaryText(self) -> str:
        """
        生成给用户看的结果摘要。

        :return: 单行摘要文本
        """
        parts = [f"导入 {self.imported} 个"]
        if self.duplicated:
            parts.append(f"重复跳过 {self.duplicated} 个")
        if self.skipped:
            parts.append(f"不支持跳过 {self.skipped} 个")
        if self.failed:
            parts.append(f"失败 {self.failed} 个")
        return "，".join(parts)


def scanFiles(paths: list[Path], maxFileSize: int) -> ImportPlan:
    """
    扫描待导入文件，按类型与体积分类。

    仅检查元信息与可解码性，不读取整个文件，因此可安全地在界面线程调用。

    :param paths: 用户选择或拖入的文件列表
    :param maxFileSize: 单文件体积上限，单位字节
    :return: 分类后的导入计划
    """
    plan = ImportPlan()
    for path in paths:
        try:
            if not path.is_file():
                continue
            size = path.stat().st_size
        except OSError as error:
            logger.warning("文件无法访问：%s（%s）", path, error)
            plan.unreadable.append(path)
            continue

        if size > maxFileSize:
            plan.oversized.append(path)
            continue

        kind = appConfig.getKindByExtension(path.suffix)
        if kind is not None:
            plan.known.append(path)
        elif isDecodableText(path):
            plan.unknown.append(path)
        else:
            plan.unreadable.append(path)
    return plan


def isDecodableText(path: Path) -> bool:
    """
    判断文件能否按 UTF-8 或 GBK 解码为文本。

    只读取前 64KB 用于判定，避免大文件被整体载入。

    :param path: 文件路径
    :return: 可解码返回 True
    """
    try:
        with open(path, "rb") as handle:
            sample = handle.read(64 * 1024)
    except OSError:
        return False
    if b"\x00" in sample:
        return False
    for encoding in ("utf-8", "gbk"):
        try:
            sample.decode(encoding)
            return True
        except UnicodeDecodeError:
            continue
    return False


def importFiles(
    files: list[Path],
    categoryPath: list[str],
    existingHashes: set[str],
    vault: FileVault,
    maxFileSize: int,
    onProgress: ProgressCallback | None = None,
    shouldCancel: CancelCallback | None = None,
) -> tuple[list[Material], ImportResult]:
    """
    逐个导入文件。

    流程为：计算哈希 → 去重 → 复制入库（仅文件型）→ 读取元信息 →
    生成缩略图（仅图片与视频）→ 构造素材对象。

    :param files: 待导入文件
    :param categoryPath: 导入后归属的分类路径
    :param existingHashes: 库内已有内容的哈希，用于去重
    :param vault: 库内文件管理器
    :param maxFileSize: 单文件体积上限
    :param onProgress: 进度回调，参数为 (已完成, 总数, 当前文件名)
    :param shouldCancel: 取消判定回调，返回 True 时停止后续文件
    :return: (新增素材列表, 统计结果)
    """
    result = ImportResult(total=len(files))
    materials: list[Material] = []
    hashes = set(existingHashes)

    for index, path in enumerate(files, start=1):
        if shouldCancel is not None and shouldCancel():
            logger.info("导入被用户取消，已处理 %d/%d", index - 1, len(files))
            break
        if onProgress is not None:
            onProgress(index, len(files), path.name)

        try:
            material = _importOne(path, categoryPath, hashes, vault, maxFileSize)
        except (OSError, ValueError, FileVaultError) as error:
            result.failed += 1
            result.addError(f"{path.name}：{error}")
            logger.warning("导入失败：%s（%s）", path, error)
            continue

        if material is None:
            result.duplicated += 1
            continue

        hashes.add(material.sha256 or "")
        materials.append(material)
        result.imported += 1

    return materials, result


def _importOne(
    path: Path,
    categoryPath: list[str],
    hashes: set[str],
    vault: FileVault,
    maxFileSize: int,
) -> Material | None:
    """
    导入单个文件。

    :param path: 源文件
    :param categoryPath: 目标分类路径
    :param hashes: 已知哈希集合，命中即视为重复
    :param vault: 库内文件管理器
    :param maxFileSize: 单文件体积上限
    :return: 新素材；内容重复时返回 None
    :raises OSError: 文件读写失败
    :raises ValueError: 内容不合法
    :raises FileVaultError: 复制入库失败
    """
    size = path.stat().st_size
    if size > maxFileSize:
        raise ValueError(f"超过单文件上限 {maxFileSize // (1024 * 1024)} MB")

    extension = path.suffix.lower()
    kind = appConfig.getKindByExtension(extension)
    if kind == appConfig.KIND_CODE or kind is None:
        return _importCode(path, categoryPath, hashes)

    digest = computeSha256(path)
    if digest in hashes:
        return None

    materialId = createMaterialId()
    fileName = vault.buildFileName(materialId, extension)
    vault.copyInto(path, fileName)

    width = height = durationMs = None
    thumbName: str | None = None
    if kind == appConfig.KIND_IMAGE:
        width, height = probeImageSize(path)
    elif kind == appConfig.KIND_VIDEO:
        width, height, durationMs = probeVideoInfo(path)

    if kind in (appConfig.KIND_IMAGE, appConfig.KIND_VIDEO):
        thumbName = vault.buildThumbName(materialId)
        if buildThumbnail(path, vault.resolve(thumbName)) is None:
            thumbName = None

    return Material.createFileMaterial(
        materialId=materialId,
        kind=kind,
        name=_buildDisplayName(path, withExtension=True),
        fileName=fileName,
        extension=extension,
        sizeBytes=size,
        sha256=digest,
        categoryPath=categoryPath,
        width=width,
        height=height,
        durationMs=durationMs,
        thumb=thumbName,
    )


def _importCode(path: Path, categoryPath: list[str], hashes: set[str]) -> Material | None:
    """
    把文本文件作为代码素材导入，正文内联，不复制库内文件。

    :param path: 源文件
    :param categoryPath: 目标分类路径
    :param hashes: 已知哈希集合
    :return: 新素材；内容重复时返回 None
    :raises OSError: 文件读取失败
    :raises ValueError: 正文为空或超长
    """
    content = _readText(path)
    if not content.strip():
        raise ValueError("内容为空")
    if len(content) > appConfig.MAX_CODE_LENGTH:
        raise ValueError("正文超过长度上限")

    digest = computeTextSha256(content)
    if digest in hashes:
        return None

    return Material.createCodeMaterial(
        materialId=createMaterialId(),
        name=_buildDisplayName(path, withExtension=False),
        content=content,
        language=appConfig.getLanguageByExtension(path.suffix),
        categoryPath=categoryPath,
        sha256=digest,
    )


def _readText(path: Path) -> str:
    """
    按 UTF-8、GBK 的顺序读取文本。

    :param path: 文件路径
    :return: 文本内容
    :raises ValueError: 两种编码均无法解码
    """
    raw = path.read_bytes()
    for encoding in ("utf-8", "gbk"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ValueError("无法按 UTF-8 或 GBK 解码")


def _buildDisplayName(path: Path, withExtension: bool) -> str:
    """
    由文件名生成素材名称。

    :param path: 源文件
    :param withExtension: 是否保留扩展名
    :return: 截断到长度上限的名称
    """
    name = path.name if withExtension else path.stem
    return name[: appConfig.MAX_NAME_LENGTH]


@dataclass
class FolderScanResult:
    """
    目录导入的扫描结果。

    :ivar plan: 文件层面的分类结果
    :ivar categories: 每个文件对应的目标分类路径
    :ivar folderPaths: 子树中没有可导入文件的目录，需登记为空文件夹
    """

    plan: ImportPlan = field(default_factory=ImportPlan)
    categories: dict[Path, list[str]] = field(default_factory=dict)
    folderPaths: list[list[str]] = field(default_factory=list)


SYSTEM_FILE_NAMES = {"desktop.ini", "thumbs.db", ".ds_store"}


def scanFolder(root: Path, baseCategoryPath: list[str], maxFileSize: int) -> FolderScanResult:
    """
    递归扫描目录，把磁盘层级映射为分类路径。

    跳过隐藏项、系统文件、符号链接与目录联接，避免循环与垃圾数据；
    子树中没有可导入文件的目录会被记录为空文件夹。

    :param root: 待导入的目录
    :param baseCategoryPath: 作为前缀的分类路径
    :param maxFileSize: 单文件体积上限
    :return: 扫描结果
    """
    result = FolderScanResult()
    baseParts = list(baseCategoryPath)
    dirHasFiles: dict[Path, bool] = {}
    filePaths: list[Path] = []
    fileCategories: dict[Path, list[str]] = {}

    for currentDir, subDirs, fileNames in os.walk(root, followlinks=False):
        currentPath = Path(currentDir)
        subDirs[:] = [name for name in subDirs if not _isSkippableEntry(currentPath / name, isDir=True)]
        dirHasFiles.setdefault(currentPath, False)

        relativeParts = _relativeParts(root, currentPath)
        category = baseParts + relativeParts

        for fileName in fileNames:
            filePath = currentPath / fileName
            if _isSkippableEntry(filePath, isDir=False):
                continue
            filePaths.append(filePath)
            fileCategories[filePath] = category
            dirHasFiles[currentPath] = True

    for directory, hasFiles in dirHasFiles.items():
        if hasFiles:
            continue
        if any(
            other != directory and directory in other.parents and flag
            for other, flag in dirHasFiles.items()
        ):
            continue
        relativeParts = _relativeParts(root, directory)
        if relativeParts:
            result.folderPaths.append(baseParts + relativeParts)

    result.plan = scanFiles(filePaths, maxFileSize)
    result.categories = fileCategories
    return result


def importFolderFiles(
    files: list[Path],
    categories: dict[Path, list[str]],
    defaultCategoryPath: list[str],
    existingHashes: set[str],
    vault: FileVault,
    maxFileSize: int,
    onProgress: ProgressCallback | None = None,
    shouldCancel: CancelCallback | None = None,
) -> tuple[list[Material], ImportResult]:
    """
    导入目录中的文件，逐个指定归属分类。

    :param files: 待导入文件
    :param categories: 文件到分类路径的映射
    :param defaultCategoryPath: 映射缺失时的兜底分类
    :param existingHashes: 库内已有哈希
    :param vault: 库内文件管理器
    :param maxFileSize: 单文件体积上限
    :param onProgress: 进度回调
    :param shouldCancel: 取消判定回调
    :return: (新增素材列表, 统计结果)
    """
    result = ImportResult(total=len(files))
    materials: list[Material] = []
    hashes = set(existingHashes)

    for index, path in enumerate(files, start=1):
        if shouldCancel is not None and shouldCancel():
            logger.info("目录导入被取消，已处理 %d/%d", index - 1, len(files))
            break
        if onProgress is not None:
            onProgress(index, len(files), path.name)

        categoryPath = categories.get(path, defaultCategoryPath)
        try:
            material = _importOne(path, categoryPath, hashes, vault, maxFileSize)
        except (OSError, ValueError, FileVaultError) as error:
            result.failed += 1
            result.addError(f"{path.name}：{error}")
            logger.warning("导入失败：%s（%s）", path, error)
            continue

        if material is None:
            result.duplicated += 1
            continue

        hashes.add(material.sha256 or "")
        materials.append(material)
        result.imported += 1

    return materials, result


def _relativeParts(root: Path, current: Path) -> list[str]:
    """
    计算当前目录相对根的路径分段。

    :param root: 根目录
    :param current: 当前目录
    :return: 分段列表，根目录返回空列表
    """
    try:
        relative = current.relative_to(root)
    except ValueError:
        return []
    return [part for part in relative.parts if part not in ("", ".")]


def _isSkippableEntry(path: Path, isDir: bool) -> bool:
    """
    判断条目是否应被跳过。

    跳过隐藏项、系统文件、符号链接与目录联接。

    :param path: 条目路径
    :param isDir: 是否为目录
    :return: 跳过返回 True
    """
    name = path.name
    if not name or name.startswith("."):
        return True
    if not isDir and name.lower() in SYSTEM_FILE_NAMES:
        return True
    try:
        if path.is_symlink():
            return True
        attributes = path.stat().st_file_attributes
    except (OSError, AttributeError):
        return False
    hiddenFlag = 0x2
    reparseFlag = 0x400
    return bool(attributes & hiddenFlag) or (isDir and bool(attributes & reparseFlag))
