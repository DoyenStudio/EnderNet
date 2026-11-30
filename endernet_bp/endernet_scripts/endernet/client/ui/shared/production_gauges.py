# coding=utf-8
"""生产机器界面的仪表：进度、停机提示圈与发电机的缓存条，都按服务端快照写。

控件名与 `scripts/gen_production_ui.py` 生成的界面一致（`main/power_bar`、`main/progress` 或
`main/flame`、`main/progress_hover`、`main/ring_<部件>`）。

Adapted from SkyBlueTech client/ui/machinery/utils.py and define.py.
Copyright (C) 2025 SuperScript@Doyen-Studio, MIT; see
third_party/skybluetech-ui-LICENSE.txt for the complete notice.
"""

from ....common.materials import GENERATOR_RATE, MODE_LABELS

ENERGY_PURPLE = (0.52, 0.68, 1.0)
ENERGY_TEXTURES = tuple("textures/endernet/ui/production/skybluetech/" + path for path in (
    "energy/orig_fill_rose", "energy/orig_fill_amber", "energy/orig_fill_red"))
#: 终界网络的能量单位
ENERGY_UNIT = "EN"

#: 提示圈的颜色（SkyblueTech UI 规范 v2：运行 / 待机 / 停机 / 未知）
GREEN = (0.333, 0.761, 0.290)
AMBER = (0.949, 0.698, 0.200)
RED = (0.878, 0.282, 0.243)
GREY = (0.545, 0.545, 0.545)

#: 服务端状态 -> (提示圈颜色, 提示圈套在哪个部件, 进度悬停里的说明)。只显示中文说明，
#: 服务端只发状态码，说明在这里查；异常原文只进服务端诊断
STATUS_LOOKS = {
    "working": (GREEN, None, "§a加工中"),
    "complete": (GREEN, None, "§a加工中"),
    "generating": (GREEN, None, "§a发电中\n§7输出 %d %s/t" % (GENERATOR_RATE, ENERGY_UNIT)),
    "waiting_input": (AMBER, "input", "§e等待原料"),
    "waiting_fuel": (AMBER, "input", "§e缺少燃料\n§7需煤炭或木炭"),
    "output_full": (AMBER, "output", "§e输出槽已满"),
    "buffer_full": (AMBER, "energy", "§e能量已满"),
    "no_power": (RED, "energy", "§c电力不足"),
    "recovery_abandoned": (AMBER, None, "§e加工中断"),
    "mode_locked": (AMBER, None, "§e加工中无法切换"),
    "write_failed": (RED, None, "§c容器写入失败"),
    "error": (RED, None, "§c机器异常"),
}
#: 还没收到快照、或服务端发来没列的状态
IDLE_LOOK = (GREY, None, "§7同步中")
#: 提示圈能套的部件。发电机没有成品格、灌注器没有能量条，各台界面有哪几个由面板给（`rings`）
RINGS = ("energy", "input", "output")


def fraction(value, capacity):
    # type: (float, float) -> float
    return max(0.0, min(1.0, float(value) / capacity)) if capacity > 0 else 0.0


def energy_display(amount, capacity, height, generator=False):
    # type: (int, int, float, bool) -> tuple[float, int]
    ratio = fraction(amount, capacity)
    height = int(round(height))
    segments = (height - 1) // 3 if 10 <= height <= 400 and (height - 1) % 3 == 0 else 0
    shown = ratio
    if segments:
        count = int(ratio * segments + 0.5)
        if ratio > 0 and count == 0:
            count = 1
        shown = 3.0 * count / (3 * segments + 1)
    level = 0 if generator else (2 if ratio < 0.05 else (1 if ratio < 0.15 else 0))
    return shown, level


def format_energy(amount, unit=ENERGY_UNIT):
    # type: (int, str) -> str
    if 0 <= amount < 1000:
        return "%d %s" % (amount, unit)
    number = float(amount)
    suffixes = ("", "k", "M", "G", "T", "P", "E", "Z", "Y")
    index = 0
    while number >= 1000 and index < len(suffixes) - 1:
        number /= 1000
        index += 1
    return "%.2f %s%s" % (number, suffixes[index], unit)


def set_hover_text(control, text):
    # type: (object, str) -> None
    cache = control._vars
    if cache.get("hover_text") == text:
        return
    cache["hover_text"] = text
    if "hover_targets" not in cache:
        cache["hover_targets"] = [control["info/hover/hover_text"], control["info/pressed/hover_text"]]
    for target in cache["hover_targets"]:
        target.SetPropertyBag({"#hover_text": text})


def progress_text(data, generator):
    # type: (dict, bool) -> str
    """进度部件的悬停说明：发电机是剩余燃烧，加工机是模式、进度与剩余时间。"""
    if generator:
        burn = int(data.get("burn", 0))
        return "§6剩余 %d 秒" % ((burn + 19) // 20) if burn > 0 else "§7未燃烧"
    duration = max(1, int(data.get("duration", 0) or 1))
    progress = max(0, min(duration, int(data.get("progress", 0))))
    text = "§f%s §7· %d%%" % (MODE_LABELS.get(data.get("mode"), ""), progress * 100 // duration)
    if progress:
        text += "\n§7剩余 %.1f 秒" % ((duration - progress) / 20.0)
    return text


class ProductionGauges(object):
    """按机器快照写进度、停机提示圈与发电机的缓存条。

    充能器、压印机的能量条画的是网络供能（`client/ui/devices/info_gauges.py`），这里不碰；
    状态说明写在进度的悬停里，网络在线 / 离线看标题后的状态栏。
    """

    def __init__(self, screen, path, generator=False, progress_direction="fromTopToBottom", rings=None):
        # type: (object, object, bool, str, tuple) -> None
        self.generator = generator
        self.progress_direction = progress_direction
        main = str(path) + "/main/"
        self.power = screen.GetElement(main + "power_bar") if generator else None
        self.bar = self.power["bar"] if generator else None
        self.fill = self.power["bar/mask"].asImage() if generator else None
        self.indicator = screen.GetElement(main + ("flame" if generator else "progress"))
        self.indicator_fill = self.indicator["mask"].asImage()
        self.progress_hover = screen.GetElement(main + "progress_hover")
        if rings is None:
            rings = tuple(name for name in RINGS if not (generator and name == "output"))
        self.rings = dict((name, screen.GetElement(main + "ring_" + name)) for name in rings)
        self.previous_energy = None
        self.previous_progress = None
        self.previous_status = None

    def update(self, data):
        # type: (dict) -> None
        if self.generator:
            self._update_buffer(data)
        progress = fraction(data.get("burn", 0), data.get("burn_duration", 0)) if self.generator else fraction(
            data.get("progress", 0), data.get("duration", 0))
        if progress != self.previous_progress:
            self.indicator_fill.SetSpriteClipRatio(self.progress_direction, 1.0 - progress)
            self.previous_progress = progress
        status = data.get("status") if data else None
        text = STATUS_LOOKS.get(status, IDLE_LOOK)[2]
        set_hover_text(self.progress_hover, progress_text(data, self.generator) + "\n" + text if data else text)
        self.update_status(status)

    def _update_buffer(self, data):
        # type: (dict) -> None
        from .....tooldelta.define import UICtrlPosData

        amount, capacity = data.get("energy", 0), data.get("capacity", 0)
        shown, level = energy_display(amount, capacity, self.bar.GetSize()[1], True)
        if self.previous_energy != (shown, level):
            # 平铺图不认 clip_ratio：改底部锚定的填充高度，保持蔚蓝那套 2 像素一格、1 像素间隔。
            self.fill.SetFullSize("y", UICtrlPosData("parent", relative_value=shown))
            self.fill.SetSprite(ENERGY_TEXTURES[level])
            self.fill.SetSpriteColor(ENERGY_PURPLE)
            self.previous_energy = (shown, level)
        hover = "§b储能： §f%s\n§7容量： §f%s" % (format_energy(amount), format_energy(capacity))
        set_hover_text(self.power, hover if data else "等待能源数据")

    def update_status(self, status):
        # type: (object) -> None
        """提示圈只在停机原因对应的部件上亮。"""
        if status == self.previous_status:
            return
        self.previous_status = status
        color, target, _text = STATUS_LOOKS.get(status, IDLE_LOOK)
        for name, ring in self.rings.items():
            ring.SetVisible(name == target)
            if name == target:
                ring.asImage().SetSpriteColor(color)
