# coding=utf-8
"""多方块端口与宿主多方块状态一致性大审查回归测试（覆盖 12 项设计缺陷）。"""

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "endernet_bp", "endernet_scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
if os.path.dirname(os.path.abspath(__file__)) not in sys.path:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from endernet.common.identity import NodeKey
from endernet.common.multiblock_palette import AIR_BLOCK_ID, BLUEPRINTS_BY_ID
from endernet.server.adapters.channels.multiblock_ui import (
    MultiblockUiService,
    build_multiblock_snapshot,
    build_port_snapshot,
)
from endernet.server.adapters.multiblock import drain_port_containers
from endernet.server.bootstrap import ServerBootstrap
from endernet.server.multiblock.machines import (
    BackboneMatrixMachine,
    ChunkAnchorMachine,
    EntropyReactorMachine,
    MachineState,
    NanoMatrixMachine,
    SingularityStabilizerMachine,
)
from endernet.server.network import EnergyPolicy
from endernet.client.ui.device_status import model as status_model
from test_multiblock import FakeBlockWorld, FakeKeepalive, MemoryStateStore, _FakePortSlots


class _StatusMsg(object):
    ui_applicable = True

    def __init__(self, payload):
        self._p = dict(payload)
        self.online = bool(self._p.get("online"))
        self.state_text = self._p.get("state_text") or (u"在线" if self.online else u"离线")
        self.master_instance_id = "mb" if self._p.get("master_ok") else ""
        self.bandwidth_ok = self._p.get("bandwidth_ok")
        self.power_ok = self._p.get("power_ok")
        self.reasons = tuple(self._p.get("reasons") or ())
        self.generation = None

    def to_dict(self):
        return dict(self._p)


class TestMultiblockPortStateAudit(unittest.TestCase):
    def _new_server(self):
        world = FakeBlockWorld()
        store = MemoryStateStore()
        keepalive = FakeKeepalive()
        server = ServerBootstrap(
            energy_policy=EnergyPolicy.dev_stand_in(),
            multiblock_reader=world,
            multiblock_keepalive=keepalive,
            multiblock_state_store=store,
        )
        server.start(bind_engine=False)
        return server, world

    def _reg_mb_ports(self, server, blocks, dim=0):
        for pos, bid in blocks.items():
            if server.definitions.has(bid):
                server.registry.register(NodeKey.from_tuple(dim, pos), bid)

    def _connect_cable_path(self, server, occupied, start, end, cable_id="endernet:ender_dense_cable"):
        x0, y0, z0 = start
        x1, y1, z1 = end
        coords = []
        step_x = 1 if x1 >= x0 else -1
        for x in range(x0, x1 + step_x, step_x):
            coords.append((x, y0, z0))
        step_y = 1 if y1 >= y0 else -1
        for y in range(y0, y1 + step_y, step_y):
            coords.append((x1, y, z0))
        step_z = 1 if z1 >= z0 else -1
        for z in range(z0, z1 + step_z, step_z):
            coords.append((x1, y1, z))
        for pos in coords:
            if (0, pos[0], pos[1], pos[2]) in occupied:
                continue
            k = NodeKey(0, pos[0], pos[1], pos[2])
            if server.registry.get(k) is None:
                server.registry.register(k, cable_id)

    def test_unwired_reactor_and_io_port_never_claim_powered(self):
        server, world = self._new_server()
        try:
            b_er = world.build_blueprint(0, "entropy_reactor", (0, 64, 0), variant_id="er_a", manager=server.multiblocks)
            self._reg_mb_ports(server, b_er)
            server.topology.mark_all_dirty()
            server.tick()
            server.tick()

            er = server.multiblocks.machine_at(NodeKey(0, 0, 64, 0))
            self.assertIsInstance(er, EntropyReactorMachine)
            self.assertEqual(er.state, MachineState.OFFLINE_NO_NETWORK)
            self.assertFalse(er.network_powered)

            core_snap = build_multiblock_snapshot(er, server=server)
            self.assertIsNone(core_snap["energy"])
            self.assertFalse(core_snap["device_status"]["online"])
            self.assertFalse(core_snap["device_status"]["power_ok"])
            self.assertFalse(core_snap["device_status"]["master_ok"])
            self.assertFalse(core_snap["device_status"]["bandwidth_ok"])

            # 通过 UI 状态模型校验弹窗三行：绝不能出现绿色“能源充足”
            m = status_model.DeviceStatusModel(None)
            m.apply(_StatusMsg(core_snap["device_status"]))
            self.assertEqual(m.energy_mask(), status_model.MASK_OFFLINE)
            self.assertNotIn("能源充足", m.energy_text())
            self.assertIn("未接入网络", m.energy_text())

            # 打开其多方块物流端口：状态与核心 100% 一致
            io_coord = sorted(er.functional_poses["endernet:multiblock_io_port"])[0]
            port_snaps = []
            ui = MultiblockUiService(server, publish=lambda _p, s: port_snaps.append(s))
            ui.open_port_for_player("p1", NodeKey(0, io_coord[0], io_coord[1], io_coord[2]), "endernet:multiblock_io_port")
            ps = port_snaps[-1]
            self.assertIsNone(ps["energy"])
            self.assertFalse(ps["device_status"]["online"])
            self.assertFalse(ps["device_status"]["power_ok"])
        finally:
            server.stop()

    def test_unwired_master_backbone_never_claims_master_ok_and_uses_baseband_hint(self):
        server, world = self._new_server()
        try:
            b_bm = world.build_blueprint(0, "backbone", (0, 64, 0), variant_id="master_spire", manager=server.multiblocks)
            self._reg_mb_ports(server, b_bm)
            server.topology.mark_all_dirty()
            server.tick()
            server.tick()

            bm = server.multiblocks.machine_at(NodeKey(0, 0, 64, 0))
            self.assertIsInstance(bm, BackboneMatrixMachine)
            self.assertEqual(bm.state, MachineState.OFFLINE_NO_NETWORK)
            self.assertFalse(bm.controller_tier_ok)

            snap = build_multiblock_snapshot(bm, server=server)
            self.assertFalse(snap["device_status"]["master_ok"])
            self.assertFalse(snap["device_status"]["power_ok"])
            self.assertIsNone(snap["energy"])
            m = status_model.DeviceStatusModel(None)
            m.apply(_StatusMsg(snap["device_status"]))
            self.assertEqual(m.master_mask(), status_model.MASK_OFFLINE)
            self.assertIn("基带耦合端口", m.net_text())
        finally:
            server.stop()

    def test_creative_source_without_controller_never_powers_multiblock(self):
        server, world = self._new_server()
        try:
            b_nm = world.build_blueprint(0, "nano_matrix", (0, 64, 0), variant_id="nm_5x5_std", manager=server.multiblocks)
            self._reg_mb_ports(server, b_nm)
            server.multiblocks.detector.flush_dirty()
            nm = server.multiblocks.machine_at(NodeKey(0, 0, 64, 0))
            np_coord = sorted(nm.functional_poses["endernet:multiblock_network_port"])[0]
            # 紧贴网络端口放光缆和创造能量源，但不放主控也不放基带
            tap = (np_coord[0] - 1, np_coord[1], np_coord[2])
            src = (np_coord[0] - 2, np_coord[1], np_coord[2])
            server.registry.register(NodeKey.from_tuple(0, tap), "endernet:ender_dense_cable")
            server.registry.register(NodeKey.from_tuple(0, src), "endernet:creative_energy_source")
            server.topology.mark_all_dirty()
            server.tick()
            server.tick()

            self.assertFalse(nm.network_powered)
            self.assertFalse(nm.network_runnable)
            self.assertNotEqual(nm.state, MachineState.ONLINE)

            snap = build_multiblock_snapshot(nm, server=server)
            self.assertIsNone(snap["energy"])
            self.assertFalse(snap["device_status"]["power_ok"])
            self.assertFalse(snap["device_status"]["online"])
            m = status_model.DeviceStatusModel(None)
            m.apply(_StatusMsg(snap["device_status"]))
            self.assertEqual(m.energy_mask(), status_model.MASK_OFFLINE)
            self.assertNotIn("能源充足", m.energy_text())
        finally:
            server.stop()

    def test_multiblock_network_port_device_status_matches_multiblock_state(self):
        server, world = self._new_server()
        try:
            # 1. 孤立未归属多方块的 multiblock_network_port 接入可运行有电网络 -> 必须离线
            server.registry.register(NodeKey(0, 0, 64, 0), "endernet:network_baseband_32")
            server.registry.register(NodeKey(0, 0, 65, 0), "endernet:dos_network_controller")
            server.registry.register(NodeKey(0, 0, 63, 0), "endernet:creative_energy_source")
            orphan_port = NodeKey(0, 1, 64, 0)
            server.registry.register(orphan_port, "endernet:multiblock_network_port")
            server.topology.mark_all_dirty()
            server.tick()
            server.tick()

            orphan_rec = server.registry.get(orphan_port)
            st = server.runtimes.device_status(orphan_rec.ref)
            self.assertFalse(st.is_online)
            self.assertTrue(any("未归属已成型" in (r.detail or "") for r in st.reasons))

            # 2. 成型纳米装配矩阵（需 4 级主控）接入 1 级小型控制器网络 -> 端口同样离线
            b_nm = world.build_blueprint(0, "nano_matrix", (10, 64, 0), variant_id="nm_5x5_std", manager=server.multiblocks)
            self._reg_mb_ports(server, b_nm)
            server.multiblocks.detector.flush_dirty()
            nm = server.multiblocks.machine_at(NodeKey(0, 10, 64, 0))
            p_nm = sorted(nm.functional_poses["endernet:multiblock_network_port"])[0]
            occupied = set(world.blocks.keys())
            tap = next(
                (p_nm[0] + dx, p_nm[1] + dy, p_nm[2] + dz)
                for dx, dy, dz in ((-1, 0, 0), (1, 0, 0), (0, 0, -1), (0, 0, 1))
                if (0, p_nm[0] + dx, p_nm[1] + dy, p_nm[2] + dz) not in occupied
            )
            self._connect_cable_path(server, occupied, (0, 64, -1), (0, 64, -5))
            self._connect_cable_path(server, occupied, (0, 64, -5), (tap[0], 64, -5))
            self._connect_cable_path(server, occupied, (tap[0], 64, -5), tap)
            server.topology.mark_all_dirty()
            server.tick()
            server.tick()

            self.assertEqual(nm.state, MachineState.OFFLINE_NO_CONTROLLER)
            nm_port_rec = server.registry.get(NodeKey.from_tuple(0, p_nm))
            st_nm = server.runtimes.device_status(nm_port_rec.ref)
            self.assertFalse(st_nm.is_online)
        finally:
            server.stop()

    def test_dual_network_ports_cannot_bypass_bandwidth_with_zero_u_secondary_port(self):
        server, world = self._new_server()
        try:
            # 搭主骨干 + 反应堆 + 奇点(8u) + 带两个网络端口的纳米矩阵(8u)
            b_bm = world.build_blueprint(0, "backbone", (0, 64, 0), variant_id="master_spire", manager=server.multiblocks)
            b_sg = world.build_blueprint(0, "singularity", (14, 64, 0), variant_id="sg_t4", manager=server.multiblocks)
            b_nm = world.build_blueprint(0, "nano_matrix", (28, 64, 0), variant_id="nm_5x5_std", manager=server.multiblocks)

            # 给纳米矩阵再多装一个 multiblock_network_port（把底环另一侧合金框架换成网络端口）
            nm_ports_before = [pos for pos, bid in b_nm.items() if bid == "endernet:multiblock_network_port"]
            second_port = (28 + 2, 64, 0 - 2)  # 东侧底环外边 (x=4, y=0, z=2) -> core(2,0,4) 相对 (+2,0,-2)
            world.set_block(0, second_port, "endernet:multiblock_network_port")
            server.multiblocks.on_block_placed(0, second_port, "endernet:multiblock_network_port")
            b_nm[second_port] = "endernet:multiblock_network_port"

            for b in (b_bm, b_sg, b_nm):
                self._reg_mb_ports(server, b)
            server.multiblocks.detector.flush_dirty()

            bm = server.multiblocks.machine_at(NodeKey(0, 0, 64, 0))
            sg = server.multiblocks.machine_at(NodeKey(0, 14, 64, 0))
            nm = server.multiblocks.machine_at(NodeKey(0, 28, 64, 0))
            self.assertTrue(nm.formed)
            self.assertGreaterEqual(len(nm.functional_poses["endernet:multiblock_network_port"]), 2)

            p_cp = bm.functional_poses["endernet:baseband_coupling_port"][0]
            bb_pos = (p_cp[0], p_cp[1], p_cp[2] - 1)
            server.registry.register(NodeKey.from_tuple(0, bb_pos), "endernet:network_baseband_32")
            server.registry.register(NodeKey(0, bb_pos[0], bb_pos[1] - 1, bb_pos[2]), "endernet:creative_energy_source")
            sg.feed_mass("endernet:hyper_mass_core", 4)
            sg.feed_mass("endernet:resonance_stabilizer_crystal", 4)

            # 用一根 8u 玻璃光缆把奇点(8u) 和 纳米矩阵的第二个端口(second_port) 接到基带
            # 同时给纳米矩阵的第一个端口(nm_ports_before[0]) 接一根死光缆（诱发旧逻辑把 8u 需求挂到死端口上）
            dead_port = nm_ports_before[0]
            server.registry.register(NodeKey(0, dead_port[0] - 1, dead_port[1], dead_port[2]), "endernet:ender_glass_cable")

            occupied = set(world.blocks.keys())
            p_sg = sorted(sg.functional_poses["endernet:multiblock_network_port"])[0]
            self._connect_cable_path(server, occupied, (bb_pos[0], 64, -7), (p_sg[0], 64, -7), "endernet:ender_glass_cable")
            self._connect_cable_path(server, occupied, (bb_pos[0], 64, bb_pos[2] - 1), (bb_pos[0], 64, -7), "endernet:ender_glass_cable")
            self._connect_cable_path(server, occupied, (p_sg[0], 64, p_sg[2] - 1), (p_sg[0], 64, -7), "endernet:ender_glass_cable")
            self._connect_cable_path(server, occupied, (p_sg[0], 64, -7), (second_port[0] + 1, 64, -7), "endernet:ender_glass_cable")
            self._connect_cable_path(server, occupied, (second_port[0] + 1, 64, second_port[2]), (second_port[0] + 1, 64, -7), "endernet:ender_glass_cable")

            server.topology.mark_all_dirty()
            for _ in range(4):
                server.tick()

            # 奇点占满 8/8u，纳米矩阵必须被挡下报频道不足，绝不能通过副口 0u 偷渡上线！
            self.assertEqual(sg.state, MachineState.ONLINE)
            self.assertEqual(nm.state, MachineState.OFFLINE_NO_CHANNELS)
            self.assertEqual(nm.active_network_port, NodeKey.from_tuple(0, second_port))
        finally:
            server.stop()

    def test_singularity_unplug_from_stasis_transitions_to_offline_no_network(self):
        world = FakeBlockWorld()
        mgr = ServerBootstrap(
            energy_policy=EnergyPolicy.dev_stand_in(),
            multiblock_reader=world,
        )
        mgr.start(bind_engine=False)
        try:
            world.build_blueprint(0, "singularity", (0, 70, 0), variant_id="sg_t4", manager=mgr.multiblocks)
            mgr.multiblocks.detector.flush_dirty()
            sg = mgr.multiblocks.machine_at(NodeKey(0, 0, 70, 0))
            sg.feed_mass("endernet:hyper_mass_core", 2)
            sg.feed_mass("endernet:resonance_stabilizer_crystal", 2)
            sg.set_network_context(True, 4, connected=True, channels_ok=True, network_runnable=True)
            sg.tick()
            self.assertEqual(sg.state, MachineState.ONLINE)
            self.assertEqual(sg.insert_item("minecraft:diamond", 100), 100)

            # 断电进静滞只读
            sg.alert_ticks_left = 1
            sg.set_network_context(False, 4, connected=True, channels_ok=True, network_runnable=True)
            sg.tick()
            sg.tick()
            self.assertEqual(sg.state, MachineState.STASIS_READONLY)
            self.assertTrue(sg.can_extract())

            # 拔掉网络光缆 -> 立刻切到 OFFLINE_NO_NETWORK，绝不卡死在静滞只读态，库存丝毫无损
            sg.set_network_context(False, 0, connected=False, channels_ok=False, network_runnable=False)
            sg.tick()
            self.assertEqual(sg.state, MachineState.OFFLINE_NO_NETWORK)
            self.assertFalse(sg.can_extract())
            self.assertEqual(sg.storage.get("minecraft:diamond"), 100)
        finally:
            mgr.stop()

    def test_chunk_anchor_io_port_drains_crystals_and_unbound_port_popup_accurate(self):
        server, world = self._new_server()
        try:
            b_ca = world.build_blueprint(0, "chunk_anchor", (0, 64, 0), variant_id="ca_3", manager=server.multiblocks)
            self._reg_mb_ports(server, b_ca)
            server.multiblocks.detector.flush_dirty()
            ca = server.multiblocks.machine_at(NodeKey(0, 0, 64, 0))
            self.assertIsInstance(ca, ChunkAnchorMachine)
            io_coord = sorted(ca.functional_poses["endernet:multiblock_io_port"])[0]
            io_key = NodeKey.from_tuple(0, io_coord)

            slots = _FakePortSlots([
                {"newItemName": "endernet:resonance_stabilizer_crystal", "newAuxValue": 0, "count": 4},
                {"newItemName": "minecraft:dirt", "newAuxValue": 0, "count": 2},
            ])
            drained = drain_port_containers(server.multiblocks, slot_factory=lambda k: slots if k == io_key else _FakePortSlots())
            self.assertEqual(drained, 4)
            self.assertEqual(ca.crystal_buffer, 4)
            self.assertIsNone(slots.read(0))
            self.assertIsNotNone(slots.read(1))

            # 孤立未归属端口弹窗三行：不得出现误导性“能源不足/带宽不足/能源充足”
            unbound = build_port_snapshot(NodeKey(0, 99, 64, 99), "endernet_multiblock_io_port.main", None)
            m = status_model.DeviceStatusModel(None)
            m.apply(_StatusMsg(unbound["device_status"]))
            self.assertEqual(m.energy_mask(), status_model.MASK_OFFLINE)
            self.assertIn("未接入网络", m.energy_text())
            self.assertIn("未接入终界网络", m.net_text())
            self.assertIn("未归属已成型", m.master_text())
        finally:
            server.stop()

    def test_port_close_race_and_client_cache_isolation(self):
        server, world = self._new_server()
        try:
            snaps = []
            ui = MultiblockUiService(server, publish=lambda _p, s: snaps.append(s))
            p1 = NodeKey(0, 1, 64, 1)
            p2 = NodeKey(0, 2, 64, 2)
            ui.open_port_for_player("playerA", p1, "endernet:multiblock_io_port")
            ui.open_port_for_player("playerA", p2, "endernet:multiblock_io_port")
            # 旧端口 p1 迟到的 port_close 不得误删新端口 p2 的 watcher
            ui.handle_action("playerA", {"core_pos": [0, 1, 64, 1], "action": "port_close"})
            self.assertIn("playerA", ui.port_watchers)
            self.assertEqual(ui.port_watchers["playerA"][0], p2)
            # 正确端口 p2 的 port_close 才应清除 watcher
            ui.handle_action("playerA", {"core_pos": [0, 2, 64, 2], "action": "port_close"})
            self.assertNotIn("playerA", ui.port_watchers)
        finally:
            server.stop()

        # 客户端缓存隔离 + MultiblockPanelBase 无 AttributeError
        from endernet.client.channels.multiblock_ui import MultiblockUiClient
        import ast

        class _DummyBus(object):
            def AddEventListener(self, *a):
                pass
            def RemoveEventListener(self, *a):
                pass

        class _DummyEvents(object):
            class CustomC2SEvent(object):
                pass
            class CustomS2CEvent(object):
                pass

        cli = MultiblockUiClient(_DummyBus(), _DummyEvents())
        cli._port_snapshots["s"] = {"core_pos": [0, 2, 64, 2], "port_screen": "s"}
        # 旧屏 pos 不匹配，不得清掉新屏缓存
        cli.clear_port_snapshot("s", expected_pos=[0, 1, 64, 1])
        self.assertIsNotNone(cli.port_snapshot("s"))
        # 匹配 pos 才清除
        cli.clear_port_snapshot("s", expected_pos=[0, 2, 64, 2])
        self.assertIsNone(cli.port_snapshot("s"))

        # 非容器推屏基类 MultiblockPanelBase 不得调用不存在的 pattern_preview 方法
        panels_path = os.path.join(
            SCRIPTS, "endernet", "client", "ui", "devices", "multiblock_panels.py"
        )
        with open(panels_path, "rb") as fh:
            tree = ast.parse(fh.read().decode("utf-8"))
        mb_base = next(
            node for node in tree.body
            if isinstance(node, ast.ClassDef) and node.name == "MultiblockPanelBase"
        )
        called_attrs = set()
        for sub in ast.walk(mb_base):
            if isinstance(sub, ast.Attribute):
                called_attrs.add(sub.attr)
        self.assertNotIn("tick_pattern_preview_backpack", called_attrs)
        self.assertNotIn("reset_pattern_preview_shift", called_attrs)


if __name__ == "__main__":
    unittest.main()
