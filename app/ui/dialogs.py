"""
若干小型对话框：批量编辑、分类选择、库完整性检查。

这些对话框只收集用户选择，不直接修改数据；结果由主窗口读取后交给仓储执行。
"""

from __future__ import annotations

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
)

import app.config as appConfig
from app.ui import styles

FAVORITE_UNCHANGED = "unchanged"
FAVORITE_ONLY = "set"
FAVORITE_NONE = "unset"

NO_CHANGE_LABEL = "（不修改）"


class BatchEditDialog(QDialog):
    """批量修改选中素材的分类、标签与收藏状态。"""

    def __init__(
        self,
        folderOptions: list[list[str]],
        selectedCount: int,
        parent=None,
    ) -> None:
        """
        构造批量编辑对话框。

        :param folderOptions: 可选分类路径
        :param selectedCount: 将被修改的素材数量
        :param parent: 父控件
        """
        super().__init__(parent)
        self.setWindowTitle("批量编辑")
        self.resize(520, 300)
        self._selectedCount = selectedCount

        header = QLabel(f"将修改 {selectedCount} 条素材", self)
        headerFont = header.font()
        headerFont.setBold(True)
        header.setFont(headerFont)

        self._categoryBox = QComboBox(self)
        self._categoryBox.setEditable(True)
        self._categoryBox.addItem(NO_CHANGE_LABEL, None)
        self._categoryBox.addItem(appConfig.UNCATEGORIZED_LABEL, [])
        for path in folderOptions:
            self._categoryBox.addItem(" / ".join(path), list(path))

        self._addTagsEdit = QLineEdit(self)
        self._addTagsEdit.setPlaceholderText("以逗号或空格分隔，留空则不修改")
        self._removeTagsEdit = QLineEdit(self)
        self._removeTagsEdit.setPlaceholderText("以逗号或空格分隔，留空则不修改")

        self._favoriteBox = QComboBox(self)
        self._favoriteBox.addItem(NO_CHANGE_LABEL, FAVORITE_UNCHANGED)
        self._favoriteBox.addItem("设为收藏", FAVORITE_ONLY)
        self._favoriteBox.addItem("取消收藏", FAVORITE_NONE)

        self._ratingBox = QComboBox(self)
        self._ratingBox.addItem(NO_CHANGE_LABEL, None)
        self._ratingBox.addItem("清除评分（0 星）", 0)
        for stars in range(1, 6):
            self._ratingBox.addItem("★" * stars, stars)

        form = QFormLayout()
        form.addRow("分类", self._categoryBox)
        form.addRow("添加标签", self._addTagsEdit)
        form.addRow("移除标签", self._removeTagsEdit)
        form.addRow("收藏", self._favoriteBox)
        form.addRow("评分", self._ratingBox)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, self)
        buttons.button(QDialogButtonBox.Ok).setText("应用")
        buttons.button(QDialogButtonBox.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(styles.MARGIN_BLOCK, styles.MARGIN_BLOCK,
                                  styles.MARGIN_BLOCK, styles.MARGIN_BLOCK)
        layout.setSpacing(styles.MARGIN_BLOCK)
        layout.addWidget(header)
        layout.addLayout(form)
        layout.addStretch(1)
        layout.addWidget(buttons)

    def getSelectedCount(self) -> int:
        """
        返回将被修改的素材数量。

        :return: 数量
        """
        return self._selectedCount

    def getCategoryPath(self) -> list[str] | None:
        """
        返回目标分类；None 表示不修改。

        :return: 分类路径或 None
        """
        data = self._categoryBox.currentData()
        if data is None:
            return None
        if isinstance(data, list):
            return list(data)
        text = self._categoryBox.currentText().strip()
        if not text or text in (NO_CHANGE_LABEL, appConfig.UNCATEGORIZED_LABEL):
            return []
        return [segment.strip() for segment in text.split("/") if segment.strip()]

    def getTagsToAdd(self) -> list[str]:
        """
        返回要追加的标签。

        :return: 标签列表
        """
        return _splitTags(self._addTagsEdit.text())

    def getTagsToRemove(self) -> list[str]:
        """
        返回要移除的标签。

        :return: 标签列表
        """
        return _splitTags(self._removeTagsEdit.text())

    def getRating(self) -> int | None:
        """
        返回目标评分；None 表示不修改。

        :return: 0–5 或 None
        """
        return self._ratingBox.currentData()

    def getFavoriteAction(self) -> str:
        """
        返回收藏状态的处理方式。

        :return: unchanged / set / unset
        """
        return str(self._favoriteBox.currentData() or FAVORITE_UNCHANGED)


class FolderPickerDialog(QDialog):
    """以树形结构选择分类路径。"""

    def __init__(
        self,
        folderNodes,
        title: str = "选择文件夹",
        allowNone: bool = True,
        parent=None,
    ) -> None:
        """
        构造分类选择对话框。

        :param folderNodes: 分类树顶层节点
        :param title: 窗口标题
        :param allowNone: 是否允许选择「未分类」
        :param parent: 父控件
        """
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(420, 520)
        self._path: list[str] | None = None

        self._tree = QTreeWidget(self)
        self._tree.setHeaderHidden(True)
        self._tree.setIndentation(12)
        rootItem = QTreeWidgetItem([appConfig.UNCATEGORIZED_LABEL])
        rootItem.setData(0, Qt.UserRole, [])
        self._tree.addTopLevelItem(rootItem)
        for node in folderNodes:
            self._tree.addTopLevelItem(_buildTreeItem(node))
        self._tree.expandAll()
        self._tree.setCurrentItem(rootItem)
        self._tree.itemDoubleClicked.connect(lambda _item, _column: self._onAccept())

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, self)
        buttons.button(QDialogButtonBox.Ok).setText("确定")
        buttons.button(QDialogButtonBox.Cancel).setText("取消")
        buttons.accepted.connect(self._onAccept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(styles.MARGIN_BLOCK, styles.MARGIN_BLOCK,
                                  styles.MARGIN_BLOCK, styles.MARGIN_BLOCK)
        layout.addWidget(self._tree, 1)
        if allowNone:
            hint = QLabel("选择「未分类」可把素材移出所有分类。", self)
            hint.setWordWrap(True)
            layout.addWidget(hint)
        layout.addWidget(buttons)

    def _onAccept(self) -> None:
        """记录选中路径并接受对话框。"""
        item = self._tree.currentItem()
        if item is None:
            self.reject()
            return
        path = item.data(0, Qt.UserRole)
        self._path = list(path) if isinstance(path, list) else []
        self.accept()

    def getSelectedPath(self) -> list[str] | None:
        """
        返回选中的分类路径。

        :return: 路径列表；用户取消时为 None
        """
        return self._path


class IntegrityDialog(QDialog):
    """展示库完整性检查结果，并允许清理未引用文件。"""

    def __init__(self, report, parent=None) -> None:
        """
        构造检查结果对话框。

        :param report: `IntegrityReport` 实例
        :param parent: 父控件
        """
        super().__init__(parent)
        self.setWindowTitle("检查库完整性")
        self.resize(640, 520)
        self._checkBoxes: list[tuple[str, QCheckBox]] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(styles.MARGIN_BLOCK, styles.MARGIN_BLOCK,
                                  styles.MARGIN_BLOCK, styles.MARGIN_BLOCK)
        layout.setSpacing(styles.MARGIN_BLOCK)

        layout.addWidget(self._buildSummary(report))

        if report.unreferenced:
            hint = QLabel("以下文件未被任何素材引用，勾选后可删除（默认不勾选）：", self)
            hint.setWordWrap(True)
            layout.addWidget(hint)
            for fileName in report.unreferenced:
                checkbox = QCheckBox(fileName, self)
                checkbox.setChecked(False)
                self._checkBoxes.append((fileName, checkbox))
                layout.addWidget(checkbox)

        if report.hashMismatch:
            mismatch = QLabel("内容与记录不一致：" + "、".join(report.hashMismatch[:10]), self)
            mismatch.setWordWrap(True)
            layout.addWidget(mismatch)

        if report.unknownDirs:
            unknown = QLabel("库目录中出现子目录：" + "、".join(report.unknownDirs[:10]), self)
            unknown.setWordWrap(True)
            layout.addWidget(unknown)

        buttons = QDialogButtonBox(QDialogButtonBox.Close, self)
        buttons.button(QDialogButtonBox.Close).setText("关闭")
        buttons.rejected.connect(self.reject)
        if report.unreferenced:
            deleteButton = buttons.addButton("删除勾选文件", QDialogButtonBox.DestructiveRole)
            deleteButton.clicked.connect(self.accept)
        layout.addWidget(buttons)

    def _buildSummary(self, report) -> QLabel:
        """
        生成结论摘要。

        :param report: 检查结果
        :return: 摘要标签
        """
        if report.isClean():
            text = "素材库状态正常：索引与文件一致，没有未引用文件。"
        else:
            text = (
                f"丢失文件 {len(report.missing)} 项 · "
                f"未引用文件 {len(report.unreferenced)} 个 · "
                f"哈希不一致 {len(report.hashMismatch)} 项"
            )
        label = QLabel(text, self)
        label.setWordWrap(True)
        return label

    def getFilesToDelete(self) -> list[str]:
        """
        返回被勾选的未引用文件。

        :return: 文件名列表
        """
        return [name for name, checkbox in self._checkBoxes if checkbox.isChecked()]


def _buildTreeItem(node) -> QTreeWidgetItem:
    """
    递归把分类树节点转为树控件条目。

    :param node: 分类树节点
    :return: 树控件条目
    """
    item = QTreeWidgetItem([node.name])
    item.setData(0, Qt.UserRole, list(node.path))
    for child in node.getSortedChildren():
        item.addChild(_buildTreeItem(child))
    return item


def _splitTags(text: str) -> list[str]:
    """
    把用户输入的标签文本切分为列表。

    :param text: 原始输入
    :return: 标签列表
    """
    normalized = text.replace("，", ",").replace("、", ",").replace(",", " ")
    return [part.strip() for part in normalized.split() if part.strip()]


class MetaDialog(QDialog):
    """编辑文件型素材的元信息（名称、分类、标签、备注）。"""

    def __init__(
        self,
        material,
        folderOptions: list[list[str]],
        parent=None,
    ) -> None:
        """
        构造元信息编辑对话框。

        :param material: 待编辑素材
        :param folderOptions: 可选分类路径
        :param parent: 父控件
        """
        super().__init__(parent)
        self.setWindowTitle("编辑元信息")
        self.resize(520, 280)

        self._nameEdit = QLineEdit(self)
        self._nameEdit.setMaxLength(appConfig.MAX_NAME_LENGTH)
        self._nameEdit.setText(material.name)

        self._categoryBox = QComboBox(self)
        self._categoryBox.setEditable(True)
        self._categoryBox.addItem(appConfig.UNCATEGORIZED_LABEL, [])
        for path in folderOptions:
            self._categoryBox.addItem(" / ".join(path), list(path))
        for index in range(self._categoryBox.count()):
            if self._categoryBox.itemData(index) == list(material.categoryPath):
                self._categoryBox.setCurrentIndex(index)
                break
        else:
            self._categoryBox.setEditText(material.getCategoryText())

        self._tagsEdit = QLineEdit(self)
        self._tagsEdit.setPlaceholderText("以逗号或空格分隔")
        self._tagsEdit.setText("、".join(material.tags))

        self._noteEdit = QLineEdit(self)
        self._noteEdit.setMaxLength(appConfig.MAX_NOTE_LENGTH)
        self._noteEdit.setText(material.note)

        self._ratingBox = QComboBox(self)
        self._ratingBox.addItem("未评分", 0)
        for stars in range(1, 6):
            self._ratingBox.addItem("★" * stars, stars)
        self._ratingBox.setCurrentIndex(max(0, min(5, int(material.rating))))

        self._sourceEdit = QLineEdit(self)
        self._sourceEdit.setMaxLength(200)
        self._sourceEdit.setPlaceholderText("素材出处，如网址、项目名或拍摄地点")
        self._sourceEdit.setText(material.source)

        self._authorEdit = QLineEdit(self)
        self._authorEdit.setMaxLength(40)
        self._authorEdit.setPlaceholderText("创作者或拍摄者")
        self._authorEdit.setText(material.author)

        form = QFormLayout()
        form.addRow("名称", self._nameEdit)
        form.addRow("分类", self._categoryBox)
        form.addRow("标签", self._tagsEdit)
        form.addRow("评分", self._ratingBox)
        form.addRow("来源", self._sourceEdit)
        form.addRow("作者", self._authorEdit)
        form.addRow("备注", self._noteEdit)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, self)
        buttons.button(QDialogButtonBox.Ok).setText("保存")
        buttons.button(QDialogButtonBox.Cancel).setText("取消")
        buttons.accepted.connect(self._onAccept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(styles.MARGIN_BLOCK, styles.MARGIN_BLOCK,
                                  styles.MARGIN_BLOCK, styles.MARGIN_BLOCK)
        layout.addLayout(form)
        layout.addStretch(1)
        layout.addWidget(buttons)

    def _onAccept(self) -> None:
        """校验名称非空后接受对话框。"""
        if not self.getName():
            return
        self.accept()

    def getName(self) -> str:
        """
        返回素材名称。

        :return: 名称
        """
        return self._nameEdit.text().strip()

    def getCategoryPath(self) -> list[str]:
        """
        返回分类路径。

        :return: 路径列表
        """
        data = self._categoryBox.currentData()
        if isinstance(data, list):
            return list(data)
        text = self._categoryBox.currentText().strip()
        if not text or text == appConfig.UNCATEGORIZED_LABEL:
            return []
        return [segment.strip() for segment in text.split("/") if segment.strip()]

    def getTags(self) -> list[str]:
        """
        返回标签列表。

        :return: 标签
        """
        return _splitTags(self._tagsEdit.text())

    def getRating(self) -> int:
        """
        返回评分（0–5）。

        :return: 星级
        """
        data = self._ratingBox.currentData()
        return int(data) if isinstance(data, int) else 0

    def getSource(self) -> str:
        """
        返回来源。

        :return: 文本
        """
        return self._sourceEdit.text().strip()

    def getAuthor(self) -> str:
        """
        返回作者。

        :return: 文本
        """
        return self._authorEdit.text().strip()

    def getNote(self) -> str:
        """
        返回备注。

        :return: 备注文本
        """
        return self._noteEdit.text().strip()
