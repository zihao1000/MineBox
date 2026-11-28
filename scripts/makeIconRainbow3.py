"""
彩虹包裹的三个"向内过渡"深度对比。

上一版只在外 13.5% 宽度内有彩虹，内侧是纯色 —— 视觉上是"贴了一圈彩边"，
与图标不融合。本版把彩虹向内延伸，用三段参数控制：

1. coreWidth  纯彩虹带（边缘不衰减的宽度），保证边缘颜色饱满
2. fadeEnd    彩虹完全衰减到中心色的位置（越大 = 过渡越深）
3. centerMix  中心区仍保留的彩虹比例（>0 让中心带一丝色相，避免"纯色块"感）

三个变体分别对应"克制 / 平衡 / 融合"三档。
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
    :param exponent: 指数
    :return: L 通道遮罩
    """
    coords = np.linspace(-1, 1, size)
    xx, yy = np.meshgrid(coords, coords)
    radius = (np.abs(xx) ** exponent + np.abs(yy) ** exponent) ** (1 / exponent)
    alpha = np.clip((1.02 - radius) / 0.02, 0, 1) * 255
    return Image.fromarray(alpha.astype(np.uint8), "L")


def edgeDistance(size: int = SIZE, cornerRatio: float = CORNER) -> np.ndarray:
    """
    到圆角矩形边界的距离（内部为正）。

    :param size: 边长
    :param cornerRatio: 圆角比例
    :return: 距离数组
    """
    radius = size * cornerRatio
    halfWidth = size / 2 - radius
    halfHeight = size / 2 - radius
    coords = np.arange(size)
    xx, yy = np.meshgrid(coords, coords)
    qx = np.abs(xx - size / 2) - halfWidth
    qy = np.abs(yy - size / 2) - halfHeight
    return radius - (
        np.sqrt(np.maximum(qx, 0) ** 2 + np.maximum(qy, 0) ** 2)
        + np.minimum(np.maximum(qx, qy), 0)
    )


def hsvToRgb(hue: np.ndarray, saturation: float, value: float) -> np.ndarray:
    """
    向量化 HSV→RGB。

    :param hue: 色相 0–1
    :param saturation: 饱和度
    :param value: 明度
    :return: (...,3) uint8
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


def rainbowField(saturation: float, value: float) -> np.ndarray:
    """
    按圆周角度生成暗彩虹色场。

    :param saturation: 饱和度
    :param value: 明度
    :return: (SIZE, SIZE, 3) float32
    """
    coords = np.arange(SIZE)
    xx, yy = np.meshgrid(coords, coords)
    hue = (np.arctan2(yy - SIZE / 2, xx - SIZE / 2) / (2 * np.pi)) % 1.0
    return hsvToRgb(hue, saturation, value).astype(np.float32)


def blendPlate(
    plateHex: str,
    coreWidth: float,
    fadeEnd: float,
    centerMix: float,
    saturation: float = 0.72,
    value: float = 0.42,
) -> Image.Image:
    """
    生成"边缘饱和彩虹 + 向内渐隐 + 中心保留一丝色相"的底板。

    :param plateHex: 中心底色
    :param coreWidth: 纯彩虹带宽度（占边长比例）
    :param fadeEnd: 彩虹完全衰减的位置（占边长比例）
    :param centerMix: 中心保留的彩虹比例
    :param saturation: 彩虹饱和度
    :param value: 彩虹明度
    :return: RGBA 底板
    """
    center = np.array(hexToRgb(plateHex), dtype=np.float32)
    rainbow = rainbowField(saturation, value)
    distance = edgeDistance()

    # ① 纯彩虹带内系数=1；② coreWidth→fadeEnd 平滑衰减到 centerMix
    span = max(1e-6, SIZE * (fadeEnd - coreWidth))
    raw = np.clip(1.0 - (distance - SIZE * coreWidth) / span, 0, 1)
    smooth = raw * raw * (3 - 2 * raw)
    t = centerMix + (1.0 - centerMix) * smooth

    blended = center[None, None, :] * (1 - t[..., None]) + rainbow * t[..., None]
    plate = Image.fromarray(blended.astype(np.uint8), "RGB").convert("RGBA")
    plate.putalpha(squircleMask())
    return plate


def withLetter(plate: Image.Image, text: str, colorHex: str) -> Image.Image:
    """
    叠加字母。

    :param plate: 底板
    :param text: 字母
    :param colorHex: 颜色
    :return: 合成图标
    """
    layer = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    font = ImageFont.truetype(FONT_BOLD, int(SIZE * 0.42))
    ImageDraw.Draw(layer).text(
        (SIZE // 2, SIZE // 2), text, font=font, anchor="mm", fill=hexToRgb(colorHex) + (255,)
    )
    result = plate.copy()
    result.alpha_composite(layer)
    return result


def export(image: Image.Image, name: str) -> Image.Image:
    """
    输出 PNG/ICO。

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
    生成三档过渡深度并输出对比。

    :return: 退出码
    """
    variants = [
        ("Q1_克制过渡", 0.055, 0.30, 0.05),
        ("Q2_平衡过渡", 0.050, 0.42, 0.08),
        ("Q3_深度融合", 0.045, 0.58, 0.12),
    ]
    icons = []
    for name, core, fadeEnd, mix in variants:
        plate = blendPlate("#0E2438", core, fadeEnd, mix)
        icons.append((name, export(withLetter(plate, "M", "#5EC8F5"), name)))

    board = Image.new("RGB", (len(icons) * 340 + 40, 500), "#1c1c1c")
    draw = ImageDraw.Draw(board)
    labelFont = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 18)
    for index, (name, iconImage) in enumerate(icons):
        x = 40 + index * 340
        board.paste(iconImage.resize((240, 240), Image.LANCZOS), (x, 24),
                    iconImage.resize((240, 240), Image.LANCZOS))
        draw.text((x, 272), name, font=labelFont, fill=(240, 240, 240))
        for size, offset in ((48, 0), (32, 58), (16, 100)):
            board.paste(iconImage.resize((size, size), Image.LANCZOS), (x + offset, 302),
                        iconImage.resize((size, size), Image.LANCZOS))
        zoomed = iconImage.resize((16, 16), Image.LANCZOS).resize((64, 64), Image.NEAREST)
        board.paste(zoomed, (x + 140, 302), zoomed)
    board.save(OUT / "对比_过渡深度.png")
    print("✓ 过渡深度对比")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
