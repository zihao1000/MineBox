"""
首选项对话框。

只负责收集与校验设置项，不直接改配置、不改素材库；
真正的落在由主窗口的 `_applyPreferences` 完成，便于「应用」与「取消」都走同一条路径。
"""

from __future__ import annotations

from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSlider,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

import app.config as appConfig
from app.ui import formats, styles

THEME_OPTIONS = (
    ("跟随系统", "system"),
    ("浅色", "light"),
    ("深色", "dark"),
)

THUMB_OPTIONS = (
    ("小 120", 120),
    ("中 160", 160),
    ("大 200", 200),
)

SIZE_UNIT_MB = 1024 * 1024


class PreferencesDialog(QDialog):
    """首选项：外观、显示、导入、存储、库与播放。"""

    themePreviewRequested = pyqtSignal(str)
    changeLibraryRootRequested = pyqtSignal()
    applyRequested = pyqtSignal()

    def __init__(
        self,
        config: dict,
        folderOptions: list[list[str]],
        statistics: dict,
        libraryRoot: str,
        parent=None,
    ) -> None:
        """
        构造首选项对话框。

        :param config: 当前界面配置
        :param folderOptions: 可选分类路径，供「默认导入分类」使用
        :param statistics: 库统计，含素材数、文件数与总字节
        :param libraryRoot: 当前素材库根目录
        :param parent: 父控件
        """
        super().__init__(parent)
        self.setWindowTitle("首选项")
        self.setMinimumWidth(520)

        self._config = dict(config)
        self._originalTheme = str(config.get("theme", "system"))
        self._folderOptions = [list(path) for path in folderOptions]
        self._libraryRoot = libraryRoot

        self._themeBox = self._buildThemeBox()
        self._thumbBox = QComboBox(self)
        for label, value in THUMB_OPTIONS:
            self._thumbBox.addItem(label, value)
        self._thumbBox.setCurrentIndex(
            max(0, self._thumbBox.findData(int(config.get("thumbSize", 160))))
        )

        self._fontSizeBox = QSpinBox(self)
        self._fontSizeBox.setRange(8, 14)
        self._fontSizeBox.setValue(int(config.get("fontSize", 9)))

        self._backupCountBox = QSpinBox(self)
        self._backupCountBox.setRange(3, 50)
        self._backupCountBox.setValue(int(config.get("backupCount", appConfig.MAX_BACKUP_COUNT)))

        self._categoryBox = QComboBox(self)
        self._categoryBox.setEditable(True)
        self._populateCategories(list(config.get("defaultImportCategory") or []))

        self._maxSizeBox = QSpinBox(self)
        self._maxSizeBox.setRange(100, 2048)
        self._maxSizeBox.setSuffix(" MB")
        self._maxSizeBox.setValue(
            max(100, int(config.get("maxFileSize", appConfig.MAX_FILE_SIZE)) // SIZE_UNIT_MB)
        )

        self._rootEdit = QLineEdit(self._libraryRoot, self)
        self._rootEdit.setReadOnly(True)
        self._changeRootButton = QPushButton("更改…", self)
        self._changeRootButton.clicked.connect(self.changeLibraryRootRequested.emit)

        self._usageLabel = QLabel(self)
        self._usageLabel.setText(
            f"{statistics.get('total', 0)} 条素材 · "
            f"共 {formats.formatSize(statistics.get('bytes', 0))}"
        )

        self._seekPreviewBox = QCheckBox("拖动进度条时实时预览画面", self)
        self._seekPreviewBox.setChecked(bool(config.get("seekPreview", True)))
        self._seekPreviewBox.setToolTip(
            "关闭后拖动只更新时间，松手才跳转。适用于拖动时画面卡顿的机器。"
        )

        self._volumeSlider = QSlider(Qt.Horizontal, self)
        self._volumeSlider.setRange(0, 100)
        self._volumeSlider.setValue(int(config.get("volume", 70)))
        self._volumeValue = QLabel(f"{self._volumeSlider.value()}", self)
        self._volumeValue.setMinimumWidth(28)
        self._volumeSlider.valueChanged.connect(
            lambda value: self._volumeValue.setText(str(value))
        )
        volumeRow = QHBoxLayout()
        volumeRow.setContentsMargins(0, 0, 0, 0)
        volumeRow.setSpacing(styles.MARGIN_CONTROL)
        volumeRow.addWidget(self._volumeSlider, 1)
        volumeRow.addWidget(self._volumeValue)
        self._volumeWidget = QWidget(self)
        self._volumeWidget.setLayout(volumeRow)

        buttons = QDialogButtonBox(
            QDialogButtonBox.Ok | QDialogButtonBox.Cancel | QDialogButtonBox.Apply,
            self,
        )
        buttons.button(QDialogButtonBox.Ok).setText("确定")
        buttons.button(QDialogButtonBox.Cancel).setText("取消")
        buttons.button(QDialogButtonBox.Apply).setText("应用")
        # 「确定」必须先应用再关闭：只 accept 会让用户以为设置已生效
        buttons.button(QDialogButtonBox.Ok).clicked.connect(self._onOk)
        buttons.rejected.connect(self.reject)
        buttons.button(QDialogButtonBox.Apply).clicked.connect(self._onApply)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(
            styles.MARGIN_BLOCK, styles.MARGIN_BLOCK,
            styles.MARGIN_BLOCK, styles.MARGIN_BLOCK,
        )
        layout.setSpacing(styles.MARGIN_BLOCK)
        layout.addWidget(self._buildAppearanceGroup())
        layout.addWidget(self._buildImportGroup())
        layout.addWidget(self._buildStorageGroup())
        layout.addWidget(self._buildPlaybackGroup())
        layout.addStretch(1)
        layout.addWidget(buttons)

    # ------------------------------------------------------------------ 构造

    def _buildThemeBox(self) -> QComboBox:
        """
        构造主题下拉框，并在变化时请求即时预览。

        :return: 下拉框
        """
        box = QComboBox(self)
        for label, value in THEME_OPTIONS:
            box.addItem(label, value)
        current = str(self._config.get("theme", "system"))
        index = box.findData(current)
        box.setCurrentIndex(index if index >= 0 else 0)
        box.currentIndexChanged.connect(
            lambda _index: self.themePreviewRequested.emit(str(box.currentData()))
        )
        return box

    def _populateCategories(self, selected: list[str]) -> None:
        """
        填充默认导入分类下拉框。

        :param selected: 当前选中的分类路径
        """
        self._categoryBox.clear()
        self._categoryBox.addItem("未分类", [])
        for path in self._folderOptions:
            self._categoryBox.addItem(" / ".join(path), list(path))
        for index in range(self._categoryBox.count()):
            if self._categoryBox.itemData(index) == list(selected):
                self._categoryBox.setCurrentIndex(index)
                return
        self._categoryBox.setEditText(" / ".join(selected) if selected else "未分类")

    def _buildAppearanceGroup(self) -> QGroupBox:
        """
        构造「外观」分组。

        :return: 分组框
        """
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        form.addRow("主题", self._themeBox)
        form.addRow("缩略图尺寸", self._thumbBox)
        form.addRow("界面字号", self._fontSizeBox)

        group = QGroupBox("外观", self)
        group.setLayout(form)
        return group

    def _buildImportGroup(self) -> QGroupBox:
        """
        构造「导入」分组。

        :return: 分组框
        """
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        form.addRow("默认导入分类", self._categoryBox)
        form.addRow("单文件大小上限", self._maxSizeBox)

        group = QGroupBox("导入", self)
        group.setLayout(form)
        return group

    def _buildStorageGroup(self) -> QGroupBox:
        """
        构造「存储」分组。

        :return: 分组框
        """
        rootRow = QHBoxLayout()
        rootRow.setContentsMargins(0, 0, 0, 0)
        rootRow.setSpacing(styles.MARGIN_CONTROL)
        rootRow.addWidget(self._rootEdit, 1)
        rootRow.addWidget(self._changeRootButton)
        rootWidget = QWidget(self)
        rootWidget.setLayout(rootRow)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        form.addRow("素材库位置", rootWidget)
        form.addRow("当前占用", self._usageLabel)
        form.addRow("备份份数", self._backupCountBox)

        group = QGroupBox("存储", self)
        group.setLayout(form)
        return group

    def _buildPlaybackGroup(self) -> QGroupBox:
        """
        构造「播放」分组。

        :return: 分组框
        """
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        form.addRow("默认音量", self._volumeWidget)
        form.addRow("", self._seekPreviewBox)
        group = QGroupBox("播放", self)
        group.setLayout(form)
        return group

    # ------------------------------------------------------------------ 结果

    def _onApply(self) -> None:
        """点击「应用」时发出应用请求，不关闭对话框。"""
        self.applyRequested.emit()

    def _onOk(self) -> None:
        """点击「确定」：先应用设置，再关闭对话框。"""
        self.applyRequested.emit()
        self.accept()

    def getValues(self) -> dict:
        """
        收集界面上的设置值。

        :return: 可直接合并进配置的字典
        """
        categoryData = self._categoryBox.currentData()
        if isinstance(categoryData, list) and categoryData:
            categoryPath = list(categoryData)
        else:
            text = self._categoryBox.currentText().strip()
            if not text or text == appConfig.UNCATEGORIZED_LABEL:
                categoryPath = []
            else:
                categoryPath = [
                    segment.strip() for segment in text.split("/") if segment.strip()
                ]

        return {
            "theme": str(self._themeBox.currentData()),
            "thumbSize": int(self._thumbBox.currentData()),
            "fontSize": int(self._fontSizeBox.value()),
            "backupCount": int(self._backupCountBox.value()),
            "defaultImportCategory": categoryPath,
            "maxFileSize": int(self._maxSizeBox.value()) * SIZE_UNIT_MB,
            "volume": int(self._volumeSlider.value()),
            "seekPreview": self._seekPreviewBox.isChecked(),
        }

    def restoreTheme(self) -> None:
        """把主题下拉框恢复为打开对话框时的值，用于「取消」回滚。"""
        index = self._themeBox.findData(self._originalTheme)
        if index >= 0:
            self._themeBox.blockSignals(True)
            try:
                self._themeBox.setCurrentIndex(index)
            finally:
                self._themeBox.blockSignals(False)

    def setLibraryRoot(self, libraryRoot: str) -> None:
        """
        更新显示的库位置，迁移完成后由主窗口调用。

        :param libraryRoot: 新的库根目录
        """
        self._libraryRoot = libraryRoot
        self._rootEdit.setText(libraryRoot)

    def setStatistics(self, statistics: dict) -> None:
        """
        刷新占用统计。

        :param statistics: 库统计
        """
        self._usageLabel.setText(
            f"{statistics.get('total', 0)} 条素材 · "
            f"共 {formats.formatSize(statistics.get('bytes', 0))}"
        )
