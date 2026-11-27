"""
相似素材对话框：按 8×8 缩略签名分组展示，勾选后批量删除。

判定基于**缩略图的平均像素差**（MAE），能稳定找出「同一张图的多个拷贝」
（缩放、重压缩、换格式时差异通常 ≤0.5）。但它无法区分「缩略下看起来
一样的不同素材」（同系列图标、同一建筑的不同截图），因此：

- 阈值可调，用户可自行收紧；
- 组内默认保留分辨率最高者，其余默认勾选；
- 提示语明确要求人工核对缩略图后再删除——本对话框不做自动删除。
"""

from __future__ import annotations

import logging
from pathlib import Path

from PyQt5.QtCore import Qt, QSize
from PyQt5.QtGui import QBrush, QColor, QIcon, QPixmap
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDoubleSpinBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
)

from app.media.perceptualHash import compareThumbnails, meanAbsoluteError
from app.ui import formats, styles

logger = logging.getLogger(__name__)

ROLE_MATERIAL_ID = Qt.UserRole + 1
ROLE_GROUP_LEADER = Qt.UserRole + 2
THUMB_SIZE = 48


class SimilarDialog(QDialog):
    """相似素材分组对话框。"""

    def __init__(
        self,
        groups: list[list],
        libraryRoot: Path,
        themeName: str,
        parent=None,
        recompute=None,
        threshold: float = 0.7,
    ) -> None:
        """
        构造对话框。

        :param groups: 分组列表（每组素材按分辨率降序）
        :param libraryRoot: 库根目录（用于读缩略图）
        :param themeName: 主题设置值
        :param parent: 父控件
        :param recompute: 按阈值重新分组的回调 `(threshold) -> groups`
        :param threshold: 当前差异阈值（MAE）
        """
        super().__init__(parent)
        self._libraryRoot = Path(libraryRoot)
        self._recompute = recompute
        self._threshold = float(threshold)
        self.setWindowTitle("查找相似素材")
        self.resize(820, 600)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(
            styles.MARGIN_BLOCK, styles.MARGIN_BLOCK,
            styles.MARGIN_BLOCK, styles.MARGIN_BLOCK,
        )

        self._summary = QLabel(self)
        self._summary.setWordWrap(True)
        self._summary.setTextFormat(Qt.RichText)
        layout.addWidget(self._summary)

        self._tree = QTreeWidget(self)
        self._tree.setHeaderLabels(["素材", "大小", "尺寸", "与保留项差异"])
        self._tree.setUniformRowHeights(True)
        self._tree.setSelectionMode(QAbstractItemView.NoSelection)
        self._tree.setColumnWidth(0, 400)
        self._tree.setIconSize(QSize(THUMB_SIZE, THUMB_SIZE))
        layout.addWidget(self._tree, 1)

        controls = QHBoxLayout()
        controls.addWidget(QLabel("差异阈值", self))
        self._thresholdBox = QDoubleSpinBox(self)
        self._thresholdBox.setRange(0.1, 2.0)
        self._thresholdBox.setSingleStep(0.1)
        self._thresholdBox.setDecimals(1)
        self._thresholdBox.setValue(self._threshold)
        self._thresholdBox.setToolTip(
            "256×256 精算的平均像素差上限：0.7 只找几乎逐像素相同的图；调大更宽松但误报增加"
        )
        controls.addWidget(self._thresholdBox)
        if self._recompute is not None:
            recalcButton = QPushButton("重新查找", self)
            recalcButton.clicked.connect(self._recomputeGroups)
            controls.addWidget(recalcButton)
        checkAllButton = QPushButton("全选重复项", self)
        checkAllButton.clicked.connect(self._checkAllDuplicates)
        controls.addWidget(checkAllButton)
        uncheckButton = QPushButton("全不选", self)
        uncheckButton.clicked.connect(self._uncheckAll)
        controls.addWidget(uncheckButton)
        controls.addStretch(1)
        deleteButton = QPushButton("删除选中", self)
        deleteButton.setDefault(True)
        deleteButton.clicked.connect(self.accept)
        controls.addWidget(deleteButton)
        closeButton = QPushButton("关闭", self)
        closeButton.clicked.connect(self.reject)
        controls.addWidget(closeButton)
        layout.addLayout(controls)

        self._populate(groups)

    # ------------------------------------------------------------------ 构建

    def _populate(self, groups: list[list]) -> None:
        """
        用分组数据填充树并刷新摘要。

        :param groups: 分组列表
        """
        self._tree.clear()
        totalItems = sum(len(group) for group in groups)
        self._summary.setText(
            f"共找到 <b>{len(groups)}</b> 组重复图片，涉及 <b>{totalItems}</b> 条。"
            "每组分辨率最高的一条默认保留，其余默认勾选。<br>"
            "判定方式：8×8 签名粗筛 + <b>256×256 精算</b>（平均像素差 ≤ 阈值且差异像素 ≤ 0.8%），"
            "只找「几乎逐像素相同」的图。<br>"
            "组标题标绿「像素完全相同」的可放心清理；标橙「画质略有差异」的多为"
            "动画相邻帧或同贴图不同物品（如发射器/投掷器、箱子/陷阱箱），请核对后再删。"
        )
        self.setWindowTitle(f"查找相似素材（{len(groups)} 组 / {totalItems} 条）")

        for groupIndex, group in enumerate(groups, start=1):
            leader = group[0]
            identical = self._groupIsIdentical(group)
            savedBytes = sum(member.sizeBytes or 0 for member in group[1:])
            tag = "像素完全相同" if identical else "画质略有差异，请核对"
            groupItem = QTreeWidgetItem(
                [
                    f"第 {groupIndex} 组（{len(group)} 条 · {tag} · "
                    f"保留 {leader.name} · 可省 {formats.formatSize(savedBytes)}）",
                    "", "", "",
                ]
            )
            groupItem.setForeground(
                0, QBrush(QColor("#2e9e4f" if identical else "#d9822b"))
            )
            groupItem.setFlags(Qt.ItemIsEnabled)
            self._tree.addTopLevelItem(groupItem)
            for member in group:
                isLeader = member is leader
                item = QTreeWidgetItem(
                    [
                        member.name,
                        formats.formatSize(member.sizeBytes),
                        f"{member.width or 0} × {member.height or 0}",
                        "保留"
                        if isLeader
                        else f"{meanAbsoluteError(leader.signature, member.signature):.2f}",
                    ]
                )
                item.setIcon(0, self._thumbIcon(member))
                item.setData(0, ROLE_MATERIAL_ID, member.id)
                item.setData(0, ROLE_GROUP_LEADER, isLeader)
                item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
                item.setCheckState(0, Qt.Unchecked if isLeader else Qt.Checked)
                item.setToolTip(0, f"{member.name}\n{member.getCategoryText()}")
                groupItem.addChild(item)
            groupItem.setExpanded(len(group) <= 6)

    def _groupIsIdentical(self, group: list) -> bool:
        """
        判断组内是否像素完全一致（组内成员仅 2–4 条，逐个与首项比较即可）。

        :param group: 组内素材
        :return: 全部与首项像素一致时返回 True
        """
        if len(group) < 2:
            return False
        leaderPath = self._libraryRoot / group[0].thumb
        for member in group[1:]:
            mae, changed = compareThumbnails(leaderPath, self._libraryRoot / member.thumb)
            if mae > 0.01 or changed > 0.0:
                return False
        return True

    def _thumbIcon(self, material) -> QIcon:
        """
        读取缩略图作为条目图标。

        :param material: 素材
        :return: 图标
        """
        if not material.thumb:
            return QIcon()
        path = self._libraryRoot / material.thumb
        if not path.is_file():
            return QIcon()
        pixmap = QPixmap(str(path))
        if pixmap.isNull():
            return QIcon()
        return QIcon(
            pixmap.scaled(
                THUMB_SIZE, THUMB_SIZE, Qt.KeepAspectRatio, Qt.SmoothTransformation
            )
        )

    # ------------------------------------------------------------------ 交互

    def _recomputeGroups(self) -> None:
        """按当前阈值重新分组并刷新。"""
        if self._recompute is None:
            return
        self._threshold = self._thresholdBox.value()
        self._populate(self._recompute(self._threshold))

    def _checkAllDuplicates(self) -> None:
        """勾选所有非保留项。"""
        self._setChecks(lambda isLeader: not isLeader)

    def _uncheckAll(self) -> None:
        """取消全部勾选。"""
        self._setChecks(lambda isLeader: False)

    def _setChecks(self, predicate) -> None:
        """
        按规则批量设置勾选态。

        :param predicate: 接收「是否为保留项」，返回是否勾选
        """
        for index in range(self._tree.topLevelItemCount()):
            groupItem = self._tree.topLevelItem(index)
            for childIndex in range(groupItem.childCount()):
                child = groupItem.child(childIndex)
                isLeader = bool(child.data(0, ROLE_GROUP_LEADER))
                child.setCheckState(
                    0, Qt.Checked if predicate(isLeader) else Qt.Unchecked
                )

    def getSelectedIds(self) -> list[str]:
        """
        返回被勾选（待删除）的素材编码。

        :return: 编码列表
        """
        selected: list[str] = []
        for index in range(self._tree.topLevelItemCount()):
            groupItem = self._tree.topLevelItem(index)
            for childIndex in range(groupItem.childCount()):
                child = groupItem.child(childIndex)
                if child.checkState(0) == Qt.Checked:
                    materialId = child.data(0, ROLE_MATERIAL_ID)
                    if materialId:
                        selected.append(str(materialId))
        return selected
