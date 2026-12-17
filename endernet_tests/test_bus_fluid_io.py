# coding=utf-8
"""总线流体接口（endernet:bus_fluid_io）全链路回归测试。

覆盖：
1. transferlib / radium 4×2000 mB 本地储罐：置空只进不出、已设只出不进、整 mB 边界、
   权限热更新与 api.invalidate()、持久化/卸载恢复、选择性唤醒（不自唤醒）。
2. 领域层调度与配置命令：置空入网、已设补满、异种流体残余保留、清空回流、
   多槽同种流体、属性变体隔离、slot_fluid 校验、占位物品容器拒收。
3. 协议同步、客户端模型、UI JSON 结构与 BusFluidPanel 交互渲染。
"""

import json
import os
import unittest
from unittest import mock

import testsupport  # noqa: F401
import test_device_panels as panels_test  # noqa: E402  installs tooldelta UI stubs
from test_fluids import FakeBlockEntity, FakeRadium, LAVA, WATER
from test_io import BootstrapFixture, PortFixture, FLUID_BUS, key

from endernet_bp.endernet_scripts.endernet.client.ui.devices import panels as device_panels
from endernet_bp.endernet_scripts.endernet.client.ui.devices import port_panel
from endernet_bp.endernet_scripts.endernet.client.ui.devices.port_config_model import PortConfigModel
from endernet_bp.endernet_scripts.endernet.client.ui.shared import fluid_texture
from endernet_bp.endernet_scripts.endernet.client.ui.windows import select_fluid as select_fluid_mod
from endernet_bp.endernet_scripts.endernet.common import protocol as client_protocol
from endernet_bp.endernet_scripts.endernet.common.identity import DeviceRef as ClientDeviceRef
from endernet_bp.endernet_scripts.endernet.common.identity import NodeKey as ClientNodeKey
from endernet.common import protocol
from endernet.common.definitions import PASSIVE_FLUID_PORT_ID
from endernet.common.identity import DeviceRef, NodeKey
from endernet.common.protocol import Reason, STATUS_OK, STATUS_REJECTED
from endernet.common.resources import ResourceKey
from endernet.server.adapters.compat.fluids import (
    PASSIVE_FLUID_IO_FIELD,
    PassiveFluidInterfaces,
)
from endernet.server.devices.bus_io import PortConfig, PortPolicy, normalize_item_config
from endernet.server.persistence.repository import ExtraDataRepository


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOT_WATER = ResourceKey.fluid("minecraft:water", user_data={"temp": 350})


def _load_json(*parts):
    with open(os.path.join(ROOT, *parts), "r", encoding="utf-8") as handle:
        return json.load(handle)


class _EngineImage(object):
    def __init__(self):
        self.sprite = None
        self.color = None

    def SetSprite(self, path):
        self.sprite = path

    def SetSpriteColor(self, rgb):
        self.color = rgb


class _EngineButton(object):
    def __init__(self):
        self.callback = None
        self.touch_params = None

    def AddTouchEventParams(self, params):
        self.touch_params = params

    def SetButtonTouchUpCallback(self, callback):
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
        self.full_size = None

    def asImage(self):
        return self._image

    def asButton(self):
        return self._button

    def asLabel(self):
        return self._label

    def SetVisible(self, visible):
        self.visible = bool(visible)

    def SetFullSize(self, axis, payload):
        self.full_size = (axis, payload)


class _FakeWorld(object):
    def __init__(self, entities=None):
        self.entities = dict(entities or {})

    def passive_fluid_block_entity(self, node_key):
        return self.entities.get(node_key)


class TestPassiveFluidRadiumStorage(unittest.TestCase):
    def setUp(self):
        self.api = FakeRadium()
        self.pos = NodeKey(0, 12, 64, -8)
        self.entity = FakeBlockEntity()
        self.world = _FakeWorld({self.pos: self.entity})
        self.api.block_ids[(self.pos.dimension, self.pos.as_tuple())] = PASSIVE_FLUID_PORT_ID
        self.supply_slots = ()
        self.wakes = []
        self.backend = testsupport.MemoryExtraDataBackend()
        self.repo = ExtraDataRepository(self.backend)
        self.interfaces = PassiveFluidInterfaces(
            self.world,
            api_getter=lambda: self.api,
            on_changed=self.wakes.append,
            supply_slots_of=lambda _k: self.supply_slots,
            repository=self.repo,
        )
        self.assertTrue(self.interfaces.discover())

    def _query_external(self, face=0):
        return self.api.query(self.api.FLUID, self.pos.dimension, self.pos.as_tuple(), face=face)

    def test_four_slots_2000mb_and_per_slot_input_output_permissions(self):
        # 初始 4 槽全部置空：对外仅可输入、拒绝输出。
        ext = self._query_external(face=1)
        self.assertIsNotNone(ext)
        self.assertEqual(ext.get_slots(), (0, 1, 2, 3))
        for slot in range(4):
            self.assertEqual(ext.get_capacity(slot), 2000)

        water_res = self.api.fluid_resource("minecraft:water")
        lava_res = self.api.fluid_resource("minecraft:lava")

        # 向置空槽灌入 2500.7 mB -> 截断至整 mB：槽 0 满 2000 mB，余 500 mB 入槽 1
        with self.api.open_transaction() as tx:
            moved = ext.insert(water_res, 2500.7, tx)
            tx.commit()
        self.assertEqual(moved, 2500.0)
        self.assertEqual(ext.get_amount(0), 2000.0)
        self.assertEqual(ext.get_amount(1), 500.0)

        # 置空模式拒绝外部抽取
        with self.api.open_transaction() as tx:
            pulled = ext.extract(water_res, 1000.0, tx)
            tx.commit()
        self.assertEqual(pulled, 0.0)
        self.assertEqual(ext.get_amount(0), 2000.0)

        # 切换槽 0、2 为已设置流体（输出槽），槽 1、3 保持置空（输入槽）
        self.supply_slots = (0, 2)
        invalidations_before = self.api.invalidations
        self.assertTrue(self.interfaces.sync_supply_slots(self.pos, self.supply_slots))
        self.assertGreater(self.api.invalidations, invalidations_before)

        ext2 = self._query_external(face=2)
        # 已设槽 2 即使为空也拒绝外部灌入；无指定 slot 灌岩浆必须落入置空槽 3（跳过已设槽 0/2 和已有水的槽 1）
        with self.api.open_transaction() as tx:
            self.assertEqual(ext2.insert(lava_res, 500.0, tx, slot=2), 0.0)
            self.assertEqual(ext2.insert(lava_res, 750.9, tx), 750.0)
            tx.commit()
        self.assertEqual(ext2.get_amount(2), 0.0)
        self.assertEqual(ext2.get_amount(3), 750.0)

        # 外部抽取仅可抽已设槽 0（2000 mB），不会动置空槽 1 的 500 mB 水
        with self.api.open_transaction() as tx:
            pulled = ext2.extract(water_res, 2500.5, tx)
            tx.commit()
        self.assertEqual(pulled, 2000.0)
        self.assertEqual(ext2.get_amount(0), 0.0)
        self.assertEqual(ext2.get_amount(1), 500.0)

    def test_selective_wake_triggers_only_on_external_direction_changes(self):
        self.supply_slots = (1,)
        adapter = self.interfaces.container_at(self.pos)
        self.assertIsNotNone(adapter)
        ext = self._query_external()
        water_res = self.api.fluid_resource("minecraft:water")

        # 内部往已设输出槽 1 补水 -> 不触发自唤醒
        receipt = adapter.insert_slot("fill-1", 1, WATER, 1200)
        self.assertEqual(receipt.moved, 1200)
        self.assertEqual(self.wakes, [])

        # 外部从已设输出槽 1 抽水 -> 触发唤醒（提醒网络补货）
        with self.api.open_transaction() as tx:
            self.assertEqual(ext.extract(water_res, 400, tx, slot=1), 400.0)
            tx.commit()
        self.assertEqual(self.wakes, [self.pos])
        self.wakes[:] = []

        # 外部向置空输入槽 0 灌水 -> 触发唤醒（提醒网络存网）
        with self.api.open_transaction() as tx:
            self.assertEqual(ext.insert(water_res, 600, tx, slot=0), 600.0)
            tx.commit()
        self.assertEqual(self.wakes, [self.pos])
        self.wakes[:] = []

        # 内部从置空输入槽 0 抽走存网 -> 不触发自唤醒
        receipt = adapter.extract_slot("drain-0", 0, WATER, 600)
        self.assertEqual(receipt.moved, 600)
        self.assertEqual(self.wakes, [])

    def test_persistence_and_reload_restores_four_slots_and_permissions(self):
        self.supply_slots = (2,)
        adapter = self.interfaces.container_at(self.pos)
        self.assertIsNotNone(adapter)
        self.assertEqual(adapter.insert_slot("s0", 0, WATER, 900).moved, 900)
        self.assertEqual(adapter.insert_slot("s2", 2, LAVA, 1800).moved, 1800)
        self.interfaces.unload(self.pos, flush=True)
        self.assertIsNotNone(self.entity[PASSIVE_FLUID_IO_FIELD])

        # 注销旧提供者，重建管理器后重新加载同一方块实体
        self.interfaces.close()
        reloaded = PassiveFluidInterfaces(
            self.world,
            api_getter=lambda: self.api,
            supply_slots_of=lambda _k: self.supply_slots,
            repository=self.repo,
        )
        self.assertTrue(reloaded.discover())
        views = reloaded.slot_views(self.pos)
        self.assertEqual(views[0], {"slot": 0, "fluid_id": "minecraft:water", "amount": 900, "capacity": 2000})
        self.assertEqual(views[2], {"slot": 2, "fluid_id": "minecraft:lava", "amount": 1800, "capacity": 2000})
        # 验证槽 2 恢复后依然对外只出不进
        ext = self._query_external()
        with self.api.open_transaction() as tx:
            self.assertEqual(ext.insert(self.api.fluid_resource("minecraft:lava"), 100, tx, slot=2), 0.0)
            self.assertEqual(ext.extract(self.api.fluid_resource("minecraft:lava"), 300, tx, slot=2), 300.0)
            tx.commit()
        reloaded.close()


class TestPassiveFluidDomainDispatch(PortFixture):
    device_id = FLUID_BUS

    def setUp(self):
        PortFixture.setUp(self)
        # 生产默认 max_batch=64 -> 64 * 50 = 3200 mB，单次即可补满单槽 2000 mB。
        self.policy = PortPolicy(max_batch=64)
        self.ports.policy = self.policy
        self.api = FakeRadium()
        self.entity = FakeBlockEntity()
        self.world = _FakeWorld({self.state.node_key: self.entity})
        self.api.block_ids[(self.state.node_key.dimension, self.state.node_key.as_tuple())] = PASSIVE_FLUID_PORT_ID
        self.interfaces = PassiveFluidInterfaces(
            self.world,
            api_getter=lambda: self.api,
            supply_slots_of=lambda k: self.ports.get(k).config.supply_slots if self.ports.get(k) else (),
        )
        self.assertTrue(self.interfaces.discover())
        self.ports.passive_fluids = self.interfaces

    def _set_slots(self, *slots):
        cfg = PortConfig(slot_fluids=tuple(slots))
        self.ports.configure(self.state.ref, cfg)

    def _query_external(self, face=0):
        return self.api.query(
            self.api.FLUID,
            self.state.node_key.dimension,
            self.state.node_key.as_tuple(),
            face=face,
        )

    def test_empty_slot_deposits_external_fluid_to_network(self):
        self._set_slots(None, None, None, None)
        ext = self._query_external()
        with self.api.open_transaction() as tx:
            self.assertEqual(ext.insert(self.api.fluid_resource("minecraft:water"), 1500, tx, slot=0), 1500.0)
            tx.commit()
        res = self.result("deposit")
        self.assertEqual(res.status, STATUS_OK)
        self.assertEqual(res.payload["receipt"]["moved"], 1500)
        self.assertEqual(self.network_stub.stored[WATER], 1500)
        self.assertEqual(self.interfaces.slot_views(self.state.node_key)[0]["amount"], 0)

    def test_configured_slot_fills_to_2000mb_and_supports_duplicate_fluid_slots(self):
        self.network_stub.stored[WATER] = 5000
        self._set_slots("minecraft:water", "minecraft:water", None, None)
        r1 = self.result("fill-0")
        r2 = self.result("fill-1")
        self.assertEqual(r1.payload["receipt"]["moved"], 2000)
        self.assertEqual(r2.payload["receipt"]["moved"], 2000)
        self.assertEqual(self.network_stub.stored[WATER], 1000)
        views = self.interfaces.slot_views(self.state.node_key)
        self.assertEqual(views[0]["amount"], 2000)
        self.assertEqual(views[1]["amount"], 2000)
        # 外部可从槽 0 抽出，网络下一次调度立即补回 2000 mB
        ext = self._query_external()
        with self.api.open_transaction() as tx:
            self.assertEqual(ext.extract(self.api.fluid_resource("minecraft:water"), 750, tx, slot=0), 750.0)
            tx.commit()
        r3 = self.result("refill-0")
        self.assertEqual(r3.payload["receipt"]["moved"], 750)
        self.assertEqual(self.interfaces.slot_views(self.state.node_key)[0]["amount"], 2000)

    def test_foreign_fluid_preserved_until_drained_and_clear_returns_fluid(self):
        self._set_slots(None, None, None, None)
        ext = self._query_external()
        with self.api.open_transaction() as tx:
            self.assertEqual(ext.insert(self.api.fluid_resource("minecraft:lava"), 600, tx, slot=0), 600.0)
            tx.commit()
        # 切换槽 0 目标为水，网络有水但槽内仍有岩浆 -> 保留岩浆且不补水（idle 无搬运）
        self.network_stub.stored[WATER] = 3000
        self._set_slots("minecraft:water", None, None, None)
        idle = self.result("hold-foreign")
        self.assertEqual(idle.status, STATUS_OK)
        self.assertEqual(idle.payload.get("moved"), 0)
        self.assertEqual(self.interfaces.slot_views(self.state.node_key)[0]["fluid_id"], "minecraft:lava")

        # 外部抽空残留岩浆后，下一次调度立即补满 2000 mB 水
        ext2 = self._query_external()
        with self.api.open_transaction() as tx:
            self.assertEqual(ext2.extract(self.api.fluid_resource("minecraft:lava"), 600, tx, slot=0), 600.0)
            tx.commit()
        filled = self.result("fill-after-drain")
        self.assertEqual(filled.payload["receipt"]["moved"], 2000)
        self.assertEqual(self.interfaces.slot_views(self.state.node_key)[0]["fluid_id"], "minecraft:water")

        # 清空配置后，槽内 2000 mB 水自动回流进网络
        self._set_slots(None, None, None, None)
        returned = self.result("return-after-clear")
        self.assertEqual(returned.payload["receipt"]["moved"], 2000)
        self.assertEqual(self.network_stub.stored[WATER], 3000)
        self.assertEqual(self.interfaces.slot_views(self.state.node_key)[0]["amount"], 0)

    def test_variant_with_properties_is_never_mixed_with_plain_fluid(self):
        self._set_slots("minecraft:water", None, None, None)
        adapter = self.interfaces.container_at(self.state.node_key)
        adapter.insert_slot("seed", 0, HOT_WATER, 500)
        self.network_stub.stored[WATER] = 2000
        self.network_stub.stored[HOT_WATER] = 400
        res = self.result("top-up-variant")
        self.assertEqual(res.payload["receipt"]["moved"], 400)
        self.assertEqual(self.network_stub.stored[HOT_WATER], 0)
        self.assertEqual(self.network_stub.stored[WATER], 2000)
        self.assertEqual(adapter.slot_view(0)["key"], HOT_WATER)
        self.assertEqual(adapter.slot_view(0)["count"], 900)

    def test_accepts_container_put_rejects_items_on_fluid_interface(self):
        self.assertFalse(self.ports.accepts_container_put(self.state.node_key, 0))

    def test_port_fluid_capability_enforces_input_output_rules(self):
        self._set_slots(None, "minecraft:water", None, None)
        self.network_stub.stored[WATER] = 2000
        self.result("fill-slot-1")
        ins = self.state.fluid_port.insert("cap-in", LAVA, 400)
        self.assertEqual(ins.moved, 400)
        ext_lava = self.state.fluid_port.extract("cap-out-lava", LAVA, 400)
        self.assertEqual(ext_lava.moved, 0)
        ext_water = self.state.fluid_port.extract("cap-out-water", WATER, 500)
        self.assertEqual(ext_water.moved, 500)
        desc = self.state.fluid_port.describe()
        self.assertTrue(desc["available"])
        self.assertEqual(desc["slot_count"], 4)
        self.assertEqual(desc["slot_capacity_mb"], 2000)


class TestPassiveFluidConfigureService(BootstrapFixture):
    def test_slot_fluid_command_validates_and_updates_config(self):
        self.build_network(port_device=FLUID_BUS, offset=3)
        port_key = key(3)
        port_ref = self.ref_at(port_key)

        ok = self.submit("set-2", port_ref, "port_configure",
                         config={"slot_fluid": {"slot": 2, "fluid_id": "minecraft:water"}})
        self.assertEqual(ok.status, STATUS_OK)
        self.assertEqual(
            self.server.ports.get(port_key).config.slot_fluids,
            (None, None, "minecraft:water", None),
        )
        self.assertEqual(self.server.ports.get(port_key).config.supply_slots, (2,))

        # 越界槽 4 拒绝
        bad_slot = self.submit("bad-slot", port_ref, "port_configure",
                               config={"slot_fluid": {"slot": 4, "fluid_id": "minecraft:lava"}})
        self.assertEqual(bad_slot.status, STATUS_REJECTED)
        self.assertIn(Reason.SUPPLY_SLOTS_INVALID, bad_slot.reason_codes())

        # 非法流体 ID 拒绝
        bad_id = self.submit("bad-id", port_ref, "port_configure",
                             config={"slot_fluid": {"slot": 0, "fluid_id": "minecraft:air"}})
        self.assertEqual(bad_id.status, STATUS_REJECTED)
        self.assertIn(Reason.BAD_PARAMETER, bad_id.reason_codes())

        # 禁止直接覆盖 slot_fluids
        direct = self.submit("direct", port_ref, "port_configure",
                             config={"slot_fluids": ["minecraft:water", None, None, None]})
        self.assertEqual(direct.status, STATUS_REJECTED)

        # 清空槽 2 恢复置空模式
        cleared = self.submit("clear-2", port_ref, "port_configure",
                              config={"slot_fluid": {"slot": 2, "fluid_id": None}})
        self.assertEqual(cleared.status, STATUS_OK)
        self.assertEqual(self.server.ports.get(port_key).config.slot_fluids, (None, None, None, None))
        self.assertEqual(self.server.ports.get(port_key).config.supply_slots, ())


class TestBusFluidIoProtocolModelAndUi(unittest.TestCase):
    def tearDown(self):
        fluid_texture.clear_cache()

    def test_port_config_message_and_model_roundtrip_and_optimistic_slot_fluid(self):
        ref = ClientDeviceRef(ClientNodeKey(0, 1, 64, 2), 5)
        cfg = PortConfig(slot_fluids=(None, "minecraft:water", None, "minecraft:lava"))
        normalize_item_config(cfg, PASSIVE_FLUID_PORT_ID)
        fluid_slots = [
            {"slot": 0, "fluid_id": "", "amount": 0, "capacity": 2000},
            {"slot": 1, "fluid_id": "minecraft:water", "amount": 1500, "capacity": 2000},
            {"slot": 2, "fluid_id": "skybluetech:oil", "amount": 450, "capacity": 2000},
            {"slot": 3, "fluid_id": "minecraft:lava", "amount": 2000, "capacity": 2000},
        ]
        msg = client_protocol.PortConfigMessage(
            PASSIVE_FLUID_PORT_ID,
            ref.generation,
            "passive",
            cfg.to_dict(),
            4,
            filter_modes=["whitelist"],
            fluid_slots=fluid_slots,
        )
        roundtrip = client_protocol.PortConfigMessage.from_dict(msg.to_dict())
        self.assertEqual(roundtrip.fluid_slots, fluid_slots)
        self.assertEqual(roundtrip.config["slot_fluids"], [None, "minecraft:water", None, "minecraft:lava"])

        model = PortConfigModel(ref)
        self.assertTrue(model.apply(roundtrip))
        self.assertEqual(model.slot_fluids(), (None, "minecraft:water", None, "minecraft:lava"))
        self.assertEqual(model.fluid_slot_amount_text(0), "0 mB")
        self.assertEqual(model.fluid_slot_amount_text(1), "1.5 B")
        self.assertEqual(model.fluid_slot_amount_text(2), "450 mB")
        self.assertEqual(model.fluid_slot_amount_text(3), "2 B")
        self.assertEqual(model.fluid_slot_level(1), ("minecraft:water", 1500, 2000, 0.75))

        # 乐观设置槽 0 为岩浆，失败回执应回滚
        model.expect("req-1", model.intent_slot_fluid(0, "minecraft:lava"))
        self.assertEqual(model.slot_fluids()[0], "minecraft:lava")
        self.assertTrue(model.busy("slot_fluid"))
        model.settle("req-1", config=None, detail="refused")
        self.assertIsNone(model.slot_fluids()[0])
        self.assertFalse(model.busy("slot_fluid"))

    def test_bus_fluid_io_json_structure_and_layering(self):
        doc = _load_json("endernet_rp", "ui", "endernet", "bus", "bus_fluid_io.json")
        self.assertEqual(doc["namespace"], "endernet_bus_fluid_io")
        content_controls = {}
        for item in doc["content"]["controls"]:
            content_controls.update(item)
        self.assertIn("device_status_popup@endernet_windows.device_status_window_basic", content_controls)
        self.assertEqual(
            content_controls["device_status_popup@endernet_windows.device_status_window_basic"]["layer"],
            40,
        )
        self.assertIn("endernet_select_fluid_window@endernet_windows.select_fluid_window", content_controls)
        self.assertEqual(
            content_controls["endernet_select_fluid_window@endernet_windows.select_fluid_window"]["layer"],
            65,
        )
        root = content_controls["root_panel@common.root_panel"]
        self.assertEqual(root["size"], [176, 200])
        self.assertIn("fluid_slot_column", doc)
        bg_controls = {}
        for item in root["controls"][0]["bg@common.dialog_background_opaque"]["controls"]:
            bg_controls.update(item)
        main_controls = {}
        for item in bg_controls["main"]["controls"]:
            main_controls.update(item)
        workbay_controls = {}
        for item in main_controls["workbay_frame"]["controls"]:
            workbay_controls.update(item)
        for index in range(4):
            self.assertIn("slot_%d@endernet_bus_fluid_io.fluid_slot_column" % index, workbay_controls)

    def test_bus_fluid_panel_renders_four_slots_and_submits_config(self):
        ref = ClientDeviceRef(ClientNodeKey(0, 5, 64, 5), 2)

        class _Client(object):
            def __init__(self):
                self.session_id = "sess-fluid-io"
                self._listeners = []
                self.commands = []
                self.last_request_id = None

            def has_session(self):
                return True

            def on_message(self, callback):
                self._listeners.append(callback)

            def take_view_messages(self):
                return []

            def take_command_results(self):
                return []

            def send_command(self, action, **kwargs):
                req_id = "req-%d" % (len(self.commands) + 1)
                self.last_request_id = req_id
                self.commands.append((action, kwargs))
                return req_id

            def deliver(self, msg):
                env = type("Env", (), {"session_id": self.session_id})()
                for cb in list(self._listeners):
                    cb(env, msg)

        panel = device_panels.BusFluidPanel("endernet_bus_fluid_io.main", panels_test.FakeScreen())
        panel._vars = {}
        fake_client = _Client()
        panel.client = fake_client
        panel._attach_models(ref, fake_client)

        controls_map = {}
        slot_objects = []
        for index in range(4):
            base = "%s/workbay_frame/slot_%d" % (port_panel.MAIN, index)
            btn = _FakeControl(button=_EngineButton())
            arrow = _FakeControl()
            icon = _FakeControl(image=_EngineImage())
            pill_in = _FakeControl()
            pill_out = _FakeControl()
            fill = _FakeControl(image=_EngineImage())
            amount = _FakeControl(label=_Label())
            controls_map[base + "/config_slot/btn"] = btn
            controls_map[base + "/config_slot/arrow_img"] = arrow
            controls_map[base + "/config_slot/fluid_icon"] = icon
            controls_map[base + "/mode_badge/pill_in"] = pill_in
            controls_map[base + "/mode_badge/pill_out"] = pill_out
            controls_map[base + "/tank/clip_panel/fluid_fill"] = fill
            controls_map[base + "/amount_text"] = amount
            slot_objects.append({
                "btn": btn,
                "arrow": arrow,
                "icon": icon,
                "pill_in": pill_in,
                "pill_out": pill_out,
                "fill": fill,
                "amount": amount,
            })

        def fake_lookup(fluid_id):
            return {"Up": {"paths": ["textures/blocks/%s_still" % fluid_id.split(":")[-1]]}}

        opened_pickers = []

        def fake_open_picker(screen, network_ids, callback):
            opened_pickers.append((screen, network_ids, callback))
            return True

        with mock.patch.object(device_panels.slot_layout, "control", side_effect=lambda _s, p: controls_map.get(p)), \
             mock.patch.object(fluid_texture, "_get_block_textures", side_effect=fake_lookup), \
             mock.patch.object(device_panels, "show_select_fluid_window", side_effect=fake_open_picker):
            panel._ensure_controls()
            cfg = PortConfig(slot_fluids=(None, "minecraft:water", None, None))
            normalize_item_config(cfg, PASSIVE_FLUID_PORT_ID)
            msg = client_protocol.PortConfigMessage(
                PASSIVE_FLUID_PORT_ID,
                ref.generation,
                "passive",
                cfg.to_dict(),
                4,
                filter_modes=["whitelist"],
                fluid_slots=[
                    {"slot": 0, "fluid_id": "", "amount": 0, "capacity": 2000},
                    {"slot": 1, "fluid_id": "minecraft:water", "amount": 1000, "capacity": 2000},
                    {"slot": 2, "fluid_id": "minecraft:lava", "amount": 500, "capacity": 2000},
                    {"slot": 3, "fluid_id": "", "amount": 0, "capacity": 2000},
                ],
            )
            fake_client.deliver(msg)

            # 槽 0 置空输入模式
            self.assertTrue(slot_objects[0]["arrow"].visible)
            self.assertFalse(slot_objects[0]["icon"].visible)
            self.assertTrue(slot_objects[0]["pill_in"].visible)
            self.assertFalse(slot_objects[0]["pill_out"].visible)
            self.assertFalse(slot_objects[0]["fill"].visible)
            self.assertEqual(slot_objects[0]["amount"]._label.text, "0 mB")

            # 槽 1 已设水且缓存 1000/2000 mB（0.5 高度）
            self.assertFalse(slot_objects[1]["arrow"].visible)
            self.assertTrue(slot_objects[1]["icon"].visible)
            self.assertEqual(slot_objects[1]["icon"]._image.sprite, "textures/blocks/water_still")
            self.assertEqual(slot_objects[1]["icon"]._image.color, fluid_texture.FLUID_TINTS["minecraft:water"])
            self.assertFalse(slot_objects[1]["pill_in"].visible)
            self.assertTrue(slot_objects[1]["pill_out"].visible)
            self.assertTrue(slot_objects[1]["fill"].visible)
            self.assertEqual(slot_objects[1]["fill"].full_size[1]["relativeValue"], 0.5)
            self.assertEqual(slot_objects[1]["amount"]._label.text, "1 B")

            # 槽 2 置空但有 500 mB 岩浆待入网
            self.assertTrue(slot_objects[2]["pill_in"].visible)
            self.assertTrue(slot_objects[2]["fill"].visible)
            self.assertEqual(slot_objects[2]["fill"].full_size[1]["relativeValue"], 0.25)
            self.assertEqual(slot_objects[2]["amount"]._label.text, "500 mB")

            # 点击空槽 0 -> 打开流体选择器并提交 slot_fluid
            slot_objects[0]["btn"]._button.callback({})
            self.assertEqual(len(opened_pickers), 1)
            opened_pickers[0][2]("minecraft:lava")
            self.assertEqual(
                fake_client.commands[-1],
                ("port_configure", {"config": {"slot_fluid": {"slot": 0, "fluid_id": "minecraft:lava"}}}),
            )

            # 结算后点击已设槽 1 -> 直接置空提交 None
            panel.port_config.settle(fake_client.last_request_id, config=cfg.to_dict())
            slot_objects[1]["btn"]._button.callback({})
            self.assertEqual(
                fake_client.commands[-1],
                ("port_configure", {"config": {"slot_fluid": {"slot": 1, "fluid_id": None}}}),
            )

    def test_select_fluid_window_uses_fluid_search_editor(self):
        self.assertEqual(select_fluid_mod.SelectFluidWindow.SEARCH_EDITOR_NAME, "fluid_search_editor")


if __name__ == "__main__":
    unittest.main()
