"""
产品线图标系统：深底 + 亮字母，Adobe 风格的轻量化版本。

设计原则（为什么这样定）：
1. 只保留两层——底板与字母。不加外框、不加阴影、不加黑块牌匾：
   这些元素在任务栏 16px 下都会变成噪点，且让图标显得"厚重"。
2. 每产品一个色相：底板取该色相的极深值（明度约 10%），字母取极亮值
   （明度约 90%），保证 16px 下仍有足够对比。
3. 字重 Segoe UI Semibold（最接近 Adobe Clean SemiBold），字数 44%，
   比 Bold 更轻，也避免字母挤压边缘。
4. 字母是唯一变量：产品线扩展时只改字母与色相，其余参数固定，
   从而保证全家福观感统一。

用法：python scripts/makeIconSystem.py
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

OUT = Path(__file__).resolve().parent.parent / "assets" / "productline"
OUT.mkdir(parents=True, exist_ok=True)

SIZE = 1024
FONT_SEMIBOLD = "C:/Windows/Fonts/seguisb.ttf"
FONT_BOLD = "C:/Windows/Fonts/segoeuib.ttf"
FONT_BOLD = "C:/Windows/Fonts/segoeuib.ttf"
CORNER_RATIO = 0.2225
LETTER_RATIO = 0.42

# 深色模式：(代号, 产品名, 底板色, 字母色)
# 底板刻意比"纯黑"亮一档（明度约 19%），否则图标在深色任务栏里像一块黑洞，
# 彩虹包裹也完全看不出来（实测 #0A1A2F 时 16px 下彩虹不可见）。
PRODUCTS_DARK = [
    ("M", "素材管理器", "#12314F", "#5EC8F5"),
    ("L", "素材库", "#241A45", "#B39DDB"),
    ("S", "工作室", "#123A32", "#4DD0B1"),
    ("C", "云端", "#3A2210", "#FFB74D"),
    ("A", "助手", "#3A1522", "#FF80AB"),
    ("R", "审阅", "#1E2732", "#B0BEC5"),
]

# 浅色模式：(代号, 产品名, 底板色, 字母色)
# 浅底 + 深字母；底板带轻微色相，避免纯白在浅色任务栏上"消失"。
PRODUCTS_LIGHT = [
    ("M", "素材管理器", "#E9F2FB", "#0F5C8C"),
    ("L", "素材库", "#EFEAF9", "#4B2E8F"),
    ("S", "工作室", "#E3F5F0", "#0E6B57"),
    ("C", "云端", "#FCEFE0", "#96500B"),
    ("A", "助手", "#FBE9EF", "#9B2350"),
    ("R", "审阅", "#EDF1F5", "#334455"),
]

# 彩虹包裹参数：深色模式要更亮一些才看得见；浅色模式要更淡，否则刺眼
RAINBOW_DARK = {"saturation": 0.72, "value": 0.42, "core": 0.050, "fade": 0.42, "mix": 0.08,
                "hueStart": 160, "hueSpan": 100}
RAINBOW_LIGHT = {"saturation": 0.40, "value": 0.98, "core": 0.045, "fade": 0.24, "mix": 0.015,
                 "hueStart": 175, "hueSpan": 70}


def hexToRgb(text: str) -> tuple[int, int, int]:
    """
    十六进制颜色转 RGB 元组。

    :param text: 形如 "#0A1A2F"
    :return: (r, g, b)
    """
    text = text.lstrip("#")
    return tuple(int(text[index:index + 2], 16) for index in (0, 2, 4))


def softPlate(
    color: tuple[int, int, int],
    size: int = SIZE,
    wrapColor: tuple[int, int, int] | None = None,
) -> Image.Image:
    """
    生成底板：中心纯色，边缘向"暗彩色"径向过渡形成包裹层。

    为什么用径向渐变而不是描边：实测细描边在 16px 下会糊成硬边，
    径向过渡没有硬边、缩小时只表现为"边缘偏亮"，既满足"包裹一层
    暗彩色"的诉求，又不失轻量（对比图 H1/H2/H3 已验证）。

    :param color: 中心底板颜色
    :param size: 边长
    :param wrapColor: 边缘包裹颜色（暗彩色）；None 时不做包裹
    :return: RGBA 底板
    """
    center = np.array(color, dtype=float)
    if wrapColor is None:
        array = np.repeat(center[None, None, :], size, axis=0)
        array = np.repeat(array, size, axis=1).astype(np.uint8)
    else:
        edge = np.array(wrapColor, dtype=float)
        yy, xx = np.mgrid[0:size, 0:size]
        distance = np.sqrt((xx - size / 2) ** 2 + (yy - size / 2) ** 2)
        innerRadius = size * 0.30
        outerRadius = size * 0.72
        t = np.clip((distance - innerRadius) / (outerRadius - innerRadius), 0, 1)[..., None]
        array = (center[None, None, :] * (1 - t) + edge[None, None, :] * t).astype(np.uint8)

    plate = Image.fromarray(array, "RGB").convert("RGBA")
    plate.putalpha(squircleMask(size))
    return plate


def squircleMask(size: int, exponent: float = 4.2) -> Image.Image:
    """
    超椭圆（squircle）遮罩。

    相比 `rounded_rectangle` 的等半径圆角，超椭圆在视觉上更"贵"——
    它能避免圆角与直边的生硬接缝（Windows 11 / macOS 图标均采用类似形状）。

    :param size: 边长
    :param exponent: 超椭圆指数，4–5 之间最接近系统图标观感
    :return: L 通道遮罩
    """
    coords = np.linspace(-1, 1, size)
    xx, yy = np.meshgrid(coords, coords)
    radius = (np.abs(xx) ** exponent + np.abs(yy) ** exponent) ** (1 / exponent)
    alpha = np.clip((1.02 - radius) / 0.02, 0, 1) * 255
    return Image.fromarray(alpha.astype(np.uint8), "L")


def letterLayer(
    letter: str, color: tuple[int, int, int], size: int = SIZE,
    fontPath: str = FONT_BOLD, ratio: float = LETTER_RATIO, glow: bool = False,
) -> Image.Image:
    """
    绘制字母层（可选极淡发光，默认关闭以保持轻量）。

    :param letter: 字母
    :param color: 字母颜色
    :param size: 画布边长
    :param fontPath: 字体
    :param ratio: 字号比例
    :param glow: 是否叠加发光
    :return: RGBA 图层
    """
    layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    font = ImageFont.truetype(fontPath, int(size * ratio))
    draw.text((size // 2, size // 2), letter, font=font, anchor="mm", fill=color + (255,))
    if not glow:
        return layer
    blurred = layer.filter(ImageFilter.GaussianBlur(radius=size * 0.016))
    array = np.array(blurred).astype(np.float32)
    array[..., :3] = np.array(color, dtype=np.float32)
    array[..., 3] = np.clip(array[..., 3] * 0.85, 0, 255)
    combined = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    combined.alpha_composite(Image.fromarray(array.astype(np.uint8), "RGBA"))
    combined.alpha_composite(layer)
    return combined


def buildPlateIcon(
    letter: str, plateHex: str, letterHex: str, glow: bool = False,
    fontPath: str = FONT_SEMIBOLD, wrapHex: str | None = None,
) -> Image.Image:
    """
    合成标准产品图标。

    :param letter: 字母
    :param plateHex: 底板色
    :param letterHex: 字母色
    :param glow: 是否加发光（默认不加，保持轻量）
    :param fontPath: 字体
    :return: RGBA 图标
    """
    wrapColor = hexToRgb(wrapHex) if wrapHex else None
    icon = softPlate(hexToRgb(plateHex), wrapColor=wrapColor)
    icon.alpha_composite(
        letterLayer(letter, hexToRgb(letterHex), glow=glow, fontPath=fontPath)
    )
    return icon


def export(image: Image.Image, name: str) -> Image.Image:
    """
    输出 256px PNG 与多尺寸 ICO。

    :param image: 源图
    :param name: 文件名
    :return: 256px 图像
    """
    small = image.resize((256, 256), Image.LANCZOS)
    small.save(OUT / f"{name}.png")
    small.save(
        OUT / f"{name}.ico",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )
    return small


def makeProductLine() -> None:
    """生成产品线全部图标与全家福。"""
    labelFont = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 18)
    icons = []
    for variant, source, rainbow in (
        ("dark", PRODUCTS_DARK, RAINBOW_DARK),
        ("light", PRODUCTS_LIGHT, RAINBOW_LIGHT),
    ):
        for code, product, plateHex, letterHex in source:
            icon = export(
                buildRainbowIcon(code, plateHex, letterHex, rainbow),
                f"{code}_{product}_{variant}",
            )
            icons.append((code, product, variant, icon))

    cell = 190
    dark = [item for item in icons if item[2] == "dark"]
    light = [item for item in icons if item[2] == "light"]

    board = Image.new("RGB", (cell * 6 + 40, 760), "#1c1c1c")
    draw = ImageDraw.Draw(board)
    # 深色行（深色背景）
    for index, (_code, product, _variant, icon) in enumerate(dark):
        x = 40 + index * cell
        board.paste(icon.resize((150, 150), Image.LANCZOS), (x, 20), icon.resize((150, 150), Image.LANCZOS))
        draw.text((x, 182), product, font=labelFont, fill=(235, 235, 235))
        for size, offset in ((48, 0), (32, 54), (16, 92)):
            board.paste(icon.resize((size, size), Image.LANCZOS), (x + offset, 214),
                        icon.resize((size, size), Image.LANCZOS))
        zoomed = icon.resize((16, 16), Image.LANCZOS).resize((48, 48), Image.NEAREST)
        board.paste(zoomed, (x + 118, 214), zoomed)
    draw.text((40, 276), "深色模式（深底亮字）", font=labelFont, fill=(160, 200, 230))

    # 浅色行：单独浅底条，模拟浅色任务栏
    lightStrip = Image.new("RGB", (cell * 6 + 40, 340), "#f3f3f3")
    lightDraw = ImageDraw.Draw(lightStrip)
    for index, (_code, product, _variant, icon) in enumerate(light):
        x = 40 + index * cell
        lightStrip.paste(icon.resize((150, 150), Image.LANCZOS), (x, 20), icon.resize((150, 150), Image.LANCZOS))
        lightDraw.text((x, 182), product, font=labelFont, fill=(40, 40, 40))
        for size, offset in ((48, 0), (32, 54), (16, 92)):
            lightStrip.paste(icon.resize((size, size), Image.LANCZOS), (x + offset, 214),
                             icon.resize((size, size), Image.LANCZOS))
        zoomed = icon.resize((16, 16), Image.LANCZOS).resize((48, 48), Image.NEAREST)
        lightStrip.paste(zoomed, (x + 118, 214), zoomed)
    lightDraw.text((40, 276), "浅色模式（浅底深字）", font=labelFont, fill=(90, 90, 90))
    board.paste(lightStrip, (0, 320))

    board.save(OUT / "产品线全家福.png")
    print("✓ 产品线全家福（双主题）")


def makeWeightComparison() -> None:
    """对比"轻"与"重"两种处理，说明为什么去掉外框与发光。"""
    letter, plate, bright = "M", "#12314F", "#6FD3FF"
    light = buildPlateIcon(letter, plate, bright)  # 规范版：无框无光 Semibold
    heavy = buildPlateIcon(letter, plate, bright, glow=True, fontPath=FONT_BOLD)
    # 重版补一个外框
    heavyCard = heavy.copy()
    frame = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    inset = int(SIZE * 0.012)
    ImageDraw.Draw(frame).rounded_rectangle(
        [inset, inset, SIZE - 1 - inset, SIZE - 1 - inset],
        radius=int(SIZE * 0.215), outline=(255, 255, 255, 60), width=max(2, int(SIZE * 0.006)),
    )
    heavyCard.alpha_composite(frame)

    board = Image.new("RGB", (760, 400), "#1c1c1c")
    draw = ImageDraw.Draw(board)
    labelFont = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 19)
    for index, (label, icon, note) in enumerate((
        ("规范版（轻）", light, "Semibold · 无外框 · 无发光"),
        ("旧版（重）", heavyCard, "Bold · 外框 · 发光 · 高光"),
    )):
        x = 40 + index * 360
        board.paste(icon.resize((200, 200), Image.LANCZOS), (x, 40), icon.resize((200, 200), Image.LANCZOS))
        draw.text((x, 258), label, font=labelFont, fill=(240, 240, 240))
        draw.text((x, 288), note, font=labelFont, fill=(150, 150, 150))
        for size, offset in ((48, 0), (32, 62), (16, 108)):
            board.paste(icon.resize((size, size), Image.LANCZOS), (x + offset, 322),
                        icon.resize((size, size), Image.LANCZOS))
    board.save(OUT / "对比_轻重.png")
    print("✓ 轻重对比")


def main() -> int:
    """
    生成产品线图标与对比图。

    :return: 退出码
    """
    makeProductLine()
    makeWeightComparison()
    return 0




# ---------------------------------------------------- 彩虹包裹（产品线统一签名）

RAINBOW_SATURATION = 0.62
RAINBOW_VALUE = 0.30
RAINBOW_INNER = 0.32
RAINBOW_OUTER = 0.74


def _hsvToRgbArray(hue: np.ndarray, saturation: float, value: float) -> np.ndarray:
    """
    向量化 HSV→RGB（hue 为 0–1）。

    :param hue: 色相数组
    :param saturation: 饱和度
    :param value: 明度
    :return: (..., 3) 的 uint8 数组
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
        rgb[..., channel] = np.select(
            conditions, [choice[channel] for choice in choices], default=value
        )
    return (rgb * 255).astype(np.uint8)


def edgeDistanceField(size: int = SIZE, cornerRatio: float = CORNER_RATIO) -> np.ndarray:
    """
    每个像素到圆角矩形边界的距离（内部为正）。

    上一版把彩虹范围写成「到中心距离 / inner–outer」是错的：圆角方形边缘到
    中心只有 0.5–0.7 个边长，而 outer 设成 0.96 → 边缘混合系数仅 15%–53%，
    彩虹被稀释到几乎不可见。改用**到边缘的距离**后，边缘系数恒为 1。

    :param size: 边长
    :param cornerRatio: 圆角比例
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


def rainbowPlate(
    plateHex: str,
    saturation: float = 0.72,
    value: float = 0.42,
    coreWidth: float = 0.05,
    fadeEnd: float = 0.42,
    centerMix: float = 0.08,
    rotateDeg: float = 0.0,
    hueStartDeg: float = 160.0,
    hueSpanDeg: float = 100.0,
) -> Image.Image:
    """
    生成"边缘饱和彩虹 → 向内渐隐 → 中心保留一丝色相"的底板。

    为什么不用单段渐变：只在外圈一小段内做彩虹（上一版），中心与彩环之间会
    露出一块"内嵌方块"的硬边界，看起来像贴边。三段参数让它向内蔓延：

    - `coreWidth`：纯彩虹带宽度，保证边缘颜色饱满
    - `fadeEnd`：彩虹衰减到 `centerMix` 的位置；越深越融合，但过深会失去沉稳
    - `centerMix`：中心仍保留的彩虹比例（>0 让中心带一丝色相，避免死板的纯色块）

    :param plateHex: 中心底板色
    :param saturation: 彩虹饱和度
    :param value: 彩虹明度
    :param coreWidth: 纯彩虹带宽度（占边长比例）
    :param fadeEnd: 彩虹完全衰减的位置（占边长比例）
    :param centerMix: 中心保留的彩虹比例
    :param rotateDeg: 彩虹起始角度
    :return: RGBA 底板
    """
    center = np.array(hexToRgb(plateHex), dtype=np.float32)
    coords = np.arange(SIZE)
    xx, yy = np.meshgrid(coords, coords)
    angle = np.arctan2(yy - SIZE / 2, xx - SIZE / 2) / (2 * np.pi) - rotateDeg / 360.0
    position = angle % 1.0
    # 邻近色必须用「往返」而非「单向循环」：360° 时首尾同色相可自然闭合，
    # 但 100° 跨度下末端与起始色相差异明显，单向映射会在 0° 处留下断层。
    triangle = 1.0 - np.abs(2.0 * position - 1.0)
    hue = (hueStartDeg / 360.0 + triangle * (hueSpanDeg / 360.0)) % 1.0
    rainbow = _hsvToRgbArray(hue, saturation, value).astype(np.float32)

    distance = edgeDistanceField()
    span = max(1e-6, SIZE * (fadeEnd - coreWidth))
    raw = np.clip(1.0 - (distance - SIZE * coreWidth) / span, 0, 1)
    smooth = raw * raw * (3 - 2 * raw)
    t = centerMix + (1.0 - centerMix) * smooth

    blended = center[None, None, :] * (1 - t[..., None]) + rainbow * t[..., None]
    plate = Image.fromarray(blended.astype(np.uint8), "RGB").convert("RGBA")
    plate.putalpha(squircleMask(SIZE))
    return plate


def buildRainbowIcon(
    letterText: str,
    plateHex: str,
    letterHex: str,
    rainbow: dict | None = None,
    letterRatio: float = LETTER_RATIO,
) -> Image.Image:
    """
    合成彩虹包裹图标。

    :param letterText: 字母
    :param plateHex: 中心底板色
    :param letterHex: 字母色
    :param rainbow: 彩虹参数（saturation/value/inner/outer），None 时用深色默认值
    :param letterRatio: 字号比例
    :return: RGBA 图标
    """
    params = dict(RAINBOW_DARK)
    if rainbow:
        params.update(rainbow)
    icon = rainbowPlate(
        plateHex,
        saturation=params["saturation"],
        value=params["value"],
        coreWidth=params.get("core", 0.05),
        fadeEnd=params.get("fade", 0.42),
        centerMix=params.get("mix", 0.08),
        hueStartDeg=float(params.get("hueStart", 160)),
        hueSpanDeg=float(params.get("hueSpan", 100)),
    )
    icon.alpha_composite(
        letterLayer(letterText, hexToRgb(letterHex), SIZE, ratio=letterRatio)
    )
    return icon


if __name__ == "__main__":
    raise SystemExit(main())
