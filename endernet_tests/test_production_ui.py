# coding=utf-8
"""Production screens keep native slots and reject stale closed-screen updates."""
import json
import os
import re
import sys
import types
import unittest
from unittest.mock import patch

import testsupport  # noqa: F401
from endernet.client.channels.production import ProductionClient, valid_snapshot
from endernet.common.identity import DeviceRef, NodeKey
from endernet.client.ui.shared import production_gauges
from endernet.client.ui.shared.production_gauges import (
    IDLE_LOOK, STATUS_LOOKS, ProductionGauges, energy_display, format_energy, fraction,
    progress_text, set_hover_text,
)
from endernet.common.materials import MACHINE_RECIPES, MODE_LABELS, inputs_of_mode

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def snapshot(pos=None, **overrides):
    data = {"device_id": "endernet:resonance_inscriber", "dimension": 0, "pos": pos or [1, 2, 3],
            "energy": 0, "capacity": 0, "progress": 0, "duration": 80, "mode": "grind",
            "status": "waiting_input", "burn": 0, "burn_duration": 1600}
    data.update(overrides)
    return data


class _Event(object):
    def __init__(self, payload):
        self.payload = payload


class ProductionChannelTests(unittest.TestCase):
    """快照按机器位置存、屏按自己的设备身份取；请求带 `device_ref`，不按方块 id 猜。"""

    def client(self):
        client = ProductionClient.__new__(ProductionClient)
        client.current = {}
        client.sent = []
        client.request = lambda payload: type("Sent", (), {"send": lambda self: client.sent.append(payload)})()
        return client

    def test_snapshots_are_keyed_by_the_machine_position(self):
        client = self.client()
        ref = DeviceRef(NodeKey(0, 1, 2, 3), 5)
        self.assertTrue(client.receive(_Event(snapshot(progress=9))))
        self.assertEqual(client.snapshot(ref)["progress"], 9)
        self.assertEqual(client.snapshot(DeviceRef(NodeKey(0, 7, 8, 9), 1)), {})

    def test_requests_carry_the_device_ref(self):
        client = self.client()
        ref = DeviceRef(NodeKey(0, 1, 2, 3), 5)
        client.receive(_Event(snapshot()))
        client.send(ref, "mode", "press")
        client.close(ref)
        self.assertEqual(client.sent, [{"action": "mode", "device_ref": ref.to_dict(), "mode": "press"},
                                       {"action": "close", "device_ref": ref.to_dict()}])
        self.assertEqual(client.snapshot(ref), {})

    def test_malformed_snapshots_are_rejected(self):
        self.assertTrue(valid_snapshot(snapshot()))
        for broken in (dict(device_id="endernet:dos_network_controller"), dict(pos=[1, 2]), dict(mode="x"),
                       dict(progress=-1), dict(burn=True), dict(status=None), dict(dimension="0")):
            self.assertFalse(valid_snapshot(snapshot(**broken)), broken)


def all_controls(value):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            for result in all_controls(child):
                yield result
    elif isinstance(value, list):
        for child in value:
            for result in all_controls(child):
                yield result


class ProductionScreenTests(unittest.TestCase):
    def test_machine_slots_use_exact_native_container_indices(self):
        for kind, count in (("charger", 2), ("inscriber", 4), ("generator", 1)):
            relative = "ui/endernet/production/resonance_%s.json" % kind
            with open(os.path.join(ROOT, "endernet_rp", relative), encoding="utf-8") as source:
                data = json.load(source)
            nodes = list(all_controls(data))
            indices = [node["$container_slot_index"] for node in nodes if "$container_slot_index" in node]
            self.assertEqual(sorted(indices), list(range(count)))
            bindings = {node.get("binding_name") for node in nodes}
            for removed in ("energy", "progress", "mode", "status"):
                self.assertNotIn("#EnderNetProduction." + removed, bindings)
            if kind == "inscriber":
                for name in ("mode_name", "slot_1_locked", "slot_2_locked"):
                    self.assertIn("#EnderNetProduction." + name, bindings)
            for node in nodes:
                if any(binding.get("binding_name", "").startswith("#EnderNetProduction.")
                       and binding.get("binding_name_override") == "#text"
                       for binding in node.get("bindings", [])):
                    self.assertEqual(node.get("text"), "#text")
            # 2026-11-18 起接网：与其它网络设备一样有状态栏的详情弹窗
            self.assertIn("#EnderNetDeviceStatus.popup_visible", bindings)
            if kind == "inscriber":
                buttons = {node.get("$pressed_button_name") for node in nodes}
                for mode in ("grind", "press", "assemble"):
                    self.assertIn("#EnderNetProduction." + mode, buttons)

    def test_every_machine_has_the_controls_the_gauges_look_up(self):
        """四台同一套骨架：176 × 166、标题后状态栏、进度悬停区，不包含已移除的呼吸灯提示圈。"""
        with open(os.path.join(ROOT, "endernet_rp", "ui/endernet/production/common.json"),
                  encoding="utf-8") as source:
            common = json.load(source)
        self.assertNotIn("status_ring", common)
        for relative, has_energy_bar, generator in (
            ("ui/endernet/production/ender_infuser.json", False, False),
            ("ui/endernet/production/resonance_charger.json", False, False),
            ("ui/endernet/production/resonance_inscriber.json", False, False),
            ("ui/endernet/production/resonance_medium_fabricator.json", False, False),
            ("ui/endernet/production/resonance_hot_press.json", False, False),
            ("ui/endernet/production/resonance_generator.json", True, True),
        ):
            with open(os.path.join(ROOT, "endernet_rp", relative), encoding="utf-8") as source:
                data = json.load(source)
            main = main_controls(data)
            names = set(main)
            expected = {"title", "stat_bar", "progress_hover",
                        "flame" if generator else "progress"}
            if has_energy_bar:
                expected.add("power_bar")
            else:
                self.assertNotIn("power_bar", main, relative)
            self.assertTrue(expected <= names, (relative, sorted(expected - names)))
            self.assertEqual([n for n in names if n.startswith("ring_")], [], relative)
            self.assertEqual(root_size(data), [176, 166], relative)

    def test_inscriber_uses_icon_modes_and_a_stacked_input_column(self):
        """三个 18 × 18 图标模式按钮竖排在 x = 33，悬停仅显示模式名（不含配方列表）；原料三格竖排在 x = 59，整组居中无能量条。"""
        relative = "ui/endernet/production/resonance_inscriber.json"
        with open(os.path.join(ROOT, "endernet_rp", relative), encoding="utf-8") as source:
            main = main_controls(json.load(source))
        self.assertNotIn("power_bar", main)
        for index, mode in enumerate(("grind", "press", "assemble")):
            button = main["mode_" + mode]
            self.assertEqual((button["offset"], button["size"]), ([33, 17 + 18 * index], [18, 18]))
            self.assertTrue(button["$image_texture"].startswith("textures/endernet/items/"))
            self.assertEqual(button["$mode_tip"], MODE_LABELS[mode])
            self.assertNotIn("→", button["$mode_tip"])
        self.assertEqual(main["slot_0"]["offset"], [59, 35])
        self.assertEqual(main["slot_1"]["offset"], [59, 17])
        self.assertEqual(main["slot_2"]["offset"], [59, 53])
        self.assertEqual(main["progress"]["offset"], [86, 37])
        self.assertEqual((main["slot_3"]["offset"], main["slot_3"]["size"]), ([117, 31], [26, 26]))
        self.assertNotIn("lock_0", main, "主料格每个模式都用")
        for index in (1, 2):
            self.assertEqual(main["lock_%d" % index]["bindings"][0]["binding_name"],
                             "#EnderNetProduction.slot_%d_locked" % index)

    def test_infuser_has_no_mode_buttons_and_shows_ender_dust_outline_hint(self):
        """末影灌注器无模式切换按钮、无能量条，格 1 固定带末影粉描边提示。"""
        relative = "ui/endernet/production/ender_infuser.json"
        with open(os.path.join(ROOT, "endernet_rp", relative), encoding="utf-8") as source:
            data = json.load(source)
        main = main_controls(data)
        self.assertEqual([n for n in main if n.startswith("mode_")], [])
        self.assertEqual([n for n in main if n.startswith("lock_")], [])
        self.assertNotIn("power_bar", main)
        self.assertEqual(main["slot_1"]["$cell_overlay_ref"], "endernet_container_common.slot_hint_overlay")
        self.assertEqual(main["slot_1"]["$slot_hint_texture"], "textures/endernet/ui/slot_hint_ender_dust")
        self.assertNotIn("$slot_hint_texture", main["slot_0"])
        self.assertNotIn("$slot_hint_texture", main["slot_2"])
        indices = sorted(node["$container_slot_index"] for node in all_controls(data)
                         if "$container_slot_index" in node)
        self.assertEqual(indices, [0, 1, 2, 3])

    def test_template_slots_in_bus_and_assemble_chamber_have_template_outline_hint(self):
        """样板接口的 0~8 样板槽与装配仓的 10~18 样板槽均带样板描边提示，回流槽不带。"""
        with open(os.path.join(ROOT, "endernet_rp", "ui/endernet/bus/bus_template_io.json"),
                  encoding="utf-8") as source:
            bus_data = json.load(source)
        items_panel = main_controls(bus_data)["items"]
        children = dict((k.split("@", 1)[0], v) for entry in items_panel["controls"] for k, v in entry.items())
        self.assertIn(
            children["template_slots"]["$cell_overlay_ref"],
            ("endernet_container_common.slot_hint_overlay", "endernet_container_common.pattern_preview_slot_overlay"),
        )
        self.assertEqual(children["template_slots"]["$slot_hint_texture"], "textures/endernet/ui/slot_hint_template")
        self.assertNotIn("$slot_hint_texture", children["return_slots"])
        tpl_indices = [node["$container_slot_index"] for node in all_controls(children["template_slots"])
                       if "$container_slot_index" in node]
        ret_indices = [node["$container_slot_index"] for node in all_controls(children["return_slots"])
                       if "$container_slot_index" in node]
        self.assertEqual(tpl_indices, list(range(9)))
        self.assertEqual(ret_indices, list(range(9, 18)))

        with open(os.path.join(ROOT, "endernet_rp", "ui/endernet/crafting/assembly_chamber.json"),
                  encoding="utf-8") as source:
            asm_data = json.load(source)
        templates = main_controls(asm_data)["templates"]
        self.assertIn(
            templates["$cell_overlay_ref"],
            ("endernet_container_common.slot_hint_overlay", "endernet_container_common.pattern_preview_slot_overlay"),
        )
        self.assertEqual(templates["$slot_hint_texture"], "textures/endernet/ui/slot_hint_template")


def main_controls(data):
    """界面 `main` 面板下的控件：名字（去掉 @ 继承）-> 控件。"""
    for node in all_controls(data):
        for entry in node.get("controls", []):
            for key, value in entry.items():
                if key == "main" and isinstance(value, dict):
                    return dict((name.split("@", 1)[0], control)
                                for child in value.get("controls", []) for name, control in child.items())
    raise AssertionError("no main panel")


def root_size(data):
    for node in all_controls(data):
        for entry in node.get("controls", []):
            for key, value in entry.items():
                if key.startswith("root_panel@"):
                    return value["size"]
    raise AssertionError("no root panel")


class ProductionStatusTests(unittest.TestCase):
    def test_every_server_status_has_a_chinese_description(self):
        """服务端会发的状态都有中文说明。"""
        statuses = set()
        for relative in ("endernet_bp/endernet_scripts/endernet/server/production/machine.py",
                         "endernet_bp/endernet_scripts/endernet/server/adapters/production.py"):
            with open(os.path.join(ROOT, relative), encoding="utf-8") as source:
                text = source.read()
                statuses |= set(re.findall(r'\.status = "([a-z_]+)"', text))
                statuses |= set(re.findall(r'_wait\("([a-z_]+)"\)', text))
        self.assertTrue(statuses)
        for status in statuses - {"idle"}:
            self.assertIn(status, STATUS_LOOKS)
        statuses |= set(re.findall(r'status = "([a-z_]+)"', open(os.path.join(
            ROOT, "endernet_bp/endernet_scripts/endernet/server/adapters/production.py"), encoding="utf-8").read()))
        self.assertEqual(set(STATUS_LOOKS) - statuses, set(), "表里不留服务端不会发的状态")
        for text in list(STATUS_LOOKS.values()) + [IDLE_LOOK]:
            self.assertTrue(text.startswith("§"), text)
            self.assertNotRegex(text, "[A-Za-z]{4,}", "说明只用中文")

    def test_progress_text_names_the_mode_and_remaining_time(self):
        text = progress_text({"mode": "assemble", "progress": 36, "duration": 80}, False)
        self.assertIn(MODE_LABELS["assemble"], text)
        self.assertIn("45%", text)
        self.assertIn("2.2 秒", text)
        self.assertIn("80 秒", progress_text({"burn": 1600}, True))
        self.assertNotIn("秒", progress_text({"burn": 0}, True))

    def test_locked_slots_follow_the_recipes_of_each_mode(self):
        inscriber = "endernet:resonance_inscriber"
        self.assertEqual(inputs_of_mode(inscriber, "grind"), 1)
        self.assertEqual(inputs_of_mode(inscriber, "press"), 2)
        self.assertEqual(inputs_of_mode(inscriber, "assemble"), 3)
        modes = {r.mode for r in MACHINE_RECIPES if r.machine == inscriber}
        self.assertEqual(modes, {"grind", "press", "assemble"})


class ProductionGaugeTests(unittest.TestCase):
    def test_horizontal_arrow_updates_and_retains_paused_progress(self):
        class Control(object):
            def __init__(self):
                self._vars = {}
                self.clips = []

            def __getitem__(self, key):
                return self

            def asImage(self):
                return self

            def GetSize(self):
                return (10, 52)

            def SetFullSize(self, *args):
                pass

            def SetSprite(self, *args):
                pass

            def SetSpriteColor(self, *args):
                pass

            def SetPropertyBag(self, *args):
                pass

            def SetVisible(self, *args):
                pass

            def SetSpriteClipRatio(self, direction, ratio):
                self.clips.append((direction, ratio))

        class Screen(object):
            def GetElement(self, path):
                return Control()

        define = types.ModuleType("endernet_scripts.tooldelta.define")
        define.UICtrlPosData = lambda *args, **kwargs: kwargs
        with patch.object(production_gauges, "__package__", "endernet_scripts.endernet.client.ui.shared"), \
                patch.dict(sys.modules, {define.__name__: define}):
            for direction in ("fromRightToLeft", "fromTopToBottom"):
                gauge = ProductionGauges(Screen(), "/bg", progress_direction=direction)
                data = {"energy": 16000, "capacity": 32000, "duration": 80, "progress": 0}
                gauge.update(data)
                data["progress"] = 20
                gauge.update(data)
                data.update(energy=0, status="no_power")
                gauge.update(data)
                self.assertEqual(gauge.previous_progress, 0.25)
                data["progress"] = 80
                gauge.update(data)
                data["progress"] = 0
                gauge.update(data)
                self.assertEqual(gauge.indicator_fill.clips,
                                 [(direction, value) for value in (1.0, 0.75, 0.0, 1.0)])

    def test_tiled_energy_fill_preserves_segments_and_color_thresholds(self):
        self.assertEqual(energy_display(0, 32000, 52), (0.0, 2))
        self.assertEqual(energy_display(1, 32000, 52), (3.0 / 52, 2))
        self.assertEqual(energy_display(32000, 32000, 52), (51.0 / 52, 0))
        self.assertEqual(energy_display(64000, 32000, 52), (51.0 / 52, 0))
        self.assertEqual(energy_display(1600, 32000, 52)[1], 1)
        self.assertEqual(energy_display(4800, 32000, 52)[1], 0)
        self.assertEqual(energy_display(1, 32000, 52, generator=True)[1], 0)
        self.assertEqual(energy_display(32, 0, 52)[0], 0.0)

    def test_progress_clamps_and_keeps_pause_ratio(self):
        self.assertEqual(fraction(800, 1600), 0.5)
        self.assertEqual(fraction(20, 80), 0.25)
        self.assertEqual(fraction(2, 0), 0.0)
        self.assertEqual(fraction(-1, 80), 0.0)
        self.assertEqual(fraction(81, 80), 1.0)
        self.assertEqual(format_energy(32), "32 EN")
        self.assertEqual(format_energy(32000), "32.00 kEN")

    def test_gauges_find_every_control_without_rings(self):
        class Control(object):
            def __init__(self, path):
                self.path = path
                self._vars = {}

            def __getitem__(self, key):
                return self

            def asImage(self):
                return self

            def SetPropertyBag(self, *args):
                pass

        class Screen(object):
            def __init__(self):
                self.requested = {}

            def GetElement(self, path):
                self.requested[path] = Control(path)
                return self.requested[path]

        for generator, indicator in ((True, "flame"), (False, "progress")):
            screen = Screen()
            ProductionGauges(screen, "/bg", generator)
            # 充能器、压印机的能量条画网络供能（info_gauges），这里只有发电机取它
            power = ["/bg/main/power_bar"] if generator else []
            self.assertEqual(sorted(screen.requested), sorted(
                power + ["/bg/main/" + indicator, "/bg/main/progress_hover"]))

    def test_hover_text_updates_mouse_and_touch_and_skips_unchanged_text(self):
        class Control(object):
            def __init__(self):
                self._vars = {}
                self.children = {}
                self.writes = []

            def __getitem__(self, key):
                if key not in self.children:
                    self.children[key] = Control()
                return self.children[key]

            def SetPropertyBag(self, value):
                self.writes.append(value)

        control = Control()
        set_hover_text(control, "32 EN")
        set_hover_text(control, "32 EN")
        self.assertEqual(set(control.children), {"info/hover/hover_text", "info/pressed/hover_text"})
        for child in control.children.values():
            self.assertEqual(child.writes, [{"#hover_text": "32 EN"}])
        set_hover_text(control, "64 EN")
        for child in control.children.values():
            self.assertEqual(len(child.writes), 2)


if __name__ == "__main__":
    unittest.main()
