# coding=utf-8
"""总线流体存货口 UI 逻辑测试：流体贴图与水位渲染、端口设置窗、黑白名单与流体名单提交。"""

import json
import os
import unittest
from unittest import mock

import testsupport  # noqa: F401
import test_device_panels as panels_test  # noqa: E402  installs tooldelta UI stubs

from endernet_bp.endernet_scripts.endernet.client.ui.devices import panels as device_panels
from endernet_bp.endernet_scripts.endernet.client.ui.devices import port_panel, proxy_panel
from endernet_bp.endernet_scripts.endernet.client.ui.devices.port_config_model import PortConfigModel
from endernet_bp.endernet_scripts.endernet.client.ui.shared import (
    fluid_texture,
    set_image_sprite,
    set_image_uv,
    set_relative_height,
)
from endernet_bp.endernet_scripts.endernet.client.ui.windows import fluid_list as fluid_list_mod
from endernet_bp.endernet_scripts.endernet.common import protocol
from endernet_bp.endernet_scripts.endernet.common.identity import DeviceRef, NodeKey
from endernet_bp.endernet_scripts.endernet.common.resources import ResourceKey
from endernet_bp.endernet_scripts.endernet.server.devices.bus_io import PortPolicy, config_view
from endernet_bp.endernet_scripts.endernet.server.storage.transfer import TransferBuffer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load_json(*parts):
    with open(os.path.join(ROOT, *parts), "r", encoding="utf-8") as handle:
        return json.load(handle)


class _EngineImage(object):
    def __init__(self):
        self.sprite = None
        self.color = None
        self.uv = None
        self.uv_size = None

    def SetSprite(self, path):
        self.sprite = path

    def SetSpriteColor(self, rgb):
        self.color = rgb

    def SetSpriteUV(self, uv):
        self.uv = uv

    def SetSpriteUVSize(self, uv_size):
        self.uv_size = uv_size


class _ToolDeltaImage(object):
    def __init__(self):
        self.uv = None
        self.uv_size = None

    def SetUV(self, uv, uv_size):
        self.uv = uv
        self.uv_size = uv_size


class _EngineButton(object):
    def __init__(self):
        self.callback = None
        self.touch_params = None

    def AddTouchEventParams(self, params):
        self.touch_params = params

    def SetButtonTouchUpCallback(self, callback):
        self.callback = callback


class _ToolDeltaButton(object):
    def __init__(self):
        self.callback = None

    def SetCallback(self, callback):
        self.callback = callback


class _Label(object):
    def __init__(self):
        self.text = None

    def SetText(self, text):
        self.text = text


class _FakeControl(object):
    def __init__(self, image=None, button=None, label=None, base=None):
        self._image = image
        self._button = button
        self._label = label
        self.base = base
        self.visible = None
        self.layer = None
        self.full_size = None
        self.children = {}

    def asImage(self):
        return self._image

    def asButton(self):
        return self._button

    def asLabel(self):
        return self._label

    def SetVisible(self, visible):
        self.visible = bool(visible)

    def SetLayer(self, layer):
        self.layer = layer

    def SetFullSize(self, axis, payload):
        self.full_size = (axis, payload)

    def GetElement(self, path):
        return self.children.get(path)


class TestFluidTextureResolver(unittest.TestCase):
    def tearDown(self):
        fluid_texture.clear_cache()

    def test_extracts_up_face_and_tints_vanilla_water(self):
        def fake_lookup(block_id):
            self.assertEqual(block_id, "minecraft:water")
            return {
                "Up": {"paths": ["textures/blocks/water_still"], "name": "still_water"},
                "North": {"paths": ["textures/blocks/water_flow"], "name": "flowing_water"},
            }

        path, tint = fluid_texture.resolve_fluid_texture("minecraft:water", lookup=fake_lookup)
        self.assertEqual(path, "textures/blocks/water_still")
        self.assertEqual(tint, fluid_texture.FLUID_TINTS["minecraft:water"])

    def test_custom_fluid_keeps_white_tint_and_falls_back_when_missing(self):
        path, tint = fluid_texture.resolve_fluid_texture(
            "skybluetech:lubricant",
            lookup=lambda _: {"North": {"paths": ["textures/blocks/lubricant_still"]}},
        )
        self.assertEqual(path, "textures/blocks/lubricant_still")
        self.assertEqual(tint, fluid_texture.DEFAULT_TINT)

        fallback_path, fallback_tint = fluid_texture.resolve_fluid_texture(
            "unknown:fluid", lookup=lambda _: None
        )
        self.assertEqual(fallback_path, fluid_texture.FALLBACK_TEXTURE)
        self.assertEqual(fallback_tint, fluid_texture.FALLBACK_TINT)


class TestControlApiImageHelpers(unittest.TestCase):
    def test_image_and_height_helpers_support_both_engine_and_tooldelta_controls(self):
        engine_img = _EngineImage()
        engine_ctrl = _FakeControl(image=engine_img)
        set_image_sprite(engine_ctrl, "textures/blocks/lava_still", (1.0, 1.0, 1.0))
        set_image_uv(engine_ctrl, (16.0, 0.0), (16.0, 16.0))
        set_relative_height(engine_ctrl, 0.75)
        self.assertEqual(engine_img.sprite, "textures/blocks/lava_still")
        self.assertEqual(engine_img.color, (1.0, 1.0, 1.0))
        self.assertEqual(engine_img.uv, (16.0, 0.0))
        self.assertEqual(engine_img.uv_size, (16.0, 16.0))
        self.assertEqual(
            engine_ctrl.full_size,
            ("y", {"followType": "parent", "relativeValue": 0.75, "absoluteValue": 0.0}),
        )

        td_img = _ToolDeltaImage()
        td_base = _FakeControl()
        td_ctrl = _FakeControl(image=td_img, base=td_base)
        set_image_uv(td_ctrl, (0.0, 0.0), (16.0, 16.0))
        set_relative_height(td_ctrl, 1.5)
        self.assertEqual(td_img.uv, (0.0, 0.0))
        self.assertEqual(td_img.uv_size, (16.0, 16.0))
        self.assertEqual(
            td_base.full_size,
            ("y", {"followType": "parent", "relativeValue": 1.0, "absoluteValue": 0.0}),
        )


class TestFluidPortConfigAndView(unittest.TestCase):
    def test_port_config_model_builds_fluid_filter_intent_and_level(self):
        ref = DeviceRef(NodeKey(0, 1, 64, 1), 3)
        model = PortConfigModel(ref)
        msg = protocol.PortConfigMessage(
            "endernet:bus_fluid_input",
            ref.generation,
            "intake",
            {
                "enabled": True,
                "direction": "both",
                "filter_mode": "blacklist",
                "filter": [ResourceKey.fluid("minecraft:water").to_dict()],
                "supply_slots": [],
                "limit": 0,
                "cache_enabled": True,
            },
            16,
            filter_modes=["blacklist", "whitelist"],
            facing_status="外部容器：已接入",
            fluid_buffer={"fluid_id": "minecraft:water", "amount": 4000, "capacity": 8000},
        )
        roundtrip = protocol.PortConfigMessage.from_dict(msg.to_dict())
        self.assertEqual(roundtrip.fluid_buffer, msg.fluid_buffer)
        self.assertTrue(model.apply(roundtrip))

        intent = model.intent_filter(["minecraft:water", "minecraft:lava"])
        self.assertEqual(
            intent,
            {
                "filter": [
                    ResourceKey.fluid("minecraft:water").to_dict(),
                    ResourceKey.fluid("minecraft:lava").to_dict(),
                ]
            },
        )
        self.assertEqual(model.fluid_level(), ("minecraft:water", 4000, 8000, 0.5))
        self.assertEqual(model.fluid_footer_text(), "4 B")

    def test_config_view_reports_fluid_buffer_and_facing_status(self):
        from test_io import PortFixture, WATER

        class _StateStub(object):
            def __init__(self):
                self.ref = DeviceRef(NodeKey(0, 2, 64, 2), 1)
                self.device_id = "endernet:bus_fluid_input"
                self.role = "intake"
                self.facing = "east"
                self.loaded = True
                self.config = None
                self.buffer = TransferBuffer(64, self.ref.node_key.as_key(), fluid_capacity=8000)
                self.hold = ""
                self.hold_detail = ""
                self.batch = None

        from endernet_bp.endernet_scripts.endernet.server.devices.bus_io import PortConfig

        state = _StateStub()
        state.config = PortConfig()
        state.buffer.deposit("op-1", WATER, 2500, protocol.ORIGIN_EXTERNAL)

        class _PortsStub(object):
            def facing_endpoint(self, st):
                return (object(), "", "")

        view = config_view(state, PortPolicy(), ports=_PortsStub())
        self.assertEqual(view["facing_status"], "外部容器：已接入")
        self.assertEqual(
            view["fluid_buffer"],
            {"fluid_id": "minecraft:water", "amount": 2500, "capacity": 8000},
        )

    def test_view_item_session_allows_port_configure(self):
        from endernet_bp.endernet_scripts.endernet.server.sync import terminal as sync_terminal

        self.assertIn("port_configure", sync_terminal.CLIENT_ACTIONS_BY_VIEW[protocol.VIEW_ITEM])
        self.assertIn("port_configure", sync_terminal.CLIENT_ACTIONS_BY_VIEW[protocol.VIEW_DEVICE])


class TestBusFluidInputPanelUI(unittest.TestCase):
    def test_json_replaces_grass_item_renderer_with_image_and_adds_settings_window(self):
        common_ui = _load_json("endernet_rp", "ui", "endernet", "common", "container_common.json")
        self.assertNotIn("fluid_renderer", common_ui)
        clip_controls = common_ui["fluid_displayer"]["controls"][1]["clip_panel"]["controls"]
        self.assertEqual(len(clip_controls), 1)
        fluid_fill = clip_controls[0]["fluid_fill"]
        self.assertEqual(fluid_fill["type"], "image")
        self.assertEqual(fluid_fill["anchor_from"], "bottom_middle")
        self.assertEqual(fluid_fill["anchor_to"], "bottom_middle")
        self.assertTrue(fluid_fill["tiled"])
        self.assertFalse(fluid_fill["visible"])

        fluid_ui = _load_json("endernet_rp", "ui", "endernet", "bus", "bus_fluid_input.json")
        settings_controls = {
            next(iter(item.keys())): next(iter(item.values()))
            for item in fluid_ui["settings_window"]["controls"]
        }
        for expected in (
            "modal_backdrop@endernet_windows.modal_backdrop",
            "settings_card",
            "filter_mode_btn@endernet_ui_common.endernet_button",
            "filter_mode_text",
            "filter_modification_btn@endernet_ui_common.endernet_button",
            "filter_list_sub_text",
        ):
            self.assertIn(expected, settings_controls)
        mode_btn = settings_controls["filter_mode_btn@endernet_ui_common.endernet_button"]
        edit_btn = settings_controls["filter_modification_btn@endernet_ui_common.endernet_button"]
        self.assertEqual(mode_btn["anchor_from"], "top_left")
        self.assertEqual(edit_btn["anchor_from"], "top_left")
        self.assertEqual(mode_btn["offset"][0], edit_btn["offset"][0])

        windows_ui = _load_json("endernet_rp", "ui", "endernet", "common", "windows.json")
        from endernet_bp.endernet_scripts.endernet.client.ui.windows.select_fluid import SelectFluidWindow
        from endernet_bp.endernet_scripts.endernet.client.ui.windows.select_item import SelectItemWindow

        for window_key, cls in (
            ("select_item_window", SelectItemWindow),
            ("select_fluid_window", SelectFluidWindow),
        ):
            child_names = [
                next(iter(item.keys())).split("@", 1)[0]
                for item in windows_ui[window_key]["controls"]
            ]
            self.assertIn(cls.SEARCH_EDITOR_NAME, child_names)

    def test_panel_renders_fluid_level_and_submits_mode_and_fluid_filter(self):
        ref = DeviceRef(NodeKey(0, 7, 64, 7), 4)
        settings_btn = _FakeControl(button=_EngineButton())
        fluid_fill = _FakeControl(image=_EngineImage())
        main_mode_icon = _FakeControl(image=_EngineImage())

        close_btn = _FakeControl(button=_ToolDeltaButton())
        mode_btn = _FakeControl(button=_ToolDeltaButton())
        mode_text = _FakeControl(label=_Label())
        filter_btn = _FakeControl(button=_ToolDeltaButton())
        mode_icons = {
            "filter_mode_btn/%s/wrapper/button_content/icon" % state: _FakeControl(image=_ToolDeltaImage())
            for state in ("default", "hover", "pressed")
        }
        settings_window = _FakeControl()
        settings_window.children = {
            "close": close_btn,
            "filter_mode_btn": mode_btn,
            "filter_mode_text": mode_text,
            "filter_modification_btn": filter_btn,
        }
        settings_window.children.update(mode_icons)

        controls_by_path = {
            port_panel.SETTINGS_BTN: settings_btn,
            port_panel.FLUID_FILL: fluid_fill,
            port_panel.FLUID_FILTER_EMBLEM_ICON: main_mode_icon,
        }

        class _PortStub(object):
            def listen(self, _cb):
                pass

            def unlisten(self, _cb):
                pass

        class _Client(object):
            def __init__(self, view_kind="item"):
                self.view_kind = view_kind
                self.session_id = "s-fluid"
                self.commands = []
                self._listeners = []
                self.port = _PortStub()

            def receive(self, _payload):
                pass

            def has_session(self):
                return True

            def open_session(self, device_ref, dimension):
                return self.session_id

            def on_message(self, callback):
                self._listeners.append(callback)

            def take_view_messages(self):
                return []

            def tick(self, now):
                pass

            def close(self):
                pass

            def take_command_results(self):
                return []

            def send_command(self, action, **kwargs):
                req_id = "req-%d" % (len(self.commands) + 1)
                self.commands.append((req_id, action, kwargs))
                return req_id

            def deliver(self, msg):
                env = type("Env", (), {"session_id": self.session_id})()
                for cb in list(self._listeners):
                    cb(env, msg)

        fake_client = _Client()

        def fake_show_fluid_list(screen, names, limit, title, network_fluid_ids=None):
            win = object()
            screen._vars[fluid_list_mod.WINDOW_ATTRIBUTE] = win
            names.append("minecraft:lava")
            return True

        with mock.patch.object(proxy_panel, "NetworkClient", lambda view_kind="item": fake_client), \
                mock.patch.object(port_panel.slot_layout, "control",
                                  side_effect=lambda _s, path: controls_by_path.get(path)), \
                mock.patch.object(port_panel, "window_control", return_value=settings_window), \
                mock.patch.object(port_panel, "resolve_fluid_texture",
                                  return_value=("textures/blocks/water_still", (0.24, 0.46, 0.90))), \
                mock.patch.object(port_panel, "show_fluid_list_window", side_effect=fake_show_fluid_list):
            from endernet_bp.endernet_scripts.endernet.client.channels import device_identity as client_identity
            from endernet_bp.endernet_scripts.endernet.common.channels import device_identity

            client_identity.latch().clear()
            client_identity.latch().offer(device_identity.identity_payload(
                device_panels.BusFluidInputPanel._screen_key, ref, 0
            ))
            panel = device_panels.BusFluidInputPanel("endernet_bus_fluid_input.main", panels_test.FakeScreen())
            panel._vars = {}
            panel.OnCreate()
            panel._tick_extra()

            # 推送服务端配置与流体水位
            msg = protocol.PortConfigMessage(
                "endernet:bus_fluid_input",
                ref.generation,
                "intake",
                {
                    "enabled": True,
                    "direction": "both",
                    "filter_mode": "blacklist",
                    "filter": [ResourceKey.fluid("minecraft:water").to_dict()],
                    "supply_slots": [],
                    "limit": 0,
                    "cache_enabled": True,
                },
                16,
                filter_modes=["blacklist", "whitelist"],
                facing_status="外部容器：已接入",
                fluid_buffer={"fluid_id": "minecraft:water", "amount": 2000, "capacity": 8000},
            )
            fake_client.deliver(msg)

            self.assertTrue(fluid_fill.visible)
            self.assertEqual(fluid_fill.asImage().sprite, "textures/blocks/water_still")
            self.assertEqual(fluid_fill.asImage().color, (0.24, 0.46, 0.90))
            self.assertEqual(
                fluid_fill.full_size,
                ("y", {"followType": "parent", "relativeValue": 0.25, "absoluteValue": 0.0}),
            )
            self.assertEqual(panel.port_facing(), "外部容器：已接入")
            self.assertEqual(panel.port_fluid_footer(), "2 B")
            self.assertEqual(panel.port_ctrl_sub(), "黑名单 · 1/16")
            self.assertEqual(main_mode_icon.asImage().uv, (16.0, 0.0))

            # 打开端口设置窗并切换白名单/黑名单
            settings_btn.asButton().callback()
            self.assertTrue(settings_window.visible)
            self.assertEqual(mode_text.asLabel().text, "黑名单")
            mode_btn.asButton().callback()
            self.assertEqual(fake_client.commands[-1][1], "port_configure")
            self.assertEqual(fake_client.commands[-1][2], {"config": {"filter_mode": "whitelist"}})

            # 清空在途后测试编辑流体名单提交
            panel.port_config.pending.clear()
            filter_btn.asButton().callback()
            # 模拟流体名单窗关闭
            panel._vars.pop(fluid_list_mod.WINDOW_ATTRIBUTE)
            panel._tick_extra()
            self.assertEqual(fake_client.commands[-1][1], "port_configure")
            self.assertEqual(
                fake_client.commands[-1][2],
                {
                    "config": {
                        "filter": [
                            ResourceKey.fluid("minecraft:water").to_dict(),
                            ResourceKey.fluid("minecraft:lava").to_dict(),
                        ]
                    }
                },
            )

            # 流体清空后隐藏液位图
            empty_msg = protocol.PortConfigMessage(
                "endernet:bus_fluid_input",
                ref.generation,
                "intake",
                msg.config,
                16,
                filter_modes=["blacklist", "whitelist"],
                facing_status="外部容器：未接入",
                fluid_buffer={"fluid_id": "", "amount": 0, "capacity": 8000},
            )
            fake_client.deliver(empty_msg)
            self.assertFalse(fluid_fill.visible)
            self.assertEqual(panel.port_fluid_footer(), "流体缓存")


if __name__ == "__main__":
    unittest.main()
