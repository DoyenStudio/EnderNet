# coding=utf-8
"""生产机器界面的仪表：能量条、进度、标题后的状态灯与停机提示圈，都按服务端快照写。

控件名与 `scripts/gen_production_ui.py` 生成的界面一致（`main/power_bar`、`main/progress` 或
`main/flame`、`main/progress_hover`、`main/status_led`、`main/ring_<部件>`）。

Adapted from SkyBlueTech client/ui/machinery/utils.py and define.py.
Copyright (C) 2025 SuperScript@Doyen-Studio, MIT; see
third_party/skybluetech-ui-LICENSE.txt for the complete notice.
"""

from ....common.materials import GENERATOR_RATE, MODE_LABELS

ENERGY_PURPLE = (0.52, 0.68, 1.0)
ENERGY_TEXTURES = tuple("textures/endernet/ui/production/skybluetech/" + path for path in (
    "energy/orig_fill_rose", "energy/orig_fill_amber", "energy/orig_fill_red"))
ENERGY_TIPS = ("", "\n§e电量偏低", "\n§c电量告急")
#: 终界网络的能量单位
ENERGY_UNIT = "EN"

#: 状态灯与提示圈的颜色（SkyblueTech UI 规范 v2：运行 / 待机 / 停机 / 未知）
GREEN = (0.333, 0.761, 0.290)
AMBER = (0.949, 0.698, 0.200)
RED = (0.878, 0.282, 0.243)
GREY = (0.545, 0.545, 0.545)

#: 服务端状态 -> (状态灯颜色, 提示圈套在哪个部件, 状态灯的悬停说明)。只显示中文说明，
#: 不把服务端的 message 或异常原文给玩家看
STATUS_LOOKS = {
    "working": (GREEN, None, "§a加工中"),
    "complete": (GREEN, None, "§a加工中"),
    "generating": (GREEN, None, "§a发电中\n§7向网络供能 %d %s/t" % (GENERATOR_RATE, ENERGY_UNIT)),
    "waiting_input": (AMBER, "input", "§e等待原料"),
    "waiting_fuel": (AMBER, "input", "§e等待燃料\n§7放入煤炭或木炭"),
    "output_full": (AMBER, "output", "§e成品槽已满\n§7取走成品后继续"),
    "buffer_full": (AMBER, "energy", "§e能量缓存已满\n§7网络用掉一些后继续燃烧"),
    "no_power": (RED, "energy", "§c电力不足"),
    "recovery_error": (RED, None, "§c存档恢复失败"),
    "write_failed": (RED, None, "§c容器写入失败"),
    "error": (RED, None, "§c机器异常"),
}
#: 还没收到快照、或服务端发来没列的状态
IDLE_LOOK = (GREY, None, "§7等待机器")
#: 提示圈能套的部件（发电机没有成品格）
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
        return "§6剩余燃烧 %d 秒" % ((burn + 19) // 20) if burn > 0 else "§7没有在燃烧"
    duration = max(1, int(data.get("duration", 0) or 1))
    progress = max(0, min(duration, int(data.get("progress", 0))))
    text = "§f%s §7· %d%%" % (MODE_LABELS.get(data.get("mode"), ""), progress * 100 // duration)
    if progress:
        text += "\n§7还要 %.1f 秒" % ((duration - progress) / 20.0)
    return text


class ProductionGauges(object):
    def __init__(self, screen, path, generator=False, progress_direction="fromTopToBottom"):
        # type: (object, object, bool, str) -> None
        self.generator = generator
        self.progress_direction = progress_direction
        main = str(path) + "/main/"
        self.power = screen.GetElement(main + "power_bar")
        self.bar = self.power["bar"]
        self.fill = self.power["bar/mask"].asImage()
        self.indicator = screen.GetElement(main + ("flame" if generator else "progress"))
        self.indicator_fill = self.indicator["mask"].asImage()
        self.progress_hover = screen.GetElement(main + "progress_hover")
        self.led = screen.GetElement(main + "status_led")
        self.led_fill = self.led["fill"].asImage()
        self.rings = dict((name, screen.GetElement(main + "ring_" + name))
                          for name in RINGS if not (generator and name == "output"))
        self.previous_energy = None
        self.previous_progress = None
        self.previous_status = None

    def update(self, data):
        # type: (dict) -> None
        from .....tooldelta.define import UICtrlPosData

        amount, capacity = data.get("energy", 0), data.get("capacity", 0)
        shown, level = energy_display(amount, capacity, self.bar.GetSize()[1], self.generator)
        if self.previous_energy != (shown, level):
            # A tiled image ignores clip_ratio: resize the bottom-anchored fill,
            # keeping the same complete 2px segments and 1px gaps as SkyBlueTech.
            self.fill.SetFullSize("y", UICtrlPosData("parent", relative_value=shown))
            self.fill.SetSprite(ENERGY_TEXTURES[level])
            self.fill.SetSpriteColor(ENERGY_PURPLE if level == 0 else (1.0, 1.0, 1.0))
            self.previous_energy = (shown, level)
        hover = "§b储能： §f%s\n§7容量： §f%s%s" % (
            format_energy(amount), format_energy(capacity), ENERGY_TIPS[level])
        set_hover_text(self.power, hover if data else "等待能源数据")

        progress = fraction(data.get("burn", 0), data.get("burn_duration", 0)) if self.generator else fraction(
            data.get("progress", 0), data.get("duration", 0))
        if progress != self.previous_progress:
            self.indicator_fill.SetSpriteClipRatio(self.progress_direction, 1.0 - progress)
            self.previous_progress = progress
        set_hover_text(self.progress_hover, progress_text(data, self.generator))
        self.update_status(data.get("status") if data else None)

    def update_status(self, status):
        # type: (object) -> None
        """状态灯换色、说明；提示圈只在停机原因对应的部件上亮。"""
        if status == self.previous_status:
            return
        self.previous_status = status
        color, target, text = STATUS_LOOKS.get(status, IDLE_LOOK)
        self.led_fill.SetSpriteColor(color)
        set_hover_text(self.led, text)
        for name, ring in self.rings.items():
            ring.SetVisible(name == target)
            if name == target:
                ring.asImage().SetSpriteColor(color)
