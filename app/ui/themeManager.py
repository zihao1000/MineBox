"""
主题：系统深浅探测、调色板构建与代码区配色。

界面上的颜色一律从这里取，控件内不得写死色值——否则深色模式必然
出现「只变一半」。切换主题的实现是替换 `QApplication` 的调色板，
不使用全局样式表。
"""

from __future__ import annotations

import logging

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QColor, QPalette

logger = logging.getLogger(__name__)

THEME_SYSTEM = "system"
THEME_LIGHT = "light"
THEME_DARK = "dark"

LIGHT_COLORS: dict[str, str] = {
    "window": "#f5f5f5",
    "base": "#ffffff",
    "altBase": "#fafafa",
    "text": "#1f1f1f",
    "subText": "#6b6b6b",
    "border": "#d8d8d8",
    "highlight": "#0078d4",
    "highlightText": "#ffffff",
    "hover": "#eaeaea",
    "button": "#f0f0f0",
    "buttonText": "#1f1f1f",
    "thumbBackdrop": "#e8e8e8",
    "warning": "#b3261e",
    "disabledText": "#a6a6a6",
    "mid": "#b8b8b8",
    "midLight": "#e0e0e0",
    "dark": "#9a9a9a",
    "light": "#ffffff",
    "shadow": "#7a7a7a",
}

DARK_COLORS: dict[str, str] = {
    "window": "#1e1e1e",
    "base": "#252526",
    "altBase": "#2a2a2c",
    "text": "#e6e6e6",
    "subText": "#9d9d9d",
    "border": "#3c3c3c",
    "highlight": "#0a84ff",
    "highlightText": "#ffffff",
    "hover": "#2d2d30",
    "button": "#2d2d30",
    "buttonText": "#e6e6e6",
    "thumbBackdrop": "#1a1a1a",
    "warning": "#f2b8b5",
    "disabledText": "#6b6b6b",
    "mid": "#6a6a6a",
    "midLight": "#4a4a4a",
    "dark": "#5a5a5a",
    "light": "#3c3c3c",
    "shadow": "#000000",
}

CODE_COLORS: dict[str, dict[str, str]] = {
    THEME_LIGHT: {
        "paper": "#ffffff",
        "text": "#1f1f1f",
        "keyword": "#0000ff",
        "string": "#a31515",
        "comment": "#008000",
        "number": "#098658",
        "margin": "#e8e8e8",
        "caret": "#1f1f1f",
        "selection": "#cfe4fb",
    },
    THEME_DARK: {
        "paper": "#1e1e1e",
        "text": "#d4d4d4",
        "keyword": "#569cd6",
        "string": "#ce9178",
        "comment": "#6a9955",
        "number": "#b5cea8",
        "margin": "#252526",
        "caret": "#d4d4d4",
        "selection": "#264f78",
    },
}

MAX_LEXER_STYLE = 100


def resolveTheme(themeName: str) -> str:
    """
    把主题设置解析为具体的浅色或深色。

    :param themeName: "system" / "light" / "dark"
    :return: 解析后的 "light" 或 "dark"
    """
    if themeName == THEME_LIGHT:
        return THEME_LIGHT
    if themeName == THEME_DARK:
        return THEME_DARK
    return detectSystemTheme()


def detectSystemTheme() -> str:
    """
    读取 Windows 系统的应用深浅色设置。

    仅读取一次注册表；系统主题在运行中改变时不监听，重启本程序生效。

    :return: "dark" 或 "light"
    """
    try:
        import winreg

        keyPath = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, keyPath) as key:
            value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
            return THEME_LIGHT if int(value) != 0 else THEME_DARK
    except (OSError, ImportError, ValueError) as error:
        logger.info("无法读取系统主题，按浅色处理：%s", error)
        return THEME_LIGHT


def getColors(themeName: str) -> dict[str, str]:
    """
    返回解析后的界面色板。

    :param themeName: 主题设置值
    :return: 颜色字典
    """
    return DARK_COLORS if resolveTheme(themeName) == THEME_DARK else LIGHT_COLORS


def getCodeColors(themeName: str) -> dict[str, str]:
    """
    返回解析后的代码区色板。

    :param themeName: 主题设置值
    :return: 颜色字典
    """
    return CODE_COLORS[resolveTheme(themeName)]


def buildPalette(themeName: str) -> QPalette:
    """
    按主题构建调色板。

    :param themeName: 主题设置值
    :return: 可直接设置到 QApplication 的调色板
    """
    colors = getColors(themeName)
    palette = QPalette()
    palette.setColor(QPalette.Window, QColor(colors["window"]))
    palette.setColor(QPalette.WindowText, QColor(colors["text"]))
    palette.setColor(QPalette.Base, QColor(colors["base"]))
    palette.setColor(QPalette.AlternateBase, QColor(colors["altBase"]))
    palette.setColor(QPalette.Text, QColor(colors["text"]))
    palette.setColor(QPalette.Button, QColor(colors["button"]))
    palette.setColor(QPalette.ButtonText, QColor(colors["buttonText"]))
    palette.setColor(QPalette.BrightText, QColor(colors["highlightText"]))
    palette.setColor(QPalette.Highlight, QColor(colors["highlight"]))
    palette.setColor(QPalette.HighlightedText, QColor(colors["highlightText"]))
    palette.setColor(QPalette.ToolTipBase, QColor(colors["base"]))
    palette.setColor(QPalette.ToolTipText, QColor(colors["text"]))
    palette.setColor(QPalette.Link, QColor(colors["highlight"]))
    palette.setColor(QPalette.Mid, QColor(colors["mid"]))
    palette.setColor(QPalette.Midlight, QColor(colors["midLight"]))
    palette.setColor(QPalette.Dark, QColor(colors["dark"]))
    palette.setColor(QPalette.Light, QColor(colors["light"]))
    palette.setColor(QPalette.Shadow, QColor(colors["shadow"]))
    palette.setColor(QPalette.PlaceholderText, QColor(colors["subText"]))
    palette.setColor(QPalette.Disabled, QPalette.Text, QColor(colors["disabledText"]))
    palette.setColor(QPalette.Disabled, QPalette.WindowText, QColor(colors["disabledText"]))
    palette.setColor(QPalette.Disabled, QPalette.ButtonText, QColor(colors["disabledText"]))
    return palette


def applyTheme(application, themeName: str) -> None:
    """
    把主题应用到整个应用。

    只替换调色板并触发重绘，不遍历控件改色；代码区的重新上色由
    各编辑器自行调用 `styleCodeEditor` 完成。

    :param application: QApplication 实例
    :param themeName: 主题设置值
    """
    application.setPalette(buildPalette(themeName))
    for widget in application.allWidgets():
        widget.update()


def styleCodeEditor(editor, lexer, themeName: str) -> None:
    """
    为代码编辑器施加当前主题的配色。

    先给 lexer 上色（按样式描述归类关键字/字符串/注释/数字），
    再设置编辑器的纸面、行号栏、光标与选区颜色。

    :param editor: QsciScintilla 实例
    :param lexer: 该编辑器当前使用的 lexer
    :param themeName: 主题设置值
    """
    colors = getCodeColors(themeName)
    uiColors = getColors(themeName)
    paper = QColor(colors["paper"])
    text = QColor(colors["text"])

    if lexer is not None:
        lexer.setDefaultPaper(paper)
        lexer.setDefaultColor(text)
        _colorLexerStyles(lexer, colors)
        editor.setLexer(lexer)

    editor.setPaper(paper)
    editor.setColor(text)
    editor.setCaretForegroundColor(QColor(colors["caret"]))
    editor.setCaretLineBackgroundColor(QColor(colors["margin"]))
    editor.setSelectionBackgroundColor(QColor(colors["selection"]))
    editor.setMarginsBackgroundColor(QColor(colors["margin"]))
    editor.setMarginsForegroundColor(QColor(uiColors["subText"]))
    editor.setFoldMarginColors(QColor(colors["margin"]), QColor(colors["margin"]))
    if lexer is not None:
        try:
            editor.recolor()
        except (AttributeError, RuntimeError) as error:
            logger.debug("recolor 调用失败，已忽略：%s", error)


def _colorLexerStyles(lexer, colors: dict[str, str]) -> None:
    """
    按样式描述给 lexer 的各类 token 上色。

    QScintilla 各 lexer 的样式编号互不相同，但都提供英文描述，
    因此按描述中的关键词归类，避免为每种语言硬编码样式编号。

    :param lexer: QsciLexer 实例
    :param colors: 代码区色板
    """
    mapping = (
        ("keyword", colors["keyword"]),
        ("comment", colors["comment"]),
        ("string", colors["string"]),
        ("number", colors["number"]),
        ("float", colors["number"]),
    )
    for style in range(MAX_LEXER_STYLE):
        try:
            description = (lexer.description(style) or "").lower()
        except (IndexError, RuntimeError):
            continue
        if not description:
            continue
        for keyword, color in mapping:
            if keyword in description:
                lexer.setColor(QColor(color), style)
                break


def getThumbBackdrop(themeName: str) -> QColor:
    """
    返回缩略图容器的底色，避免透明图与浅色底混在一起看不清。

    :param themeName: 主题设置值
    :return: 背景色
    """
    return QColor(getColors(themeName)["thumbBackdrop"])


__all__ = [
    "THEME_SYSTEM",
    "THEME_LIGHT",
    "THEME_DARK",
    "resolveTheme",
    "detectSystemTheme",
    "getColors",
    "getCodeColors",
    "getThumbBackdrop",
    "buildPalette",
    "applyTheme",
    "styleCodeEditor",
]
