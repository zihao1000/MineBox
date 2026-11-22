"""
代码素材的新建与编辑对话框。

正文使用 `QsciScintilla`，按所选语言绑定 lexer 并施加当前主题配色；
对话框只负责收集输入，校验与落盘由调用方完成。
"""

from __future__ import annotations

from pathlib import Path

from PyQt5 import Qsci
from PyQt5.QtGui import QFont
from PyQt5.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLineEdit,
    QMessageBox,
    QVBoxLayout,
)

import app.config as appConfig
from app.media.codeHighlight import createLexer
from app.models.material import Material
from app.ui import styles, themeManager

LANGUAGE_OPTIONS = (
    ("python", "Python"),
    ("javascript", "JavaScript / JSON"),
    ("html", "HTML"),
    ("css", "CSS"),
    ("cpp", "C / C++ / Java / Go / Rust"),
    ("sql", "SQL"),
    ("markdown", "Markdown"),
    ("bash", "Shell"),
    ("batch", "批处理"),
    ("yaml", "YAML / TOML"),
    ("text", "纯文本"),
)


class CodeMaterialDialog(QDialog):
    """新建或编辑一条代码素材。"""

    def __init__(
        self,
        themeName: str,
        folderOptions: list[list[str]],
        material: Material | None = None,
        defaultCategory: list[str] | None = None,
        parent=None,
    ) -> None:
        """
        构造对话框。

        :param themeName: 当前主题设置值
        :param folderOptions: 可选分类路径，供下拉框列出
        :param material: 待编辑的素材；为 None 表示新建
        :param defaultCategory: 新建时的默认分类
        :param parent: 父控件
        """
        super().__init__(parent)
        self._theme = themeName
        self._material = material
        self._folderOptions = [list(path) for path in folderOptions]
        self._lexer = None

        self.setWindowTitle("编辑代码素材" if material else "新建代码素材")
        self.resize(820, 620)

        self._nameEdit = QLineEdit(self)
        self._nameEdit.setMaxLength(appConfig.MAX_NAME_LENGTH)
        self._languageBox = QComboBox(self)
        for value, label in LANGUAGE_OPTIONS:
            self._languageBox.addItem(label, value)
        self._categoryBox = QComboBox(self)
        self._categoryBox.setEditable(True)
        self._categoryBox.addItem(appConfig.UNCATEGORIZED_LABEL, [])
        for path in self._folderOptions:
            self._categoryBox.addItem(" / ".join(path), list(path))
        self._tagsEdit = QLineEdit(self)
        self._tagsEdit.setPlaceholderText("以逗号或空格分隔")
        self._noteEdit = QLineEdit(self)
        self._noteEdit.setMaxLength(appConfig.MAX_NOTE_LENGTH)

        self._editor = Qsci.QsciScintilla(self)
        self._configureEditor()

        form = QFormLayout()
        form.addRow("名称", self._nameEdit)
        form.addRow("语言", self._languageBox)
        form.addRow("分类", self._categoryBox)
        form.addRow("标签", self._tagsEdit)
        form.addRow("备注", self._noteEdit)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, self)
        buttons.button(QDialogButtonBox.Ok).setText("保存")
        buttons.button(QDialogButtonBox.Cancel).setText("取消")
        buttons.accepted.connect(self._onAccept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(styles.MARGIN_BLOCK, styles.MARGIN_BLOCK,
                                  styles.MARGIN_BLOCK, styles.MARGIN_BLOCK)
        layout.setSpacing(styles.MARGIN_BLOCK)
        layout.addLayout(form)
        layout.addWidget(self._editor, 1)
        layout.addWidget(buttons)

        self._fillFromMaterial(defaultCategory)
        self._languageBox.currentIndexChanged.connect(self._applyLexer)
        self._applyLexer()

    def _configureEditor(self) -> None:
        """设置编辑器的基础行为。"""
        self._editor.setUtf8(True)
        self._editor.setMarginType(0, Qsci.QsciScintilla.NumberMargin)
        self._editor.setMarginWidth(0, "00000")
        self._editor.setTabWidth(4)
        self._editor.setIndentationsUseTabs(False)
        self._editor.setBraceMatching(Qsci.QsciScintilla.SloppyBraceMatch)
        self._editor.setAutoIndent(True)
        self._editor.setWrapMode(Qsci.QsciScintilla.WrapNone)
        self._editor.setFont(QFont(styles.CODE_FONT_FAMILY, styles.CODE_FONT_SIZE))

    def _fillFromMaterial(self, defaultCategory: list[str] | None) -> None:
        """
        用既有素材或默认分类填充表单。

        :param defaultCategory: 新建时的默认分类
        """
        if self._material is None:
            category = list(defaultCategory or [])
            self._setCategorySelection(category)
            return

        self._nameEdit.setText(self._material.name)
        self._tagsEdit.setText("、".join(self._material.tags))
        self._noteEdit.setText(self._material.note)
        self._editor.setText(self._material.content or "")
        self._setCategorySelection(list(self._material.categoryPath))
        language = (self._material.language or "text").lower()
        index = self._languageBox.findData(language)
        if index >= 0:
            self._languageBox.setCurrentIndex(index)

    def _setCategorySelection(self, categoryPath: list[str]) -> None:
        """
        在下拉框中选中指定分类，不存在时填入可编辑文本。

        :param categoryPath: 分类路径
        """
        for index in range(self._categoryBox.count()):
            if self._categoryBox.itemData(index) == categoryPath:
                self._categoryBox.setCurrentIndex(index)
                return
        self._categoryBox.setEditText(" / ".join(categoryPath) if categoryPath else "")

    def _applyLexer(self) -> None:
        """按当前语言切换 lexer 并重新上色。"""
        language = self.getLanguage()
        self._lexer = createLexer(language)
        self._editor.setLexer(self._lexer)
        themeManager.styleCodeEditor(self._editor, self._lexer, self._theme)

    def _onAccept(self) -> None:
        """校验输入后接受对话框。"""
        if not self.getName():
            QMessageBox.warning(self, "无法保存", "素材名称不能为空。")
            return
        if not self.getContent().strip():
            QMessageBox.warning(self, "无法保存", "代码内容不能为空。")
            return
        self.accept()

    def setTheme(self, themeName: str) -> None:
        """
        应用主题。

        :param themeName: 主题设置值
        """
        self._theme = themeName
        themeManager.styleCodeEditor(self._editor, self._lexer, themeName)

    def getName(self) -> str:
        """
        返回素材名称。

        :return: 名称文本
        """
        return self._nameEdit.text().strip()

    def getContent(self) -> str:
        """
        返回代码正文。

        :return: 正文文本
        """
        return self._editor.text()

    def getLanguage(self) -> str:
        """
        返回所选语言标识。

        :return: 语言标识
        """
        return str(self._languageBox.currentData() or "text")

    def getCategoryPath(self) -> list[str]:
        """
        返回所选分类路径。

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
        返回解析后的标签列表。

        :return: 标签列表
        """
        raw = self._tagsEdit.text().replace("，", ",").replace("、", ",")
        parts = raw.replace(",", " ").split()
        return [part.strip() for part in parts if part.strip()]

    def getNote(self) -> str:
        """
        返回备注文本。

        :return: 备注
        """
        return self._noteEdit.text().strip()

    def setSourcePathHint(self, path: Path) -> None:
        """
        把文件路径填入名称框，作为新建代码素材的默认名称。

        :param path: 源文件路径
        """
        if not self._nameEdit.text():
            self._nameEdit.setText(path.stem[: appConfig.MAX_NAME_LENGTH])

