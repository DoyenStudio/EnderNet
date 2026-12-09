# coding=utf-8
"""网络设备界面的仪表（2026-11-18）：能量条、进度箭头、数据行，按服务端 `device_info` 写。

能量条画「供能满足度」= 本刻实供 ÷ 网络需求：接入口与发电机缺多少补多少，正常时满格，
供不上时按比例变红，能源待确认时空条。悬停写网络需求与实供、本机耗能、网络储能与按当前
需求还能撑多久。控件名与各设备界面 JSON 一致：`main/power_bar`、`main/progress`、
`main/progress_hover`、`main/summary`、`main/rows/row_<n>/label|value`、`main/rows/detail`（行区下方按宽度
换行的一段说明，长句子放这里，不塞进行的数值：数值右对齐，太长会盖住名目和能量条）。
"""

from ..shared.production_gauges import (
    ENERGY_PURPLE,
    ENERGY_TEXTURES,
    ENERGY_UNIT,
    energy_display,
    format_energy,
    fraction,
    set_hover_text,
)

#: 能量条三档：0 正常、2 供不上（红），None 待确认（空条）
LEVEL_OK = 0
LEVEL_SHORT = 2


def supply_level(energy):
    # type: (object) -> tuple
    """`(满足度 0～1, 档位)`。不在网络里或待确认时档位为 None。"""
    if not energy or energy.get("power_ok") is None:
        return 0.0, None
    demand = energy.get("demand") or 0
    if not energy["power_ok"]:
        return (fraction(energy.get("supplied") or 0, demand) if demand else 0.0), LEVEL_SHORT
    if not demand or demand <= (energy.get("supplied") or 0):
        return 1.0, LEVEL_OK
    return fraction(energy.get("supplied") or 0, demand), LEVEL_SHORT


def duration_text(stored, demand):
    # type: (int, int) -> str
    """储能按当前需求还能撑多久（每秒 20 tick）。"""
    seconds = stored // (demand * 20)
    for size, unit in ((86400, "天"), (3600, "小时"), (60, "分钟")):
        if seconds >= size:
            return "约 %d %s" % (seconds // size, unit)
    return "约 %d 秒" % seconds


def rate_text(value):
    # type: (object) -> str
    return "%d %s/t" % (value, ENERGY_UNIT) if value is not None else "待定"


def energy_tip(energy):
    # type: (object) -> str
    if not energy:
        return "§7未入网"
    ratio, level = supply_level(energy)
    if level is None:
        head = "§7同步中"
    elif level == LEVEL_OK:
        head = "§b供能满足： §f100%"
    else:
        head = "§c供能不足： §f%d%%" % int(ratio * 100)
    lines = [
        head,
        "§7网络需求 §f%s§7 · 实供 §f%s" % (rate_text(energy.get("demand")), rate_text(energy.get("supplied"))),
        "§7本机耗能： §f%s" % rate_text(energy.get("own")),
    ]
    stored, demand = energy.get("stored"), energy.get("demand")
    if stored is not None:
        line = "§7网络储能： §f%s" % format_energy(stored)
        if demand:
            line += "§7，%s" % duration_text(stored, demand)
        lines.append(line)
    return "\n".join(lines)


def rows_tip(rows):
    # type: (list) -> str
    return "\n".join("§7%s： §f%s" % (label, value) for label, value in rows) or "§7加载中"


class DeviceInfoGauges(object):
    """按界面上有的部件取控件；没有的部件（接口类没有能量条）跳过。"""

    def __init__(self, screen, path, power=True, progress=False, summary=False, rows=0):
        # type: (object, str, bool, bool, bool, int) -> None
        main = str(path) + "/main/"
        self.power = screen.GetElement(main + "power_bar") if power else None
        self.bar = self.power["bar"] if power else None
        self.fill = self.power["bar/mask"].asImage() if power else None
        self.progress = screen.GetElement(main + "progress")["mask"].asImage() if progress else None
        self.progress_hover = screen.GetElement(main + "progress_hover") if progress else None
        self.summary = screen.GetElement(main + "summary").asLabel() if summary else None
        self.summary_hover = screen.GetElement(main + "summary_hover") if summary else None
        self.rows = [(screen.GetElement(main + "rows/row_%d" % index),
                      screen.GetElement(main + "rows/row_%d/label" % index).asLabel(),
                      screen.GetElement(main + "rows/row_%d/value" % index).asLabel())
                     for index in range(rows)]
        self.detail = screen.GetElement(main + "rows/detail").asLabel() if rows else None
        self.previous = None

    def update(self, message):
        # type: (object) -> bool
        if (self.power is None and self.progress is None and self.summary is None
                and not self.rows and self.detail is None):
            return False
        energy = message.energy if message is not None else None
        rows = [tuple(row) for row in message.rows] if message is not None else []
        progress = message.progress if message is not None else None
        detail = getattr(message, "detail", "") or ""
        bar_height = int(round(self.bar.GetSize()[1])) if self.bar is not None else 0
        energy_sig = repr(sorted(energy.items())) if (self.power is not None and energy) else None
        if self.progress is not None or self.summary is not None:
            rows_sig = rows
        elif self.rows:
            rows_sig = rows[:len(self.rows)]
        else:
            rows_sig = None
        progress_sig = progress if self.progress is not None else None
        detail_sig = detail if self.detail is not None else ""
        signature = (energy_sig, rows_sig, progress_sig, detail_sig, bar_height)
        if signature == self.previous:
            return False
        self.previous = signature
        if self.power is not None:
            self._update_power(energy)
        if self.progress is not None:
            self.progress.SetSpriteClipRatio("fromRightToLeft", 1.0 - (progress or 0.0))
            set_hover_text(self.progress_hover, rows_tip(rows))
        if self.summary is not None:
            self.summary.SetText(rows[0][1] if rows else "加载中")
            set_hover_text(self.summary_hover, rows_tip(rows))
        for index, (panel, label, value) in enumerate(self.rows):
            visible = index < len(rows)
            panel.SetVisible(visible)
            if visible:
                label.SetText(rows[index][0])
                value.SetText(rows[index][1])
        if self.detail is not None:
            self.detail.SetVisible(bool(detail))
            self.detail.SetText(detail)
        return True

    def _update_power(self, energy):
        # type: (object) -> None
        from .....tooldelta.define import UICtrlPosData

        ratio, level = supply_level(energy)
        shown, _ = energy_display(ratio, 1.0, self.bar.GetSize()[1])
        self.fill.SetFullSize("y", UICtrlPosData("parent", relative_value=shown))
        self.fill.SetSprite(ENERGY_TEXTURES[level or LEVEL_OK])
        self.fill.SetSpriteColor(ENERGY_PURPLE if level != LEVEL_SHORT else (1.0, 1.0, 1.0))
        set_hover_text(self.power, energy_tip(energy))
