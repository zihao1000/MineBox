r"""
界面配置文件（config.json）的读写。

配置固定存放于 %APPDATA%\素材管理器\config.json，不随素材库移动——
读取它时可能还不知道素材库在哪，因此不能放进库目录。
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path

import app.config as appConfig

logger = logging.getLogger(__name__)

DEFAULT_CONFIG: dict = {
    "libraryRoot": "",
    "theme": "system",
    "showPreview": True,
    "windowGeometry": [],
    "splitterSizes": [],
    "viewMode": "grid",
    "lastFolder": None,
    "thumbSize": 160,
    "fontSize": 9,
    "backupCount": appConfig.MAX_BACKUP_COUNT,
    "defaultImportCategory": [],
    "maxFileSize": appConfig.MAX_FILE_SIZE,
    "volume": 70,
    "playbackRate": 1.0,
    "seekPreview": True,
    "playbackPositions": {},
}


def loadConfig() -> dict:
    """
    读取界面配置，缺失的键用默认值补齐。

    配置文件损坏时返回默认配置，并把原文件改名保留，避免反复解析失败。

    :return: 配置字典
    """
    path = appConfig.getConfigPath()
    if not path.exists():
        return dict(DEFAULT_CONFIG)

    try:
        raw = path.read_text(encoding="utf-8")
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("配置根节点不是对象")
    except (OSError, ValueError) as error:
        logger.warning("配置文件无法解析，已改用默认配置：%s", error)
        _quarantineConfig(path)
        return dict(DEFAULT_CONFIG)

    config = dict(DEFAULT_CONFIG)
    config.update(data)
    return config


def saveConfig(config: dict) -> None:
    """
    写入界面配置。

    以临时文件加替换的方式写入，避免写入中途断电留下半截文件。

    :param config: 完整配置字典
    """
    path = appConfig.getConfigPath()
    tempPath = path.with_suffix(path.suffix + ".tmp")
    payload = json.dumps(config, ensure_ascii=False, indent=2)
    try:
        tempPath.write_text(payload, encoding="utf-8")
        tempPath.replace(path)
    except OSError as error:
        logger.error("配置写入失败：%s", error)
        if tempPath.exists():
            tempPath.unlink(missing_ok=True)


def _quarantineConfig(path: Path) -> None:
    """
    把损坏的配置文件改名保留，便于事后排查。

    :param path: 配置文件路径
    """
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    target = path.with_name(f"config.corrupt-{stamp}.json")
    try:
        path.replace(target)
    except OSError as error:
        logger.warning("损坏的配置无法改名保留：%s", error)
