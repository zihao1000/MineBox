"""
库内媒体文件的平铺存取。

库是单一扁平目录：所有素材文件与缩略图都以文件名区分角色，不建子目录。
本模块只负责复制、删除与存在性判断，不解析任何业务字段。
"""

from __future__ import annotations

import logging
import shutil
from pathlib import Path

logger = logging.getLogger(__name__)


class FileVaultError(Exception):
    """库内文件操作失败。"""


class FileVault:
    """素材文件的库内副本管理器。"""

    def __init__(self, root: Path) -> None:
        """
        绑定到库根目录。

        :param root: 库根目录
        """
        self._root = Path(root)

    def getRoot(self) -> Path:
        """
        返回库根目录。

        :return: 库根目录路径
        """
        return self._root

    def buildFileName(self, materialId: str, extension: str) -> str:
        """
        按素材编码生成库内文件名。

        :param materialId: 素材唯一编码
        :param extension: 扩展名（含点或不含点均可，内部统一为 ".xxx"）
        :return: 形如 "<id>.png" 的文件名
        """
        # 统一规范化为 ".ext"：调用方可能传 "png" 也可能传 ".png"，
        # 不规范化会生成 "abcpng" 这种缺少分隔点的文件名。
        clean = extension.strip().lstrip(".").lower()
        suffix = f".{clean}" if clean else ""
        return f"{materialId}{suffix}"

    def buildThumbName(self, materialId: str) -> str:
        """
        按素材编码生成缩略图文件名。

        :param materialId: 素材唯一编码
        :return: 形如 "<id>.thumb.jpg" 的文件名
        """
        return f"{materialId}.thumb.jpg"

    def resolve(self, fileName: str) -> Path:
        """
        把库内文件名解析为完整路径。

        :param fileName: 库内文件名
        :return: 完整路径
        """
        return self._root / fileName

    def exists(self, fileName: str | None) -> bool:
        """
        判断库内文件是否存在。

        :param fileName: 库内文件名，允许为 None
        :return: 存在返回 True
        """
        if not fileName:
            return False
        return self.resolve(fileName).is_file()

    def copyInto(self, source: Path, fileName: str) -> Path:
        """
        把外部文件复制进库根目录。

        :param source: 源文件路径
        :param fileName: 目标文件名
        :return: 目标完整路径
        :raises FileVaultError: 复制失败
        """
        target = self.resolve(fileName)
        try:
            # 库目录可能被用户在资源管理器里删掉，而软件仍在运行；
            # 这里补一次建目录，避免后续所有导入都失败。
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
        except OSError as error:
            raise FileVaultError(f"复制文件失败：{source.name}（{error}）") from error
        return target

    def delete(self, fileName: str | None) -> None:
        """
        删除库内文件，文件不存在时静默返回。

        :param fileName: 库内文件名，允许为 None
        """
        if not fileName:
            return
        target = self.resolve(fileName)
        try:
            target.unlink(missing_ok=True)
        except OSError as error:
            logger.warning("库内文件删除失败：%s（%s）", fileName, error)

    def getSize(self, fileName: str) -> int:
        """
        返回库内文件的字节数，文件不存在时返回 0。

        :param fileName: 库内文件名
        :return: 字节数
        """
        target = self.resolve(fileName)
        try:
            return target.stat().st_size
        except OSError:
            return 0
