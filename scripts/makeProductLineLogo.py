"""
KitBash 产品线标识（K 图标）。

设计约束：必须与子产品图标**明显区别**。子产品的特征是
「方形 squircle + 单色深底 + 边缘邻近色彩虹 + 居中单字母」，
因此产品线标识在三个维度上反向处理：

1. 形状：**圆形**（对比方形的 squircle）
2. 配色：**整体多色渐变**（对比深底 + 边缘彩虹）
3. 构图：**字母 + 点阵/色带元素**（对比纯字母）

三个方案分别强化其中一个维度，输出到产品线通用标准的 assets/ 目录。
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

OUT = Path("E:/Python/KitBash/产品线通用标准/assets")
OUT.mkdir(parents=True, exist_ok=True)
SIZE = 1024
FONT_BOLD = "C:/Windows/Fonts/segoeuib.ttf"

CYAN = np.array([34, 211, 238], dtype=float)     # #22D3EE
VIOLET = np.array([139, 92, 246], dtype=float)   # #8B5CF6
PINK = np.array([244, 114, 182], dtype=float)    # #F472B6
AMBER = np.array([251, 191, 36], dtype=float)    # #FBBF24


def diagonalGradient(startColor: np.ndarray, endColor: np.ndarray, size: int = SIZE) -> Image.Image:
    """
    生成对角线性渐变底图。

    :param startColor: 左上角颜色
    :param endColor: 右下角颜色
    :param size: 边长
    :return: RGB 图像
    """
    coords = np.linspace(0, 1, size)
    xx, yy = np.meshgrid(coords, coords)
    t = np.clip((xx + yy) / 2.0, 0, 1)[..., None]
    array = startColor[None, None, :] * (1 - t) + endColor[None, None, :] * t
    return Image.fromarray(array.astype(np.uint8), "RGB")


def circleMask(size: int = SIZE) -> Image.Image:
    """
    圆形遮罩（抗锯齿：用超椭圆指数 2 + 边缘软过渡）。

    :param size: 边长
    :return: L 通道遮罩
    """
    coords = np.linspace(-1, 1, size)
    xx, yy = np.meshgrid(coords, coords)
    radius = np.sqrt(xx ** 2 + yy ** 2)
    alpha = np.clip((1.0 - radius) / 0.006, 0, 1) * 255
    return Image.fromarray(alpha.astype(np.uint8), "L")


def squircleMask(size: int = SIZE, exponent: float = 4.2) -> Image.Image:
    """
    超椭圆遮罩（与子产品一致，用于对比方案）。

    :param size: 边长
    :param exponent: 指数
    :return: L 通道遮罩
    """
    coords = np.linspace(-1, 1, size)
    xx, yy = np.meshgrid(coords, coords)
    radius = (np.abs(xx) ** exponent + np.abs(yy) ** exponent) ** (1 / exponent)
    alpha = np.clip((1.02 - radius) / 0.02, 0, 1) * 255
    return Image.fromarray(alpha.astype(np.uint8), "L")


def drawLetter(layer: Image.Image, text: str, color: tuple, ratio: float, offsetX: int = 0) -> None:
    """
    在图层上绘制字母。

    :param layer: 目标图层
    :param text: 字母
    :param color: RGB 颜色
    :param ratio: 字号比例
    :param offsetX: 水平偏移（像素）
    """
    font = ImageFont.truetype(FONT_BOLD, int(SIZE * ratio))
    ImageDraw.Draw(layer).text(
        (SIZE // 2 + offsetX, SIZE // 2), text, font=font, anchor="mm", fill=color + (255,)
    )


def logoCircleDots() -> Image.Image:
    """
    方案 L1：圆形渐变底 + K + 右侧 2×2 点阵（点阵暗示"多个工具"）。
    """
    base = diagonalGradient(CYAN, VIOLET).convert("RGBA")
    base.putalpha(circleMask())

    layer = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    # K 略偏左，为右侧点阵留位
    drawLetter(layer, "K", (255, 255, 255), 0.44, offsetX=-int(SIZE * 0.075))
    # 右侧 2×2 点阵
    dotSize = int(SIZE * 0.062)
    gap = int(SIZE * 0.036)
    startX = int(SIZE * 0.665)
    startY = SIZE // 2 - (dotSize * 2 + gap) // 2
    for row in range(2):
        for col in range(2):
            x = startX + col * (dotSize + gap)
            y = startY + row * (dotSize + gap)
            draw.rounded_rectangle(
                [x, y, x + dotSize, y + dotSize],
                radius=int(dotSize * 0.3),
                fill=(255, 255, 255, 165),
            )
    base.alpha_composite(layer)
    return base


def logoSquareBars() -> Image.Image:
    """
    方案 L2：方形渐变底 + K + 底部四段色块（四段代表产品线各产品的色系）。
    """
    base = diagonalGradient(CYAN, VIOLET).convert("RGBA")
    base.putalpha(squircleMask())

    layer = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    drawLetter(layer, "K", (255, 255, 255), 0.44, offsetX=0)

    # 底部四段色块：用四个独立圆角矩形排列，整体读作一条渐变带
    totalWidth = int(SIZE * 0.44)
    gap = int(SIZE * 0.016)
    segWidth = (totalWidth - gap * 3) // 4
    height = int(SIZE * 0.05)
    left = (SIZE - totalWidth) // 2
    top = int(SIZE * 0.735)
    alphas = (240, 195, 150, 105)
    for index, alpha in enumerate(alphas):
        x = left + index * (segWidth + gap)
        draw.rounded_rectangle(
            [x, top, x + segWidth, top + height],
            radius=height // 2,
            fill=(255, 255, 255, alpha),
        )
    base.alpha_composite(layer)
    return base


def logoCircleSplit() -> Image.Image:
    """
    方案 L3：圆形双色 K（左半青、右半紫）+ 细圆环，极简但有辨识度。
    """
    # 深底圆形，环内为渐变
    base = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    gradient = diagonalGradient(CYAN, VIOLET).convert("RGBA")
    gradient.putalpha(circleMask())
    base.alpha_composite(gradient)

    # 内侧一圈白色细环（区分于实心渐变）
    ring = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    inset = int(SIZE * 0.055)
    ImageDraw.Draw(ring).ellipse(
        [inset, inset, SIZE - inset, SIZE - inset],
        outline=(255, 255, 255, 90),
        width=max(3, int(SIZE * 0.008)),
    )
    base.alpha_composite(ring)

    # K：用两次绘制做左右分色（左青白、右白）
    leftLayer = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    drawLetter(leftLayer, "K", (255, 255, 255), 0.42)
    rightClip = Image.new("L", (SIZE, SIZE), 0)
    ImageDraw.Draw(rightClip).rectangle([SIZE // 2, 0, SIZE, SIZE], fill=255)
    # 左半：略暗的白，右半：纯白 → 形成细微分色
    leftPart = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    leftPart.paste(leftLayer, (0, 0), Image.composite(
        leftLayer.getchannel("A"), Image.new("L", (SIZE, SIZE), 0),
        Image.eval(rightClip, lambda value: 255 - value)
    ))
    base.alpha_composite(leftPart)
    base.alpha_composite(leftLayer)
    return base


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
    生成三个产品线标识方案，并出与子产品图标的对比图。

    :return: 退出码
    """
    logos = [
        ("K1_圆形点阵", logoCircleDots()),
        ("K2_方形四色条", logoSquareBars()),
        ("K3_圆形细环", logoCircleSplit()),
    ]
    smalls = [(name, export(image, name)) for name, image in logos]

    # 取一个子产品图标作对照
    memberPath = Path("E:/Python/KitBash/素材管理器/素材管理器1.0/assets/productline/M_素材管理器_dark.png")
    member = Image.open(memberPath).convert("RGBA") if memberPath.exists() else None

    labelFont = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 18)
    board = Image.new("RGB", (4 * 330 + 40, 520), "#1c1c1c")
    draw = ImageDraw.Draw(board)
    cells = [(name, icon) for name, icon in smalls]
    if member is not None:
        cells.append(("子产品（对照）", member.resize((256, 256), Image.LANCZOS)))
    for index, (name, icon) in enumerate(cells):
        x = 40 + index * 330
        board.paste(icon.resize((240, 240), Image.LANCZOS), (x, 30), icon.resize((240, 240), Image.LANCZOS))
        draw.text((x, 282), name, font=labelFont, fill=(240, 240, 240))
        for size, offset in ((48, 0), (32, 58), (16, 100)):
            board.paste(icon.resize((size, size), Image.LANCZOS), (x + offset, 312),
                        icon.resize((size, size), Image.LANCZOS))
        zoomed = icon.resize((16, 16), Image.LANCZOS).resize((64, 64), Image.NEAREST)
        board.paste(zoomed, (x + 140, 312), zoomed)
    board.save(OUT / "对比_产品线标识.png")
    print(f"✓ 输出到 {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
