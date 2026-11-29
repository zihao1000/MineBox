"""
全局常量：路径、上限与扩展名映射。

本模块只提供常量与不产生副作用的纯函数，不持有运行时状态，
也不导入除标准库之外的任何模块。
"""

from __future__ import annotations

import builtins
import os
import sys
from pathlib import Path

APP_NAME = "MineBox"

# 版本标识：V=标准版本号、D=时间版本号、C=第几次更新、E=版本类型
APP_VERSION = "1.0"          # V：标准版本号
APP_VERSION_DATE = "26.0"    # D：时间版本号
APP_VERSION_UPDATE = 1       # C：第几次更新
APP_EDITION = "Basic"        # E：版本类型
def _resolveAssetDir() -> Path:
    """
    返回图标等随包资源的所在目录。

    兼容三种运行形态：源码运行、PyInstaller、Nuitka standalone/onefile。
    Nuitka 会在编译后的可执行文件中注入内建变量 `__nuitka_binary_dir`，
    standalone 指向发行目录，onefile 指向临时解包目录。

    :return: assets 目录路径
    """
    packedRoot = getattr(sys, "_MEIPASS", None)
    if packedRoot:
        return Path(packedRoot) / "assets"

    nuitkaRoot = getattr(builtins, "__nuitka_binary_dir", None)
    if nuitkaRoot:
        return Path(nuitkaRoot) / "assets"

    return Path(__file__).resolve().parent.parent / "assets"


ASSET_DIR = _resolveAssetDir()
APP_ICON_DARK = ASSET_DIR / "app-dark.ico"
APP_ICON_LIGHT = ASSET_DIR / "app-light.ico"
# 兼容旧名：默认指向深色版
APP_ICON_PATH = APP_ICON_DARK

APP_VERSION_TEXT = (
    f"V {APP_VERSION}  D {APP_VERSION_DATE}  "
    f"C {APP_VERSION_UPDATE}  E {APP_EDITION}"
)

SCHEMA_VERSION = 1
LIBRARY_FILENAME = "library.json"
LOG_FILENAME = "app.log"
# 配置目录名**不要**随产品英文名改动：%APPDATA%\素材管理器\ 下已有用户配置
# （主题、窗格布局、最近库、评分快捷键等），改名等于让所有用户配置归零。
# 如需迁移，必须先写迁移逻辑，而不是直接改这个常量。
CONFIG_DIR_NAME = "素材管理器"
CONFIG_FILENAME = "config.json"

THUMB_MAX_EDGE = 320
THUMB_QUALITY = 82
MAX_FILE_SIZE = 1024 ** 3
MAX_BACKUP_COUNT = 10
MAX_CORRUPT_COUNT = 5
MAX_NAME_LENGTH = 120
MAX_CATEGORY_SEGMENT = 20
MAX_TAG_LENGTH = 20
MAX_NOTE_LENGTH = 200
MAX_CODE_LENGTH = 100_000

KIND_IMAGE = "image"
KIND_VIDEO = "video"
KIND_AUDIO = "audio"
KIND_CODE = "code"

KIND_LABELS = {
    KIND_IMAGE: "图片",
    KIND_VIDEO: "视频",
    KIND_AUDIO: "音频",
    KIND_CODE: "代码",
}

FILE_KINDS = (KIND_IMAGE, KIND_VIDEO, KIND_AUDIO)

IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".svg")
VIDEO_EXTENSIONS = (".mp4", ".mov", ".avi", ".mkv", ".webm", ".wmv")
AUDIO_EXTENSIONS = (".mp3", ".wav", ".flac", ".m4a", ".ogg", ".aac")
CODE_EXTENSIONS = (
    ".py", ".js", ".ts", ".sql", ".html", ".css", ".json", ".md",
    ".sh", ".bat", ".ps1", ".c", ".h", ".cpp", ".java", ".go", ".rs",
    ".yaml", ".toml",
)

EXTENSION_KIND_MAP: dict[str, str] = {
    **{extension: KIND_IMAGE for extension in IMAGE_EXTENSIONS},
    **{extension: KIND_VIDEO for extension in VIDEO_EXTENSIONS},
    **{extension: KIND_AUDIO for extension in AUDIO_EXTENSIONS},
    **{extension: KIND_CODE for extension in CODE_EXTENSIONS},
}

# 代码素材按扩展名推断语言标识，与 §7.3 的 lexer 映射表一致
EXTENSION_LANGUAGE_MAP: dict[str, str] = {
    ".py": "python",
    ".js": "javascript",
    ".ts": "javascript",
    ".json": "javascript",
    ".html": "html",
    ".css": "css",
    ".c": "cpp",
    ".h": "cpp",
    ".cpp": "cpp",
    ".java": "cpp",
    ".go": "cpp",
    ".rs": "cpp",
    ".sql": "sql",
    ".md": "markdown",
    ".sh": "bash",
    ".bat": "batch",
    ".ps1": "batch",
    ".yaml": "yaml",
    ".toml": "yaml",
}

UNCATEGORIZED_LABEL = "未分类"
MISSING_LABEL = "文件丢失"


def getKindByExtension(extension: str) -> str | None:
    """
    按扩展名判定素材类型。

    大小写不敏感；未收录的扩展名返回 None，由调用方决定是否按文本导入。

    :param extension: 带点扩展名，如 ".png"
    :return: 类型标识，或 None
    """
    return EXTENSION_KIND_MAP.get(extension.lower())


def getLanguageByExtension(extension: str) -> str:
    """
    按扩展名推断代码素材的语言标识。

    :param extension: 带点扩展名
    :return: 语言标识，未收录时为 "text"
    """
    return EXTENSION_LANGUAGE_MAP.get(extension.lower(), "text")


def getConfigDir() -> Path:
    """
    返回界面配置目录，必要时创建。

    :return: 配置目录路径
    """
    base = os.environ.get("APPDATA") or str(Path.home())
    directory = Path(base) / CONFIG_DIR_NAME
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def getConfigPath() -> Path:
    """
    返回界面配置文件路径。

    :return: config.json 的完整路径
    """
    return getConfigDir() / CONFIG_FILENAME


def getDefaultLibraryRoot() -> Path:
    """
    返回默认建议的素材库位置。

    :return: 用户文档下的「MineBox库」目录
    """
    return Path.home() / "Documents" / "MineBox库"
