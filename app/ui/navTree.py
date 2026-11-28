"""
左侧导航树：快捷视图、分类文件夹与标签。

快捷视图与文件夹是「互斥」的当前视图，切换时替换素材区内容；
标签是「可叠加」的勾选条件，与当前视图共同生效。因此两套状态分开存放，
标签只发自己的信号，不干扰互斥视图。
"""

from __future__ import annotations

import json

from PyQt5.QtCore import QMimeData, QPoint, Qt, pyqtSignal
from PyQt5.QtGui import QBrush, QColor
from PyQt5.QtWidgets import QAbstractItemView, QMenu, QTreeWidget, QTreeWidgetItem

import app.config as appConfig
from app.models.folderNode import FolderNode
from app.ui import formats

VIEW_ALL = "all"
VIEW_KIND = "kind"
VIEW_FAVORITE = "favorite"
VIEW_RECENT = "recent"
VIEW_FOLDER = "folder"
VIEW_TAG = "tag"
VIEW_SAVED = "saved"

ROLE_CONTEXT = Qt.UserRole + 1

MIME_MATERIAL_IDS = "application/x-sucai-ids"
MIME_FOLDER_PATH = "application/x-sucai-folder"


class NavTree(QTreeWidget):
    """导航树，含三组节点。"""

    navSelectionChanged = pyqtSignal(str, object)
    materialsDropped = pyqtSignal(list, list)
    filesDropped = pyqtSignal(list, list)
    folderDropped = pyqtSignal(list, list)
    dropTargetChanged = pyqtSignal(str)
    tagColorRequested = pyqtSignal(str)

    def __init__(self, parent=None) -> None:
        """
        构造导航树。

        :param parent: 父控件
        """
        super().__init__(parent)
        self.setHeaderHidden(True)
        self.setUniformRowHeights(True)
        self.setIndentation(12)
        self.setExpandsOnDoubleClick(False)
        self.setAcceptDrops(True)
        self.setDragEnabled(True)
        self.setDropIndicatorShown(True)
        self.setDragDropMode(QAbstractItemView.DragDrop)
        self.setDefaultDropAction(Qt.MoveAction)
        self._suppressSignals = False
        self._lastExclusiveItem: QTreeWidgetItem | None = None
        self.itemClicked.connect(self._onItemClicked)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._onContextMenuRequested)

    def setData(
        self,
        folderNodes: list[FolderNode],
        uncategorizedCount: int,
        tagCounts: list[tuple[str, int]],
        themeName: str,
        savedSearches: list[dict] | None = None,
        tagColors: dict[str, str] | None = None,
        folderStats: dict[tuple, tuple[int, int]] | None = None,
    ) -> None:
        """
        重建整棵树并尽量保持原有选中项与勾选状态。

        :param folderNodes: 分类树顶层节点
        :param uncategorizedCount: 未分类素材数量
        :param tagCounts: (标签, 数量) 列表
        :param themeName: 当前主题设置值
        :param savedSearches: 智能集合列表（每项含 name 与条件字典）
        :param tagColors: 标签颜色映射（`标签路径 -> #RRGGBB`）
        :param folderStats: 分类统计 `{路径元组: (条数, 字节数)}`，用于悬停提示
        """
        previousContext = self.getCurrentContext()

        self._suppressSignals = True
        try:
            self.clear()
            self._lastExclusiveItem = None

            quickHeader = self._createHeader("快捷视图")
            self.addTopLevelItem(quickHeader)
            quickHeader.addChild(self._createViewItem("全部素材", VIEW_ALL, None))
            for kind in (appConfig.KIND_IMAGE, appConfig.KIND_VIDEO,
                         appConfig.KIND_AUDIO, appConfig.KIND_CODE):
                kindLabel = appConfig.KIND_LABELS[kind]
                kindItem = self._createViewItem(kindLabel, VIEW_KIND, kind)
                kindItem.setToolTip(0, f"显示全部{kindLabel}素材")
                quickHeader.addChild(kindItem)
            quickHeader.addChild(self._createViewItem("收藏", VIEW_FAVORITE, None))
            quickHeader.addChild(self._createViewItem("最近使用", VIEW_RECENT, None))
            quickHeader.setExpanded(True)

            folderHeader = self._createHeader("文件夹")
            self.addTopLevelItem(folderHeader)
            for node in folderNodes:
                folderHeader.addChild(self._buildFolderItem(node, folderStats or {}))
            uncategorized = QTreeWidgetItem([f"{appConfig.UNCATEGORIZED_LABEL}（{uncategorizedCount}）"])
            uncategorized.setData(0, ROLE_CONTEXT, {"type": VIEW_FOLDER, "path": []})
            folderHeader.addChild(uncategorized)
            folderHeader.setExpanded(True)

            if savedSearches:
                savedHeader = self._createHeader("智能集合")
                self.addTopLevelItem(savedHeader)
                for entry in savedSearches:
                    name = str(entry.get("name") or "").strip()
                    if not name:
                        continue
                    item = QTreeWidgetItem([name])
                    item.setData(0, ROLE_CONTEXT, {"type": VIEW_SAVED, "payload": name})
                    item.setToolTip(0, f"应用已保存的筛选：{name}（右键可删除）")
                    item.setFlags(item.flags() & ~Qt.ItemIsUserCheckable)
                    savedHeader.addChild(item)
                savedHeader.setExpanded(True)

            if tagCounts:
                tagHeader = self._createHeader("标签")
                self.addTopLevelItem(tagHeader)
                for item in self._buildTagItems(tagCounts, tagColors or {}):
                    tagHeader.addChild(item)
                tagHeader.setExpanded(True)
        finally:
            self._suppressSignals = False

        self._restoreSelection(previousContext)

    def _subtreeBytes(
        self, path: list[str], folderStats: dict[tuple, tuple[int, int]]
    ) -> int:
        """
        累加某分类及其所有子分类的字节数。

        :param path: 分类路径
        :param folderStats: `{路径元组: (条数, 字节数)}`
        :return: 总字节数
        """
        prefix = tuple(path)
        total = 0
        for key, (_count, byteCount) in folderStats.items():
            if key[: len(prefix)] == prefix:
                total += byteCount
        return total

    def _buildTagItems(
        self, tagCounts: list[tuple[str, int]], tagColors: dict[str, str]
    ) -> list[QTreeWidgetItem]:
        """
        把扁平标签列表按 `/` 分层构建成树。

        层级标签（`MC/物品/工具`）不再平铺，而是折叠成 `MC → 物品 → 工具`。
        每层的计数是该层级下所有标签的**合计**——点击父级标签会命中整棵
        子树（与文件夹的精确匹配不同，标签天然是"包含关系"）。

        :param tagCounts: (标签, 数量) 列表
        :param tagColors: 标签颜色映射（键为完整标签路径）
        :return: 顶层条目列表
        """
        roots: dict[str, dict] = {}

        def ensure(segments: list[str]) -> dict:
            """
            确保标签路径对应的节点存在。

            :param segments: 标签各层级名称
            :return: 叶子节点字典
            """
            node = roots.setdefault(
                segments[0],
                {"name": segments[0], "path": segments[:1], "own": 0, "children": {}},
            )
            current = node
            for depth in range(1, len(segments)):
                current = current["children"].setdefault(
                    segments[depth],
                    {"name": segments[depth], "path": segments[: depth + 1], "own": 0, "children": {}},
                )
            return current

        def accumulate(node: dict) -> int:
            """
            自下而上汇总计数（含子级）。

            :param node: 节点字典
            :return: 合计数量
            """
            total = node["own"]
            for child in node["children"].values():
                total += accumulate(child)
            node["total"] = total
            return total

        def build(node: dict, depth: int) -> QTreeWidgetItem:
            """
            递归构造标签树条目。

            :param node: 节点字典
            :param depth: 层级（0 为顶层，显示 # 前缀）
            :return: 树条目
            """
            prefix = "/".join(node["path"])
            count = node.get("total", node["own"])
            label = f"{'#' if depth == 0 else ''}{node['name']}（{count}）"
            item = QTreeWidgetItem([label])
            item.setData(0, ROLE_CONTEXT, {"type": VIEW_TAG, "payload": prefix})
            item.setToolTip(0, f"显示带「{prefix}」或其子级标签的素材\n右键可设置颜色")
            item.setFlags(item.flags() & ~Qt.ItemIsUserCheckable)
            color = tagColors.get(prefix)
            if color:
                item.setForeground(0, QBrush(QColor(color)))
            for child in sorted(node["children"].values(), key=lambda n: (-n.get("total", 0), n["name"])):
                item.addChild(build(child, depth + 1))
            return item

        for tag, count in tagCounts:
            segments = [part.strip() for part in str(tag).split("/") if part.strip()]
            if not segments:
                continue
            ensure(segments)["own"] += count
        for node in roots.values():
            accumulate(node)
        return [
            build(node, 0)
            for node in sorted(roots.values(), key=lambda n: (-n.get("total", 0), n["name"]))
        ]

    def _createHeader(self, text: str) -> QTreeWidgetItem:
        """
        创建不可选中的分组标题。

        :param text: 标题文本
        :return: 条目
        """
        header = QTreeWidgetItem([text])
        header.setFlags(Qt.ItemIsEnabled)
        headerFont = header.font(0)
        headerFont.setBold(True)
        header.setFont(0, headerFont)
        return header

    def _createViewItem(self, text: str, viewType: str, payload) -> QTreeWidgetItem:
        """
        创建快捷视图条目。

        :param text: 显示文本
        :param viewType: 视图类型
        :param payload: 附加数据（如 kind）
        :return: 条目
        """
        item = QTreeWidgetItem([text])
        item.setData(0, ROLE_CONTEXT, {"type": viewType, "payload": payload})
        # QTreeWidgetItem 默认带 ItemIsUserCheckable，会让左侧留出复选框空位；
        # 快捷视图是互斥视图而非勾选条件，必须显式去掉。
        item.setFlags(item.flags() & ~Qt.ItemIsUserCheckable)
        return item

    def _buildFolderItem(
        self, node: FolderNode, folderStats: dict[tuple, tuple[int, int]]
    ) -> QTreeWidgetItem:
        """
        递归构造文件夹节点。

        :param node: 分类树节点
        :param folderStats: `{路径元组: (条数, 字节数)}`
        :return: 树控件条目
        """
        # 计数显示**直属**素材数：选中父文件夹只看直属素材，
        # 若仍显示子孙合计会出现「显示 3011 却点进去 0 条」的矛盾。
        item = QTreeWidgetItem([f"{node.name}（{node.directCount}）"])
        item.setData(0, ROLE_CONTEXT, {"type": VIEW_FOLDER, "path": list(node.path)})
        pathText = " / ".join(node.path)
        directCount, directBytes = folderStats.get(tuple(node.path), (0, 0))
        subtreeBytes = self._subtreeBytes(node.path, folderStats)
        if node.totalCount != node.directCount:
            pathText += (
                f"\n直属 {node.directCount} 项 · 含子文件夹 {node.totalCount} 项"
                f"\n直属体积 {formats.formatSize(directBytes)}"
                f" · 含子文件夹 {formats.formatSize(subtreeBytes)}"
            )
        else:
            pathText += f"\n{node.directCount} 项 · {formats.formatSize(directBytes)}"
        item.setToolTip(0, pathText)
        for child in node.getSortedChildren():
            item.addChild(self._buildFolderItem(child, folderStats))
        return item

    def _onContextMenuRequested(self, position) -> None:
        """
        右键菜单：标签节点可设置颜色。

        :param position: 右键位置
        """
        item = self.itemAt(position)
        if item is None:
            return
        context = item.data(0, ROLE_CONTEXT)
        if not isinstance(context, dict) or context.get("type") != VIEW_TAG:
            return
        menu = QMenu(self)
        prefix = str(context.get("payload") or "")
        menu.addAction(
            "设置标签颜色…",
            lambda: self.tagColorRequested.emit(prefix),
        )
        menu.exec_(self.viewport().mapToGlobal(position))

    def getCurrentContext(self) -> dict | None:
        """
        返回当前互斥视图的上下文。

        :return: 上下文字典，未选中时为 None
        """
        item = self._lastExclusiveItem
        if item is None:
            return None
        context = item.data(0, ROLE_CONTEXT)
        return context if isinstance(context, dict) else None

    def selectAllMaterials(self) -> None:
        """选中「全部素材」节点。"""
        for item in self._iterateItems():
            context = item.data(0, ROLE_CONTEXT)
            if isinstance(context, dict) and context.get("type") == VIEW_ALL:
                self.setCurrentItem(item)
                self._lastExclusiveItem = item
                self.navSelectionChanged.emit(VIEW_ALL, None)
                return

    def selectContext(self, context: dict | None) -> None:
        """
        按上下文选中对应节点，找不到时回退到「全部素材」。

        :param context: 目标上下文
        """
        if context is not None:
            matched = self._findItem(context)
            if matched is not None:
                self.setCurrentItem(matched)
                self._lastExclusiveItem = matched
                return
        self.selectAllMaterials()

    def _restoreSelection(self, previousContext: dict | None) -> None:
        """
        恢复上次选中项，并发出对应信号。

        :param previousContext: 先前的上下文
        """
        self._suppressSignals = True
        try:
            self.selectContext(previousContext)
        finally:
            self._suppressSignals = False
        item = self._lastExclusiveItem
        if item is None:
            return
        context = item.data(0, ROLE_CONTEXT)
        if not isinstance(context, dict):
            return
        viewType = str(context.get("type") or VIEW_ALL)
        payload = context.get("path") if viewType == VIEW_FOLDER else context.get("payload")
        self.navSelectionChanged.emit(viewType, payload)

    def _findItem(self, context: dict) -> QTreeWidgetItem | None:
        """
        在树中查找与上下文匹配的条目。

        :param context: 目标上下文
        :return: 匹配条目，未找到返回 None
        """
        for item in self._iterateItems():
            stored = item.data(0, ROLE_CONTEXT)
            if not isinstance(stored, dict):
                continue
            if stored.get("type") != context.get("type"):
                continue
            if stored.get("path") == context.get("path") and stored.get("payload") == context.get("payload"):
                return item
        return None

    def _iterateItems(self) -> list[QTreeWidgetItem]:
        """
        深度优先遍历全部条目。

        :return: 条目迭代器
        """
        stack = [self.topLevelItem(index) for index in range(self.topLevelItemCount())]
        while stack:
            item = stack.pop()
            if item is None:
                continue
            yield item
            for index in range(item.childCount()):
                stack.append(item.child(index))

    def mimeData(self, items) -> QMimeData:
        """
        把被拖拽的文件夹节点打包为路径列表。

        只允许拖动文件夹节点；拖其他节点时返回空数据，拖拽自动取消。

        :param items: 被拖拽的条目
        :return: 拖拽数据
        """
        payload = QMimeData()
        paths: list[list[str]] = []
        for item in items:
            context = item.data(0, ROLE_CONTEXT)
            if not isinstance(context, dict) or context.get("type") != VIEW_FOLDER:
                return QMimeData()
            path = list(context.get("path") or [])
            if not path:
                return QMimeData()
            paths.append(path)
        if paths:
            payload.setData(MIME_FOLDER_PATH, json.dumps(paths).encode("utf-8"))
        return payload

    def dragEnterEvent(self, event) -> None:
        """
        接受素材、外部文件与文件夹节点三类拖拽。

        :param event: 拖拽事件
        """
        if self._resolveDropTarget(event.pos()) is None:
            event.ignore()
            return
        mime = event.mimeData()
        if (
            mime.hasFormat(MIME_MATERIAL_IDS)
            or mime.hasFormat(MIME_FOLDER_PATH)
            or mime.hasUrls()
        ):
            event.setDropAction(Qt.MoveAction)
            event.accept()
            return
        event.ignore()

    def dragMoveEvent(self, event) -> None:
        """
        只在文件夹节点上显示可放置提示，并高亮目标节点。

        高亮是必要的：树默认只画一条插入线，用户无法判断松手后是
        「放进这个文件夹」还是「插到它旁边」。

        :param event: 拖拽事件
        """
        targetPath = self._resolveDropTarget(event.pos())
        if targetPath is None:
            self._clearDropHighlight()
            event.ignore()
            return
        if self._isInvalidFolderDrop(event.mimeData(), targetPath):
            self._clearDropHighlight()
            event.ignore()
            return
        self._highlightDropTarget(event.pos())
        event.setDropAction(Qt.MoveAction)
        event.accept()

    def dragLeaveEvent(self, event) -> None:
        """
        拖出树时清除高亮。

        :param event: 拖拽事件
        """
        self._clearDropHighlight()
        super().dragLeaveEvent(event)

    def _highlightDropTarget(self, position: QPoint) -> None:
        """
        把放置目标设为当前项以形成整行高亮，并上报其路径。

        :param position: 视图坐标
        """
        item = self.itemAt(position)
        if item is None:
            return
        if self.currentItem() is not item:
            self._suppressSignals = True
            try:
                self.setCurrentItem(item)
            finally:
                self._suppressSignals = False
        context = item.data(0, ROLE_CONTEXT)
        path = list(context.get("path") or []) if isinstance(context, dict) else []
        label = " / ".join(path) if path else appConfig.UNCATEGORIZED_LABEL
        self.dropTargetChanged.emit(f"松开放入「{label}」")

    def _clearDropHighlight(self) -> None:
        """清除放置提示。"""
        self.dropTargetChanged.emit("")

    def dropEvent(self, event) -> None:
        """
        分发三类放置动作，全部交给主窗口处理，树本身不改数据结构。

        必须完全接管而不调用父类实现，否则 `QTreeWidget` 会自行搬动条目，
        造成界面与数据模型不一致。

        :param event: 放置事件
        """
        self._clearDropHighlight()
        targetPath = self._resolveDropTarget(event.pos())
        if targetPath is None:
            event.ignore()
            return

        mime = event.mimeData()
        if self._isInvalidFolderDrop(mime, targetPath):
            event.ignore()
            return

        if mime.hasFormat(MIME_MATERIAL_IDS):
            raw = bytes(mime.data(MIME_MATERIAL_IDS)).decode("utf-8")
            materialIds = [item for item in raw.split(",") if item]
            if materialIds:
                self.materialsDropped.emit(materialIds, list(targetPath))
                event.setDropAction(Qt.MoveAction)
                event.accept()
                return

        if mime.hasFormat(MIME_FOLDER_PATH):
            raw = bytes(mime.data(MIME_FOLDER_PATH)).decode("utf-8")
            try:
                paths = json.loads(raw)
            except (ValueError, TypeError):
                paths = []
            if paths:
                self.folderDropped.emit(list(paths[0]), list(targetPath))
                event.setDropAction(Qt.MoveAction)
                event.accept()
                return

        if mime.hasUrls():
            files = [url.toLocalFile() for url in mime.urls() if url.isLocalFile()]
            files = [item for item in files if item]
            if files:
                self.filesDropped.emit(files, list(targetPath))
                event.setDropAction(Qt.CopyAction)
                event.accept()
                return

        event.ignore()

    def _resolveDropTarget(self, position: QPoint) -> list[str] | None:
        """
        解析放置点对应的分类路径。

        :param position: 视图坐标
        :return: 分类路径；非文件夹节点返回 None
        """
        item = self.itemAt(position)
        if item is None:
            return None
        context = item.data(0, ROLE_CONTEXT)
        if not isinstance(context, dict) or context.get("type") != VIEW_FOLDER:
            return None
        return list(context.get("path") or [])

    def _isInvalidFolderDrop(self, mime: QMimeData, targetPath: list[str]) -> bool:
        """
        判断是否把文件夹拖入自身或子孙节点。

        :param mime: 拖拽数据
        :param targetPath: 目标路径
        :return: 非法返回 True
        """
        if not mime.hasFormat(MIME_FOLDER_PATH):
            return False
        raw = bytes(mime.data(MIME_FOLDER_PATH)).decode("utf-8")
        try:
            paths = json.loads(raw)
        except (ValueError, TypeError):
            return True
        if not paths:
            return True
        source = list(paths[0])
        return list(targetPath[: len(source)]) == source

    def _onItemClicked(self, item: QTreeWidgetItem, column: int) -> None:
        """
        点击任一有上下文的节点都切换当前视图。

        类型与标签是互斥视图而非叠加条件：点「图片」看全库图片，
        点标签看全库该标签的素材，不叠加当前文件夹。
        

        :param item: 被点击的条目
        :param column: 列号
        """
        if self._suppressSignals:
            return

        if item.data(0, ROLE_CONTEXT) is None or not self._isExclusive(item):
            return
        self._lastExclusiveItem = item
        self.setCurrentItem(item)
        context = item.data(0, ROLE_CONTEXT)
        if not isinstance(context, dict):
            return
        viewType = str(context.get("type") or VIEW_ALL)
        payload = context.get("path") if viewType == VIEW_FOLDER else context.get("payload")
        self.navSelectionChanged.emit(viewType, payload)

    def _isExclusive(self, item: QTreeWidgetItem) -> bool:
        """
        判断条目是否属于互斥视图。

        :param item: 条目
        :return: 是互斥视图返回 True
        """
        context = item.data(0, ROLE_CONTEXT)
        return isinstance(context, dict) and context.get("type") is not None

    def _isTagItem(self, item: QTreeWidgetItem) -> bool:
        """
        判断条目是否为标签节点。

        :param item: 条目
        :return: 是标签返回 True
        """
        context = item.data(0, ROLE_CONTEXT)
        return isinstance(context, dict) and context.get("type") == VIEW_TAG
