"""
右侧预览面板：图片预览、代码高亮、音视频播放与元信息展示。

图片按控件尺寸预缩后再解码，不加载原图全尺寸；音视频由单个
`QMediaPlayer` 实例驱动，切换素材时先停止再换源，避免残留播放。
"""

from __future__ import annotations

import logging
import time
from collections import OrderedDict
from pathlib import Path

from PyQt5 import Qsci
from PyQt5.QtCore import QRect, QSize, Qt, QTimer, QUrl, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QIcon, QImage, QImageReader, QPainter, QPixmap
from PyQt5.QtMultimedia import QMediaContent, QMediaPlayer
from PyQt5.QtMultimediaWidgets import QVideoWidget
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListView,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSizePolicy,
    QSlider,
    QSplitter,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

import app.config as appConfig
from app.media.codeHighlight import createLexer
from app.models.material import Material
from app.ui import formats, styles, themeManager

logger = logging.getLogger(__name__)

PAGE_EMPTY = 0
PAGE_IMAGE = 1
PAGE_CODE = 2
PAGE_MEDIA = 3
PAGE_MISSING = 4

PLAYBACK_RATES = ("0.5", "0.75", "1.0", "1.25", "1.5", "2.0")
# 多选预览最多展示的条目数：3000 条全量建 item + 解码缩略图会卡死主线程
MULTI_PREVIEW_LIMIT = 300
# 多选预览的统一正方形缩略图边长
MULTI_THUMB_SIZE = 96
MULTI_ICON_BATCH = 12
MULTI_ICON_INTERVAL_MS = 24
POSITION_EMIT_INTERVAL_MS = 2000
KEY_SEEK_VERIFY_MS = 400
KEY_SEEK_TOLERANCE_MS = 800
SEEK_MIN_INTERVAL_MS = 80
SEEK_SETTLE_TIMEOUT_MS = 400
SEEK_SETTLE_TOLERANCE_MS = 150
LABEL_THROTTLE_MS = 80


class ImagePreview(QLabel):
    """按控件尺寸等比缩放显示图片的标签。"""

    def __init__(self, parent=None) -> None:
        """
        构造图片预览控件。

        :param parent: 父控件
        """
        super().__init__(parent)
        self.setAlignment(Qt.AlignCenter)
        self.setMinimumSize(120, 90)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self._source: Path | None = None
        self._theme = themeManager.THEME_SYSTEM

    def setTheme(self, themeName: str) -> None:
        """
        应用主题并重绘。

        :param themeName: 主题设置值
        """
        self._theme = themeName
        self._reload()

    def setSource(self, path: Path | None) -> None:
        """
        设置要显示的图片。

        :param path: 图片路径，None 表示清空
        """
        self._source = path
        self._reload()

    def resizeEvent(self, event) -> None:
        """
        控件尺寸变化时重新缩放。

        :param event: 尺寸事件
        """
        super().resizeEvent(event)
        self._reload()

    def _reload(self) -> None:
        """按当前控件尺寸重新解码并显示图片。"""
        if self._source is None:
            self.clear()
            return
        if not self._source.is_file():
            self.setText(appConfig.MISSING_LABEL)
            return

        pixmap = self._readSvg() if self._source.suffix.lower() == ".svg" else self._readRaster()
        if pixmap is None:
            self.setText("无法预览该图片")
            return
        self.setPixmap(pixmap)

    def _readRaster(self) -> QPixmap | None:
        """
        按控件尺寸预缩后读取位图。

        :return: 可显示的位图，失败返回 None
        """
        reader = QImageReader(str(self._source))
        reader.setAutoTransform(True)
        targetSize = self._getTargetSize(reader.size())
        if targetSize.isValid():
            reader.setScaledSize(targetSize)
        image = reader.read()
        if image.isNull():
            logger.warning("图片读取失败：%s", self._source)
            return None
        return self._composeOnBackdrop(image)

    def _readSvg(self) -> QPixmap | None:
        """
        通过 QSvgRenderer 渲染矢量图。

        :return: 可显示的位图，失败返回 None
        """
        from PyQt5.QtSvg import QSvgRenderer

        renderer = QSvgRenderer(str(self._source))
        if not renderer.isValid():
            return None
        defaultSize = renderer.defaultSize()
        if defaultSize.isEmpty():
            defaultSize = QSize(320, 240)
        targetSize = self._getTargetSize(defaultSize)
        canvas = QImage(targetSize, QImage.Format_ARGB32)
        canvas.fill(Qt.transparent)
        painter = QPainter(canvas)
        try:
            renderer.render(painter)
        finally:
            painter.end()
        return self._composeOnBackdrop(canvas)

    def _composeOnBackdrop(self, image: QImage) -> QPixmap:
        """
        把图像铺到主题底色上，使透明图片也能看出边界。

        :param image: 原始图像
        :return: 合成后的位图
        """
        canvas = QImage(image.size(), QImage.Format_ARGB32)
        canvas.fill(themeManager.getThumbBackdrop(self._theme))
        painter = QPainter(canvas)
        try:
            painter.drawImage(0, 0, image)
        finally:
            painter.end()
        return QPixmap.fromImage(canvas)

    def _getTargetSize(self, sourceSize: QSize) -> QSize:
        """
        计算保持比例的显示尺寸，不超过控件可用区域。

        :param sourceSize: 原始尺寸
        :return: 目标尺寸
        """
        available = self.size() - QSize(2 * styles.MARGIN_CONTROL, 2 * styles.MARGIN_CONTROL)
        width = max(1, available.width())
        height = max(1, available.height())
        if not sourceSize.isValid() or sourceSize.isEmpty():
            return QSize(width, height)
        return sourceSize.scaled(QSize(width, height), Qt.KeepAspectRatio)


class CodePreview(QWidget):
    """代码素材的只读高亮视图。"""

    def __init__(self, parent=None) -> None:
        """
        构造代码预览控件。

        :param parent: 父控件
        """
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self._editor = Qsci.QsciScintilla(self)
        self._editor.setUtf8(True)
        self._editor.setReadOnly(True)
        self._editor.setMarginType(0, Qsci.QsciScintilla.NumberMargin)
        self._editor.setMarginWidth(0, "00000")
        self._editor.setTabWidth(4)
        self._editor.setIndentationsUseTabs(False)
        self._editor.setWrapMode(Qsci.QsciScintilla.WrapNone)
        # 让横向滚动范围跟随实际最长行，内容不满时不再出现空滚动条
        self._editor.setScrollWidth(1)
        self._editor.setScrollWidthTracking(True)
        self._editor.setFont(QFont(styles.CODE_FONT_FAMILY, styles.CODE_FONT_SIZE))
        layout.addWidget(self._editor)
        self._lexer = None

    def showMaterial(self, material: Material, themeName: str) -> None:
        """
        显示代码素材。

        :param material: 代码素材
        :param themeName: 主题设置值
        """
        self._editor.setText(material.content or "")
        self._lexer = createLexer(material.language)
        self._editor.setLexer(self._lexer)
        themeManager.styleCodeEditor(self._editor, self._lexer, themeName)
        self._editor.setCursorPosition(0, 0)

    def setTheme(self, themeName: str) -> None:
        """
        按新主题重新上色。

        :param themeName: 主题设置值
        """
        themeManager.styleCodeEditor(self._editor, self._lexer, themeName)


class MediaPage(QWidget):
    """音视频播放页：视频画面、音频提示与播放控制。"""

    durationKnown = pyqtSignal(int)
    positionRemembered = pyqtSignal(int)
    playbackRateChanged = pyqtSignal(float)
    volumeChanged = pyqtSignal(int)
    playbackFailed = pyqtSignal(str)

    def __init__(self, parent=None) -> None:
        """
        构造播放页。

        :param parent: 父控件
        """
        super().__init__(parent)
        self._materialId: str | None = None
        self._pendingResumeMs = 0
        self._lastEmittedMs = 0
        self._totalMs = 0
        self._loading = False
        self._dragging = False
        self._dragWasPlaying = False
        self._dragVolume = 70
        self._seekPreview = True
        self._lastSeekAt = 0.0
        self._lastLabelAt = 0.0
        self._pendingSeekTarget: int | None = None
        self._seekInFlight = False
        self._seekTarget = 0
        self._seekStartedAt = 0.0
        self._seekCostMs = 0.0
        self._seekSettleTimer = QTimer(self)
        self._seekSettleTimer.setSingleShot(True)
        self._seekSettleTimer.timeout.connect(self._onSeekSettledTimeout)
        self._seekPumpTimer = QTimer(self)
        self._seekPumpTimer.setSingleShot(True)
        self._seekPumpTimer.timeout.connect(self._pumpSeek)

        self._videoWidget = QVideoWidget(self)
        self._videoWidget.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self._audioLabel = QLabel("", self)
        self._audioLabel.setAlignment(Qt.AlignCenter)
        self._audioLabel.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

        self._playButton = QPushButton("播放", self)
        self._playButton.setFixedWidth(60)
        self._playButton.clicked.connect(self._togglePlay)
        self._stopButton = QPushButton("停止", self)
        self._stopButton.setFixedWidth(60)
        self._stopButton.clicked.connect(self.stopPlayback)

        self._positionSlider = QSlider(Qt.Horizontal, self)
        self._positionSlider.setRange(0, 0)
        self._positionSlider.sliderPressed.connect(self._onSliderPressed)
        self._positionSlider.sliderMoved.connect(self._onSliderMoved)
        self._positionSlider.sliderReleased.connect(self._onSliderReleased)

        self._timeLabel = QLabel("00:00 / 00:00", self)
        self._timeLabel.setMinimumWidth(88)

        self._rateBox = QComboBox(self)
        for rate in PLAYBACK_RATES:
            self._rateBox.addItem(f"{rate}×", float(rate))
        self._rateBox.setCurrentIndex(PLAYBACK_RATES.index("1.0"))
        self._rateBox.currentIndexChanged.connect(self._onRateChanged)

        self._volumeSlider = QSlider(Qt.Horizontal, self)
        self._volumeSlider.setRange(0, 100)
        self._volumeSlider.setValue(70)
        self._volumeSlider.setFixedWidth(76)
        self._volumeSlider.valueChanged.connect(self._onVolumeChanged)
        self._volumeIcon = QLabel("🔈", self)

        self._player = QMediaPlayer(self, QMediaPlayer.VideoSurface)
        self._player.setVideoOutput(self._videoWidget)
        self._player.positionChanged.connect(self._onPositionChanged)
        self._player.durationChanged.connect(self._onDurationChanged)
        self._player.stateChanged.connect(self._onStateChanged)
        self._player.mediaStatusChanged.connect(self._onMediaStatusChanged)

        seekRow = QHBoxLayout()
        seekRow.setContentsMargins(styles.MARGIN_BLOCK, 0, styles.MARGIN_BLOCK, 0)
        seekRow.setSpacing(styles.MARGIN_CONTROL)
        seekRow.addWidget(self._positionSlider, 1)
        seekRow.addWidget(self._timeLabel)

        commandRow = QHBoxLayout()
        commandRow.setContentsMargins(styles.MARGIN_BLOCK, 0, styles.MARGIN_BLOCK, 0)
        commandRow.setSpacing(styles.MARGIN_CONTROL)
        commandRow.addWidget(self._playButton)
        commandRow.addWidget(self._stopButton)
        commandRow.addStretch(1)
        commandRow.addWidget(self._rateBox)
        commandRow.addWidget(self._volumeIcon)
        commandRow.addWidget(self._volumeSlider)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(styles.MARGIN_CONTROL)
        layout.addWidget(self._videoWidget, 1)
        layout.addWidget(self._audioLabel, 1)
        layout.addLayout(seekRow)
        layout.addLayout(commandRow)
        self._audioLabel.hide()

    def playFile(
        self,
        materialId: str,
        path: Path,
        isVideo: bool,
        resumeMs: int,
        playbackRate: float,
        volume: int,
    ) -> None:
        """
        载入并准备播放一个媒体文件。

        载入后不会自动开始播放，需用户点击「播放」。

        :param materialId: 素材编码
        :param path: 媒体文件路径
        :param isVideo: 是否为视频
        :param resumeMs: 续播位置，0 表示从头
        :param playbackRate: 播放倍速
        :param volume: 音量 0–100
        """
        self.stopPlayback()
        self._materialId = materialId
        self._pendingResumeMs = max(0, resumeMs)
        self._lastEmittedMs = 0
        self._totalMs = 0
        self._loading = False
        self._dragging = False
        self._lastSeekAt = 0.0
        self._lastLabelAt = 0.0
        self._pendingSeekTarget = None
        self._seekInFlight = False
        self._seekSettleTimer.stop()
        self._seekPumpTimer.stop()
        self._positionSlider.setRange(0, 0)

        self._videoWidget.setVisible(isVideo)
        self._audioLabel.setVisible(not isVideo)
        if not isVideo:
            self._audioLabel.setText("音频素材\n点击「播放」开始试听")

        self._loading = True
        try:
            index = self._rateBox.findData(float(playbackRate))
            self._rateBox.setCurrentIndex(index if index >= 0 else PLAYBACK_RATES.index("1.0"))
            self._volumeSlider.setValue(max(0, min(100, volume)))
        finally:
            self._loading = False

        self._player.setPlaybackRate(playbackRate)
        self._player.setVolume(volume)
        self._player.setMedia(QMediaContent(QUrl.fromLocalFile(str(path))))

    def stopPlayback(self) -> None:
        """停止播放并释放当前媒体。"""
        self._rememberPosition()
        self._dragging = False
        self._pendingSeekTarget = None
        self._seekInFlight = False
        self._seekSettleTimer.stop()
        self._seekPumpTimer.stop()
        if self._player.state() != QMediaPlayer.StoppedState:
            self._player.stop()
        self._materialId = None
        self._player.setMedia(QMediaContent())
        self._positionSlider.setRange(0, 0)
        self._timeLabel.setText("00:00 / 00:00")

    def togglePlayback(self) -> None:
        """在播放与暂停之间切换。"""
        self._togglePlay()

    def restart(self) -> None:
        """从头播放。"""
        self._player.setPosition(0)
        self._lastEmittedMs = 0
        self._player.play()

    def setPlaybackRate(self, rate: float) -> None:
        """
        设置播放倍速（菜单切换时调用）。

        :param rate: 倍速
        """
        index = self._rateBox.findData(float(rate))
        if index >= 0:
            self._rateBox.setCurrentIndex(index)


    def setSeekPreviewEnabled(self, enabled: bool) -> None:
        """
        开关「拖动时实时预览」。

        :param enabled: 是否启用
        """
        self._seekPreview = bool(enabled)
        if not self._seekPreview:
            self._pendingSeekTarget = None
            self._seekPumpTimer.stop()

    def getCurrentPosition(self) -> int:
        """
        返回当前播放位置。

        :return: 毫秒
        """
        return int(self._player.position())

    def hasMedia(self) -> bool:
        """
        判断是否已载入媒体。

        :return: 已载入返回 True
        """
        return self._materialId is not None

    def setTheme(self, themeName: str) -> None:
        """
        应用主题到音频提示文字。

        :param themeName: 主题设置值
        """
        colors = themeManager.getColors(themeName)
        self._audioLabel.setStyleSheet(f"color: {colors['subText']};")

    def _togglePlay(self) -> None:
        """切换播放状态。"""
        if self._player.state() == QMediaPlayer.PlayingState:
            self._player.pause()
        else:
            self._player.play()

    def _onSliderPressed(self) -> None:
        """
        开始拖动：进入拖动态、静音、必要时启动播放以驱动解码。

        画面要跟着滑块走，就必须让解码器持续出帧；但播放会出声音，
        连续 seek 的音频会碎成断点。因此拖动期间静音，松手恢复。
        """
        self._dragging = True
        self._dragWasPlaying = self._player.state() == QMediaPlayer.PlayingState
        currentVolume = int(self._player.volume())
        # 上一次拖动若被异常中断（切素材、媒体结束），音量可能仍是 0；
        # 直接记录 0 会让松手后变成静音，用户会以为音量坏了。
        self._dragVolume = currentVolume if currentVolume > 0 else self._defaultVolume
        self._pendingSeekTarget = None
        self._seekInFlight = False
        self._seekCostMs = 0.0
        self._lastSeekAt = 0.0
        self._lastLabelAt = 0.0
        self._seekSettleTimer.stop()
        self._seekPumpTimer.stop()
        if self._seekPreview and not self._dragWasPlaying:
            self._player.play()
        self._player.setVolume(0)

    def _onSliderMoved(self, position: int) -> None:
        """
        拖动过程中请求跳转，由 `_pumpSeek` 决定何时真正发出。

        关键约束：**同一时刻只允许一个 seek 在飞行中**。
        `setPosition` 是异步的，连续调用会在后端排队，每个都要完整重建
        解码位置；慢机器或大视频上单次就要上百毫秒，排队会让画面越来越
        滞后于滑块，松手后还要把积压的请求一个个消化完——这就是「拖动
        极其卡顿」的成因。

        因此这里只记录最新目标，落地后才发下一个；间隔按实测耗时自适应，
        慢机器自动降帧，但不堆积。

        :param position: 目标位置毫秒
        """
        self._pendingSeekTarget = max(0, min(int(position), self._totalMs))
        self._updateTimeLabel(self._pendingSeekTarget)
        if self._seekPreview:
            self._pumpSeek()

    def _updateTimeLabel(self, position: int) -> None:
        """
        更新时间标签，按 `LABEL_THROTTLE_MS` 节流。

        真实鼠标拖动每秒可触发上百次 `sliderMoved`，每次都重排文本
        会白白占掉主线程时间。

        :param position: 目标位置毫秒
        """
        now = time.monotonic()
        if (now - self._lastLabelAt) * 1000 < LABEL_THROTTLE_MS:
            return
        self._lastLabelAt = now
        self._timeLabel.setText(
            f"{formats.formatDuration(position)} / {formats.formatDuration(self._totalMs)}"
        )

    def _pumpSeek(self) -> None:
        """在没有 seek 在飞行时，按自适应间隔发出最新目标。"""
        if self._seekInFlight or self._pendingSeekTarget is None:
            return
        now = time.monotonic()
        # 系数取 1.25 而非 1.0：留出余量，避免上一次 seek 刚落地就立刻发下一次，
        # 让后端一直处于重建解码位置的状态。慢机器上自动降到 3–4 帧/秒，
        # 但每一帧都是新鲜的，观感比「高频请求 + 画面滞后」好得多。
        interval = max(SEEK_MIN_INTERVAL_MS, self._seekCostMs * 1.25)
        elapsed = (now - self._lastSeekAt) * 1000
        if self._lastSeekAt and elapsed < interval:
            self._seekPumpTimer.start(max(1, int(interval - elapsed) + 1))
            return

        target = self._pendingSeekTarget
        self._pendingSeekTarget = None
        self._seekInFlight = True
        self._seekTarget = target
        self._seekStartedAt = now
        self._lastSeekAt = now
        self._player.setPosition(target)
        self._seekSettleTimer.start(SEEK_SETTLE_TIMEOUT_MS)

    def _settleSeek(self, reached: bool) -> None:
        """
        结束当前这次 seek，并记录耗时用于自适应节流。

        :param reached: 是否由位置回调确认到达
        """
        if not self._seekInFlight:
            return
        self._seekInFlight = False
        self._seekSettleTimer.stop()
        cost = (time.monotonic() - self._seekStartedAt) * 1000
        if not reached:
            cost = max(cost, SEEK_SETTLE_TIMEOUT_MS)
        if self._seekCostMs <= 0:
            self._seekCostMs = cost
        else:
            self._seekCostMs = self._seekCostMs * 0.6 + cost * 0.4
        self._pumpSeek()

    def _onSeekSettledTimeout(self) -> None:
        """兜底：后端没有回报位置时强制放行，避免拖动态卡死。"""
        if self._seekInFlight:
            logger.debug("seek 未在 %dms 内落地，强制放行", SEEK_SETTLE_TIMEOUT_MS)
            self._settleSeek(reached=False)

    def _onSliderReleased(self) -> None:
        """松手时落到精确位置、恢复音量与原始播放状态。"""
        self._dragging = False
        self._pendingSeekTarget = None
        self._seekInFlight = False
        self._seekSettleTimer.stop()
        self._seekPumpTimer.stop()

        target = int(self._positionSlider.value())
        self._player.setPosition(target)
        self._lastEmittedMs = target
        self._player.setVolume(self._dragVolume)
        if not self._dragWasPlaying:
            self._player.pause()
        QTimer.singleShot(KEY_SEEK_VERIFY_MS, lambda: self._verifySeek(target))

    def _verifySeek(self, target: int) -> None:
        """
        校验一次 seek 是否生效，未生效则重试一次。

        部分解码器在暂停状态下首次 seek 会静默失败，表现为画面不动但
        时间标签已跳转。这里做一次兜底重试。

        :param target: 期望位置毫秒
        """
        if self._materialId is None or self._dragging or self._totalMs <= 0:
            return
        actual = int(self._player.position())
        if abs(actual - target) > KEY_SEEK_TOLERANCE_MS:
            logger.debug("seek 未生效，重试：目标 %d，当前 %d", target, actual)
            self._player.setPosition(target)

    def _onPositionChanged(self, position: int) -> None:
        """
        更新进度显示并在固定间隔回报位置。

        :param position: 当前毫秒
        """
        if self._dragging:
            if (
                self._seekInFlight
                and abs(position - self._seekTarget) <= SEEK_SETTLE_TOLERANCE_MS
            ):
                self._settleSeek(reached=True)
            return
        self._positionSlider.setValue(position)
        self._timeLabel.setText(
            f"{formats.formatDuration(position)} / {formats.formatDuration(self._totalMs)}"
        )
        if abs(position - self._lastEmittedMs) >= POSITION_EMIT_INTERVAL_MS:
            self._lastEmittedMs = position
            self._rememberPosition()

    def _onDurationChanged(self, duration: int) -> None:
        """
        更新时长与进度条范围。

        :param duration: 毫秒时长
        """
        self._totalMs = max(0, duration)
        self._positionSlider.setRange(0, self._totalMs)
        if self._materialId and self._totalMs > 0:
            self.durationKnown.emit(self._totalMs)
        if self._pendingResumeMs and self._totalMs > 0:
            resume = self._pendingResumeMs
            self._pendingResumeMs = 0
            if 5000 < resume < self._totalMs - 5000:
                self._player.setPosition(resume)

    def _onStateChanged(self, state) -> None:
        """
        同步播放按钮文案。

        拖动期间会临时启动播放来驱动解码，此时不应把按钮改成「暂停」，
        否则用户会以为已经在播放。

        :param state: 播放器状态
        """
        if self._dragging:
            return
        self._playButton.setText("暂停" if state == QMediaPlayer.PlayingState else "播放")

    def _onMediaStatusChanged(self, status) -> None:
        """
        处理无法解码的媒体，给出降级提示。

        :param status: 媒体状态
        """
        if status == QMediaPlayer.InvalidMedia:
            logger.warning("媒体无法播放：%s", self._materialId)
            self.playbackFailed.emit("当前系统缺少该格式的解码器，无法内置播放。")

    def _onRateChanged(self) -> None:
        """切换播放倍速。"""
        if self._loading:
            return
        rate = float(self._rateBox.currentData() or 1.0)
        self._player.setPlaybackRate(rate)
        self.playbackRateChanged.emit(rate)

    def _onVolumeChanged(self, value: int) -> None:
        """
        调整音量。

        :param value: 0–100
        """
        if self._loading:
            return
        self._player.setVolume(value)
        self.volumeChanged.emit(value)

    def _rememberPosition(self) -> None:
        """把当前播放位置回报给上层，用于续播记忆。"""
        if self._materialId is None:
            return
        position = int(self._player.position())
        if position > 0:
            self.positionRemembered.emit(position)


class PreviewPanel(QWidget):
    """右侧预览与元信息面板。"""

    ratingChanged = pyqtSignal(str, int)
    copyRequested = pyqtSignal(str)
    copyFileRequested = pyqtSignal(str)
    revealRequested = pyqtSignal(str)
    coverRequested = pyqtSignal(str, int)
    durationKnown = pyqtSignal(str, int)
    positionRemembered = pyqtSignal(str, int)
    playbackRateChanged = pyqtSignal(float)
    volumeChanged = pyqtSignal(int)
    openExternalRequested = pyqtSignal(str)

    def __init__(self, themeName: str, parent=None) -> None:
        """
        构造预览面板。

        :param themeName: 初始主题设置值
        :param parent: 父控件
        """
        super().__init__(parent)
        # 点击预览区即可获得焦点：空格在预览区是「播放」，在主窗口里
        # 按焦点分流需要能判断焦点是否落在预览面板内。
        self.setFocusPolicy(Qt.ClickFocus)
        self._theme = themeName
        self._material: Material | None = None
        self._libraryRoot: Path | None = None
        self._material = None
        self._currentRating = 0
        # EXIF 解析要打开原图（一张 6MB 的 PNG 约 100ms），做个很小的
        # 结果缓存即可覆盖「来回切换同一批图」的场景；键用 id + 大小 + 时间
        self._exifCache: "OrderedDict[str, str]" = OrderedDict()
        self._multiIconQueue: list = []
        self._multiQueueIndex = 0
        self._multiIconTimer = QTimer(self)
        self._multiIconTimer.setInterval(MULTI_ICON_INTERVAL_MS)
        self._multiIconTimer.timeout.connect(self._fillMultiIcons)
        self._defaultRate = 1.0
        self._defaultVolume = 70

        self._stack = QStackedWidget(self)
        self._stack.addWidget(self._buildHintPage("在左侧选择一项以查看预览"))
        self._imagePage = ImagePreview(self)
        self._stack.addWidget(self._imagePage)
        self._codePage = CodePreview(self)
        self._stack.addWidget(self._codePage)
        self._mediaPage = MediaPage(self)
        self._stack.addWidget(self._mediaPage)
        self._missingPage = self._buildHintPage(appConfig.MISSING_LABEL)
        self._stack.addWidget(self._missingPage)
        self._multiPage = self._buildMultiSelectionPage()
        self._stack.addWidget(self._multiPage)

        self._mediaPage.durationKnown.connect(self._onDurationKnown)
        self._mediaPage.positionRemembered.connect(self._onPositionRemembered)
        self._mediaPage.playbackRateChanged.connect(self.playbackRateChanged)
        self._mediaPage.volumeChanged.connect(self.volumeChanged)
        self._mediaPage.playbackFailed.connect(self._onPlaybackFailed)

        self._infoForm = QFormLayout()
        self._infoForm.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self._infoForm.setContentsMargins(
            styles.MARGIN_BLOCK, styles.MARGIN_CONTROL,
            styles.MARGIN_BLOCK, styles.MARGIN_CONTROL,
        )
        self._nameLabel = self._buildValueLabel()
        self._kindLabel = self._buildValueLabel()
        self._sizeLabel = self._buildValueLabel()
        self._categoryLabel = self._buildValueLabel()
        self._tagLabel = self._buildValueLabel()
        self._noteLabel = self._buildValueLabel()
        self._exifLabel = self._buildValueLabel()
        self._sourceLabel = self._buildValueLabel()
        self._authorLabel = self._buildValueLabel()
        self._infoForm.addRow("名称", self._nameLabel)
        self._infoForm.addRow("类型", self._kindLabel)
        self._infoForm.addRow("大小", self._sizeLabel)
        self._infoForm.addRow("分类", self._categoryLabel)
        self._infoForm.addRow("标签", self._tagLabel)
        self._infoForm.addRow("评分", self._buildRatingWidget())
        self._infoForm.addRow("来源", self._sourceLabel)
        self._infoForm.addRow("作者", self._authorLabel)
        # 拍摄信息最长，且 QFormLayout 不会为字段行计算换行高度，
        # 因此不放进表单行，改为表单下方的整宽标签（允许换行）。
        self._exifLabel.setWordWrap(True)
        self._exifLabel.setTextFormat(Qt.PlainText)
        self._exifLabel.setContentsMargins(
            styles.MARGIN_BLOCK, 0, styles.MARGIN_BLOCK, 0
        )
        self._infoForm.addRow("备注", self._noteLabel)

        self._copyButton = QPushButton("复制", self)
        self._copyButton.clicked.connect(self._emitCopy)
        self._copyFileButton = QPushButton("复制文件", self)
        self._copyFileButton.clicked.connect(self._emitCopyFile)
        self._revealButton = QPushButton("定位", self)
        self._revealButton.clicked.connect(self._emitReveal)
        self._coverButton = QPushButton("设为封面", self)
        self._coverButton.clicked.connect(self._emitCover)
        self._externalButton = QPushButton("用系统播放器打开", self)
        self._externalButton.clicked.connect(self._emitOpenExternal)

        buttonRow = QHBoxLayout()
        buttonRow.setContentsMargins(styles.MARGIN_BLOCK, 0, styles.MARGIN_BLOCK, 0)
        buttonRow.addWidget(self._copyButton)
        buttonRow.addWidget(self._copyFileButton)
        buttonRow.addWidget(self._revealButton)
        buttonRow.addStretch(1)
        buttonRow.addWidget(self._externalButton)
        buttonRow.addWidget(self._coverButton)

        line = QFrame(self)
        line.setFrameShape(QFrame.HLine)
        line.setFrameShadow(QFrame.Sunken)

        # 信息区做成可拖动调整高度的下半区：把「信息表单 + 按钮行」装进容器，
        # 与上方预览区一起放进垂直 QSplitter，用户可自行决定预览与信息各占多少。
        infoPanel = QWidget(self)
        infoLayout = QVBoxLayout(infoPanel)
        infoLayout.setContentsMargins(0, 0, 0, 0)
        infoLayout.setSpacing(styles.MARGIN_CONTROL)
        infoLayout.addWidget(line)
        infoLayout.addLayout(self._infoForm)
        infoLayout.addWidget(self._exifLabel)
        infoLayout.addLayout(buttonRow)

        self._splitter = QSplitter(Qt.Vertical, self)
        self._splitter.setChildrenCollapsible(False)
        self._splitter.setHandleWidth(4)
        self._splitter.addWidget(self._stack)
        self._splitter.addWidget(infoPanel)
        self._splitter.setStretchFactor(0, 3)
        self._splitter.setStretchFactor(1, 1)
        self._splitter.setSizes([420, 300])

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._splitter)

        self._setButtonsEnabled(False)

    def getSplitSizes(self) -> list[int]:
        """
        返回预览区与信息区的当前高度分配。

        :return: [预览高度, 信息区高度]
        """
        return list(self._splitter.sizes())

    def setSplitSizes(self, sizes: list[int]) -> None:
        """
        恢复预览区与信息区的高度分配。

        :param sizes: [预览高度, 信息区高度]；长度不为 2 时忽略
        """
        if isinstance(sizes, list) and len(sizes) == 2:
            try:
                self._splitter.setSizes([max(0, int(value)) for value in sizes])
            except (TypeError, ValueError):
                pass

    def _buildRatingWidget(self) -> QWidget:
        """
        构造可点击的五星评分控件。

        点第 n 颗设为 n 星；再点当前最后一颗则清零。

        :return: 评分控件
        """
        self._ratingWidget = QWidget(self)
        row = QHBoxLayout(self._ratingWidget)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(2)
        self._ratingButtons: list[QToolButton] = []
        for starIndex in range(5):
            button = QToolButton(self._ratingWidget)
            button.setText("★")
            button.setCheckable(True)
            button.setAutoRaise(True)
            button.setFixedSize(22, 22)
            button.setCursor(Qt.PointingHandCursor)
            button.setToolTip(f"设为 {starIndex + 1} 星")
            button.clicked.connect(
                lambda _checked=False, value=starIndex + 1: self._onStarClicked(value)
            )
            row.addWidget(button)
            self._ratingButtons.append(button)
        row.addStretch(1)
        return self._ratingWidget

    def _onStarClicked(self, value: int) -> None:
        """
        处理点击星形按钮。

        :param value: 点击的星级（1–5）
        """
        material = getattr(self, "_material", None)
        if material is None:
            # 未选择素材时评分无意义：直接还原显示，不发信号
            self._setRatingDisplay(0)
            return
        current = self._currentRating
        newRating = 0 if value == current else value
        self._setRatingDisplay(newRating)
        self.ratingChanged.emit(material.id, newRating)

    def _setRatingDisplay(self, rating: int) -> None:
        """
        更新星形按钮的显示状态。

        :param rating: 0–5
        """
        self._currentRating = rating
        for index, button in enumerate(self._ratingButtons):
            button.setChecked(index < rating)

    def _buildMultiSelectionPage(self) -> QWidget:
        """
        构造多选预览页：横排缩略图条 + 数量说明。

        :return: 页面控件
        """
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(
            styles.MARGIN_BLOCK, styles.MARGIN_BLOCK,
            styles.MARGIN_BLOCK, styles.MARGIN_BLOCK,
        )
        self._multiCountLabel = QLabel(page)
        self._multiCountLabel.setAlignment(Qt.AlignCenter)
        self._multiCountLabel.setWordWrap(True)
        layout.addWidget(self._multiCountLabel)
        self._multiList = QListWidget(page)
        self._multiList.setViewMode(QListView.IconMode)
        self._multiList.setFlow(QListView.LeftToRight)
        self._multiList.setWrapping(True)
        self._multiList.setResizeMode(QListView.Adjust)
        self._multiList.setSelectionMode(QAbstractItemView.NoSelection)
        self._multiList.setFrameShape(QFrame.NoFrame)
        # 正方形格子：图标与格同尺寸。此前只设了 iconSize(96×72) 没设
        # gridSize，条目尺寸由默认 sizeHint 决定、比图标小，300 项会叠在一起。
        self._multiList.setIconSize(QSize(MULTI_THUMB_SIZE, MULTI_THUMB_SIZE))
        self._multiList.setGridSize(
            QSize(MULTI_THUMB_SIZE + 10, MULTI_THUMB_SIZE + 10)
        )
        self._multiList.setUniformItemSizes(True)
        self._multiList.setWordWrap(False)
        self._multiList.setTextElideMode(Qt.ElideNone)
        self._multiList.setSpacing(6)
        self._multiList.setContextMenuPolicy(Qt.NoContextMenu)
        layout.addWidget(self._multiList, 1)
        return page

    def showMultipleSelection(self, materials: list, themeName: str = "") -> None:
        """
        展示多选状态：缩略图条与数量说明。

        大库全选（数千条）时**绝不**同步构建全部条目：仅展示前
        `MULTI_PREVIEW_LIMIT` 项，缩略图由定时器分批解码填充，
        否则光是解码几千张缩略图就会让主线程卡死数十秒。

        :param materials: 选中的素材列表
        :param themeName: 主题设置值（保留参数以备深色渲染）
        """
        self._mediaPage.stopPlayback()
        self._stack.setCurrentWidget(self._multiPage)
        total = len(materials)
        shown = materials[:MULTI_PREVIEW_LIMIT]
        label = f"已选择 {total} 项"
        if total > MULTI_PREVIEW_LIMIT:
            label += f"（仅展示前 {MULTI_PREVIEW_LIMIT} 项）"
        self._multiCountLabel.setText(label)
        self._resetInfo()
        self._setRatingDisplay(0)
        self._multiList.clear()
        self._multiIconQueue = list(shown)
        self._multiQueueIndex = 0
        # 显式给每个条目定尺寸：开了 uniformItemSizes 时 Qt 会拿「第一个
        # 条目」的 sizeHint 当所有条目尺寸，而此刻图标还没填（分批加载），
        # 空图标的 sizeHint 很小，会把后面所有图标都压成指甲盖大小。
        itemSize = QSize(MULTI_THUMB_SIZE + 10, MULTI_THUMB_SIZE + 10)
        for _material in shown:
            item = QListWidgetItem("")
            item.setSizeHint(itemSize)
            self._multiList.addItem(item)
        self._setButtonsEnabled(False)
        if not self._multiIconTimer.isActive():
            self._multiIconTimer.start()

    def _fillMultiIcons(self) -> None:
        """定时器槽：分批填充多选缩略图，避免一次性解码阻塞界面。"""
        if self._multiQueueIndex >= len(self._multiIconQueue):
            self._multiIconTimer.stop()
            return
        end = min(self._multiQueueIndex + MULTI_ICON_BATCH, len(self._multiIconQueue))
        for position in range(self._multiQueueIndex, end):
            material = self._multiIconQueue[position]
            item = self._multiList.item(position)
            if item is None:
                continue
            icon = self._materialIcon(material)
            if icon is not None:
                item.setIcon(icon)
        self._multiQueueIndex = end
        if self._multiQueueIndex >= len(self._multiIconQueue):
            self._multiIconTimer.stop()

    def _materialIcon(self, material: Material) -> QIcon:
        """
        取素材的多选预览图标：**正方形画布**，原图等比装入并居中。

        多选条目不再显示名称，也不保留原始宽高比——统一成正方形，
        横图竖图混排时才不会高低不齐。

        :param material: 素材
        :return: 图标
        """
        size = MULTI_THUMB_SIZE
        canvas = QPixmap(size, size)
        canvas.fill(QColor(themeManager.getColors(self._theme)["thumbBackdrop"]))

        thumbName = getattr(material, "thumb", None)
        libraryRoot = getattr(self, "_libraryRoot", None)
        source = None
        if thumbName and libraryRoot:
            thumbPath = Path(libraryRoot) / thumbName
            if thumbPath.exists():
                source = QPixmap(str(thumbPath))
        painter = QPainter(canvas)
        try:
            if source is not None and not source.isNull():
                # 等比放大到覆盖正方形，再居中裁剪——既不变形又填满格子
                scaled = source.scaled(
                    size, size, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation
                )
                sourceX = max(0, (scaled.width() - size) // 2)
                sourceY = max(0, (scaled.height() - size) // 2)
                painter.drawPixmap(
                    QRect(0, 0, size, size), scaled,
                    QRect(sourceX, sourceY, size, size),
                )
            else:
                glyphs = {
                    appConfig.KIND_VIDEO: "▶",
                    appConfig.KIND_AUDIO: "♪",
                    appConfig.KIND_CODE: "</>",
                }
                painter.setPen(QColor(themeManager.getColors(self._theme)["subText"]))
                glyphFont = QFont(self.font())
                glyphFont.setPointSize(max(12, size // 4))
                painter.setFont(glyphFont)
                painter.drawText(canvas.rect(), Qt.AlignCenter,
                                 glyphs.get(material.kind, "🖼"))
        finally:
            painter.end()
        return QIcon(canvas)

    def _buildHintPage(self, text: str) -> QWidget:
        """
        构造一个居中的提示页。

        :param text: 提示文本
        :return: 页面控件
        """
        page = QWidget(self)
        pageLayout = QVBoxLayout(page)
        label = QLabel(text, page)
        label.setAlignment(Qt.AlignCenter)
        label.setWordWrap(True)
        pageLayout.addWidget(label)
        return page

    def _buildValueLabel(self) -> QLabel:
        """
        构造元信息取值标签。

        :return: 标签控件
        """
        label = QLabel("—", self)
        label.setWordWrap(True)
        label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        return label

    def setTheme(self, themeName: str) -> None:
        """
        应用主题。

        :param themeName: 主题设置值
        """
        self._theme = themeName
        self._imagePage.setTheme(themeName)
        self._codePage.setTheme(themeName)
        self._mediaPage.setTheme(themeName)

    def mousePressEvent(self, event) -> None:
        """
        点击预览面板时获取焦点（空格分流依赖它）。

        :param event: 鼠标事件
        """
        self.setFocus(Qt.MouseFocusReason)
        super().mousePressEvent(event)


    def setLibraryRoot(self, libraryRoot: Path) -> None:
        """
        设置库根目录，用于解析素材文件路径。

        :param libraryRoot: 库根目录
        """
        self._libraryRoot = Path(libraryRoot)

    def setSeekPreviewEnabled(self, enabled: bool) -> None:
        """
        开关「拖动时实时预览」。

        部分显卡驱动在频繁 seek 时渲染管线会卡顿，关掉后退回
        「拖动只更新时间、松手才跳转」的保守行为。

        :param enabled: 是否启用拖动预览
        """
        self._mediaPage.setSeekPreviewEnabled(enabled)

    def setPlaybackRate(self, rate: float) -> None:
        """
        设置播放倍速（菜单切换时调用）。

        :param rate: 倍速
        """
        self._mediaPage.setPlaybackRate(rate)

    def setPlaybackDefaults(self, playbackRate: float, volume: int) -> None:
        """
        设置播放倍速与音量的默认值。

        :param playbackRate: 倍速
        :param volume: 音量 0–100
        """
        self._defaultRate = playbackRate
        self._defaultVolume = volume

    def showMaterial(self, material: Material | None, resumeMs: int = 0) -> None:
        """
        展示一条素材。

        :param material: 素材对象，None 表示清空
        :param resumeMs: 音视频续播位置，0 表示从头
        """
        self._mediaPage.stopPlayback()
        self._material = material
        if material is None:
            self._stack.setCurrentIndex(PAGE_EMPTY)
            self._resetInfo()
            self._setButtonsEnabled(False)
            return

        self._updateInfo(material)
        self._setButtonsEnabled(True)

        if material.missing:
            self._stack.setCurrentIndex(PAGE_MISSING)
            self._copyButton.setEnabled(False)
            self._copyFileButton.setEnabled(False)
            self._coverButton.setVisible(False)
            self._externalButton.setVisible(False)
            return

        if material.kind == appConfig.KIND_IMAGE:
            self._imagePage.setSource(self._resolveFile(material.file))
            self._stack.setCurrentIndex(PAGE_IMAGE)
            self._copyFileButton.setEnabled(True)
            self._coverButton.setVisible(False)
            self._externalButton.setVisible(False)
        elif material.kind == appConfig.KIND_CODE:
            self._codePage.showMaterial(material, self._theme)
            self._stack.setCurrentIndex(PAGE_CODE)
            self._copyFileButton.setEnabled(False)
            self._coverButton.setVisible(False)
            self._externalButton.setVisible(False)
        else:
            source = self._resolveFile(material.file)
            isVideo = material.kind == appConfig.KIND_VIDEO
            if source is None:
                self._stack.setCurrentIndex(PAGE_MISSING)
                return
            self._stack.setCurrentIndex(PAGE_MEDIA)
            self._mediaPage.playFile(
                materialId=material.id,
                path=source,
                isVideo=isVideo,
                resumeMs=resumeMs,
                playbackRate=self._defaultRate,
                volume=self._defaultVolume,
            )
            self._copyFileButton.setEnabled(True)
            self._coverButton.setVisible(isVideo)
            self._externalButton.setVisible(True)

    def clear(self) -> None:
        """清空预览。"""
        self.showMaterial(None)

    def stopPlayback(self) -> None:
        """停止播放（菜单「播放 → 停止」入口）。"""
        self._mediaPage.stopPlayback()


    def togglePlayback(self) -> None:
        """播放 / 暂停当前音视频。"""
        if self._stack.currentIndex() == PAGE_MEDIA:
            self._mediaPage.togglePlayback()

    def restartPlayback(self) -> None:
        """从头播放当前音视频。"""
        if self._stack.currentIndex() == PAGE_MEDIA:
            self._mediaPage.restart()

    def hasPlayableMedia(self) -> bool:
        """
        判断当前是否载入了可播放的媒体。

        :return: 可播放返回 True
        """
        return self._stack.currentIndex() == PAGE_MEDIA and self._mediaPage.hasMedia()

    def getCurrentPosition(self) -> int:
        """
        返回当前播放位置。

        :return: 毫秒
        """
        return self._mediaPage.getCurrentPosition()

    def _resolveFile(self, fileName: str | None) -> Path | None:
        """
        把库内文件名解析为完整路径。

        :param fileName: 库内文件名
        :return: 完整路径，参数为空时返回 None
        """
        if not fileName or self._libraryRoot is None:
            return None
        return self._libraryRoot / fileName

    def _resetInfo(self) -> None:
        """把元信息恢复为占位值。"""
        for label in (
            self._nameLabel,
            self._kindLabel,
            self._sizeLabel,
            self._categoryLabel,
            self._tagLabel,
            self._sourceLabel,
            self._authorLabel,
            self._noteLabel,
        ):
            label.setText("—")

    def _updateInfo(self, material: Material) -> None:
        """
        刷新元信息区。

        :param material: 素材
        """
        self._nameLabel.setText(material.name)
        detailParts = [material.getKindLabel()]
        if material.width and material.height:
            detailParts.append(formats.formatDimension(material.width, material.height))
        if material.durationMs:
            detailParts.append(formats.formatDuration(material.durationMs))
        self._kindLabel.setText(" · ".join(detailParts))

        sizeParts = [formats.formatSize(material.sizeBytes)]
        sizeParts.append(f"入库 {formats.formatTimestamp(material.createdAt)}")
        if material.useCount:
            sizeParts.append(f"取用 {material.useCount} 次")
        self._sizeLabel.setText(" · ".join(sizeParts))

        self._categoryLabel.setText(material.getCategoryText())
        self._tagLabel.setText("、".join(material.tags) if material.tags else "—")
        self._setRatingDisplay(int(material.rating or 0))
        self._sourceLabel.setText(material.source or "—")
        self._authorLabel.setText(material.author or "—")
        self._noteLabel.setText(material.note or "—")
        exifText = self._describeExif(material)
        hasExif = exifText != "—"
        self._exifLabel.setText(f"拍摄：{exifText}" if hasExif else "")
        # 没有拍摄信息就整行隐藏，避免图标/网络图下面挂一行「—」占位置
        self._setExifRowVisible(hasExif)

    def _setExifRowVisible(self, visible: bool) -> None:
        """
        显示或隐藏「拍摄」整行（标签 + 值）。

        :param visible: 是否显示
        """
        self._exifLabel.setVisible(visible)

    def _describeExif(self, material: Material) -> str:
        """
        读取并格式化 EXIF 关键字段（拍摄时间、相机、光圈、快门、ISO）。

        按需读取：只在选中图片时读一次，不写入索引、不缓存——
        3000 张图若全量解析会让导入与启动都变慢，而用户通常只看当前这一张。

        :param material: 素材
        :return: 形如「2026-11-20 14:32 · NIKON Z6 · f/2.8 · 1/250s · ISO 400」的文本
        """
        if material.kind != appConfig.KIND_IMAGE or not material.file:
            return "—"
        cacheKey = f"{material.id}:{material.sizeBytes}:{material.updatedAt}"
        cached = self._exifCache.get(cacheKey)
        if cached is not None:
            self._exifCache.move_to_end(cacheKey)
            return cached
        text = self._readExifText(material)
        self._exifCache[cacheKey] = text
        while len(self._exifCache) > 32:
            self._exifCache.popitem(last=False)
        return text

    def _readExifText(self, material: Material) -> str:
        """
        真正解析 EXIF 并格式化为一行文本。

        :param material: 图片素材
        :return: 文本；无 EXIF 时返回「—」
        """
        if self._libraryRoot is None:
            return "—"
        path = Path(self._libraryRoot) / material.file
        if not path.is_file():
            return "—"
        try:
            from PIL import Image

            with Image.open(path) as image:
                raw = image.getexif()
                if not raw:
                    return "—"
                # 拍摄参数可能在主 IFD，也可能在 Exif 子 IFD（0x8769）里；
                # 两者合并查，避免因写入方式不同而读不到。
                exif = dict(raw)
                try:
                    exif.update(dict(raw.get_ifd(0x8769)))
                except (AttributeError, KeyError, ValueError):
                    pass
        except (OSError, ValueError, AttributeError):
            return "—"

        parts: list[str] = []
        shotAt = exif.get(0x9003) or exif.get(0x0132)
        if shotAt:
            parts.append(str(shotAt).replace(":", "-", 2)[:16])
        camera = " ".join(
            str(item) for item in (raw.get(0x010F), raw.get(0x0110)) if item
        )
        if camera:
            parts.append(camera.strip())
        try:
            fNumber = exif.get(0x829D)
            if fNumber:
                parts.append(f"f/{float(fNumber):.1f}")
        except (TypeError, ValueError):
            pass
        try:
            exposure = exif.get(0x829A)
            if exposure:
                value = float(exposure)
                parts.append(f"1/{round(1 / value)}s" if value and value < 1 else f"{value:g}s")
        except (TypeError, ValueError, ZeroDivisionError):
            pass
        iso = exif.get(0x8827)
        if iso:
            parts.append(f"ISO {iso}")
        return " · ".join(parts) if parts else "—"

    def _setButtonsEnabled(self, enabled: bool) -> None:
        """
        统一设置按钮可用状态。

        :param enabled: 是否可用
        """
        self._copyButton.setEnabled(enabled)
        self._copyFileButton.setEnabled(enabled)
        self._revealButton.setEnabled(enabled)
        self._coverButton.setEnabled(enabled)
        self._externalButton.setEnabled(enabled)
        for button in getattr(self, "_ratingButtons", []):
            button.setEnabled(enabled)

    def _emitCopy(self) -> None:
        """发出复制请求。"""
        if self._material is not None:
            self.copyRequested.emit(self._material.id)

    def _emitCopyFile(self) -> None:
        """发出复制文件请求。"""
        if self._material is not None:
            self.copyFileRequested.emit(self._material.id)

    def _emitReveal(self) -> None:
        """发出定位请求。"""
        if self._material is not None:
            self.revealRequested.emit(self._material.id)

    def _emitCover(self) -> None:
        """发出设为封面请求，携带当前播放位置。"""
        if self._material is not None:
            self.coverRequested.emit(self._material.id, self._mediaPage.getCurrentPosition())

    def _emitOpenExternal(self) -> None:
        """发出「用系统播放器打开」请求。"""
        if self._material is not None:
            self.openExternalRequested.emit(self._material.id)

    def _onDurationKnown(self, durationMs: int) -> None:
        """
        转发时长回写请求。

        :param durationMs: 毫秒时长
        """
        if self._material is not None:
            self.durationKnown.emit(self._material.id, durationMs)

    def _onPositionRemembered(self, positionMs: int) -> None:
        """
        转发播放位置记忆请求。

        :param positionMs: 毫秒位置
        """
        if self._material is not None:
            self.positionRemembered.emit(self._material.id, positionMs)

    def _onPlaybackFailed(self, message: str) -> None:
        """
        播放失败时给出降级提示。

        :param message: 提示文本
        """
        self._noteLabel.setText(message)
        self._exifLabel.setText("")
        self._setExifRowVisible(False)
