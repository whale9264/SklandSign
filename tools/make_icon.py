# -*- coding: utf-8 -*-
"""生成程序图标：圆角渐变底 + 白色对勾（输出 icon.ico 与 icon.png）。

用法：python tools/make_icon.py
依赖：Pillow
"""
from __future__ import annotations

import os
import sys

from PIL import Image, ImageDraw

SOURCE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCALE = 4  # 超采样倍数（抗锯齿）
SIZE = 256
S = SIZE * SCALE


def make_icon() -> Image.Image:
    top = (45, 108, 223)     # #2D6CDF
    bottom = (18, 165, 148)  # #12A594

    # 垂直渐变底
    gradient = Image.new('RGBA', (S, S))
    draw = ImageDraw.Draw(gradient)
    for y in range(S):
        t = y / (S - 1)
        color = tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3)) + (255,)
        draw.line([(0, y), (S, y)], fill=color)

    # 左上角柔和的高光
    highlight = Image.new('RGBA', (S, S), (0, 0, 0, 0))
    hd = ImageDraw.Draw(highlight)
    hd.ellipse([-S * 0.35, -S * 0.45, S * 0.75, S * 0.42], fill=(255, 255, 255, 38))
    gradient = Image.alpha_composite(gradient, highlight)

    # 圆角方形蒙版
    mask = Image.new('L', (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, S - 1, S - 1], radius=int(S * 0.23), fill=255)
    gradient.putalpha(mask)

    # 白色对勾（圆头圆角）
    layer = Image.new('RGBA', (S, S), (0, 0, 0, 0))
    ld = ImageDraw.Draw(layer)
    points = [(S * 0.285, S * 0.525), (S * 0.45, S * 0.68), (S * 0.725, S * 0.365)]
    width = int(S * 0.105)
    ld.line(points, fill=(255, 255, 255, 255), width=width, joint='curve')
    for x, y in points:
        r = width // 2
        ld.ellipse([x - r, y - r, x + r, y + r], fill=(255, 255, 255, 255))
    gradient = Image.alpha_composite(gradient, layer)

    return gradient.resize((SIZE, SIZE), Image.LANCZOS)


def main() -> int:
    icon = make_icon()
    ico_path = os.path.join(SOURCE_DIR, 'icon.ico')
    png_path = os.path.join(SOURCE_DIR, 'icon.png')
    icon.save(ico_path, format='ICO',
              sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (24, 24), (16, 16)])
    icon.resize((64, 64), Image.LANCZOS).save(png_path, format='PNG')
    print('icon saved:', ico_path)
    print('icon saved:', png_path)
    return 0


if __name__ == '__main__':
    sys.exit(main())
