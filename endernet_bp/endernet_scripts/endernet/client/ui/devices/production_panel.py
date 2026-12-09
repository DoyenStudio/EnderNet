# coding=utf-8
"""生产机器的界面：原生容器格 + 网络状态栏 + 服务端快照驱动的仪表。

2026-11-18 起生产机器都是网络设备，屏建在 `ProxyPanelBase` 上：哪台机器由容器屏的身份推送决定，
标题后的状态栏与其它设备同一套。只有自带 EN 缓存的谐振发电机保留能量条（由机器快照驱动），
不存电的加工机不再画能量条。机器自己的进度、停机原因、发电机缓存与压印机 / 压缩烧结机的模式
走机器快照通道（`client/channels/production.py`），**不依赖网络会话**：发电机断网也能烧、
灌注器不接网也能用，界面照样看得到。
"""

from ....common.materials import (
    CHARGER_ID, HOT_PRESS_ID, MEDIUM_FABRICATOR_ID, GENERATOR_ID, INFUSER_ID, INSCRIBER_ID, MODE_LABELS,
    inputs_of_mode,
)
from .....tooldelta.ui import Binder, RegistToolDeltaScreen, SCREEN_BASE_PATH
from ...channels.production import get_production_client
from ..shared.production_gauges import ProductionGauges
from .proxy_panel import ProxyPanelBase


class ProductionPanel(ProxyPanelBase):
    DEVICE_ID = None
    IS_GENERATOR = False
    PROGRESS_DIRECTION = "fromTopToBottom"

    def __init__(self, screen_name, screen_instance, params=None):
        ProxyPanelBase.__init__(self, screen_name, screen_instance, params)
        #: 认到的这台机器（容器屏身份推送给的）；没认到之前是 None。
        self.machine_ref = None
        self.previous = {}
        #: 第一份快照到了才取控件（与 `device_info` 的仪表同一做法）。
        self.gauges = None

    def _take_identity(self):
        entry = ProxyPanelBase._take_identity(self)
        if entry is not None:
            self.machine_ref = entry[0]
            client = get_production_client()
            if client is not None:
                client.send(self.machine_ref, "watch")
        return entry

    def _tick_always(self):
        current = self.snapshot()
        if current == self.previous:
            return
        self.previous = dict(current)
        if self.gauges is None:
            self.gauges = ProductionGauges(
                self, str(SCREEN_BASE_PATH) + "/window/root_panel/bg",
                self.IS_GENERATOR, self.PROGRESS_DIRECTION)
        self.gauges.update(current)
        self._screen_node.UpdateScreen(True)

    def _release(self):
        ProxyPanelBase._release(self)
        client = get_production_client()
        if client is not None and self.machine_ref is not None:
            client.close(self.machine_ref)
        self.machine_ref = None
        self.gauges = None

    def snapshot(self):
        client = get_production_client()
        if client is None or self.machine_ref is None:
            return {}
        return client.snapshot(self.machine_ref)

    def change_mode(self, mode):
        client = get_production_client()
        if client is not None and self.machine_ref is not None:
            client.send(self.machine_ref, "mode", mode)


class ModalProductionPanel(ProductionPanel):
    """有模式按钮的机器（压印机）：模式名、用不到的原料格压暗。按钮各台自己绑。"""

    PROGRESS_DIRECTION = "fromRightToLeft"

    def mode(self):
        return self.snapshot().get("mode")

    def locked(self, slot):
        # type: (int) -> bool
        """这个原料格当前模式用不到（还没收到快照时不压暗）。"""
        mode = self.mode()
        return mode is not None and slot >= inputs_of_mode(self.DEVICE_ID, mode)

    @Binder.binding(Binder.BF_BindString, "#EnderNetProduction.mode_name")
    def mode_name(self):
        return MODE_LABELS.get(self.mode(), "")

    @Binder.binding(Binder.BF_BindBool, "#EnderNetProduction.slot_1_locked")
    def slot_1_locked(self):
        return self.locked(1)

    @Binder.binding(Binder.BF_BindBool, "#EnderNetProduction.slot_2_locked")
    def slot_2_locked(self):
        return self.locked(2)


@RegistToolDeltaScreen("endernet_ender_infuser.main", is_proxy=True)
class EnderInfuserPanel(ProductionPanel):
    DEVICE_ID = INFUSER_ID
    PROGRESS_DIRECTION = "fromRightToLeft"
    #: 灌注器烧末影粉、不从网络取能，界面上没有能量条。
    INFO_POWER = False


@RegistToolDeltaScreen("endernet_resonance_charger.main", is_proxy=True)
class ResonanceChargerPanel(ProductionPanel):
    DEVICE_ID = CHARGER_ID


@RegistToolDeltaScreen("endernet_resonance_inscriber.main", is_proxy=True)
class ResonanceInscriberPanel(ModalProductionPanel):
    DEVICE_ID = INSCRIBER_ID

    @Binder.binding(Binder.BF_ButtonClickUp, "#EnderNetProduction.grind")
    def on_grind(self, params):
        self.change_mode("grind")

    @Binder.binding(Binder.BF_ButtonClickUp, "#EnderNetProduction.press")
    def on_press(self, params):
        self.change_mode("press")

    @Binder.binding(Binder.BF_ButtonClickUp, "#EnderNetProduction.assemble")
    def on_assemble(self, params):
        self.change_mode("assemble")

    @Binder.binding(Binder.BF_BindBool, "#EnderNetProduction.grind_selected")
    def grind_selected(self):
        return self.mode() == "grind"

    @Binder.binding(Binder.BF_BindBool, "#EnderNetProduction.press_selected")
    def press_selected(self):
        return self.mode() == "press"

    @Binder.binding(Binder.BF_BindBool, "#EnderNetProduction.assemble_selected")
    def assemble_selected(self):
        return self.mode() == "assemble"


@RegistToolDeltaScreen("endernet_resonance_medium_fabricator.main", is_proxy=True)
class ResonanceMediumFabricatorPanel(ProductionPanel):
    DEVICE_ID = MEDIUM_FABRICATOR_ID
    PROGRESS_DIRECTION = "fromRightToLeft"


@RegistToolDeltaScreen("endernet_resonance_hot_press.main", is_proxy=True)
class ResonanceHotPressPanel(ModalProductionPanel):
    DEVICE_ID = HOT_PRESS_ID

    @Binder.binding(Binder.BF_ButtonClickUp, "#EnderNetProduction.sinter")
    def on_sinter(self, params):
        self.change_mode("sinter")

    @Binder.binding(Binder.BF_ButtonClickUp, "#EnderNetProduction.compress")
    def on_compress(self, params):
        self.change_mode("compress")

    @Binder.binding(Binder.BF_BindBool, "#EnderNetProduction.sinter_selected")
    def sinter_selected(self):
        return self.mode() == "sinter"

    @Binder.binding(Binder.BF_BindBool, "#EnderNetProduction.compress_selected")
    def compress_selected(self):
        return self.mode() == "compress"


@RegistToolDeltaScreen("endernet_resonance_generator.main", is_proxy=True)
class ResonanceGeneratorPanel(ProductionPanel):
    DEVICE_ID = GENERATOR_ID
    IS_GENERATOR = True
    #: 发电机是电源，能量条画自己的缓存（机器快照），不画网络供能。
    INFO_POWER = False


PRODUCTION_PANELS = (
    EnderInfuserPanel, ResonanceChargerPanel, ResonanceInscriberPanel,
    ResonanceMediumFabricatorPanel, ResonanceHotPressPanel, ResonanceGeneratorPanel,
)
