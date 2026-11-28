"""
生成应用图标：Adobe 风格（深色圆角底 + 中央字母 + 发光 + 外圈细边）。

用法：python scripts/makeIcons.py
输出到 assets/candidates/：每个方案一份 256px PNG 与多尺寸 ICO。
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

OUT = Path(__file__).resolve().parent.parent / "assets" / "candidates"
OUT.mkdir(parents=True, exist_ok=True)

SCALE = 4
SIZE = 256 * SCALE
FONT_BOLD = "C:/Windows/Fonts/segoeuib.ttf"
FONT_SEMIBOLD = "C:/Windows/Fonts/segoeui.ttf"


def verticalGradient(size: int, top: tuple, bottom: tuple) -> Image.Image:
    """
    生成竖直渐变。

    :param size: 边长
    :param top: 顶部颜色 (r, g, b)
    :param bottom: 底部颜色
    :return: RGB 图像
    """
    columnTop = np.array(top, dtype=float)
    columnBottom = np.array(bottom, dtype=float)
    t = np.linspace(0, 1, size)[:, None]
    column = columnTop[None, :] + (columnBottom - columnTop)[None, :] * t
    array = np.repeat(column[:, None, :], size, axis=1).astype(np.uint8)
    return Image.fromarray(array, "RGB")


def roundedMask(size: int, radiusRatio: float = 0.225) -> Image.Image:
    """
    圆角方形遮罩。

    :param size: 边长
    :param radiusRatio: 圆角占边长的比例
    :return: L 通道遮罩
    """
    mask = Image.new("L", (size, size), 0)
    draw = ImageDraw.Draw(mask)
    draw.rounded_rectangle(
        [0, 0, size - 1, size - 1], radius=int(size * radiusRatio), fill=255
    )
    return mask


def glowText(
    size: int, text: str, fontPath: str, fontRatio: float, color: tuple, glowColor: tuple
) -> Image.Image:
    """
    绘制带发光的字母层。

    :param size: 画布边长
    :param text: 字母内容
    :param fontPath: 字体文件
    :param fontRatio: 字号占边长比例
    :param color: 主字母颜色
    :param glowColor: 发光颜色
    :return: RGBA 图层
    """
    layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    font = ImageFont.truetype(fontPath, int(size * fontRatio))
    draw = ImageDraw.Draw(layer)
    # 用 anchor="mm" 精确居中，避免不同字母宽度导致偏移
    draw.text((size // 2, size // 2), text, font=font, anchor="mm", fill=color + (255,))

    # 发光：复制 → 高斯模糊 → 提高亮度后叠加
    glow = layer.filter(ImageFilter.GaussianBlur(radius=size * 0.022))
    glowArray = np.array(glow).astype(np.float32)
    glowArray[..., :3] = np.array(glowColor, dtype=np.float32)
    glowArray[..., 3] = np.clip(glowArray[..., 3] * 1.6, 0, 255)
    glowLayer = Image.fromarray(glowArray.astype(np.uint8), "RGBA")

    combined = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    combined.alpha_composite(glowLayer)
    combined.alpha_composite(layer)
    return combined


def buildIcon(
    letters: str,
    baseTop: tuple,
    baseBottom: tuple,
    letterColor: tuple,
    glowColor: tuple,
    borderColor: tuple,
    fontRatio: float = 0.42,
) -> Image.Image:
    """
    合成一个完整图标。

    :param letters: 字母内容（如 "MM"）
    :param baseTop: 背景顶部颜色
    :param baseBottom: 背景底部颜色
    :param letterColor: 字母颜色
    :param glowColor: 发光颜色
    :param borderColor: 外圈描边颜色（RGBA）
    :param fontRatio: 字号比例
    :return: RGBA 图标（SIZE×SIZE）
    """
    background = verticalGradient(SIZE, baseTop, baseBottom).convert("RGBA")
    mask = roundedMask(SIZE)
    background.putalpha(mask)

    card = background.copy()
    letters_layer = glowText(
        SIZE,
        letters,
        FONT_BOLD if len(letters) > 1 else FONT_BOLD,
        fontRatio,
        letterColor,
        glowColor,
    )
    card.alpha_composite(letters_layer)

    # 外圈细边：靠内 1.5px 的圆角描边，模拟 Adobe 图标的浮起感
    border = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    borderDraw = ImageDraw.Draw(border)
    inset = int(SIZE * 0.012)
    width = max(2, int(SIZE * 0.006))
    borderDraw.rounded_rectangle(
        [inset, inset, SIZE - 1 - inset, SIZE - 1 - inset],
        radius=int(SIZE * 0.215),
        outline=borderColor,
        width=width,
    )
    card.alpha_composite(border)

    # 顶部高光（很淡的一层），让深底不显死板
    highlight = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    highlightDraw = ImageDraw.Draw(highlight)
    highlightDraw.ellipse(
        [-SIZE * 0.25, -SIZE * 0.55, SIZE * 1.25, SIZE * 0.42],
        fill=(255, 255, 255, 10),
    )
    highlight.putalpha(Image.composite(highlight.getchannel("A"), Image.new("L", (SIZE, SIZE), 0), mask))
    card.alpha_composite(highlight)
    return card


def export(image: Image.Image, name: str) -> None:
    """
    输出 PNG 与多尺寸 ICO。

    :param image: 源图
    :param name: 文件名（不含扩展名）
    """
    small = image.resize((256, 256), Image.LANCZOS)
    small.save(OUT / f"{name}.png")
    small.save(
        OUT / f"{name}.ico",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )
    print(f"✓ {name}")


SCHEMES = [
    # (字母, 背景顶部, 背景底部, 字母色, 发光色, 描边色, 文件名)
    ("MM", (11, 22, 44), (6, 14, 30), (79, 195, 247), (33, 150, 243), (255, 255, 255, 46), "E1_MM蓝"),
    ("MM", (24, 12, 42), (12, 6, 24), (179, 136, 255), (124, 77, 255), (255, 255, 255, 46), "E2_MM紫"),
    ("AM", (8, 26, 34), (4, 16, 22), (77, 208, 225), (0, 172, 193), (255, 255, 255, 46), "E3_AM青"),
    ("SC", (30, 16, 14), (18, 9, 8), (255, 171, 91), (244, 120, 32), (255, 255, 255, 46), "E4_SC橙"),
    ("M", (11, 22, 44), (6, 14, 30), (79, 195, 247), (33, 150, 243), (255, 255, 255, 46), "E5_M单字"),
]


def main() -> int:
    """
    生成全部方案并输出对比图。

    :return: 退出码
    """
    icons = []
    for letters, top, bottom, color, glow, border, name in SCHEMES:
        ratio = 0.46 if len(letters) == 1 else (0.42 if len(letters) == 2 else 0.34)
        image = buildIcon(letters, top, bottom, color, glow, border, ratio)
        export(image, name)
        icons.append((name, image.resize((256, 256), Image.LANCZOS)))

    # 对比图：深色底（模拟任务栏）+ 小尺寸行
    padding = 24
    cell = 256 + padding * 2
    board = Image.new("RGB", (cell * len(icons), cell + 120), "#202020")
    for index, (_name, icon) in enumerate(icons):
        board.paste(icon, (padding + index * cell, padding), icon)
        for size, offset in ((64, 16), (48, 92), (32, 156), (16, 200)):
            thumb = icon.resize((size, size), Image.LANCZOS)
            board.paste(thumb, (padding + index * cell + offset, cell + 40), thumb)
    boardPath = OUT / "对比_字母风格.png"
    board.save(boardPath)
    print(f"✓ 对比图 → {boardPath}")
    makeLayered()
    makeStyleComparison()
    makeVivid()
    return 0




# ============================================================ Red Giant 风格

def roundedCard(size: int, color: tuple, radiusRatio: float = 0.16) -> Image.Image:
    """
    生成一张彩色圆角卡片（带轻微渐变，避免死板）。

    :param size: 卡片边长
    :param color: 主色 (r, g, b)
    :param radiusRatio: 圆角比例
    :return: RGBA 卡片
    """
    top = tuple(min(255, int(channel * 1.12)) for channel in color)
    bottom = tuple(max(0, int(channel * 0.82)) for channel in color)
    card = verticalGradient(size, top, bottom).convert("RGBA")
    card.putalpha(roundedMask(size, radiusRatio))
    return card


def buildLayeredIcon(
    letters: str,
    cardColors: list[tuple],
    letterColor: tuple = (255, 255, 255),
    underline: bool = True,
) -> Image.Image:
    """
    合成 Red Giant 风格图标：错位彩色卡片 + 中央黑块 + 白色字母。

    :param letters: 字母内容
    :param cardColors: 卡片颜色列表（3–4 个）
    :param letterColor: 字母颜色
    :param underline: 是否在字母下画短横线
    :return: RGBA 图标
    """
    canvas = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    cardSize = int(SIZE * 0.70)
    center = SIZE // 2

    # 卡片按固定角度错位摆放：角度小、位移明显，形成"层叠露出边角"的效果
    placements = [(-11, -0.16, -0.13), (10, 0.16, -0.10), (0, 0.02, 0.18), (-6, -0.20, 0.12)]
    for index, color in enumerate(cardColors):
        angle, dx, dy = placements[index % len(placements)]
        card = roundedCard(cardSize, color).rotate(angle, resample=Image.BICUBIC, expand=True)
        left = int(center + dx * SIZE - card.width / 2)
        top = int(center + dy * SIZE - card.height / 2)
        canvas.alpha_composite(card, (left, top))

    # 中央黑色主块（接近直角，Red Giant 的标志性做法）
    blockSize = int(SIZE * 0.60)
    block = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    blockDraw = ImageDraw.Draw(block)
    left = (SIZE - blockSize) // 2
    top = int((SIZE - blockSize) / 2)
    blockDraw.rounded_rectangle(
        [left, top, left + blockSize, top + blockSize],
        radius=int(blockSize * 0.045),
        fill=(6, 6, 8, 255),
    )
    canvas.alpha_composite(block)

    # 白色字母
    textLayer = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    textDraw = ImageDraw.Draw(textLayer)
    ratio = 0.30 if len(letters) >= 2 else 0.34
    font = ImageFont.truetype(FONT_BOLD, int(SIZE * ratio))
    textY = center - (SIZE * 0.035 if underline else 0)
    textDraw.text((center, textY), letters, font=font, anchor="mm", fill=letterColor + (255,))
    if underline:
        barWidth = int(blockSize * 0.34)
        barHeight = max(3, int(SIZE * 0.018))
        barY = top + blockSize - int(blockSize * 0.16)
        textDraw.rectangle(
            [center - barWidth // 2, barY, center + barWidth // 2, barY + barHeight],
            fill=letterColor + (235,),
        )
    canvas.alpha_composite(textLayer)
    return canvas


def makeLayered() -> None:
    """生成 Red Giant 风格的两版并输出。"""
    variants = [
        ("F1_层叠三色", "MM", [(232, 38, 45), (0, 166, 81), (255, 194, 14)]),
        ("F2_层叠四色", "M", [(15, 91, 170), (0, 172, 193), (255, 122, 0), (232, 38, 45)]),
    ]
    for name, letters, colors in variants:
        export(buildLayeredIcon(letters, colors), name)


def makeStyleComparison() -> None:
    """把三种路线放在同一张图上，按真实显示尺寸对比。"""
    adobe = buildIcon("MM", (11, 22, 44), (6, 14, 30), (79, 195, 247), (33, 150, 243), (255, 255, 255, 46), 0.42)
    layered = buildLayeredIcon("MM", [(232, 38, 45), (0, 166, 81), (255, 194, 14)])
    from pathlib import Path as _Path

    geometricPath = _Path(__file__).resolve().parent.parent / "assets" / "candidates" / "A_网格.png"
    geometric = Image.open(geometricPath).convert("RGBA") if geometricPath.exists() else adobe

    samples = [("Adobe 极简", adobe), ("Red Giant 层叠", layered), ("图形隐喻", geometric)]
    board = Image.new("RGB", (3 * 340 + 40, 460), "#1f1f1f")
    draw = ImageDraw.Draw(board)
    labelFont = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 20)
    for index, (label, icon) in enumerate(samples):
        x = 40 + index * 340
        big = icon.resize((220, 220), Image.LANCZOS)
        board.paste(big, (x, 50), big)
        draw.text((x, 285), label, font=labelFont, fill=(230, 230, 230))
        # 任务栏尺寸：48 / 32 / 16
        for size, offset in ((48, 0), (32, 66), (16, 112)):
            thumb = icon.resize((size, size), Image.LANCZOS)
            board.paste(thumb, (x + offset, 330), thumb)
        draw.text((x, 400), "48        32      16 px", font=labelFont, fill=(150, 150, 150))
    boardPath = OUT / "对比_三种风格.png"
    board.save(boardPath)
    print(f"✓ 三风格对比 → {boardPath}")




# ==================================================== 折中方案：彩色但不层叠

def buildVividIcon(
    letter: str,
    top: tuple,
    bottom: tuple,
    letterColor: tuple = (255, 255, 255),
    blockColor: tuple | None = None,
) -> Image.Image:
    """
    合成"彩色底 + 单字母"图标：保留彩色辨识度，但去掉小尺寸下会糊的层叠。

    :param letter: 单个字母
    :param top: 背景顶部颜色
    :param bottom: 背景底部颜色
    :param letterColor: 字母颜色
    :param blockColor: 若给出，则在中央画一块深色方块（Red Giant 的记忆点）
    :return: RGBA 图标
    """
    background = verticalGradient(SIZE, top, bottom).convert("RGBA")
    mask = roundedMask(SIZE)
    background.putalpha(mask)

    card = background.copy()
    if blockColor is not None:
        blockSize = int(SIZE * 0.62)
        block = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
        blockDraw = ImageDraw.Draw(block)
        left = (SIZE - blockSize) // 2
        blockDraw.rounded_rectangle(
            [left, left, left + blockSize, left + blockSize],
            radius=int(blockSize * 0.06),
            fill=blockColor + (255,),
        )
        card.alpha_composite(block)

    letters_layer = glowText(
        SIZE, letter, FONT_BOLD, 0.50, letterColor, letterColor
    )
    card.alpha_composite(letters_layer)

    border = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    borderDraw = ImageDraw.Draw(border)
    inset = int(SIZE * 0.012)
    borderDraw.rounded_rectangle(
        [inset, inset, SIZE - 1 - inset, SIZE - 1 - inset],
        radius=int(SIZE * 0.215),
        outline=(255, 255, 255, 52),
        width=max(2, int(SIZE * 0.006)),
    )
    card.alpha_composite(border)
    return card


def makeVivid() -> None:
    """生成三版折中方案。"""
    variants = [
        ("G1_红橙白字", "M", (232, 38, 45), (255, 140, 0), (255, 255, 255), None),
        ("G2_蓝青白字", "M", (37, 99, 235), (6, 182, 212), (255, 255, 255), None),
        ("G3_彩色黑块", "M", (255, 194, 14), (255, 122, 0), (255, 255, 255), (8, 8, 10)),
    ]
    for name, letter, top, bottom, color, block in variants:
        export(buildVividIcon(letter, top, bottom, color, block), name)

    # 四方案最终对比（含 16px 放大观察）
    adobe = buildIcon("M", (11, 22, 44), (6, 14, 30), (79, 195, 247), (33, 150, 243), (255, 255, 255, 46), 0.46)
    layered = buildLayeredIcon("MM", [(232, 38, 45), (0, 166, 81), (255, 194, 14)])
    vivid = buildVividIcon("M", (232, 38, 45), (255, 140, 0), (255, 255, 255), None)
    vividBlock = buildVividIcon("M", (255, 194, 14), (255, 122, 0), (255, 255, 255), (8, 8, 10))

    samples = [
        ("① 深底极简", adobe),
        ("② 彩色层叠", layered),
        ("③ 彩色单字母", vivid),
        ("④ 彩色+黑块", vividBlock),
    ]
    board = Image.new("RGB", (4 * 300 + 40, 520), "#1f1f1f")
    draw = ImageDraw.Draw(board)
    labelFont = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 19)
    for index, (label, icon) in enumerate(samples):
        x = 40 + index * 300
        big = icon.resize((200, 200), Image.LANCZOS)
        board.paste(big, (x, 40), big)
        draw.text((x, 258), label, font=labelFont, fill=(235, 235, 235))
        # 真实尺寸 + 16px 放大 4 倍观察
        for size, offset in ((48, 0), (32, 62), (16, 108)):
            board.paste(icon.resize((size, size), Image.LANCZOS), (x + offset, 296), icon.resize((size, size), Image.LANCZOS))
        zoomed = icon.resize((16, 16), Image.LANCZOS).resize((64, 64), Image.NEAREST)
        board.paste(zoomed, (x + 130, 296), zoomed)
        draw.text((x, 375), "48   32   16   ←16放大", font=labelFont, fill=(150, 150, 150))
    boardPath = OUT / "对比_最终四方案.png"
    board.save(boardPath)
    print(f"✓ 四方案对比 → {boardPath}")


if __name__ == "__main__":
    raise SystemExit(main())
