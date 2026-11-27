"""
素材表格模型，同时供网格视图与表格视图使用。

`data()` 内只读内存缓存，绝不做磁盘 IO 或图像解码；缩略图由内部定时器
分批加载后通知视图刷新，避免滚动卡顿。
"""

from __future__ import annotations

import logging
import hashlib
import os
import tempfile
from collections import OrderedDict
from pathlib import Path

from PyQt5.QtCore import QAbstractTableModel, QFile, QMimeData, QModelIndex, QRect, QSize, Qt, QTimer
from PyQt5.QtGui import QColor, QFont, QIcon, QImage, QPainter, QPixmap

import app.config as appConfig
from app.models.material import Material
from app.ui import formats, styles, themeManager

MIME_MATERIAL_IDS = "application/x-sucai-ids"

# 图标磁盘缓存：把「解码 320×240 缩略图 + 缩放合成」的结果存成小 PNG，
# 下次启动直接读，省掉重复解码。缓存放用户缓存目录，**不污染素材库**
# （库根目录必须保持「只有素材文件 + 索引」的平铺结构）。
ICON_CACHE_MAX_BYTES = 200 * 1024 * 1024
ICON_CACHE_QUEUE_LIMIT = 800
ICON_CACHE_WRITE_BATCH = 8
ICON_CACHE_FLUSH_MS = 30


def iconCacheRoot(libraryRoot: Path) -> Path:
    """
    返回某素材库对应的图标缓存目录。

    :param libraryRoot: 库根目录
    :return: 缓存目录（按库路径哈希隔离）
    """
    base = Path(os.environ.get("LOCALAPPDATA") or tempfile.gettempdir())
    digest = hashlib.sha1(str(libraryRoot).encode("utf-8")).hexdigest()[:12]
    return base / appConfig.APP_NAME / "iconCache" / digest

# 代码缩略图统一用深色卡片，不随界面主题变化：
# 它模仿编辑器截图，浅色卡片在浅色界面里反而看不出是代码。
CODE_CARD_BACKGROUND = "#252526"
CODE_CARD_GLYPH = "#d4d4d4"
CODE_CARD_LANGUAGE = "#9cdcfe"
CODE_CARD_DIM = "#8a8a8a"

logger = logging.getLogger(__name__)

COLUMN_THUMB = 0
COLUMN_NAME = 1
COLUMN_KIND = 2
COLUMN_CATEGORY = 3
COLUMN_SIZE = 4
COLUMN_DURATION = 5
COLUMN_TIME = 6
COLUMN_RATING = 7

HEADERS = ("图", "名称", "类型", "分类", "大小", "时长", "更新时间", "评分")

KIND_GLYPHS = {
    appConfig.KIND_VIDEO: "▶",
    appConfig.KIND_AUDIO: "♪",
    appConfig.KIND_CODE: "</>",
}


class MaterialModel(QAbstractTableModel):
    """
    素材列表模型。

    使用 `QAbstractTableModel` 而非 `QStandardItemModel`，以便同时被
    `QListView`（图标模式）与 `QTableView` 使用而不复制数据。
    """

    def __init__(self, libraryRoot: Path, themeName: str, parent=None) -> None:
        """
        构造模型。

        :param libraryRoot: 库根目录，用于拼接缩略图路径
        :param themeName: 当前主题设置值
        :param parent: 父对象
        """
        super().__init__(parent)
        self._root = Path(libraryRoot)
        self._theme = themeName
        self._materials: list[Material] = []
        self._iconCache: "OrderedDict[str, QIcon]" = OrderedDict()
        self._cacheDir = self._prepareCacheDir()
        self._iconCacheBytes = 0
        self._placeholderCache: dict[str, QIcon] = {}
        self._pendingRows: list[int] = []
        self._iconSize = QSize(styles.GRID_ICON_WIDTH, styles.GRID_ICON_HEIGHT)
        self._flushTimer = QTimer(self)
        self._flushTimer.setInterval(styles.ICON_FLUSH_INTERVAL_MS)
        self._flushTimer.timeout.connect(self._flushPendingIcons)
        self._flushTimer.start()
        # 延迟清理超限缓存。定时器必须挂在模型自己身上：用
        # QTimer.singleShot 绑窗口方法时，窗口关闭后回调仍会触发，
        # 访问已销毁的 C++ 对象会直接 abort（退出码 127）。
        self._pruneTimer = QTimer(self)
        self._pruneTimer.setSingleShot(True)
        self._pruneTimer.setInterval(4000)
        self._pruneTimer.timeout.connect(self.pruneIconCache)
        self._pruneTimer.start()
        self._cacheWriteQueue: list[tuple[Path, "QImage"]] = []
        self._cacheFlushTimer = QTimer(self)
        self._cacheFlushTimer.setInterval(ICON_CACHE_FLUSH_MS)
        self._cacheFlushTimer.timeout.connect(self._flushCacheWrites)
        self._cacheFlushTimer.start()
        # 延迟清理超限缓存。定时器必须挂在模型自己身上：用
        # QTimer.singleShot 绑窗口方法时，窗口关闭后回调仍会触发，
        # 访问已销毁的 C++ 对象会直接 abort（退出码 127）。
        self._pruneTimer = QTimer(self)
        self._pruneTimer.setSingleShot(True)
        self._pruneTimer.setInterval(4000)
        self._pruneTimer.timeout.connect(self.pruneIconCache)
        self._pruneTimer.start()
        self._cacheFlushTimer = QTimer(self)
        self._cacheFlushTimer.setInterval(ICON_CACHE_FLUSH_MS)
        self._cacheFlushTimer.timeout.connect(self._flushCacheWrites)
        self._cacheFlushTimer.start()

    def _prepareCacheDir(self) -> Path | None:
        """
        准备图标缓存目录；不可写时返回 None（退化为内存缓存）。

        :return: 缓存目录或 None
        """
        try:
            directory = iconCacheRoot(self._root)
            directory.mkdir(parents=True, exist_ok=True)
            self._dropLegacyCache(directory)
            return directory
        except OSError:
            logger.warning("图标缓存目录不可用，改用纯内存缓存")
            return None

    @staticmethod
    def _dropLegacyCache(directory: Path) -> None:
        """
        清理旧格式缓存（早期版本写的是 PNG，之后改为 JPG）。

        用 `QFile.remove` 而不是 `Path.unlink`：某些环境对 Python 的删除
        调用做了拦截/重定向，Qt 的文件接口在同样环境下可正常工作。

        :param directory: 缓存目录
        """
        try:
            entries = list(directory.glob("*.png"))
        except OSError:
            return
        for path in entries:
            QFile.remove(str(path))

    def setLibraryRoot(self, libraryRoot: Path) -> None:
        """
        更换库根目录，用于迁移素材库后重建缩略图路径。

        :param libraryRoot: 新的库根目录
        """
        self._root = Path(libraryRoot)
        self._cacheDir = self._prepareCacheDir()
        self._iconCache.clear()
        self._iconCacheBytes = 0
        self._placeholderCache.clear()

    def setTheme(self, themeName: str) -> None:
        """
        切换主题并清空图像缓存。

        占位图与缩略图外框的颜色随主题变化，因此必须整体失效。

        :param themeName: 主题设置值
        """
        self._theme = themeName
        self._iconCache.clear()
        self._iconCacheBytes = 0
        self._placeholderCache.clear()
        if self._materials:
            self.dataChanged.emit(
                self.index(0, COLUMN_THUMB),
                self.index(len(self._materials) - 1, COLUMN_THUMB),
            )

    def setIconSize(self, size: int) -> None:
        """
        调整网格图标尺寸并重建缓存。

        :param size: 图标区短边像素
        """
        self._iconSize = QSize(size, max(1, int(size * 3 / 4)))
        self._iconCache.clear()
        if self._materials:
            self.dataChanged.emit(
                self.index(0, COLUMN_THUMB),
                self.index(len(self._materials) - 1, COLUMN_THUMB),
            )

    def getIconSize(self) -> QSize:
        """
        返回当前图标区尺寸。

        :return: 尺寸
        """
        return QSize(self._iconSize)

    def setMaterials(self, materials: list[Material]) -> None:
        """
        整体替换素材列表。

        :param materials: 新的素材列表
        """
        self.beginResetModel()
        self._materials = list(materials)
        # 不预先把全部行标记为待生成：3000 条库会在启动后台狂解码
        # 3000 张缩略图（用户未必会看），既耗 CPU 又占内存。
        # 只有视图真正请求某行的图标时才入队（可视区按需加载）。
        self._pendingRows = []
        self.endResetModel()

    def sort(self, column: int, order: Qt.SortOrder = Qt.AscendingOrder) -> None:
        """
        表头点击排序：按列临时重排 `_materials`。

        评分列按数值排序（★★★ 文本排序会乱）；下次筛选会按
        查询的排序键重置顺序。

        :param column: 列号
        :param order: 升序 / 降序
        """
        getters = {
            COLUMN_NAME: lambda item: item.name.lower(),
            COLUMN_KIND: lambda item: item.getKindLabel(),
            COLUMN_CATEGORY: lambda item: item.getCategoryText().lower(),
            COLUMN_SIZE: lambda item: item.sizeBytes,
            COLUMN_DURATION: lambda item: (
                item.durationMs if item.durationMs is not None else -1
            ),
            COLUMN_TIME: lambda item: item.updatedAt,
            COLUMN_RATING: lambda item: item.rating,
        }
        getter = getters.get(column)
        if getter is None:
            return
        reverse = order == Qt.DescendingOrder
        self.layoutAboutToBeChanged.emit()
        self._materials.sort(key=getter, reverse=reverse)
        self._pendingRows = list(range(len(self._materials)))
        self.layoutChanged.emit()

    def idsAtRows(self, rows: list[int]) -> list[str]:
        """
        按行号批量取素材编码，避免逐条跨语言调用。

        :param rows: 行号列表
        :return: 编码列表（无效行跳过）
        """
        materials = self._materials
        total = len(materials)
        return [materials[row].id for row in rows if 0 <= row < total]

    def refreshAllRows(self) -> None:
        """
        只通知视图重取数据，不重建模型、不改变顺序、不清空选择。

        批量改评分/收藏这类操作若走 `setMaterials` 重建，会让整表重置、
        多选丢失——连续按 `Ctrl+数字` 时第二次就只作用于第一项了。

        """
        if not self._materials:
            return
        self.dataChanged.emit(
            self.index(0, 0),
            self.index(len(self._materials) - 1, COLUMN_RATING),
        )

    def refreshMissingRows(self) -> None:
        """丢失标记变化后刷新可见文本（不重建模型）。"""
        if not self._materials:
            return
        self.dataChanged.emit(
            self.index(0, COLUMN_THUMB),
            self.index(len(self._materials) - 1, COLUMN_NAME),
        )

    def materialAt(self, row: int) -> Material | None:
        """
        按行号取素材。

        :param row: 行号
        :return: 素材对象，越界返回 None
        """
        if 0 <= row < len(self._materials):
            return self._materials[row]
        return None

    def rowCount(self, parent=QModelIndex()) -> int:
        """
        返回素材条数。

        :param parent: 父索引
        :return: 条数
        """
        return 0 if parent.isValid() else len(self._materials)

    def columnCount(self, parent=QModelIndex()) -> int:
        """
        返回列数。

        :param parent: 父索引
        :return: 7
        """
        return 0 if parent.isValid() else len(HEADERS)

    def headerData(self, section: int, orientation, role=Qt.DisplayRole) -> object:
        """
        返回表头文本。

        :param section: 列号
        :param orientation: 方向
        :param role: 角色
        :return: 表头文本
        """
        if role == Qt.DisplayRole and orientation == Qt.Horizontal:
            if 0 <= section < len(HEADERS):
                return HEADERS[section]
        return None

    def data(self, index: QModelIndex, role=Qt.DisplayRole) -> object:
        """
        返回单元格数据。

        只读取内存中的素材对象与图标缓存，不做任何磁盘访问。

        :param index: 单元格索引
        :param role: 数据角色
        :return: 对应角色的数据
        """
        if not index.isValid():
            return None
        material = self.materialAt(index.row())
        if material is None:
            return None
        column = index.column()

        if role == Qt.DisplayRole:
            return self._getDisplayText(material, column)
        if role == Qt.DecorationRole and column == COLUMN_THUMB:
            return self._getIconFor(material, index.row())
        if role == Qt.TextAlignmentRole:
            if column in (COLUMN_SIZE, COLUMN_DURATION, COLUMN_TIME):
                return int(Qt.AlignRight | Qt.AlignVCenter)
            if column == COLUMN_KIND:
                return int(Qt.AlignCenter)
            return int(Qt.AlignLeft | Qt.AlignVCenter)
        if role == Qt.ToolTipRole:
            return self._getToolTip(material, column)
        if role == Qt.UserRole:
            return material.id
        return None

    def flags(self, index: QModelIndex) -> Qt.ItemFlags:
        """
        返回单元格标志位。

        :param index: 单元格索引
        :return: 可选中、可用、可拖动、不可编辑
        """
        if not index.isValid():
            return Qt.NoItemFlags
        return Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsDragEnabled

    def mimeTypes(self) -> list[str]:
        """
        声明本模型支持的拖拽数据类型。

        :return: MIME 类型列表
        """
        return [MIME_MATERIAL_IDS]

    def mimeData(self, indexes) -> QMimeData:
        """
        把选中行打包为素材 id 列表。

        只传 id，不传文件路径：库内文件名与展示名称无关，
        接收方一律通过 id 回到仓储层取数据。

        :param indexes: 被拖拽的单元格索引
        :return: 拖拽数据
        """
        materialIds: list[str] = []
        seen: set[str] = set()
        for index in indexes:
            if not index.isValid():
                continue
            material = self.materialAt(index.row())
            if material is None or material.id in seen:
                continue
            seen.add(material.id)
            materialIds.append(material.id)

        payload = QMimeData()
        payload.setData(MIME_MATERIAL_IDS, ",".join(materialIds).encode("utf-8"))
        return payload

    def supportedDragActions(self) -> Qt.DropActions:
        """
        返回支持的拖拽动作。

        :return: 仅移动
        """
        return Qt.MoveAction

    def sort(self, column: int, order=Qt.AscendingOrder) -> None:
        """
        按列排序。

        :param column: 列号
        :param order: 升降序
        """
        if not self._materials:
            return
        reverse = order == Qt.DescendingOrder
        self.beginResetModel()
        self._materials.sort(key=lambda item: self._getSortKey(item, column), reverse=reverse)
        self._pendingRows = list(range(len(self._materials)))
        self.endResetModel()

    def _getSortKey(self, material: Material, column: int) -> object:
        """
        返回某列参与排序的键值。

        :param material: 素材
        :param column: 列号
        :return: 可比较的键值
        """
        if column == COLUMN_NAME:
            return material.name.lower()
        if column == COLUMN_KIND:
            return material.getKindLabel()
        if column == COLUMN_RATING:
            return "★" * material.rating if material.rating else ""
        if column == COLUMN_CATEGORY:
            return material.getCategoryText()
        if column == COLUMN_SIZE:
            return material.sizeBytes
        if column == COLUMN_DURATION:
            return material.durationMs if material.durationMs is not None else -1
        if column == COLUMN_TIME:
            return material.updatedAt
        return material.name.lower()

    def _getDisplayText(self, material: Material, column: int) -> str:
        """
        返回某列显示文本。

        第 0 列在表格中由 `ThumbnailDelegate` 抹掉文字，但网格视图以该列
        的显示文本作为图标下方的名称，因此这里返回素材名称。

        :param material: 素材
        :param column: 列号
        :return: 显示文本
        """
        if column in (COLUMN_THUMB, COLUMN_NAME):
            return material.name
        if column == COLUMN_KIND:
            return material.getKindLabel()
        if column == COLUMN_RATING:
            return "★" * material.rating if material.rating else ""
        if column == COLUMN_CATEGORY:
            return material.getCategoryText()
        if column == COLUMN_SIZE:
            return formats.formatSize(material.sizeBytes)
        if column == COLUMN_DURATION:
            if material.durationMs is None:
                return ""
            return formats.formatDuration(material.durationMs)
        if column == COLUMN_TIME:
            return formats.formatTimestamp(material.updatedAt)
        return ""

    def _getToolTip(self, material: Material, column: int) -> str:
        """
        返回悬浮提示。

        :param material: 素材
        :param column: 列号
        :return: 提示文本
        """
        if column == COLUMN_NAME:
            return f"{material.name}\n{formats.formatSize(material.sizeBytes)}"
        if column == COLUMN_RATING:
            return "★" * material.rating if material.rating else ""
        if column == COLUMN_CATEGORY:
            return material.getCategoryText()
        if material.missing:
            return "库内文件已丢失"
        return material.name

    def _getIconFor(self, material: Material, row: int) -> QIcon:
        """
        取缩略图图标，未命中时登记待加载并返回占位图。

        :param material: 素材
        :param row: 行号
        :return: 图标
        """
        cached = self._iconCache.get(material.id)
        if cached is not None:
            self._iconCache.move_to_end(material.id)
            return cached
        if row not in self._pendingRows:
            self._pendingRows.append(row)
        return self._getPlaceholder(material)

    def _flushPendingIcons(self) -> None:
        """
        定时器槽：分批加载待处理行的缩略图。
        """
        if not self._pendingRows:
            return
        batch = self._pendingRows[: styles.ICON_BATCH_SIZE]
        del self._pendingRows[: styles.ICON_BATCH_SIZE]
        if not batch:
            return
        # 只对这一批的行发 dataChanged：此前广播整个缩略图列，
        # 视图会把所有可见行重查一遍图标，滚动时白耗 CPU。
        touched = [
            row for row in batch
            if 0 <= row < len(self._materials) and self.materialAt(row) is not None
        ]
        for row in touched:
            self._cacheIcon(self._materials[row])
        if touched:
            first, last = min(touched), max(touched)
            self.dataChanged.emit(
                self.index(first, COLUMN_THUMB),
                self.index(last, COLUMN_THUMB),
            )

    def _cacheIcon(self, material: Material) -> None:
        """
        生成并缓存某素材的图标。

        缓存按**像素预算**淘汰而不是按条数：大图标模式下一张 256×192 的
        QPixmap 约 190KB，条数限制反映不了真实占用；小图标模式下同样
        200 张只占 ~30KB，按条数淘汰反而浪费。

        :param material: 素材
        """
        icon = self._loadIcon(material)
        self._iconCache[material.id] = icon
        self._iconCache.move_to_end(material.id)
        self._iconCacheBytes += self._pixmapBytes(icon)
        budget = styles.ICON_CACHE_BUDGET_BYTES
        while self._iconCacheBytes > budget and self._iconCache:
            staleId, staleIcon = self._iconCache.popitem(last=False)
            self._iconCacheBytes -= self._pixmapBytes(staleIcon)

    @staticmethod
    def _pixmapBytes(icon: "QIcon") -> int:
        """
        估算图标占用的内存字节数（按最大可用尺寸的 ARGB 计算）。

        :param icon: 图标
        :return: 字节数
        """
        available = icon.availableSizes()
        if not available:
            return 0
        largest = max(available, key=lambda s: s.width() * s.height())
        return largest.width() * largest.height() * 4

    def _loadIcon(self, material: Material) -> QIcon:
        """
        从缩略图文件加载图标；缺失或损坏时退化为占位图。

        :param material: 素材
        :return: 图标
        """
        if material.missing:
            return self._getPlaceholder(material)
        if material.kind == appConfig.KIND_CODE:
            return self._buildCodeIcon(material)
        if not material.thumb:
            return self._getPlaceholder(material)
        thumbPath = self._root / material.thumb
        if not thumbPath.is_file():
            return self._getPlaceholder(material)
        cached = self._readIconCache(material, thumbPath)
        if cached is not None:
            return cached
        source = QPixmap(str(thumbPath))
        if source.isNull():
            return self._getPlaceholder(material)
        canvas = self._composeCanvas(source)
        self._writeIconCache(material, thumbPath, canvas)
        return QIcon(canvas)

    def _iconCachePath(self, material: Material, thumbPath: Path) -> Path:
        """
        生成图标缓存的磁盘路径。

        键里带缩略图 mtime：替换内容或重设封面后自动失效，无需手动清理。

        :param material: 素材
        :param thumbPath: 缩略图文件
        :return: 缓存文件路径
        """
        try:
            stamp = int(thumbPath.stat().st_mtime)
        except OSError:
            stamp = 0
        size = self._iconSize.width()
        themeKey = "d" if themeManager.resolveTheme(self._theme) == "dark" else "l"
        name = f"{material.id}-{size}-{themeKey}-{stamp}.jpg"
        return self._cacheDir / name

    def _readIconCache(self, material: Material, thumbPath: Path) -> QIcon | None:
        """
        尝试从磁盘缓存读取图标。

        :param material: 素材
        :param thumbPath: 缩略图文件
        :return: 命中时返回图标，否则 None
        """
        if self._cacheDir is None:
            return None
        path = self._iconCachePath(material, thumbPath)
        if not path.is_file():
            return None
        pixmap = QPixmap(str(path))
        if pixmap.isNull():
            return None
        return QIcon(pixmap)

    def _writeIconCache(
        self, material: Material, thumbPath: Path, canvas: QPixmap
    ) -> None:
        """
        把合成结果排入磁盘缓存写入队列。

        直接同步写 3000 张会让首次滚动卡几十秒，因此只做入队，
        由定时器每 30ms 写一小批；队列超长时丢弃（下次滚动再补）。

        :param material: 素材
        :param thumbPath: 缩略图文件
        :param canvas: 已合成的画布
        """
        if self._cacheDir is None:
            return
        if len(self._cacheWriteQueue) >= ICON_CACHE_QUEUE_LIMIT:
            return
        self._cacheWriteQueue.append(
            (self._iconCachePath(material, thumbPath), canvas.toImage())
        )

    def _flushCacheWrites(self) -> None:
        """定时器槽：把队列中的图标分批写入磁盘。"""
        if not self._cacheWriteQueue:
            return
        batch = self._cacheWriteQueue[:ICON_CACHE_WRITE_BATCH]
        del self._cacheWriteQueue[:ICON_CACHE_WRITE_BATCH]
        for path, image in batch:
            try:
                image.save(str(path), "JPG", 80)
            except (OSError, RuntimeError):
                logger.warning("图标缓存写入失败：%s", path)

    def pruneIconCache(self) -> int:
        """
        清理超出容量上限的缓存文件（按修改时间从旧到新删）。

        :return: 删除的文件数
        """
        if self._cacheDir is None or not self._cacheDir.is_dir():
            return 0
        entries = []
        total = 0
        for path in self._cacheDir.iterdir():
            try:
                stat = path.stat()
            except OSError:
                continue
            entries.append((stat.st_mtime, stat.st_size, path))
            total += stat.st_size
        if total <= ICON_CACHE_MAX_BYTES:
            return 0
        entries.sort()
        removed = 0
        for _mtime, size, path in entries:
            try:
                path.unlink()
            except OSError:
                continue
            total -= size
            removed += 1
            if total <= ICON_CACHE_MAX_BYTES:
                break
        logger.info("图标缓存清理：删除 %d 个文件", removed)
        return removed

    def _composeCanvas(self, source: QPixmap) -> QPixmap:
        """
        把缩略图等比居中放到统一尺寸的画布上。

        :param source: 原始缩略图
        :return: 画布
        """
        canvas = QPixmap(self._iconSize)
        canvas.fill(themeManager.getThumbBackdrop(self._theme))
        scaled = source.scaled(
            self._iconSize.width() - 2 * styles.MARGIN_CONTROL,
            self._iconSize.height() - 2 * styles.MARGIN_CONTROL,
            Qt.KeepAspectRatio,
            Qt.SmoothTransformation,
        )
        painter = QPainter(canvas)
        try:
            offsetX = (self._iconSize.width() - scaled.width()) // 2
            offsetY = (self._iconSize.height() - scaled.height()) // 2
            painter.drawPixmap(offsetX, offsetY, scaled)
            borderColor = QColor(themeManager.getColors(self._theme)["border"])
            painter.setPen(borderColor)
            painter.drawRect(0, 0, self._iconSize.width() - 1, self._iconSize.height() - 1)
        finally:
            painter.end()
        return canvas

    def _buildCodeIcon(self, material: Material) -> QIcon:
        """
        为代码素材绘制语言卡片。

        不渲染代码正文：正文进缩略图后字高不足 3px，一排素材全是认不出的
        色块，反而比纯图标更难辨认。这里改为「`</>` + 语言名 + 行数」，
        让人一眼看出这是代码、什么语言、多长。

        :param material: 代码素材
        :return: 图标
        """
        width = self._iconSize.width()
        height = self._iconSize.height()
        canvas = QPixmap(self._iconSize)
        canvas.fill(QColor(CODE_CARD_BACKGROUND))

        painter = QPainter(canvas)
        try:
            painter.setRenderHint(QPainter.Antialiasing, True)

            glyphFont = QFont(styles.CODE_FONT_FAMILY, max(12, int(height * 0.19)))
            glyphFont.setBold(True)
            painter.setFont(glyphFont)
            painter.setPen(QColor(CODE_CARD_GLYPH))
            painter.drawText(
                QRect(0, 0, width, int(height * 0.62)),
                Qt.AlignCenter,
                "</>",
            )

            language = (material.language or "").upper()
            if language:
                languageFont = QFont(styles.FONT_FAMILY, max(7, int(height * 0.075)))
                painter.setFont(languageFont)
                painter.setPen(QColor(CODE_CARD_LANGUAGE))
                painter.drawText(
                    QRect(0, int(height * 0.58), width, int(height * 0.20)),
                    Qt.AlignCenter,
                    language,
                )

            lineCount = material.lineCount or len((material.content or "").splitlines())
            if lineCount:
                countFont = QFont(styles.FONT_FAMILY, max(6, int(height * 0.06)))
                painter.setFont(countFont)
                painter.setPen(QColor(CODE_CARD_DIM))
                painter.drawText(
                    QRect(0, 0, width - styles.MARGIN_CONTROL, height - 2),
                    Qt.AlignRight | Qt.AlignBottom,
                    f"{lineCount} 行",
                )

            painter.setPen(QColor(themeManager.getColors(self._theme)["border"]))
            painter.drawRect(0, 0, width - 1, height - 1)
        finally:
            painter.end()
        return QIcon(canvas)

    def _getPlaceholder(self, material: Material) -> QIcon:
        """
        取类型占位图，按类型与主题缓存。

        :param material: 素材
        :return: 图标
        """
        key = f"{material.kind}:{material.missing}:{self._iconSize.width()}"
        cached = self._placeholderCache.get(key)
        if cached is not None:
            return cached

        colors = themeManager.getColors(self._theme)
        canvas = QPixmap(self._iconSize)
        canvas.fill(themeManager.getThumbBackdrop(self._theme))
        painter = QPainter(canvas)
        try:
            painter.setPen(QColor(colors["warning"] if material.missing else colors["subText"]))
            glyphFont = QFont(styles.FONT_FAMILY, 16)
            painter.setFont(glyphFont)
            glyph = KIND_GLYPHS.get(material.kind, "?")
            if material.missing:
                glyph = appConfig.MISSING_LABEL
            painter.drawText(canvas.rect(), Qt.AlignCenter, glyph)
        finally:
            painter.end()

        icon = QIcon(canvas)
        self._placeholderCache[key] = icon
        return icon
