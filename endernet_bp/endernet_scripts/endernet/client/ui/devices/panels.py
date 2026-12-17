# coding=utf-8
"""容器类设备的屏（11-07）。

每台设备一行 `@RegistToolDeltaScreen(<屏幕名>, is_proxy=True)`，逻辑全在
`ProxyPanelBase`（见该模块的 docstring：为什么不 `PushUI`、为什么拿不到
参数、为什么收尾只能在 `OnDestroy`）。

**屏幕名与 `common/definitions.py` 的 `CONTAINER_SCREENS` 必须逐字相同**，
那是服务端推身份时带的握手串，也是两侧比对的唯一依据。对不上时症状是
「屏挂上了，但永远认不到身份」——界面上看不出任何异常。这条由
`endernet_tests/test_device_panels.py` 钉住。

`PROXY_PANELS` 是「哪些方块有屏」的**单一来源**：既是注册清单，也是
「引擎画了容器集合、脚本有没有接」那条反向断言的依据。加第五台设备就是
三步——`CONTAINER_SCREENS` 加一行、这里加三行类并进 `PROXY_PANELS`、
设备 JSON 加一条详情弹窗实例。

## 11-07：两台物品口的配置写入

它们多继承了 `ItemPortPanelBase`（本文件下方），把**权威配置画到控件上**、
把**玩家的意图发回去**。三条实现纪律写在那个基类里：控件全部命令式驱动
（`SetCallback` / `SetText` / `SetUiItem` / `SetUV` / `SetState`），因此
`bus_item_*.json` 一个字节都不用改；取不到控件时给安全值、不抛；服务端
推送即权威，本地只做乐观显示。
"""

from functools import partial

from .....tooldelta.ui import Binder, RegistToolDeltaScreen

from ....common.definitions import PASSIVE_FLUID_PORT_ID, PASSIVE_FLUID_PORT_SLOT_COUNT
from .port_panel import (
    FLUID_FILTER_EMBLEM_ICON,
    MAIN as PORT_MAIN,
    SETTINGS_CACHE_SWITCH,
    SETTINGS_FILTER_BUTTON,
    SETTINGS_MODE_BUTTON,
    SETTINGS_MODE_ICON,
    SETTINGS_MODE_TEXT,
    SUMMARY_BUTTON,
    FluidPortPanelBase,
    ItemPortPanelBase,
)
from .stock_rules import StockRuleBindingsMixin
from .production_panel import (
    ResonanceMediumFabricatorPanel, EnderInfuserPanel, ResonanceChargerPanel, ResonanceHotPressPanel,
    ResonanceGeneratorPanel, ResonanceInscriberPanel,
)
from .proxy_panel import ProxyPanelBase
from ..windows.select_fluid import (
    WINDOW_ATTRIBUTE as SELECT_FLUID_WINDOW_ATTRIBUTE,
    show_select_fluid_window,
)
from ..windows.select_item import WINDOW_ATTRIBUTE, show_select_item_window
from ..shared import (
    id_aux,
    on_click,
    resolve_fluid_texture,
    set_image_sprite,
    set_relative_height,
    slot_layout,
)
from ..shared.pattern_preview import NativePatternPreviewMixin


@RegistToolDeltaScreen("endernet_bus_item_output.main", is_proxy=True)
class BusItemOutputPanel(StockRuleBindingsMixin, ItemPortPanelBase):
    """总线物品取货口（`endernet:bus_item_output`）。

    5 格缓存由**引擎**按方块的 `netease_block_container` 填，脚本不碰那些
    格子。本屏做两件配置：**缓存开关**（`settings_window` 里那一个）与
    **输出名单**（`item_set_panel` 那一格 + 「编辑」按钮）。

    **缓存开关现在真的改变搬运行为**：「网络 → 缓存 → 朝向容器」这条中转
    路由已于 2026-10-03 交付（06-06，见
    `plans/tasks/06-06-交付说明-真实缓存.md`）：开启时走 5 格真实容器中转，
    关闭时直输且不触碰缓存。**那一半游戏内未验**，本屏只负责把开关的权威值
    读出来、把玩家的意图提交上去。
    """

    DEVICE_ID = "endernet:bus_item_output"
    SETTINGS_DEFINITION = "endernet_bus_item_output.settings_window"
    #: 缓存开关（设置窗里那一个）。取货口独有——存货口没有它。
    CACHE_SWITCH = SETTINGS_CACHE_SWITCH
    #: 取货口**只接受白名单**（`ROLE_FILTER_MODES`），因此没有模式切换控件，
    #: `filter_modes` 下发的那一项也是空的切换目标（`next_mode` 原地不动）。
    #: 摘要与「编辑名单」按钮都在主面板的 `item_set_panel` 上。
    HAS_SUMMARY = True
    #: 取货口的「编辑名单」长在**主面板**的 `item_set_panel` 上（那台没有
    #: 名单按钮在设置窗里），因此填的是主面板那一条。
    FILTER_BUTTON_MAIN = SUMMARY_BUTTON
    FILTER_TITLE = "自动输出物品"

    @Binder.binding(Binder.BF_BindString, "#EnderNetPort.facing")
    def port_facing(self):
        model = getattr(self, "port_config", None)
        return model.facing_status if model is not None else "外部容器：未知"

    @Binder.binding(Binder.BF_BindBool, "#EnderNetPort.facing_connected")
    def port_facing_connected(self):
        model = getattr(self, "port_config", None)
        return bool(model is not None and model.facing_connected())

    @Binder.binding(Binder.BF_BindBool, "#EnderNetPort.facing_disconnected")
    def port_facing_disconnected(self):
        return not self.port_facing_connected()

    @Binder.binding(Binder.BF_BindString, "#EnderNetPort.hint")
    def port_hint(self):
        model = getattr(self, "port_config", None)
        return model.status_hint() if model is not None else "等待设备配置"

    @Binder.binding(Binder.BF_BindString, "#EnderNetPort.filter_count")
    def port_filter_count(self):
        model = getattr(self, "port_config", None)
        return model.filter_count_text() if model is not None else "--"

    @Binder.binding(Binder.BF_BindBool, "#EnderNetPort.cache_enabled")
    def port_cache_enabled(self):
        model = getattr(self, "port_config", None)
        return True if model is None or not model.ready() else model.cache_enabled()

    @Binder.binding(Binder.BF_BindBool, "#EnderNetPort.cache_disabled")
    def port_cache_disabled(self):
        model = getattr(self, "port_config", None)
        return bool(model is not None and model.ready() and not model.cache_enabled())

    @Binder.binding(Binder.BF_BindBool, "#EnderNetPort.conduit_active")
    def port_conduit_active(self):
        model = getattr(self, "port_config", None)
        return bool(model is not None and model.facing_connected() and model.cache_enabled())

    @Binder.binding(Binder.BF_BindBool, "#EnderNetPort.conduit_bypass")
    def port_conduit_bypass(self):
        model = getattr(self, "port_config", None)
        return bool(model is not None and model.facing_connected() and not model.cache_enabled())

    @Binder.binding(Binder.BF_BindBool, "#EnderNetPort.conduit_idle")
    def port_conduit_idle(self):
        return not (self.port_conduit_active() or self.port_conduit_bypass())


@RegistToolDeltaScreen("endernet_bus_item_input.main", is_proxy=True)
class BusItemInputPanel(StockRuleBindingsMixin, ItemPortPanelBase):
    """总线物品存货口（`endernet:bus_item_input`）。

    它的过滤面全在 `settings_window` 里：**模式按钮**（黑白名单）与
    **「修改」按钮**（打开名单窗口）。`content` 里没有 `item_set_panel`，
    因此本界面不画摘要图标——那是 UI 就有的差异，不是漏接。

    **名单上限由服务端下发**：UI 交接明写「本设备具体上限待定，不能套用
    缓冲槽数量或示例值 64」，而服务端已经有一个具名替身
    （`PortPolicy.intake_filter_limit`），因此界面照它显示与限制，不自己定。
    """

    DEVICE_ID = "endernet:bus_item_input"
    SETTINGS_DEFINITION = "endernet_bus_item_input.settings_window"
    MODE_BUTTON = SETTINGS_MODE_BUTTON
    MODE_ICON = SETTINGS_MODE_ICON
    MODE_TEXT = SETTINGS_MODE_TEXT
    FILTER_BUTTON_SETTINGS = SETTINGS_FILTER_BUTTON
    FILTER_TITLE_FROM_MODE = True

    @Binder.binding(Binder.BF_BindString, "#EnderNetPort.facing")
    def port_facing(self):
        model = getattr(self, "port_config", None)
        return model.facing_status if model is not None else "外部容器：未知"

    @Binder.binding(Binder.BF_BindBool, "#EnderNetPort.facing_connected")
    def port_facing_connected(self):
        model = getattr(self, "port_config", None)
        return bool(model is not None and model.facing_connected())

    @Binder.binding(Binder.BF_BindBool, "#EnderNetPort.facing_disconnected")
    def port_facing_disconnected(self):
        return not self.port_facing_connected()

    @Binder.binding(Binder.BF_BindString, "#EnderNetPort.hint")
    def port_hint(self):
        model = getattr(self, "port_config", None)
        return model.status_hint() if model is not None else "等待设备配置"

    @Binder.binding(Binder.BF_BindString, "#EnderNetPort.filter_count")
    def port_filter_count(self):
        model = getattr(self, "port_config", None)
        return model.filter_count_text() if model is not None else "--"

    @Binder.binding(Binder.BF_BindBool, "#EnderNetPort.is_whitelist")
    def port_is_whitelist(self):
        model = getattr(self, "port_config", None)
        return bool(model is not None and model.ready() and model.filter_mode() == "whitelist")

    @Binder.binding(Binder.BF_BindBool, "#EnderNetPort.is_blacklist")
    def port_is_blacklist(self):
        return not self.port_is_whitelist()

    @Binder.binding(Binder.BF_BindString, "#EnderNetPort.mode_short")
    def port_mode_short(self):
        model = getattr(self, "port_config", None)
        if model is None or not model.ready():
            return "名单"
        return model.mode_visual()[2]

    @Binder.binding(Binder.BF_BindString, "#EnderNetPort.mode_title")
    def port_mode_title(self):
        model = getattr(self, "port_config", None)
        return model.filter_mode_title() if model is not None and model.ready() else "过滤：黑名单"

    @Binder.binding(Binder.BF_BindString, "#EnderNetPort.filter_detail")
    def port_filter_detail(self):
        model = getattr(self, "port_config", None)
        if model is None or not model.ready():
            return "黑白名单独立保存"
        return "当前 %s 项 · 独立保存" % (model.filter_count_text(),)


@RegistToolDeltaScreen("endernet_bus_template_io.main", is_proxy=True)
class BusTemplatePanel(NativePatternPreviewMixin, ProxyPanelBase):
    """总线样板接口（`endernet:bus_template_io`）：样板与产物使用原生容器，界面仅接入公共状态、详情与样板预览。"""

    INFO_POWER = False

    def _pattern_preview_slots(self):
        info = getattr(self, "_info", None)
        return getattr(info, "pattern_outputs", None) or {}

    def OnDestroy(self):
        self.reset_pattern_preview_shift()
        ProxyPanelBase.OnDestroy(self)


@RegistToolDeltaScreen("endernet_assembly_chamber.main", is_proxy=True)
class AssembleChamberPanel(NativePatternPreviewMixin, ProxyPanelBase):
    """装配仓（`endernet:assembly_chamber`）。

    原料 3×3 → 进度箭头 → 成品，下方一行样板。箭头在装配进行时亮（装配耗时 R10 未定，
    没有百分比可画）。
    """

    INFO_PROGRESS = True

    def _pattern_preview_slots(self):
        info = getattr(self, "_info", None)
        return getattr(info, "pattern_outputs", None) or {}

    def OnDestroy(self):
        self.reset_pattern_preview_shift()
        ProxyPanelBase.OnDestroy(self)


@RegistToolDeltaScreen("endernet_transcriber.main", is_proxy=True)
class TranscriberPanel(ProxyPanelBase):
    """真实八槽由引擎管理。箭头在转写时亮，下方常显状态一行，速率在悬停里。"""

    INFO_PROGRESS = True
    INFO_SUMMARY = True


@RegistToolDeltaScreen("endernet_storage_transfer.main", is_proxy=True)
class StorageTransferPanel(ProxyPanelBase):
    """原生四槽。下方常显状态一行，速率与剩余量在悬停里。"""

    INFO_SUMMARY = True


@RegistToolDeltaScreen("endernet_storage_driver.main", is_proxy=True)
class StorageDriverPanel(ProxyPanelBase):
    """存储驱动器（`endernet:storage_driver`）：10 个盘位。

    盘位左右两列、每列从上往下 5 格，和方块正面的盘位一一对应（槽 0～4 左列，5～9
    右列，与 `server/devices/slot_display.py` 的锚点同序）。不接配置控件：介质装卸
    由引擎容器完成，服务端 `DriverStore` 照常读槽。
    """


@RegistToolDeltaScreen("endernet_bus_item_io.main", is_proxy=True)
class BusItemPanel(ItemPortPanelBase):
    """上排逐列设置取货物品，下排由原生容器持有实物。"""

    DEVICE_ID = "endernet:bus_item_io"

    def _attach_models(self, device_ref, client):
        ItemPortPanelBase._attach_models(self, device_ref, client)
        self.rendered_slots = None

    def _tick_extra(self):
        self._tick_stock()
        self._drain_receipts()

    def _refresh_controls(self):
        # Native container grids re-evaluate collection bindings on UpdateScreen.
        items = tuple(self._slot_items())
        if items != self.rendered_slots:
            self._screen_node.UpdateScreen(True)
            self.rendered_slots = items

    def _slot_items(self):
        model = self.port_config
        return (model.applied.get("slot_items") or ()) if model is not None else ()

    @Binder.binding_collection(Binder.BF_BindBool, "endernet_interface_slots", "#EnderNetInterface.arrow")
    def interface_arrow(self, index):
        items = self._slot_items()
        return not (0 <= index < len(items) and items[index])

    @Binder.binding_collection(Binder.BF_BindBool, "endernet_interface_slots", "#EnderNetInterface.has_item")
    def interface_has_item(self, index):
        return not self.interface_arrow(index)

    @Binder.binding_collection(Binder.BF_BindInt, "endernet_interface_slots", "#EnderNetInterface.icon")
    def interface_icon(self, index):
        items = self._slot_items()
        if 0 <= index < len(items) and items[index]:
            return id_aux(items[index]) or 131072
        return 131072

    @Binder.binding(Binder.BF_ButtonClickUp, "#EnderNetInterface.select")
    def interface_select(self, params):
        index = params.get("#collection_index")
        items = self._slot_items()
        if (not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < len(items)
                or WINDOW_ATTRIBUTE in self._vars or self.port_config.busy("slot_item")):
            return
        model = self.port_config

        def select(item_id):
            if self.port_config is model:
                self._submit({"slot_item": {"slot": index, "item_id": item_id}})

        if items[index]:
            select(None)
        else:
            show_select_item_window(self, self._network_item_ids, select)


@RegistToolDeltaScreen("endernet_memory_slot.main", is_proxy=True)
class MemorySlotPanel(ProxyPanelBase):
    """内存槽：10 个槽位，排法同驱动器（左右两组，从上往下是方块上从前往后）。"""


@RegistToolDeltaScreen("endernet_bus_fluid_input.main", is_proxy=True)
class BusFluidInputPanel(StockRuleBindingsMixin, FluidPortPanelBase):
    """总线流体存货口（`endernet:bus_fluid_input`）：流体水位渲染、黑白名单模式与流体名单配置。"""

    DEVICE_ID = "endernet:bus_fluid_input"
    SETTINGS_DEFINITION = "endernet_bus_fluid_input.settings_window"
    MODE_BUTTON = SETTINGS_MODE_BUTTON
    MODE_ICON = SETTINGS_MODE_ICON
    MODE_TEXT = SETTINGS_MODE_TEXT
    FILTER_BUTTON_SETTINGS = SETTINGS_FILTER_BUTTON
    FILTER_TITLE_FROM_MODE = True
    MAIN_MODE_ICON_PATH = FLUID_FILTER_EMBLEM_ICON

    @Binder.binding(Binder.BF_BindString, "#EnderNetPort.facing")
    def port_facing(self):
        model = getattr(self, "port_config", None)
        return model.facing_status if model is not None else "外部容器：未接入"

    @Binder.binding(Binder.BF_BindString, "#EnderNetPort.filter_detail")
    def port_filter_detail(self):
        model = getattr(self, "port_config", None)
        if model is None or not model.ready():
            return "设置过滤流体名单"
        return "当前 %s 项" % (model.filter_count_text(),)

    @Binder.binding(Binder.BF_BindString, "#EnderNetPort.ctrl_sub")
    def port_ctrl_sub(self):
        model = getattr(self, "port_config", None)
        if model is None or not model.ready():
            return "过滤/名单配置"
        return "%s · %s" % (model.mode_visual()[2], model.filter_count_text())

    @Binder.binding(Binder.BF_BindString, "#EnderNetPort.fluid_footer")
    def port_fluid_footer(self):
        model = getattr(self, "port_config", None)
        return model.fluid_footer_text() if model is not None else "流体缓存"


@RegistToolDeltaScreen("endernet_bus_fluid_io.main", is_proxy=True)
class BusFluidPanel(FluidPortPanelBase):
    """总线流体接口（`endernet:bus_fluid_io`）：4 列逐槽流体配置与 4×2000 mB 水位槽。"""

    DEVICE_ID = PASSIVE_FLUID_PORT_ID
    SLOT_COUNT = int(PASSIVE_FLUID_PORT_SLOT_COUNT.value)
    FLUID_FILL_PATH = None

    def _attach_models(self, device_ref, client):
        FluidPortPanelBase._attach_models(self, device_ref, client)
        self._slot_controls = []
        self._rendered_config = [None] * self.SLOT_COUNT
        self._rendered_levels = [None] * self.SLOT_COUNT
        self._rendered_amounts = [None] * self.SLOT_COUNT

    def _detach_models(self):
        self._slot_controls = []
        self._rendered_config = [None] * self.SLOT_COUNT
        self._rendered_levels = [None] * self.SLOT_COUNT
        self._rendered_amounts = [None] * self.SLOT_COUNT
        FluidPortPanelBase._detach_models(self)

    def OnDestroy(self):
        picker = getattr(self, "_vars", {}).get(SELECT_FLUID_WINDOW_ATTRIBUTE)
        if picker is not None:
            picker.close()
        FluidPortPanelBase.OnDestroy(self)

    def _tick_extra(self):
        for step in (self._tick_stock, self._ensure_controls, self._drain_receipts):
            try:
                step()
            except Exception:
                self.failures["errors"] += 1

    def _ensure_controls(self):
        if self._slot_controls:
            return
        resolved = []
        for index in range(self.SLOT_COUNT):
            base = "%s/workbay_frame/slot_%d" % (PORT_MAIN, index)
            slot_ctrls = {}
            for key, suffix in (
                ("btn", "/config_slot/btn"),
                ("arrow", "/config_slot/arrow_img"),
                ("icon", "/config_slot/fluid_icon"),
                ("pill_in", "/mode_badge/pill_in"),
                ("pill_out", "/mode_badge/pill_out"),
                ("fluid_fill", "/tank/clip_panel/fluid_fill"),
                ("amount", "/amount_text"),
            ):
                ctrl = slot_layout.control(self, base + suffix)
                if ctrl is None:
                    self._missing("slot_%d/%s" % (index, key))
                else:
                    slot_ctrls[key] = ctrl
            btn = slot_ctrls.get("btn")
            if btn is not None:
                on_click(btn, partial(self._on_slot_click, index))
            resolved.append(slot_ctrls)
        if any(resolved):
            self._slot_controls = resolved
            self._refresh_controls()

    def _on_slot_click(self, index, params=None):
        model = self.port_config
        if model is None or not model.ready():
            return
        slots = model.slot_fluids()
        if not 0 <= index < len(slots):
            return
        if (SELECT_FLUID_WINDOW_ATTRIBUTE in getattr(self, "_vars", {})
                or model.busy("slot_fluid")):
            return

        def on_selected(fluid_id):
            if self.port_config is model:
                self._submit(model.intent_slot_fluid(index, fluid_id))

        if slots[index]:
            on_selected(None)
        else:
            show_select_fluid_window(self, self._network_item_ids, on_selected)

    def _refresh_controls(self):
        model = self.port_config
        if model is None or not self._slot_controls:
            return
        slot_fluids = model.slot_fluids()
        changed = False
        for index in range(min(self.SLOT_COUNT, len(self._slot_controls))):
            ctrls = self._slot_controls[index]
            cfg_fluid = slot_fluids[index] if index < len(slot_fluids) else None
            if self._refresh_slot_config(index, ctrls, cfg_fluid):
                changed = True
            if self._refresh_slot_tank(index, ctrls, model):
                changed = True
        if changed:
            self._flush_port_screen()

    def _refresh_slot_config(self, index, ctrls, cfg_fluid):
        state = cfg_fluid or ""
        if self._rendered_config[index] == state:
            return False
        configured = bool(state)
        arrow = ctrls.get("arrow")
        icon = ctrls.get("icon")
        pill_in = ctrls.get("pill_in")
        pill_out = ctrls.get("pill_out")
        try:
            if arrow is not None:
                arrow.SetVisible(not configured)
            if icon is not None:
                if configured:
                    path, tint = resolve_fluid_texture(state)
                    set_image_sprite(icon, path, tint)
                    icon.SetVisible(True)
                else:
                    icon.SetVisible(False)
            if pill_in is not None:
                pill_in.SetVisible(not configured)
            if pill_out is not None:
                pill_out.SetVisible(configured)
            self._rendered_config[index] = state
            return True
        except Exception:
            self.failures["errors"] += 1
            return False

    def _refresh_slot_tank(self, index, ctrls, model):
        changed = False
        fluid_fill = ctrls.get("fluid_fill")
        amount_label = ctrls.get("amount")
        fluid_id, amount, _capacity, ratio = model.fluid_slot_level(index)
        if fluid_fill is not None:
            if not fluid_id or amount <= 0 or ratio <= 0.0:
                if self._rendered_levels[index] != ("", 0.0):
                    try:
                        fluid_fill.SetVisible(False)
                        self._rendered_levels[index] = ("", 0.0)
                        changed = True
                    except Exception:
                        self.failures["errors"] += 1
            else:
                shown = max(0.04, min(1.0, float(ratio)))
                level_state = (fluid_id, round(shown, 4))
                if self._rendered_levels[index] != level_state:
                    texture_path, color = resolve_fluid_texture(fluid_id)
                    try:
                        set_image_sprite(fluid_fill, texture_path, color)
                        set_relative_height(fluid_fill, shown)
                        fluid_fill.SetVisible(True)
                        self._rendered_levels[index] = level_state
                        changed = True
                    except Exception:
                        self.failures["errors"] += 1
        if amount_label is not None:
            text = model.fluid_slot_amount_text(index)
            if self._rendered_amounts[index] != text:
                try:
                    amount_label.asLabel().SetText(text)
                    self._rendered_amounts[index] = text
                    changed = True
                except Exception:
                    self.failures["errors"] += 1
        return changed


@RegistToolDeltaScreen("endernet_bus_fluid_output.main", is_proxy=True)
class BusFluidOutputPanel(StockRuleBindingsMixin, FluidPortPanelBase):
    """流体取货口直接供给朝向容器，名单与库存规则分别配置。"""

    DEVICE_ID = "endernet:bus_fluid_output"
    SETTINGS_DEFINITION = "endernet_bus_fluid_output.settings_window"
    FILTER_BUTTON_SETTINGS = SETTINGS_FILTER_BUTTON
    FILTER_TITLE = "自动输出流体"
    FLUID_FILL_PATH = None

    @Binder.binding(Binder.BF_BindString, "#EnderNetPort.fluid_targets")
    def fluid_targets(self):
        model = getattr(self, "port_config", None)
        if model is None or not model.ready():
            return "待取流体"
        return "待取流体 %s" % model.filter_count_text()

    @Binder.binding(Binder.BF_BindString, "#EnderNetPort.facing")
    def port_facing(self):
        model = getattr(self, "port_config", None)
        return model.facing_status if model is not None else "外部容器：未知"


#: `(方块 id, 屏类)`，顺序即注册顺序。**单一来源**：注册、反向断言、
#: 与 `CONTAINER_SCREENS` 的对账都从这里取。
PROXY_PANELS = (
    ("endernet:bus_item_output", BusItemOutputPanel),
    ("endernet:bus_item_input", BusItemInputPanel),
    ("endernet:bus_template_io", BusTemplatePanel),
    ("endernet:assembly_chamber", AssembleChamberPanel),
    ("endernet:storage_driver", StorageDriverPanel),
    ("endernet:transcriber", TranscriberPanel),
    ("endernet:storage_transfer", StorageTransferPanel),
    ("endernet:bus_item_io", BusItemPanel),
    (PASSIVE_FLUID_PORT_ID, BusFluidPanel),
    ("endernet:memory_slot", MemorySlotPanel),
    ("endernet:bus_fluid_input", BusFluidInputPanel),
    ("endernet:bus_fluid_output", BusFluidOutputPanel),
    ("endernet:ender_infuser", EnderInfuserPanel),
    ("endernet:resonance_charger", ResonanceChargerPanel),
    ("endernet:resonance_inscriber", ResonanceInscriberPanel),
    ("endernet:resonance_medium_fabricator", ResonanceMediumFabricatorPanel),
    ("endernet:resonance_hot_press", ResonanceHotPressPanel),
    ("endernet:resonance_generator", ResonanceGeneratorPanel),
)
