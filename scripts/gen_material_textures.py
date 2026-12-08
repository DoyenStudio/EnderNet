# coding=utf-8
"""EnderNet 生存材料的 16x16 像素画源文件。

    python -B scripts/gen_material_textures.py
    python -B scripts/gen_material_textures.py --check
    python -B scripts/gen_material_textures.py --preview <绝对PNG路径>

默认只补缺失的 PNG。已有贴图（含手绘调整）保留；--force 仅用于明确重画
本脚本列出的新增图标，永远不涉及旧设备、旧内存或已有工具贴图。
资产编码只用标准库；可选的预览拼图使用 Pillow。

视觉约定：青蓝水晶/光学、金色逻辑、紫色运算、冰蓝工程、冷白石英饰面、墨绿末影钢。
材料轮廓区分原料、薄电路、封装芯片、功能核心、介质；无字母占位或纯色方块。
"""

import argparse
import os
import sys

from _console import use_utf8_stdout
from _png import png_bytes, read_png


REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEXTURE_ROOT = os.path.join(REPO, "endernet_rp", "textures", "endernet")
TRANSPARENT = (0, 0, 0, 0)
COLORS = {
    ".": TRANSPARENT,
    "ink": "#1b222d", "black": "#242c38", "deep": "#343d4c",
    "shadow": "#5c6777", "edge": "#8995a5", "steel": "#b5c1cf",
    "white": "#e3e8ef", "light": "#f7fbff", "bluegray": "#7394a6",
    "cyan0": "#d1f7ff", "cyan1": "#7fe9ff", "cyan2": "#2fb7e0",
    "cyan3": "#177b9d", "cyan4": "#1d4d62",
    "gold0": "#fff0a6", "gold1": "#ffc95c", "gold2": "#d18f2a",
    "gold3": "#896322", "gold4": "#503c21",
    "violet0": "#e8d7ff", "violet1": "#c48dff", "violet2": "#8f52e8",
    "violet3": "#6539a2", "violet4": "#372650",
    "blue0": "#bdd7ff", "blue1": "#7aa4ff", "blue2": "#3a68d9",
    "blue3": "#223c7e", "blue4": "#182744",
    "wood0": "#ebd4a5", "wood1": "#c7a571", "wood2": "#a88654",
    "wood3": "#775a37", "wood4": "#4f3c28",
    "end0": "#edf0bf", "end1": "#dfe3aa", "end2": "#ccd393",
    "end3": "#bbc380", "end4": "#a4ac6f",
    "hot0": "#ffecb2", "hot1": "#ffbb55", "hot2": "#e96938",
    "hot3": "#9d3434", "hot4": "#582f39",
    "ender0": "#c4f7e6", "ender1": "#63d9b8", "ender2": "#2a9c84",
    "ender3": "#1a6a5d", "ender4": "#123d39",
}


def color(token):
    value = COLORS.get(token, token)
    if isinstance(value, tuple):
        return value
    value = value.lstrip("#")
    return tuple(int(value[index:index + 2], 16) for index in (0, 2, 4)) + (255,)


class PixelArt(object):
    def __init__(self, background="."):
        self.rows = [[color(background) for _ in range(16)] for _ in range(16)]

    def dot(self, x, y, token):
        if 0 <= x < 16 and 0 <= y < 16:
            self.rows[y][x] = color(token)
        return self

    def rect(self, x, y, w, h, token):
        for py in range(y, y + h):
            for px in range(x, x + w):
                self.dot(px, py, token)
        return self

    def h(self, x, y, length, token):
        return self.rect(x, y, length, 1, token)

    def v(self, x, y, length, token):
        return self.rect(x, y, 1, length, token)

    def box(self, x, y, w, h, token):
        return self.h(x, y, w, token).h(x, y + h - 1, w, token).v(
            x, y, h, token).v(x + w - 1, y, h, token)

    def points(self, points, token):
        for x, y in points:
            self.dot(x, y, token)
        return self


def crystal(charged=False):
    art = PixelArt()
    # Tall central prism plus two slanting shards. Facets stay readable at 16px.
    for y, left, right in ((1, 8, 8), (2, 7, 9), (3, 6, 10), (4, 6, 10),
                           (5, 6, 10), (6, 6, 10), (7, 6, 10), (8, 6, 10),
                           (9, 6, 10), (10, 6, 10), (11, 7, 9), (12, 8, 8)):
        art.h(left, y, right - left + 1, "cyan4")
        if right > left:
            art.h(left + 1, y, right - left, "cyan2")
            art.dot(right, y, "cyan3")
    art.v(7, 4, 7, "cyan0" if charged else "cyan1").v(8, 3, 8, "cyan2")
    art.dot(8, 2, "light").dot(9, 4, "cyan1")
    art.points(((3, 6), (4, 7), (5, 8), (5, 9), (6, 10), (6, 11), (7, 12)), "cyan4")
    art.points(((3, 7), (3, 8), (4, 9), (4, 10), (5, 11), (6, 12)), "cyan3")
    art.points(((4, 7), (4, 8), (5, 9), (5, 10), (6, 11)), "cyan1")
    art.points(((13, 6), (12, 7), (12, 8), (11, 9), (11, 10), (10, 11)), "cyan4")
    art.points(((12, 8), (12, 9), (11, 10), (11, 11), (10, 12)), "cyan2")
    art.h(5, 13, 7, "cyan4").h(6, 12, 5, "cyan3")
    if charged:
        art.v(8, 4, 7, "cyan0").dot(9, 6, "light")
        art.points(((2, 2), (1, 3), (3, 3), (2, 4), (13, 2), (14, 3), (13, 4)), "cyan1")
        art.dot(2, 3, "light").dot(13, 3, "light").dot(14, 11, "cyan0")
    return art


def dust(quartz=False):
    art = PixelArt()
    colors = ("edge", "steel", "white", "light") if quartz else (
        "cyan4", "cyan3", "cyan2", "cyan1")
    outline, dark, mid, high = colors
    spans = ((5, 7, 8), (6, 6, 9), (7, 5, 10), (8, 4, 11),
             (9, 3, 12), (10, 2, 13), (11, 2, 13), (12, 3, 12))
    for y, a, b in spans:
        art.h(a, y, b - a + 1, outline).h(a + 1, y, max(0, b - a - 1), dark)
    art.h(5, 8, 5, mid).h(4, 10, 7, mid).h(6, 7, 3, mid)
    art.points(((7, 6), (6, 8), (9, 8), (4, 10), (7, 10), (10, 11)), high)
    art.points(((2, 7), (12, 5), (11, 3), (5, 3), (1, 12), (14, 10)), mid)
    art.points(((4, 13), (10, 13), (13, 8)), outline)
    return art


def glass_panel():
    art = PixelArt()
    art.rect(3, 2, 10, 12, "cyan4").box(2, 1, 12, 14, "edge")
    art.h(3, 1, 10, "light").v(2, 2, 11, "white")
    art.h(3, 14, 10, "steel").v(13, 2, 12, "bluegray")
    art.rect(4, 3, 8, 9, "cyan3").v(11, 3, 9, "cyan2")
    art.points(((5, 4), (6, 4), (4, 5), (5, 5), (6, 8), (7, 7), (8, 6),
                (9, 5), (9, 10), (10, 9)), "cyan0")
    art.h(4, 12, 8, "cyan2")
    return art


def casing(reinforced=False):
    """石英机壳：铁框、白色石英饰面；强化机壳：末影钢外甲、四角铆钉。"""
    art = PixelArt()
    frame, face = ("ender3", "ender2") if reinforced else ("edge", "steel")
    art.rect(2, 4, 10, 10, frame).box(2, 4, 10, 10, face)
    art.h(3, 3, 10, "ender1" if reinforced else "light").h(4, 2, 9, "ender0" if reinforced else "white")
    art.v(13, 3, 9, "ender4" if reinforced else "shadow").v(12, 4, 9, frame)
    art.rect(4, 6, 6, 6, "white").box(3, 5, 8, 8, "steel" if reinforced else "white")
    art.h(4, 5, 6, "light").h(4, 11, 6, "edge").v(9, 6, 5, "edge")
    # 石英纹
    art.points(((5, 7), (6, 8), (7, 8), (8, 9), (5, 10)), "steel")
    art.points(((3, 5), (10, 5), (3, 12), (10, 12)), "ender1" if reinforced else "edge")
    if reinforced:
        art.v(12, 6, 4, "ender1").dot(12, 7, "ender0")
        art.points(((2, 4), (11, 4), (2, 13), (11, 13)), "ender0")
    return art


def ender_steel_ingot():
    """末影钢锭：原版锭的轮廓，墨绿钢色，顶面一道末影光。"""
    art = PixelArt()
    for y, left, right in ((5, 5, 12), (6, 4, 12), (7, 3, 12), (8, 2, 12), (9, 2, 11), (10, 2, 10), (11, 3, 9)):
        art.h(left, y, right - left + 1, "ender3")
    art.h(5, 5, 7, "ender1").h(4, 6, 7, "ender2").h(3, 7, 7, "ender2")
    art.h(5, 5, 3, "ender0").dot(4, 6, "ender0")
    art.h(2, 8, 10, "ender2").h(3, 8, 6, "ender1")
    art.v(12, 5, 4, "ender4").v(11, 9, 1, "ender4").dot(10, 10, "ender4")
    art.h(2, 9, 9, "ender3").h(2, 10, 8, "ender3").h(3, 11, 6, "ender4")
    art.points(((6, 7), (9, 6)), "violet1")
    return art


def network_core():
    """网络核心：八角形谐振水晶球，末影钢环，四向接点。"""
    art = PixelArt()
    for y, left, right in ((3, 6, 9), (4, 4, 11), (5, 3, 12), (6, 3, 12), (7, 3, 12),
                           (8, 3, 12), (9, 3, 12), (10, 3, 12), (11, 4, 11), (12, 6, 9)):
        art.h(left, y, right - left + 1, "ender3")
    for y, left, right in ((5, 6, 9), (6, 5, 10), (7, 5, 10), (8, 5, 10), (9, 5, 10), (10, 6, 9)):
        art.h(left, y, right - left + 1, "cyan3")
    art.rect(6, 6, 4, 4, "cyan2").rect(7, 7, 2, 2, "cyan1").dot(7, 7, "cyan0")
    art.points(((6, 5), (5, 6), (10, 9), (9, 10)), "cyan4")
    art.h(6, 3, 4, "ender1").h(4, 4, 2, "ender1").dot(3, 5, "ender1")
    art.h(6, 12, 4, "ender4").v(12, 8, 3, "ender4")
    # 四向接点
    art.points(((7, 1), (8, 1), (7, 2), (8, 2), (7, 13), (8, 13), (7, 14), (8, 14)), "gold2")
    art.points(((1, 7), (1, 8), (2, 7), (2, 8), (13, 7), (13, 8), (14, 7), (14, 8)), "gold2")
    art.points(((7, 1), (1, 7), (13, 7), (7, 13)), "gold1")
    return art


def interface_core():
    """接口核心：金框青芯，左边箭头朝里（收）、右边箭头朝外（送）。"""
    art = PixelArt()
    art.rect(4, 3, 8, 10, "gold4").box(4, 3, 8, 10, "gold2")
    art.h(5, 2, 6, "gold1").h(5, 13, 6, "gold3")
    art.rect(6, 4, 4, 8, "cyan4").h(6, 4, 4, "cyan2")
    art.rect(7, 6, 2, 4, "cyan1").dot(7, 6, "cyan0")
    art.points(((1, 5), (2, 6), (3, 7), (2, 8), (1, 9)), "cyan1").dot(3, 7, "cyan0")
    art.points(((12, 5), (13, 6), (14, 7), (13, 8), (12, 9)), "gold1").dot(14, 7, "gold0")
    return art


def resonance_matrix():
    """谐振矩阵：深色基板上 3 × 3 的芯片阵列，蓝色走线，中间一颗网络核心。"""
    art = PixelArt()
    art.rect(1, 1, 14, 14, "blue4").box(1, 1, 14, 14, "blue3")
    art.h(2, 1, 12, "blue2").v(1, 2, 12, "blue2")
    for x in (3, 7, 11):
        art.v(x + 1, 2, 12, "blue3")
    for y in (3, 7, 11):
        art.h(2, y + 1, 12, "blue3")
    for x in (3, 7, 11):
        for y in (3, 7, 11):
            center = x == 7 and y == 7
            art.rect(x, y, 3, 3, "ender3" if center else "ink").box(x, y, 3, 3, "ender2" if center else "edge")
            art.dot(x + 1, y + 1, "cyan1" if center else ("gold1" if (x + y) % 8 else "violet1"))
    art.dot(8, 8, "cyan0")
    art.points(((2, 14), (14, 2)), "blue1")
    return art


def wave_emitter():
    """终界波发射器：紫色底座、末影钢天线、向上散开的三道波。"""
    art = PixelArt()
    art.rect(4, 11, 8, 3, "violet3").box(4, 11, 8, 3, "violet2").h(5, 11, 6, "violet1")
    art.h(3, 14, 10, "violet4")
    art.v(7, 6, 5, "ender2").v(8, 6, 5, "ender3").dot(7, 6, "ender1")
    art.rect(6, 4, 4, 2, "cyan2").h(6, 4, 4, "cyan1").dot(7, 4, "cyan0")
    # 两道同心弧
    art.points(((4, 4), (4, 3), (5, 2), (10, 2), (11, 3), (11, 4)), "violet1")
    art.points(((2, 5), (2, 4), (2, 3), (3, 2), (4, 1), (11, 1), (12, 2), (13, 3), (13, 4), (13, 5)), "violet2")
    art.points(((5, 2), (10, 2), (4, 1), (11, 1)), "violet0")
    art.points(((6, 12), (9, 12)), "cyan1")
    return art


def silicon():
    art = PixelArt()
    for y, left, right in ((3, 6, 10), (4, 4, 12), (5, 3, 13), (6, 2, 13),
                           (7, 2, 13), (8, 2, 12), (9, 3, 11), (10, 4, 10)):
        art.h(left, y, right - left + 1, "shadow")
        art.h(left + 1, y, max(0, right - left - 1), "steel")
    art.h(5, 4, 6, "white").h(3, 6, 8, "white").h(3, 7, 4, "light")
    art.h(4, 9, 6, "edge").dot(12, 5, "bluegray")
    art.points(((5, 5), (8, 5), (4, 8), (8, 8), (11, 6)), "edge")
    return art


def magnetic_strip():
    art = PixelArt()
    art.rect(2, 4, 5, 8, "shadow").rect(3, 3, 3, 10, "steel")
    art.rect(3, 5, 3, 6, "black").v(3, 5, 6, "white")
    art.h(6, 4, 6, "edge").rect(6, 5, 7, 3, "deep")
    art.h(7, 7, 5, "ink").rect(11, 7, 3, 5, "black")
    art.h(7, 11, 6, "steel").h(7, 10, 5, "deep")
    art.h(8, 5, 4, "shadow").h(8, 10, 4, "cyan4")
    return art


def circuit(family):
    art = PixelArt()
    art.rect(2, 3, 12, 10, family + "4").box(2, 3, 12, 10, family + "3")
    art.h(3, 3, 10, family + "1").v(2, 4, 7, family + "2")
    art.rect(6, 6, 4, 4, family + "2").box(6, 6, 4, 4, family + "0")
    art.h(3, 6, 3, family + "1").v(4, 7, 4, family + "2")
    art.h(9, 5, 3, family + "2").v(11, 6, 5, family + "1")
    art.h(5, 10, 4, family + "1").dot(3, 9, family + "0")
    for x in (3, 5, 7, 9, 11):
        art.dot(x, 13, "gold2")
    return art


def chip(family):
    art = PixelArt()
    for p in (5, 7, 9, 11):
        art.v(p, 1, 3, "steel").v(p, 12, 3, "edge")
        art.h(1, p, 3, "steel").h(12, p, 3, "edge")
    art.rect(3, 3, 10, 10, "ink").box(3, 3, 10, 10, "edge")
    art.h(4, 3, 8, "white").v(3, 4, 8, "steel")
    art.rect(5, 5, 6, 6, family + "3").box(5, 5, 6, 6, family + "2")
    art.rect(6, 6, 4, 4, family + "1").h(6, 6, 4, family + "0")
    art.v(6, 7, 2, family + "0").rect(8, 8, 2, 2, family + "2")
    art.dot(4, 11, "gold1")
    return art


def display_component():
    art = PixelArt()
    art.rect(1, 2, 14, 11, "edge").box(1, 2, 14, 11, "steel")
    art.h(2, 2, 12, "light").v(1, 3, 9, "white")
    art.rect(3, 4, 10, 7, "ink").h(4, 5, 7, "cyan1")
    art.h(4, 7, 5, "cyan3").h(4, 9, 7, "cyan2").dot(11, 9, "cyan0")
    art.rect(5, 13, 6, 2, "shadow").h(6, 13, 4, "gold1")
    return art


def fluid_seal():
    art = PixelArt()
    for y, a, b in ((2, 5, 10), (3, 3, 12), (4, 2, 13), (5, 2, 13),
                     (6, 1, 14), (7, 1, 14), (8, 1, 14), (9, 2, 13),
                     (10, 2, 13), (11, 3, 12), (12, 5, 10)):
        art.h(a, y, b - a + 1, "blue3")
    art.h(5, 2, 6, "blue0").h(3, 3, 9, "blue1").v(2, 5, 4, "blue2")
    art.rect(5, 5, 6, 5, "cyan4").box(4, 4, 8, 7, "steel")
    art.rect(6, 6, 4, 3, ".").h(5, 5, 5, "cyan1")
    art.h(5, 11, 6, "blue2").h(6, 12, 4, "blue4")
    art.points(((2, 6), (12, 4), (12, 10)), "white")
    return art


def wireless_core():
    art = PixelArt()
    art.rect(5, 4, 6, 9, "gold3").box(5, 4, 6, 9, "gold1")
    art.rect(6, 5, 4, 7, "cyan3").v(7, 5, 6, "cyan1").dot(7, 6, "cyan0")
    art.h(6, 13, 4, "gold2").h(6, 2, 4, "cyan2")
    art.points(((3, 3), (2, 4), (2, 5), (3, 7), (12, 3), (13, 4), (13, 5), (12, 7)), "cyan2")
    art.points(((1, 1), (0, 3), (0, 5), (1, 7), (14, 1), (15, 3), (15, 5), (14, 7)), "cyan4")
    return art


def ender_alloy_ingot():
    """终界合金锭：与末影钢锭同款斜角厚锭，深紫黑曜底色配青绿终界辉光。"""
    art = PixelArt()
    # 厚实 3D 斜角锭轮廓（对齐 ender_steel_ingot 风格）
    for y, left, right in ((3, 8, 11), (4, 6, 13), (5, 4, 14), (6, 2, 14),
                           (7, 2, 14), (8, 2, 14), (9, 2, 13), (10, 3, 12),
                           (11, 5, 10), (12, 7, 8)):
        art.h(left, y, right - left + 1, "violet4")
    # 顶面高光（亮紫 + 终界青）
    art.h(8, 4, 3, "violet1").h(6, 5, 6, "violet2").h(4, 6, 7, "violet2").h(4, 7, 5, "violet3")
    art.points(((8, 4), (9, 4), (7, 5), (6, 6), (5, 6)), "violet0")
    art.points(((10, 5), (9, 6), (8, 7), (7, 7)), "ender1")
    art.dot(9, 5, "cyan0").dot(7, 6, "ender0")
    # 左下侧面与右下阴影面
    art.points(((3, 7), (3, 8), (4, 8), (4, 9), (5, 9), (6, 10), (7, 10)), "violet3")
    art.points(((9, 9), (10, 8), (11, 8), (12, 7), (13, 6), (13, 7), (12, 8), (11, 9), (10, 10), (9, 10), (8, 11)), "ink")
    art.points(((10, 9), (12, 7)), "ender3")
    return art


def subspace_casing():
    """亚空间机壳：终界合金暗紫外甲，内部嵌青紫亚空间谐振晶窗与四角亮钉。"""
    art = PixelArt()
    art.rect(2, 4, 10, 10, "violet4").box(2, 4, 10, 10, "violet3")
    art.h(3, 3, 10, "violet2").h(4, 2, 9, "violet1")
    art.v(13, 3, 9, "ink").v(12, 4, 9, "violet4")
    art.rect(4, 6, 6, 6, "cyan4").box(3, 5, 8, 8, "ender2")
    art.h(4, 5, 6, "ender0").v(3, 6, 6, "ender1")
    art.rect(5, 7, 4, 4, "cyan3").rect(6, 8, 2, 2, "cyan1").dot(6, 8, "cyan0")
    art.points(((2, 4), (11, 4), (2, 13), (11, 13)), "cyan0")
    art.v(12, 6, 4, "violet2").dot(12, 7, "cyan1")
    return art


def stabilizer_crystal():
    """谐振稳态结晶：八面菱晶外绕斜向金青稳态环。"""
    art = PixelArt()
    for y, left, right in ((2, 7, 8), (3, 6, 9), (4, 5, 10), (5, 4, 11), (6, 4, 11),
                           (7, 4, 11), (8, 4, 11), (9, 4, 11), (10, 5, 10), (11, 6, 9), (12, 7, 8)):
        art.h(left, y, right - left + 1, "violet4")
        if right - left >= 2:
            art.h(left + 1, y, right - left - 1, "violet2")
    art.rect(6, 5, 4, 5, "cyan3").rect(7, 5, 2, 4, "cyan1").dot(7, 5, "light")
    art.v(6, 4, 3, "violet1").dot(7, 3, "violet0")
    # 斜向稳态环
    art.points(((2, 9), (3, 8), (4, 8), (5, 7), (10, 6), (11, 6), (12, 5), (13, 4)), "gold1")
    art.points(((2, 10), (3, 9), (12, 6), (13, 5)), "gold3")
    art.dot(3, 8, "gold0").dot(12, 5, "gold0")
    art.points(((3, 3), (12, 11)), "cyan1")
    return art


def processing_core():
    """算力核心：深蓝紫八角高密运算核，四角金触点，中心亮紫运算阵。"""
    art = PixelArt()
    art.rect(2, 2, 12, 12, "ink").box(2, 2, 12, 12, "violet3")
    art.h(3, 2, 10, "violet1").v(2, 3, 10, "violet2")
    # 四向总线
    art.h(3, 7, 10, "cyan3").h(3, 8, 10, "cyan3")
    art.v(7, 3, 10, "cyan3").v(8, 3, 10, "cyan3")
    # 中心运算核
    art.rect(5, 5, 6, 6, "violet4").box(5, 5, 6, 6, "violet1")
    art.rect(6, 6, 4, 4, "violet2").rect(7, 7, 2, 2, "cyan1").dot(7, 7, "light")
    # 四角金触点
    for x, y in ((2, 2), (12, 2), (2, 12), (12, 12)):
        art.rect(x, y, 2, 2, "gold2").dot(x, y, "gold0")
    art.points(((7, 1), (8, 1), (7, 14), (8, 14), (1, 7), (1, 8), (14, 7), (14, 8)), "cyan2")
    return art


def magnetic_disc():
    """软磁圆片：深灰圆磁片，中心银白轴环与扇区反光。"""
    art = PixelArt()
    for y, left, right in ((3, 6, 9), (4, 4, 11), (5, 3, 12), (6, 3, 12),
                           (7, 2, 13), (8, 2, 13), (9, 3, 12), (10, 3, 12), (11, 4, 11), (12, 6, 9)):
        art.h(left, y, right - left + 1, "black")
        art.h(left + 1, y, max(0, right - left - 1), "deep")
    art.h(6, 3, 4, "edge").h(4, 4, 3, "shadow")
    art.points(((5, 5), (6, 5), (4, 6), (5, 6), (10, 10), (11, 9)), "shadow")
    art.points(((5, 5), (4, 6)), "steel")
    art.rect(6, 6, 4, 4, "edge").rect(7, 7, 2, 2, ".").dot(6, 6, "light")
    return art


def ender_steel_platter():
    """末影钢碟片：墨绿抛光金属圆碟，带青亮弧面与金轴心。"""
    art = PixelArt()
    for y, left, right in ((2, 6, 9), (3, 4, 11), (4, 3, 12), (5, 2, 13), (6, 2, 13),
                           (7, 2, 13), (8, 2, 13), (9, 2, 13), (10, 2, 13),
                           (11, 3, 12), (12, 4, 11), (13, 6, 9)):
        art.h(left, y, right - left + 1, "ender4")
        art.h(left + 1, y, max(0, right - left - 1), "ender3")
    art.h(6, 3, 4, "ender1").h(4, 4, 4, "ender2").v(3, 5, 4, "ender2")
    art.points(((5, 4), (4, 5), (4, 6), (5, 5)), "ender0")
    art.points(((10, 10), (11, 9), (10, 11)), "ender2")
    art.rect(6, 6, 4, 4, "gold2").rect(7, 7, 2, 2, "ink").dot(6, 6, "gold0")
    return art


def precision_read_head():
    """精密磁头：金色驱动底座、银钢悬臂与青亮磁感读写头。"""
    art = PixelArt()
    # 底座轴承
    art.rect(2, 9, 5, 5, "gold3").box(2, 9, 5, 5, "gold1")
    art.rect(3, 10, 3, 3, "deep").dot(4, 11, "gold0")
    # 倾斜悬臂
    for i in range(6):
        art.rect(5 + i, 9 - i, 2, 2, "edge")
        art.dot(5 + i, 9 - i, "white")
    # 读写头微晶
    art.rect(10, 2, 4, 4, "cyan4").box(10, 2, 4, 4, "cyan2")
    art.rect(11, 3, 2, 2, "cyan1").dot(11, 3, "light")
    art.dot(13, 2, "gold1")
    return art


def resonance_flash_array():
    """谐振闪存阵：硅基板上 2x2 亮青紫闪存颗粒与底部金手指。"""
    art = PixelArt()
    art.rect(2, 2, 12, 11, "deep").box(2, 2, 12, 11, "steel")
    art.h(3, 2, 10, "white").v(2, 3, 9, "white")
    for x in (4, 9):
        for y in (4, 8):
            art.rect(x, y, 3, 3, "ink").box(x, y, 3, 3, "cyan3")
            art.dot(x + 1, y + 1, "cyan1" if (x + y) % 2 == 0 else "violet1")
    art.h(4, 7, 8, "cyan4").v(7, 4, 7, "cyan4")
    for x in (3, 5, 7, 9, 11):
        art.v(x, 13, 2, "gold1")
    return art


def holographic_prism():
    """全息棱镜片：六角半透光学棱镜，折射青蓝与亮紫光束。"""
    art = PixelArt()
    for y, left, right in ((2, 6, 9), (3, 4, 11), (4, 3, 12), (5, 2, 13), (6, 2, 13),
                           (7, 2, 13), (8, 2, 13), (9, 2, 13), (10, 2, 13),
                           (11, 3, 12), (12, 4, 11), (13, 6, 9)):
        art.h(left, y, right - left + 1, "cyan4")
        art.h(left + 1, y, max(0, right - left - 1), "cyan3")
    # 光面切割
    art.h(6, 3, 4, "cyan1").h(4, 4, 5, "cyan2").v(3, 5, 5, "cyan2")
    art.points(((5, 4), (6, 4), (4, 5), (5, 5), (6, 6), (7, 7), (8, 8)), "cyan0")
    art.points(((9, 6), (10, 7), (9, 8), (10, 9), (8, 10), (9, 10)), "violet1")
    art.points(((7, 7), (8, 7), (7, 8)), "light")
    art.points(((11, 5), (11, 10), (5, 11)), "violet2")
    return art


def quantum_lattice():
    """量子态晶格：深紫外框立体晶格，内部悬浮白青奇点核心。"""
    art = PixelArt()
    art.box(2, 2, 12, 12, "violet2").box(3, 3, 10, 10, "violet4")
    art.h(2, 2, 12, "violet1").v(2, 2, 12, "violet1")
    # 内部交叉晶格线
    for i in range(4, 12):
        art.dot(i, i, "cyan3").dot(15 - i, i, "cyan3")
    art.h(3, 7, 10, "violet3").v(7, 3, 10, "violet3")
    # 中央量子核
    art.rect(6, 6, 4, 4, "cyan2").rect(7, 7, 2, 2, "light")
    art.points(((2, 2), (13, 2), (2, 13), (13, 13)), "cyan0")
    art.points(((7, 1), (8, 1), (7, 14), (8, 14), (1, 7), (1, 8), (14, 7), (14, 8)), "violet0")
    return art


def ssd_disk(tier):
    """固态硬盘；tier=0 为外壳（中空），1 为入门青灯条，2 为阵列双青紫灯条。"""
    art = PixelArt()
    art.rect(2, 2, 12, 12, "deep").box(2, 2, 12, 12, "ender2")
    art.h(3, 2, 10, "ender0").v(2, 3, 10, "ender1")
    art.h(3, 13, 10, "ender4").v(13, 3, 10, "ender4")
    if tier == 0:
        art.rect(4, 4, 8, 7, "ink").box(4, 4, 8, 7, "shadow")
        art.h(5, 11, 6, "deep")
    else:
        art.rect(4, 4, 8, 7, "ink")
        art.h(5, 5, 6, "cyan2").h(5, 6, 4, "cyan0")
        if tier >= 2:
            art.h(5, 8, 6, "violet2").h(6, 9, 5, "violet0")
            art.dot(11, 5, "gold1").dot(11, 8, "gold1")
        else:
            art.h(5, 8, 6, "shadow").h(5, 9, 4, "edge")
    # 底部金手指
    for x in (4, 6, 8, 10):
        art.dot(x, 14, "gold1").dot(x + 1, 14, "gold3")
    art.dot(4, 12, "cyan1" if tier else "shadow")
    if tier >= 2:
        art.dot(6, 12, "violet1")
    return art


def holodisk(tier):
    """全息盘；tier=0 为盘盒（中空），1 单层青环，2 多层青紫双环。"""
    art = PixelArt()
    for y, left, right in ((2, 4, 11), (3, 3, 12), (4, 2, 13), (5, 2, 13), (6, 2, 13),
                           (7, 2, 13), (8, 2, 13), (9, 2, 13), (10, 2, 13),
                           (11, 2, 13), (12, 3, 12), (13, 4, 11)):
        art.h(left, y, right - left + 1, "violet4")
        art.h(left + 1, y, max(0, right - left - 1), "deep")
    art.h(4, 2, 8, "cyan1").v(2, 4, 8, "cyan2").h(4, 13, 8, "violet3").v(13, 4, 8, "violet3")
    if tier == 0:
        art.rect(5, 5, 6, 6, "ink").box(5, 5, 6, 6, "cyan4")
    else:
        art.rect(4, 4, 8, 8, "cyan4").box(4, 4, 8, 8, "cyan2")
        art.box(5, 5, 6, 6, "cyan1" if tier == 1 else "violet1")
        art.rect(7, 7, 2, 2, "light" if tier == 2 else "cyan0")
        if tier >= 2:
            art.points(((4, 4), (11, 4), (4, 11), (11, 11)), "cyan0")
            art.points(((7, 4), (8, 4), (7, 11), (8, 11)), "violet0")
    art.points(((3, 3), (12, 3), (3, 12), (12, 12)), "ender1")
    return art


def quantum_disk(tier):
    """量子存储盘；tier=0 为量子约束盒（中空），1 量子存储盘，2 纠缠阵列盘。"""
    art = PixelArt()
    art.rect(2, 2, 12, 12, "violet4").box(2, 2, 12, 12, "violet2")
    art.h(3, 1, 10, "violet1").h(3, 14, 10, "violet3")
    art.v(1, 3, 10, "violet2").v(14, 3, 10, "violet4")
    # 潜影壳质感四角护甲
    for x, y in ((2, 2), (12, 2), (2, 12), (12, 12)):
        art.rect(x, y, 2, 2, "ender2").dot(x, y, "ender0")
    if tier == 0:
        art.rect(5, 5, 6, 6, "ink").box(5, 5, 6, 6, "violet3")
        art.dot(7, 7, "black").dot(8, 8, "black")
    elif tier == 1:
        art.rect(4, 4, 8, 8, "ink").box(4, 4, 8, 8, "cyan3")
        art.rect(6, 6, 4, 4, "cyan2").rect(7, 7, 2, 2, "cyan0")
        art.points(((5, 7), (10, 8), (7, 5), (8, 10)), "violet1")
    else:
        art.rect(4, 4, 8, 8, "ink").box(4, 4, 8, 8, "gold2")
        art.points(((5, 5), (6, 5), (5, 6)), "violet1")
        art.points(((10, 10), (9, 10), (10, 9)), "violet1")
        art.points(((10, 5), (5, 10)), "cyan1")
        art.rect(6, 6, 4, 4, "cyan1").rect(7, 7, 2, 2, "light")
        art.points(((7, 4), (8, 11), (4, 8), (11, 7)), "gold0")
    return art


def archive_core():
    art = PixelArt()
    art.rect(3, 3, 10, 10, "violet4").box(3, 3, 10, 10, "gold2")
    art.h(4, 2, 8, "gold1").v(2, 4, 8, "gold1")
    for x, y in ((4, 4), (10, 4), (4, 10), (10, 10)):
        art.rect(x, y, 2, 2, "violet2").dot(x, y, "violet1")
    art.h(5, 7, 6, "cyan2").v(7, 5, 6, "cyan2")
    art.rect(6, 6, 4, 4, "gold1").h(5, 7, 6, "white").v(7, 5, 6, "white")
    art.rect(7, 7, 2, 2, "light").dot(8, 9, "gold0")
    art.points(((1, 7), (14, 7), (7, 1), (7, 14)), "cyan1")
    return art


def tape(archive=False, housing=False):
    """磁带；`housing` 为真时画外壳：卷轴窗是空的，没有带子。"""
    art = PixelArt()
    art.rect(1, 3, 14, 10, "deep" if archive else "wood3")
    art.box(1, 3, 14, 10, "edge" if archive else "wood2")
    art.h(2, 3, 12, "white" if archive else "wood0")
    art.h(2, 12, 12, "shadow" if archive else "wood4")
    for x in (3, 9):
        art.rect(x, 5, 4, 5, "black" if housing else ("gold3" if archive else "wood4"))
        art.box(x, 5, 4, 5, "gold1" if archive else "wood1")
        if housing:
            art.dot(x + 1, 6, "ink")
            continue
        art.rect(x + 1, 6, 2, 3, "black")
        art.dot(x + 1, 7, "cyan0" if archive else "steel")
    if not housing:
        art.h(6, 7, 4, "cyan3" if archive else "wood4")
    art.h(5, 10, 6, "gold1" if archive else "wood0")
    art.points(((3, 11), (12, 11)), "cyan2" if archive else "wood2")
    if archive:
        art.h(5, 2, 6, "gold2").dot(7, 2, "gold0")
        art.points(((3, 4), (12, 4)), "violet1")
    return art


def softdisk(housing=False):
    """软盘；`housing` 为真时画外壳：标签位是空的盘仓。"""
    art = PixelArt()
    art.rect(3, 2, 10, 12, "shadow").box(3, 2, 10, 12, "steel")
    art.h(4, 2, 8, "white").v(3, 3, 10, "white")
    art.rect(5, 3, 6, 4, "deep").rect(7, 3, 3, 3, "steel")
    if housing:
        art.rect(5, 8, 6, 4, "ink").box(5, 8, 6, 4, "edge").h(6, 9, 4, "black")
    else:
        art.rect(5, 8, 6, 4, "white").h(6, 9, 4, "violet3")
        art.points(((6, 11), (7, 11), (9, 11), (10, 11)), "violet2")
    art.dot(12, 2, ".").dot(4, 12, "ink")
    return art


def harddisk(tier):
    """硬盘；`tier` 为 0 时画外壳：盘仓是空的，只有读写臂和工程芯片的冰蓝指示灯。"""
    art = PixelArt()
    art.rect(2, 1, 12, 13, "shadow").box(2, 1, 12, 13, "steel")
    art.h(3, 1, 10, "light").v(2, 2, 11, "white")
    art.rect(4, 3, 8, 8, "black")
    if not tier:
        art.box(4, 3, 8, 8, "deep")
        art.points(((11, 10), (10, 9), (9, 8)), "gold2").dot(10, 10, "gold0")
        art.h(4, 12, 8, "deep").dot(5, 12, "cyan1")
        art.h(4, 14, 7, "gold2").points(((4, 14), (6, 14), (8, 14), (10, 14)), "gold0")
        art.points(((3, 2), (12, 2), (3, 11)), "shadow")
        return art
    for y, a, b in ((3, 6, 9), (4, 5, 10), (5, 4, 11), (6, 4, 11),
                     (7, 4, 11), (8, 5, 10), (9, 6, 9)):
        art.h(a, y, b - a + 1, "edge")
    art.h(6, 4, 4, "white").h(5, 5, 5, "steel").v(5, 6, 2, "steel")
    art.rect(7, 6, 2, 2, "cyan3" if tier == 1 else "violet3")
    art.dot(7, 6, "cyan1" if tier == 1 else "violet1")
    art.points(((11, 10), (10, 9), (9, 8), (8, 7)), "gold2")
    art.points(((10, 10), (9, 9), (8, 8)), "gold0")
    art.h(4, 12, 8, "deep")
    for i in range(tier):
        art.dot(5 + i * 2, 12, "cyan1" if tier == 1 else "violet1")
    art.h(4, 14, 7, "gold2").points(((4, 14), (6, 14), (8, 14), (10, 14)), "gold0")
    art.points(((3, 2), (12, 2), (3, 11)), "shadow")
    return art


def ore():
    art = PixelArt("end1")
    # Hand-placed end-stone pores and bevels; no random noise changes between builds.
    pores = ((0, 0, 3, 2), (5, 1, 3, 2), (12, 0, 3, 3), (2, 5, 3, 2),
             (10, 5, 4, 2), (0, 10, 3, 3), (6, 10, 3, 2), (12, 12, 4, 2),
             (3, 14, 4, 2), (8, 3, 2, 2))
    for x, y, w, h in pores:
        art.rect(x, y, w, h, "end2").h(x, y + h - 1, w, "end3")
        art.h(x + 1, y - 1, max(1, w - 1), "end0")
    veins = ((4, 3, 3, 3), (11, 8, 3, 3), (3, 11, 2, 3), (8, 7, 2, 2))
    for x, y, w, h in veins:
        art.rect(x, y, w, h, "cyan4").h(x, y, w, "cyan2")
        art.v(x, y, h - 1, "cyan3").dot(x + 1, y + 1, "cyan1")
        art.dot(x + 1, y, "cyan0")
    art.points(((7, 4), (12, 7), (5, 13), (9, 8)), "cyan2")
    return art


def machine_frame():
    art = PixelArt("white")
    art.box(0, 0, 16, 16, "light").box(1, 1, 14, 14, "shadow")
    art.rect(2, 2, 12, 12, "steel").h(2, 2, 12, "white")
    art.points(((2, 2), (13, 2), (2, 13), (13, 13)), "edge")
    art.h(4, 14, 8, "edge")
    return art


def charger():
    art = machine_frame()
    art.rect(3, 3, 10, 9, "deep").box(3, 3, 10, 9, "bluegray")
    art.h(4, 4, 8, "cyan4").h(4, 10, 8, "cyan4")
    art.rect(4, 5, 2, 5, "shadow").rect(10, 5, 2, 5, "shadow")
    art.v(5, 5, 5, "gold1").v(10, 5, 5, "gold2")
    art.h(6, 6, 4, "cyan3").h(6, 8, 4, "cyan3")
    art.rect(7, 5, 2, 5, "cyan2").dot(7, 5, "cyan0")
    art.v(7, 6, 3, "cyan1").dot(8, 10, "cyan4")
    art.h(4, 13, 3, "shadow").h(9, 13, 3, "cyan2").dot(9, 13, "cyan0")
    return art


def inscriber():
    art = machine_frame()
    art.rect(3, 3, 10, 9, "ink")
    art.rect(4, 3, 8, 2, "shadow").h(4, 3, 8, "white")
    art.rect(6, 5, 4, 2, "edge").h(5, 7, 6, "steel")
    art.h(5, 8, 6, "white").h(5, 10, 6, "violet2")
    art.h(6, 9, 4, "gold1").h(7, 9, 2, "gold0")
    art.h(4, 11, 8, "shadow").v(3, 5, 6, "steel").v(12, 5, 6, "edge")
    art.h(4, 13, 3, "shadow").points(((9, 13), (10, 13), (11, 13)), "violet1")
    return art


def infuser():
    """末影灌注器：中间一格注入室，末影珍珠悬在墨绿光里，上下两道末影粉注入口。"""
    art = machine_frame()
    art.rect(3, 3, 10, 9, "ink").box(3, 3, 10, 9, "ender3")
    art.h(4, 4, 8, "ender4").h(4, 10, 8, "ender4")
    art.rect(5, 5, 6, 5, "ender3").box(5, 5, 6, 5, "ender2")
    art.rect(7, 6, 2, 3, "ender1").dot(7, 6, "ender0").dot(8, 8, "ender2")
    art.points(((6, 6), (9, 8), (6, 8), (9, 6)), "violet2")
    art.h(6, 3, 4, "violet1").h(6, 11, 4, "violet1")
    art.h(4, 13, 3, "shadow").points(((9, 13), (10, 13), (11, 13)), "ender1")
    return art


def quantum_glass_substrate():
    """量子玻璃基材：黑曜紫框包覆青紫双色高强光学玻璃板。"""
    art = PixelArt()
    art.rect(3, 2, 10, 12, "violet4").box(2, 1, 12, 14, "violet3")
    art.h(3, 1, 10, "violet1").v(2, 2, 11, "violet2")
    art.h(3, 14, 10, "ink").v(13, 2, 12, "ink")
    art.rect(4, 3, 8, 9, "cyan4").rect(5, 4, 6, 7, "cyan3")
    art.points(((5, 4), (6, 4), (5, 5), (7, 6), (8, 7), (9, 8), (10, 9)), "cyan0")
    art.points(((9, 4), (10, 5), (5, 9), (6, 10)), "violet1")
    art.points(((2, 1), (13, 1), (2, 14), (13, 14)), "ender1")
    return art


def dense_mass_cube():
    """致密质量块：高压锻压的深黑曜石块，四向金紫受压纹。"""
    art = PixelArt()
    art.rect(2, 2, 12, 12, "ink").box(2, 2, 12, 12, "shadow")
    art.h(3, 2, 10, "steel").v(2, 3, 10, "edge")
    art.h(3, 13, 10, "black").v(13, 3, 10, "black")
    art.rect(4, 4, 8, 8, "deep").box(4, 4, 8, 8, "violet4")
    # 十字压痕与内聚光点
    art.h(4, 7, 8, "black").h(4, 8, 8, "violet3")
    art.v(7, 4, 8, "black").v(8, 4, 8, "violet3")
    art.rect(7, 7, 2, 2, "violet1").dot(7, 7, "cyan0")
    art.points(((3, 3), (12, 3), (3, 12), (12, 12)), "gold2")
    return art


def hyper_mass_core():
    """超密质量核：二次压缩重力球，深紫黑核外绕青绿与金约束双环。"""
    art = PixelArt()
    for y, left, right in ((2, 6, 9), (3, 4, 11), (4, 3, 12), (5, 2, 13), (6, 2, 13),
                           (7, 2, 13), (8, 2, 13), (9, 2, 13), (10, 2, 13),
                           (11, 3, 12), (12, 4, 11), (13, 6, 9)):
        art.h(left, y, right - left + 1, "violet4")
        art.h(left + 1, y, max(0, right - left - 1), "ink")
    art.rect(5, 5, 6, 6, "violet3").rect(6, 6, 4, 4, "black")
    # 十字双约束环
    art.h(2, 7, 12, "ender2").h(3, 8, 10, "ender3")
    art.v(7, 2, 12, "violet2").v(8, 3, 10, "violet3")
    art.rect(6, 6, 4, 4, "ink").box(6, 6, 4, 4, "cyan2")
    art.rect(7, 7, 2, 2, "violet0").dot(7, 7, "light")
    art.points(((2, 7), (13, 7), (7, 2), (7, 13)), "gold1")
    return art


def nanite_capsule():
    """纳米蜂群胶囊：金属两端密封透明玻璃管，内含闪烁青紫纳米蜂群。"""
    art = PixelArt()
    # 上下末影钢金属盖
    art.rect(5, 1, 6, 3, "ender3").box(5, 1, 6, 3, "ender1").h(6, 1, 4, "ender0")
    art.rect(5, 12, 6, 3, "ender3").box(5, 12, 6, 3, "ender2").h(6, 14, 4, "ender4")
    # 中央玻璃管
    art.rect(4, 4, 8, 8, "cyan4").box(4, 4, 8, 8, "steel")
    art.v(4, 4, 8, "white").v(11, 4, 8, "bluegray")
    art.rect(5, 4, 6, 8, "ink")
    # 内部悬浮纳米蜂群点阵
    art.points(((6, 5), (9, 6), (7, 7), (8, 8), (6, 9), (9, 10)), "cyan1")
    art.points(((8, 5), (6, 7), (9, 8), (7, 10)), "violet1")
    art.dot(7, 7, "light").dot(9, 6, "cyan0")
    art.points(((5, 2), (10, 2), (5, 13), (10, 13)), "gold1")
    return art


def singularity_embryo():
    """奇点胚胎：漆黑视界微核，外绕耀眼金紫青吸积环与四向奇点星芒。"""
    art = PixelArt()
    # 吸积外晕
    for y, left, right in ((3, 5, 10), (4, 3, 12), (5, 2, 13), (6, 2, 13),
                           (7, 1, 14), (8, 1, 14), (9, 2, 13), (10, 2, 13),
                           (11, 3, 12), (12, 5, 10)):
        art.h(left, y, right - left + 1, "violet4")
    # 斜向炽热吸积盘
    art.points(((1, 10), (2, 9), (3, 9), (4, 8), (11, 7), (12, 6), (13, 6), (14, 5)), "gold1")
    art.points(((2, 10), (3, 10), (12, 7), (13, 5)), "hot2")
    art.points(((1, 10), (14, 5), (4, 8), (11, 7)), "gold0")
    # 视界青紫光环
    art.box(4, 4, 8, 8, "violet2").box(5, 5, 6, 6, "cyan1")
    art.points(((5, 5), (10, 5), (5, 10), (10, 10)), "violet0")
    # 漆黑奇点中心
    art.rect(6, 6, 4, 4, "ink").rect(7, 7, 2, 2, "#090a10")
    # 四向星芒
    art.points(((7, 1), (8, 1), (7, 2), (7, 14), (8, 14), (8, 13)), "cyan0")
    art.points(((1, 7), (1, 8), (14, 7), (14, 8)), "violet1")
    art.dot(7, 1, "light").dot(8, 14, "light")
    return art


def resonance_hot_press():
    """谐振压缩烧结机：重型上下液压冲头 + 中央炽紫高温烧结压腔 + 底部双色指示灯。"""
    art = machine_frame()
    art.rect(3, 3, 10, 9, "ink").box(3, 3, 10, 9, "violet3")
    # 上下液压压板
    art.rect(4, 3, 8, 2, "edge").h(4, 3, 8, "white").h(5, 5, 6, "gold2")
    art.rect(4, 10, 8, 2, "shadow").h(4, 11, 8, "deep").h(5, 9, 6, "gold3")
    # 中央高温紫橙烧结压腔
    art.rect(5, 6, 6, 3, "violet4").h(5, 6, 6, "violet2").h(5, 8, 6, "hot3")
    art.rect(6, 7, 4, 1, "hot1").rect(7, 7, 2, 1, "hot0")
    art.dot(6, 6, "cyan1").dot(9, 6, "cyan1")
    # 左右导柱
    art.v(3, 4, 7, "steel").v(12, 4, 7, "edge")
    # 底部状态指示灯条
    art.h(4, 13, 3, "shadow").points(((9, 13), (10, 13), (11, 13)), "hot1").dot(11, 13, "violet1")
    return art


def resonance_medium_fabricator():
    """硬盘装配机：无尘装配视窗、左右精密夹爪、顶部激光对准头与中央发光硬盘托盘。"""
    art = machine_frame()
    art.rect(3, 3, 10, 9, "ink").box(3, 3, 10, 9, "blue3")
    # 顶部激光封装滑轨与光束
    art.h(4, 3, 8, "steel").rect(7, 4, 2, 1, "violet2")
    art.v(7, 5, 2, "cyan0").v(8, 5, 2, "violet1")
    # 左右精密装配夹爪
    art.rect(4, 6, 2, 3, "edge").dot(5, 7, "gold1").dot(4, 6, "white")
    art.rect(10, 6, 2, 3, "edge").dot(10, 7, "gold1").dot(11, 6, "white")
    # 中央硬盘托盘与芯片微光
    art.rect(6, 7, 4, 3, "ender3").box(6, 7, 4, 3, "ender1")
    art.h(7, 8, 2, "cyan1").dot(7, 8, "light")
    art.h(5, 10, 6, "shadow").h(6, 10, 4, "gold2")
    # 底部状态指示灯条
    art.h(4, 13, 3, "shadow").points(((9, 13), (10, 13), (11, 13)), "cyan1").dot(11, 13, "violet1")
    return art


def generator():
    art = machine_frame()
    art.rect(3, 3, 10, 9, "ink").box(3, 3, 10, 9, "shadow")
    art.rect(4, 5, 8, 6, "hot4").h(4, 10, 8, "hot3")
    art.points(((5, 9), (5, 8), (6, 7), (7, 8), (7, 6), (8, 5),
                (8, 8), (9, 7), (10, 8), (10, 9)), "hot2")
    art.rect(6, 8, 4, 2, "hot1").dot(8, 7, "hot1").h(7, 9, 2, "hot0")
    art.h(4, 11, 8, "deep").points(((5, 10), (7, 10), (9, 10), (11, 10)), "shadow")
    art.h(4, 4, 8, "steel").h(4, 13, 4, "shadow")
    art.h(10, 13, 2, "gold1").dot(10, 13, "gold0")
    return art


ITEM_DESIGNS = {
    "resonance_crystal": lambda: crystal(False),
    "charged_resonance_crystal": lambda: crystal(True),
    "ender_dust": lambda: dust(False),
    "quartz_dust": lambda: dust(True),
    "resonance_glass": glass_panel,
    "quartz_casing": lambda: casing(False),
    "reinforced_casing": lambda: casing(True),
    "ender_steel_ingot": ender_steel_ingot,
    "ender_alloy_ingot": ender_alloy_ingot,
    "subspace_casing": subspace_casing,
    "resonance_stabilizer_crystal": stabilizer_crystal,
    "quantum_glass_substrate": quantum_glass_substrate,
    "dense_mass_cube": dense_mass_cube,
    "hyper_mass_core": hyper_mass_core,
    "nanite_capsule": nanite_capsule,
    "singularity_embryo": singularity_embryo,
    "processing_core": processing_core,
    "silicon": silicon,
    "silicon_plate": silicon,
    "magnetic_strip": magnetic_strip,
    "magnetic_disc": magnetic_disc,
    "ender_steel_platter": ender_steel_platter,
    "precision_read_head": precision_read_head,
    "resonance_flash_array": resonance_flash_array,
    "holographic_prism": holographic_prism,
    "quantum_lattice": quantum_lattice,
    "logic_circuit": lambda: circuit("gold"),
    "calculation_circuit": lambda: circuit("violet"),
    "engineering_circuit": lambda: circuit("cyan"),
    "logic_chip": lambda: chip("gold"),
    "calculation_chip": lambda: chip("violet"),
    "engineering_chip": lambda: chip("cyan"),
    "network_core": network_core,
    "interface_core": interface_core,
    "resonance_matrix": resonance_matrix,
    "ender_wave_emitter": wave_emitter,
    "display_component": display_component,
    "fluid_seal": fluid_seal,
    "wireless_resonance_core": wireless_core,
    "tape_housing": lambda: tape(False, housing=True),
    "softdisk_housing": lambda: softdisk(housing=True),
    "hdd_housing": lambda: harddisk(0),
    "archive_tape_housing": lambda: tape(True, housing=True),
    "ssd_housing": lambda: ssd_disk(0),
    "holodisk_housing": lambda: holodisk(0),
    "quantum_disk_housing": lambda: quantum_disk(0),
    "archive_core": archive_core,
    "doubleside_tape": lambda: tape(False),
    "archive_tape": lambda: tape(True),
    "softdisk_high": softdisk,
    "hdd_mk1": lambda: harddisk(1),
    "hdd_mk2": lambda: harddisk(2),
    "hdd_mk3": lambda: harddisk(3),
    "ssd_mk1": lambda: ssd_disk(1),
    "ssd_mk2": lambda: ssd_disk(2),
    "ssd_mk3": lambda: ssd_disk(2),
    "holodisk_mk1": lambda: holodisk(1),
    "holodisk_mk2": lambda: holodisk(2),
    "holodisk_mk3": lambda: holodisk(2),
    "quantum_disk_mk1": lambda: quantum_disk(1),
    "quantum_disk_mk2": lambda: quantum_disk(1),
    "quantum_disk_mk3": lambda: quantum_disk(2),
}
BLOCK_DESIGNS = {
    "ender_infuser_front": infuser,
    "resonance_charger_front": charger,
    "resonance_inscriber_front": inscriber,
    "resonance_medium_fabricator_front": resonance_medium_fabricator,
    "resonance_hot_press_front": resonance_hot_press,
    "resonance_generator_front": generator,
}


def textures():
    for folder, designs in (("items", ITEM_DESIGNS), ("devices", BLOCK_DESIGNS),
                            ("block_resources", {"end_resonance_ore_all": ore})):
        for name, design in sorted(designs.items()):
            yield folder, name, design


def preview(path):
    from PIL import Image, ImageDraw, ImageFont
    entries = list(textures())
    columns, width, height = 7, 176, 170
    board = Image.new("RGB", (columns * width, ((len(entries) + columns - 1) // columns) * height), "#242731")
    font_path = "C:/Windows/Fonts/consola.ttf"
    font = ImageFont.truetype(font_path, 12) if os.path.isfile(font_path) else ImageFont.load_default()
    draw = ImageDraw.Draw(board)
    for index, (folder, name, _design) in enumerate(entries):
        x, y = index % columns * width, index // columns * height
        source = os.path.join(TEXTURE_ROOT, folder, name + ".png")
        img = Image.open(source).convert("RGBA").resize((128, 128), Image.Resampling.NEAREST)
        board.paste(img, (x + 24, y + 8), img)
        label = name
        if len(label) > 23:
            split = label.rfind("_", 0, 23)
            label = label[:split] + "\n" + label[split + 1:]
        draw.text((x + 7, y + 142), label, font=font, fill="#e3e8ef")
    directory = os.path.dirname(os.path.abspath(path))
    if not os.path.isdir(directory):
        os.makedirs(directory)
    board.save(path)


def main(argv=None):
    parser = argparse.ArgumentParser(description="生成 EnderNet 生存材料像素图标")
    parser.add_argument("--check", action="store_true", help="检查文件齐全、16x16、物品留透明边")
    parser.add_argument("--force", action="store_true", help="重绘本脚本清单内的新增图标；会覆盖后续手绘调整")
    parser.add_argument("--preview", help="可选：用实际PNG制作预览拼图（需要Pillow）")
    args = parser.parse_args(argv)
    use_utf8_stdout()
    missing, invalid, written = [], [], []
    for folder, name, design in textures():
        path = os.path.join(TEXTURE_ROOT, folder, name + ".png")
        exists = os.path.isfile(path)
        if not exists:
            missing.append(path)
        if args.check:
            if exists:
                rows = read_png(path)
                if len(rows) != 16 or any(len(row) != 16 for row in rows):
                    invalid.append(path + ": not 16x16")
                elif folder == "items" and not any(px[3] > 0 for row in rows for px in row):
                    invalid.append(path + ": item texture is completely transparent")
                elif folder == "items" and not any(px[3] == 0 for row in rows for px in row):
                    invalid.append(path + ": item background is opaque")
                elif folder == "devices" and any(px[3] != 255 for row in rows for px in row):
                    invalid.append(path + ": block texture contains transparent pixels")
            continue
        if exists and not args.force:
            continue
        directory = os.path.dirname(path)
        if not os.path.isdir(directory):
            os.makedirs(directory)
        with open(path, "wb") as stream:
            stream.write(png_bytes(design().rows))
        written.append(path)
    if args.check:
        if missing or invalid:
            for issue in missing + invalid:
                print(issue)
            return 1
        print("%d 张材料/介质/矿石/机器贴图齐全，尺寸与透明度检查通过" % len(list(textures())))
    else:
        print("写入 %d 张新增贴图，已有贴图默认保留" % len(written))
    if args.preview:
        preview(args.preview)
        print("预览：" + os.path.abspath(args.preview))
    return 0


if __name__ == "__main__":
    sys.exit(main())
