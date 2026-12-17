# coding=utf-8
"""容器类设备屏（11-07）的客户端半边：代理注册、身份认领、状态栏接线。

守的是**引擎开的屏**与**脚本挂上去的代理**之间那层缝。缝里的错在游戏里几乎
都看不出来——屏挂上了、格子照常渲染，只是脚本那一半永远不动：

- 屏幕名与 `CONTAINER_SCREENS` 对不上——服务端推的身份永远无人认领，
  状态栏一直是空的；
- 身份 latch 取走不消费——下一次开屏认到一台可能已经被拆掉的设备；
- 绑定写在方法里而不是类体里——引擎按名取不到回调，界面空白而没有任何报错；
- `keepalive` 不发——只读屏一条命令都不发，会话 20 秒后被回收，状态栏
  悄悄失效（与 D-08 同一根因）；
- 事件名两侧拼得不一样——总线照常派发、就是没人收到，同样没有任何报错。

**离线测不了**：代理的 `OnCreate`/`OnTick`/`OnDestroy` 到底会不会被引擎调用
（`netease_container_screens.md` 的 Q6）、`ServerBlockUseEvent` 对容器方块是否
派发、身份推送在真机上到不到。这些全部是游戏内实测项，见
`plans/tasks/11-交付说明.md` 的 11-07 一节。
"""

import json
import os
import sys
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import testsupport  # noqa: E402  设置 sys.path

PREFIX = "endernet_bp.endernet_scripts."


class BinderStub(object):
    """与 `test_terminal_panel` / `test_crafting_panel` 同一份标记值。

    三个文件各装一次替身，而三个面板模块都在导入期把 `Binder` 绑成了自己
    见到的那一份。取值完全相同，因此「谁先导入」不影响任何断言。
    """

    BF_BindString = 1
    BF_BindInt = 2
    BF_BindBool = 3
    BF_ButtonClickUp = 4
    BF_EditChanged = 5
    BF_ButtonClickDown = 6
    BF_ButtonClickCancel = 99
    #: 11-06 起本仓库也用到这两个旗标（工厂终端的进度条与三色背景）。
    #: 取值与真引擎无关，只要求**各测试文件彼此一致**。
    BF_BindColor = 7
    BF_BindFloat = 8
    @staticmethod
    def binding(flag, name):
        def decorate(func):
            func.binding_flags = flag
            func.binding_name = name
            return func
        return decorate

    @staticmethod
    def binding_collection(flag, collection, name):
        def decorate(func):
            func.binding_flags = flag
            func.binding_name = name
            func.collection_name = collection
            return func
        return decorate


class ScreenNodeStub(object):
    """引擎 `ScreenNode` 的替身。**用得上的是它没有的东西**：引擎取值时拿回调
    的名字在 `_Base` 上 `getattr`，名字不在类上就是 `AttributeError`。"""


class FakeScreen(object):
    """`ScreenBase` 眼里的「屏实例」：它只要求两本登记表。"""

    def __init__(self):
        self.bindings = {}
        self.collection_bindings = {}


class ItemStub(object):
    """`tooldelta.define.item.Item` 的替身（本文件只要求它导得进来——
    `network_client` 经 `crafting_panel` 那条链会摸到它）。"""


#: 导入期登记过的 `(key, is_proxy)`。
REGISTERED = []


def _registrable(key, is_proxy=False):
    def decorate(cls):
        cls._screen_key = key
        cls._td_is_proxy = is_proxy
        REGISTERED.append((key, is_proxy))
        return cls
    return decorate


def td_screen_attrs(cls):
    """`ToolDeltaScreen._get_tdscreen_bindings` 的等价实现（与
    `test_terminal_panel.td_screen_attrs` 同一份名字规则）。"""
    attrs = {}
    for key in dir(cls):
        attr = getattr(cls, key)
        if hasattr(attr, "collection_name"):
            def wrap(_func):
                def _wrapper(self, *args):
                    return _func(self._super_screen_ins, *args)
                return _wrapper

            wrapper = wrap(attr)
            wrapper.__name__ = key + "_bindwrapper"
            attrs[key + "_bindwrapper"] = BinderStub.binding_collection(
                attr.binding_flags, attr.collection_name, attr.binding_name)(wrapper)
        elif hasattr(attr, "binding_flags"):
            def wrap(_func):
                def _wrapper(self, *args):
                    return _func(self._super_screen_ins, *args)
                return _wrapper

            wrapper = wrap(attr)
            wrapper.__name__ = key
            attrs[key] = BinderStub.binding(
                attr.binding_flags, attr.binding_name)(wrapper)
    return attrs


class ScreenBase(object):
    """`tooldelta.ui.ToolDeltaScreen` 的替身，**代理与自有屏两用**。

    比 `test_terminal_panel` 那一份多一样：设备屏的 `__init__` 在
    `_register_as_proxy` 里只收到 `(screenName, screenNode)` 两个参数
    （`general_screen.py` 就是这么调 `cls(...)` 的），而这里按同一个签名接。

    **是超集**：另两个测试模块的屏也共用这份替身（三家都往同一个
    `sys.modules['...tooldelta.ui']` 里写），少一样就会在导入期炸。
    """

    def __init__(self, screen_name, screen_instance, params=None):
        self.screen = screen_instance
        self._init_params = params if params is not None else {}
        self._activated = False
        self.bindings = {}
        self.collection_bindings = {}
        base = type(type(self).__name__ + "_Base", (ScreenNodeStub,),
                    td_screen_attrs(type(self)))
        self._engine = base.__new__(base)
        self._engine._super_screen_ins = self
        for key in dir(self._engine):
            func = getattr(self._engine, key)
            flags = getattr(func, "binding_flags", None)
            if flags is None:
                continue
            collection = getattr(func, "collection_name", None)
            resolved = getattr(self._engine, func.__name__)
            if collection is None:
                self.screen.bindings[(flags, func.binding_name)] = resolved
            else:
                self.screen.collection_bindings[
                    (flags, collection, func.binding_name)] = resolved


def _install_stubs():
    """把 `tooldelta.ui` / `tooldelta.define.item` 换成替身。

    **必须赶在导入 `device_panels` 之前**：真 `tooldelta/__init__.py` 在模块级
    import 引擎，脱离游戏一导入就炸。
    """
    for suffix, attrs in (
        ("tooldelta.ui", {
            "Binder": BinderStub,
            "RegistToolDeltaScreen": _registrable,
            "ToolDeltaScreen": ScreenBase,
            "SCREEN_BASE_PATH": testsupport.SCREEN_BASE_PATH,
        }),
        ("tooldelta.define.item", {"Item": ItemStub}),
        # `register_screens()` 经 `crafting_panel` → `select_item_window` 摸到
        # 它；不补这一份，`register_screens()` 会把整个 vendored 包拖进来
        # （那条链最终炸在 `mod.client.*` 的循环导入上）。
        ("tooldelta.api.client.player",
         {"GetLocalPlayerHotbarAndInvItems": lambda *args, **kwargs: []}),
    ):
        module = sys.modules.get(PREFIX + suffix)
        if module is None:
            module = types.ModuleType(PREFIX + suffix)
            sys.modules[module.__name__] = module
        module.__dict__.update(attrs)


_install_stubs()

from endernet_bp.endernet_scripts.endernet.client.channels import (  # noqa: E402
    device_identity as client_identity,
)
from endernet_bp.endernet_scripts.endernet.client.network_client import (  # noqa: E402
    NetworkClient,
)
from endernet_bp.endernet_scripts.endernet.client.ui.devices import panels as device_panels, port_panel, proxy_panel  # noqa: E402
from endernet_bp.endernet_scripts.endernet.client.ui.devices import info_panels  # noqa: E402
from endernet_bp.endernet_scripts.endernet.client.ui.device_status import model as device_status, bindings as device_status_bindings  # noqa: E402
from endernet_bp.endernet_scripts.endernet.common.channels import device_identity  # noqa: E402
from endernet_bp.endernet_scripts.endernet.common import protocol  # noqa: E402
from endernet_bp.endernet_scripts.endernet.common.definitions import (  # noqa: E402
    CONTAINER_SCREENS, INFO_SCREENS, TERMINAL_SCREENS,
)
from endernet_bp.endernet_scripts.endernet.common.identity import (  # noqa: E402
    DeviceRef, NodeKey,
)

RP_UI = os.path.join(ROOT, "endernet_rp", "ui")


def _ui_path(name):
    """界面文件名 → 路径；找不到返回 None。

    界面按分组放在 `ui/endernet/<分组>/` 下，文件名全仓唯一，所以按文件名找。
    """
    for directory, _dirnames, filenames in os.walk(os.path.join(RP_UI, "endernet")):
        if name in filenames:
            return os.path.join(directory, name)
    return None


def _load_ui(name):
    with open(_ui_path(name), encoding="utf-8") as handle:
        return json.load(handle)


def ui_file_of(device_id):
    """方块 id → 资源包里的界面文件名（不含分组目录，路径由 `_ui_path` 查）。

    文件名是 namespace 去掉 `endernet_`：namespace 是 `endernet_bus_item_output`，
    文件是 `bus/bus_item_output.json`。方块 id 冒号后半段就是文件名——这一条
    与 `gen_blocks` 的产物命名规则同源。
    """
    return device_id.split(":", 1)[1] + ".json"


def _declared_containers():
    """`gen_blocks.CONTAINERS` 的读数（与 `test_assets.declared_containers` 同一
    手法：从生成器派生，不另抄一份清单）。"""
    scripts_dir = os.path.join(ROOT, "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import gen_blocks
    from endernet_bp.endernet_scripts.endernet.common.materials import MACHINE_BLOCKS

    out = dict(gen_blocks.CONTAINERS)
    out.update((spec.id, (spec.screen, spec.slots)) for spec in MACHINE_BLOCKS)
    return out


class FakeEvents(object):
    """`tooldelta.events` 的替身：只要那一个 `CustomS2CEvent` 基类。

    **`unmarshal` 必须有**：`testsupport.FakeEventsModule` 只给同步通道用
    （它有 `send` 没有 `unmarshal`），而身份事件两侧都要能走。
    """

    def __init__(self):
        outer = self
        self.sent = []

        class CustomS2CEvent(object):
            name = "fake_s2c"

            def __init__(self, payload=None):
                self.payload = payload if isinstance(payload, dict) else {}

            def marshal(self):
                return self.payload

            @classmethod
            def unmarshal(cls, data):
                return cls(data)

            def send(self, target_id):
                outer.sent.append((target_id, self.payload))

        self.CustomS2CEvent = CustomS2CEvent


class TestRegistration(unittest.TestCase):
    def test_every_panel_registers_under_the_definition_table_key(self):
        """注册键必须与 `CONTAINER_SCREENS` 的值逐字相同。

        这是两侧唯一的握手串：服务端按方块查表推身份，客户端按自己的
        `_screen_key` 认领。对不上的症状是「屏挂上了，但永远认不到身份」，
        界面上看不出任何异常。
        """
        for device_id, panel_cls in device_panels.PROXY_PANELS:
            self.assertIn(device_id, CONTAINER_SCREENS)
            self.assertEqual(panel_cls._screen_key, CONTAINER_SCREENS[device_id])
            self.assertIn((panel_cls._screen_key, True), REGISTERED)

    def test_device_panels_are_registered_as_proxies(self):
        for _, panel_cls in device_panels.PROXY_PANELS:
            self.assertTrue(getattr(panel_cls, "_td_is_proxy", None))

    def test_terminal_screens_are_not_proxies(self):
        """两条路不能混：终端屏是自有屏（`PushUI` 推），设备屏是代理（引擎开）。
        旗标反了的话，终端右键会去查一张 `_screen_cls` 为 `None` 的屏——
        直接抛异常。"""
        from testsupport import registered_device_screens as register_screens
        self.assertTrue(all(not getattr(cls, "_td_is_proxy", False)
                            for cls in register_screens()[:2]))

    def test_register_screens_includes_every_device_panel(self):
        from testsupport import registered_device_screens as register_screens
        registered = register_screens()
        for _, panel_cls in device_panels.PROXY_PANELS:
            self.assertIn(panel_cls, registered)


def _settings_controls(device_id):
    """展开公共按钮继承后，取得设置窗的实际相对控件路径。"""
    from ui_terminal_templates import UiControls

    data = _load_ui(ui_file_of(device_id))
    if data.get("settings_window") is None:
        return None
    return UiControls().paths(data["namespace"] + ".settings_window")


class TestPortConfigPanels(unittest.TestCase):
    """两台物品口的配置接线（11-07）。

    守的是**「哪台有哪些控件」这件事有两份描述**：Python 的类属性与界面的
    JSON。两处对不上时界面不会报错——只是那一下点了没反应，或者开关拨了
    没人读。因此这里把它们对起来。
    """

    OUTPUT = device_panels.BusItemOutputPanel
    INPUT = device_panels.BusItemInputPanel

    def test_each_port_declares_only_the_controls_its_interface_has(self):
        # 取货口有缓存开关、没有过滤模式；存货口正好相反。
        self.assertIsNotNone(self.OUTPUT.CACHE_SWITCH)
        self.assertIsNone(self.OUTPUT.MODE_BUTTON)
        self.assertIsNone(self.OUTPUT.MODE_ICON)
        self.assertIsNone(self.OUTPUT.MODE_TEXT)
        self.assertIsNone(self.INPUT.CACHE_SWITCH)
        self.assertIsNotNone(self.INPUT.MODE_BUTTON)
        self.assertIsNotNone(self.INPUT.MODE_ICON)
        self.assertIsNotNone(self.INPUT.MODE_TEXT)

    def test_each_port_has_exactly_one_way_to_open_the_filter_list(self):
        """两条路（主面板／设置窗）**各用其中一条**。

        两条都填会让 `_ensure_controls` 与 `_wire_settings` 各接一次回调、
        后接的那次盖掉前面——表现是「点其中一个按钮没反应」。
        """
        self.assertIsNotNone(self.OUTPUT.FILTER_BUTTON_MAIN)
        self.assertIsNone(self.OUTPUT.FILTER_BUTTON_SETTINGS)
        self.assertIsNone(self.INPUT.FILTER_BUTTON_MAIN)
        self.assertIsNotNone(self.INPUT.FILTER_BUTTON_SETTINGS)

    def test_only_the_output_port_draws_a_summary(self):
        """存货口的 `content` 里没有 `item_set_panel`——那是界面的差异，
        不是漏接。填 `True` 只会让每次开屏多记一条 missing。"""
        self.assertTrue(self.OUTPUT.HAS_SUMMARY)
        self.assertFalse(self.INPUT.HAS_SUMMARY)

    def test_the_settings_definition_names_this_panel_s_own_json(self):
        for device_id, panel_cls in (
            ("endernet:bus_item_output", self.OUTPUT),
            ("endernet:bus_item_input", self.INPUT),
        ):
            self.assertEqual(
                panel_cls.SETTINGS_DEFINITION,
                "endernet_" + ui_file_of(device_id)[:-5] + ".settings_window",
            )
        # 取货口与存货口各是各的文件，串了就会去开另一台的设置窗。
        self.assertNotEqual(self.OUTPUT.SETTINGS_DEFINITION,
                            self.INPUT.SETTINGS_DEFINITION)

    def test_every_declared_control_name_exists_in_the_interface_json(self):
        """**Python 里的控件名必须能在 JSON 里找到。**

        找不到时 `_settings_control` 会记一条 missing 并跳过——界面不报错，
        只是那个开关永远画不出权威值。这条用例把那份沉默变成一次红灯。
        """
        for device_id, panel_cls in (
            ("endernet:bus_item_output", self.OUTPUT),
            ("endernet:bus_item_input", self.INPUT),
        ):
            controls = _settings_controls(device_id)
            self.assertIsNotNone(controls, "%s 没有 settings_window 模板" % (device_id,))
            declared = [
                ("SETTINGS_CACHE_SWITCH", panel_cls.CACHE_SWITCH),
                ("MODE_BUTTON", panel_cls.MODE_BUTTON),
                ("MODE_ICON", panel_cls.MODE_ICON),
                ("MODE_TEXT", panel_cls.MODE_TEXT),
                ("FILTER_BUTTON_SETTINGS", panel_cls.FILTER_BUTTON_SETTINGS),
            ]
            for label, name in declared:
                if name is None:
                    continue
                self.assertIn(
                    name, controls,
                    "%s 的 %s=%r 在界面 JSON 里找不到" % (device_id, label, name))

    def test_settings_window_is_mounted_once_and_starts_hidden(self):
        for device_id in ("endernet:bus_item_output", "endernet:bus_item_input"):
            nodes = _load_ui(ui_file_of(device_id))["content"]["controls"]
            windows = [v for node in nodes for k, v in node.items() if ".settings_window" in k]
            self.assertEqual(len(windows), 1)
            self.assertFalse(windows[0]["visible"])

    def test_summary_label_uses_display_name_and_truncates_long_names(self):
        from endernet_bp.endernet_scripts.endernet.client.ui.devices import (
            port_config_model,
            port_panel,
        )

        with mock.patch.object(port_panel.stack_size, "display_name", return_value="草方块"):
            self.assertEqual(
                port_panel._format_summary_text("minecraft:grass_block", "minecraft:grass_block"),
                "草方块",
            )
        with mock.patch.object(port_panel.stack_size, "display_name", return_value="超级非常长的模组自定义设备名称"):
            short = port_panel._format_summary_text("mod:long_item", "mod:long_item", max_units=16)
            self.assertTrue(short.endswith(".."), short)
            self.assertLessEqual(len(short), 10)
        self.assertEqual(
            port_panel._format_summary_text(port_config_model.BARRIER_ITEM, "未设定物品"),
            "未设定物品",
        )
        self.assertEqual(
            port_panel._format_summary_text("minecraft:stone", "已设定 3 项"),
            "已设定 3 项",
        )

    def test_port_visual_bindings_have_safe_defaults_and_reflect_state(self):
        out_panel = self.OUTPUT("probe.main", FakeScreen())
        self.assertFalse(out_panel.port_facing_connected())
        self.assertTrue(out_panel.port_facing_disconnected())
        self.assertTrue(out_panel.port_cache_enabled())
        self.assertFalse(out_panel.port_cache_disabled())
        self.assertTrue(out_panel.port_conduit_idle())
        self.assertEqual(out_panel.port_filter_count(), "--")

        in_panel = self.INPUT("probe.main", FakeScreen())
        self.assertFalse(in_panel.port_is_whitelist())
        self.assertTrue(in_panel.port_is_blacklist())
        self.assertEqual(in_panel.port_mode_title(), "过滤：黑名单")
        self.assertEqual(in_panel.port_filter_detail(), "黑白名单独立保存")


class TestPortConfigPanelLifecycle(unittest.TestCase):
    """屏的模型装配与「没有控件也不炸」。"""

    def setUp(self):
        self.patcher = mock.patch.object(proxy_panel, "NetworkClient", _FakeClient)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)
        client_identity.latch().clear()
        self.addCleanup(client_identity.latch().clear)
        self.ref = DeviceRef(NodeKey(0, 4, 5, 6), 2)

    def panel(self, cls=None):
        cls = cls or device_panels.BusItemOutputPanel
        return cls("probe.main", FakeScreen())

    def offer(self, cls):
        return client_identity.latch().offer(
            device_identity.identity_payload(cls._screen_key, self.ref, 0))

    def test_the_config_model_is_built_on_adopt_and_dropped_on_release(self):
        self.offer(device_panels.BusItemOutputPanel)
        panel = self.panel()
        panel.OnCreate()
        self.assertIsNotNone(panel.port_config)
        self.assertIs(panel.stock.client, panel.client)
        self.assertIsNone(panel.port_config.device_id)   # 还没收到推送
        panel.OnDestroy()
        self.assertIsNone(panel.port_config)
        self.assertIsNone(panel.stock)

    def test_template_panel_omits_buffer_summary_display(self):
        cls = device_panels.BusTemplatePanel
        self.assertFalse(hasattr(cls, "buffer_summary"))
        ui_path = os.path.join(
            os.path.dirname(os.path.dirname(__file__)),
            "endernet_rp", "ui", "endernet", "bus", "bus_template_io.json",
        )
        with open(ui_path, "r", encoding="utf-8") as handle:
            ui_text = handle.read()
        self.assertNotIn("buffer_summary", ui_text)
        self.assertNotIn("#EnderNetTemplatePort.buffer_summary", ui_text)

    def test_active_port_network_picker_receives_snapshot_and_live_removals(self):
        from test_select_item_window import Screen, ItemStub as SearchItem
        from endernet_bp.endernet_scripts.endernet.client.ui.windows import select_item
        from endernet_bp.endernet_scripts.endernet.common.resources.key import ResourceKey

        for cls, role in ((device_panels.BusItemOutputPanel, "output"),
                          (device_panels.BusItemInputPanel, "input")):
            with self.subTest(panel=cls.__name__):
                panel = self.panel(cls)
                controls = Screen()
                panel._vars = controls._vars
                panel._activated = True
                for name in ("GetBaseUIControl", "GetElement", "DynaBinding", "DynaBindingCollection",
                             "DynaUnbinding", "DynaUnbindingCollection"):
                    setattr(panel, name, getattr(controls, name))
                client = NetworkClient(port=_RecordingPort())
                panel._attach_models(self.ref, client)
                panel.client = client
                self.addCleanup(panel.OnDestroy)

                def feed(message):
                    self.assertTrue(client.receive(protocol.SyncEnvelope(
                        message, "picker-session", "network", "epoch").to_dict()))

                feed(protocol.SessionReady(1, 1))
                config = {"enabled": True, "direction": "both", "filter_mode": "whitelist",
                          "filter": [], "supply_slots": [], "limit": 0, "cache_enabled": False}
                feed(protocol.PortConfigMessage(cls.DEVICE_ID, self.ref.generation,
                                                role, config, 9, filter_modes=["whitelist"]))
                panel._edit_filter()
                window = panel.draft[0]
                with mock.patch.object(select_item, "get_catalog", return_value=None), \
                        mock.patch.object(select_item, "Item", SearchItem):
                    window.add()
                    picker = window.picker
                    picker._set_source("network")
                    self.assertEqual(picker.visible_ids, [])
                    stone = ResourceKey.item("minecraft:stone")
                    # Different aux values still represent one selectable identifier.
                    records = ((stone, 20, 0, False),
                               (ResourceKey.item("minecraft:stone", 1), 4, 0, False),
                               (ResourceKey.item("minecraft:apple"), 0, 0, True))
                    feed(protocol.SnapshotBegin("stock", 1, len(records)))
                    feed(protocol.SnapshotChunk("stock", 0, records))
                    feed(protocol.SnapshotEnd("stock", 1))
                    panel._tick_stock()
                    self.assertEqual(picker.visible_ids, ["minecraft:stone"])
                    picker.on_search({"Text": "stone"})
                    feed(protocol.ItemDelta("remove", 0, 1, 1, 2, (),
                                            (stone, records[1][0])))
                    panel._tick_stock()
                    self.assertEqual(picker.query, "stone")
                    self.assertEqual(picker.visible_ids, [])
                    window.close()

    def test_a_tick_without_controls_degrades_instead_of_raising(self):
        """控件取不到（路径解析失败、这台设备的界面里没有那一格）时，
        `OnTicking` **不许抛**——引擎每帧调用它，抛出会刷屏并跳过本帧剩下的事。

        取不到的名字要被记下来（`missing`），否则「开关永远画不出权威值」
        在诊断里也看不见。
        """
        self.offer(device_panels.BusItemOutputPanel)
        panel = self.panel()
        panel.OnCreate()
        panel.client.establish()
        panel.OnTicking()
        panel.OnTicking()
        self.assertIsInstance(panel.diagnostics()["port_failures"], dict)
        # FakeScreen 没有控件树，因此取不到主面板那几个。
        self.assertTrue(panel.diagnostics()["port_missing"])

    def test_stock_rule_window_on_all_four_active_ports(self):
        from test_number_set_window import NumberScreen
        from endernet_bp.endernet_scripts.endernet.client.ui.devices import stock_rules

        for cls, role in ((device_panels.BusItemOutputPanel, "output"),
                          (device_panels.BusItemInputPanel, "intake"),
                          (device_panels.BusFluidInputPanel, "intake"),
                          (device_panels.BusFluidOutputPanel, "output")):
            with self.subTest(device=cls.DEVICE_ID):
                panel = self.panel(cls)
                controls = NumberScreen()
                panel._vars = controls._vars
                panel._activated = True
                panel.GetElement = controls.GetElement
                panel.GetBaseUIControl = controls.GetBaseUIControl
                panel.client = client = _FakeClient()
                panel._attach_models(self.ref, client)
                client.establish()
                config = dict(enabled=True, direction="both", filter_mode="whitelist",
                              filter=[], supply_slots=[], limit=0, cache_enabled=False)
                client.deliver(client.session_id, protocol.PortConfigMessage(
                    cls.DEVICE_ID, self.ref.generation, role, config, 9, filter_modes=["whitelist"]))
                callbacks = {name: cb for (flag, name), cb in panel.screen.bindings.items()}
                prefix = stock_rules.PREFIX
                callbacks[prefix + "open"]()
                window = panel._rule_window()
                self.assertTrue(window.root.visible)
                self.assertEqual(panel.stock_rule_summary(), "0 / 16")
                is_fluid = cls.RESOURCE_KIND == "fluid"
                picker = "show_select_fluid_window" if is_fluid else "show_select_item_window"
                name = "minecraft:water" if is_fluid else "minecraft:stone"
                other = "minecraft:lava" if is_fluid else "minecraft:dirt"
                click = {"#collection_index": 0}

                def accept():
                    action, args, rid = client.commands[-1]
                    self.assertEqual(action, "port_configure")
                    self.assertEqual(list(args["config"]), ["stock_rules"])
                    config.update(args["config"])
                    client.results.append(mock.Mock(result=dict(request_id=rid, payload=dict(config=config))))
                    panel._drain_receipts()

                with mock.patch.object(stock_rules, picker) as show:
                    window.add()
                    show.call_args[0][2](name)
                    panel._number_set_window().close()
                    self.assertEqual(client.commands, [])
                    window.add()
                    show.call_args[0][2](name)
                    number = panel._number_set_window()
                    number.editor.SetText("100")
                    number._confirm()
                    self.assertFalse(panel.stock_rule_can_add())
                    callbacks[prefix + "delete"](click)
                    self.assertEqual(len(client.commands), 1)
                    accept()
                    self.assertEqual(panel.stock_rule_threshold(0),
                                     ("%s 100 %s" % ("<" if role == "output" else ">",
                                                     "mB" if is_fluid else "个")))
                    window.add()
                    show.call_args[0][2](name)
                    self.assertIn("已有", panel.stock_rule_hint())
                    self.assertIsNone(panel._number_set_window())
                    callbacks[prefix + "replace"](click)
                    show.call_args[0][2](other)
                    accept()
                    self.assertEqual(config["stock_rules"], [{"id": other, "threshold": 100}])
                    callbacks[prefix + "edit"](click)
                    number = panel._number_set_window()
                    number.editor.SetText("0")
                    number._confirm()
                    accept()
                    self.assertEqual(config["stock_rules"][0]["threshold"], 0)
                    callbacks[prefix + "delete"](click)
                    accept()
                    self.assertEqual(config["stock_rules"], [])
                panel.OnDestroy()
                self.assertFalse(window.root.visible)
                self.assertIsNone(panel._rule_window())

    def test_stock_rules_prefabs_and_bindings(self):
        for cls in (device_panels.BusItemOutputPanel, device_panels.BusItemInputPanel,
                    device_panels.BusFluidInputPanel, device_panels.BusFluidOutputPanel):
            document = _load_ui(ui_file_of(cls.DEVICE_ID))
            settings = _settings_controls(cls.DEVICE_ID)
            self.assertIn("stock_rules_btn", settings)
            if cls is device_panels.BusFluidOutputPanel:
                self.assertIn(cls.FILTER_BUTTON_SETTINGS, settings)
            windows = {name.split("@")[0]: control for entry in document["content"]["controls"]
                       for name, control in entry.items() if name.startswith("endernet_")}
            for name in ("stock_rule_window", "number_set_window", "select_%s_window" % cls.RESOURCE_KIND):
                self.assertFalse(windows["endernet_" + name]["visible"])
            rule_layer = windows["endernet_stock_rule_window"]["layer"]
            self.assertGreater(rule_layer, 45)
            for name in ("number_set_window", "select_%s_window" % cls.RESOURCE_KIND):
                self.assertGreater(windows["endernet_" + name]["layer"], rule_layer + 10)
            panel = self.panel(cls)
            names = {name for _, name in panel.screen.bindings}
            names.update(name for _, collection, name in panel.screen.collection_bindings
                         if collection == "endernet_stock_rules")
            for name in ("open", "count", "summary", "can_add", "hint", "name", "threshold",
                         "replace", "edit", "delete", "item_id_aux", "fluid_visible", "fluid_texture"):
                self.assertIn("#EnderNetStockRules." + name, names)

    def test_destroy_hides_settings_and_closes_registered_windows(self):
        panel = self.panel()
        settings = mock.Mock()
        window = mock.Mock()
        panel.settings = settings
        panel._vars = {"_endernet_item_list_window": window}
        panel._activated = False
        panel.OnDestroy()
        settings.SetVisible.assert_called_once_with(False)
        window.close.assert_called_once_with()
        self.assertIsNone(panel.settings)

    def test_passive_picker_submits_only_selected_column_and_draws_authoritative_config(self):
        cls = device_panels.BusItemPanel
        self.offer(cls)
        panel = self.panel(cls)
        panel.OnCreate()
        self.addCleanup(panel.OnDestroy)
        panel._vars = {}
        panel._screen_node = mock.Mock()
        panel.client.establish()
        config = {"slot_items": [None] * 9, "enabled": True, "direction": "both",
                  "filter_mode": "whitelist", "filter": [], "supply_slots": [],
                  "limit": 0, "cache_enabled": True}

        def push():
            panel.client.deliver(panel.client.session_id, protocol.PortConfigMessage(
                cls.DEVICE_ID, self.ref.generation, "passive", config, 9))

        push()
        with mock.patch.object(device_panels, "show_select_item_window") as picker:
            panel.interface_select({"#collection_index": 0})
            self.assertFalse(panel.client.commands)  # 关闭而未选择
            panel.interface_select({"#collection_index": 8})
            picker.call_args.args[2]("minecraft:stone")
        self.assertTrue(panel.interface_arrow(8))
        self.assertEqual(panel.client.commands[-1][1]["config"],
                         {"slot_item": {"slot": 8, "item_id": "minecraft:stone"}})
        config["slot_items"] = [None] * 8 + ["minecraft:stone"]
        push()
        self.assertTrue(panel.interface_has_item(8))
        self.assertTrue(panel.interface_arrow(0))
        self.assertEqual(panel._screen_node.UpdateScreen.call_count, 2)
        panel.port_config.settle(panel.client.commands[-1][2], config)
        panel.interface_select({"#collection_index": 8})
        self.assertEqual(panel.client.commands[-1][1]["config"],
                         {"slot_item": {"slot": 8, "item_id": None}})

    def test_a_config_push_reaches_the_model_and_a_stale_one_does_not(self):
        self.offer(device_panels.BusItemOutputPanel)
        panel = self.panel()
        panel.OnCreate()
        panel.client.establish()
        session = panel.client.session_id
        panel.client.deliver(session, protocol.PortConfigMessage(
            "endernet:bus_item_output", self.ref.generation, "output",
            {"enabled": True, "direction": "both", "filter_mode": "whitelist",
             "filter": [], "supply_slots": [], "limit": 0, "cache_enabled": False},
            9, filter_modes=["whitelist"]))
        self.assertFalse(panel.port_config.cache_enabled())
        # 旧代次的推送一律丢掉：拆掉又在原地放一台时，界面不能画上一台的配置。
        panel.client.deliver(session, protocol.PortConfigMessage(
            "endernet:bus_item_output", self.ref.generation + 1, "output",
            {"enabled": True, "direction": "both", "filter_mode": "whitelist",
             "filter": [], "supply_slots": [], "limit": 0, "cache_enabled": True},
            9, filter_modes=["whitelist"]))
        self.assertFalse(panel.port_config.cache_enabled())
        self.assertEqual(panel.port_config.stats["stale"], 1)


class TestModeButtonStateVisuals(unittest.TestCase):
    def panel(self):
        from endernet_bp.endernet_scripts.endernet.client.ui.shared.button_utils import (
            button_content_paths,
        )
        panel = object.__new__(device_panels.BusItemInputPanel)
        panel.controls = {"mode_icons": {}, "mode_icon_uv": {}}
        panel.failures = {"errors": 0}
        panel.port_config = mock.Mock()
        panel.port_config.mode_visual.return_value = ((0.0, 0.0), (16.0, 16.0), "白名单")
        paths = [panel.MODE_BUTTON + "/" + suffix
                 for suffix in button_content_paths("icon")]
        return panel, paths

    def test_mode_uv_updates_all_states_and_keeps_unchanged_icons_cached(self):
        panel, paths = self.panel()
        icons = dict((path, mock.Mock()) for path in paths)
        panel._settings_control = mock.Mock(side_effect=icons.get)
        panel._refresh_mode()
        for icon in icons.values():
            icon.asImage().SetUV.assert_called_once_with((0.0, 0.0), (16.0, 16.0))
        panel._refresh_mode()
        for icon in icons.values():
            self.assertEqual(icon.asImage().SetUV.call_count, 1)
        panel.port_config.mode_visual.return_value = ((16.0, 0.0), (16.0, 16.0), "黑名单")
        panel._refresh_mode()
        for icon in icons.values():
            self.assertEqual(icon.asImage().SetUV.call_count, 2)
            icon.asImage().SetUV.assert_called_with((16.0, 0.0), (16.0, 16.0))

    def test_a_late_state_icon_is_found_and_drawn_by_the_next_tick(self):
        panel, paths = self.panel()
        icons = dict((path, mock.Mock()) for path in paths[:-1])
        panel._settings_control = mock.Mock(side_effect=icons.get)
        panel._refresh_mode()
        self.assertNotIn(paths[-1], panel.controls["mode_icons"])
        icons[paths[-1]] = mock.Mock()
        panel._ensure_controls = mock.Mock()
        panel._drain_receipts = mock.Mock()
        panel._watch_filter_window = mock.Mock()
        panel._poll_switch = mock.Mock()
        panel._tick_extra()
        self.assertIs(panel.controls["mode_icons"][paths[-1]], icons[paths[-1]])
        for icon in icons.values():
            icon.asImage().SetUV.assert_called_once_with((0.0, 0.0), (16.0, 16.0))

    def test_uv_failure_retries_that_state_without_rewriting_successful_siblings(self):
        panel, paths = self.panel()
        icons = dict((path, mock.Mock()) for path in paths)
        panel._settings_control = mock.Mock(side_effect=icons.get)
        icons[paths[1]].asImage().SetUV.side_effect = RuntimeError("not ready")
        panel._refresh_mode()
        self.assertNotIn(paths[1], panel.controls["mode_icon_uv"])
        icons[paths[1]].asImage().SetUV.side_effect = None
        panel._refresh_mode()
        self.assertIn(paths[1], panel.controls["mode_icon_uv"])
        self.assertEqual(icons[paths[0]].asImage().SetUV.call_count, 1)
        self.assertEqual(icons[paths[1]].asImage().SetUV.call_count, 2)

    def test_list_uv_from_model_is_coerced_to_float_tuple_and_flushes_screen(self):
        panel, paths = self.panel()
        panel.port_config.mode_visual.return_value = ([16, 0], (16, 16), "黑名单")
        icons = dict((path, mock.Mock()) for path in paths)
        panel._settings_control = mock.Mock(side_effect=icons.get)
        panel._flush_screen = mock.Mock()
        panel._refresh_mode()
        for icon in icons.values():
            args = icon.asImage().SetUV.call_args.args
            self.assertEqual(args, ((16.0, 0.0), (16.0, 16.0)))
            self.assertIsInstance(args[0], tuple)
            self.assertIsInstance(args[1], tuple)
        panel._flush_screen.assert_called_once()


class TestItemPickerSearch(unittest.TestCase):
    def test_port_search_binding_filters_localized_item_names(self):
        from endernet_bp.endernet_scripts.endernet.client.ui.windows import select_item as select_item_window
        from test_select_item_window import ItemStub as SearchItem

        for panel_cls in (device_panels.BusItemInputPanel, device_panels.BusItemOutputPanel):
            with self.subTest(panel=panel_cls.__name__):
                engine = FakeScreen()
                panel = panel_cls("probe.main", engine)
                panel._activated = True
                panel._vars = {}
                # 仅构造选择器数据模型；事件仍通过实际设备屏生成的绑定入口派发。
                picker = select_item_window.SelectItemWindow.__new__(
                    select_item_window.SelectItemWindow)
                picker.screen = panel
                picker.closed = False
                picker.source = "all"
                picker.query = ""
                picker.search_names = {}
                picker.visible_ids = []
                picker.catalog = types.SimpleNamespace(
                    item_ids=["test:item_%02d" % i for i in range(55)] + ["minecraft:stone"])
                panel._vars[picker.WINDOW_ATTRIBUTE] = picker
                key = (BinderStub.BF_EditChanged, picker.SEARCH_BINDING)
                self.assertIn(key, engine.bindings)
                callback = engine.bindings[key]
                with mock.patch.object(select_item_window, "Item", SearchItem):
                    picker.refresh()
                    self.assertEqual(len(picker.visible_ids), 40)
                    # 名称命中，ID 不含关键字；目标位于最初 40 项之外。
                    for text in ("  石头  ", "石头".encode("utf-8")):
                        callback({"Text": text})
                        self.assertEqual(picker.visible_ids, ["minecraft:stone"])
                        self.assertTrue(picker.has_item(0))
                        self.assertFalse(picker.has_item(1))
                        self.assertEqual(picker.get_item_id_aux(0), 1234)
                    callback({"Text": "不存在"})
                    self.assertEqual(picker.visible_ids, [])
                    callback({"Text": ""})
                    self.assertEqual(len(picker.visible_ids), 40)
                    del panel._vars[picker.WINDOW_ATTRIBUTE]
                    callback({"Text": "石头"})
                    self.assertEqual(picker.query, "")


class TestContainerScreenTable(unittest.TestCase):
    def test_keys_are_declared_containers_with_matching_screen_names(self):
        """键必须在 `gen_blocks.CONTAINERS` 里，且屏幕名逐字相同。

        表格与生成器各写一份屏幕名是**唯一的第二事实来源**，而它俩一旦漂移，
        方块声明的容器屏幕与脚本挂的代理屏就是两张不同的屏。
        """
        declared = _declared_containers()
        for device_id, screen_name in CONTAINER_SCREENS.items():
            self.assertIn(device_id, declared)
            self.assertEqual(declared[device_id][0], screen_name)

    def test_terminal_and_container_tables_are_disjoint(self):
        self.assertFalse(set(CONTAINER_SCREENS) & set(TERMINAL_SCREENS))

    def test_panel_list_matches_the_table(self):
        self.assertEqual(
            set(device_id for device_id, _ in device_panels.PROXY_PANELS),
            set(CONTAINER_SCREENS),
        )

    def test_every_existing_container_has_a_status_panel(self):
        self.assertEqual(set(_declared_containers()), set(CONTAINER_SCREENS))


class TestStatusBindings(unittest.TestCase):
    """十一条状态绑定必须**在类体里**、且 `status is None` 时给安全值。"""

    def panel(self, panel_cls=None):
        panel_cls = panel_cls or device_panels.BusItemOutputPanel
        return panel_cls("probe.main", FakeScreen())

    def declared(self):
        """`_Base` 上真正带标记的绑定集合：`{(旗标, 绑定名), ...}`。"""
        return set(
            (func.binding_flags, func.binding_name)
            for func in td_screen_attrs(device_panels.BusItemOutputPanel).values()
        )

    def test_the_ten_always_registered_bindings_are_on_the_class_body(self):
        declared = self.declared()
        expected = (
            (device_status.TEXT_BINDING, BinderStub.BF_BindString),
            (device_status.VISIBLE_BINDING, BinderStub.BF_BindBool),
            (device_status.ICON_BINDING, BinderStub.BF_BindString),
            (device_status.MASTER_TEXT_BINDING, BinderStub.BF_BindString),
            (device_status.MASTER_ICON_BINDING, BinderStub.BF_BindString),
            (device_status.NET_TEXT_BINDING, BinderStub.BF_BindString),
            (device_status.NET_ICON_BINDING, BinderStub.BF_BindString),
            (device_status.ENERGY_TEXT_BINDING, BinderStub.BF_BindString),
            (device_status.ENERGY_ICON_BINDING, BinderStub.BF_BindString),
            (device_status.POPUP_VISIBLE_BINDING, BinderStub.BF_BindBool),
            (device_status.OPEN_BINDING, BinderStub.BF_ButtonClickUp),
            (device_status.CLOSE_BINDING, BinderStub.BF_ButtonClickUp),
        )
        for name, flag in expected:
            self.assertIn((flag, name), declared, name)

    def test_the_color_binding_follows_the_engine_flag(self):
        """`BF_BindColor` 取不到时**不注册这一条**（颜色退回模板静态值），
        取得到时必须注册——11-13 已在真机上确认本引擎有这个旗标。

        **两支都要留**：11-06 起离线替身也带上了这个旗标（工厂终端的三色
        背景要用它），因此本地走的是下面那一支；而上面那一支押的是
        「换一个没有这个旗标的引擎时，客户端半边照样起得来」，那是
        `device_status_bindings.COLOR_BINDING_FLAG` 存在的全部理由。
        """
        declared = self.declared()
        if device_status_bindings.COLOR_BINDING_FLAG is None:
            self.assertFalse(
                any(name == device_status.COLOR_BINDING for _, name in declared))
        else:
            self.assertIn((device_status_bindings.COLOR_BINDING_FLAG,
                           device_status.COLOR_BINDING), declared)

    def test_safe_values_before_a_session_exists(self):
        """绑定比 `OnCreate` 早生效：没有状态时**不显示**，而不是先糊一个
        红色的「离线」——那是方向错误的结论，玩家会去查一个不存在的故障。"""
        panel = self.panel()
        self.assertIsNone(panel.status)
        self.assertEqual(panel.device_status_text(), "")
        self.assertFalse(panel.device_status_visible())
        self.assertEqual(panel.device_status_icon(), device_status.ICON_OFFLINE)
        self.assertEqual(panel.device_status_master_text(),
                         device_status.MASTER_ROW_MISSING)
        self.assertEqual(panel.device_status_net_text(),
                         device_status.NET_ROW_UNKNOWN)
        self.assertFalse(panel.device_status_popup_visible())
        # 点击类回调在没会话时必须安静：抛出去会一路回到引擎。
        self.assertIsNone(panel.OnDeviceStatusClick())
        self.assertIsNone(panel.OnDeviceStatusClose())


class TestIdentityLatch(unittest.TestCase):
    def setUp(self):
        self.ref = DeviceRef(NodeKey(0, 1, 2, 3), 7)
        self.latch = client_identity.DeviceIdentityLatch()

    def payload(self, key="endernet_bus_item_output.main", ref=None):
        return device_identity.identity_payload(
            key, ref if ref is not None else self.ref, 0)

    def test_offer_then_take_consumes_the_entry(self):
        self.assertTrue(self.latch.offer(self.payload()))
        self.assertEqual(self.latch.take("endernet_bus_item_output.main"),
                         (self.ref, 0))
        # **取出即消费**：留着它，下一次开屏会认到一台可能已被拆掉的设备。
        self.assertIsNone(self.latch.take("endernet_bus_item_output.main"))
        # **空手而归不计数**：屏每帧来问一次，数它只会让诊断里出现一个
        # 「等了多久（帧）」的数，而不是「有几条身份没人接」。
        self.assertEqual(self.latch.stats["taken"], 1)

    def test_later_offer_overwrites_the_earlier_one(self):
        other = DeviceRef(NodeKey(0, 9, 9, 9), 3)
        self.latch.offer(self.payload())
        self.latch.offer(self.payload(ref=other))
        self.assertEqual(self.latch.take("endernet_bus_item_output.main"), (other, 0))
        self.assertEqual(self.latch.stats["accepted"], 2)

    def test_unknown_key_takes_nothing(self):
        self.latch.offer(self.payload())
        self.assertIsNone(self.latch.take("endernet_bus_template_io.main"))
        self.assertEqual(self.latch.pending(), ("endernet_bus_item_output.main",))

    def test_malformed_payloads_are_counted_not_raised(self):
        broken = (
            {},
            None,
            [],
            {"key": "x", "dimension": 0},
            {"key": "", "device_ref": self.ref.to_dict(), "dimension": 0},
            {"key": "x", "device_ref": {"node_key": {}, "generation": 1},
             "dimension": 0},
            {"key": "x", "device_ref": self.ref.to_dict(), "dimension": -1},
            {"key": "x", "device_ref": self.ref.to_dict(), "dimension": True},
            {"key": "x", "device_ref": self.ref.to_dict(), "dimension": 0,
             "extra": 1},
        )
        for item in broken:
            self.assertFalse(self.latch.offer(item), repr(item))
        self.assertEqual(self.latch.stats["rejected"], len(broken))
        self.assertEqual(self.latch.pending(), ())

    def test_receive_never_raises_on_a_broken_event(self):
        """总线回调接到的可能是任何东西；抛出去会连累同一批里的其它消息。"""
        service = client_identity.DeviceIdentityClient(
            _NullBus(), FakeEvents(), latch=self.latch)

        class _Whatever(object):
            payload = "not-a-dict"

        self.assertFalse(service.receive(_Whatever()))
        self.assertEqual(self.latch.stats["rejected"], 1)

    def test_clear_and_diagnostics(self):
        self.latch.offer(self.payload())
        self.assertEqual(self.latch.pending(), ("endernet_bus_item_output.main",))
        self.latch.clear()
        self.assertEqual(self.latch.pending(), ())
        report = self.latch.diagnostics()
        self.assertEqual(report["accepted"], 1)
        self.assertIn("pending", report)


class _NullBus(object):
    """只记注册与注销，不需要真的引擎总线。"""

    def __init__(self):
        self.handles = []

    def ListenEvent(self, event_cls, priority=0):
        def decorate(func):
            self.handles.append((event_cls, func, priority))
            return func
        return decorate

    def RemoveEventListener(self, event_cls, func, priority=0):
        self.handles.remove((event_cls, func, priority))


class TestIdentityChannel(unittest.TestCase):
    """两侧的事件类必须同名，载荷必须能原样往返。

    事件名拼错在真机上只表现为「什么都不发生」——没有回包、没有报错、
    屏就是认不到身份。
    """

    def test_both_sides_use_the_same_event_name(self):
        events = FakeEvents()
        (client_cls,) = device_identity.build_event_classes(events)
        self.assertEqual(client_cls.name, protocol.DEVICE_IDENTITY_CHANNEL_S2C)

    def test_payload_round_trips_through_the_wire(self):
        ref = DeviceRef(NodeKey(2, 10, 20, 30), 5)
        events = FakeEvents()
        payload = device_identity.identity_payload("some_ui.main", ref, 2)
        (event_cls,) = device_identity.build_event_classes(events)
        event = event_cls(payload)
        self.assertEqual(event.marshal(), payload)
        restored = event_cls.unmarshal(event.marshal())
        self.assertEqual(device_identity.parse_identity(restored.payload),
                         ("some_ui.main", ref, 2))

    def test_identity_payload_rejects_a_non_device_ref(self):
        with self.assertRaises(TypeError):
            device_identity.identity_payload("x", "not-a-ref", 0)

    def test_shared_classes_are_one_object_per_events_module(self):
        """同一份 `events` 模块只建一份类。

        每新建一个类就是引擎侧的一次新注册，而同名处理器会被后者覆盖，
        结果是**先注册的那个收不到任何消息**。
        """
        events = FakeEvents()
        first = client_identity.shared_event_classes(events)
        second = client_identity.shared_event_classes(events)
        self.assertIs(first, second)

    def test_the_listener_registers_once_and_unregisters_cleanly(self):
        bus = _NullBus()
        service = client_identity.DeviceIdentityClient(bus, FakeEvents())
        self.assertEqual(service.start(), 1)
        self.assertTrue(service.listening())
        # 重复注册被拒：再挂一次就是同一条消息被处理两遍。
        self.assertEqual(service.start(), 0)
        self.assertEqual(len(bus.handles), 1)
        self.assertEqual(service.stop(), 1)
        self.assertFalse(service.listening())
        self.assertEqual(bus.handles, [])


class _FakePort(object):
    def __init__(self):
        self.listeners = []
        self.unlistens = 0

    def listen(self, handler, priority=0):
        self.listeners.append(handler)
        return 1

    def unlisten(self):
        self.unlistens += 1
        return len(self.listeners)

    def send(self, payload):
        return True


class _FakeClient(object):
    """`NetworkClient` 的替身：只回答屏真正问的那几个问题。

    `opens` 记下每次开会话的 `(device_ref, dimension)`；`establish()`
    模拟服务端回 `session_ready`。
    """

    def __init__(self, view_kind=protocol.VIEW_ITEM):
        self.view_kind = view_kind
        self.port = _FakePort()
        self.session_id = ""
        self.handlers = []
        self.opens = []
        self.keepalives = 0
        self.closes = 0
        #: 11-07 起设备屏会发配置命令并排水，因此替身要回答这两条。
        self.commands = []
        self.results = []
        self.requests = 0

    def send_command(self, action, **kwargs):
        self.requests += 1
        request_id = "c%d" % (self.requests,)
        self.commands.append((action, kwargs, request_id))
        return request_id

    def take_events(self):
        return []

    def take_command_results(self, limit=None):
        taken = self.results
        self.results = []
        return taken

    def deliver(self, session_id, message):
        """把一条 S2C 消息喂给所有回调（照 `NetworkClient.receive` 的做法）。"""

        class _Envelope(object):
            def __init__(self, session_id):
                self.session_id = session_id

        for handler in list(self.handlers):
            handler(_Envelope(session_id), message)

    def listen(self, handler):
        return 1

    def receive(self, value):
        return value

    def on_message(self, handler):
        self.handlers.append(handler)
        return len(self.handlers)

    def clear_handlers(self):
        count = len(self.handlers)
        self.handlers = []
        return count

    def open_session(self, device_ref, dimension):
        self.opens.append((device_ref, dimension))
        return "req-%d" % len(self.opens)

    def establish(self):
        self.session_id = "s-%d" % len(self.opens)

    def has_session(self):
        return bool(self.session_id)

    def keepalive(self):
        if not self.session_id:
            raise ValueError("还没有会话，不能保活")
        self.keepalives += 1
        return "k"

    def close_session(self):
        self.closes += 1
        self.session_id = ""

    def diagnostics(self):
        return {"session_id": self.session_id}


class TestProxyPanelLifecycle(unittest.TestCase):
    """屏的会话生命周期。这里守的是**屏会不会卡死**，不是状态栏好不好看。

    `_adopt` 一跑，`self.client` 就不再是 `None`，而认领身份的那条支路只在
    `self.client is None` 时才走。于是「开出去了但一直没建起来」如果被当成
    「还在等回包」，屏就永远回不到认领那一支——**下一次右键推来的身份也没人接**。
    """

    def setUp(self):
        self.patcher = mock.patch.object(proxy_panel, "NetworkClient", _FakeClient)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)
        # 进程级的兜底 latch 在测试之间是同一只，用例之间要清干净，
        # 否则上一条用例留下的身份会被下一条认领走。
        client_identity.latch().clear()
        self.addCleanup(client_identity.latch().clear)
        self.ref = DeviceRef(NodeKey(0, 4, 5, 6), 2)

    def offer(self):
        return client_identity.latch().offer(
            device_identity.identity_payload(
                device_panels.BusItemOutputPanel._screen_key, self.ref, 0))

    def panel(self):
        return device_panels.BusItemOutputPanel("probe.main", FakeScreen())

    def tick(self, panel, times):
        for _ in range(times):
            panel.OnTicking()

    def test_a_refused_open_does_not_wedge_the_panel(self):
        self.offer()
        panel = self.panel()
        panel.OnCreate()
        client = panel.client
        self.assertEqual(len(client.opens), 1)
        # 服务端拒了（设备不在网上 / 没有主控）：客户端丢掉会话，会话号仍是空。
        client.session_id = ""
        self.tick(panel, proxy_panel.SESSION_OPEN_GRACE_FRAMES + 1)
        self.assertIsNone(panel.client, "被拒之后必须收摊，否则屏再也认不到身份")
        self.assertEqual(client.port.unlistens, 1)
        self.assertEqual(client.closes, 1)
        # 收摊只断连接：状态栏一直显示离线（规格「离线时照样能打开查看原因」）。
        status = panel.status
        self.assertTrue(panel.device_status_visible())
        self.assertEqual(panel.device_status_text(), device_status.OFFLINE_TEXT)
        self.assertEqual(panel.device_status_color(), device_status.COLOR_OFFLINE)
        # **收摊之后还能被下一次右键救回来**（latch 里那条已经被取走，
        # 所以要新推一条）——这正是收摊的意义。
        self.offer()
        self.tick(panel, 1)
        self.assertIsNotNone(panel.client)
        self.assertIsNot(panel.status, status, "新身份换上新的状态模型")

    def test_an_open_popup_stays_open_after_a_refusal(self):
        """离线设备的状态框点开后不会自己关；拒绝原因出现在详情里，关屏才清。"""
        self.offer()
        panel = self.panel()
        panel.OnCreate()
        panel.status.open_popup()
        panel.client.deliver("", protocol.SyncError("req-1", protocol.Reason.MASTER_UNLOADED,
                                                    "该网络当前没有主控接管"))
        self.tick(panel, 1)
        self.assertIsNone(panel.client, "收到拒绝就收摊，不必干等超时")
        self.tick(panel, proxy_panel.SESSION_OPEN_GRACE_FRAMES * 3)
        self.assertTrue(panel.status.popup_visible())
        self.assertEqual(panel.status.master_text(), "该网络当前没有主控接管")
        self.assertEqual(panel.status.icon(), device_status.ICON_OFFLINE)
        panel.OnDestroy()
        self.assertIsNone(panel.status)

    def test_a_session_that_establishes_is_kept_and_kept_alive(self):
        self.offer()
        panel = self.panel()
        panel.OnCreate()
        panel.client.establish()
        self.tick(panel, proxy_panel.KEEPALIVE_FRAMES)
        self.assertIsNotNone(panel.client)
        self.assertEqual(panel.client.keepalives, 1)
        # 再等一个周期又是一条：保活是**周期**的，不是只发一次。
        self.tick(panel, proxy_panel.KEEPALIVE_FRAMES)
        self.assertEqual(panel.client.keepalives, 2)

    def test_a_session_lost_after_it_worked_is_released_at_once(self):
        self.offer()
        panel = self.panel()
        panel.OnCreate()
        panel.client.establish()
        self.tick(panel, 1)
        panel.client.session_id = ""      # 服务端判死 / TTL 回收
        self.tick(panel, 1)
        self.assertIsNone(panel.client)
        self.assertEqual(panel.device_status_text(), device_status.OFFLINE_TEXT,
                         "断开后改显示离线，不残留之前的结论")
        # 收摊之后 latch 是空的，屏安静地停住（不自救、也不再发包）。
        self.tick(panel, 50)
        self.assertIsNone(panel.client)

    def test_nothing_happens_before_an_identity_arrives(self):
        """身份没到就什么都不做——引擎自己会把容器格子画出来，屏不能把它搞空。"""
        panel = self.panel()
        panel.OnCreate()
        self.tick(panel, 30)
        self.assertIsNone(panel.client)
        self.assertIsNone(panel.status)
        self.assertFalse(panel.device_status_visible())

    def test_destroy_releases_everything(self):
        self.offer()
        panel = self.panel()
        panel.OnCreate()
        panel.client.establish()
        panel.OnDestroy()
        self.assertIsNone(panel.client)
        self.assertIsNone(panel.status)
        # **幂等**：重复销毁是安全的。
        panel.OnDestroy()


class TestSharedStatusHandler(unittest.TestCase):
    def test_all_device_panels_update_status_and_release_subscriptions(self):
        ref = DeviceRef(NodeKey(0, 4, 5, 6), 2)
        client_identity.latch().clear()
        self.addCleanup(client_identity.latch().clear)
        with mock.patch.object(proxy_panel, "NetworkClient", _FakeClient):
            for device_id, panel_cls in device_panels.PROXY_PANELS:
                with self.subTest(device_id=device_id):
                    client_identity.latch().offer(device_identity.identity_payload(
                        panel_cls._screen_key, ref, 0))
                    panel = panel_cls("probe.main", FakeScreen())
                    panel.OnCreate()
                    client = panel.client
                    self.assertEqual(client.opens, [(ref, 0)])
                    # 只有要选网络资源的接口面板开物品视图（内含物品与流体行），其余只看设备自己。
                    expected = (protocol.VIEW_ITEM
                                if issubclass(panel_cls, (port_panel.ItemPortPanelBase, port_panel.FluidPortPanelBase))
                                else protocol.VIEW_DEVICE)
                    self.assertEqual(client.view_kind, expected)
                    client.establish()
                    for version, online in enumerate((True, False, True)):
                        message = protocol.DeviceStatusMessage(
                            device_id, ref.generation, online,
                            "在线" if online else "离线", "ok",
                            "runnable" if online else "master_absent",
                            "运行中" if online else "主控未接管", version,
                            master_instance_id="master-1",
                            bandwidth_ok=True, power_ok=online)
                        client.deliver(client.session_id, message)
                        self.assertTrue(panel.device_status_visible())
                        self.assertEqual(panel.device_status_text(), message.state_text)
                    panel.OnDeviceStatusClick()
                    self.assertTrue(panel.device_status_popup_visible())
                    panel.OnDeviceStatusClose()
                    self.assertFalse(panel.device_status_popup_visible())
                    for _ in range(proxy_panel.KEEPALIVE_FRAMES):
                        panel.OnTicking()
                    self.assertEqual(client.keepalives, 1)
                    old_handlers = list(client.handlers)
                    panel.OnDestroy()
                    self.assertEqual(client.handlers, [])
                    self.assertEqual(client.port.unlistens, 1)
                    self.assertEqual(client.closes, 1)
                    envelope = type("Envelope", (object,), {"session_id": "s-1"})()
                    for handler in old_handlers:
                        handler(envelope, message)
                    self.assertFalse(panel.device_status_visible())
                    self.assertIsNone(panel.status)

    def test_terminals_and_proxies_inherit_the_same_status_handler(self):
        from endernet_bp.endernet_scripts.endernet.client.ui.terminal import panel as terminal_panel, crafting_panel
        shared = device_status_bindings.DeviceStatusBindingsMixin._make_status_handler
        for panel_cls in (terminal_panel.CommonTerminalPanel,
                          crafting_panel.CraftingPanel, proxy_panel.ProxyPanelBase):
            self.assertIs(panel_cls._make_status_handler, shared)


class TestClientDiagnostics(unittest.TestCase):
    def test_the_identity_counters_are_reachable_from_the_client_bootstrap(self):
        """`rejected` / `accepted` / `taken` 必须能读到。

        它们被文档称为「这条链路的第一个落点」，而落不到任何地方就等于没有：
        实机上那条链路的失败症状只是「屏什么都没显示」。
        """
        from endernet_bp.endernet_scripts.endernet.client.bootstrap import (
            ClientBootstrap,
        )
        report = ClientBootstrap().diagnostics()
        self.assertIn("device_identity", report)
        # 监听没起来时是 None，但**这个键必须在**：否则实机上无从判断
        # 「是没起监听」还是「这个版本根本没有这一项」。
        service = client_identity.get_device_identity()
        if service is None:
            self.assertIsNone(report["device_identity"])
        else:
            self.assertIn("latch", report["device_identity"])
            self.assertIn("accepted", report["device_identity"]["latch"])


class TestServerSidePush(unittest.TestCase):
    """服务端那一半：右键容器方块 → 推一条身份；空闲保活刷新会话计时。"""

    def setUp(self):
        from endernet_bp.endernet_scripts.endernet.server.adapters import (
            events as server_events,
        )
        self.module = server_events
        self.ref = DeviceRef(NodeKey(0, 1, 2, 3), 4)

    def _binder(self, known=True):
        module = self.module

        class _Record(object):
            ref = self.ref

        class _Registry(object):
            def get(self, node_key):
                return _Record() if known else None

        class _Queue(object):
            def push(self, event):
                pass

        return module.ServerEventBinder(_Queue(), None, _Registry(), None)

    def _click(self, binder, block_name):
        class _Event(object):
            blockName = block_name
            playerId = "p1"
            dimensionId = 0
            x = 1
            y = 2
            z = 3

        binder._on_block_use(_Event())

    def _capture_push(self):
        """把推身份那一步换成记一笔，返回记录表。

        `patch.object` 而不是直接赋值：直接赋值之后 `del` 会把模块属性整个
        删掉，后一个用例就 AttributeError 了（而且失败路径上更乱）。
        """
        pushed = []
        patcher = mock.patch.object(
            self.module, "send_device_identity",
            lambda player_id, payload: pushed.append((player_id, payload)) or True,
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        return pushed

    def test_container_block_use_pushes_the_authoritative_identity(self):
        binder = self._binder()
        pushed = self._capture_push()
        self._click(binder, "endernet:bus_item_output")
        self.assertEqual(len(pushed), 1)
        player_id, payload = pushed[0]
        self.assertEqual(player_id, "p1")
        self.assertEqual(payload["key"], CONTAINER_SCREENS[
            "endernet:bus_item_output"])
        self.assertEqual(payload["dimension"], 0)
        # 身份必须是**注册表里那一台的**，不是事件里报的。
        self.assertEqual(device_identity.parse_identity(payload)[1], self.ref)
        self.assertNotIn("block_use_opened", binder.counts)
        self.assertEqual(binder.counts["block_use_container"], 1)

    def test_all_container_panels_receive_their_identity(self):
        pushed = self._capture_push()
        for device_id, screen_key in CONTAINER_SCREENS.items():
            self._click(self._binder(), device_id)
            self.assertEqual(pushed[-1][1]["key"], screen_key)
            self.assertEqual(device_identity.parse_identity(pushed[-1][1])[1], self.ref)

    def test_container_push_is_not_rate_limited(self):
        """**不限速**：它幂等（客户端后写覆盖先写），不像 `PushUIRequest`
        会真的多开一个界面。限速会让「先点终端、0.2 秒内再点取货口」白丢
        一次身份。"""
        binder = self._binder()
        pushed = self._capture_push()
        for _ in range(5):
            self._click(binder, "endernet:bus_item_output")
        self.assertEqual(len(pushed), 5)

    def test_unknown_position_pushes_nothing(self):
        binder = self._binder(known=False)
        pushed = self._capture_push()
        self._click(binder, "endernet:bus_item_output")
        self.assertEqual(pushed, [])
        self.assertEqual(binder.counts["block_use_container_unknown"], 1)

    def test_send_device_identity_skips_a_missing_recipient(self):
        from endernet_bp.endernet_scripts.endernet.server.adapters.channels import (
            device_identity as server_identity,
        )
        sent = []
        self.assertFalse(server_identity.send_device_identity(
            "", {}, events_module=FakeEvents(),
            notify=lambda target, event: sent.append(target)))
        self.assertEqual(sent, [])


class TestKeepalive(unittest.TestCase):
    def test_kind_is_a_client_to_server_message(self):
        self.assertIn(protocol.MSG_KEEPALIVE, protocol.CLIENT_TO_SERVER_KINDS)
        self.assertNotIn(protocol.MSG_KEEPALIVE, protocol.SERVER_TO_CLIENT_KINDS)
        self.assertIn("keepalive", protocol.sync_message_kinds())

    def test_wire_shape_is_exactly_kind_and_request_id(self):
        message = protocol.KeepaliveMessage("r1")
        self.assertEqual(message.to_dict(),
                         {"kind": "keepalive", "request_id": "r1"})
        self.assertEqual(
            protocol.decode_sync_message(message.to_dict()).request_id, "r1")
        with self.assertRaises(ValueError):
            protocol.KeepaliveMessage.from_dict(
                {"kind": "keepalive", "request_id": "r1", "count": 1})

    def test_client_sends_only_while_it_has_a_session(self):
        port = _RecordingPort()
        client = NetworkClient(port=port)
        with self.assertRaises(ValueError):
            client.keepalive()
        client.session_id = "s1"
        client.network_id = "net"
        client.epoch = "e1"
        self.assertTrue(client.keepalive())
        sent = port.sent[-1]
        self.assertEqual(sent["session_id"], "s1")
        self.assertEqual(sent["message"]["kind"], protocol.MSG_KEEPALIVE)
        # **不记在途**：服务端不回包，记了只会涨出一条永远取不走的记录。
        self.assertEqual(client.pending_commands(), 0)

    def test_the_server_touches_the_session_and_answers_nothing(self):
        """走真的 `TerminalSyncHub.handle`：保活刷新空闲计时，且**不回包**。"""
        from endernet_bp.endernet_scripts.endernet.server.sync.sessions import (
            SessionPolicy, SessionRegistry,
        )
        from endernet_bp.endernet_scripts.endernet.server.sync.terminal import (
            TerminalSyncHub,
        )

        policy = SessionPolicy()
        registry = SessionRegistry(SessionPolicy(session_ttl_frames=10))
        # 直接种一条会话：本用例只关心保活那一步，不重跑开会话的全链路。
        # `context_of` 仍要注入——`handle` 对每条非 `session_open` 的消息都
        # 走一次复核，不给它就会在复核那一关把会话判掉。
        from endernet_bp.endernet_scripts.endernet.server.sync.sessions import (
            SessionContext,
        )
        context = SessionContext(
            player_id="p1", record_ref=self._ref(), network_id="1",
            epoch="1#1", master_instance_id=1, network_workable=True,
            player_dimension=0, player_position=(0.0, 0.0, 0.0),
        )
        hub = TerminalSyncHub(
            registry=registry, policy=policy,
            context_of=lambda player_id, ref: context,
        )
        session = registry.open(
            protocol.SyncEnvelope(
                protocol.SessionOpen("r0", context.record_ref, 0), view_kind="item"),
            context, 0)[0]
        self.assertIsNotNone(session)
        session.touch(0)
        envelope = protocol.SyncEnvelope(
            protocol.KeepaliveMessage("r1"),
            session_id=session.session_id,
            network_id=session.network_id,
            epoch=session.epoch,
            view_kind=session.view_kind,
        )
        self.assertIsNone(hub.handle(envelope, "p1", frame=9))
        self.assertEqual(session.last_seen_frame, 9)
        self.assertEqual(hub.stats["keepalives"], 1)
        # 空闲计时真的被推掉了：第 11 帧不再算过期。
        ttl_policy = registry.policy
        self.assertFalse(session.is_expired(11, ttl_policy))
        self.assertTrue(session.is_expired(21, ttl_policy))

    def _ref(self):
        from endernet_bp.endernet_scripts.endernet.common.identity import (
            DeviceRef, NodeKey,
        )
        return DeviceRef(NodeKey(0, 1, 2, 3), 1)


class _RecordingPort(object):
    """只记下发出去的字典，不需要真的引擎。"""

    def __init__(self):
        self.sent = []

    def listen(self, handler, priority=0):
        return 0

    def unlisten(self):
        return 0

    def send(self, payload):
        self.sent.append(payload)
        return True


class TestJsonContract(unittest.TestCase):
    """界面 JSON 的接线。**只验名字与位置对得上**——控件画不画得出来是
    游戏内实测项。"""

    def test_assemble_chamber_fixed_slots_use_container_collection_indices(self):
        """固定槽号属于集合内的物品控件，不能写在 stack_panel 上；成品格是套 `indexed_container_slot` 的大格。"""
        document = _load_ui("assembly_chamber.json")
        found = []

        def walk(node):
            if isinstance(node, dict):
                if node.get("type") == "stack_panel":
                    self.assertNotIn("collection_index", node)
                for entry in node.get("controls", []):
                    for name, child in entry.items():
                        if name.endswith("@endernet_container_common.indexed_container_slot"):
                            found.append(child["$container_slot_index"])
                    control = entry.get("slot@endernet_container_common.container_grid_item")
                    if control is not None and "collection_name" in node:
                        self.assertEqual(node["collection_name"], "netease_container")
                        found.append(control["collection_index"])
                for control in node.values():
                    walk(control)
            elif isinstance(node, list):
                for control in node:
                    walk(control)

        walk(document["content"])
        self.assertEqual(sorted(found), list(range(9, 19)))

    def test_assemble_chamber_inputs_use_first_nine_container_slots(self):
        document = _load_ui("assembly_chamber.json")
        grids = []

        def walk(node):
            if isinstance(node, dict):
                if "source_items_grid" in node:
                    grids.append(node["source_items_grid"])
                for value in node.values():
                    walk(value)
            elif isinstance(node, list):
                for value in node:
                    walk(value)

        walk(document["content"])
        self.assertEqual(len(grids), 1)
        grid = grids[0]
        self.assertEqual(grid["collection_name"], "netease_container")
        self.assertEqual(grid["grid_dimensions"], [3, 3])
        self.assertEqual(grid["maximum_grid_items"], 9)
        self.assertEqual(grid["grid_item_template"],
                         "endernet_container_common.container_grid_item")

    def test_every_panel_json_instantiates_the_status_popup(self):
        for device_id, screen_name in CONTAINER_SCREENS.items():
            document = _load_ui(ui_file_of(device_id))
            controls = document["content"]["controls"]
            popups = [item for item in controls
                      if "device_status_popup@endernet_windows"
                      ".device_status_window_basic" in item]
            self.assertEqual(len(popups), 1, device_id)
            popup = popups[0][
                "device_status_popup@endernet_windows.device_status_window_basic"]
            self.assertEqual(popup["layer"], 40)
            self.assertEqual(popup["anchor_from"], "center")
            self.assertEqual(popup["anchor_to"], "center")
            self.assertEqual(popup["bindings"], [{
                "binding_condition": "always",
                "binding_name": device_status.POPUP_VISIBLE_BINDING,
                "binding_name_override": "#visible",
                "binding_type": "global",
            }])
            self.assertTrue(screen_name)

    def test_the_popup_sits_above_every_other_control_in_its_screen(self):
        """弹窗必须盖在这张屏的**所有**其它控件之上。

        比 `close` 是不够的：四台设备的 JSON 里根本没有顶层 `close@`（关闭
        按钮在 `device_status_window_basic` 里面），那条断言会退化成
        `40 > 0`，改坏了也照绿。这里取的是 `content` 里**除了弹窗自己之外**
        的最大层号——它才是「会不会被别的控件压住」的真判据。
        """
        for device_id in CONTAINER_SCREENS:
            document = _load_ui(ui_file_of(device_id))
            found = {"popup": None, "others": []}

            def walk(node):
                if isinstance(node, dict):
                    for key, value in node.items():
                        layer = value.get("layer") if isinstance(value, dict) else None
                        if key.startswith("device_status_popup@"):
                            found["popup"] = layer
                        elif key.startswith("endernet_") and isinstance(value, dict) and value.get("visible") is False:
                            continue
                        elif isinstance(layer, int):
                            found["others"].append(layer)
                        walk(value)
                elif isinstance(node, list):
                    for item in node:
                        walk(item)

            walk(document["content"])
            self.assertIsNotNone(found["popup"], device_id)
            self.assertTrue(found["others"], device_id)
            self.assertGreater(found["popup"], max(found["others"]), device_id)

    def test_every_panel_json_declares_the_screen_name(self):
        """`namespace.main` 就是引擎开的屏幕名，必须与注册键逐字相同。"""
        for device_id, screen_name in CONTAINER_SCREENS.items():
            namespace, _, control = screen_name.partition(".")
            document = _load_ui(ui_file_of(device_id))
            self.assertEqual(document["namespace"], namespace, device_id)
            # 屏的键是 `main@common.inventory_screen_common`——带继承的写法，
            # 引擎认的是 `@` 前面那一段。
            self.assertTrue(
                any(key == control or key.split("@")[0] == control
                    for key in document), device_id)

    def test_the_shared_stat_bar_is_instantiated_by_every_panel(self):
        for device_id in CONTAINER_SCREENS:
            document = _load_ui(ui_file_of(device_id))
            text = json.dumps(document)
            self.assertIn("stat_bar@endernet_ui_common.device_stat_bar", text,
                          device_id)

    def test_all_device_ui_content_contains_a_stat_bar(self):
        """网络设备必须有网络状态栏，控制器本身不套用（blocks.md 第 5、9 条）；独立加工机显示自身加工状态。"""
        from endernet.common.materials import MACHINE_BLOCKS
        independent_files = {machine.id.replace(":", "_") + ".json" for machine in MACHINE_BLOCKS}
        def count_stat_bars(node):
            count = 0
            for entry in node.get("controls", []):
                for name, child in entry.items():
                    if name == "stat_bar@endernet_ui_common.device_stat_bar":
                        count += 1
                    count += count_stat_bars(child)
            return count

        block_dir = os.path.join(ROOT, "endernet_bp", "blocks")
        checked = []
        for filename in sorted(os.listdir(block_dir)):
            if filename in independent_files:
                continue
            if not filename.startswith("endernet_") or not filename.endswith(".json"):
                continue
            ui_file = filename[len("endernet_"):]
            if _ui_path(ui_file) is None:
                continue
            document = _load_ui(ui_file)
            expected = 0 if ui_file.endswith("_network_controller.json") else 1
            self.assertEqual(count_stat_bars(document["content"]), expected, ui_file)
            checked.append(ui_file)
        self.assertIn("tiny_network_controller.json", checked)
        self.assertIn("dos_network_controller.json", checked)


def _controls(node):
    """一层子控件：`{名字（去掉 @模板）: 节点}`。"""
    out = {}
    for entry in node.get("controls", []):
        for name, child in entry.items():
            out[name.split("@")[0]] = (name, child)
    return out


def _main(document):
    root = _controls(document["content"])["root_panel"][1]
    bg = _controls(root)["bg"][1]
    return root, _controls(_controls(bg)["main"][1])


class TestUnifiedDeviceLayout(unittest.TestCase):
    """统一稿：宽 176、仅本机存电的机器保留能量条、非存电机器居中/展宽排布、盘位竖排对应实际槽位。"""

    CONTAINER_DEVICES = ("storage_driver.json", "memory_slot.json", "transcriber.json",
                         "storage_transfer.json", "assembly_chamber.json")
    BUS = ("bus_fluid_input.json", "bus_fluid_io.json", "bus_fluid_output.json",
           "bus_item_input.json", "bus_item_io.json", "bus_item_output.json", "bus_template_io.json")

    def test_every_device_screen_is_176_wide(self):
        for name in self.CONTAINER_DEVICES + self.BUS + tuple(
                screen.split(".")[0][len("endernet_"):] + ".json" for screen in INFO_SCREENS.values()):
            root, _ = _main(_load_ui(name))
            self.assertEqual(root["size"][0], 176, name)

    def test_only_energy_storing_devices_have_the_shared_energy_bar(self):
        """只有本机存电的机器保留能量条：容器类普通设备与接口均不画能量条。"""
        for name in self.CONTAINER_DEVICES + self.BUS:
            _, main = _main(_load_ui(name))
            self.assertNotIn("power_bar", main, name)
        # 居中/展宽后的关键坐标抽检
        _, transfer = _main(_load_ui("storage_transfer.json"))
        self.assertEqual(transfer["media_frame"][1]["offset"], [70, 26])
        self.assertEqual(transfer["summary"][1]["offset"], [88, 72])
        self.assertEqual((transfer["summary_hover"][1]["offset"], transfer["summary_hover"][1]["size"]),
                         ([7, 70], [162, 12]))
        _, transcriber = _main(_load_ui("transcriber.json"))
        self.assertEqual((transcriber["summary_hover"][1]["offset"], transcriber["summary_hover"][1]["size"]),
                         ([7, 70], [162, 12]))
        _, chamber = _main(_load_ui("assembly_chamber.json"))
        self.assertEqual(chamber["source_items_grid"][1]["offset"], [27, 17])
        self.assertEqual(chamber["progress"][1]["offset"], [91, 37])
        self.assertEqual(chamber["output_slot"][1]["offset"], [123, 31])

    def test_only_energy_storing_panels_enable_info_power(self):
        """代理容器屏均不画网络能量条（发电机走 ProductionGauges）；信息屏仅能源接入口、多方块仅熵能反应堆启用 INFO_POWER。"""
        import importlib
        multiblock_panels = importlib.import_module(PREFIX + "endernet.client.ui.devices.multiblock_panels")
        for _, panel in device_panels.PROXY_PANELS:
            self.assertFalse(panel.INFO_POWER, panel.__name__)
        for device_id, panel in info_panels.INFO_PANELS:
            self.assertEqual(panel.INFO_POWER, device_id == "endernet:energy_input_interface", panel.__name__)
        for panel in multiblock_panels.MULTIBLOCK_PANELS:
            if hasattr(panel, "INFO_POWER"):
                self.assertEqual(panel.INFO_POWER, panel is multiblock_panels.EntropyReactorPanel, panel.__name__)

    def test_bays_are_two_columns_matching_the_block(self):
        """槽 0～4 是左列从上往下，5～9 是右列（与 `slot_display` 的锚点同序）。"""
        for name in ("storage_driver.json", "memory_slot.json"):
            _, main = _main(_load_ui(name))
            for index in range(10):
                _, node = main["slot_%d" % index]
                column, row = divmod(index, 5)
                self.assertEqual(node["$container_slot_index"], index)
                self.assertEqual(node["offset"], [70 + 18 * column, 17 + 18 * row], name)

    def test_info_screens_are_pushed_screens_with_rows(self):
        for device_id, screen in INFO_SCREENS.items():
            name = screen.split(".")[0][len("endernet_"):] + ".json"
            document = _load_ui(name)
            self.assertEqual(document["namespace"], screen.split(".")[0])
            self.assertIn("main@common.base_screen", document)
            root, main = _main(document)
            self.assertEqual(root["size"], [176, 80])
            self.assertEqual(main["rows"][0], "rows@endernet_ui_common.device_info_rows")
            if device_id == "endernet:energy_input_interface":
                template, bar = main["power_bar"]
                self.assertEqual(template, "power_bar@endernet_production_common.energy_meter")
                self.assertEqual((bar["offset"], bar["size"]), ([7, 17], [12, 54]))
                self.assertEqual(main["rows"][1]["offset"], [25, 19])
            else:
                self.assertNotIn("power_bar", main, device_id)
                self.assertEqual(main["rows"][1]["offset"], [7, 19], device_id)
                self.assertEqual(main["rows"][1]["size"], [162, 55], device_id)
            popups = [name for name in _controls(document["content"]) if name == "device_status_popup"]
            self.assertEqual(bool(popups), "stat_bar" in main, device_id)

    def test_info_screens_close_through_the_script(self):
        """推开的屏不归引擎关：✕ 绑 `#EnderNetInfo.close`，也不带只有容器屏才有的工厂控件。"""
        container_only = ("flying_item_renderer", "container_gamepad_helpers",
                          "selected_item_details_factory", "item_lock_notification_factory")
        for screen in INFO_SCREENS.values():
            document = _load_ui(screen.split(".")[0][len("endernet_"):] + ".json")
            self.assertFalse(set(container_only) & set(_controls(document["content"])), screen)
            root = _controls(document["content"])["root_panel"][1]
            close = _controls(_controls(root)["bg"][1])["close"]
            self.assertEqual(close[0], "close@endernet_ui_common.terminal_close_button", screen)
            self.assertEqual(close[1]["$pressed_button_name"], "#EnderNetInfo.close", screen)

    def test_rows_template_has_one_row_per_allowed_line(self):
        rows = _load_ui("ui_common.json")["device_info_rows"]
        names = sorted(name for name in _controls(rows) if name.startswith("row_"))
        self.assertEqual(names, ["row_%d" % index for index in range(protocol.DEVICE_INFO_MAX_ROWS)])
        for name in names:
            self.assertEqual(_controls(rows)[name][1]["size"], ["100%", 10], name)
        detail = _controls(rows)["detail"][1]
        self.assertEqual((detail["type"], detail["size"][0], detail["visible"]), ("label", "100%", False),
                         "长句子放行区下方按父面板宽度换行，平时隐藏")
        self.assertEqual(info_panels.InfoPanelBase.INFO_ROWS, protocol.DEVICE_INFO_MAX_ROWS)


class TestPortNetworkSource(unittest.TestCase):
    """物品口的网络来源按需取：库存版本不变不重算，库存变了只刷新正显示网络来源的选择窗。"""

    def panel(self):
        from types import SimpleNamespace
        panel = device_panels.BusItemOutputPanel("probe.main", FakeScreen())
        panel._network_ids = None
        panel._vars = {}
        return panel, SimpleNamespace

    def test_ids_are_recomputed_only_when_the_inventory_version_changes(self):
        panel, Namespace = self.panel()
        calls = []

        class Model(object):
            ver = 1

            def version(self):
                return self.ver

            def query_generation(self):
                return 0

            def count(self):
                return 1

            def query_page(self, generation, start, count):
                calls.append(start)
                return [Namespace(key=Namespace(kind="item", name="minecraft:stone"), stored=3)]

        model = Model()
        panel.stock = Namespace(model=model)
        self.assertEqual(panel._network_item_ids(), ["minecraft:stone"])
        panel._network_item_ids()
        self.assertEqual(len(calls), 1)
        model.ver = 2
        panel._network_item_ids()
        self.assertEqual(len(calls), 2)

    def test_only_a_picker_showing_the_network_refreshes(self):
        from endernet_bp.endernet_scripts.endernet.client.ui.windows.select_item import WINDOW_ATTRIBUTE
        panel, Namespace = self.panel()
        refreshed = []
        picker = Namespace(closed=False, source="network", refresh=lambda: refreshed.append(1))
        panel._vars[WINDOW_ATTRIBUTE] = picker
        changes = [None, object(), object()]
        panel.stock = Namespace(tick=lambda: changes.pop(0))
        panel._tick_stock()
        self.assertEqual(refreshed, [], "库存没变不刷新")
        panel._tick_stock()
        self.assertEqual(refreshed, [1])
        picker.source = "all"
        panel._tick_stock()
        self.assertEqual(refreshed, [1], "没在看网络来源不刷新")


class _RecordingGauges(object):
    def __init__(self, screen, path, **parts):
        self.parts = parts
        self.updates = []

    def update(self, message):
        self.updates.append(message)
        return True


class TestInfoPanels(unittest.TestCase):
    def setUp(self):
        for target, value in ((proxy_panel, "NetworkClient"), (proxy_panel, "DeviceInfoGauges")):
            patcher = mock.patch.object(target, value, _FakeClient if value == "NetworkClient" else _RecordingGauges)
            patcher.start()
            self.addCleanup(patcher.stop)
        client_identity.latch().clear()
        self.addCleanup(client_identity.latch().clear)
        self.ref = DeviceRef(NodeKey(0, 4, 5, 6), 2)

    def test_registered_keys_match_the_table(self):
        self.assertEqual(dict((device_id, panel._screen_key) for device_id, panel in info_panels.INFO_PANELS),
                         INFO_SCREENS)
        for _, panel in info_panels.INFO_PANELS:
            self.assertFalse(panel._td_is_proxy, panel.__name__)

    def test_identity_comes_from_the_push_params_once(self):
        panel = info_panels.DosNetworkEndpointPanel(
            "probe.main", FakeScreen(), {"device_ref": self.ref.to_dict(), "dimension": 0})
        panel.OnCreate()
        self.assertEqual(panel.client.opens, [(self.ref, 0)])
        panel._drop_client()
        panel.OnTicking()
        self.assertIsNone(panel.client, "推屏参数只认一次，会话没了不拿旧身份重开")

    def test_the_close_button_removes_the_screen(self):
        panel = info_panels.DosNetworkEndpointPanel("probe.main", FakeScreen(), {})
        removed = []
        panel.RemoveUI = lambda: removed.append(True)
        self.assertEqual(info_panels.InfoPanelBase.on_close_click.binding_name, "#EnderNetInfo.close")
        panel.on_close_click({})
        self.assertEqual(removed, [True])

    def test_a_refused_session_writes_the_reason_into_the_rows(self):
        """没接网、没有控制器、网络不能运行时会话开不了：数据行写同一句原因，不让信息屏空着。"""
        panel = info_panels.EnergyInputInterfacePanel(
            "probe.main", FakeScreen(), {"device_ref": self.ref.to_dict(), "dimension": 0})
        panel.OnCreate()
        panel.client.deliver("", protocol.SyncError("req-1", protocol.Reason.MASTER_UNLOADED,
                                                    "网络中没有可用的控制器"))
        panel.OnTicking()
        self.assertIsNone(panel.client)
        update = panel._gauges.updates[-1]
        self.assertIsNone(update.energy)
        self.assertEqual(update.rows, [["网络状态", "离线"]])
        self.assertEqual(update.detail, "网络中没有可用的控制器")

    def test_info_for_another_session_is_ignored(self):
        panel = info_panels.EnergyInputInterfacePanel(
            "probe.main", FakeScreen(), {"device_ref": self.ref.to_dict(), "dimension": 0})
        panel.OnCreate()
        client = panel.client
        client.establish()
        message = protocol.DeviceInfoMessage("endernet:energy_input_interface", 2, rows=[["缓存", "1 FE"]])
        client.deliver("someone-else", message)
        panel.OnTicking()
        self.assertIsNone(panel._gauges)
        client.deliver(client.session_id, message)
        panel.OnTicking()
        self.assertEqual(panel._gauges.updates, [message])
        self.assertEqual(panel._gauges.parts, {"power": True, "progress": False, "summary": False, "rows": 5})

    def test_gauge_panels_flush_screen_on_info_update_and_clear_on_offline(self):
        """带 device_info 仪表的容器屏收到 device_info 更新时异步刷新 UpdateScreen(False)，离线时清空仪表。"""
        for cls, dev_id in (
            (device_panels.TranscriberPanel, "endernet:transcriber"),
            (device_panels.StorageTransferPanel, "endernet:storage_transfer"),
        ):
            with self.subTest(panel=cls.__name__):
                client_identity.latch().offer(
                    device_identity.identity_payload(cls._screen_key, self.ref, 0))
                panel = cls("probe.main", FakeScreen())
                panel.GetElement = lambda path: None
                flushes = []
                panel._screen_node = type("Node", (), {"UpdateScreen": lambda _self, flag: flushes.append(flag)})()
                panel.OnCreate()
                client = panel.client
                client.establish()
                message = protocol.DeviceInfoMessage(
                    dev_id, self.ref.generation,
                    rows=[["状态", "空闲"]],
                )
                client.deliver(client.session_id, message)
                panel.OnTicking()
                self.assertEqual(panel._gauges.updates, [message])
                self.assertEqual(panel._gauges.parts["power"], False)
                self.assertEqual(flushes, [False])
                # 断网或会话丢失后，容器屏也要把仪表置空并刷新，不能残留旧状态
                client.session_id = ""
                panel.OnTicking()
                self.assertEqual(panel._gauges.updates, [message, None])
                self.assertEqual(flushes, [False, False])

    def test_no_power_panels_ignore_energy_only_updates_without_calling_update_screen(self):
        """INFO_POWER=False 的设备（转录器、存储转储器）连续收到仅 energy 变化的 device_info 时不得反复触发 UpdateScreen。"""
        import importlib
        real_gauges = importlib.import_module(PREFIX + "endernet.client.ui.devices.info_gauges").DeviceInfoGauges

        class _FakeCtrl(object):
            def __init__(self):
                self._vars = {}
                self.children = {}

            def __getitem__(self, key):
                return self.children.setdefault(key, _FakeCtrl())

            def asImage(self):
                return self

            def asLabel(self):
                return self

            def SetText(self, text):
                pass

            def SetSpriteClipRatio(self, direction, ratio):
                pass

            def SetPropertyBag(self, bag):
                pass

            def SetVisible(self, flag):
                pass

        with mock.patch.object(proxy_panel, "DeviceInfoGauges", real_gauges):
            for cls, dev_id in (
                (device_panels.TranscriberPanel, "endernet:transcriber"),
                (device_panels.StorageTransferPanel, "endernet:storage_transfer"),
            ):
                with self.subTest(panel=cls.__name__):
                    client_identity.latch().offer(
                        device_identity.identity_payload(cls._screen_key, self.ref, 0))
                    panel = cls("probe.main", FakeScreen())
                    elements = {}
                    panel.GetElement = lambda path, _e=elements: _e.setdefault(path, _FakeCtrl())
                    flushes = []
                    panel._screen_node = type("Node", (), {"UpdateScreen": lambda _self, flag: flushes.append(flag)})()
                    panel.OnCreate()
                    client = panel.client
                    client.establish()
                    # 首条消息渲染一次并触发一次异步刷新
                    client.deliver(client.session_id, protocol.DeviceInfoMessage(
                        dev_id, self.ref.generation,
                        energy={"demand": 20, "supplied": 20, "own": 4, "stored": 1000, "power_ok": True},
                        rows=[["状态", "空闲"]],
                        progress=0.0,
                    ))
                    panel.OnTicking()
                    self.assertEqual(flushes, [False])
                    # 随后同网络内储能/供需不断变化，但本机 rows/progress 不变：绝不再触发 UpdateScreen
                    for stored in (1064, 1128, 1192):
                        client.deliver(client.session_id, protocol.DeviceInfoMessage(
                            dev_id, self.ref.generation,
                            energy={"demand": 20, "supplied": 20, "own": 4, "stored": stored, "power_ok": True},
                            rows=[["状态", "空闲"]],
                            progress=0.0,
                        ))
                        panel.OnTicking()
                    self.assertEqual(flushes, [False])

    def test_non_storing_multiblock_panel_ignores_energy_only_snapshots(self):
        """INFO_POWER=False 的多方块屏收到仅 energy 变化的快照时不触发 UpdateScreen。"""
        import importlib
        multiblock_panels = importlib.import_module(PREFIX + "endernet.client.ui.devices.multiblock_panels")

        class _FakeCtrl(object):
            def __init__(self):
                self._vars = {}
                self.children = {}

            def __getitem__(self, key):
                return self.children.setdefault(key, _FakeCtrl())

            def asImage(self):
                return self

            def asLabel(self):
                return self

            def SetText(self, text):
                pass

            def SetVisible(self, flag):
                pass

        panel = multiblock_panels.NanoMatrixPanel("probe.main", FakeScreen())
        elements = {}
        panel.GetElement = lambda path: elements.setdefault(path, _FakeCtrl())
        flushes = []
        panel._screen_node = type("Node", (), {"UpdateScreen": lambda _self, flag: flushes.append(flag)})()
        panel.status = device_status.DeviceStatusModel(None)
        base_payload = {
            "core_pos": [0, 1, 2, 3],
            "device_status": {"online": True, "state_text": "在线", "master_ok": True, "bandwidth_ok": True, "power_ok": True, "reasons": []},
            "energy": {"demand": 64, "supplied": 64, "own": 16, "stored": 1000, "power_ok": True},
            "data": {"pattern_count": 2, "pattern_slots": 24, "concurrent_channels": 4, "overclock_count": 0},
            "notice": "",
        }
        panel._apply_snapshot(base_payload)
        self.assertEqual(flushes, [False])
        # 仅 energy 变化：不得再触发 UpdateScreen
        updated = dict(base_payload, energy={"demand": 64, "supplied": 64, "own": 16, "stored": 2000, "power_ok": True})
        panel._apply_snapshot(updated)
        self.assertEqual(flushes, [False])

    def test_non_storing_production_panels_skip_device_info_gauges(self):
        """不存电的加工机面板不画网络能量条，收到 device_info 不实例化 DeviceInfoGauges。"""
        for cls in (device_panels.ResonanceMediumFabricatorPanel, device_panels.ResonanceHotPressPanel):
            with self.subTest(panel=cls.__name__):
                client_identity.latch().offer(
                    device_identity.identity_payload(cls._screen_key, self.ref, 0))
                panel = cls("probe.main", FakeScreen())
                panel.OnCreate()
                client = panel.client
                client.establish()
                message = protocol.DeviceInfoMessage(
                    cls.DEVICE_ID, self.ref.generation,
                    energy={"demand": 64, "supplied": 64, "own": 64, "stored": 32000, "power_ok": True},
                )
                client.deliver(client.session_id, message)
                panel.OnTicking()
                self.assertIsNone(panel._gauges)


if __name__ == "__main__":
    unittest.main()
