"""
高级筛选面板（非模态）。

面板直接读写一份 `FilterCondition`，每次改动都通知主窗口刷新；
「类型」与左侧的类型快捷视图共用同一份状态，因此两处不会互相矛盾。
"""

from __future__ import annotations

from PyQt5.QtCore import QDate, Qt, pyqtSignal
from PyQt5.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

import app.config as appConfig
from app.core.filterEngine import (
    FAVORITE_NONE,
    FAVORITE_ONLY,
    ORIENTATION_LABELS,
    FilterCondition,
    buildDateRange,
)
from app.ui import styles

SIZE_LIMIT_MB = 5 * 1024
SIDE_LIMIT_PX = 20000
DURATION_LIMIT_SEC = 24 * 3600

DATE_RANGE_LABELS = (
    ("不限", 0),
    ("今天", 1),
    ("近 7 天", 7),
    ("近 30 天", 30),
    ("自定义", -1),
)


class FilterPanel(QDialog):
    """按类型、体积、尺寸、时长、时间与收藏筛选素材。"""

    conditionChanged = pyqtSignal()

    def __init__(self, condition: FilterCondition, parent=None) -> None:
        """
        构造筛选面板。

        :param condition: 与主窗口共用的条件对象
        :param parent: 父控件
        """
        super().__init__(parent)
        self._condition = condition
        self._loading = False

        self.setWindowTitle("高级筛选")
        self.setModal(False)
        self.resize(460, 640)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(styles.MARGIN_BLOCK, styles.MARGIN_BLOCK,
                                  styles.MARGIN_BLOCK, styles.MARGIN_BLOCK)
        layout.setSpacing(styles.MARGIN_BLOCK)
        layout.addWidget(self._buildKindGroup())
        layout.addWidget(self._buildSizeGroup())
        layout.addWidget(self._buildDimensionGroup())
        layout.addWidget(self._buildDurationGroup())
        layout.addWidget(self._buildTimeGroup())
        layout.addWidget(self._buildFavoriteGroup())
        layout.addWidget(self._buildRatingGroup())

        self._summaryLabel = QLabel("", self)
        self._summaryLabel.setWordWrap(True)
        layout.addWidget(self._summaryLabel)
        layout.addStretch(1)

        buttons = QDialogButtonBox(QDialogButtonBox.Reset | QDialogButtonBox.Close, self)
        buttons.button(QDialogButtonBox.Reset).setText("重置")
        buttons.button(QDialogButtonBox.Close).setText("关闭")
        buttons.button(QDialogButtonBox.Reset).clicked.connect(self._onReset)
        buttons.rejected.connect(self.close)
        layout.addWidget(buttons)

        self.refreshFromCondition()

    # ------------------------------------------------------------------ 构建

    def _buildKindGroup(self) -> QGroupBox:
        """
        构造类型选择组。

        :return: 分组框
        """
        group = QGroupBox("类型", self)
        row = QHBoxLayout(group)
        self._kindBoxes: dict[str, QCheckBox] = {}
        for kind in (appConfig.KIND_IMAGE, appConfig.KIND_VIDEO,
                     appConfig.KIND_AUDIO, appConfig.KIND_CODE):
            checkbox = QCheckBox(appConfig.KIND_LABELS[kind], group)
            checkbox.stateChanged.connect(self._onKindChanged)
            self._kindBoxes[kind] = checkbox
            row.addWidget(checkbox)
        row.addStretch(1)
        return group

    def _buildSizeGroup(self) -> QGroupBox:
        """
        构造体积区间组。

        :return: 分组框
        """
        group = QGroupBox("文件大小（MB）", self)
        row = QHBoxLayout(group)
        self._minSizeBox = self._createSizeSpin(group)
        self._maxSizeBox = self._createSizeSpin(group)
        row.addWidget(QLabel("不小于", group))
        row.addWidget(self._minSizeBox)
        row.addWidget(QLabel("不大于", group))
        row.addWidget(self._maxSizeBox)
        row.addStretch(1)
        row.addWidget(QLabel("0 表示不限", group))
        return group

    def _createSizeSpin(self, parent: QWidget) -> QDoubleSpinBox:
        """
        创建体积输入框。

        :param parent: 父控件
        :return: 输入框
        """
        box = QDoubleSpinBox(parent)
        box.setRange(0, SIZE_LIMIT_MB)
        box.setDecimals(1)
        box.setSingleStep(1.0)
        box.setValue(0)
        box.valueChanged.connect(self._onValueChanged)
        return box

    def _buildDimensionGroup(self) -> QGroupBox:
        """
        构造尺寸与版式组。

        :return: 分组框
        """
        group = QGroupBox("尺寸（像素）", self)
        layout = QFormLayout(group)
        widthRow = QHBoxLayout()
        self._minWidthBox = self._createPixelSpin(group)
        self._maxWidthBox = self._createPixelSpin(group)
        widthRow.addWidget(self._minWidthBox)
        widthRow.addWidget(QLabel("—", group))
        widthRow.addWidget(self._maxWidthBox)
        widthRow.addStretch(1)
        layout.addRow("宽", self._wrap(widthRow, group))

        heightRow = QHBoxLayout()
        self._minHeightBox = self._createPixelSpin(group)
        self._maxHeightBox = self._createPixelSpin(group)
        heightRow.addWidget(self._minHeightBox)
        heightRow.addWidget(QLabel("—", group))
        heightRow.addWidget(self._maxHeightBox)
        heightRow.addStretch(1)
        layout.addRow("高", self._wrap(heightRow, group))

        self._orientationBox = QComboBox(group)
        self._orientationBox.addItem("不限", None)
        for value, label in ORIENTATION_LABELS.items():
            self._orientationBox.addItem(label, value)
        self._orientationBox.currentIndexChanged.connect(self._onValueChanged)
        layout.addRow("版式", self._orientationBox)
        return group

    def _createPixelSpin(self, parent: QWidget) -> QSpinBox:
        """
        创建像素输入框。

        :param parent: 父控件
        :return: 输入框
        """
        box = QSpinBox(parent)
        box.setRange(0, SIDE_LIMIT_PX)
        box.setSingleStep(100)
        box.setValue(0)
        box.valueChanged.connect(self._onValueChanged)
        return box

    def _wrap(self, layout, parent: QWidget) -> QWidget:
        """
        把布局包成控件，便于放入表单行。

        :param layout: 布局
        :param parent: 父控件
        :return: 容器控件
        """
        container = QWidget(parent)
        container.setLayout(layout)
        layout.setContentsMargins(0, 0, 0, 0)
        return container

    def _buildDurationGroup(self) -> QGroupBox:
        """
        构造时长区间组。

        :return: 分组框
        """
        group = QGroupBox("时长（秒）", self)
        row = QHBoxLayout(group)
        self._minDurationBox = self._createDurationSpin(group)
        self._maxDurationBox = self._createDurationSpin(group)
        row.addWidget(QLabel("不小于", group))
        row.addWidget(self._minDurationBox)
        row.addWidget(QLabel("不大于", group))
        row.addWidget(self._maxDurationBox)
        row.addStretch(1)
        return group

    def _createDurationSpin(self, parent: QWidget) -> QSpinBox:
        """
        创建时长输入框。

        :param parent: 父控件
        :return: 输入框
        """
        box = QSpinBox(parent)
        box.setRange(0, DURATION_LIMIT_SEC)
        box.setSingleStep(5)
        box.setValue(0)
        box.valueChanged.connect(self._onValueChanged)
        return box

    def _buildTimeGroup(self) -> QGroupBox:
        """
        构造导入与更新时间组。

        :return: 分组框
        """
        group = QGroupBox("时间", self)
        layout = QFormLayout(group)

        self._createdRangeBox = QComboBox(group)
        self._updatedRangeBox = QComboBox(group)
        for label, days in DATE_RANGE_LABELS:
            self._createdRangeBox.addItem(label, days)
            self._updatedRangeBox.addItem(label, days)
        self._createdRangeBox.currentIndexChanged.connect(self._onDateRangeChanged)
        self._updatedRangeBox.currentIndexChanged.connect(self._onDateRangeChanged)

        self._createdFrom = self._createDateEdit(group)
        self._createdTo = self._createDateEdit(group)
        self._updatedFrom = self._createDateEdit(group)
        self._updatedTo = self._createDateEdit(group)

        layout.addRow("导入时间", self._createdRangeBox)
        layout.addRow("导入区间", self._wrapDateRow(self._createdFrom, self._createdTo, group))
        layout.addRow("更新时间", self._updatedRangeBox)
        layout.addRow("更新区间", self._wrapDateRow(self._updatedFrom, self._updatedTo, group))
        return group

    def _createDateEdit(self, parent: QWidget) -> QDateEdit:
        """
        创建日期输入框。

        :param parent: 父控件
        :return: 日期框
        """
        edit = QDateEdit(parent)
        edit.setCalendarPopup(True)
        edit.setDisplayFormat("yyyy-MM-dd")
        edit.setDate(QDate.currentDate())
        edit.setEnabled(False)
        edit.dateChanged.connect(self._onValueChanged)
        return edit

    def _wrapDateRow(self, start: QDateEdit, end: QDateEdit, parent: QWidget) -> QWidget:
        """
        把两个日期框拼成一行。

        :param start: 起始日期框
        :param end: 结束日期框
        :param parent: 父控件
        :return: 容器控件
        """
        row = QHBoxLayout()
        row.addWidget(start)
        row.addWidget(QLabel("—", parent))
        row.addWidget(end)
        row.addStretch(1)
        return self._wrap(row, parent)

    def _buildFavoriteGroup(self) -> QGroupBox:
        """
        构造收藏筛选组。

        :return: 分组框
        """
        group = QGroupBox("收藏", self)
        row = QHBoxLayout(group)
        self._favoriteBox = QComboBox(group)
        self._favoriteBox.addItem("不限", None)
        self._favoriteBox.addItem("仅收藏", FAVORITE_ONLY)
        self._favoriteBox.addItem("仅未收藏", FAVORITE_NONE)
        self._favoriteBox.currentIndexChanged.connect(self._onValueChanged)
        row.addWidget(self._favoriteBox)
        row.addStretch(1)
        return group

    # ------------------------------------------------------------------ 同步

    def _buildRatingGroup(self) -> QGroupBox:
        """
        构造评分筛选组。

        :return: 分组框
        """
        group = QGroupBox("评分", self)
        row = QHBoxLayout(group)
        self._ratingBox = QComboBox(group)
        self._ratingBox.addItem("不限", None)
        for stars in range(1, 6):
            self._ratingBox.addItem(f"{stars} 星及以上", stars)
        self._ratingBox.currentIndexChanged.connect(self._onValueChanged)
        row.addWidget(self._ratingBox)
        row.addStretch(1)
        return group

    def refreshFromCondition(self) -> None:
        """把条件对象的值同步到控件上（不触发刷新信号）。"""
        self._loading = True
        try:
            condition = self._condition
            for kind, checkbox in self._kindBoxes.items():
                checkbox.setChecked(kind in condition.kinds)

            self._minSizeBox.setValue((condition.minSizeBytes or 0) / (1024 * 1024))
            self._maxSizeBox.setValue((condition.maxSizeBytes or 0) / (1024 * 1024))
            self._minWidthBox.setValue(condition.minWidth or 0)
            self._maxWidthBox.setValue(condition.maxWidth or 0)
            self._minHeightBox.setValue(condition.minHeight or 0)
            self._maxHeightBox.setValue(condition.maxHeight or 0)

            index = self._orientationBox.findData(condition.orientation)
            self._orientationBox.setCurrentIndex(max(0, index))

            self._minDurationBox.setValue(int((condition.minDurationMs or 0) / 1000))
            self._maxDurationBox.setValue(int((condition.maxDurationMs or 0) / 1000))

            self._syncDateWidgets(
                self._createdRangeBox, self._createdFrom, self._createdTo,
                condition.createdAfter, condition.createdBefore,
            )
            self._syncDateWidgets(
                self._updatedRangeBox, self._updatedFrom, self._updatedTo,
                condition.updatedAfter, condition.updatedBefore,
            )

            favoriteIndex = self._favoriteBox.findData(condition.favorite)
            self._favoriteBox.setCurrentIndex(max(0, favoriteIndex))
            ratingIndex = self._ratingBox.findData(condition.minRating)
            self._ratingBox.setCurrentIndex(max(0, ratingIndex))
            self._updateSummary()
        finally:
            self._loading = False

    def _syncDateWidgets(
        self,
        rangeBox: QComboBox,
        fromEdit: QDateEdit,
        toEdit: QDateEdit,
        after: str | None,
        before: str | None,
    ) -> None:
        """
        根据条件值设置时间范围控件。

        :param rangeBox: 范围下拉框
        :param fromEdit: 起始日期框
        :param toEdit: 结束日期框
        :param after: 起始日期
        :param before: 结束日期
        """
        if not after and not before:
            rangeBox.setCurrentIndex(0)
            fromEdit.setEnabled(False)
            toEdit.setEnabled(False)
            return
        rangeBox.setCurrentIndex(rangeBox.count() - 1)
        fromEdit.setEnabled(True)
        toEdit.setEnabled(True)
        if after:
            fromEdit.setDate(QDate.fromString(after, "yyyy-MM-dd"))
        if before:
            toEdit.setDate(QDate.fromString(before, "yyyy-MM-dd"))

    def _onKindChanged(self) -> None:
        """类型勾选变化。"""
        if self._loading:
            return
        self._condition.kinds = {
            kind for kind, checkbox in self._kindBoxes.items() if checkbox.isChecked()
        }
        self._emitChanged()

    def _onValueChanged(self) -> None:
        """数值或下拉变化。"""
        if self._loading:
            return
        condition = self._condition
        condition.minSizeBytes = self._toBytes(self._minSizeBox.value())
        condition.maxSizeBytes = self._toBytes(self._maxSizeBox.value())
        condition.minWidth = self._minWidthBox.value() or None
        condition.maxWidth = self._maxWidthBox.value() or None
        condition.minHeight = self._minHeightBox.value() or None
        condition.maxHeight = self._maxHeightBox.value() or None
        condition.orientation = self._orientationBox.currentData()
        condition.minDurationMs = self._minDurationBox.value() * 1000 or None
        condition.maxDurationMs = self._maxDurationBox.value() * 1000 or None
        condition.favorite = self._favoriteBox.currentData()
        condition.minRating = self._ratingBox.currentData()
        self._emitChanged()

    def _onDateRangeChanged(self) -> None:
        """时间范围下拉变化时更新日期框与条件。"""
        if self._loading:
            return
        condition = self._condition
        condition.createdAfter, condition.createdBefore = self._resolveRange(
            self._createdRangeBox, self._createdFrom, self._createdTo
        )
        condition.updatedAfter, condition.updatedBefore = self._resolveRange(
            self._updatedRangeBox, self._updatedFrom, self._updatedTo
        )
        self._emitChanged()

    def _resolveRange(
        self,
        rangeBox: QComboBox,
        fromEdit: QDateEdit,
        toEdit: QDateEdit,
    ) -> tuple[str | None, str | None]:
        """
        把时间范围控件解析为日期区间。

        :param rangeBox: 范围下拉框
        :param fromEdit: 起始日期框
        :param toEdit: 结束日期框
        :return: (起始日期, 结束日期)
        """
        days = rangeBox.currentData()
        custom = days == -1
        fromEdit.setEnabled(custom)
        toEdit.setEnabled(custom)
        if days == 0:
            return None, None
        if custom:
            return (
                fromEdit.date().toString("yyyy-MM-dd"),
                toEdit.date().toString("yyyy-MM-dd"),
            )
        return buildDateRange(int(days))

    def _toBytes(self, megabytes: float) -> int | None:
        """
        把 MB 转为字节，0 表示不限。

        :param megabytes: 兆字节数
        :return: 字节数或 None
        """
        if megabytes <= 0:
            return None
        return int(megabytes * 1024 * 1024)

    def _onReset(self) -> None:
        """清空全部条件。"""
        self._condition.reset()
        self.refreshFromCondition()
        self._emitChanged()

    def _emitChanged(self) -> None:
        """更新摘要并发信号。"""
        self._updateSummary()
        self.conditionChanged.emit()

    def _updateSummary(self) -> None:
        """刷新面板内的条件数量提示。"""
        count = self._condition.getActiveCount()
        self._summaryLabel.setText(f"当前生效条件：{count} 项" if count else "当前未设置条件")
