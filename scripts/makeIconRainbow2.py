"""
两方案对比：外边缘彩虹 vs 全图标彩虹。

上一版失败的根因（重要）：把"彩虹范围"实现成"到中心的距离比 inner/outer"，
但圆角方形边缘到中心的距离只有边长的一半（横向 0.5、对角 0.7），
而 outer 设成 0.96 → 横向边缘的混合系数只有 (0.5-0.42)/(0.96-0.42)=15%，
对角也只有 53% —— 彩虹被稀释到几乎看不见。

本版改为**到边缘的距离场（圆角矩形 SDF）**：
边缘处系数 = 1（纯彩虹），向内 wrapWidth 宽度内渐变回中心色。
这样"外边缘彩虹"才是一条真正可辨的彩环。
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

OUT = Path(__file__).resolve().parent.parent / "assets" / "productline"
SIZE = 1024
FONT_BOLD = "C:/Windows/Fonts/segoeuib.ttf"
CORNER = 0.2225


def hexToRgb(text: str) -> tuple[int, int, int]:
    """
    十六进制转 RGB。

    :param text: 形如 "#12314F"
    :return: (r, g, b)
    """
    text = text.lstrip("#")
    return tuple(int(text[index:index + 2], 16) for index in (0, 2, 4))


def squircleMask(size: int = SIZE, exponent: float = 4.2) -> Image.Image:
    """
    超椭圆遮罩。

    :param size: 边长
    :param exponent: 超椭圆指数
    :return: L 通道遮罩
    """
    coords = np.linspace(-1, 1, size)
    xx, yy = np.meshgrid(coords, coords)
    radius = (np.abs(xx) ** exponent + np.abs(yy) ** exponent) ** (1 / exponent)
    alpha = np.clip((1.02 - radius) / 0.02, 0, 1) * 255
    return Image.fromarray(alpha.astype(np.uint8), "L")


def edgeDistanceField(size: int = SIZE, cornerRatio: float = CORNER) -> np.ndarray:
    """
    计算每个像素到圆角矩形边界的距离（内部为正）。

    使用标准圆角矩形有符号距离场；形状与 squircle 的差异在此尺寸下可忽略，
    但计算更简单、结果更稳定。

    :param size: 边长
    :param cornerRatio: 圆角占边长比例
    :return: 距离数组（像素）
    """
    radius = size * cornerRatio
    halfWidth = size / 2 - radius
    halfHeight = size / 2 - radius
    coords = np.arange(size)
    xx, yy = np.meshgrid(coords, coords)
    qx = np.abs(xx - size / 2) - halfWidth
    qy = np.abs(yy - size / 2) - halfHeight
    outside = np.sqrt(np.maximum(qx, 0) ** 2 + np.maximum(qy, 0) ** 2) + np.minimum(
        np.maximum(qx, qy), 0
    )
    return radius - outside


def hsvToRgb(hue: np.ndarray, saturation: float, value: float) -> np.ndarray:
    """
    向量化 HSV→RGB。

    :param hue: 色相 0–1
    :param saturation: 饱和度
    :param value: 明度
    :return: (..., 3) uint8
    """
    sector = np.floor(hue * 6.0) % 6
    fraction = hue * 6.0 - np.floor(hue * 6.0)
    p = value * (1 - saturation)
    q = value * (1 - fraction * saturation)
    t = value * (1 - (1 - fraction) * saturation)
    conditions = [sector == 0, sector == 1, sector == 2, sector == 3, sector == 4, sector == 5]
    choices = [(value, t, p), (q, value, p), (p, value, t), (p, q, value), (t, p, value), (value, p, q)]
    rgb = np.zeros(hue.shape + (3,), dtype=np.float32)
    for channel in range(3):
        rgb[..., channel] = np.select(conditions, [c[channel] for c in choices], default=value)
    return (rgb * 255).astype(np.uint8)


def rainbowHue(size: int = SIZE, rotateDeg: float = 0.0) -> np.ndarray:
    """
    按圆周角度生成色相场。

    :param size: 边长
    :param rotateDeg: 起始角度
    :return: 0–1 的色相数组
    """
    coords = np.arange(size)
    xx, yy = np.meshgrid(coords, coords)
    angle = np.arctan2(yy - size / 2, xx - size / 2) / (2 * np.pi) - rotateDeg / 360.0
    return angle % 1.0


def plateEdgeRainbow(
    plateHex: str,
    saturation: float = 0.72,
    value: float = 0.46,
    wrapWidthRatio: float = 0.135,
) -> Image.Image:
    """
    方案 A：深色中心 + **外边缘一圈彩虹环**（基于到边缘的距离场）。

    :param plateHex: 中心底板色
    :param saturation: 彩虹饱和度
    :param value: 彩虹明度
    :param wrapWidthRatio: 彩环宽度占边长的比例
    :return: RGBA 底板
    """
    center = np.array(hexToRgb(plateHex), dtype=np.float32)
    rainbow = hsvToRgb(rainbowHue(), saturation, value).astype(np.float32)
    distance = edgeDistanceField()
    wrapWidth = SIZE * wrapWidthRatio
    # 边缘 → 1，向内 wrapWidth 内渐变到 0
    t = np.clip(1.0 - distance / wrapWidth, 0, 1)
    t = (t * t * (3 - 2 * t))[..., None]
    blended = center[None, None, :] * (1 - t) + rainbow * t

    plate = Image.fromarray(blended.astype(np.uint8), "RGB").convert("RGBA")
    plate.putalpha(squircleMask())
    return plate


def plateFullRainbow(
    plateHex: str,
    saturation: float = 0.62,
    value: float = 0.38,
    dimRatio: float = 0.45,
) -> Image.Image:
    """
    方案 B：**整个图标都是彩虹**，中心略微压暗以保证字母可读。

    :param plateHex: 中心压暗用的底色（与彩虹混合）
    :param saturation: 彩虹饱和度
    :param value: 彩虹明度
    :param dimRatio: 中心压暗比例（0=不压暗，1=完全用底板色）
    :return: RGBA 底板
    """
    center = np.array(hexToRgb(plateHex), dtype=np.float32)
    rainbow = hsvToRgb(rainbowHue(), saturation, value).astype(np.float32)
    distance = edgeDistanceField()
    # 中心最多压暗 dimRatio，边缘完全不压暗
    dim = np.clip(distance / (SIZE * 0.34), 0, 1)[..., None] * dimRatio
    dim = 1.0 - dim
    blended = rainbow * dim + center[None, None, :] * (1 - dim)

    plate = Image.fromarray(blended.astype(np.uint8), "RGB").convert("RGBA")
    plate.putalpha(squircleMask())
    return plate


def drawLetter(plate: Image.Image, text: str, colorHex: str, ratio: float = 0.42) -> Image.Image:
    """
    在底板上绘制字母。

    :param plate: 底板
    :param text: 字母
    :param colorHex: 字母颜色
    :param ratio: 字号比例
    :return: 合成后的图标
    """
    layer = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    font = ImageFont.truetype(FONT_BOLD, int(SIZE * ratio))
    ImageDraw.Draw(layer).text(
        (SIZE // 2, SIZE // 2), text, font=font, anchor="mm", fill=hexToRgb(colorHex) + (255,)
    )
    plate = plate.copy()
    plate.alpha_composite(layer)
    return plate


def export(image: Image.Image, name: str) -> Image.Image:
    """
    输出 PNG 与 ICO。

    :param image: 源图
    :param name: 文件名
    :return: 256px 图
    """
    small = image.resize((256, 256), Image.LANCZOS)
    small.save(OUT / f"{name}.png")
    small.save(OUT / f"{name}.ico",
               sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    return small


def main() -> int:
    """
    生成两方案 × 两种字母色，并输出对比图。

    :return: 退出码
    """
    # 字母色：不用近白。P1 用亮青蓝（与深底对比强），P2 用浅青白（在彩色底上可读）
    specs = [
        ("P1_边缘彩虹_青字", "edge", "#5EC8F5"),
        ("P1b_边缘彩虹_浅字", "edge", "#BFE9FF"),
        ("P2_全彩虹_青字", "full", "#5EC8F5"),
        ("P2b_全彩虹_浅字", "full", "#DCF3FF"),
    ]
    icons = []
    for name, variant, letterHex in specs:
        if variant == "edge":
            plate = plateEdgeRainbow("#12314F")
        else:
            plate = plateFullRainbow("#0E2438")
        icon = export(drawLetter(plate, "M", letterHex), name)
        icons.append((name, icon))

    board = Image.new("RGB", (len(icons) * 320 + 40, 500), "#1c1c1c")
    draw = ImageDraw.Draw(board)
    labelFont = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 17)
    for index, (name, iconImage) in enumerate(icons):
        x = 40 + index * 320
        board.paste(iconImage.resize((230, 230), Image.LANCZOS), (x, 30),
                    iconImage.resize((230, 230), Image.LANCZOS))
        draw.text((x, 274), name, font=labelFont, fill=(240, 240, 240))
        for size, offset in ((48, 0), (32, 58), (16, 100)):
            board.paste(iconImage.resize((size, size), Image.LANCZOS), (x + offset, 306),
                        iconImage.resize((size, size), Image.LANCZOS))
        zoomed = iconImage.resize((16, 16), Image.LANCZOS).resize((64, 64), Image.NEAREST)
        board.paste(zoomed, (x + 140, 306), zoomed)
    board.save(OUT / "对比_彩虹两方案.png")
    print("✓ 两方案对比")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
