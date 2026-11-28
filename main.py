"""
应用入口：装配依赖、确定素材库位置并启动界面。

启动顺序为：创建 QApplication → 切换 Fusion 样式 → 读取配置并应用主题 →
确定库目录 → 初始化日志 → 加载素材库 → 显示主窗口。
"""

from __future__ import annotations

import logging
import os
import sys
import uuid
from logging.handlers import RotatingFileHandler
from pathlib import Path

from PyQt5.QtGui import QIcon
from PyQt5.QtWidgets import QApplication, QFileDialog, QMessageBox

import app.config as appConfig
from app.core.repository import MaterialRepository
from app.storage.configStore import loadConfig, saveConfig
from app.storage.libraryStore import (
    LibraryData,
    LibraryFormatError,
    LibrarySourceError,
    LibraryStore,
)
from app.ui import themeManager
from app.ui.mainWindow import MainWindow

logger = logging.getLogger(__name__)

LOG_MAX_BYTES = 2 * 1024 * 1024
LOG_BACKUP_COUNT = 2


def setupLogging(libraryRoot: Path) -> None:
    """
    初始化日志：写入库根目录下的 app.log，单文件 2MB，保留 2 个历史文件。

    :param libraryRoot: 库根目录
    """
    formatter = logging.Formatter(
        "%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    rootLogger = logging.getLogger()
    rootLogger.setLevel(logging.INFO)

    try:
        fileHandler = RotatingFileHandler(
            libraryRoot / appConfig.LOG_FILENAME,
            maxBytes=LOG_MAX_BYTES,
            backupCount=LOG_BACKUP_COUNT,
            encoding="utf-8",
        )
        fileHandler.setFormatter(formatter)
        rootLogger.addHandler(fileHandler)
    except OSError as error:
        sys.stderr.write(f"日志文件无法创建：{error}\n")

    consoleHandler = logging.StreamHandler()
    consoleHandler.setFormatter(formatter)
    rootLogger.addHandler(consoleHandler)


def isForbiddenRoot(path: Path) -> bool:
    """
    判断目录是否被禁止用作库位置（盘符根目录或程序目录）。

    :param path: 候选目录
    :return: 禁止返回 True
    """
    try:
        resolved = path.resolve()
    except OSError:
        return True
    if resolved.parent == resolved:
        return True
    try:
        programDir = Path(sys.argv[0]).resolve().parent
    except OSError:
        return False
    return resolved == programDir


def resolveLibraryRoot(config: dict) -> Path | None:
    """
    确定本次使用的素材库位置。

    已记录的库目录不可访问时，提示用户在「重试 / 重新选择目录 / 退出」中选择，
    绝不自动新建空库覆盖原配置。

    :param config: 界面配置
    :return: 库根目录；用户选择退出时返回 None
    """
    stored = str(config.get("libraryRoot") or "").strip()
    if stored:
        root = Path(stored)
        if root.is_dir() and os.access(root, os.W_OK):
            return root
        return _promptUnavailableRoot(config, root)

    return _promptFirstRunRoot(config)


def _promptUnavailableRoot(config: dict, root: Path) -> Path | None:
    """
    处理「已记录的库目录不可用」的情形。

    :param config: 界面配置
    :param root: 不可用的目录
    :return: 选择结果，退出时为 None
    """
    while True:
        box = QMessageBox()
        box.setIcon(QMessageBox.Warning)
        box.setWindowTitle("素材库位置不可用")
        box.setText(f"无法访问素材库目录：\n{root}")
        box.setInformativeText("请选择重试、重新选择目录，或退出程序。")
        retryButton = box.addButton("重试", QMessageBox.AcceptRole)
        reselectButton = box.addButton("重新选择目录", QMessageBox.ActionRole)
        box.addButton("退出", QMessageBox.RejectRole)
        box.exec_()

        clicked = box.clickedButton()
        if clicked is retryButton:
            if root.is_dir() and os.access(root, os.W_OK):
                return root
            continue
        if clicked is reselectButton:
            selected = _promptFirstRunRoot(config)
            if selected is not None:
                return selected
            continue
        return None


def _promptFirstRunRoot(config: dict) -> Path | None:
    """
    首次启动或重新选择时，让用户指定库目录。

    :param config: 界面配置
    :return: 库根目录；用户取消选择且默认目录可用时返回默认目录
    """
    suggested = appConfig.getDefaultLibraryRoot()
    while True:
        directory = QFileDialog.getExistingDirectory(
            None, "选择素材库位置", str(suggested.parent)
        )
        if not directory:
            return _createDefaultRoot(suggested)

        root = Path(directory)
        if isForbiddenRoot(root):
            QMessageBox.warning(None, "位置不可用", "不能选择盘符根目录或程序所在目录。")
            continue

        if root.exists() and any(root.iterdir()):
            if not (root / appConfig.LIBRARY_FILENAME).is_file():
                answer = QMessageBox.question(
                    None,
                    "目录非空",
                    "该目录中已有其他文件，但还没有素材库配置。\n是否在此新建素材库？"
                    "（已有文件不会被自动导入）",
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No,
                )
                if answer != QMessageBox.Yes:
                    continue

        try:
            root.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            QMessageBox.warning(None, "位置不可用", f"目录无法创建：\n{error}")
            continue
        return root


def _createDefaultRoot(suggested: Path) -> Path | None:
    """
    用户取消选择时，尝试使用默认目录。

    :param suggested: 默认目录
    :return: 默认目录；无法创建时返回 None
    """
    try:
        suggested.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        QMessageBox.critical(None, "无法创建目录", f"默认素材库目录无法创建：\n{error}")
        return None
    return suggested


def main() -> int:
    """
    程序入口。

    :return: 进程退出码
    """
    application = QApplication(sys.argv)
    application.setStyle("Fusion")
    application.setApplicationName(appConfig.APP_NAME)
    # 图标必须设在 QApplication 上：仅设窗口图标时任务栏有时仍显示 Qt 默认图标。
    # 双主题：深色模式用深底图标、浅色模式用浅底图标（窗口层还会随主题再切换一次）
    initialTheme = str(loadConfig().get("theme", themeManager.THEME_SYSTEM))
    isDark = themeManager.resolveTheme(initialTheme) == themeManager.THEME_DARK
    iconPath = appConfig.APP_ICON_DARK if isDark else appConfig.APP_ICON_LIGHT
    if iconPath.exists():
        application.setWindowIcon(QIcon(str(iconPath)))
    else:
        logger.warning("应用图标缺失：%s", iconPath)

    config = loadConfig()
    themeManager.applyTheme(application, str(config.get("theme", themeManager.THEME_SYSTEM)))

    libraryRoot = resolveLibraryRoot(config)
    if libraryRoot is None:
        return 0

    if str(config.get("libraryRoot") or "") != str(libraryRoot):
        config["libraryRoot"] = str(libraryRoot)
        saveConfig(config)

    setupLogging(libraryRoot)
    logger.info("启动，素材库位置：%s", libraryRoot)

    store = LibraryStore(libraryRoot)
    try:
        store.ensureRoot()
        if not store.exists():
            store.save(LibraryData(libraryId=uuid.uuid4().hex))
            logger.info("已初始化空素材库")
    except (LibrarySourceError, OSError) as error:
        QMessageBox.critical(None, "无法初始化素材库", str(error))
        return 1

    repository = MaterialRepository(store)
    window = MainWindow(repository, config)

    formatWarning: str | None = None
    try:
        window.loadLibrary()
    except LibraryFormatError as error:
        formatWarning = str(error)
        window.loadLibrary()
    except LibrarySourceError as error:
        QMessageBox.critical(None, "无法打开素材库", str(error))
        return 1

    window.show()
    if formatWarning:
        QMessageBox.warning(window, "素材库已重置", formatWarning)

    return application.exec_()


if __name__ == "__main__":
    sys.exit(main())
