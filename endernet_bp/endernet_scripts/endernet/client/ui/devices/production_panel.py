# coding=utf-8
"""生产机器的界面：原生容器格 + 服务端快照驱动的仪表（`production_gauges`）。

压印机另有三个模式按钮、箭头下的模式名，以及当前模式用不到的副料格压暗（`inputs_of_mode`）。
"""
import time

from ....common.materials import MODE_LABELS, inputs_of_mode
from .....tooldelta.ui import Binder, RegistToolDeltaScreen, ToolDeltaScreen, SCREEN_BASE_PATH
from ...channels.production import get_production_client
from ..shared.production_gauges import ProductionGauges


class ProductionPanel(ToolDeltaScreen):
    DEVICE_ID = None
    IS_GENERATOR = False
    PROGRESS_DIRECTION = "fromTopToBottom"

    def __init__(self, screen_name, screen_instance, params=None):
        ToolDeltaScreen.__init__(self, screen_name, screen_instance, params)
        self.session = None
        self.last_poll = 0.0
        self.previous = None
        self.gauges = None

    def OnCreate(self):
        self.gauges = ProductionGauges(
            self, str(SCREEN_BASE_PATH) + "/window/root_panel/bg",
            self.IS_GENERATOR, self.PROGRESS_DIRECTION)
        self.OnTicking()

    def OnTicking(self):
        client = get_production_client()
        if client is None:
            return
        if self.session is None:
            self.session = client.cache.take(self.DEVICE_ID)
        if self.session is None:
            return
        now = time.time()
        if now - self.last_poll >= 1.0:
            client.send(self.session, "poll")
            self.last_poll = now
        current = client.cache.current.get(self.session)
        if current != self.previous:
            self.previous = dict(current) if current is not None else None
            if self.gauges is not None:
                self.gauges.update(current or {})
            self._screen_node.UpdateScreen(True)

    def OnDestroy(self):
        client = get_production_client()
        if client is not None and self.session is not None:
            client.close(self.session)
        self.session = None
        self.gauges = None

    def snapshot(self):
        client = get_production_client()
        return client.cache.current.get(self.session, {}) if client is not None else {}

    def change_mode(self, mode):
        client = get_production_client()
        if client is not None and self.session is not None:
            client.send(self.session, "mode", mode)


@RegistToolDeltaScreen("endernet_resonance_charger.main", is_proxy=True)
class ResonanceChargerPanel(ProductionPanel):
    DEVICE_ID = "endernet:resonance_charger"


@RegistToolDeltaScreen("endernet_resonance_inscriber.main", is_proxy=True)
class ResonanceInscriberPanel(ProductionPanel):
    DEVICE_ID = "endernet:resonance_inscriber"
    PROGRESS_DIRECTION = "fromRightToLeft"

    def mode(self):
        return self.snapshot().get("mode")

    def locked(self, slot):
        # type: (int) -> bool
        """这个副料格当前模式用不到（还没收到快照时不压暗）。"""
        mode = self.mode()
        return mode is not None and slot >= inputs_of_mode(self.DEVICE_ID, mode)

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

    @Binder.binding(Binder.BF_BindString, "#EnderNetProduction.mode_name")
    def mode_name(self):
        return MODE_LABELS.get(self.mode(), "")

    @Binder.binding(Binder.BF_BindBool, "#EnderNetProduction.slot_1_locked")
    def slot_1_locked(self):
        return self.locked(1)

    @Binder.binding(Binder.BF_BindBool, "#EnderNetProduction.slot_2_locked")
    def slot_2_locked(self):
        return self.locked(2)


@RegistToolDeltaScreen("endernet_resonance_generator.main", is_proxy=True)
class ResonanceGeneratorPanel(ProductionPanel):
    DEVICE_ID = "endernet:resonance_generator"
    IS_GENERATOR = True


PRODUCTION_PANELS = (ResonanceChargerPanel, ResonanceInscriberPanel, ResonanceGeneratorPanel)
