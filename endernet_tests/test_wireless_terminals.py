# coding=utf-8
"""便携无线终端、多方块交互朝向、网码 UI 完整显示与配置卡中继配对单元测试。"""

import os
import unittest

from endernet.common.channels.cable_intent import (
    ACTION_TUNNEL_INPUT,
    ACTION_TUNNEL_OUTPUT,
    BACKBONE_CORE_ID,
    action_for,
)
from endernet.common.definitions import (
    CONFIG_CARD_ID,
    WIRELESS_CRAFTING_TERMINAL_ID,
    WIRELESS_TEMPLATE_TERMINAL_ID,
    WIRELESS_TERMINAL_ID,
    DefinitionSet,
)
from endernet.common.identity import NodeKey
from endernet.common.protocol import (
    VIEW_ITEM,
    CommandKind,
    CommandSource,
    DeviceCommand,
    Reason,
    SessionOpen,
    SyncEnvelope,
)
from endernet.common.resources import ResourceKey
from endernet.server.adapters.channels.multiblock_hologram import facing_from_interaction
from endernet.server.bootstrap import (
    CRAFTING_TERMINAL_DEVICE_ID,
    TEMPLATE_TERMINAL_DEVICE_ID,
    ServerBootstrap,
)
from endernet.server.crafting.terminals import INPUT_SLOT
from endernet.server.devices.tunnels import (
    CARD_DATA_KEY,
    CARD_KIND_BACKBONE,
    REASON_BACKBONE_COPIED,
    REASON_BACKBONE_PAIRED,
)
from endernet.server.devices.wireless_terminals import (
    WIRELESS_DATA_KEY,
    WirelessTerminalService,
)
from endernet.common.multiblock_palette import BLUEPRINTS_BY_ID
from endernet.server.multiblock.machines import BackboneMatrixMachine, MachineState
from endernet.server.multiblock.manager import MultiblockManager
from endernet.server.network import EnergyPolicy
from endernet.server.runtime import NormalizedEvent
from testsupport import FakePlayerInventoryProvider


class _FakeReader(object):
    def __init__(self):
        self.blocks = {}
        self.facings = {}

    def put_blueprint(self, dim, core, bp_id, variant=None, facing="south"):
        bp = BLUEPRINTS_BY_ID[bp_id]
        pal = None
        for v in bp.variants:
            if variant is None or v.variant_id == variant:
                pal = v
                break
        for pos, bid in pal.canonical_blocks(core, facing=facing).items():
            self.blocks[(dim, pos)] = bid
        self.facings[(dim, core)] = facing

    def get_facing(self, dim, pos):
        return self.facings.get((dim, pos), "south")

    def is_chunk_loaded(self, dim, cx, cz):
        return True

    def read_box(self, dim, min_pos, max_pos):
        out = {}
        for x in range(min_pos[0], max_pos[0] + 1):
            for y in range(min_pos[1], max_pos[1] + 1):
                for z in range(min_pos[2], max_pos[2] + 1):
                    out[(x, y, z)] = self.blocks.get((dim, (x, y, z)), "minecraft:air")
        return out


class _FakeItemExchange(object):
    def __init__(self):
        self.data = {}
        self.tips = {}

    def held_data(self, player_id, item_id, key):
        return dict(self.data.get((player_id, item_id, key), {}))

    def set_held_data(self, player_id, item_id, key, value, tip=""):
        if value is None:
            self.data.pop((player_id, item_id, key), None)
        else:
            self.data[(player_id, item_id, key)] = dict(
                (str(k), str(v)) for k, v in dict(value).items()
            )
        self.tips[(player_id, item_id)] = tip
        return True


class _FakeContext(object):
    def __init__(self, player_id, dim, pos, block):
        self.player_id = player_id
        self.dimension = dim
        self.record = None
        self.hit = None
        self.intent = type("Intent", (object,), {"pos": pos, "block": block})()


class TestMultiblockFacingAndUi(unittest.TestCase):
    def test_facing_from_interaction_horizontal_face_and_vertical_fallback(self):
        self.assertEqual(facing_from_interaction("east", (0, 0, 0), (5, 0, 0)), "east")
        self.assertEqual(facing_from_interaction("north", (0, 0, 0), (0, 0, -5)), "north")
        self.assertEqual(facing_from_interaction("west", (0, 0, 0), (-5, 0, 0)), "west")
        self.assertEqual(facing_from_interaction("south", (0, 0, 0), (0, 0, 5)), "south")
        # 点击顶/底面时按玩家相对核心的水平向量推断
        self.assertEqual(facing_from_interaction("up", (10, 60, 20), (16, 63, 21)), "east")
        self.assertEqual(facing_from_interaction("down", (10, 60, 20), (4, 60, 20)), "west")
        self.assertEqual(facing_from_interaction("", (10, 60, 20), (10, 61, 14)), "north")
        self.assertEqual(facing_from_interaction("", (10, 60, 20), (10, 61, 26)), "south")

    def test_backbone_panel_does_not_truncate_network_code(self):
        # 校验 BackboneMatrixMachine.ui_data 与状态行输出完整网码与信号半径，
        # 且客户端面板代码不再把 network_code 截断到 12 字符（EN-(0,-60,30) 长度 13）。
        bp = BLUEPRINTS_BY_ID["backbone"]
        m = BackboneMatrixMachine(NodeKey(0, 0, -60, 30), bp)
        m.formed = True
        m.mode = "master"
        m.accelerator_count = 3
        ui = m.ui_data()
        self.assertEqual(ui["network_code"], "EN-(0,-60,30)")
        self.assertEqual(ui["signal_range"], 160)
        lines = u"\n".join(m.status_lines())
        self.assertIn(u"EN-(0,-60,30)", lines)
        self.assertIn(u"160", lines)

        panels_path = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "endernet_bp", "endernet_scripts", "endernet", "client", "ui", "devices", "multiblock_panels.py",
        )
        with open(panels_path, "rb") as fh:
            src = fh.read().decode("utf-8")
        self.assertNotIn('_truncate(d.get("network_code") or "-", 12)', src)
        self.assertIn("_truncate(code_val, 24)", src)


class TestConfigCardRelayPairing(unittest.TestCase):
    def test_action_for_config_card_on_backbone_core(self):
        self.assertEqual(action_for(CONFIG_CARD_ID, True, BACKBONE_CORE_ID), ACTION_TUNNEL_INPUT)
        self.assertEqual(action_for(CONFIG_CARD_ID, False, BACKBONE_CORE_ID), ACTION_TUNNEL_OUTPUT)

    def test_copy_master_code_and_pair_relay(self):
        reader = _FakeReader()
        reader.put_blueprint(0, (0, 60, 0), "backbone", variant="master_spire")
        reader.put_blueprint(1, (20, 60, 0), "backbone", variant="relay_tower")

        server = ServerBootstrap(multiblock_reader=reader)
        server.multiblocks.on_block_placed(0, (0, 60, 0), BACKBONE_CORE_ID, facing="south")
        server.multiblocks.on_block_placed(1, (20, 60, 0), BACKBONE_CORE_ID, facing="south")
        server.multiblocks.detector.flush_dirty()

        items = _FakeItemExchange()
        server.tunnels.items = items

        res_copy = server.tunnels.card_input(_FakeContext("p1", 0, (0, 60, 0), BACKBONE_CORE_ID))
        self.assertTrue(res_copy.ok)
        self.assertEqual(res_copy.reason, REASON_BACKBONE_COPIED)
        saved_card = items.held_data("p1", CONFIG_CARD_ID, CARD_DATA_KEY)
        self.assertEqual(saved_card["kind"], CARD_KIND_BACKBONE)
        self.assertEqual(saved_card["code"], "EN-(0,60,0)")

        res_pair = server.tunnels.card_output(_FakeContext("p1", 1, (20, 60, 0), BACKBONE_CORE_ID))
        self.assertTrue(res_pair.ok)
        self.assertEqual(res_pair.reason, REASON_BACKBONE_PAIRED)
        relay = server.multiblocks.machine_at(NodeKey(1, 20, 60, 0))
        self.assertEqual(relay.paired_master_code, "EN-(0,60,0)")


class TestWirelessTerminalService(unittest.TestCase):
    def setUp(self):
        self.defs = DefinitionSet()
        self.reader = _FakeReader()
        self.reader.put_blueprint(0, (0, 60, 0), "backbone", variant="master_spire")
        self.reader.put_blueprint(1, (50, 60, 50), "backbone", variant="relay_tower")
        self.mbm = MultiblockManager(self.reader)
        self.mbm.on_block_placed(0, (0, 60, 0), BACKBONE_CORE_ID, facing="south")
        self.mbm.on_block_placed(1, (50, 60, 50), BACKBONE_CORE_ID, facing="south")
        self.mbm.detector.flush_dirty()
        self.master = self.mbm.machine_at(NodeKey(0, 0, 60, 0))
        self.relay = self.mbm.machine_at(NodeKey(1, 50, 60, 50))
        self.master.state = MachineState.ONLINE
        self.relay.state = MachineState.ONLINE
        self.relay.bind_to_master(self.master.network_code)
        self.items = _FakeItemExchange()
        self.svc = WirelessTerminalService(self.defs, self.mbm, self.items)

    def test_strict_t4_master_only_binding(self):
        # 1. 非骨干位置 / 未成型核心拒绑
        ok, msg = self.svc.bind_to_core("p1", WIRELESS_TERMINAL_ID, 0, (99, 60, 99))
        self.assertFalse(ok)
        self.assertIn(u"4 级终界骨干主控", msg)

        # 2. 中继塔拒绑
        ok, msg = self.svc.bind_to_core("p1", WIRELESS_TERMINAL_ID, 1, (50, 60, 50))
        self.assertFalse(ok)
        self.assertIn(u"中继塔不可直接绑定", msg)

        # 3. 4 级主控核心绑定成功并写入 userData
        ok, msg = self.svc.bind_to_core("p1", WIRELESS_TERMINAL_ID, 0, (0, 60, 0))
        self.assertTrue(ok)
        raw = self.items.held_data("p1", WIRELESS_TERMINAL_ID, WIRELESS_DATA_KEY)
        self.assertEqual(raw["dim"], "0")
        self.assertEqual((raw["x"], raw["y"], raw["z"]), ("0", "60", "0"))
        self.assertEqual(raw["code"], "EN-(0,60,0)")

    def test_signal_coverage_master_and_cross_dim_relay(self):
        self.svc.bind_to_core("p1", WIRELESS_TERMINAL_ID, 0, (0, 60, 0))
        # 主骨干 3 颗加速核 -> 64 + 3*32 = 160 格
        self.assertEqual(self.master.signal_range(), 160)

        # 同维 100 格内：可用
        cov_ok = self.svc.evaluate_coverage(self.master.core_key, 0, (100, 60, 0))
        self.assertTrue(cov_ok.ok)
        self.assertFalse(cov_ok.via_relay)

        # 同维 200 格：超范围
        cov_far = self.svc.evaluate_coverage(self.master.core_key, 0, (200, 60, 0))
        self.assertFalse(cov_far.ok)
        self.assertEqual(cov_far.reason, Reason.OUT_OF_RANGE)

        # 下界已配对中继塔 50 格内：跨维可用
        cov_nether = self.svc.evaluate_coverage(self.master.core_key, 1, (80, 60, 50))
        self.assertTrue(cov_nether.ok)
        self.assertTrue(cov_nether.via_relay)

        # 末地无配对中继塔：不可用
        cov_end = self.svc.evaluate_coverage(self.master.core_key, 2, (0, 60, 0))
        self.assertFalse(cov_end.ok)
        self.assertEqual(cov_end.reason, Reason.OUT_OF_RANGE)

        # 主骨干离线：即使在范围内也不可用
        self.master.state = MachineState.OFFLINE_NO_POWER
        cov_off = self.svc.evaluate_coverage(self.master.core_key, 0, (5, 60, 0))
        self.assertFalse(cov_off.ok)


class TestWirelessTerminalBootstrapIntegration(unittest.TestCase):
    def _build_live_network(self):
        reader = _FakeReader()
        reader.put_blueprint(0, (0, 60, 10), "backbone", variant="master_spire")
        # 耦合口在 (0, 60, 6)，其邻格接基带 (0, 60, 5) + 创造能源 (1, 60, 5) + 常规终端 (0, 60, 4)
        player_dim = {"p1": 0, "p2": 0}
        player_pos = {"p1": (10.0, 60.0, 10.0), "p2": (12.0, 60.0, 10.0)}
        inv_provider = FakePlayerInventoryProvider()

        server = ServerBootstrap(
            energy_policy=EnergyPolicy.dev_stand_in(),
            multiblock_reader=reader,
            inventory_provider=inv_provider,
            player_dimension=lambda pid: player_dim.get(pid),
            player_position=lambda pid: player_pos.get(pid),
        )
        server.start(bind_engine=False)

        # 注册耦合口 (0,60,6) + 32u基带 (0,60,5) + 创造能源 (1,60,5) + 常规终端 (0,60,4)
        for pos, bid in (
            ((0, 60, 6), "endernet:baseband_coupling_port"),
            ((0, 60, 5), "endernet:network_baseband_32"),
            ((1, 60, 5), "endernet:creative_energy_source"),
            ((0, 60, 4), "endernet:common_terminal"),
        ):
            server.push(NormalizedEvent.place(NodeKey(0, *pos), bid))

        server.multiblocks.on_block_placed(0, (0, 60, 10), BACKBONE_CORE_ID, facing="south")
        for _ in range(5):
            server.drive_once()

        return server, inv_provider, player_dim, player_pos

    def test_wireless_sessions_isolation_range_kick_and_item_return(self):
        server, inv_provider, player_dim, player_pos = self._build_live_network()
        items = _FakeItemExchange()
        server.wireless_terminals.items = items

        master_key = NodeKey(0, 0, 60, 10)
        master = server.multiblocks.machine_at(master_key)
        self.assertTrue(master.formed)
        self.assertEqual(master.state, MachineState.ONLINE)

        # 绑定两位玩家的便携合成/样板终端
        ok1, _ = server.wireless_terminals.bind_to_core("p1", WIRELESS_CRAFTING_TERMINAL_ID, 0, (0, 60, 10))
        ok2, _ = server.wireless_terminals.bind_to_core("p2", WIRELESS_CRAFTING_TERMINAL_ID, 0, (0, 60, 10))
        ok3, _ = server.wireless_terminals.bind_to_core("p1", WIRELESS_TEMPLATE_TERMINAL_ID, 0, (0, 60, 10))
        self.assertTrue(ok1 and ok2 and ok3)

        # 打开两位玩家的便携合成终端 -> 各自获得独立 DeviceRef 与独立九宫格
        ok, ui1, params1, _ = server.wireless_terminals.prepare_open(
            "p1", WIRELESS_CRAFTING_TERMINAL_ID, 0, player_pos["p1"]
        )
        self.assertTrue(ok)
        self.assertEqual(ui1, "endernet_crafting_terminal_panel.main")
        ok, ui2, params2, _ = server.wireless_terminals.prepare_open(
            "p2", WIRELESS_CRAFTING_TERMINAL_ID, 0, player_pos["p2"]
        )
        self.assertTrue(ok)

        ref1 = server.wireless_terminals.refs_of_player("p1")[0]
        ref2 = server.wireless_terminals.refs_of_player("p2")[0]
        self.assertNotEqual(ref1, ref2)
        self.assertEqual(server._terminal_kind_of(ref1), CRAFTING_TERMINAL_DEVICE_ID)
        self.assertEqual(server._terminal_kind_of(ref2), CRAFTING_TERMINAL_DEVICE_ID)

        # 校验 SessionContext 在范围内通过并可实际通过主控准入链提交命令
        ctx1 = server._sync_context_of("p1", ref1)
        self.assertIsNotNone(ctx1)
        self.assertTrue(ctx1.network_workable)
        self.assertIsNone(ctx1.blocker)
        env_open = SyncEnvelope(SessionOpen("s1", ref1, 0), view_kind=VIEW_ITEM)
        session1, check1 = server.sync.registry.open(env_open, ctx1, 1)
        self.assertTrue(check1.ok)
        self.assertIsNotNone(session1)

        cmd = DeviceCommand(
            "req_wt_1",
            CommandKind.STATUS,
            CommandSource("p1", ref1, 0, distance_ok=True, session_id=session1.session_id),
        )
        cmd_res = server.submit_command(cmd)
        self.assertTrue(cmd_res.is_applied())
        wt_status = server._sync_status_of(ref1)
        self.assertTrue(wt_status.is_online)
        self.assertTrue(wt_status.ui_applicable)
        self.assertEqual(wt_status.generation, ref1.generation)
        self.assertEqual(wt_status.device_id, CRAFTING_TERMINAL_DEVICE_ID)

        # 校验玩家放入便携合成格的实物在关闭会话时自动归还背包，零丢物
        iron = ResourceKey.item("minecraft:iron_ingot")
        grid1 = server.workbench.grid_for(ref1)
        grid1.set_slot(0, iron, 4)
        self.assertEqual(grid1.entry(0), (iron, 4))

        # 同样放一张空白样板进便携样板终端
        ok_t, ui_t, _, _ = server.wireless_terminals.prepare_open(
            "p1", WIRELESS_TEMPLATE_TERMINAL_ID, 0, player_pos["p1"]
        )
        self.assertTrue(ok_t)
        self.assertEqual(ui_t, "endernet_template_terminal_panel.main")
        tref = [r for r in server.wireless_terminals.refs_of_player("p1")
                if server._terminal_kind_of(r) == TEMPLATE_TERMINAL_DEVICE_ID][0]
        tstate = server.templates.state_for(tref)
        blank = ResourceKey.item("endernet:blank_template")
        tstate.slots.set_slot(INPUT_SLOT, blank, 3)

        # 玩家离开覆盖范围 -> 会话复检被拒（OUT_OF_RANGE）
        player_pos["p1"] = (300.0, 60.0, 10.0)
        ctx_far = server._sync_context_of("p1", ref1)
        self.assertFalse(ctx_far.network_workable)
        self.assertEqual(ctx_far.blocker[0], Reason.OUT_OF_RANGE)

        # 关掉会话 -> 合成格里的 4 个铁锭归还 p1 背包
        server.sync.close_session(session1.session_id, "out_of_range")
        self.assertIsNone(grid1.entry(0))
        self.assertEqual(
            sum(c for k, c in inv_provider.endpoint_of("p1").items if k == iron), 4
        )

        # 玩家离线 -> 样板终端槽里的 3 张空白样板归还 p1 背包
        server._on_player_leave("p1")
        self.assertEqual(
            sum(c for k, c in inv_provider.endpoint_of("p1").items if k == blank), 3
        )
        self.assertEqual(server.wireless_terminals.refs_of_player("p1"), [])


if __name__ == "__main__":
    unittest.main()
