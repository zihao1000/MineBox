"""
彩虹包裹图标：外围一圈暗彩虹（角向变色相），中心保持深色底。

实现要点：
- 色相沿圆周变化（0° 红 → 120° 绿 → 240° 蓝 → 360° 回红），
  这样"包裹"感最强，且与中心深色形成明确的边缘层次。
- 明度压到 0.20–0.42、饱和度 0.5–0.7：这是"比较暗的彩虹"，
  避免变成廉价的彩色圆环。
- 径向混合：中心 32% 半径内为纯底板色，到 74% 半径过渡为彩虹，
  因此没有硬边，16px 缩小时只表现为"边缘泛彩"。
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

OUT = Path(__file__).resolve().parent.parent / "assets" / "productline"
SIZE = 1024
FONT_SEMIBOLD = "C:/Windows/Fonts/seguisb.ttf"


def hexToRgb(text: str) -> tuple[int, int, int]:
    """
    十六进制转 RGB。

    :param text: 形如 "#0A1A2F"
    :return: (r, g, b)
    """
    text = text.lstrip("#")
    return tuple(int(text[index:index + 2], 16) for index in (0, 2, 4))


def hsvToRgbArray(hue: np.ndarray, saturation: float, value: float) -> np.ndarray:
    """
    向量化 HSV→RGB（hue 为 0–1）。

    :param hue: 色相数组
    :param saturation: 饱和度（0–1，标量）
    :param value: 明度（0–1，标量）
    :return: 形状 (..., 3) 的 0–255 uint8 数组
    """
    sector = np.floor(hue * 6.0) % 6
    fraction = hue * 6.0 - np.floor(hue * 6.0)
    p = value * (1 - saturation)
    q = value * (1 - fraction * saturation)
    t = value * (1 - (1 - fraction) * saturation)

    rgb = np.zeros(hue.shape + (3,), dtype=np.float32)
    conditions = [
        sector == 0, sector == 1, sector == 2,
        sector == 3, sector == 4, sector == 5,
    ]
    choices = [
        (value, t, p), (q, value, p), (p, value, t),
        (p, q, value), (t, p, value), (value, p, q),
    ]
    for channel in range(3):
        rgb[..., channel] = np.select(
            conditions, [choice[channel] for choice in choices], default=value
        )
    return (rgb * 255).astype(np.uint8)


def rainbowPlate(
    plateHex: str,
    saturation: float,
    value: float,
    innerRatio: float = 0.32,
    outerRatio: float = 0.74,
    rotateDeg: float = 0.0,
) -> Image.Image:
    """
    生成"深色中心 + 暗彩虹边缘"的底板。

    :param plateHex: 中心底板色
    :param saturation: 彩虹饱和度
    :param value: 彩虹明度
    :param innerRatio: 纯底板色半径占比
    :param outerRatio: 彩虹完全生效的半径占比
    :param rotateDeg: 彩虹起始角度旋转（让红色落在左下而非正右）
    :return: RGBA 底板
    """
    center = np.array(hexToRgb(plateHex), dtype=np.float32)
    yy, xx = np.mgrid[0:SIZE, 0:SIZE]
    dx = xx - SIZE / 2
    dy = yy - SIZE / 2

    angle = np.arctan2(dy, dx) / (2 * np.pi) - rotateDeg / 360.0
    hue = angle % 1.0
    rainbow = hsvToRgbArray(hue, saturation, value).astype(np.float32)

    distance = np.sqrt(dx ** 2 + dy ** 2)
    t = np.clip(
        (distance - SIZE * innerRatio) / (SIZE * (outerRatio - innerRatio)), 0, 1
    )[..., None]
    blended = center[None, None, :] * (1 - t) + rainbow * t
    plate = Image.fromarray(blended.astype(np.uint8), "RGB").convert("RGBA")

    mask = Image.new("L", (SIZE, SIZE), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        [0, 0, SIZE - 1, SIZE - 1], radius=int(SIZE * 0.2225), fill=255
    )
    plate.putalpha(mask)
    return plate


def buildRainbowIcon(
    letterText: str,
    plateHex: str,
    letterHex: str,
    saturation: float,
    value: float,
    letterRatio: float = 0.44,
) -> Image.Image:
    """
    合成彩虹包裹图标。

    :param letterText: 字母
    :param plateHex: 中心底板色
    :param letterHex: 字母色
    :param saturation: 彩虹饱和度
    :param value: 彩虹明度
    :param letterRatio: 字号比例
    :return: RGBA 图标
    """
    icon = rainbowPlate(plateHex, saturation, value)
    layer = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    font = ImageFont.truetype(FONT_SEMIBOLD, int(SIZE * letterRatio))
    ImageDraw.Draw(layer).text(
        (SIZE // 2, SIZE // 2), letterText, font=font, anchor="mm", fill=hexToRgb(letterHex) + (255,)
    )
    icon.alpha_composite(layer)
    return icon


def export(image: Image.Image, name: str) -> Image.Image:
    """
    输出 PNG 与 ICO。

    :param image: 源图
    :param name: 文件名
    :return: 256px 图像
    """
    small = image.resize((256, 256), Image.LANCZOS)
    small.save(OUT / f"{name}.png")
    small.save(OUT / f"{name}.ico",
               sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    return small


def main() -> int:
    """
    生成三档明度的彩虹包裹与对比图。

    :return: 退出码
    """
    variants = [
        ("K1_暗彩虹", 0.62, 0.30),
        ("K2_更暗彩虹", 0.52, 0.20),
        ("K3_稍亮彩虹", 0.70, 0.42),
    ]
    icons = []
    for name, saturation, value in variants:
        icon = buildRainbowIcon("M", "#0A1A2F", "#4FC3F7", saturation, value)
        icons.append((name, export(icon, name)))

    board = Image.new("RGB", (len(icons) * 330 + 40, 500), "#1c1c1c")
    draw = ImageDraw.Draw(board)
    labelFont = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 19)
    for index, (name, iconImage) in enumerate(icons):
        x = 40 + index * 330
        board.paste(iconImage.resize((220, 220), Image.LANCZOS), (x, 30),
                    iconImage.resize((220, 220), Image.LANCZOS))
        draw.text((x, 266), name, font=labelFont, fill=(240, 240, 240))
        for size, offset in ((48, 0), (32, 62), (16, 108)):
            board.paste(iconImage.resize((size, size), Image.LANCZOS), (x + offset, 300),
                        iconImage.resize((size, size), Image.LANCZOS))
        zoomed = iconImage.resize((16, 16), Image.LANCZOS).resize((64, 64), Image.NEAREST)
        board.paste(zoomed, (x + 140, 300), zoomed)
        draw.text((x, 385), "48   32  16  ←16放大", font=labelFont, fill=(140, 140, 140))
    board.save(OUT / "对比_彩虹包裹.png")
    print("✓ 彩虹包裹对比")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
