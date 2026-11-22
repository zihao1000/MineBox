"""
菜单栏右侧的搜索区。

作为 `QMenuBar` 的角落区域存在——不引入独立工具栏，
整个窗口顶部仍然只有一行菜单栏。视图切换已移到状态栏（图标按钮）。
"""

from __future__ import annotations

from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtWidgets import QHBoxLayout, QLineEdit, QWidget

from app.ui import styles


def createSearchBox(parent) -> QLineEdit:
    """
    构建固定宽度的搜索框。

    注意不要重写 `QLineEdit.sizeHint` 来固定宽度：带自定义 `sizeHint`
    的输入框与布局中的 stretch 组合时，Qt 布局引擎会反复请求尺寸并触发
    内部崩溃（实测退出码 127、无任何报错）。在 QHBoxLayout 中，
    `setFixedWidth` 会被完全尊重，无需重写。

    :param parent: 父控件
    :return: 搜索框
    """
    box = QLineEdit(parent)
    box.setFixedWidth(styles.SEARCH_BOX_WIDTH)
    return box


class ExplorerBar(QWidget):
    """菜单栏右侧的搜索区。"""

    searchChanged = pyqtSignal(str)

    def __init__(self, parent=None) -> None:
        """
        构造导航区。

        :param parent: 父控件
        """
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(
            styles.MARGIN_CONTROL, 0, styles.MARGIN_CONTROL, 0
        )
        layout.setSpacing(styles.MARGIN_CONTROL)

        layout.addStretch(1)

        self._searchBox = createSearchBox(self)
        self._searchBox.setPlaceholderText("搜索名称、标签或分类")
        self._searchBox.setClearButtonEnabled(True)
        self._searchBox.textChanged.connect(self.searchChanged.emit)
        layout.addWidget(self._searchBox)

    def getSearchBox(self) -> QLineEdit:
        """
        返回搜索框，供主窗口安装事件过滤器。

        :return: 搜索框
        """
        return self._searchBox
