# coding=utf-8
"""全部 7 座 T4 多方块机器全链路真实运行端到端实操测试（无创造电源、无单方块主控/驱动器/算力/装配仓）。"""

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
from endernet.common.materials import CHARGER_ID, INSCRIBER_ID
from endernet.common.protocol import CommandKind, CommandSource, DeviceCommand
from endernet.common.resources import ResourceKey
from endernet.server.adapters.channels.multiblock_ui import MultiblockUiService
from endernet.server.adapters.multiblock import accepts_multiblock_container_put, drain_port_containers
from endernet.server.bootstrap import ServerBootstrap
from endernet.server.crafting import patterns as pattern_codec
from endernet.server.crafting.orders.jobs import OrderStatus
from endernet.server.crafting.orders.returns import ReturnsService
from endernet.server.crafting.terminals import encode_template_item
from endernet.server.multiblock.machines import (
    BackboneMatrixMachine,
    ChunkAnchorMachine,
    EntropyReactorMachine,
    IndustrialMatrixMachine,
    MachineState,
    NanoMatrixMachine,
    QuantumClusterMachine,
    SingularityStabilizerMachine,
)
from endernet.server.network import EnergyPolicy, ServiceId
from test_multiblock import FakeBlockWorld, FakeKeepalive, MemoryStateStore, _FakePortSlots


class TestAllSevenMultiblocksEndToEndOperation(unittest.TestCase):
    def test_pure_t4_base_all_seven_multiblocks_real_execution(self):
        world = FakeBlockWorld()
        store = MemoryStateStore()
        keepalive = FakeKeepalive()
        server = ServerBootstrap(
            energy_policy=EnergyPolicy.dev_stand_in(),
            returns_sink=ReturnsService(),
            multiblock_reader=world,
            multiblock_keepalive=keepalive,
            multiblock_state_store=store,
        )
        server.start(bind_engine=False)
        try:
            # 1. 在同一网络上完整搭建全部 7 座 T4 多方块（零创造电源、零单方块主控/驱动器/内存槽/处理器/装配仓）
            specs = [
                ("backbone", (0, 64, 0), "master_spire"),
                ("entropy_reactor", (12, 64, 0), "er_b"),
                ("quantum_cluster", (24, 64, 0), "qc_5x5"),
                ("nano_matrix", (36, 64, 0), "nm_5x5_hi"),
                ("singularity", (50, 64, 0), "sg_t4"),
                ("industrial_matrix", (64, 64, 0), "im_5x5"),
                ("chunk_anchor", (76, 64, 0), "ca_7"),
            ]
            for bp_id, core_pos, variant in specs:
                blocks = world.build_blueprint(0, bp_id, core_pos, variant_id=variant, manager=server.multiblocks)
                for pos, bid in blocks.items():
                    if server.definitions.has(bid):
                        server.registry.register(NodeKey.from_tuple(0, pos), bid)
            server.multiblocks.detector.flush_dirty()

            bm = server.multiblocks.machine_at(NodeKey(0, 0, 64, 0))
            er = server.multiblocks.machine_at(NodeKey(0, 12, 64, 0))
            qc = server.multiblocks.machine_at(NodeKey(0, 24, 64, 0))
            nm = server.multiblocks.machine_at(NodeKey(0, 36, 64, 0))
            sg = server.multiblocks.machine_at(NodeKey(0, 50, 64, 0))
            im = server.multiblocks.machine_at(NodeKey(0, 64, 64, 0))
            ca = server.multiblocks.machine_at(NodeKey(0, 76, 64, 0))

            for m, cls in (
                (bm, BackboneMatrixMachine),
                (er, EntropyReactorMachine),
                (qc, QuantumClusterMachine),
                (nm, NanoMatrixMachine),
                (sg, SingularityStabilizerMachine),
                (im, IndustrialMatrixMachine),
                (ca, ChunkAnchorMachine),
            ):
                self.assertIsInstance(m, cls)
                self.assertTrue(m.formed)

            # 2. 用 2 块 32u 基带紧贴主骨干耦合端口（单面 32u；总需求 8+8+8+8+4 = 36u，分两条致密光缆）
            p_cp = sorted(bm.functional_poses["endernet:baseband_coupling_port"])[0]
            bb1 = (p_cp[0], p_cp[1], p_cp[2] - 1)      # (0, 64, -5)
            bb2 = (p_cp[0] + 1, p_cp[1], p_cp[2] - 1)  # (1, 64, -5)
            server.registry.register(NodeKey.from_tuple(0, bb1), "endernet:network_baseband_32")
            server.registry.register(NodeKey.from_tuple(0, bb2), "endernet:network_baseband_32")
            # 放一台工厂终端用于发真实玩家订单命令
            term_key = NodeKey(0, bb1[0], bb1[1] + 1, bb1[2])
            server.registry.register(term_key, "endernet:factory_terminal")

            occupied = set(world.blocks.keys())
            occupied.add((0, bb1[0], bb1[1], bb1[2]))
            occupied.add((0, bb2[0], bb2[1], bb2[2]))
            occupied.add((0, term_key.x, term_key.y, term_key.z))

            def _reg_cable(x, y, z):
                if (0, x, y, z) in occupied:
                    return
                k = NodeKey(0, x, y, z)
                if server.registry.get(k) is None:
                    server.registry.register(k, "endernet:ender_dense_cable")

            # 主干 A（从 bb1 北侧 z=-7 引出）：接 er(0u) + qc(8u) + nm(8u) + sg(8u) = 24u <= 32u
            for z in range(-7, bb1[2]):
                _reg_cable(bb1[0], 64, z)
            for x in range(bb1[0], 56):
                _reg_cable(x, 64, -7)
            for m in (er, qc, nm, sg):
                px, py, pz = sorted(m.functional_poses["endernet:multiblock_network_port"])[0]
                tap = next(
                    (px + dx, py + dy, pz + dz)
                    for dx, dy, dz in ((0, 0, -1), (-1, 0, 0), (1, 0, 0), (0, 0, 1))
                    if (0, px + dx, py + dy, pz + dz) not in occupied
                )
                for y in range(min(tap[1], 64), max(tap[1], 64) + 1):
                    _reg_cable(tap[0], y, tap[2])
                for z in range(-7, tap[2] + 1):
                    _reg_cable(tap[0], 64, z)

            # 主干 B（从 bb2 东侧 / z=-9 引出，独立走线不碰主干 A）：接 im(8u) + ca(4u) = 12u <= 32u
            _reg_cable(bb2[0], 65, bb2[2])
            for z in range(-9, bb2[2]):
                _reg_cable(bb2[0], 65, z)
            for x in range(bb2[0], 82):
                _reg_cable(x, 65, -9)
            for m in (im, ca):
                px, py, pz = sorted(m.functional_poses["endernet:multiblock_network_port"])[0]
                tap = next(
                    (px + dx, py + dy, pz + dz)
                    for dx, dy, dz in ((0, 0, -1), (-1, 0, 0), (1, 0, 0), (0, 0, 1))
                    if (0, px + dx, py + dy, pz + dz) not in occupied
                )
                _reg_cable(tap[0], tap[1], tap[2])
                for z in range(-9, tap[2] + 1):
                    _reg_cable(tap[0], 65, z)
                _reg_cable(tap[0], 64, tap[2])

            # 3. 通过容器端口真实投喂：反应堆燃料、奇点质量/结晶、锚定塔结晶
            er_io = NodeKey.from_tuple(0, sorted(er.functional_poses["endernet:multiblock_io_port"])[0])
            sg_mi = NodeKey.from_tuple(0, sorted(sg.functional_poses["endernet:mass_intake_port"])[0])
            ca_io = NodeKey.from_tuple(0, sorted(ca.functional_poses["endernet:multiblock_io_port"])[0])
            port_boxes = {
                er_io: _FakePortSlots([
                    {"newItemName": "endernet:hyper_mass_core", "newAuxValue": 0, "count": 4},
                    {"newItemName": "endernet:ender_dust", "newAuxValue": 0, "count": 16},
                ]),
                sg_mi: _FakePortSlots([
                    {"newItemName": "endernet:hyper_mass_core", "newAuxValue": 0, "count": 4},
                    {"newItemName": "endernet:resonance_stabilizer_crystal", "newAuxValue": 0, "count": 4},
                ]),
                ca_io: _FakePortSlots([
                    {"newItemName": "endernet:resonance_stabilizer_crystal", "newAuxValue": 0, "count": 3},
                ]),
            }
            drained = drain_port_containers(
                server.multiblocks,
                slot_factory=lambda k: port_boxes.get(k, _FakePortSlots(size=24)),
            )
            self.assertEqual(drained, 31)
            self.assertEqual(ca.crystal_buffer, 3)

            # 推进服务端：反应堆点火发电、驱动全网 7 座多方块 + 工厂终端全部在线！
            server.topology.mark_all_dirty()
            for _ in range(6):
                server.tick()

            for name, m in (
                ("backbone", bm),
                ("entropy_reactor", er),
                ("quantum_cluster", qc),
                ("nano_matrix", nm),
                ("singularity", sg),
                ("industrial_matrix", im),
                ("chunk_anchor", ca),
            ):
                self.assertEqual(m.state, MachineState.ONLINE, "%s expected ONLINE, got %s" % (name, m.state))

            # 验证 1：骨干中枢（4 级主控 + 宏域频道池 + 远端申领）
            self.assertGreater(bm.pool_capacity_u, 0)
            ok_alloc, ded_u, _r = bm.allocate_remote("modem_1", 0, 16, via_relay=False)
            self.assertTrue(ok_alloc)
            self.assertGreater(ded_u, 0)

            # 验证 2：熵能反应堆真实发电并扣减储能给全网供电
            self.assertGreater(er.current_rate, 0)
            self.assertGreater(er.energy_stored, 0)

            # 验证 3：量子算力集群真实注入 FactoryService 的内存与并行槽位
            comp_id = nm.connected_component_id
            rt = server.runtimes.runtime(comp_id)
            self.assertIsNotNone(rt)
            self.assertTrue(rt.is_open())
            storage = rt.services.get(ServiceId.STORAGE)
            factory = rt.services.get(ServiceId.FACTORY)
            self.assertEqual(factory.slots.capacity, qc.contributed_parallel_slots())
            self.assertEqual(factory.memory.capacity, qc.contributed_memory_bytes())
            self.assertGreater(factory.slots.capacity, 0)
            self.assertGreater(factory.memory.capacity, 0)

            # 验证 4：奇点稳定器作为唯一存储介质真实写入原料
            k_iron = ResourceKey.item("minecraft:iron_ingot")
            k_dust = ResourceKey.item("endernet:ender_dust")
            k_crystal = ResourceKey.item("endernet:resonance_crystal")
            k_iron_block = ResourceKey.item("minecraft:iron_block")
            k_disc = ResourceKey.item("endernet:magnetic_disc")
            k_charged = ResourceKey.item("endernet:charged_resonance_crystal")

            self.assertEqual(storage.commit_insert("seed_1", k_iron, 64, now_tick=server.clock.current_tick()).moved, 64)
            self.assertEqual(storage.commit_insert("seed_2", k_dust, 32, now_tick=server.clock.current_tick()).moved, 32)
            self.assertEqual(storage.commit_insert("seed_3", k_crystal, 16, now_tick=server.clock.current_tick()).moved, 16)
            self.assertEqual(sg.storage.get("minecraft:iron_ingot"), 64)

            # 验证 5 & 6：给纳米装配矩阵放入合成样板、给工业加工矩阵放入压印/充能样板，
            # 经主控提交真实自动合成订单并完整执行结单！
            defn_iron_blk = pattern_codec.PatternDefinition(
                pattern_codec.MODE_CRAFTING,
                (pattern_codec.PatternStack(k_iron, 9),),
                (pattern_codec.PatternStack(k_iron_block, 1),),
            )
            defn_disc = pattern_codec.PatternDefinition(
                pattern_codec.MODE_FACTORY,
                (
                    pattern_codec.PatternStack(k_iron, 1),
                    pattern_codec.PatternStack(k_dust, 1),
                ),
                (pattern_codec.PatternStack(k_disc, 2),),
            )
            defn_charge = pattern_codec.PatternDefinition(
                pattern_codec.MODE_FACTORY,
                (pattern_codec.PatternStack(k_crystal, 1),),
                (pattern_codec.PatternStack(k_charged, 1),),
            )
            _, tpl_iron_blk = encode_template_item(defn_iron_blk)
            _, tpl_disc = encode_template_item(defn_disc)
            _, tpl_charge = encode_template_item(defn_charge)

            nm.set_page_slots(0, {0: {"item": tpl_iron_blk, "output_id": "minecraft:iron_block", "output_aux": 0}})
            im.set_tab_page_slots(INSCRIBER_ID, 0, {0: {"item": tpl_disc, "output_id": "endernet:magnetic_disc", "output_aux": 0}})
            im.set_tab_page_slots(CHARGER_ID, 0, {0: {"item": tpl_charge, "output_id": "endernet:charged_resonance_crystal", "output_aux": 0}})
            server._sync_multiblock_bridges()
            server.tick()

            term_ref = server.registry.get(term_key).ref

            def _submit_order(req_id, target_key, amount):
                topo_ver = server.topology.version
                cmd = DeviceCommand(
                    req_id,
                    CommandKind.ORDER,
                    CommandSource("tester", term_ref, 0, distance_ok=True),
                    payload={
                        "action": "submit",
                        "target": target_key.to_dict(),
                        "amount": int(amount),
                    },
                    topology_version=topo_ver,
                    device_ref=term_ref,
                )
                return rt.master.submit(cmd)

            # 5a) 纳米装配矩阵真实执行 4 个铁块合成（消耗 36 铁锭 -> 产出 4 铁块）
            res_nm = _submit_order("ord_nm_1", k_iron_block, 4)
            self.assertEqual(res_nm.status, "ok", "nano_matrix submit failed: %s" % (res_nm.reasons,))
            oid_nm = res_nm.payload["order_id"]

            # 6a) 谐振工业加工矩阵真实执行 6 个磁碟压印（消耗 3 铁锭 + 3 末影粉 -> 产出 6 磁碟）
            res_im1 = _submit_order("ord_im_1", k_disc, 6)
            self.assertEqual(res_im1.status, "ok", "industrial inscriber submit failed: %s" % (res_im1.reasons,))
            oid_im1 = res_im1.payload["order_id"]

            # 6b) 谐振工业加工矩阵真实执行 5 个充能谐振晶体（消耗 5 谐振晶体 -> 产出 5 充能晶体）
            res_im2 = _submit_order("ord_im_2", k_charged, 5)
            self.assertEqual(res_im2.status, "ok", "industrial charger submit failed: %s" % (res_im2.reasons,))
            oid_im2 = res_im2.payload["order_id"]

            for _ in range(30):
                server.tick()

            for oid, label in ((oid_nm, "nano_matrix"), (oid_im1, "inscriber"), (oid_im2, "charger")):
                ord_obj = factory.orders.get(oid)
                self.assertEqual(ord_obj.status, OrderStatus.COMPLETED, "%s not completed: %s" % (label, ord_obj.to_dict()))

            # 核对奇点黑洞仓库真实账本：原料精确扣除、产物精确入库！
            self.assertEqual(sg.storage.get("minecraft:iron_block"), 4)
            self.assertEqual(sg.storage.get("endernet:magnetic_disc"), 6)
            self.assertEqual(sg.storage.get("endernet:charged_resonance_crystal"), 5)
            self.assertEqual(sg.storage.get("minecraft:iron_ingot"), 64 - 36 - 3)
            self.assertEqual(sg.storage.get("endernet:ender_dust"), 32 - 3)
            self.assertEqual(sg.storage.get("endernet:resonance_crystal"), 16 - 5)

            # 6c) 跨多方块多级依赖链：先清空磁碟与充能晶体，再提交需两者合成的终极成品
            # （工业矩阵压印 + 充能 -> 纳米装配矩阵总装）
            self.assertEqual(storage.commit_extract("clear_disc", k_disc, 6, now_tick=server.clock.current_tick()).moved, 6)
            self.assertEqual(storage.commit_extract("clear_chg", k_charged, 5, now_tick=server.clock.current_tick()).moved, 5)
            k_combo = ResourceKey.item("endernet:storage_core_16k")
            defn_combo = pattern_codec.PatternDefinition(
                pattern_codec.MODE_CRAFTING,
                (
                    pattern_codec.PatternStack(k_disc, 2),
                    pattern_codec.PatternStack(k_charged, 1),
                ),
                (pattern_codec.PatternStack(k_combo, 1),),
            )
            _, tpl_combo = encode_template_item(defn_combo)
            nm.set_page_slots(0, {
                0: {"item": tpl_iron_blk, "output_id": "minecraft:iron_block", "output_aux": 0},
                1: {"item": tpl_combo, "output_id": "endernet:storage_core_16k", "output_aux": 0},
            })
            server._sync_multiblock_bridges()
            server.tick()

            iron_before = sg.storage.get("minecraft:iron_ingot", 0)
            dust_before = sg.storage.get("endernet:ender_dust", 0)
            crys_before = sg.storage.get("endernet:resonance_crystal", 0)
            res_chain = _submit_order("ord_chain_1", k_combo, 2)
            self.assertEqual(res_chain.status, "ok", "chained submit failed: %s" % (res_chain.reasons,))
            oid_chain = res_chain.payload["order_id"]

            seen_active = False
            for _ in range(40):
                server.tick()
                if qc.active_slots > 0:
                    seen_active = True
                if factory.orders.get(oid_chain).status == OrderStatus.COMPLETED:
                    break
            self.assertTrue(seen_active, "QuantumCluster.active_slots never reflected live execution")
            self.assertEqual(factory.orders.get(oid_chain).status, OrderStatus.COMPLETED)
            self.assertEqual(qc.active_slots, 0)
            self.assertEqual(sg.storage.get("endernet:storage_core_16k"), 2)
            # 2 个成品需 4 磁碟（2 批压印 = 2 铁锭 + 2 末影粉）+ 2 充能晶体（2 批充能 = 2 谐振晶体）
            self.assertEqual(sg.storage.get("minecraft:iron_ingot"), iron_before - 2)
            self.assertEqual(sg.storage.get("endernet:ender_dust"), dust_before - 2)
            self.assertEqual(sg.storage.get("endernet:resonance_crystal"), crys_before - 2)

            # 6d) 验证容器投放过滤：纳米装配矩阵拒绝非合成类（工厂加工）样板
            nm_core_key = NodeKey(0, 36, 64, 0)
            self.assertTrue(accepts_multiblock_container_put(server.multiblocks, nm_core_key, 0, tpl_iron_blk))
            self.assertFalse(accepts_multiblock_container_put(server.multiblocks, nm_core_key, 0, tpl_disc))

            # 6e) 验证工业加工矩阵缺少对应加工核心时安全阻塞且不扣原料
            im.lanes_by_machine[CHARGER_ID] = 0
            im_port_key = im.active_network_port
            im_ref = server.registry.get(im_port_key).ref
            entries = server.patterns.candidates(k_charged)
            self.assertTrue(len(entries) >= 1)
            blk = server._multiblock_execute_check(im_ref, "endernet:industrial_matrix_core", entries[0])
            self.assertIsNotNone(blk, "Missing charger core should block execution")
            # 提交一单充能订单：应被阻塞且不消耗谐振晶体
            crys_guard = sg.storage.get("endernet:resonance_crystal", 0)
            res_blk = _submit_order("ord_im_blk", k_charged, 1)
            self.assertEqual(res_blk.status, "ok")
            oid_blk = res_blk.payload["order_id"]
            for _ in range(5):
                server.tick()
            self.assertNotEqual(factory.orders.get(oid_blk).status, OrderStatus.COMPLETED)
            self.assertEqual(sg.storage.get("endernet:resonance_crystal", 0), crys_guard)
            # 取消被阻塞的虚拟订单不应抛出 KeyError('holder') 等异常
            cancel_res = rt.master.submit(
                DeviceCommand(
                    "cancel_blk",
                    CommandKind.ORDER,
                    CommandSource("tester", term_ref, 0, distance_ok=True),
                    payload={"action": "cancel", "order_id": oid_blk},
                    topology_version=server.topology.version,
                    device_ref=term_ref,
                )
            )
            self.assertEqual(cancel_res.status, "ok")
            server.tick()
            self.assertEqual(factory.orders.get(oid_blk).status, OrderStatus.CANCELLED)

            # 验证 7：亚空间区块锚定塔常加载区真实挂载与 GUI 添加区块
            self.assertGreaterEqual(len(keepalive.areas), 1)
            ui = MultiblockUiService(server, publish=lambda _p, _s: None)
            own_cx, own_cz = 76 >> 4, 0 >> 4
            ui.handle_action(
                "tester",
                {"core_pos": [0, 76, 64, 0], "action": "anchor_toggle_chunk", "dim": 0, "cx": own_cx + 1, "cz": own_cz},
            )
            self.assertIn((0, own_cx + 1, own_cz), ca.anchored_chunks)
            self.assertGreaterEqual(len(keepalive.areas), 2)
        finally:
            server.stop()


if __name__ == "__main__":
    unittest.main()
