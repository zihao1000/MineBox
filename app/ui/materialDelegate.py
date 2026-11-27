"""
网格与表格视图的绘制委托。

表格的「缩略图」列只需要图像不需要文字；网格视图则整体自绘——
资源管理器风格的单元格：圆角悬停/选中底色、图标居中在上、
名称最多两行显示在下。颜色全部取自 `option.palette`，
主题切换时自动跟随，不需要任何硬编码色值。
"""

from __future__ import annotations

from PyQt5.QtCore import QRect, QSize, Qt
from PyQt5.QtGui import QColor, QFont, QFontMetrics, QPainter
from PyQt5.QtWidgets import QStyle, QStyleOptionViewItem, QStyledItemDelegate

from app.ui import styles

HOVER_ALPHA = 38
SELECTED_ALPHA = 90
CORNER_RADIUS = 8
TEXT_MARGIN = 6
MAX_TEXT_LINES = 2


class ThumbnailDelegate(QStyledItemDelegate):
    """只绘制缩略图、不绘制文字的列委托。"""

    def initStyleOption(self, option: QStyleOptionViewItem, index) -> None:
        """
        初始化样式选项时清空文本。

        保留 `DecorationRole` 与选中背景，仅去掉文字，避免表格首列出现
        与相邻列重复的名称。

        :param option: 样式选项
        :param index: 单元格索引
        """
        super().initStyleOption(option, index)
        option.text = ""
        option.features &= ~QStyleOptionViewItem.HasDisplay


class MaterialGridDelegate(QStyledItemDelegate):
    """
    资源管理器风格的多模式单元格。

    `mode` 决定绘制方式：icon（图标网格）、tile（平铺）、
    content（内容视图）、list（列表，用默认绘制）。
    """

    def __init__(self, owner=None) -> None:
        """
        构造委托。

        :param owner: 视图（用于 parent 链）
        """
        super().__init__(owner)
        self._mode = "icon"

    def setMode(self, mode: str) -> None:
        """
        切换绘制模式。

        :param mode: icon / tile / content / list
        """
        self._mode = mode if mode in ("icon", "tile", "content", "list") else "icon"

    def paint(self, painter: QPainter, option, index) -> None:
        """
        按当前模式绘制单元格。

        :param painter: 画笔
        :param option: 样式选项
        :param index: 单元格索引
        """
        if self._mode == "tile":
            self._paintTile(painter, option, index)
            return
        if self._mode == "content":
            self._paintContent(painter, option, index)
            return
        if self._mode == "list":
            self._paintList(painter, option, index)
            return
        self._paintIcon(painter, option, index)

    def _paintIcon(self, painter: QPainter, option, index) -> None:
        """
        图标网格模式：圆角底色 + 图标 + 最多两行名称。

        :param painter: 画笔
        :param option: 样式选项
        :param index: 单元格索引
        """
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)

        palette = option.palette
        cell = option.rect.adjusted(1, 1, -1, -1)
        selected, hovered = self._paintInteractionBackground(painter, cell, option)

        icon = index.data(Qt.DecorationRole)
        text = str(index.data(Qt.DisplayRole) or "")
        textRect, iconRect = self._splitAreas(cell)

        if icon is not None:
            icon.paint(painter, iconRect)

        painter.setPen(
            QColor(palette.highlightedText() if selected else palette.text())
        )
        painter.setFont(option.font)
        self._drawText(painter, text, textRect, option.font)

        painter.restore()

    def sizeHint(self, option, index) -> QSize:
        """
        返回单元格建议尺寸：必须与所属视图的 `gridSize` 一致。

        **这是「超大 / 大图标模式下图片不变大」的根因**：IconMode 下
        `gridSize` 只决定条目的排布间距，实际绘制区域（`option.rect`）
        走的是这里的 `sizeHint`。此前返回固定 176×168，导致无论切到
        哪个尺寸档，绘制区永远不变，256px 的图被压回 176px 内。

        :param option: 样式选项
        :param index: 单元格索引
        :return: 尺寸
        """
        view = self.parent()
        gridSize = view.gridSize() if hasattr(view, "gridSize") else None
        if gridSize is not None and gridSize.width() > 0 and gridSize.height() > 0:
            return gridSize
        return QSize(styles.GRID_CELL_WIDTH, styles.GRID_CELL_HEIGHT)


    def _paintInteractionBackground(
        self, painter: QPainter, cell: QRect, option
    ) -> tuple[bool, bool]:
        """
        绘制悬停 / 选中的圆角底色与描边，三种绘制模式共用。

        :param painter: 画笔
        :param cell: 单元格矩形
        :param option: 样式选项
        :return: (是否选中, 是否悬停)
        """
        palette = option.palette
        selected = bool(option.state & QStyle.State_Selected)
        hovered = bool(option.state & QStyle.State_MouseOver)
        if selected:
            background = QColor(palette.highlight())
            background.setAlpha(SELECTED_ALPHA)
            self._fillRounded(painter, cell, background)
            self._strokeRounded(painter, cell, QColor(palette.highlight()))
        elif hovered:
            background = QColor(palette.highlight())
            background.setAlpha(HOVER_ALPHA)
            self._fillRounded(painter, cell, background)
        return selected, hovered

    def _splitAreas(self, cell: QRect) -> tuple[QRect, QRect]:
        """
        把单元格分成图标区与文本区。

        文本区固定占约 44px（两行名称），剩余全部给图标——
        之前按比例 0.68 切分，超大/大图标模式下图标区高度不够，
        256px 的图被压回 ~200px，看起来「超大和大一样大」。

        :param cell: 单元格矩形
        :return: (文本区, 图标区)
        """
        textHeight = 44
        iconHeight = max(24, cell.height() - textHeight - TEXT_MARGIN)
        iconRect = QRect(
            cell.left() + TEXT_MARGIN,
            cell.top() + TEXT_MARGIN,
            cell.width() - 2 * TEXT_MARGIN,
            iconHeight,
        )
        textRect = QRect(
            cell.left(),
            cell.bottom() - textHeight + 2,
            cell.width(),
            textHeight,
        )
        return textRect, iconRect

    def _drawText(self, painter: QPainter, text: str, rect: QRect, font) -> None:
        """
        在区域内画最多两行、居中对齐、超宽省略的文本。

        :param painter: 画笔
        :param text: 文本
        :param rect: 目标区域
        :param font: 字体
        """
        if not text:
            return
        metrics = QFontMetrics(font)
        lineHeight = metrics.height()
        availableWidth = max(1, rect.width())

        lines: list[str] = []
        remaining = text
        for lineIndex in range(MAX_TEXT_LINES):
            if not remaining:
                break
            if metrics.horizontalAdvance(remaining) <= availableWidth:
                lines.append(remaining)
                remaining = ""
                break
            cut = max(1, self._fitCount(metrics, remaining, availableWidth))
            if lineIndex + 1 < MAX_TEXT_LINES and cut < len(remaining):
                # 优先在分隔符处折行，避免把「.png」这类扩展名拆成两行
                breakPoint = max(
                    remaining.rfind(separator, 0, cut)
                    for separator in (" ", "-", "_", ".", "/", "+")
                )
                if breakPoint > 0:
                    cut = breakPoint + 1
            chunk = remaining[:cut]
            if lineIndex + 1 >= MAX_TEXT_LINES:
                chunk = metrics.elidedText(chunk, Qt.ElideRight, availableWidth)
            lines.append(chunk)
            remaining = remaining[cut:]

        startY = rect.top() + max(0, (rect.height() - lineHeight * len(lines)) // 2)
        for offset, line in enumerate(lines):
            lineRect = QRect(
                rect.left(), startY + offset * lineHeight, rect.width(), lineHeight
            )
            painter.drawText(lineRect, Qt.AlignHCenter | Qt.AlignVCenter, line)

    def _fitCount(self, metrics: QFontMetrics, text: str, width: int) -> int:
        """
        计算指定宽度内能容纳的字符数。

        :param metrics: 字体度量
        :param text: 文本
        :param width: 可用宽度
        :return: 字符数
        """
        total = 0
        for position in range(1, len(text) + 1):
            if metrics.horizontalAdvance(text[:position]) > width:
                break
            total = position
        return total

    def _fillRounded(self, painter: QPainter, rect: QRect, color: QColor) -> None:
        """
        填充圆角矩形。

        :param painter: 画笔
        :param rect: 矩形
        :param color: 颜色
        """
        painter.setPen(Qt.NoPen)
        painter.setBrush(color)
        painter.drawRoundedRect(rect, CORNER_RADIUS, CORNER_RADIUS)

    def _strokeRounded(self, painter: QPainter, rect: QRect, color: QColor) -> None:
        """
        描边圆角矩形。

        :param painter: 画笔
        :param rect: 矩形
        :param color: 颜色
        """
        pen = painter.pen()
        painter.setPen(color)
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(rect, CORNER_RADIUS, CORNER_RADIUS)
        painter.setPen(pen)

    def _paintTile(self, painter: QPainter, option, index) -> None:
        """
        平铺模式：左侧小图标，右侧两行（名称 + 类型与大小）。

        :param painter: 画笔
        :param option: 样式选项
        :param index: 单元格索引
        """
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)
        palette = option.palette
        cell = option.rect.adjusted(1, 1, -1, -1)
        selected, hovered = self._paintInteractionBackground(painter, cell, option)

        model = index.model()
        iconSize = 56
        iconRect = QRect(
            cell.left() + 8,
            cell.top() + (cell.height() - iconSize) // 2,
            iconSize,
            iconSize,
        )
        self._drawCenteredIcon(painter, index.data(Qt.DecorationRole), iconRect)

        textColor = palette.highlightedText() if selected else palette.text()
        textRect = QRect(
            iconRect.right() + 10, cell.top() + 6,
            cell.right() - iconRect.right() - 14, cell.height() - 12,
        )
        name = str(index.data(Qt.DisplayRole) or "")
        meta = self._metaText(model, index)
        painter.setFont(option.font)
        nameFont = option.font
        nameFont.setBold(True)
        painter.setFont(nameFont)
        painter.setPen(QColor(textColor))
        metrics = QFontMetrics(nameFont)
        painter.drawText(
            textRect, Qt.AlignLeft | Qt.AlignVCenter,
            metrics.elidedText(name, Qt.ElideRight, textRect.width()),
        )
        metaFont = QFont(option.font)
        metaFont.setPointSize(max(7, metaFont.pointSize() - 1))
        painter.setFont(metaFont)
        dim = QColor(palette.text())
        dim.setAlpha(180)
        painter.setPen(dim)
        metaRect = QRect(textRect.left(), textRect.bottom() - metrics.height() + 2,
                         textRect.width(), metrics.height())
        painter.drawText(metaRect, Qt.AlignLeft | Qt.AlignVCenter, meta)
        painter.restore()

    def _paintContent(self, painter: QPainter, option, index) -> None:
        """
        内容模式：左侧大图标，右侧多行元信息（名称 / 类型与大小 / 分类）。

        :param painter: 画笔
        :param option: 样式选项
        :param index: 单元格索引
        """
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)
        palette = option.palette
        cell = option.rect.adjusted(1, 1, -1, -1)
        selected, hovered = self._paintInteractionBackground(painter, cell, option)

        model = index.model()
        iconSide = min(120, cell.height() - 16)
        iconRect = QRect(
            cell.left() + 10,
            cell.top() + (cell.height() - iconSide) // 2,
            iconSide,
            iconSide,
        )
        self._drawCenteredIcon(painter, index.data(Qt.DecorationRole), iconRect)

        textColor = palette.highlightedText() if selected else palette.text()
        textLeft = iconRect.right() + 14
        textWidth = max(1, cell.right() - textLeft - 10)
        name = str(index.data(Qt.DisplayRole) or "")
        meta = self._metaText(model, index)
        category = str(
            model.index(index.row(), 3).data() or ""
        )

        nameFont = QFont(option.font)
        nameFont.setBold(True)
        nameFont.setPointSize(nameFont.pointSize() + 1)
        metaFont = QFont(option.font)
        metaFont.setPointSize(max(7, metaFont.pointSize() - 1))

        lineHeight = QFontMetrics(metaFont).height()
        nameHeight = QFontMetrics(nameFont).height()
        totalHeight = nameHeight + lineHeight * 2 + 8
        top = cell.top() + max(6, (cell.height() - totalHeight) // 2)

        nameRect = QRect(textLeft, top, textWidth, nameHeight)
        metaRect1 = QRect(textLeft, nameRect.bottom() + 4, textWidth, lineHeight)
        metaRect2 = QRect(textLeft, metaRect1.bottom() + 2, textWidth, lineHeight)

        painter.setFont(nameFont)
        painter.setPen(QColor(textColor))
        painter.drawText(
            nameRect, Qt.AlignLeft | Qt.AlignVCenter,
            QFontMetrics(nameFont).elidedText(name, Qt.ElideRight, textWidth),
        )
        painter.setFont(metaFont)
        dim = QColor(palette.text())
        dim.setAlpha(185)
        painter.setPen(dim)
        painter.drawText(metaRect1, Qt.AlignLeft | Qt.AlignVCenter, meta)
        painter.drawText(
            metaRect2, Qt.AlignLeft | Qt.AlignVCenter,
            QFontMetrics(metaFont).elidedText(category, Qt.ElideRight, textWidth),
        )
        painter.restore()

    def _metaText(self, model, index) -> str:
        """
        组合「类型 · 大小」元信息文本。

        :param model: 数据模型
        :param index: 当前索引
        :return: 文本
        """
        kind = str(model.index(index.row(), 2).data() or "")
        size = str(model.index(index.row(), 4).data() or "")
        parts = [part for part in (kind, size) if part]
        return " · ".join(parts)

    def _drawCenteredIcon(self, painter: QPainter, icon, rect: QRect) -> None:
        """
        等比居中绘制图标。

        :param painter: 画笔
        :param icon: 图标，可为 None
        :param rect: 目标区域
        """
        if icon is None:
            return
        size = icon.actualSize(QSize(rect.width(), rect.height()))
        pixmap = icon.pixmap(size)
        if pixmap.isNull():
            return
        painter.drawPixmap(
            rect.left() + (rect.width() - pixmap.width()) // 2,
            rect.top() + (rect.height() - pixmap.height()) // 2,
            pixmap,
        )

    def _paintList(self, painter: QPainter, option, index) -> None:
        """
        列表模式：整行圆角悬停/选中，图标居左、名称居右。

        之前走默认绘制，小图标/列表模式下悬停没有可见反馈；
        统一自绘保证八种模式的悬停样式一致。

        :param painter: 画笔
        :param option: 样式选项
        :param index: 单元格索引
        """
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)
        palette = option.palette
        cell = option.rect.adjusted(1, 1, -1, -1)
        selected, hovered = self._paintInteractionBackground(painter, cell, option)

        iconSize = min(cell.height() - 6, 28)
        iconRect = QRect(
            cell.left() + 8,
            cell.top() + (cell.height() - iconSize) // 2,
            iconSize,
            iconSize,
        )
        self._drawCenteredIcon(painter, index.data(Qt.DecorationRole), iconRect)

        textRect = QRect(
            iconRect.right() + 10,
            cell.top(),
            max(1, cell.right() - iconRect.right() - 14),
            cell.height(),
        )
        painter.setPen(
            QColor(palette.highlightedText() if selected else palette.text())
        )
        painter.setFont(option.font)
        name = str(index.data(Qt.DisplayRole) or "")
        painter.drawText(
            textRect, Qt.AlignLeft | Qt.AlignVCenter,
            QFontMetrics(option.font).elidedText(name, Qt.ElideRight, textRect.width()),
        )
        painter.restore()
