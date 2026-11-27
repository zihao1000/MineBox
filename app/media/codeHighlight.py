"""
语言标识到 QScintilla lexer 的映射。

本模块只负责「语言标识 → lexer 实例」，不设置任何颜色：配色属于界面层，
由 `ui/themeManager.py` 按当前主题施加，以免 media 层反向依赖 ui 层。
"""

from __future__ import annotations

import logging

from PyQt5 import Qsci

logger = logging.getLogger(__name__)

_LEXER_FACTORIES: dict[str, type] = {
    "python": Qsci.QsciLexerPython,
    "javascript": Qsci.QsciLexerJavaScript,
    "html": Qsci.QsciLexerHTML,
    "css": Qsci.QsciLexerCSS,
    "cpp": Qsci.QsciLexerCPP,
    "sql": Qsci.QsciLexerSQL,
    "markdown": Qsci.QsciLexerMarkdown,
    "bash": Qsci.QsciLexerBash,
    "batch": Qsci.QsciLexerBatch,
}


def createLexer(language: str | None) -> QsciLexer | None:
    """
    按语言标识创建 lexer 实例。

    未收录的语言返回 None，界面应退化为纯文本显示，
    不得为此引入额外的着色方案。

    :param language: 语言标识，如 "python"
    :return: `QsciLexer` 实例，或 None
    """
    if not language:
        return None
    factory = _LEXER_FACTORIES.get(language.lower())
    if factory is None:
        return None
    try:
        return factory()
    except (RuntimeError, TypeError) as error:
        logger.warning("lexer 创建失败（%s）：%s", language, error)
        return None
