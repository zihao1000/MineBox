"""
镜像导出：按分类路径与素材名称还原为可在资源管理器浏览的目录树。

与整库导出不同，镜像导出不写索引、不含缩略图，产物用于交付与外部浏览，
不能导回本软件。
"""

from __future__ import annotations

import logging
import shutil
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import app.config as appConfig
from app.models.material import Material

logger = logging.getLogger(__name__)

ILLEGAL_CHARS = '<>:"/\\|?*'
MAX_PATH_LENGTH = 240
UNCATEGORIZED_DIR_NAME = "_未分类"

LANGUAGE_EXTENSIONS: dict[str, str] = {
    "python": ".py",
    "javascript": ".js",
    "html": ".html",
    "css": ".css",
    "cpp": ".cpp",
    "sql": ".sql",
    "markdown": ".md",
    "bash": ".sh",
    "batch": ".bat",
    "yaml": ".yaml",
}
DEFAULT_CODE_EXTENSION = ".txt"


@dataclass
class MirrorResult:
    """
    镜像导出的统计结果。

    :ivar pathTooLong: 因路径过长而跳过的文件示例
    :ivar failed: 复制失败的文件示例
    """

    exported: int = 0
    folders: int = 0
    skipped: int = 0
    pathTooLong: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)


def buildDefaultMirrorDir() -> str:
    """
    生成默认的镜像导出目录名。

    :return: 形如「素材库镜像-20261121-091500」的名称
    """
    return f"素材库镜像-{datetime.now().strftime('%Y%m%d-%H%M%S')}"


def exportMirror(
    materials: list[Material],
    libraryRoot: Path,
    targetDir: Path,
) -> MirrorResult:
    """
    把素材导出为目录树。

    目录按 `categoryPath` 逐级创建，未分类素材放入 `_未分类`；文件名取
    素材名称并清洗 Windows 非法字符；同一目录内重名时追加序号，绝不覆盖。

    :param materials: 待导出素材
    :param libraryRoot: 库根目录，素材文件从这里读取
    :param targetDir: 目标目录，必须不存在或为空
    :return: 导出统计
    """
    result = MirrorResult()
    usedNames: dict[Path, set[str]] = {}

    for material in materials:
        directory = targetDir / _buildRelativeDir(material)
        fileName = _buildFileName(material)
        if fileName is None:
            result.skipped += 1
            continue

        createdCount = _countMissingParents(directory)
        try:
            directory.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            logger.warning("目录创建失败：%s（%s）", directory, error)
            result.failed.append(str(directory))
            continue
        result.folders += createdCount

        uniqueName = _resolveDuplicateName(usedNames, directory, fileName)
        targetPath = directory / uniqueName
        if len(str(targetPath)) > MAX_PATH_LENGTH:
            result.skipped += 1
            if len(result.pathTooLong) < 10:
                result.pathTooLong.append(uniqueName)
            continue

        if _writeMaterial(material, libraryRoot, targetPath, result):
            result.exported += 1

    return result


def _countMissingParents(directory: Path) -> int:
    """
    统计创建该目录时会新建的层级数量。

    :param directory: 目标目录
    :return: 尚不存在的层级数
    """
    missing = 0
    current = directory
    while not current.exists():
        missing += 1
        if current.parent == current:
            break
        current = current.parent
    return missing


def _buildRelativeDir(material: Material) -> Path:
    """
    计算素材在导出目录中的相对位置。

    :param material: 素材
    :return: 相对目录路径
    """
    segments = [_sanitizeSegment(segment) for segment in material.categoryPath]
    segments = [segment for segment in segments if segment]
    if not segments:
        return Path(UNCATEGORIZED_DIR_NAME)
    return Path(*segments)


def _buildFileName(material: Material) -> str | None:
    """
    生成导出文件名。

    :param material: 素材
    :return: 文件名；无法生成时返回 None
    """
    rawName = _sanitizeFileName(material.name)
    if not rawName:
        rawName = material.id[:8]

    if material.kind == appConfig.KIND_CODE:
        extension = LANGUAGE_EXTENSIONS.get((material.language or "").lower(), DEFAULT_CODE_EXTENSION)
        if Path(rawName).suffix.lower() == extension:
            return rawName
        return f"{rawName}{extension}"

    extension = material.ext or ""
    if extension and Path(rawName).suffix.lower() == extension.lower():
        return rawName
    return f"{rawName}{extension}"


def _writeMaterial(material: Material, libraryRoot: Path, targetPath: Path, result: MirrorResult) -> bool:
    """
    把一条素材写入目标路径。

    :param material: 素材
    :param libraryRoot: 库根目录
    :param targetPath: 目标文件路径
    :param result: 统计对象，用于记录失败
    :return: 成功返回 True
    """
    if material.kind == appConfig.KIND_CODE:
        try:
            targetPath.write_text(material.content or "", encoding="utf-8", newline="")
            return True
        except OSError as error:
            logger.warning("写入代码素材失败：%s（%s）", targetPath, error)
            result.failed.append(targetPath.name)
            return False

    source = libraryRoot / (material.file or "")
    if not material.file or not source.is_file():
        result.skipped += 1
        return False
    try:
        shutil.copyfile(source, targetPath)
        return True
    except OSError as error:
        logger.warning("复制素材失败：%s（%s）", targetPath, error)
        result.failed.append(targetPath.name)
        return False


def _resolveDuplicateName(usedNames: dict[Path, set[str]], directory: Path, fileName: str) -> str:
    """
    解决同一目录内的重名问题。

    :param usedNames: 已用名称登记表
    :param directory: 目标目录
    :param fileName: 期望的文件名
    :return: 实际可用的文件名
    """
    names = usedNames.setdefault(directory, set())
    stem = Path(fileName).stem
    suffix = Path(fileName).suffix
    candidate = fileName
    index = 2
    while candidate.lower() in names or (directory / candidate).exists():
        candidate = f"{stem} ({index}){suffix}"
        index += 1
    names.add(candidate.lower())
    return candidate


def _sanitizeFileName(name: str) -> str:
    """
    清洗文件名中的非法字符与首尾空白。

    :param name: 原始名称
    :return: 清洗后的名称
    """
    cleaned = "".join("_" if char in ILLEGAL_CHARS or ord(char) < 32 else char for char in name)
    return cleaned.strip().rstrip(".")


def _sanitizeSegment(segment: str) -> str:
    """
    清洗分类层级名称。

    :param segment: 原始层级名
    :return: 清洗后的层级名
    """
    return _sanitizeFileName(segment)[: appConfig.MAX_CATEGORY_SEGMENT]
