"""
图标"暗彩色包裹"三方案对比。

约束：细描边在 16px 下会糊成灰边，所以包裹必须用**色块**（足够的宽度）
而不是 1–2px 的线。三方案分别验证：

V1 内描边   底板内缘画 3% 宽的暗彩色边——轻，但 16px 下可能消失
V2 外环包裹 图标缩小到 84%，外围一圈暗彩色底——包裹感最强，16px 仍可见
V3 边缘渐变 底板从边缘暗彩色向中心深底渐变——无硬边，最柔和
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
    十六进制颜色转 RGB。

    :param text: 形如 "#0A1A2F"
    :return: (r, g, b)
    """
    text = text.lstrip("#")
    return tuple(int(text[index:index + 2], 16) for index in (0, 2, 4))


def roundedMask(size: int, radiusRatio: float = 0.2225) -> Image.Image:
    """
    圆角遮罩。

    :param size: 边长
    :param radiusRatio: 圆角比例
    :return: L 通道遮罩
    """
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        [0, 0, size - 1, size - 1], radius=int(size * radiusRatio), fill=255
    )
    return mask


def solidPlate(color: tuple, size: int, radiusRatio: float = 0.2225) -> Image.Image:
    """
    纯色圆角底板。

    :param color: 颜色
    :param size: 边长
    :param radiusRatio: 圆角比例
    :return: RGBA 底板
    """
    plate = Image.new("RGBA", (size, size), color + (255,))
    plate.putalpha(roundedMask(size, radiusRatio))
    return plate


def letter(letterText: str, color: tuple, size: int, ratio: float = 0.44) -> Image.Image:
    """
    字母层。

    :param letterText: 字母
    :param color: 颜色
    :param size: 边长
    :param ratio: 字号比例
    :return: RGBA 图层
    """
    layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    font = ImageFont.truetype(FONT_SEMIBOLD, int(size * ratio))
    ImageDraw.Draw(layer).text(
        (size // 2, size // 2), letterText, font=font, anchor="mm", fill=color + (255,)
    )
    return layer


def buildWrapped(
    letterText: str,
    plateHex: str,
    letterHex: str,
    wrapHex: str,
    variant: str,
) -> Image.Image:
    """
    合成带暗彩色包裹的图标。

    :param letterText: 字母
    :param plateHex: 底板色
    :param letterHex: 字母色
    :param wrapHex: 包裹色（暗彩色）
    :param variant: "inner" 内描边 / "ring" 外环 / "fade" 边缘渐变
    :return: RGBA 图标
    """
    plateColor = hexToRgb(plateHex)
    letterColor = hexToRgb(letterHex)
    wrapColor = hexToRgb(wrapHex)
    canvas = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))

    if variant == "inner":
        canvas.alpha_composite(solidPlate(plateColor, SIZE))
        layer = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
        draw = ImageDraw.Draw(layer)
        width = int(SIZE * 0.030)
        inset = width // 2
        draw.rounded_rectangle(
            [inset, inset, SIZE - 1 - inset, SIZE - 1 - inset],
            radius=int(SIZE * 0.20), outline=wrapColor + (255,), width=width,
        )
        layer.putalpha(Image.composite(layer.getchannel("A"), Image.new("L", (SIZE, SIZE), 0),
                                      roundedMask(SIZE)))
        canvas.alpha_composite(layer)
        canvas.alpha_composite(letter(letterText, letterColor, SIZE, 0.42))

    elif variant == "ring":
        # 外层暗彩色整块 + 内层深底缩小，形成可见的包裹带
        canvas.alpha_composite(solidPlate(wrapColor, SIZE))
        inner = int(SIZE * 0.845)
        innerPlate = solidPlate(plateColor, inner, 0.20)
        offset = (SIZE - inner) // 2
        canvas.alpha_composite(innerPlate, (offset, offset))
        canvas.alpha_composite(letter(letterText, letterColor, SIZE, 0.40))

    else:  # fade
        # 从边缘暗彩色向中心深底过渡：中心 55% 为纯底板色
        center = np.array(plateColor, dtype=float)
        edge = np.array(wrapColor, dtype=float)
        yy, xx = np.mgrid[0:SIZE, 0:SIZE]
        distance = np.sqrt((xx - SIZE / 2) ** 2 + (yy - SIZE / 2) ** 2)
        maxDistance = SIZE * 0.72
        t = np.clip((distance - SIZE * 0.30) / (maxDistance - SIZE * 0.30), 0, 1)[..., None]
        array = (center[None, None, :] * (1 - t) + edge[None, None, :] * t).astype(np.uint8)
        plate = Image.fromarray(array, "RGB").convert("RGBA")
        plate.putalpha(roundedMask(SIZE))
        canvas.alpha_composite(plate)
        canvas.alpha_composite(letter(letterText, letterColor, SIZE, 0.44))

    return canvas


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
    生成三方案并输出对比图。

    :return: 退出码
    """
    # 底板 #0A1A2F（蓝，明度 10%），包裹色取同色相明度约 26%
    specs = [
        ("H1_内描边", "inner", "#1B3A5C"),
        ("H2_外环包裹", "ring", "#17395E"),
        ("H3_边缘渐变", "fade", "#12304F"),
    ]
    icons = []
    for name, variant, wrap in specs:
        icon = buildWrapped("M", "#0A1A2F", "#4FC3F7", wrap, variant)
        icons.append((name, export(icon, name)))

    # 无包裹的对照
    baseline = buildWrapped("M", "#0A1A2F", "#4FC3F7", "#0A1A2F", "inner")
    icons.insert(0, ("基准（无包裹）", export(baseline, "H0_基准")))

    board = Image.new("RGB", (len(icons) * 300 + 40, 480), "#1c1c1c")
    draw = ImageDraw.Draw(board)
    labelFont = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 19)
    for index, (name, iconImage) in enumerate(icons):
        x = 40 + index * 300
        board.paste(iconImage.resize((200, 200), Image.LANCZOS), (x, 30),
                    iconImage.resize((200, 200), Image.LANCZOS))
        draw.text((x, 250), name, font=labelFont, fill=(240, 240, 240))
        for size, offset in ((48, 0), (32, 58), (16, 100)):
            board.paste(iconImage.resize((size, size), Image.LANCZOS), (x + offset, 290),
                        iconImage.resize((size, size), Image.LANCZOS))
        zoomed = iconImage.resize((16, 16), Image.LANCZOS).resize((64, 64), Image.NEAREST)
        board.paste(zoomed, (x + 130, 290), zoomed)
        draw.text((x, 370), "48   32  16  ←16放大", font=labelFont, fill=(140, 140, 140))
    board.save(OUT / "对比_包裹方案.png")
    print("✓ 包裹方案对比")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
