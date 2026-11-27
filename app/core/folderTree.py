"""
分类树的构建与查询。

树由两处数据合成：素材的 `categoryPath` 与用户显式创建过的 `folders`。
二者取并集去重后构建，因此「素材被删光的文件夹」依然保留在导航中。
"""

from __future__ import annotations

from app.models.folderNode import FolderNode, normalizePath
from app.models.material import Material


def buildTree(materials: list[Material], folders: list[list[str]]) -> list[FolderNode]:
    """
    构建分类树。

    素材路径与显式文件夹路径都会展开出全部中间层级，
    因此 `视觉/海报/深色` 会自动补齐 `视觉` 与 `视觉/海报` 两个父节点。

    :param materials: 全部素材
    :param folders: 显式创建过的分类路径集合
    :return: 顶层节点列表，按名称排序
    """
    roots: dict[str, FolderNode] = {}

    def ensureNode(path: list[str]) -> FolderNode | None:
        """
        确保路径对应的节点存在（自动补齐中间层级）。

        :param path: 分类路径
        :return: 叶子节点；空路径返回 None
        """
        if not path:
            return None
        first = path[0]
        node = roots.get(first)
        if node is None:
            node = FolderNode(name=first, path=[first])
            roots[first] = node
        current = node
        for index in range(1, len(path)):
            segment = path[index]
            child = current.children.get(segment)
            if child is None:
                child = FolderNode(name=segment, path=path[: index + 1])
                current.children[segment] = child
            current = child
        return current

    for folderPath in folders:
        ensureNode(normalizePath(folderPath))

    for material in materials:
        path = normalizePath(material.categoryPath)
        if not path:
            continue
        node = ensureNode(path)
        if node is not None:
            node.directCount += 1

    for node in roots.values():
        _accumulateTotal(node)

    for node in roots.values():
        _sortSubtree(node)

    return sorted(roots.values(), key=_folderSortKey)


def _folderSortKey(node: FolderNode) -> tuple:
    """
    生成文件夹排序键：有内容的排前面，同组按名称。

    空文件夹若与有内容的混排，用户一眼看到的都是「(0)」，
    真正要用的分类反而被压到后面。

    :param node: 文件夹节点
    :return: 排序键
    """
    return (0 if node.totalCount else 1, node.name)


def _sortSubtree(node: FolderNode) -> None:
    """
    递归按「有内容优先、名称升序」重排子节点。

    :param node: 子树根节点
    """
    ordered = sorted(node.children.values(), key=_folderSortKey)
    node.children = {child.name: child for child in ordered}
    for child in ordered:
        _sortSubtree(child)


def _accumulateTotal(node: FolderNode) -> int:
    """
    自底向上累加总计数。

    :param node: 子树根节点
    :return: 该子树内的素材总数
    """
    total = node.directCount
    for child in node.children.values():
        total += _accumulateTotal(child)
    node.totalCount = total
    return total


def countUncategorized(materials: list[Material]) -> int:
    """
    统计未分类素材数量。

    :param materials: 全部素材
    :return: `categoryPath` 为空的素材数
    """
    return sum(1 for material in materials if not material.categoryPath)


def collectPaths(nodes: list[FolderNode]) -> list[list[str]]:
    """
    收集子树中的全部路径，用于导航展开状态的持久化。

    :param nodes: 顶层节点
    :return: 路径列表
    """
    paths: list[list[str]] = []

    def walk(node: FolderNode) -> None:
        """递归收集子树里的全部路径。"""
        paths.append(list(node.path))
        for child in node.getSortedChildren():
            walk(child)

    for node in nodes:
        walk(node)
    return paths


def rewritePath(path: list[str], oldPrefix: list[str], newPrefix: list[str]) -> list[str]:
    """
    把以 oldPrefix 开头的路径改写为 newPrefix 开头。

    不以 oldPrefix 开头时原样返回，因此可安全地对全库素材批量调用。

    :param path: 待改写的路径
    :param oldPrefix: 旧前缀
    :param newPrefix: 新前缀
    :return: 改写后的路径
    """
    if not isPrefixOf(oldPrefix, path):
        return list(path)
    return list(newPrefix) + list(path[len(oldPrefix):])


def isPrefixOf(prefix: list[str], path: list[str]) -> bool:
    """
    判断 prefix 是否为 path 的前缀（含全等）。

    :param prefix: 候选前缀
    :param path: 被比较的路径
    :return: 是前缀返回 True
    """
    if len(prefix) > len(path):
        return False
    return list(path[: len(prefix)]) == list(prefix)


def replaceLastSegment(path: list[str], name: str) -> list[str]:
    """
    替换路径的最后一段，得到重命名后的路径。

    :param path: 原路径
    :param name: 新名称
    :return: 新路径；空路径原样返回
    """
    if not path:
        return []
    return list(path[:-1]) + [name]


def dropLastSegment(path: list[str]) -> list[str]:
    """
    去掉路径的最后一段，用于「删除文件夹，素材移到上一层」。

    :param path: 原路径
    :return: 新路径
    """
    return list(path[:-1])


def dedupeFolders(folders: list[list[str]]) -> list[list[str]]:
    """
    去重并丢弃空路径，保持原有顺序。

    :param folders: 原始文件夹集合
    :return: 去重后的集合
    """
    seen: set[tuple[str, ...]] = set()
    result: list[list[str]] = []
    for folder in folders:
        normalized = normalizePath(folder)
        if not normalized:
            continue
        key = tuple(normalized)
        if key in seen:
            continue
        seen.add(key)
        result.append(normalized)
    return result


def sortFolders(folders: list[list[str]]) -> list[list[str]]:
    """
    按路径字典序排序，保证配置文件内容稳定可比对。

    :param folders: 文件夹集合
    :return: 排序后的新列表
    """
    return sorted(folders, key=lambda path: [segment.lower() for segment in path])
