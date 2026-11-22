"""
显示用的格式化函数。

把字节数、时长与时间戳转成界面上直接可读的文本，不含任何业务判断。
"""

from __future__ import annotations

from datetime import datetime

SIZE_UNITS = ("B", "KB", "MB", "GB", "TB")


def formatSize(sizeBytes: int) -> str:
    """
    把字节数格式化为 1024 进制的可读文本。

    :param sizeBytes: 字节数
    :return: 形如 "2.4 MB" 的文本；0 显示为 "0 B"
    """
    if sizeBytes <= 0:
        return "0 B"
    value = float(sizeBytes)
    unitIndex = 0
    while value >= 1024 and unitIndex < len(SIZE_UNITS) - 1:
        value /= 1024
        unitIndex += 1
    if unitIndex == 0:
        return f"{int(value)} {SIZE_UNITS[unitIndex]}"
    return f"{value:.1f} {SIZE_UNITS[unitIndex]}"


def formatDuration(durationMs: int | None) -> str:
    """
    把毫秒时长格式化为 mm:ss 或 h:mm:ss。

    :param durationMs: 毫秒时长，允许为 None
    :return: 时长文本；未知时返回 "—"
    """
    if durationMs is None or durationMs < 0:
        return "—"
    totalSeconds = int(durationMs // 1000)
    hours, remainder = divmod(totalSeconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{seconds:02d}"
    return f"{minutes:02d}:{seconds:02d}"


def formatTimestamp(isoText: str | None) -> str:
    """
    按距今远近格式化时间戳。

    今天显示 HH:mm，本年内显示 MM-DD，跨年显示 YYYY-MM-DD。

    :param isoText: ISO 8601 时间文本
    :return: 简短时间文本；无法解析时原样返回
    """
    if not isoText:
        return "—"
    try:
        moment = datetime.fromisoformat(isoText)
    except ValueError:
        return isoText
    now = datetime.now(moment.tzinfo) if moment.tzinfo else datetime.now()
    if moment.date() == now.date():
        return moment.strftime("%H:%M")
    if moment.year == now.year:
        return moment.strftime("%m-%d")
    return moment.strftime("%Y-%m-%d")


def formatDimension(width: int | None, height: int | None) -> str:
    """
    格式化像素尺寸。

    :param width: 宽
    :param height: 高
    :return: 形如 "1920×1080" 的文本；未知时返回 "—"
    """
    if not width or not height:
        return "—"
    return f"{width}×{height}"
