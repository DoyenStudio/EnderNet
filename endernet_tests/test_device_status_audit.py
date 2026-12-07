# coding=utf-8
"""服务端机器状态逻辑与离线状态栏弹窗回归测试。"""

import json
import os
import unittest
from unittest.mock import patch

import testsupport  # noqa: F401
from endernet.common.definitions import DefinitionSet
from endernet.common.identity import NodeKey
from endernet.common.materials import CHARGER_ID
from endernet.common.protocol import BlockReason, Reason
from endernet.client.ui.device_status import model as status_model
from endernet.server.adapters.events import ServerEventBinder
from endernet.server.bootstrap import ServerBootstrap
from endernet.server.multiblock.manager import MultiblockManager
from endernet.server.adapters.multiblock import NullMultiblockBlockReader
from endernet.server.network.energy import EnergyPolicy
from endernet.server.network.topology import ControllerState
from endernet.server.runtime.events import EventQueue, NormalizedEvent


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class _FakeBlockUseEvent(object):
    def __init__(self, dim, x, y, z, block_name, player_id="p1"):
        self.dimensionId = dim
        self.x = x
        self.y = y
        self.z = z
        self.blockName = block_name
        self.playerId = player_id
        self.cancelled = False

    def cancel(self):
        self.cancelled = True


class _FakeRegistry(object):
    def __init__(self, mapping):
        self._mapping = mapping

    def get(self, key):
        return self._mapping.get(key)


class _FakeRecord(object):
    def __init__(self, ref, device_id):
        self.ref = ref
        self.device_id = device_id


class _FakeWorld(object):
    def list_loaded_chunks(self):
        return []

    def block_entities_in_chunk(self, _chunk_key):
        return []

    def register_block_remove_listener(self, _block_ids):
        pass


class _FakeSyncPort(object):
    def dimension_of(self, _player_id):
        return 0

    def position_of(self, _player_id):
        return (0.0, 64.0, 0.0)


class TestServerAndStatusAuditRegressions(unittest.TestCase):
    def test_container_block_use_with_multiblocks_pushes_device_identity_without_error(self):
        """回归：右键任意原生容器机器（如存储驱动器/加工机/接口）时不得因 multiblocks 分支 NameError 中断身份推送。"""
        from endernet.common.identity import DeviceRef

        key = NodeKey(0, 10, 64, 10)
        ref = DeviceRef(key, 3)
        defs = DefinitionSet()
        mb = MultiblockManager(NullMultiblockBlockReader())
        binder = ServerEventBinder(
            EventQueue(),
            _FakeWorld(),
            _FakeRegistry({key: _FakeRecord(ref, "endernet:storage_driver")}),
            defs,
            multiblocks=mb,
        )
        pushed = []
        with patch(
            "endernet.server.adapters.events.send_device_identity",
            side_effect=lambda pid, payload: pushed.append((pid, payload)) or True,
        ):
            ev = _FakeBlockUseEvent(0, 10, 64, 10, "endernet:storage_driver", player_id="player-1")
            binder._on_block_use(ev)

        self.assertEqual(len(pushed), 1)
        self.assertEqual(pushed[0][0], "player-1")
        self.assertEqual(pushed[0][1]["key"], "endernet_storage_driver.main")
        self.assertEqual(pushed[0][1]["device_ref"]["generation"], 3)
        self.assertEqual(binder.counts.get("container_identity_pushed"), 1)

    def test_device_status_model_handles_multiple_reasons_and_controller_detached(self):
        """回归：多条原因拼接、控制器未贴基带归入控制器行，且输出恒为原生 str。"""
        m = status_model.DeviceStatusModel()
        m.mark_offline((
            {"code": Reason.CONTROLLER_DETACHED, "detail": "控制器未贴靠基带"},
            {"code": Reason.CONTROLLER_CONFLICT, "detail": "控制器冲突（共 2 个）"},
        ))
        self.assertTrue(m.visible())
        self.assertEqual(m.text(), status_model.OFFLINE_TEXT)
        self.assertIn("控制器未贴靠基带", m.master_text())
        self.assertIn("控制器冲突", m.master_text())
        self.assertIsInstance(m.master_text(), str)
        self.assertIsInstance(m.net_text(), str)
        self.assertIsInstance(m.energy_text(), str)

    def test_backbone_with_two_coupling_ports_attaches_when_second_port_touches_baseband(self):
        """回归：主骨干有多个基带耦合端口时，只要任意一个紧贴基带即视为已贴靠，不因排序首位未贴靠误判离线。"""
        server = ServerBootstrap(world=_FakeWorld(), energy_policy=EnergyPolicy.dev_stand_in())
        server.start(bind_engine=False)
        p1 = NodeKey(0, 0, 64, 0)  # 排序靠前，不贴基带
        p2 = NodeKey(0, 2, 64, 0)  # 排序靠后，紧贴基带
        bb = NodeKey(0, 3, 64, 0)
        c1 = NodeKey(0, 1, 64, 0)  # 用光缆连起 p1 和 p2，确保同分量
        for k, bid in (
            (p1, "endernet:baseband_coupling_port"),
            (c1, "endernet:ender_cable"),
            (p2, "endernet:baseband_coupling_port"),
            (bb, "endernet:network_baseband_32"),
        ):
            server.push(NormalizedEvent.place(k, bid))
        server.tick()
        # 模拟同一座成型主骨干的两个耦合端口
        core_key = (0, 1, 65, 0)
        server.registry.update_config(p1, {"backbone_master": core_key})
        server.registry.update_config(p2, {"backbone_master": core_key})
        server.topology.mark_dirty(p1)
        server.topology.mark_dirty(p2)
        server.tick()

        comp = server.topology.snapshot().component_of(bb)
        self.assertIsNotNone(comp)
        self.assertEqual(comp.controller_state, ControllerState.SINGLE)
        self.assertTrue(comp.controller_attached)
        self.assertTrue(comp.is_runnable())
        self.assertEqual(comp.master_candidate.node_key, p2)

    def test_sync_context_surfaces_controller_conflict_and_detached_reasons(self):
        """回归：打开冲突网络或无基带网络上的离线设备时，会话拒绝必须携带真实故障原因供弹窗显示。"""
        server = ServerBootstrap(world=_FakeWorld(), energy_policy=EnergyPolicy.dev_stand_in())
        server.sync_port = _FakeSyncPort()
        server.start(bind_engine=False)
        bb = NodeKey(0, 0, 64, 0)
        ctrl1 = NodeKey(0, 0, 65, 0)
        ctrl2 = NodeKey(0, 0, 63, 0)
        drv = NodeKey(0, 1, 64, 0)
        for k, bid in (
            (bb, "endernet:network_baseband_8"),
            (ctrl1, "endernet:ender_network_controller"),
            (ctrl2, "endernet:ender_network_controller"),
            (drv, "endernet:storage_driver"),
        ):
            server.push(NormalizedEvent.place(k, bid))
        server.tick()

        ref = server.registry.get(drv).ref
        ctx = server._sync_context_of("p1", ref)
        self.assertIsNotNone(ctx)
        self.assertIsNotNone(ctx.blocker)
        self.assertEqual(ctx.blocker[0], Reason.CONTROLLER_CONFLICT)

    def test_production_power_blocks_unadmitted_machine_behind_non_passthrough(self):
        """回归：加工机未获准入（例如挂在未入线或无带宽路径位置）时 `_production_power` 返回 False，与设备离线状态一致。"""
        server = ServerBootstrap(world=_FakeWorld(), energy_policy=EnergyPolicy.dev_stand_in())
        server.start(bind_engine=False)
        bb = NodeKey(0, 0, 64, 0)
        ctrl = NodeKey(0, 0, 65, 0)
        pwr = NodeKey(0, 0, 63, 0)
        cable = NodeKey(0, 1, 64, 0)
        # 8u 细光缆后放 9 台 1u 通用终端（或直接把充能器放第 10 格，被同线前面的 8u 满载或非透传截断）
        # 使用 1u 终端填满 8u 细光缆，并在末端挂接一台带 1u 需求或将充能器置于未获准线路
        server.push(NormalizedEvent.place(bb, "endernet:network_baseband_8"))
        server.push(NormalizedEvent.place(ctrl, "endernet:ender_network_controller"))
        server.push(NormalizedEvent.place(pwr, "endernet:creative_energy_source"))
        server.push(NormalizedEvent.place(cable, "endernet:ender_cable"))
        # 正常接入线路的充能器：有电且获准
        ok_charger = NodeKey(0, 1, 65, 0)
        server.push(NormalizedEvent.place(ok_charger, CHARGER_ID))
        # 并行处理器不透传带宽，挂在它后面的连接器/充能器在同分量但无带宽路径（admission.ok is False）
        conn = NodeKey(0, 2, 64, 0)
        proc = NodeKey(0, 3, 64, 0)
        conn2 = NodeKey(0, 4, 64, 0)
        blocked_charger = NodeKey(0, 5, 64, 0)
        server.push(NormalizedEvent.place(conn, "endernet:parallel_processor_connector"))
        server.push(NormalizedEvent.place(proc, "endernet:parallel_processor"))
        server.push(NormalizedEvent.place(conn2, "endernet:parallel_processor_connector"))
        server.push(NormalizedEvent.place(blocked_charger, CHARGER_ID))
        server.tick()

        self.assertTrue(server._production_power(ok_charger))
        self.assertIs(server.admission.status_of(server.registry.get(blocked_charger).ref).ok, False)
        self.assertFalse(server._production_power(blocked_charger))

    def test_every_device_screen_with_stat_bar_has_status_popup(self):
        """回归：所有包含 device_stat_bar 的设备 UI JSON 都必须包含 device_status_popup（含 bus_fluid_io）。"""
        ui_root = os.path.join(ROOT, "endernet_rp", "ui", "endernet")
        for root_dir, _dirs, files in os.walk(ui_root):
            for fname in files:
                if not fname.endswith(".json"):
                    continue
                fpath = os.path.join(root_dir, fname)
                if os.path.basename(fpath) == "ui_common.json":
                    continue
                with open(fpath, "r", encoding="utf-8") as handle:
                    raw = handle.read()
                if "device_stat_bar" not in raw:
                    continue
                has_popup = (
                    "device_status_window_basic" in raw
                    or "device_status_popup" in raw
                    or "endernet_mb_common.dashboard_content" in raw
                    or "endernet_mb_common.status_popup" in raw
                    or "endernet_terminal_inventory." in raw
                )
                self.assertTrue(has_popup, "缺少设备状态弹窗: %s" % fpath)


if __name__ == "__main__":
    unittest.main()
