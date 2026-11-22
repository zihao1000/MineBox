"""
全屏审阅窗口：大图浏览、标记（选取 / 排除）、放大镜与直方图。

设计要点（内存优先）：
- 只保留**当前一张**原图（按屏幕尺寸等比缩到 2 倍以内再加载），
  不预加载相邻素材、不缓存原始像素；
- 直方图用一张缩小到 256px 的分析图计算，数据仅 256×3 个整数；
- 放大镜从已加载的 QImage 上裁剪，不额外解码。
"""

from __future__ import annotations

import logging
from pathlib import Path

from PyQt5.QtCore import QEasingCurve, QPoint, QRect, QSize, Qt, QVariantAnimation, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QImage, QPainter
from PyQt5.QtWidgets import QWidget

from app.ui import styles, themeManager

logger = logging.getLogger(__name__)

FLAG_PICK = "pick"
FLAG_REJECT = "reject"
HISTOGRAM_WIDTH = 220
HISTOGRAM_HEIGHT = 90
MAGNIFIER_SIZE = 300
MAGNIFIER_MIN_SIZE = 90
MAGNIFIER_MAX_SIZE = 420
MAGNIFIER_ZOOM = 2
ANALYSIS_EDGE = 256


class ReviewWindow(QWidget):
    """全屏审阅窗口。"""

    flagChanged = pyqtSignal(str, str)
    closedByUser = pyqtSignal()

    def __init__(
        self,
        materials: list,
        startIndex: int,
        libraryRoot: Path,
        themeName: str,
        parent=None,
    ) -> None:
        """
        构造审阅窗口。

        :param materials: 待审阅素材列表
        :param startIndex: 起始下标
        :param libraryRoot: 库根目录
        :param themeName: 主题设置值
        :param parent: 父控件
        """
        # 作为父窗口的子控件铺满内容区（不是全屏窗口）：
        # 全屏模式会盖住任务栏且没有标题栏，反而不方便切出去。
        super().__init__(parent)
        self._materials = list(materials)
        self._libraryRoot = Path(libraryRoot)
        self._theme = themeName
        self._index = max(0, min(startIndex, len(self._materials) - 1))
        self._image: QImage | None = None
        self._imageSource: Path | None = None
        self._histogram: list[list[int]] | None = None
        self._magnifierPos: QPoint | None = None
        self._showMagnifier = True

        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.hide()
        self._magnifierPos = None
        self._showMagnifier = True
        self._zoom = float(MAGNIFIER_ZOOM)
        self._displayZoom = float(MAGNIFIER_ZOOM)
        # 滚轮调倍率时用动画插值，避免放大镜瞬间跳变
        self._zoomAnimation = QVariantAnimation(self)
        self._zoomAnimation.setDuration(140)
        self._zoomAnimation.setEasingCurve(QEasingCurve.OutCubic)
        self._zoomAnimation.valueChanged.connect(self._onZoomAnimated)
        self._size = float(MAGNIFIER_SIZE)
        self._displaySize = float(MAGNIFIER_SIZE)
        self._sizeAnimation = QVariantAnimation(self)
        self._sizeAnimation.setDuration(140)
        self._sizeAnimation.setEasingCurve(QEasingCurve.OutCubic)
        self._sizeAnimation.valueChanged.connect(self._onSizeAnimated)
        # 放大镜框体位置（屏幕坐标左上角）；None 表示放在右下角默认位
        self._loupeOrigin: QPoint | None = None
        self._draggingLoupe = False
        self._dragOffset = QPoint(0, 0)

        self._loadCurrent()

    def showCovering(self) -> None:
        """覆盖在主窗口内容区之上显示（不进入系统全屏）。"""
        parent = self.parentWidget()
        if parent is not None:
            self.setGeometry(parent.rect())
        self.show()
        self.raise_()
        self.setFocus()

    def _onSizeAnimated(self, value) -> None:
        """
        尺寸动画回调。

        :param value: 插值中的边长
        """
        self._displaySize = float(value)
        if self._showMagnifier:
            self.update()

    def _loupeRect(self) -> QRect:
        """
        返回放大镜框体在窗口中的矩形。

        :return: 矩形
        """
        side = int(self._displaySize)
        if self._loupeOrigin is None:
            margin = 24
            return QRect(
                self.width() - side - margin,
                self.height() - side - margin - 40,
                side,
                side,
            )
        x = max(0, min(self._loupeOrigin.x(), max(0, self.width() - side)))
        y = max(0, min(self._loupeOrigin.y(), max(0, self.height() - side)))
        return QRect(x, y, side, side)

    def _onZoomAnimated(self, value) -> None:
        """
        动画插值回调：更新当前绘制倍率并重绘。

        :param value: 插值中的倍率
        """
        self._displayZoom = float(value)
        if self._showMagnifier:
            self.update()

    # ------------------------------------------------------------------ 数据

    def currentMaterial(self):
        """
        返回当前素材。

        :return: 素材对象
        """
        if not self._materials:
            return None
        return self._materials[self._index]

    def _loadCurrent(self) -> None:
        """加载当前素材的预览图与直方图数据。"""
        material = self.currentMaterial()
        self._image = None
        self._histogram = None
        self._imageSource = None
        if material is None:
            self.update()
            return
        if material.kind == "code" or not material.file:
            self.update()
            return

        source = self._libraryRoot / material.file
        if not source.is_file():
            self.update()
            return
        # 先按目标尺寸缩放读取，避免把一张 8000×6000 的原图整个塞进内存
        screen = self.screen().size() if self.screen() else QSize(1920, 1080)
        targetEdge = max(screen.width(), screen.height()) * 2
        image = QImage(str(source))
        if image.isNull():
            self.update()
            return
        if max(image.width(), image.height()) > targetEdge:
            image = image.scaled(
                targetEdge, targetEdge, Qt.KeepAspectRatio, Qt.SmoothTransformation
            )
        self._image = image
        self._imageSource = source
        self._histogram = self._buildHistogram(image)
        self.update()

    @staticmethod
    def _buildHistogram(image: QImage) -> list[list[int]]:
        """
        用缩小后的分析图计算 RGB 直方图。

        :param image: 已加载的图像
        :return: 三条 256 长的计数列表（RGB）
        """
        analysis = image.scaled(
            ANALYSIS_EDGE, ANALYSIS_EDGE, Qt.KeepAspectRatio, Qt.FastTransformation
        ).convertToFormat(QImage.Format_RGB32)
        red = [0] * 256
        green = [0] * 256
        blue = [0] * 256
        width = analysis.width()
        height = analysis.height()
        for y in range(0, height, 2):
            for x in range(0, width, 2):
                pixel = analysis.pixel(x, y)
                red[(pixel >> 16) & 0xFF] += 1
                green[(pixel >> 8) & 0xFF] += 1
                blue[pixel & 0xFF] += 1
        return [red, green, blue]

    def _setIndex(self, offset: int) -> None:
        """
        在当前素材列表内移动。

        :param offset: 相对位移
        """
        if not self._materials:
            return
        newIndex = self._index + offset
        if 0 <= newIndex < len(self._materials):
            self._index = newIndex
            self._magnifierPos = None
            self._loadCurrent()

    # ------------------------------------------------------------------ 绘制

    def paintEvent(self, event) -> None:
        """
        绘制大图、信息条、直方图与放大镜。

        :param event: 绘制事件
        """
        painter = QPainter(self)
        try:
            colors = themeManager.getColors(self._theme)
            painter.fillRect(self.rect(), QColor(colors["window"]))
            material = self.currentMaterial()
            if material is None:
                self._drawCenteredText(painter, "没有可审阅的素材", colors)
                return
            if self._image is None:
                self._drawCenteredText(
                    painter,
                    "该素材没有可显示的图像（代码或文件已丢失）",
                    colors,
                )
            else:
                scaled = self._image.scaled(
                    self.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation
                )
                x = (self.width() - scaled.width()) // 2
                y = (self.height() - scaled.height()) // 2
                painter.drawImage(x, y, scaled)
                self._drawFlagBorder(painter, QRect(x, y, scaled.width(), scaled.height()), material)
                if self._magnifierPos is not None and self._showMagnifier:
                    self._drawMagnifier(painter, QRect(x, y, scaled.width(), scaled.height()), scaled)
            self._drawFooter(painter, material, colors)
            if self._histogram is not None:
                self._drawHistogram(painter, colors)
        finally:
            painter.end()

    def _drawFlagBorder(self, painter: QPainter, rect: QRect, material) -> None:
        """
        按标记给图像描边：选取=绿、排除=红。

        :param painter: 画笔
        :param rect: 图像区域
        :param material: 素材
        """
        flag = getattr(material, "flag", "")
        if flag == FLAG_PICK:
            painter.setPen(QColor("#2e9e4f"))
        elif flag == FLAG_REJECT:
            painter.setPen(QColor("#d64545"))
        else:
            return
        painter.drawRect(rect.adjusted(-1, -1, 0, 0))

    def _drawMagnifier(self, painter: QPainter, imageRect: QRect, scaled: QImage) -> None:
        """
        绘制放大镜：框体可拖动，内容取框体中心覆盖的图像区域。

        框体位置由 `_loupeOrigin` 决定（默认右下角）；倍率只影响「框内
        显示多大范围」，尺寸只影响框体本身大小，两者互不干扰。

        :param painter: 画笔
        :param imageRect: 图像屏幕区域
        :param scaled: 已缩放的图像
        """
        target = self._loupeRect()
        if target.width() < 8 or target.height() < 8:
            return
        # 框体中心对应的图像相对位置（限制在图像内）
        centerX = (target.center().x() - imageRect.x()) / max(1, imageRect.width())
        centerY = (target.center().y() - imageRect.y()) / max(1, imageRect.height())
        centerX = max(0.0, min(1.0, centerX))
        centerY = max(0.0, min(1.0, centerY))
        zoom = max(1.0, self._displayZoom)
        # 框内显示的范围 = 框体边长 / 倍率（倍率越高，看到的范围越小）
        side = max(6, int(target.width() / zoom))
        sourceX = int(centerX * scaled.width())
        sourceY = int(centerY * scaled.height())
        crop = QRect(
            max(0, sourceX - side // 2),
            max(0, sourceY - side // 2),
            min(side, scaled.width()),
            min(side, scaled.height()),
        )
        if crop.width() <= 0 or crop.height() <= 0:
            return
        zoomed = scaled.copy(crop).scaled(
            target.width(), target.height(), Qt.KeepAspectRatioByExpanding,
            Qt.SmoothTransformation,
        )
        painter.save()
        painter.setClipRect(target)
        painter.drawImage(target, zoomed)
        painter.restore()
        border = QColor("#ffffff")
        painter.setPen(border)
        painter.drawRect(target)
        # 中心十字准星，便于看清正在放大哪一点
        painter.drawLine(
            target.center().x(), target.center().y() - 6,
            target.center().x(), target.center().y() + 6,
        )
        painter.drawLine(
            target.center().x() - 6, target.center().y(),
            target.center().x() + 6, target.center().y(),
        )

    def fitToParent(self) -> None:
        """铺满父窗口的内容区（主窗口尺寸变化时同步调用）。"""
        parent = self.parentWidget()
        if parent is None:
            return
        self.setGeometry(0, 0, parent.width(), parent.height())
        self.update()

    def _drawFooter(self, painter: QPainter, material, colors: dict) -> None:
        """
        底部信息条：序号、名称、尺寸、标记与快捷键提示。

        :param painter: 画笔
        :param material: 素材
        :param colors: 主题色板
        """
        bar = QRect(0, self.height() - 34, self.width(), 34)
        background = QColor(colors["base"])
        background.setAlpha(220)
        painter.fillRect(bar, background)
        font = QFont(styles.FONT_FAMILY, 10)
        painter.setFont(font)
        painter.setPen(QColor(colors["text"]))
        flag = getattr(material, "flag", "")
        flagText = {FLAG_PICK: "✓ 选取", FLAG_REJECT: "✕ 排除"}.get(flag, "未标记")
        detail = f"{self._index + 1} / {len(self._materials)}　{material.name}　{flagText}"
        painter.drawText(bar.adjusted(14, 0, -14, 0), Qt.AlignVCenter | Qt.AlignLeft, detail)
        painter.setPen(QColor(colors["subText"]))
        painter.drawText(
            bar.adjusted(14, 0, -14, 0),
            Qt.AlignVCenter | Qt.AlignRight,
            "←/→ 切换　P 选取　X 排除　U 清除　M 放大镜　滚轮倍率　- / = 框体大小　Esc 退出",
        )

    def _drawHistogram(self, painter: QPainter, colors: dict) -> None:
        """
        左上角绘制 RGB 直方图。

        :param painter: 画笔
        :param colors: 主题色板
        """
        rect = QRect(16, 16, HISTOGRAM_WIDTH, HISTOGRAM_HEIGHT)
        background = QColor(colors["base"])
        background.setAlpha(200)
        painter.fillRect(rect, background)
        painter.setPen(QColor(colors["border"]))
        painter.drawRect(rect)
        peaks = [max(1, max(channel)) for channel in self._histogram]
        channelColors = (QColor(230, 80, 80, 200), QColor(80, 200, 120, 200), QColor(90, 140, 240, 200))
        for channel, peak, color in zip(self._histogram, peaks, channelColors):
            painter.setPen(color)
            for index in range(256):
                value = channel[index]
                if not value:
                    continue
                barHeight = int(value / peak * (HISTOGRAM_HEIGHT - 8))
                x = rect.left() + 2 + int(index / 255 * (rect.width() - 4))
                painter.drawLine(x, rect.bottom() - 3, x, rect.bottom() - 3 - barHeight)

    def _drawCenteredText(self, painter: QPainter, text: str, colors: dict) -> None:
        """
        居中绘制提示文本。

        :param painter: 画笔
        :param text: 文本
        :param colors: 主题色板
        """
        painter.setPen(QColor(colors["text"]))
        painter.setFont(QFont(styles.FONT_FAMILY, 14))
        painter.drawText(self.rect(), Qt.AlignCenter, text)

    # ------------------------------------------------------------------ 交互

    def keyPressEvent(self, event) -> None:
        """
        键盘操作：切换、标记、放大镜开关、退出。

        :param event: 键盘事件
        """
        key = event.key()
        if key == Qt.Key_Escape:
            self.closedByUser.emit()
            self.close()
            return
        if key in (Qt.Key_Right, Qt.Key_Down, Qt.Key_Space):
            self._setIndex(1)
            return
        if key in (Qt.Key_Left, Qt.Key_Up):
            self._setIndex(-1)
            return
        if key == Qt.Key_P:
            self._toggleFlag(FLAG_PICK)
            return
        if key == Qt.Key_X:
            self._toggleFlag(FLAG_REJECT)
            return
        if key == Qt.Key_U:
            self._toggleFlag("")
            return
        if key == Qt.Key_M:
            self._showMagnifier = not self._showMagnifier
            self.update()
            return
        if key in (Qt.Key_Minus, Qt.Key_Underscore):
            self._changeMagnifierSize(-20)
            return
        if key in (Qt.Key_Equal, Qt.Key_Plus):
            self._changeMagnifierSize(20)
            return
        super().keyPressEvent(event)

    def _toggleFlag(self, flag: str) -> None:
        """
        切换当前素材的标记并发信号。

        :param flag: pick / reject / 空字符串
        """
        material = self.currentMaterial()
        if material is None:
            return
        current = getattr(material, "flag", "")
        newFlag = "" if current == flag else flag
        # 不要在这里直接改对象：仓储的 setFlag 会先比较新旧值，
        # 若发现「已经是该值」就认为无需保存，导致标记丢失。
        # 交给仓储统一修改后，同步信号返回时对象已更新。
        self.flagChanged.emit(material.id, newFlag)
        self.update()

    def mouseMoveEvent(self, event) -> None:
        """
        记录鼠标位置用于放大镜。

        :param event: 鼠标事件
        """
        self._magnifierPos = event.pos()
        if self._draggingLoupe:
            self._loupeOrigin = event.pos() - self._dragOffset
        elif self._showMagnifier and self._loupeRect().contains(event.pos()):
            self.setCursor(Qt.OpenHandCursor)
        else:
            self.unsetCursor()
        if self._showMagnifier:
            self.update()
        super().mouseMoveEvent(event)

    def _changeMagnifierSize(self, delta: int) -> None:
        """
        调整放大镜框体尺寸（平滑动画）。

        :param delta: 边长增量
        """
        target = max(
            float(MAGNIFIER_MIN_SIZE),
            min(float(MAGNIFIER_MAX_SIZE), self._size + delta),
        )
        if abs(target - self._size) < 1e-6:
            return
        self._size = target
        self._showMagnifier = True
        self._sizeAnimation.stop()
        self._sizeAnimation.setStartValue(self._displaySize)
        self._sizeAnimation.setEndValue(target)
        self._sizeAnimation.start()

    def wheelEvent(self, event) -> None:
        """
        滚轮调整放大镜倍率（1×–8×），带平滑动画。

        :param event: 滚轮事件
        """
        delta = event.angleDelta().y()
        if not delta:
            return
        step = 0.5 if delta > 0 else -0.5
        target = max(1.0, min(8.0, self._zoom + step))
        if abs(target - self._zoom) < 1e-6:
            return
        self._zoom = target
        self._showMagnifier = True
        self._zoomAnimation.stop()
        self._zoomAnimation.setStartValue(self._displayZoom)
        self._zoomAnimation.setEndValue(target)
        self._zoomAnimation.start()
        event.accept()

    def mousePressEvent(self, event) -> None:
        """
        在放大镜框内按下开始拖动；在框外左键下一张、右键上一张。

        :param event: 鼠标事件
        """
        if self._showMagnifier and self._loupeRect().contains(event.pos()):
            self._draggingLoupe = True
            self._dragOffset = event.pos() - self._loupeRect().topLeft()
            self.setCursor(Qt.ClosedHandCursor)
            event.accept()
            return
        if event.button() == Qt.LeftButton:
            self._setIndex(1)
        elif event.button() == Qt.RightButton:
            self._setIndex(-1)
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        """
        结束放大镜拖动。

        :param event: 鼠标事件
        """
        if self._draggingLoupe:
            self._draggingLoupe = False
            self.unsetCursor()
            event.accept()
            return
        super().mouseReleaseEvent(event)
