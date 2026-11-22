"""
元信息读取：哈希、图片尺寸、视频尺寸与时长。

本模块只做「读一个文件，返回一组数字」的工作，失败时返回空值而不抛错，
由调用方决定如何呈现缺省状态。
"""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path

logger = logging.getLogger(__name__)

READ_CHUNK_SIZE = 1024 * 1024


def computeSha256(path: Path) -> str:
    """
    计算文件内容的 SHA-256。

    分块读取，避免大文件一次性载入内存。

    :param path: 源文件路径
    :return: 十六进制哈希字符串
    :raises OSError: 文件无法读取
    """
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(READ_CHUNK_SIZE)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def computeTextSha256(text: str) -> str:
    """
    计算文本的 SHA-256，用于代码素材去重。

    :param text: 文本内容
    :return: 十六进制哈希字符串
    """
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def probeImageSize(path: Path) -> tuple[int | None, int | None]:
    """
    读取图片的像素尺寸。

    SVG 为矢量格式，Pillow 无法解码，改由 QSvgRenderer 读取默认尺寸。

    :param path: 图片路径
    :return: (宽, 高)；读取失败时为 (None, None)
    """
    if path.suffix.lower() == ".svg":
        return _probeSvgSize(path)

    try:
        from PIL import Image, ImageOps

        with Image.open(path) as image:
            image = ImageOps.exif_transpose(image)
            width, height = image.size
        return int(width), int(height)
    except (OSError, ValueError, ImportError) as error:
        logger.warning("图片尺寸读取失败：%s（%s）", path.name, error)
        return None, None


def _probeSvgSize(path: Path) -> tuple[int | None, int | None]:
    """
    用 QSvgRenderer 读取 SVG 的默认尺寸。

    :param path: SVG 文件路径
    :return: (宽, 高)；读取失败时为 (None, None)
    """
    try:
        from PyQt5.QtSvg import QSvgRenderer

        renderer = QSvgRenderer(str(path))
        if not renderer.isValid():
            return None, None
        size = renderer.defaultSize()
        if size.isEmpty():
            return None, None
        return int(size.width()), int(size.height())
    except (ImportError, RuntimeError) as error:
        logger.warning("SVG 尺寸读取失败：%s（%s）", path.name, error)
        return None, None


def probeVideoInfo(path: Path) -> tuple[int | None, int | None, int | None]:
    """
    读取视频的像素尺寸与时长。

    时长由帧数除以帧率估算；可变帧率视频的结果可能有偏差，属已知限制。

    :param path: 视频路径
    :return: (宽, 高, 时长毫秒)；读取失败时对应位置为 None
    """
    try:
        import cv2
    except ImportError as error:
        logger.warning("未安装 opencv，视频信息不可用：%s", error)
        return None, None, None

    capture = None
    try:
        capture = cv2.VideoCapture(str(path))
        if not capture.isOpened():
            logger.warning("视频无法打开：%s", path.name)
            return None, None, None

        width = int(capture.get(cv2.CAP_PROP_FRAME_WIDTH) or 0) or None
        height = int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0) or None
        frameCount = float(capture.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        fps = float(capture.get(cv2.CAP_PROP_FPS) or 0)
        durationMs = int(frameCount / fps * 1000) if fps > 0 and frameCount > 0 else None
        return width, height, durationMs
    except (OSError, ValueError, cv2.error) as error:
        logger.warning("视频信息读取失败：%s（%s）", path.name, error)
        return None, None, None
    finally:
        if capture is not None:
            capture.release()
