"""
图片签名：用 8×8 RGB 缩略（192 字节）判断「是否是同一张图」。

为什么不用 dHash / pHash：
实测本项目的素材库（Minecraft 图标，居中主体 + 透明背景），dHash 只编码
明暗梯度，同系列不同物品的图标距离仅 2，误报率高达 36%——加 4×4 颜色
哈希后仍不足。而 8×8 RGB 均值绝对差（MAE）的判别间隙非常干净：

    同图缩小 / JPEG 重压缩 / 放大     MAE 0.00 – 0.52
    最接近的两个不同图标（300 对）     MAE 7.6
    同系列不同物品（刷怪蛋）           MAE 29 – 33

阈值取 3.0 即可稳定区分。签名按十六进制存储，每张 384 字符
（3000 条约 1.1 MB 索引开销），比较时用 numpy 向量化，全库两两约 4 秒。
"""

from __future__ import annotations

import logging
from pathlib import Path

logger = logging.getLogger(__name__)

SIGNATURE_GRID = 8
SIGNATURE_CHANNELS = 3
SIGNATURE_VALUES = SIGNATURE_GRID * SIGNATURE_GRID * SIGNATURE_CHANNELS
# MAE 阈值（0–255 尺度）：同图变体 ≤ 0.52，最接近的不同图为 7.6
DISTANCE_THRESHOLD = 3.0


def computeSignature(imagePath: Path) -> str:
    """
    计算 8×8 RGB 签名，返回 384 个十六进制字符。

    :param imagePath: 图片路径（缩略图或原图）
    :return: 十六进制签名；失败返回空串
    """
    try:
        from PIL import Image

        with Image.open(imagePath) as image:
            small = image.convert("RGB").resize(
                (SIGNATURE_GRID, SIGNATURE_GRID), Image.BOX
            )
            values = [channel for pixel in small.getdata() for channel in pixel]
    except (OSError, ValueError) as error:
        logger.debug("计算图片签名失败（%s）：%s", imagePath, error)
        return ""
    return bytes(values).hex()


def signatureValues(signature: str) -> list[int]:
    """
    把十六进制签名还原为 0–255 的整数列表。

    :param signature: 十六进制签名
    :return: 整数列表；非法输入返回空列表
    """
    try:
        raw = bytes.fromhex(signature)
    except ValueError:
        return []
    return list(raw) if len(raw) == SIGNATURE_VALUES else []


def meanAbsoluteError(first: str, second: str) -> float:
    """
    计算两个签名的均值绝对差（0–255）。

    :param first: 十六进制签名
    :param second: 十六进制签名
    :return: MAE；任一非法时返回 255
    """
    valuesA = signatureValues(first)
    valuesB = signatureValues(second)
    if not valuesA or not valuesB:
        return 255.0
    total = 0
    for valueA, valueB in zip(valuesA, valuesB):
        total += abs(valueA - valueB)
    return total / SIGNATURE_VALUES


# ----------------------------------------------------------------- 精算比较

# 精算阈值：几乎逐像素相同才算重复。实测数据：
#   同图重压缩   MAE 0.63 / 差异像素 0.0%
#   同图轻微缩放 MAE 0.19 / 差异像素 0.5%
#   不同素材最小 MAE 0.43 / 差异像素 1.0%（同建筑不同角落）
#   → 用 0.7 / 0.8% 可挡住不同素材，代价是漏掉大幅缩小版本（可接受）
PRECISE_MAE = 0.7
PRECISE_CHANGED_PERCENT = 0.8
PRECISE_SIZE = (256, 256)


def compareThumbnails(firstPath: Path, secondPath: Path) -> tuple[float, float]:
    """
    在 256×256 上精确比较两张图，返回 (MAE, 差异像素占比%)。

    8×8 签名只用于粗筛：它对「同风格不同素材」几乎没有分辨力，
    真正的判定必须回到较高分辨率。

    :param firstPath: 第一张图
    :param secondPath: 第二张图
    :return: (平均绝对差, 差异像素百分比)；读取失败返回 (255, 100)
    """
    try:
        from PIL import Image, ImageChops

        with Image.open(firstPath) as first, Image.open(secondPath) as second:
            imageA = first.convert("RGB").resize(PRECISE_SIZE, Image.BOX)
            imageB = second.convert("RGB").resize(PRECISE_SIZE, Image.BOX)
            diff = ImageChops.difference(imageA, imageB).convert("L")
            pixels = list(diff.getdata())
    except (OSError, ValueError) as error:
        logger.debug("精算比较失败：%s", error)
        return 255.0, 100.0
    total = sum(pixels)
    changed = sum(1 for value in pixels if value > 8)
    return total / len(pixels), changed / len(pixels) * 100


def isSameImage(firstPath: Path, secondPath: Path) -> bool:
    """
    判断两张图是否「几乎逐像素相同」。

    :param firstPath: 第一张图
    :param secondPath: 第二张图
    :return: 相同返回 True
    """
    mae, changed = compareThumbnails(firstPath, secondPath)
    return mae <= PRECISE_MAE and changed <= PRECISE_CHANGED_PERCENT
