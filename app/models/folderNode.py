"""
分类树节点与路径工具。

分类是配置文件中的一个字符串数组，不对应磁盘上的任何目录；
本模块只处理路径的表示与比较，不负责树的构建与维护。
"""

from __future__ import annotations

from dataclasses import dataclass, field

import app.config as appConfig


@dataclass
class FolderNode:
    """
    分类树中的一个节点。

    节点本身不持有素材，只保存计数；素材与节点的对应关系由
    `categoryPath` 前缀比较决定。

    :ivar children: 子节点，键为子节点名称
    :ivar directCount: 直接挂在本节点下的素材数
    :ivar totalCount: 含全部子孙节点的素材数
    """

    name: str
    path: list[str]
    directCount: int = 0
    totalCount: int = 0
    children: dict[str, "FolderNode"] = field(default_factory=dict)

    def getSortedChildren(self) -> list["FolderNode"]:
        """
        返回按名称排序的子节点。

        :return: 子节点列表
        """
        return sorted(self.children.values(), key=lambda node: node.name)

    def addCounts(self, amount: int) -> None:
        """
        累加本节点及其所有祖先的计数由调用方负责，本方法只累加自身。

        :param amount: 增量
        """
        self.directCount += amount
        self.totalCount += amount


def normalizePath(path: list[str] | None) -> list[str]:
    """
    规范化分类路径：转字符串、去首尾空白、丢弃空段。

    :param path: 原始路径
    :return: 规范化后的路径
    """
    if not path:
        return []
    return [str(segment).strip() for segment in path if str(segment).strip()]


def isPathPrefix(prefix: list[str], path: list[str]) -> bool:
    """
    判断 prefix 是否为 path 的前缀（含全等）。

    :param prefix: 候选前缀
    :param path: 被比较的路径
    :return: 是前缀返回 True
    """
    if len(prefix) > len(path):
        return False
    return path[: len(prefix)] == prefix


def joinPathText(path: list[str]) -> str:
    """
    把路径拼接为可读文本。

    :param path: 分类路径
    :return: 以 " / " 连接的文本；空路径返回「未分类」
    """
    if not path:
        return appConfig.UNCATEGORIZED_LABEL
    return " / ".join(path)
