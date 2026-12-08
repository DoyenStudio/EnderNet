# coding=utf-8
"""终界熵能反应堆闭环、远程信道接入器（32u/64u）与多方块可替换方块/全息兼容专项测试。"""

import unittest

import testsupport  # noqa: F401

from endernet.client.channels.multiblock_hologram import MultiblockHologramClient
from endernet.common.channels.cable_intent import (
    ACTION_TUNNEL_INPUT,
    ACTION_TUNNEL_OUTPUT,
    CONFIG_CARD_ID,
    action_for,
)
from endernet.common.channels.multiblock_hologram import (
    diff_hologram_blocks,
    hologram_lacked_requirements,
)
from endernet.common.definitions import (
    DENSE_CHANNEL_MODEM_ID,
    REMOTE_CHANNEL_MODEM_ID,
)
from endernet.common.identity import NodeKey
from endernet.common.multiblock_palette import (
    AIR_BLOCK_ID,
    BLUEPRINTS_BY_ID,
)
from endernet.server.adapters.multiblock import (
    accepts_multiblock_container_put,
    drain_port_containers,
)
from endernet.server.bootstrap import ServerBootstrap
from endernet.server.devices.remote_modems import modem_root_id
from endernet.server.multiblock import (
    BackboneMatrixMachine,
    EntropyReactorMachine,
    MachineState,
)
from endernet.server.network import EnergyPolicy, ServiceId

from test_multiblock import FakeBlockWorld, _FakePortSlots
from test_multiblock_hologram import _FakeBus, _FakeEvents, _FakeHologramPort


def _place_block(server, dim, pos, device_id):
    nk = NodeKey(dim, pos[0], pos[1], pos[2])
    server.registry.register(nk, device_id)
    server.topology.mark_dirty(nk)
    return server.registry.get(nk)


def _place_multiblock_and_register_ports(server, world, dim, bp_id, core_pos, variant_id=None, facing="south"):
    canonical = world.build_blueprint(
        dim, bp_id, core_pos, variant_id=variant_id, facing=facing, manager=server.multiblocks
    )
    for pos, bid in canonical.items():
        if bid in ("endernet:multiblock_network_port", "endernet:baseband_coupling_port"):
            _place_block(server, dim, pos, bid)
    return canonical


class TestFlexibleMultiblockSlotsAndHologram(unittest.TestCase):
    """验证 7 座多方块科技模组级可替换方块与全息预览绝不误标红。"""

    def test_singularity_ports_freely_swappable_and_early_ring_not_red(self):
        bp = BLUEPRINTS_BY_ID["singularity"]
        core_pos = (0, 64, 0)
        blocks = bp.canonical_blocks(core_pos, variant_id="sg_t1", facing="south")
        # 互换 NP / mp / mi 三个底座端口位置，并提前把一处 T1 框架环替换为引力约束环
        pos_np = [p for p, b in blocks.items() if b == "endernet:multiblock_network_port"][0]
        pos_mi = [p for p, b in blocks.items() if b == "endernet:mass_intake_port"][0]
        pos_mp = [p for p, b in blocks.items() if b == "endernet:singularity_matter_port" and p[1] == 64][0]
        blocks[pos_np] = "endernet:mass_intake_port"
        blocks[pos_mi] = "endernet:singularity_matter_port"
        blocks[pos_mp] = "endernet:multiblock_network_port"
        # 把一个 T1 经纬环上的合金框架提前升级为引力约束环
        ring_cand = [p for p, b in blocks.items() if b == "endernet:ender_alloy_frame" and p[1] > 64][0]
        blocks[ring_cand] = "endernet:gravity_containment_ring"

        res = bp.evaluate(core_pos, blocks, facing="south")
        self.assertTrue(res.formed, res.to_dict())
        self.assertEqual(res.variant_id, "sg_t1")

        missing, wrong = diff_hologram_blocks(
            "singularity", "sg_t1", core_pos, "south", lambda p: blocks.get(p, AIR_BLOCK_ID)
        )
        self.assertEqual(missing, {})
        self.assertEqual(wrong, [])
        lacked = hologram_lacked_requirements(
            "singularity", "sg_t1", core_pos, "south", lambda p: blocks.get(p, AIR_BLOCK_ID)
        )
        self.assertEqual(lacked, {})

    def test_quantum_cluster_and_industrial_matrix_allow_frame_placeholders_and_upper_ports(self):
        # 1. 量子算力集群：仅装 1 块内存单元，其余 38 个刀片位全用合金框架占位，且网口放到角柱中段
        qc = BLUEPRINTS_BY_ID["quantum_cluster"]
        core_pos = (10, 64, 10)
        blocks = qc.canonical_blocks(core_pos, variant_id="qc_5x5", facing="south")
        blade_ids = (
            "endernet:quantum_memory_unit",
            "endernet:quantum_parallel_unit",
            "endernet:quantum_coupler",
            "endernet:entangled_memory_unit",
            "endernet:entangled_parallel_unit",
        )
        kept = False
        for p, b in list(blocks.items()):
            if b in blade_ids:
                if not kept:
                    blocks[p] = "endernet:quantum_memory_unit"
                    kept = True
                else:
                    blocks[p] = "endernet:ender_alloy_frame"
            elif b == "endernet:multiblock_network_port":
                blocks[p] = "endernet:ender_alloy_frame"
        # 把网口换到角柱 y=66
        pillar_pos = (core_pos[0] - 2, core_pos[1] + 2, core_pos[2] - 4)
        blocks[pillar_pos] = "endernet:multiblock_network_port"

        res = qc.evaluate(core_pos, blocks, facing="south")
        self.assertTrue(res.formed, res.to_dict())
        missing, wrong = diff_hologram_blocks(
            "quantum_cluster", "qc_5x5", core_pos, "south", lambda p: blocks.get(p, AIR_BLOCK_ID)
        )
        self.assertEqual(missing, {})
        self.assertEqual(wrong, [])

        # 去掉最后一块算力刀片 -> 应因缺少必需算力单元而不成型，且全息提示 lacked 非空
        for p, b in list(blocks.items()):
            if b == "endernet:quantum_memory_unit":
                blocks[p] = "endernet:ender_alloy_frame"
        res_empty = qc.evaluate(core_pos, blocks, facing="south")
        self.assertFalse(res_empty.formed)
        self.assertTrue(res_empty.lacked_blocks)
        lacked = hologram_lacked_requirements(
            "quantum_cluster", "qc_5x5", core_pos, "south", lambda p: blocks.get(p, AIR_BLOCK_ID)
        )
        self.assertTrue(lacked)

        # 2. 工业加工矩阵：仅放 1 颗压印核心，其余 10 格用框架占位，玻璃换框架，端口放角柱
        im = BLUEPRINTS_BY_ID["industrial_matrix"]
        im_core = (30, 64, 10)
        ib = im.canonical_blocks(im_core, variant_id="im_5x5", facing="south")
        proc_ids = (
            "endernet:proc_inscriber_core",
            "endernet:proc_charger_core",
            "endernet:proc_infuser_core",
            "endernet:proc_hot_press_core",
            "endernet:proc_fabricator_core",
        )
        kept_p = False
        for p, b in list(ib.items()):
            if b in proc_ids:
                if not kept_p:
                    ib[p] = "endernet:proc_inscriber_core"
                    kept_p = True
                else:
                    ib[p] = "endernet:ender_alloy_frame"
            elif b in ("endernet:quantum_glass", "endernet:multiblock_network_port", "endernet:multiblock_io_port"):
                ib[p] = "endernet:ender_alloy_frame"
        ib[(im_core[0] - 1, im_core[1] + 2, im_core[2] - 3)] = "endernet:multiblock_network_port"
        ib[(im_core[0] + 1, im_core[1] + 2, im_core[2] - 3)] = "endernet:multiblock_io_port"
        res_im = im.evaluate(im_core, ib, facing="south")
        self.assertTrue(res_im.formed, res_im.to_dict())
        missing, wrong = diff_hologram_blocks(
            "industrial_matrix", "im_5x5", im_core, "south", lambda p: ib.get(p, AIR_BLOCK_ID)
        )
        self.assertEqual(missing, {})
        self.assertEqual(wrong, [])

    def test_entropy_reactor_mixed_cores_side_ports_and_hologram_lacked_guard(self):
        er_bp = BLUEPRINTS_BY_ID["entropy_reactor"]
        core_pos = (50, 64, 10)
        blocks = er_bp.canonical_blocks(core_pos, variant_id="er_a", facing="south")
        # 端口从底面移到侧柱与顶边，玻璃换成合金框架，堆芯混装 1 湮灭核 + 3 燃耗核
        for p, b in list(blocks.items()):
            if b in ("endernet:multiblock_network_port", "endernet:multiblock_io_port", "endernet:quantum_glass"):
                blocks[p] = "endernet:ender_alloy_frame"
        blocks[(core_pos[0] - 2, core_pos[1] + 2, core_pos[2] - 2)] = "endernet:multiblock_network_port"
        blocks[(core_pos[0] + 2, core_pos[1] + 5, core_pos[2] - 2)] = "endernet:multiblock_io_port"
        blocks[(core_pos[0], core_pos[1] + 1, core_pos[2] - 2)] = "endernet:entropy_annihilation_core"

        res = er_bp.evaluate(core_pos, blocks, facing="south")
        self.assertTrue(res.formed, res.to_dict())
        self.assertEqual(res.variant_id, "er_b")

        # 无论玩家预览的是模式 A 还是模式 B，这套混装合法方块都不能标红！
        for vid in ("er_a", "er_b"):
            missing, wrong = diff_hologram_blocks(
                "entropy_reactor", vid, core_pos, "south", lambda p: blocks.get(p, AIR_BLOCK_ID)
            )
            self.assertEqual(missing, {}, vid)
            self.assertEqual(wrong, [], vid)

        # 全息客户端防护：全填框架但未放网口/物流口时，不得误报「已搭建完成」并自动关闭
        all_frame = dict(blocks)
        for p, b in list(all_frame.items()):
            if b in ("endernet:multiblock_network_port", "endernet:multiblock_io_port"):
                all_frame[p] = "endernet:ender_alloy_frame"
        port = _FakeHologramPort(blocks=all_frame, player_pos=(50.5, 65.0, 12.0), player_dim=0)
        client = MultiblockHologramClient(_FakeBus(), _FakeEvents(), None, port=port)
        client.apply_update({
            "active": True,
            "dim": 0,
            "core_pos": list(core_pos),
            "blueprint_id": "entropy_reactor",
            "variant_id": "er_b",
            "facing": "south",
            "tier_index": 2,
            "tier_count": 2,
        })
        self.assertIsNotNone(client._active)
        self.assertTrue(client._last_lacked)
        self.assertTrue(any(u"还需替换放入" in t for t in port.tips))


class TestStandaloneEntropyReactorPowerClosedLoop(unittest.TestCase):
    """无创造能量源、纯终界熵能反应堆供电闭环：冷启动、电容放电不降速、燃料无缝续燃。"""

    def _build_reactor_only_network(self, variant="er_a"):
        world = FakeBlockWorld()
        server = ServerBootstrap(multiblock_reader=world, energy_policy=EnergyPolicy.dev_stand_in())
        server.start(bind_engine=False)
        # 1. 4 级终界骨干主控 + 32u 基带 + 1 条 1200 EN/t 负载（例如奇点 + 算力集群）
        bm_blocks = _place_multiblock_and_register_ports(
            server, world, 0, "backbone", (0, 64, 4), variant_id="master_spire"
        )
        cp_pos = [p for p, b in bm_blocks.items() if b == "endernet:baseband_coupling_port"][0]
        # 紧贴耦合口放一块 32u 基带
        bb_pos = (cp_pos[0], cp_pos[1], cp_pos[2] - 1)
        _place_block(server, 0, bb_pos, "endernet:network_baseband_32")

        # 2. 反应堆与致密光缆直连到基带（无任何创造能量源！）
        er_blocks = _place_multiblock_and_register_ports(
            server, world, 0, "entropy_reactor", (10, 64, 4), variant_id=variant
        )
        er_np = [p for p, b in er_blocks.items() if b == "endernet:multiblock_network_port"][0]
        # 用致密光缆从 bb_pos 铺到 er_np
        x0, y0, z0 = bb_pos
        x1, y1, z1 = er_np
        cx, cz = x0, z0
        while cx != x1:
            cx += 1 if x1 > cx else -1
            if (cx, y0, cz) != er_np:
                _place_block(server, 0, (cx, y0, cz), "endernet:ender_dense_cable")
        while cz != z1:
            cz += 1 if z1 > cz else -1
            if (cx, y0, cz) != er_np:
                _place_block(server, 0, (cx, y0, cz), "endernet:ender_dense_cable")

        # 接一台通用终端验证无创造能源时能否被反应堆点亮
        term_pos = (bb_pos[0] - 1, bb_pos[1], bb_pos[2])
        term_rec = _place_block(server, 0, term_pos, "endernet:common_terminal")

        for _ in range(5):
            server.tick()
        er = server.multiblocks.machine_at(NodeKey(0, 10, 64, 4))
        bm = server.multiblocks.machine_at(NodeKey(0, 0, 64, 4))
        return server, world, bm, er, term_rec

    def test_cold_start_seamless_burn_and_capacitor_no_reverse_throttle(self):
        server, _world, bm, er, term_rec = self._build_reactor_only_network("er_a")
        self.assertTrue(er.formed)
        self.assertEqual(er.state, MachineState.ONLINE)
        # 尚无燃料也无储能 -> 终端应离线（没电）
        self.assertFalse(server.runtimes.device_status(term_rec.ref).is_online)

        # 投入 3 份烈焰粉（每份 200 tick × 512 EN/t）-> 当帧即点火供电，且连续 550 tick 零闪断！
        er.feed_fuel("minecraft:blaze_powder", 3)
        for t in range(550):
            server.tick()
            st = server.runtimes.device_status(term_rec.ref)
            self.assertTrue(st.is_online, "tick %d brownout! stored=%d burn=%d rate=%d" % (
                t, er.energy_stored, er.burn_ticks_left, er.current_rate
            ))
            self.assertEqual(bm.state, MachineState.ONLINE)

        # 验证电容放电不被低档燃料反向限流：
        # 电容存有大量电能（>2048）且点燃 512 EN/t 烈焰粉时，有效供电能力应保持 2048 EN/t 而不是跌回 512！
        self.assertGreater(er.energy_stored, 10000)
        self.assertEqual(er.current_rate, 512)
        self.assertEqual(er.power_supply_en(), 2048)

    def test_mode_b_downward_compatible_and_mode_a_rejects_ender_dust(self):
        server_a, _w1, _bm1, er_a, _t1 = self._build_reactor_only_network("er_a")
        self.assertFalse(er_a.accepts_item("endernet:ender_dust"))
        self.assertFalse(er_a.feed_fuel("endernet:ender_dust", 4))
        self.assertEqual(er_a.catalyst_dust, 0)

        server_b, _w2, _bm2, er_b, _t2 = self._build_reactor_only_network("er_b")
        self.assertEqual(er_b.mode, "B")
        dust = {"newItemName": "endernet:ender_dust", "newAuxValue": 0, "count": 2}
        pearl = {"newItemName": "minecraft:ender_pearl", "newAuxValue": 0, "count": 1}
        cube = {"newItemName": "endernet:dense_mass_cube", "newAuxValue": 0, "count": 1}
        # 模式 B 槽 1 接受末影粉；槽 0 同时接受模式 B 主燃料与模式 A 备用燃料
        self.assertTrue(accepts_multiblock_container_put(server_b.multiblocks, er_b.core_key, 1, dust))
        self.assertTrue(accepts_multiblock_container_put(server_b.multiblocks, er_b.core_key, 0, cube))
        self.assertTrue(accepts_multiblock_container_put(server_b.multiblocks, er_b.core_key, 0, pearl))
        # 无末影粉时也能降级燃耗模式 A 备用燃料而不卡死
        er_b.feed_fuel("minecraft:ender_pearl", 1)
        er_b.tick()
        self.assertEqual(er_b.current_rate, 1024)
        self.assertGreater(er_b.energy_stored, 0)


class TestRemoteChannelModemsEndToEnd(unittest.TestCase):
    """远程信道接入器（32u）与致密远程信道接入器（64u）全链路实测。"""

    def _build_master_backbone(self, dim=0, core_pos=(0, 64, 4), baseband_count=4):
        world = FakeBlockWorld()
        server = ServerBootstrap(multiblock_reader=world, energy_policy=EnergyPolicy.dev_stand_in())
        server.start(bind_engine=False)
        bm_blocks = _place_multiblock_and_register_ports(
            server, world, dim, "backbone", core_pos, variant_id="master_spire"
        )
        cp_pos = [p for p, b in bm_blocks.items() if b == "endernet:baseband_coupling_port"][0]
        # 紧贴耦合口放一行 32u 基带，并放创造能量源供电
        for i in range(baseband_count):
            _place_block(server, dim, (cp_pos[0], cp_pos[1], cp_pos[2] - 1 - i), "endernet:network_baseband_32")
        _place_block(server, dim, (cp_pos[0] + 1, cp_pos[1], cp_pos[2] - 1), "endernet:creative_energy_source")
        for _ in range(6):
            server.tick()
        bm = server.multiblocks.machine_at(NodeKey(dim, core_pos[0], core_pos[1], core_pos[2]))
        self.assertTrue(bm.formed)
        self.assertEqual(bm.state, MachineState.ONLINE)
        self.assertGreaterEqual(bm.pool_capacity_u, 128)
        return server, world, bm

    def test_config_card_intent_on_modems(self):
        self.assertEqual(action_for(CONFIG_CARD_ID, False, REMOTE_CHANNEL_MODEM_ID), ACTION_TUNNEL_OUTPUT)
        self.assertEqual(action_for(CONFIG_CARD_ID, False, DENSE_CHANNEL_MODEM_ID), ACTION_TUNNEL_OUTPUT)
        self.assertEqual(action_for(CONFIG_CARD_ID, True, REMOTE_CHANNEL_MODEM_ID), ACTION_TUNNEL_INPUT)

    def test_same_dim_32u_and_64u_dense_modem_pool_accounting(self):
        server, _world, bm = self._build_master_backbone(baseband_count=6)
        master_comp = bm.connected_component_id

        # 远端放置一台 64u 致密远程信道接入器（与主骨干相距 200 格，无物理光缆相连）
        modem_pos = (200, 64, 200)
        modem_rec = _place_block(server, 0, modem_pos, DENSE_CHANNEL_MODEM_ID)
        # 未绑定前离线
        server.tick()
        self.assertFalse(server.runtimes.device_status(modem_rec.ref).is_online)

        # 左右两侧各接一根 32u 致密光缆，每侧挂 20 台通用终端（20u + 20u = 40u > 单路 32u，验证致密光猫 64u 真实能力！）
        left_devs = []
        right_devs = []
        for i in range(1, 21):
            _place_block(server, 0, (200 - i, 64, 200), "endernet:ender_dense_cable")
            left_devs.append(_place_block(server, 0, (200 - i, 65, 200), "endernet:common_terminal"))
            _place_block(server, 0, (200 + i, 64, 200), "endernet:ender_dense_cable")
            right_devs.append(_place_block(server, 0, (200 + i, 65, 200), "endernet:common_terminal"))

        ok, msg = server.remote_modems.bind_modem(modem_rec.node_key, bm.network_code)
        self.assertTrue(ok, msg)
        for _ in range(30):
            server.tick()

        # 光猫及左右两翼全部 40 台终端（共 40u > 单面 32u！）均应并入主骨干网络并全部获准在线！
        self.assertTrue(server.runtimes.device_status(modem_rec.ref).is_online)
        for rec in left_devs + right_devs:
            st = server.runtimes.device_status(rec.ref)
            self.assertTrue(st.is_online, "device %r offline: %r" % (rec.node_key, st.reasons))
            self.assertEqual(server.topology.snapshot().component_id_of(rec.node_key), master_comp)

        # 校验主骨干宏域频道池动态扣减（3 颗加速核 -> 5% 损耗；40u -> ceil(40 * 1.05) = 42u）
        self.assertEqual(server.admission.root_used_quarters(modem_root_id(modem_rec.node_key)), 40 * 4)
        self.assertEqual(bm.pool_used_u, 42)
        self.assertEqual(len(bm.remote_allocations), 1)
        self.assertIn(u"已连", server.remote_modems.inspect_text(modem_rec.node_key))

        # 解绑光猫后立刻释放频道池且远端设备离网
        ok_u, _ = server.remote_modems.unbind_modem(modem_rec.node_key)
        self.assertTrue(ok_u)
        for _ in range(8):
            server.tick()
        self.assertEqual(bm.pool_used_u, 0)
        self.assertFalse(server.runtimes.device_status(modem_rec.ref).is_online)
        self.assertFalse(server.runtimes.device_status(left_devs[0].ref).is_online)

    def test_standard_32u_modem_caps_at_32u_and_respects_small_pool(self):
        # 仅 1 块 32u 基带（耦合口占 1 面，余 5 面 = 160u），标准光猫上限 32u
        server, _world, bm = self._build_master_backbone(baseband_count=1)
        modem_rec = _place_block(server, 0, (120, 64, 120), REMOTE_CHANNEL_MODEM_ID)
        devs = []
        for i in range(1, 19):
            _place_block(server, 0, (120 - i, 64, 120), "endernet:ender_dense_cable")
            devs.append(_place_block(server, 0, (120 - i, 65, 120), "endernet:common_terminal"))
            _place_block(server, 0, (120 + i, 64, 120), "endernet:ender_dense_cable")
            devs.append(_place_block(server, 0, (120 + i, 65, 120), "endernet:common_terminal"))
        # 36 台终端接标准 32u 光猫：精确准入 32 台，拒绝 4 台！
        ok, msg = server.remote_modems.bind_modem(modem_rec.node_key, bm.network_code)
        self.assertTrue(ok, msg)
        for _ in range(30):
            server.tick()
        online_cnt = sum(1 for r in devs if server.runtimes.device_status(r.ref).is_online)
        self.assertEqual(online_cnt, 32)
        self.assertEqual(server.admission.root_used_quarters(modem_root_id(modem_rec.node_key)), 32 * 4)

    def test_cross_dimension_modem_requires_online_paired_relay_and_zero_loss(self):
        server, world, bm = self._build_master_backbone(dim=0, baseband_count=4)
        # 在下界 (dim=1) 放一台标准 32u 光猫 + 终端
        modem_rec = _place_block(server, 1, (50, 64, 50), REMOTE_CHANNEL_MODEM_ID)
        _place_block(server, 1, (51, 64, 50), "endernet:ender_dense_cable")
        term_rec = _place_block(server, 1, (52, 64, 50), "endernet:common_terminal")

        server.remote_modems.bind_modem(modem_rec.node_key, bm.network_code)
        for _ in range(5):
            server.tick()
        # 下界尚未部署中继塔 -> 必须拒绝跨维连接
        st_no_relay = server.remote_modems.status_of(modem_rec.node_key)
        self.assertFalse(st_no_relay.online)
        self.assertEqual(st_no_relay.reason_code, "cross_dim_no_relay")
        self.assertFalse(server.runtimes.device_status(term_rec.ref).is_online)

        # 在下界 (dim=1, 60, 64, 54) 部署一座星穹中继塔（距光猫 ~10 格，在 160 格信号半径内），给它供电并配对主骨干
        relay_blocks = _place_multiblock_and_register_ports(
            server, world, 1, "backbone", (60, 64, 54), variant_id="relay_tower"
        )
        r_np = [p for p, b in relay_blocks.items() if b == "endernet:multiblock_network_port"][0]
        # 给中继塔建一张 3 级局部供电网络（中继塔配对在线 4 级主骨干后继承 4 级主控权限）
        _place_block(server, 1, (r_np[0] - 1, r_np[1], r_np[2]), "endernet:network_baseband_8")
        _place_block(server, 1, (r_np[0] - 2, r_np[1], r_np[2]), "endernet:ender_network_controller")
        _place_block(server, 1, (r_np[0] - 1, r_np[1] + 1, r_np[2]), "endernet:creative_energy_source")
        relay = server.multiblocks.machine_at(NodeKey(1, 60, 64, 54))
        relay.bind_to_master(bm.network_code)

        for _ in range(10):
            server.tick()
        self.assertEqual(relay.state, MachineState.ONLINE)
        st_ok = server.remote_modems.status_of(modem_rec.node_key)
        self.assertTrue(st_ok.online, st_ok.reason_detail)
        self.assertTrue(st_ok.via_relay)
        self.assertEqual(st_ok.loss_pct, 0.0)
        self.assertTrue(server.runtimes.device_status(term_rec.ref).is_online)
        # 经中继 0% 损耗：1 台通用终端 1u -> 扣池精确 1u！
        self.assertEqual(bm.pool_used_u, 1)


if __name__ == "__main__":
    unittest.main()
