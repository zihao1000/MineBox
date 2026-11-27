"""
缩略图生成：为图片与视频生成统一规格的预览图。

本模块不涉及界面与索引逻辑，只负责「输入一个文件路径，输出一个缩略图路径」，
失败时返回 None 而不抛错，由调用方决定如何呈现缺省图。
"""

from __future__ import annotations

import logging
from pathlib import Path

import app.config as appConfig

logger = logging.getLogger(__name__)


def buildThumbnail(
    source: Path,
    target: Path,
    maxEdge: int = appConfig.THUMB_MAX_EDGE,
) -> Path | None:
    """
    为图片或视频生成缩略图，等比缩放至长边不超过 maxEdge。

    视频取首帧；首帧读取失败时回退到第 1 秒处再试一次。
    任何解码失败均返回 None，由调用方显示类型占位图。

    :param source: 源文件路径
    :param target: 缩略图输出路径，必须以 .jpg 结尾
    :param maxEdge: 缩略图长边像素上限
    :return: 成功时返回生成结果路径，失败返回 None
    """
    extension = source.suffix.lower()
    try:
        if extension == ".svg":
            return _buildFromSvg(source, target, maxEdge)
        if extension in appConfig.IMAGE_EXTENSIONS:
            return _buildFromImage(source, target, maxEdge)
        if extension in appConfig.VIDEO_EXTENSIONS:
            return _buildFromVideo(source, target, maxEdge)
    except (OSError, ValueError, RuntimeError) as error:
        logger.warning("缩略图生成失败：%s（%s）", source.name, error)
        return None
    logger.warning("缩略图生成跳过未知类型：%s", source.name)
    return None


def _saveAsJpeg(image, target: Path) -> Path:
    """
    把 Pillow 图像保存为 JPEG。

    :param image: 已转为 RGB 的图像
    :param target: 输出路径
    :return: 输出路径
    """
    image.save(target, "JPEG", quality=appConfig.THUMB_QUALITY, optimize=True)
    return target


def _flattenAlpha(image):
    """
    把带透明通道的图像铺到白底上，避免转为 JPEG 后透明区域变黑。

    :param image: 原始图像
    :return: RGB 模式的图像
    """
    from PIL import Image

    if image.mode in ("RGBA", "LA") or (image.mode == "P" and "transparency" in image.info):
        converted = image.convert("RGBA")
        background = Image.new("RGB", converted.size, "white")
        background.paste(converted, mask=converted.split()[-1])
        return background
    return image.convert("RGB")


def _buildFromImage(source: Path, target: Path, maxEdge: int) -> Path | None:
    """
    从位图生成缩略图。

    先用 `Image.draft()` 降采样解码，避免超大 JPEG 在解码阶段占满内存。

    :param source: 图片路径
    :param target: 输出路径
    :param maxEdge: 长边上限
    :return: 输出路径，失败返回 None
    """
    from PIL import Image, ImageOps

    with Image.open(source) as image:
        image.draft("RGB", (maxEdge * 2, maxEdge * 2))
        image = ImageOps.exif_transpose(image)
        flattened = _flattenAlpha(image)
        flattened.thumbnail((maxEdge, maxEdge), Image.LANCZOS)
        return _saveAsJpeg(flattened, target)


def _buildFromSvg(source: Path, target: Path, maxEdge: int) -> Path | None:
    """
    从 SVG 生成缩略图。

    Pillow 不支持 SVG，必须交给 QSvgRenderer 渲染成位图后再缩放。

    :param source: SVG 路径
    :param target: 输出路径
    :param maxEdge: 长边上限
    :return: 输出路径，失败返回 None
    """
    from PIL import Image
    from PyQt5.QtCore import QSize, Qt
    from PyQt5.QtGui import QImage, QPainter
    from PyQt5.QtSvg import QSvgRenderer

    renderer = QSvgRenderer(str(source))
    if not renderer.isValid():
        return None

    defaultSize = renderer.defaultSize()
    if defaultSize.isEmpty():
        defaultSize = QSize(maxEdge, maxEdge)
    ratio = min(maxEdge / max(defaultSize.width(), 1), maxEdge / max(defaultSize.height(), 1), 1.0)
    canvasSize = QSize(
        max(1, int(defaultSize.width() * ratio)),
        max(1, int(defaultSize.height() * ratio)),
    )

    canvas = QImage(canvasSize, QImage.Format_RGBA8888)
    canvas.fill(Qt.white)
    painter = QPainter(canvas)
    try:
        renderer.render(painter)
    finally:
        painter.end()

    buffer = canvas.constBits()
    buffer.setsize(canvas.byteCount())
    image = Image.frombytes("RGBA", (canvas.width(), canvas.height()), bytes(buffer))
    return _saveAsJpeg(_flattenAlpha(image), target)


def _buildFromVideo(source: Path, target: Path, maxEdge: int) -> Path | None:
    """
    从视频首帧生成缩略图，首帧失败时回退到第 1 秒。

    :param source: 视频路径
    :param target: 输出路径
    :param maxEdge: 长边上限
    :return: 输出路径，失败返回 None
    """
    try:
        import cv2
    except ImportError:
        return None

    from PIL import Image

    frame = _readVideoFrame(cv2, source, 0)
    if frame is None:
        frame = _readVideoFrame(cv2, source, 1000)
    if frame is None:
        return None

    rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
    image = Image.fromarray(rgb)
    image.thumbnail((maxEdge, maxEdge), Image.LANCZOS)
    return _saveAsJpeg(image, target)


def _readVideoFrame(cv2Module, source: Path, positionMs: int) -> "Image.Image | None":
    """
    读取视频指定位置的帧。

    :param cv2Module: 已导入的 cv2 模块
    :param source: 视频路径
    :param positionMs: 目标位置，毫秒
    :return: BGR 帧数组，失败返回 None
    """
    capture = cv2Module.VideoCapture(str(source))
    if not capture.isOpened():
        capture.release()
        return None
    try:
        capture.set(cv2Module.CAP_PROP_POS_MSEC, float(positionMs))
        success, frame = capture.read()
        return frame if success else None
    finally:
        capture.release()


def buildThumbnailAt(
    source: Path,
    target: Path,
    positionMs: int,
    maxEdge: int = appConfig.THUMB_MAX_EDGE,
) -> Path | None:
    """
    从视频的指定位置截取一帧生成缩略图。

    用于「将当前画面设为封面」：按用户当前播放位置取帧，而不是首帧。

    :param source: 视频路径
    :param target: 输出路径
    :param positionMs: 目标位置，毫秒
    :param maxEdge: 长边上限
    :return: 输出路径，失败返回 None
    """
    try:
        import cv2
    except ImportError:
        return None

    from PIL import Image

    frame = _readVideoFrame(cv2, source, max(positionMs, 0))
    if frame is None:
        return None
    rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
    image = Image.fromarray(rgb)
    image.thumbnail((maxEdge, maxEdge), Image.LANCZOS)
    try:
        return _saveAsJpeg(image, target)
    except (OSError, ValueError) as error:
        logger.warning("封面写入失败：%s（%s）", target, error)
        return None
