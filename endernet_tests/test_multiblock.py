# coding=utf-8
"""T4 多方块系统全量单元测试与集成测试。

覆盖：
1. 资产元数据：全部 37 个多方块组件开启 `netease:listen_block_remove`，7 个核心开启
   `netease:block_entity(tick=False)` 与 `minecraft:cardinal_direction` 朝向状态，
   事件适配器白名单完整覆盖；
2. 调色板与蓝图：全部 7 座多方块 × 16 种变体 × 4 朝向（south/west/north/east）
   成型校验、缺失方块定位、空气空腔侵入检测；
3. 检测器与端口独占：分帧脏区合批、跨区块卸载安全暂停与重载自动恢复、多结构共用
   独占端口冲突保护；
4. 7 座多方块核心玩法与状态机：
   - 终界骨干中枢（主骨干 4 级主控 / 中继 0% 损耗 / 频道池 / 跨维限制）
   - 量子算力集群（三维六向耦合 +25% 协同 / 常规 vs 纠缠刀片扩容）
   - 纳米装配矩阵（36 槽全息样板库 / 8&16 通道 / 64x 原子批处理 / 拆壳保样板）
   - 物质奇点稳定器（视界 I~IV / 压缩质量换算 / 60s 缓冲 -> 静滞只读禁入可取绝不删档 / 5s 恢复 / 拆壳保库存）
   - 终界熵能反应堆（A/B 模式 / 5M 电容扩容 / 95% 满电自动节流 / 抽能）
   - 谐振工业加工矩阵（5 类核心 16x/8x 虚拟产线计数）
   - 亚空间区块锚定塔（3/5/7 高度 -> 4/9/16 区块配额 / 断电拆壳释放常加载区）
5. 核心持久化恢复与 `ServerBootstrap(bind_engine=False)` 端到端闭环。
"""

import io
import json
import os
import unittest

import testsupport  # noqa: F401

from endernet.common.definitions import DefinitionSet
from endernet.common.identity import NodeKey
from endernet.common.materials import (
    CHARGER_ID,
    HOT_PRESS_ID,
    INFUSER_ID,
    INSCRIBER_ID,
    MEDIUM_FABRICATOR_ID,
)
from endernet.common.multiblock_palette import (
    AIR_BLOCK_ID,
    ALL_MONITORED_BLOCK_IDS,
    BLUEPRINTS_BY_ID,
    CORE_BLOCK_IDS,
    FACING_ROTATIONS,
    MULTIBLOCK_BLUEPRINTS,
)
from endernet.common.multiblocks import MULTIBLOCK_BLOCKS
from endernet.server.adapters import ServerEventBinder
from endernet.server.bootstrap import ServerBootstrap
from endernet.server.devices import DeviceRegistry
from endernet.server.multiblock import (
    AreaDetector,
    AreaStatus,
    BackboneMatrixMachine,
    ChunkAnchorMachine,
    EntropyReactorMachine,
    IndustrialMatrixMachine,
    MachineState,
    MultiblockManager,
    NanoMatrixMachine,
    QuantumClusterMachine,
    SingularityStabilizerMachine,
)
from endernet.server.runtime import EventQueue


class FakeBlockWorld(object):
    """纯内存世界替身：记录方块、已加载区块、朝向与批量读取次数。"""

    def __init__(self):
        self.blocks = {}  # {(dim, x, y, z): block_id}
        self.facings = {}  # {(dim, x, y, z): facing}
        self.unloaded = set()  # {(dim, cx, cz)}
        self.box_reads = 0

    def set_block(self, dim, pos, block_id):
        x, y, z = pos
        if block_id == AIR_BLOCK_ID:
            self.blocks.pop((dim, x, y, z), None)
        else:
            self.blocks[(dim, x, y, z)] = block_id

    def set_facing(self, dim, pos, facing):
        self.facings[(dim, pos[0], pos[1], pos[2])] = facing

    def build_blueprint(self, dim, blueprint_id, core_pos, variant_id=None, facing="south", manager=None):
        bp = BLUEPRINTS_BY_ID[blueprint_id]
        min_pos, max_pos = bp.bounding_box(core_pos, facing)
        for wx in range(min_pos[0], max_pos[0] + 1):
            for wy in range(min_pos[1], max_pos[1] + 1):
                for wz in range(min_pos[2], max_pos[2] + 1):
                    self.set_block(dim, (wx, wy, wz), AIR_BLOCK_ID)
        canonical = bp.canonical_blocks(core_pos, variant_id=variant_id, facing=facing)
        for pos, bid in canonical.items():
            self.set_block(dim, pos, bid)
        self.set_facing(dim, core_pos, facing)
        if manager is not None:
            manager.on_block_placed(dim, core_pos, bp.core_id, facing=facing)
        return canonical

    def is_chunk_loaded(self, dim, cx, cz):
        return (dim, cx, cz) not in self.unloaded

    def get_facing(self, dim, pos):
        return self.facings.get((dim, pos[0], pos[1], pos[2]), "south")

    def read_box(self, dim, min_pos, max_pos):
        self.box_reads += 1
        out = {}
        for x in range(min_pos[0], max_pos[0] + 1):
            for y in range(min_pos[1], max_pos[1] + 1):
                for z in range(min_pos[2], max_pos[2] + 1):
                    out[(x, y, z)] = self.blocks.get((dim, x, y, z), AIR_BLOCK_ID)
        return out


class FakeKeepalive(object):
    def __init__(self):
        self.areas = {}
        self.added = []
        self.removed = []

    def add_area(self, key, dim, cx, cz):
        self.areas[key] = (dim, cx, cz)
        self.added.append(key)
        return True

    def remove_area(self, key):
        self.areas.pop(key, None)
        self.removed.append(key)
        return True


class MemoryStateStore(object):
    def __init__(self):
        self.data = {}

    def load(self, core_key):
        raw = self.data.get(core_key)
        return json.loads(json.dumps(raw)) if raw is not None else None

    def save(self, core_key, state):
        self.data[core_key] = json.loads(json.dumps(state))
        return True


class FakeWhitelistWorld(object):
    def __init__(self):
        self.whitelisted = set()

    def register_block_remove_listener(self, block_ids):
        self.whitelisted.update(block_ids)


# ---------------------------------------------------------------------------
# 1. 方块资产元数据与移除白名单
# ---------------------------------------------------------------------------

class TestMultiblockAssetsAndWhitelist(unittest.TestCase):
    def test_all_multiblock_jsons_listen_remove_and_cores_have_block_entity(self):
        bp_blocks = os.path.join(testsupport.REPO_ROOT, "endernet_bp", "blocks")
        for spec in MULTIBLOCK_BLOCKS:
            path = os.path.join(bp_blocks, spec.id.replace(":", "_") + ".json")
            with io.open(path, "r", encoding="utf-8") as handle:
                payload = json.load(handle)
            block = payload["minecraft:block"]
            comps = block["components"]
            self.assertTrue(
                comps.get("netease:listen_block_remove", {}).get("value"),
                "%s 必须开启 netease:listen_block_remove" % spec.id,
            )
            if spec.id in CORE_BLOCK_IDS:
                self.assertIn("netease:block_entity", comps, "%s 缺少 block_entity" % spec.id)
                self.assertFalse(comps["netease:block_entity"].get("tick"), "%s 不应逐帧 tick" % spec.id)
                trait = block["description"].get("traits", {}).get("minecraft:placement_direction", {})
                self.assertEqual(trait.get("enabled_states"), ["minecraft:cardinal_direction"], spec.id)

    def test_cull_same_layer_multiblock_blocks_have_matching_geometry_and_culling_rules(self):
        bp_blocks = os.path.join(testsupport.REPO_ROOT, "endernet_bp", "blocks")
        rp_root = os.path.join(testsupport.REPO_ROOT, "endernet_rp")
        culling_specs = [spec for spec in MULTIBLOCK_BLOCKS if spec.cull_same_layer]
        self.assertIn("endernet:quantum_glass", [spec.id for spec in culling_specs])
        expected_faces = ("north", "south", "east", "west", "up", "down")
        for spec in culling_specs:
            short = spec.id.split(":", 1)[1]
            with io.open(os.path.join(bp_blocks, spec.id.replace(":", "_") + ".json"), "r", encoding="utf-8") as h:
                payload = json.load(h)
            self.assertEqual(payload["format_version"], "1.21.90", spec.id)
            comps = payload["minecraft:block"]["components"]
            geom = comps["minecraft:geometry"]
            self.assertEqual(geom["identifier"], "geometry.endernet." + short, spec.id)
            self.assertEqual(geom["culling"], "endernet:culling." + short, spec.id)
            self.assertEqual(geom["culling_layer"], "endernet:culling_layer." + short, spec.id)
            item_visual = comps["minecraft:item_visual"]
            self.assertEqual(item_visual["geometry"], "minecraft:geometry.full_block", spec.id)
            self.assertEqual(item_visual["material_instances"], comps["minecraft:material_instances"], spec.id)

            geo_path = os.path.join(rp_root, "models", "blocks", short + ".geo.json")
            self.assertTrue(os.path.isfile(geo_path), geo_path)
            with io.open(geo_path, "r", encoding="utf-8") as h:
                geo_doc = json.load(h)
            self.assertEqual(geo_doc["format_version"], "1.12.0", spec.id)
            geo = geo_doc["minecraft:geometry"][0]
            self.assertEqual(geo["description"]["identifier"], geom["identifier"], spec.id)
            bones_by_name = dict((bone["name"], bone) for bone in geo["bones"])

            culling_path = os.path.join(rp_root, "block_culling", short + ".json")
            self.assertTrue(os.path.isfile(culling_path), culling_path)
            with io.open(culling_path, "r", encoding="utf-8") as h:
                culling_doc = json.load(h)
            self.assertEqual(culling_doc["format_version"], "1.21.80", spec.id)
            culling_rules = culling_doc["minecraft:block_culling_rules"]
            self.assertEqual(culling_rules["description"]["identifier"], geom["culling"], spec.id)
            rules = culling_rules["rules"]
            self.assertEqual(tuple(r["direction"] for r in rules), expected_faces, spec.id)
            for rule in rules:
                self.assertEqual(rule["condition"], "same_culling_layer", spec.id)
                part = rule["geometry_part"]
                self.assertEqual(part["face"], rule["direction"], spec.id)
                bone = bones_by_name[part["bone"]]
                cube = bone["cubes"][part["cube"]]
                self.assertIn(part["face"], cube["uv"], spec.id)

    def test_event_binder_remove_whitelist_includes_all_monitored_blocks(self):
        world = FakeWhitelistWorld()
        defs = DefinitionSet()
        binder = ServerEventBinder(EventQueue(), world, DeviceRegistry(defs), defs)
        binder.register_remove_whitelist()
        for bid in ALL_MONITORED_BLOCK_IDS:
            self.assertIn(bid, world.whitelisted)


# ---------------------------------------------------------------------------
# 2. 全蓝图 × 全变体 × 四朝向校验、缺块与空腔检测
# ---------------------------------------------------------------------------

class TestBlueprintsAndPalette(unittest.TestCase):
    def test_all_7_blueprints_all_variants_all_4_facings_form_cleanly(self):
        world = FakeBlockWorld()
        core_pos = (100, 70, 200)
        total_checked = 0
        for bp in MULTIBLOCK_BLUEPRINTS:
            for variant in bp.variants:
                for facing in FACING_ROTATIONS:
                    world.build_blueprint(0, bp.blueprint_id, core_pos, variant_id=variant.variant_id, facing=facing)
                    min_p, max_p = bp.bounding_box(core_pos, facing)
                    block_map = world.read_box(0, min_p, max_p)
                    res = bp.evaluate(core_pos, block_map, facing)
                    self.assertTrue(
                        res.formed,
                        "%s/%s/%s 应成型，mismatches=%r lacked=%r"
                        % (bp.blueprint_id, variant.variant_id, facing, res.mismatches, res.lacked_blocks),
                    )
                    self.assertEqual(res.variant_id, variant.variant_id)
                    total_checked += 1
        self.assertGreaterEqual(total_checked, 7 * 4)

    def test_missing_block_reports_exact_coordinate(self):
        world = FakeBlockWorld()
        core_pos = (0, 64, 0)
        blocks = world.build_blueprint(0, "quantum_cluster", core_pos, facing="east")
        victim = next(p for p in blocks if p != core_pos)
        world.set_block(0, victim, AIR_BLOCK_ID)
        bp = BLUEPRINTS_BY_ID["quantum_cluster"]
        min_p, max_p = bp.bounding_box(core_pos, "east")
        res = bp.evaluate(core_pos, world.read_box(0, min_p, max_p), "east")
        self.assertFalse(res.formed)
        coords = [(m["x"], m["y"], m["z"]) for m in res.mismatches]
        self.assertIn(victim, coords)

    def test_air_cavity_intrusion_invalidates_dyson_sphere(self):
        world = FakeBlockWorld()
        core_pos = (16, 80, 16)
        world.build_blueprint(0, "singularity", core_pos, variant_id="sg_t4", facing="south")
        bp = BLUEPRINTS_BY_ID["singularity"]
        v_t4 = next(v for v in bp.variants if v.variant_id == "sg_t4")
        self.assertTrue(v_t4.air_poses, "奇点戴森球必须声明内部空腔位置")
        rel_air = sorted(v_t4.air_poses)[0]
        intrude_pos = (core_pos[0] + rel_air[0], core_pos[1] + rel_air[1], core_pos[2] + rel_air[2])
        world.set_block(0, intrude_pos, "minecraft:stone")
        min_p, max_p = bp.bounding_box(core_pos, "south")
        res = bp.evaluate(core_pos, world.read_box(0, min_p, max_p), "south")
        self.assertFalse(res.formed)
        coords = [(m["x"], m["y"], m["z"]) for m in res.mismatches]
        self.assertIn(intrude_pos, coords)


# ---------------------------------------------------------------------------
# 3. 检测器：脏区合批、区块卸载保护与端口冲突
# ---------------------------------------------------------------------------

class TestAreaDetectorAndPortExclusivity(unittest.TestCase):
    def test_dirty_coalescing_scans_once_per_tick(self):
        world = FakeBlockWorld()
        mgr = MultiblockManager(world)
        core = (0, 64, 0)
        blocks = world.build_blueprint(0, "chunk_anchor", core, variant_id="ca_3", manager=mgr)
        for pos in list(blocks)[:5]:
            mgr.on_block_placed(0, pos, blocks[pos])
        reads_before = world.box_reads
        mgr.tick(lambda _k, _m: (True, 4))
        self.assertEqual(world.box_reads - reads_before, 1)
        m = mgr.machine_at(NodeKey(0, 0, 64, 0))
        self.assertTrue(m.formed)
        # 稳定后无事件不再扫描
        mgr.tick(lambda _k, _m: (True, 4))
        self.assertEqual(world.box_reads - reads_before, 1)

    def test_chunk_unload_pauses_safely_and_reload_recovers(self):
        world = FakeBlockWorld()
        mgr = MultiblockManager(world)
        # 故意放跨区块边界 (15, 64, 15) 覆盖 chunk (0,0)/(1,0)/(0,1)/(1,1)
        core = (15, 64, 15)
        world.build_blueprint(0, "nano_matrix", core, manager=mgr)
        mgr.tick(lambda _k, _m: (True, 4))
        key = NodeKey(0, 15, 64, 15)
        machine = mgr.machine_at(key)
        self.assertTrue(machine.formed)
        machine.add_pattern({"id": "nano_chip"})

        # 卸载相邻区块 (1, 0)
        world.unloaded.add((0, 1, 0))
        mgr.on_chunk_unloaded(0, 1, 0)
        self.assertFalse(machine.formed)
        self.assertEqual(machine.state, MachineState.PAUSED_UNLOADED)
        self.assertEqual(len(machine.patterns), 1, "跨区块卸载绝不能丢样板")

        # 重载区块 (1, 0)
        world.unloaded.discard((0, 1, 0))
        mgr.on_chunk_loaded(0, 1, 0)
        mgr.tick(lambda _k, _m: (True, 4))
        self.assertTrue(machine.formed)
        self.assertEqual(machine.state, MachineState.ONLINE)
        self.assertEqual(len(machine.patterns), 1)

    def test_exclusive_port_conflict_blocks_second_machine(self):
        world = FakeBlockWorld()
        mgr = MultiblockManager(world)
        # 两座纳米矩阵并排共享一侧端口
        core_a = (0, 64, 0)
        world.build_blueprint(0, "nano_matrix", core_a, manager=mgr)
        mgr.tick(lambda _k, _m: (True, 4))
        key_a = NodeKey(0, 0, 64, 0)
        self.assertTrue(mgr.machine_at(key_a).formed)

        # 找出 A 占用的一个端口，令第二座机器也试图宣称同一独占端口坐标
        area_a = mgr.detector.area_of(key_a)
        port_pos = area_a.last_result.functional_poses["endernet:multiblock_network_port"][0]
        ok, conflicts = mgr.detector.ports.claim(NodeKey(0, 50, 64, 0), 0, [port_pos])
        self.assertFalse(ok)
        self.assertEqual(conflicts, [port_pos])
        self.assertEqual(mgr.owner_of_port(0, port_pos), mgr.machine_at(key_a))


# ---------------------------------------------------------------------------
# 4. 7 座多方块机器核心玩法测试
# ---------------------------------------------------------------------------

class TestSevenMultiblockMachines(unittest.TestCase):
    def test_backbone_master_vs_relay_and_cross_dim_rule(self):
        world = FakeBlockWorld()
        mgr = MultiblockManager(world)
        core_m = (0, 64, 0)
        core_r = (30, 64, 0)
        world.build_blueprint(0, "backbone", core_m, variant_id="master_spire", manager=mgr)
        world.build_blueprint(0, "backbone", core_r, variant_id="relay_tower", manager=mgr)
        mgr.tick(lambda _k, _m: (True, 4))

        master = mgr.machine_at(NodeKey(0, 0, 64, 0))
        relay = mgr.machine_at(NodeKey(0, 30, 64, 0))
        self.assertIsInstance(master, BackboneMatrixMachine)
        self.assertTrue(master.is_master_controller())
        self.assertEqual(master.controller_tier(), 4)
        self.assertEqual(mgr.highest_backbone_tier(), 4)
        self.assertEqual(relay.mode, "relay")
        self.assertEqual(relay.modulation_overhead(via_relay=True), 0.0)

        master.update_pool_from_baseband(faces_32u=4)
        self.assertEqual(master.pool_capacity_u, 128)
        # 跨维度直连必须拒绝
        ok, _ded, reason = master.allocate_remote("c_nether", 1, 32, via_relay=False)
        self.assertFalse(ok)
        self.assertEqual(reason, "cross_dimension_requires_relay")
        # 经中继跨维度 0% 损耗放行
        ok, ded, reason = master.allocate_remote("c_nether", 1, 32, via_relay=True)
        self.assertTrue(ok)
        self.assertEqual(ded, 32)
        # 同维直连有路由加速核时 5% 损耗
        ok, ded2, _r = master.allocate_remote("c_local", 0, 20, via_relay=False)
        self.assertTrue(ok)
        self.assertEqual(ded2, 21)

    def test_quantum_cluster_3d_coupler_synergy_and_entangled_upgrade(self):
        world = FakeBlockWorld()
        mgr = MultiblockManager(world)
        core_std = (0, 64, 0)
        core_ent = (20, 64, 0)
        world.build_blueprint(0, "quantum_cluster", core_std, variant_id="qc_5x5", manager=mgr)
        ent_blocks = world.build_blueprint(0, "quantum_cluster", core_ent, variant_id="qc_5x5", manager=mgr)
        # 将第二座集群的常规刀片全部热升级为纠缠刀片
        for pos, bid in list(ent_blocks.items()):
            if bid == "endernet:quantum_memory_unit":
                world.set_block(0, pos, "endernet:entangled_memory_unit")
                mgr.on_block_placed(0, pos, "endernet:entangled_memory_unit")
            elif bid == "endernet:quantum_parallel_unit":
                world.set_block(0, pos, "endernet:entangled_parallel_unit")
                mgr.on_block_placed(0, pos, "endernet:entangled_parallel_unit")
        mgr.tick(lambda _k, _m: (True, 4))

        std = mgr.machine_at(NodeKey(0, 0, 64, 0))
        ent = mgr.machine_at(NodeKey(0, 20, 64, 0))
        self.assertIsInstance(std, QuantumClusterMachine)
        self.assertTrue(std.formed and ent.formed)
        self.assertGreater(std.coupler_count, 0)
        self.assertGreater(std.synergy_links, 0)
        self.assertGreater(ent.memory_bytes, std.memory_bytes)
        self.assertGreater(ent.parallel_slots, std.parallel_slots)
        self.assertEqual(mgr.total_quantum_memory_bytes(), std.memory_bytes + ent.memory_bytes)
        self.assertEqual(mgr.total_quantum_parallel_slots(), std.parallel_slots + ent.parallel_slots)

    def test_nano_matrix_vaults_atomic_batch_and_teardown_preservation(self):
        world = FakeBlockWorld()
        mgr = MultiblockManager(world)
        core = (0, 64, 0)
        blocks = world.build_blueprint(0, "nano_matrix", core, variant_id="nm_5x5_hi", manager=mgr)
        mgr.tick(lambda _k, _m: (True, 4))
        nm = mgr.machine_at(NodeKey(0, 0, 64, 0))
        self.assertIsInstance(nm, NanoMatrixMachine)
        self.assertTrue(nm.unlocks_nano_assembly())
        self.assertTrue(mgr.has_nano_assembly_unlocked())
        self.assertEqual(nm.max_atomic_batch(), 64)
        self.assertEqual(nm.execute_atomic_batch(100, 32), 32)
        self.assertEqual(nm.execute_atomic_batch(100, 128), 64)
        self.assertGreaterEqual(nm.pattern_slots, 36)
        self.assertTrue(nm.add_pattern({"recipe": "t4_core"}))

        # 拆除一块外壳，样板数据绝不丢失
        victim = next(p for p in blocks if p != core)
        world.set_block(0, victim, AIR_BLOCK_ID)
        mgr.on_block_removed(0, victim, blocks[victim])
        mgr.tick(lambda _k, _m: (True, 4))
        self.assertFalse(nm.formed)
        self.assertEqual(len(nm.patterns), 1)

    def test_singularity_three_stage_safety_never_deletes_items(self):
        world = FakeBlockWorld()
        mgr = MultiblockManager(world)
        core = (0, 70, 0)
        blocks = world.build_blueprint(0, "singularity", core, variant_id="sg_t4", manager=mgr)
        mgr.tick(lambda _k, _m: (True, 4))
        sg = mgr.machine_at(NodeKey(0, 0, 70, 0))
        self.assertIsInstance(sg, SingularityStabilizerMachine)
        self.assertTrue(sg.formed)
        self.assertEqual(sg.horizon_tier, 4)
        self.assertGreater(sg.throughput_per_second(), 0)

        # 投喂质量与稳态结晶进入稳定态
        self.assertEqual(sg.feed_mass("endernet:dense_mass_cube", 2), 160)
        self.assertEqual(sg.feed_mass("endernet:hyper_mass_core", 1), 800)
        sg.feed_mass("endernet:resonance_stabilizer_crystal", 5)
        mgr.tick(lambda _k, _m: (True, 4))
        self.assertEqual(sg.state, MachineState.ONLINE)

        # 存入巨量物品（视界 IV 无上限）
        self.assertEqual(sg.insert_item("minecraft:diamond", 500000), 500000)

        # 断电 60 秒（1200 tick）进入 BUFFERING -> STASIS_READONLY
        sg.alert_ticks_left = 2
        mgr.tick(lambda _k, _m: (False, 4))
        self.assertEqual(sg.state, MachineState.BUFFERING)
        mgr.tick(lambda _k, _m: (False, 4))
        mgr.tick(lambda _k, _m: (False, 4))
        self.assertEqual(sg.state, MachineState.STASIS_READONLY)

        # 静滞只读铁律：禁止存入，始终允许取出，数据绝不删除！
        self.assertEqual(sg.insert_item("minecraft:diamond", 100), 0)
        self.assertEqual(sg.extract_item("minecraft:diamond", 1000), 1000)
        self.assertEqual(sg.storage["minecraft:diamond"], 499000)

        # 恢复供电 5 秒（100 tick）回到 ONLINE
        for _ in range(SingularityStabilizerMachine.RECOVER_TICKS_NEEDED):
            mgr.tick(lambda _k, _m: (True, 4))
        self.assertEqual(sg.state, MachineState.ONLINE)
        self.assertEqual(sg.insert_item("minecraft:diamond", 1000), 1000)

        # 拆掉一块引力约束环再装回：库存完好无损！
        victim = next(p for p in blocks if p != core)
        world.set_block(0, victim, AIR_BLOCK_ID)
        mgr.on_block_removed(0, victim, blocks[victim])
        mgr.tick(lambda _k, _m: (True, 4))
        self.assertFalse(sg.formed)
        self.assertEqual(sg.storage["minecraft:diamond"], 500000)
        world.set_block(0, victim, blocks[victim])
        mgr.on_block_placed(0, victim, blocks[victim])
        mgr.tick(lambda _k, _m: (True, 4))
        self.assertTrue(sg.formed)
        self.assertEqual(sg.storage["minecraft:diamond"], 500000)

    def test_entropy_reactor_modes_throttle_and_draw(self):
        world = FakeBlockWorld()
        mgr = MultiblockManager(world)
        core = (0, 64, 0)
        world.build_blueprint(0, "entropy_reactor", core, variant_id="er_b", manager=mgr)
        mgr.tick(lambda _k, _m: (True, 4))
        er = mgr.machine_at(NodeKey(0, 0, 64, 0))
        self.assertIsInstance(er, EntropyReactorMachine)
        self.assertEqual(er.mode, "B")
        self.assertGreater(er.capacitor_count, 0)
        self.assertTrue(er.feed_fuel("endernet:ender_dust", 4))
        self.assertTrue(er.feed_fuel("endernet:hyper_mass_core", 1))
        mgr.tick(lambda _k, _m: (True, 4))
        self.assertEqual(er.current_rate, 16384)
        self.assertEqual(er.energy_stored, 16384)
        self.assertEqual(mgr.draw_reactor_energy(10000), 10000)
        self.assertEqual(er.energy_stored, 6384)

        # 超过 95% 满电自动节流不点火
        er.burn_ticks_left = 0
        er.energy_stored = int(er.energy_capacity * 0.96)
        er.feed_fuel("endernet:hyper_mass_core", 1)
        mgr.tick(lambda _k, _m: (True, 4))
        self.assertEqual(er.burn_ticks_left, 0)

    def test_industrial_matrix_counts_virtual_lanes(self):
        world = FakeBlockWorld()
        mgr = MultiblockManager(world)
        core = (0, 64, 0)
        world.build_blueprint(0, "industrial_matrix", core, variant_id="im_5x5", manager=mgr)
        mgr.tick(lambda _k, _m: (True, 4))
        im = mgr.machine_at(NodeKey(0, 0, 64, 0))
        self.assertIsInstance(im, IndustrialMatrixMachine)
        self.assertTrue(im.formed)
        self.assertGreater(im.total_cores, 0)
        total_lanes = (
            im.parallel_lanes_for(INSCRIBER_ID)
            + im.parallel_lanes_for(CHARGER_ID)
            + im.parallel_lanes_for(INFUSER_ID)
            + im.parallel_lanes_for(HOT_PRESS_ID)
            + im.parallel_lanes_for(MEDIUM_FABRICATOR_ID)
        )
        self.assertGreaterEqual(total_lanes, 16)

    def test_chunk_anchor_tiers_keepalive_and_release(self):
        world = FakeBlockWorld()
        keepalive = FakeKeepalive()
        mgr = MultiblockManager(world, keepalive=keepalive)
        core = (0, 64, 0)
        world.build_blueprint(0, "chunk_anchor", core, variant_id="ca_7", manager=mgr)
        mgr.tick(lambda _k, _m: (True, 4))
        ca = mgr.machine_at(NodeKey(0, 0, 64, 0))
        self.assertIsInstance(ca, ChunkAnchorMachine)
        self.assertEqual(ca.chunk_quota, 16)
        self.assertEqual(len(keepalive.areas), 1)
        self.assertTrue(ca.add_chunk(0, 5, 5))
        self.assertEqual(len(keepalive.areas), 2)

        # 断电立即释放全部常加载区
        mgr.tick(lambda _k, _m: (False, 4))
        self.assertEqual(len(keepalive.areas), 0)
        # 复电自动重新挂载
        mgr.tick(lambda _k, _m: (True, 4))
        self.assertEqual(len(keepalive.areas), 2)
        # 停机释放全部常加载区
        mgr.stop()
        self.assertEqual(len(keepalive.areas), 0)


# ---------------------------------------------------------------------------
# 5. 持久化与 ServerBootstrap 集成测试
# ---------------------------------------------------------------------------

class TestPersistenceAndBootstrapIntegration(unittest.TestCase):
    def _register_multiblock_ports(self, server, dim, blocks):
        """把测试蓝图中的多方块网络端口与基带耦合端口登记进注册表（模拟真实世界的放置/区块加载）。"""
        for pos, bid in blocks.items():
            if server.definitions.has(bid):
                server.registry.register(NodeKey.from_tuple(dim, pos), bid)

    def _wire_cable_line(self, server, dim, positions, cable_id="endernet:ender_dense_cable"):
        for pos in positions:
            server.registry.register(NodeKey.from_tuple(dim, pos), cable_id)
        server.topology.mark_all_dirty()
        server.tick()

    def test_unwired_channel_limit_and_energy_drain_end_to_end(self):
        from endernet.common.cable_shapes import SIDE_ARM, SIDE_NONE
        from endernet.common.definitions import STATUS_CONFLICT, STATUS_ONLINE
        from endernet.common.identity import face_mask
        from endernet.server.devices.catalog import CABLE_CUTS_KEY
        from endernet.server.network import ControllerState, EnergyPolicy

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
        try:
            # 1. 不接光缆与基带时：主控报未紧贴基带，反应堆、奇点与纳米矩阵均报未接入网络
            b_bm = world.build_blueprint(0, "backbone", (0, 64, 0), variant_id="master_spire", manager=server.multiblocks)
            b_er = world.build_blueprint(0, "entropy_reactor", (10, 64, 0), variant_id="er_b", manager=server.multiblocks)
            b_sg = world.build_blueprint(0, "singularity", (20, 64, 0), variant_id="sg_t4", manager=server.multiblocks)
            b_nm = world.build_blueprint(0, "nano_matrix", (30, 64, 0), variant_id="nm_5x5_hi", manager=server.multiblocks)
            for b in (b_bm, b_er, b_sg, b_nm):
                self._register_multiblock_ports(server, 0, b)
            server.topology.mark_all_dirty()
            server.tick()

            bm = server.multiblocks.machine_at(NodeKey(0, 0, 64, 0))
            er = server.multiblocks.machine_at(NodeKey(0, 10, 64, 0))
            sg = server.multiblocks.machine_at(NodeKey(0, 20, 64, 0))
            nm = server.multiblocks.machine_at(NodeKey(0, 30, 64, 0))
            self.assertEqual(bm.state, MachineState.OFFLINE_NO_NETWORK)
            self.assertEqual(sg.state, MachineState.OFFLINE_NO_NETWORK)
            self.assertEqual(nm.state, MachineState.OFFLINE_NO_NETWORK)

            # 2. 紧贴主骨干基带耦合端口放置 32 位网络基带，并用 8u 玻璃光缆串起反应堆/奇点/纳米矩阵
            #    校验：基带耦合端口紧贴基带才生效，光缆与多方块网络端口在拓扑和客户端状态中均为真连接！
            er.feed_fuel("endernet:ender_dust", 16)
            er.feed_fuel("endernet:hyper_mass_core", 4)
            sg.feed_mass("endernet:hyper_mass_core", 4)
            sg.feed_mass("endernet:resonance_stabilizer_crystal", 4)

            p_cp = bm.functional_poses["endernet:baseband_coupling_port"][0]  # (0, 64, -4)
            bb_pos = (p_cp[0], p_cp[1], p_cp[2] - 1)  # (0, 64, -5)，紧贴基带耦合端口北侧
            server.registry.register(NodeKey.from_tuple(0, bb_pos), "endernet:network_baseband_32")

            p_er = er.functional_poses["endernet:multiblock_network_port"][0]
            p_sg = sg.functional_poses["endernet:multiblock_network_port"][0]
            p_nm = nm.functional_poses["endernet:multiblock_network_port"][0]
            # 沿 z=-6、y=64 铺一条从基带北侧 (0,64,-6) 出发连通三座机器网络端口的 8u 玻璃光缆总线
            bus_coords = set([(bb_pos[0], bb_pos[1], -6)])
            for port in (p_er, p_sg, p_nm):
                px, py, pz = port
                step = -1 if pz >= -6 else 1
                for z in range(pz + step, -6 + step, step):
                    bus_coords.add((px, py, z))
                bus_coords.add((px, py, -6))
            xs = [bb_pos[0]] + [p[0] for p in (p_er, p_sg, p_nm)]
            for x in range(min(xs), max(xs) + 1):
                bus_coords.add((x, 64, -6))

            self._wire_cable_line(server, 0, sorted(bus_coords), cable_id="endernet:ender_glass_cable")
            server.tick()
            server.tick()

            # 客户端光缆外观断言：紧贴纳米矩阵网络端口的那节光缆朝南必须亮起连接臂 SIDE_ARM(1)！
            nm_adj_cable = NodeKey(0, p_nm[0], p_nm[1], p_nm[2] - 1)
            nm_adj_rec = server.registry.get(nm_adj_cable)
            self.assertEqual(server.cables.expected_sides(nm_adj_rec)["south"], SIDE_ARM)
            # 确认主骨干宏域频道池来自紧贴基带的未占外露面（32u × 4 未占面 = 128u）
            self.assertGreater(bm.pool_capacity_u, 0)
            # 8u 光缆上只有奇点(8u)获准，纳米矩阵(8u)由统一 AdmissionService 拦下报频道不足
            self.assertEqual(bm.state, MachineState.ONLINE)
            self.assertEqual(er.state, MachineState.ONLINE)
            self.assertEqual(sg.state, MachineState.ONLINE)
            self.assertEqual(nm.state, MachineState.OFFLINE_NO_CHANNELS)

            # 3. 升级成 32u 致密光缆 -> 奇点(8u) + 纳米矩阵(8u) = 16u <= 32u，全部上线且真实扣减反应堆能量！
            for pos in bus_coords:
                server.registry.unregister(NodeKey.from_tuple(0, pos))
            self._wire_cable_line(server, 0, sorted(bus_coords), cable_id="endernet:ender_dense_cable")
            server.tick()
            server.tick()
            self.assertEqual(sg.state, MachineState.ONLINE)
            self.assertEqual(nm.state, MachineState.ONLINE)
            # 反应堆单 tick 产 16384 EN，但全网多方块消耗 (48+1024+16) = 1088 EN/t，实际净增应小于 16384
            stored_before = er.energy_stored
            server.tick()
            self.assertLess(er.energy_stored - stored_before, 16384)
            self.assertGreater(er.energy_stored - stored_before, 14000)

            # 4. 扳手切断纳米矩阵端口相邻光缆的南面 -> 拓扑与客户端外观与机器状态三方同步断开！
            server.registry.update_config(nm_adj_cable, {CABLE_CUTS_KEY: face_mask(["south"])})
            server.topology.mark_dirty(nm_adj_cable)
            server.tick()
            server.tick()
            self.assertEqual(server.cables.expected_sides(server.registry.get(nm_adj_cable))["south"], SIDE_NONE)
            self.assertEqual(nm.state, MachineState.OFFLINE_NO_NETWORK)
            # 恢复切断面 -> 重新上线
            server.registry.update_config(nm_adj_cable, {CABLE_CUTS_KEY: 0})
            server.topology.mark_dirty(nm_adj_cable)
            server.tick()
            server.tick()
            self.assertEqual(nm.state, MachineState.ONLINE)

            # 5. 纯主骨干 + 熵能反应堆网络下接入普通终界设备（通用终端）-> 同样能正常上线且外观亮绿！
            term_key = NodeKey(0, bb_pos[0] + 1, bb_pos[1], bb_pos[2])
            server.registry.register(term_key, "endernet:common_terminal")
            server.topology.mark_all_dirty()
            server.tick()
            server.tick()
            self.assertEqual(server.status_looks.look_of(server.registry.get(term_key)), STATUS_ONLINE)

            # 6. 同网再贴上一台旧控制器（末影网络控制器）-> 触发标准控制器冲突！
            #    旧控制器变红(STATUS_CONFLICT)，主骨干与所有多方块全部进入 OFFLINE_CONTROLLER_CONFLICT！
            old_ctrl_key = NodeKey(0, bb_pos[0] - 1, bb_pos[1], bb_pos[2])
            server.registry.register(old_ctrl_key, "endernet:ender_network_controller")
            server.topology.mark_all_dirty()
            server.tick()
            server.tick()
            comp = server.topology.snapshot().component_of(old_ctrl_key)
            self.assertEqual(comp.controller_state, ControllerState.CONFLICT)
            self.assertEqual(server.status_looks.look_of(server.registry.get(old_ctrl_key)), STATUS_CONFLICT)
            self.assertEqual(bm.state, MachineState.OFFLINE_CONTROLLER_CONFLICT)
            self.assertEqual(nm.state, MachineState.OFFLINE_CONTROLLER_CONFLICT)
            # 拆掉旧控制器 -> 冲突自动解除，待拓扑重建完成全网恢复在线！
            server.registry.unregister(old_ctrl_key)
            server.topology.mark_all_dirty()
            for _ in range(4):
                server.tick()
            self.assertEqual(bm.state, MachineState.ONLINE)
            self.assertEqual(nm.state, MachineState.ONLINE)

            # 7. 基带耦合端口禁止接光缆（只能紧贴基带）
            wrong_cable = NodeKey(0, p_cp[0] + 1, p_cp[1], p_cp[2])
            server.registry.register(wrong_cable, "endernet:ender_dense_cable")
            verdict = server.topology.explain_link(NodeKey.from_tuple(0, p_cp), wrong_cable)
            self.assertFalse(verdict["connected"])
            self.assertEqual(verdict["reason"], "baseband_coupler_only_accepts_baseband")
            server.registry.unregister(wrong_cable)

            # 存入下界合金并检查 VFX 快照同时包含奇点与纳米矩阵
            self.assertEqual(sg.insert_item("minecraft:netherite_ingot", 256), 256)
            vfx = server.multiblocks.vfx_snapshot()
            kinds = set(entry["kind"] for entry in vfx)
            self.assertEqual(kinds, set(["singularity", "nano_matrix"]))
            self.assertTrue(all(entry["active"] for entry in vfx))

            diag = server.diagnostics()["multiblocks"]
            self.assertEqual(diag["total"], 4)
            self.assertEqual(diag["formed"], 4)
            self.assertEqual(diag["backbone_tier"], 4)
            self.assertGreater(diag["reactor_supply_en"], 0)
        finally:
            server.stop()

        # 重建第二实例并经区块加载事件自动恢复核心与黑洞库存
        server2 = ServerBootstrap(
            multiblock_reader=world,
            multiblock_keepalive=keepalive,
            multiblock_state_store=store,
        )
        server2.start(bind_engine=False)
        try:
            server2.multiblocks.on_chunk_loaded(
                0, 20 >> 4, 0,
                block_entities=[{"blockName": "endernet:singularity_stabilizer_core", "pos": (20, 64, 0)}],
            )
            server2.tick()
            sg2 = server2.multiblocks.machine_at(NodeKey(0, 20, 64, 0))
            self.assertIsNotNone(sg2)
            self.assertTrue(sg2.formed)
            self.assertEqual(sg2.storage.get("minecraft:netherite_ingot"), 256)
        finally:
            server2.stop()

    def test_block_use_on_multiblock_core_uses_block_use_pos(self):
        """回归保护：右键多方块核心不得再触发 BlockUse.position AttributeError。"""
        world = FakeBlockWorld()
        mgr = MultiblockManager(world)
        world.build_blueprint(0, "chunk_anchor", (0, 64, 0), variant_id="ca_3", manager=mgr)
        mgr.tick(lambda _k, _m: (True, 4))

        defs = DefinitionSet()
        binder = ServerEventBinder(EventQueue(), FakeWhitelistWorld(), DeviceRegistry(defs), defs, multiblocks=mgr)
        binder._is_sneaking = lambda _pid: False

        class _DummyEvent(object):
            blockName = "endernet:chunk_anchor_core"
            playerId = "p1"
            dimensionId = 0
            x, y, z = 0, 64, 0
            item = None
            cancelled = False

            def cancel(self):
                self.cancelled = True

        evt = _DummyEvent()
        binder._on_block_use(evt)
        self.assertTrue(evt.cancelled)
        self.assertEqual(binder.counts.get("multiblock_core_inspected"), 1)


class _FakeInvOps(object):
    """离线假玩家背包，验证真实扣物/发物不丢失 NBT。"""

    def __init__(self, slots=None, chunk=(0, 10, -5)):
        self.slots = dict(slots or {})
        self.given = []
        self.chunk = chunk

    def read_slot(self, _pid, eslot):
        item = self.slots.get(int(eslot))
        return dict(item) if item else None

    def all_slots(self, _pid):
        return dict((k, dict(v)) for k, v in self.slots.items() if v and int(v.get("count", 0)) > 0)

    def consume_slot(self, _pid, eslot, count):
        eslot = int(eslot)
        cur = self.slots.get(eslot)
        if not cur:
            return 0, None
        have = int(cur.get("count", 0))
        take = min(have, int(count))
        if take <= 0:
            return 0, None
        copy_item = dict(cur)
        left = have - take
        if left <= 0:
            del self.slots[eslot]
        else:
            self.slots[eslot]["count"] = left
        return take, copy_item

    def give_item_dict(self, _pid, item_dict):
        self.given.append(dict(item_dict))
        return True

    def player_chunk(self, _pid):
        return self.chunk


class _FakePortSlots(object):
    def __init__(self, items=None, size=9):
        base = list(items or [])
        while len(base) < size:
            base.append(None)
        self.items = base[:size]

    def read(self, idx):
        return self.items[idx]

    def write(self, idx, item):
        if item is None or item.get("count", 0) <= 0:
            self.items[idx] = None
        else:
            self.items[idx] = dict(item)
        return True


class TestMultiblockGuiAndBridges(unittest.TestCase):
    def _build_full_network(self):
        from endernet.server.bootstrap import ServerBootstrap

        world = FakeBlockWorld()
        server = ServerBootstrap(multiblock_reader=world)
        server.start(bind_engine=False)
        server.multiblocks.world_reader = world
        server.multiblocks.detector.reader = world

        # 1. Backbone Master at (0, 64, 0) + baseband_32 directly adjacent to its coupler
        b_bm = world.build_blueprint(0, "backbone", (0, 64, 0), variant_id="master_spire", manager=server.multiblocks)
        b_er = world.build_blueprint(0, "entropy_reactor", (12, 64, 0), variant_id="er_a", manager=server.multiblocks)
        b_nm = world.build_blueprint(0, "nano_matrix", (24, 64, 0), variant_id="nm_5x5_std", manager=server.multiblocks)
        b_sg = world.build_blueprint(0, "singularity", (36, 64, 0), variant_id="sg_t2", manager=server.multiblocks)
        b_ca = world.build_blueprint(0, "chunk_anchor", (48, 64, 0), variant_id="ca_3", manager=server.multiblocks)
        for b in (b_bm, b_er, b_nm, b_sg, b_ca):
            for pos, bid in b.items():
                if server.definitions.has(bid):
                    server.registry.register(NodeKey.from_tuple(0, pos), bid)
        server.multiblocks.detector.flush_dirty()

        bm = server.multiblocks.machine_at(NodeKey(0, 0, 64, 0))
        couplers = sorted(bm.functional_poses.get("endernet:baseband_coupling_port", ()))
        bb_pos = (couplers[0][0], couplers[0][1], couplers[0][2] - 1)
        bb_key = NodeKey(0, bb_pos[0], bb_pos[1], bb_pos[2])
        server.registry.register(bb_key, "endernet:network_baseband_32")

        er = server.multiblocks.machine_at(NodeKey(0, 12, 64, 0))
        er.feed_fuel("endernet:resonance_stabilizer_crystal", 5)

        nm = server.multiblocks.machine_at(NodeKey(0, 24, 64, 0))

        sg = server.multiblocks.machine_at(NodeKey(0, 36, 64, 0))
        sg.feed_mass("endernet:dense_mass_cube", 20)
        sg.feed_mass("endernet:resonance_stabilizer_crystal", 5)

        ca = server.multiblocks.machine_at(NodeKey(0, 48, 64, 0))

        # 用一条清晰的 z=-6 主干致密光缆连通主骨干基带与 4 台多方块的 multiblock_network_port
        occupied = set(world.blocks.keys())
        trunk_z = -6
        trunk_y = 64

        def _reg_cable(x, y, z):
            if (0, x, y, z) in occupied:
                return
            k = NodeKey(0, x, y, z)
            if server.registry.get(k) is None:
                server.registry.register(k, "endernet:ender_dense_cable")

        # 基带走到主干
        for z in range(trunk_z, bb_pos[2]):
            _reg_cable(bb_pos[0], trunk_y, z)
        if bb_pos[1] != trunk_y:
            for y in range(min(bb_pos[1], trunk_y), max(bb_pos[1], trunk_y) + 1):
                _reg_cable(bb_pos[0], y, bb_pos[2] - 1)
        for x in range(-4, 56):
            _reg_cable(x, trunk_y, trunk_z)
        for m in (er, nm, sg, ca):
            px, py, pz = sorted(m.functional_poses["endernet:multiblock_network_port"])[0]
            # 从端口外侧紧邻空位引出到 (px, trunk_y, trunk_z)
            tap = None
            for dx, dy, dz in ((0, 0, -1), (-1, 0, 0), (1, 0, 0), (0, 0, 1)):
                cand = (px + dx, py + dy, pz + dz)
                if (0, cand[0], cand[1], cand[2]) not in occupied:
                    tap = cand
                    break
            tx, ty, tz = tap
            _reg_cable(tx, ty, tz)
            for y in range(min(ty, trunk_y), max(ty, trunk_y) + 1):
                _reg_cable(tx, y, tz)
            for z in range(min(tz, trunk_z), max(tz, trunk_z) + 1):
                _reg_cable(tx, trunk_y, z)

        server.topology.mark_all_dirty()
        for _ in range(4):
            server.tick()
        return server, bm, er, nm, sg, ca

    def test_nano_matrix_native_paged_container_veto_sync_and_overflow_drop(self):
        from endernet.common.resources import ResourceKey, unbox_engine_value
        from endernet.server.adapters.channels.multiblock_ui import MultiblockUiService
        from endernet.server.adapters.multiblock import accepts_multiblock_container_put
        from endernet.server.crafting import patterns as pattern_codec
        from endernet.server.crafting.terminals import encode_template_item

        server, _bm, _er, nm, _sg, _ca = self._build_full_network()
        defn1 = pattern_codec.PatternDefinition(
            pattern_codec.MODE_CRAFTING,
            (pattern_codec.PatternStack(ResourceKey.item("minecraft:iron_ingot"), 9),),
            (pattern_codec.PatternStack(ResourceKey.item("minecraft:iron_block"), 1),),
        )
        defn2 = pattern_codec.PatternDefinition(
            pattern_codec.MODE_CRAFTING,
            (pattern_codec.PatternStack(ResourceKey.item("minecraft:gold_ingot"), 9),),
            (pattern_codec.PatternStack(ResourceKey.item("minecraft:gold_block"), 1),),
        )
        _k1, tpl1 = encode_template_item(defn1)
        _k2, tpl2 = encode_template_item(defn2)

        # 槽位准入校验：拒收非样板（泥土）、放行有效已编码样板
        dirt = {"newItemName": "minecraft:dirt", "newAuxValue": 0, "count": 4}
        self.assertFalse(accepts_multiblock_container_put(server.multiblocks, nm.core_key, 0, dirt))
        self.assertTrue(accepts_multiblock_container_put(server.multiblocks, nm.core_key, 0, tpl1))

        # 模拟 24 格（8×3）原生方块容器
        self.assertEqual(nm.PAGE_SIZE, 24)
        native_box = _FakePortSlots(size=24)
        pushed_snaps = []
        ui = MultiblockUiService(
            server,
            publish=lambda _p, s: pushed_snaps.append(s),
            slot_factory=lambda _k: native_box,
        )
        self.assertTrue(ui.open_container_core_for_player("p1", nm.core_key, "endernet:nano_matrix_core"))
        self.assertEqual(pushed_snaps[-1]["container_screen"], "endernet_mb_nano_matrix.main")

        # 第 1 页 0 号槽放入铁块样板 -> 实时同步进 machine.patterns 与 PatternStore
        native_box.write(0, tpl1)
        self.assertTrue(ui.on_container_changed(nm.core_key))
        self.assertEqual(len(nm.patterns), 1)
        cands = server.patterns.candidates(ResourceKey.item("minecraft:iron_block"))
        self.assertEqual(len(cands), 1)
        self.assertEqual(cands[0]["provider"].device_id, "endernet:nano_matrix_core")

        # 切到第 2 页：原生 36 格被清空为第 2 页内容，第 1 页样板仍保留并继续在 PatternStore 可用
        ui.handle_action("p1", {"core_pos": [0, 24, 64, 0], "action": "nano_next_page"})
        self.assertEqual(nm.current_page, 1)
        self.assertIsNone(native_box.read(0))
        self.assertEqual(len(server.patterns.candidates(ResourceKey.item("minecraft:iron_block"))), 1)

        # 在第 2 页 5 号槽放入金块样板 -> 两页共 2 枚样板同时在 PatternStore 生效
        native_box.write(5, tpl2)
        self.assertTrue(ui.on_container_changed(nm.core_key))
        self.assertEqual(len(nm.patterns), 2)
        self.assertEqual(len(server.patterns.candidates(ResourceKey.item("minecraft:gold_block"))), 1)

        # 切回第 1 页：原生 0 号槽无损还原铁块样板，且 overflow_items_for_drop() 包含第 2 页金块样板
        ui.handle_action("p1", {"core_pos": [0, 24, 64, 0], "action": "nano_prev_page"})
        self.assertEqual(nm.current_page, 0)
        restored_item = native_box.read(0)
        self.assertIsNotNone(restored_item)
        restored = pattern_codec.read_pattern(unbox_engine_value(restored_item.get("userData")))
        self.assertEqual(restored.digest(), defn1.digest())
        drops = nm.overflow_items_for_drop()
        self.assertEqual(len(drops), 1)
        self.assertEqual(
            pattern_codec.read_pattern(unbox_engine_value(drops[0].get("userData"))).digest(),
            defn2.digest(),
        )

        # 取走第 1 页样板 -> PatternStore 摘除铁块样板，仅剩金块样板
        native_box.write(0, None)
        ui.on_container_changed(nm.core_key)
        self.assertEqual(server.patterns.candidates(ResourceKey.item("minecraft:iron_block")), [])
        self.assertEqual(len(server.patterns.candidates(ResourceKey.item("minecraft:gold_block"))), 1)

    def test_singularity_native_core_slots_and_terminal_storage_bridge_with_readonly_stasis(self):
        from endernet.common.resources import ResourceKey
        from endernet.server.adapters.channels.multiblock_ui import build_multiblock_snapshot
        from endernet.server.adapters.multiblock import (
            accepts_multiblock_container_put,
            drain_port_containers,
        )
        from endernet.server.multiblock.machines import MachineState

        server, _bm, _er, _nm, sg, _ca = self._build_full_network()
        cube = {"newItemName": "endernet:dense_mass_cube", "newAuxValue": 0, "count": 3}
        crystal = {"newItemName": "endernet:resonance_stabilizer_crystal", "newAuxValue": 0, "count": 2}
        # 奇点核心 2 格槽位校验：槽 1 只收稳态结晶，槽 0 收任意质量物品
        self.assertTrue(accepts_multiblock_container_put(server.multiblocks, sg.core_key, 0, cube))
        self.assertFalse(accepts_multiblock_container_put(server.multiblocks, sg.core_key, 1, cube))
        self.assertTrue(accepts_multiblock_container_put(server.multiblocks, sg.core_key, 1, crystal))

        before_mass = sg.mass_buffer
        before_cr = sg.crystal_buffer
        core_slots = _FakePortSlots([cube, crystal], size=2)
        drained = drain_port_containers(
            server.multiblocks,
            slot_factory=lambda k: core_slots if k == sg.core_key else _FakePortSlots(size=36),
        )
        self.assertEqual(drained, 5)
        self.assertIsNone(core_slots.read(0))
        self.assertIsNone(core_slots.read(1))
        self.assertAlmostEqual(sg.mass_buffer, before_mass + 240.0, places=2)
        self.assertEqual(sg.crystal_buffer, before_cr + 2)

        # 验证奇点已挂载到所在网络分量的 StorageService，终端可直接存取
        from endernet.server.network import ServiceId

        comp_id = sg.connected_component_id
        self.assertIsNotNone(comp_id)
        storage = server.runtimes.runtime(comp_id).services.get(ServiceId.STORAGE)
        diamond = ResourceKey.item("minecraft:diamond")
        ins_rcpt = storage.commit_insert("sg_ins_1", diamond, 50, now_tick=server.clock.current_tick())
        self.assertEqual(ins_rcpt.moved, 50)
        self.assertEqual(sg.storage.get("minecraft:diamond"), 50)
        self.assertEqual(storage.query(diamond)["stored"], 50)

        # 切换到静滞只读态：禁止写入但仍允许全量取出，彻底防死锁；且各离线态快照无异常
        for st in (
            MachineState.OFFLINE_NO_NETWORK,
            MachineState.OFFLINE_NO_CONTROLLER,
            MachineState.OFFLINE_CONTROLLER_CONFLICT,
            MachineState.OFFLINE_NO_CHANNELS,
            MachineState.OFFLINE_NO_POWER,
            MachineState.BUFFERING,
            MachineState.STASIS_READONLY,
        ):
            sg.state = st
            snap = build_multiblock_snapshot(sg)
            self.assertFalse(snap["device_status"]["online"])
            self.assertTrue(snap["device_status"]["reasons"])
        sg.state = MachineState.STASIS_READONLY
        blocked_rcpt = storage.commit_insert("sg_ins_blocked", diamond, 10, now_tick=server.clock.current_tick())
        self.assertEqual(blocked_rcpt.moved, 0)
        ext_rcpt = storage.commit_extract("sg_ext_1", diamond, 50, now_tick=server.clock.current_tick())
        self.assertEqual(ext_rcpt.moved, 50)
        self.assertEqual(sg.storage.get("minecraft:diamond", 0), 0)

    def test_reactor_and_anchor_gui_and_port_container_suction(self):
        from endernet.server.adapters.channels.multiblock_ui import MultiblockUiService
        from endernet.server.adapters.multiblock import (
            accepts_multiblock_container_put,
            drain_port_containers,
        )

        server, _bm, er, _nm, sg, ca = self._build_full_network()
        pearl = {"newItemName": "minecraft:ender_pearl", "newAuxValue": 0, "count": 4}
        cube = {"newItemName": "endernet:dense_mass_cube", "newAuxValue": 0, "count": 2}
        dust = {"newItemName": "endernet:ender_dust", "newAuxValue": 0, "count": 3}
        # 反应堆核心 2 格槽位校验：模式 A 槽 0 拒收模式 B 燃料、放行末影珍珠；模式 A 不耗末影粉，槽 1 拒收防误吞
        self.assertFalse(accepts_multiblock_container_put(server.multiblocks, er.core_key, 0, cube))
        self.assertTrue(accepts_multiblock_container_put(server.multiblocks, er.core_key, 0, pearl))
        self.assertFalse(accepts_multiblock_container_put(server.multiblocks, er.core_key, 1, pearl))
        self.assertFalse(accepts_multiblock_container_put(server.multiblocks, er.core_key, 1, dust))

        inv = _FakeInvOps({
            2: {"newItemName": "endernet:resonance_stabilizer_crystal", "newAuxValue": 0, "count": 3},
        }, chunk=(0, 99, -88))
        ui = MultiblockUiService(server, inv_ops=inv, publish=lambda _p, _s: None)

        # 锚定塔 GUI：切换邻近区块、锚定玩家当前区块、补充稳态结晶
        own_cx, own_cz = 48 >> 4, 0 >> 4
        ui.handle_action("p1", {"core_pos": [0, 48, 64, 0], "action": "anchor_toggle_chunk", "dim": 0, "cx": own_cx + 1, "cz": own_cz})
        self.assertIn((0, own_cx + 1, own_cz), ca.anchored_chunks)
        ui.handle_action("p1", {"core_pos": [0, 48, 64, 0], "action": "anchor_add_player_chunk"})
        self.assertIn((0, 99, -88), ca.anchored_chunks)
        ui.handle_action("p1", {"core_pos": [0, 48, 64, 0], "action": "anchor_feed_crystal"})
        self.assertEqual(ca.crystal_buffer, 1)
        self.assertEqual(inv.slots[2]["count"], 2)

        # 原生核心 2 格 + 端口 9 格自动吸入
        er_io = sorted(er.functional_poses["endernet:multiblock_io_port"])[0]
        sg_mass = sorted(sg.functional_poses["endernet:mass_intake_port"])[0]
        fake_containers = {
            er.core_key: _FakePortSlots([pearl, dust], size=2),
            NodeKey(0, er_io[0], er_io[1], er_io[2]): _FakePortSlots([
                {"newItemName": "minecraft:blaze_powder", "newAuxValue": 0, "count": 6},
                {"newItemName": "minecraft:dirt", "newAuxValue": 0, "count": 5},  # 无效燃料应原样保留
            ]),
            NodeKey(0, sg_mass[0], sg_mass[1], sg_mass[2]): _FakePortSlots([
                {"newItemName": "minecraft:cobblestone", "newAuxValue": 0, "count": 32},
                None, None, None, None, None, None, None,
                {"newItemName": "minecraft:cobblestone", "newAuxValue": 0, "count": 8},
            ]),
        }
        before_sg_mass = sg.mass_buffer
        drained = drain_port_containers(
            server.multiblocks,
            slot_factory=lambda k: fake_containers.get(k, _FakePortSlots(size=36)),
        )
        self.assertEqual(drained, 50)
        self.assertEqual(er.fuel_queue.get("minecraft:ender_pearl"), 4)
        self.assertEqual(er.catalyst_dust, 0)
        self.assertIsNotNone(fake_containers[er.core_key].items[1])  # 模式 A 保留末影粉，不误吞
        self.assertEqual(er.fuel_queue.get("minecraft:blaze_powder"), 6)
        self.assertIsNotNone(fake_containers[NodeKey(0, er_io[0], er_io[1], er_io[2])].items[1])
        self.assertAlmostEqual(sg.mass_buffer, before_sg_mass + 40.0, places=2)

        # 端口容器在线/离线状态快照推送（复用 device_stat_bar）
        port_snaps = []
        ui_port = MultiblockUiService(server, inv_ops=inv, publish=lambda _p, s: port_snaps.append(s))
        self.assertTrue(ui_port.open_port_for_player("p1", NodeKey(0, sg_mass[0], sg_mass[1], sg_mass[2]), "endernet:mass_intake_port"))
        self.assertEqual(port_snaps[-1]["port_screen"], "endernet_mass_intake_port.main")
        self.assertTrue(port_snaps[-1]["device_status"]["online"])
        # 孤立未成型端口应报告离线
        self.assertTrue(ui_port.open_port_for_player("p2", NodeKey(0, 999, 64, 999), "endernet:multiblock_io_port"))
        self.assertEqual(port_snaps[-1]["port_screen"], "endernet_multiblock_io_port.main")
        self.assertFalse(port_snaps[-1]["device_status"]["online"])
        self.assertTrue(port_snaps[-1]["device_status"]["reasons"])

    def test_industrial_matrix_five_tab_recipe_isolation_paging_and_pattern_store(self):
        from endernet.common.materials import (
            CHARGER_ID,
            HOT_PRESS_ID,
            INFUSER_ID,
            INSCRIBER_ID,
            MEDIUM_FABRICATOR_ID,
        )
        from endernet.common.resources import ResourceKey, unbox_engine_value
        from endernet.server.adapters.channels.multiblock_ui import MultiblockUiService
        from endernet.server.adapters.multiblock import accepts_multiblock_container_put
        from endernet.server.crafting import patterns as pattern_codec
        from endernet.server.crafting.terminals import encode_template_item

        server, _bm, _er, _nm, _sg, _ca = self._build_full_network()
        # 在同网络上搭建一台工业加工矩阵（5 类核心全装）
        im_core = (60, 64, 0)
        bp = BLUEPRINTS_BY_ID["industrial_matrix"]
        blocks = bp.canonical_blocks(im_core, variant_id="im_5x5", facing="south")
        reader = server.multiblocks.detector.reader
        for pos, bid in blocks.items():
            reader.blocks[(0, pos[0], pos[1], pos[2])] = bid
            if bid == "endernet:multiblock_network_port":
                server.registry.register(NodeKey(0, pos[0], pos[1], pos[2]), bid)
            server.multiblocks.on_block_placed(0, pos, bid, facing="south")
        server.multiblocks.detector.flush_dirty()
        im = server.multiblocks.machine_at(NodeKey(0, 60, 64, 0))
        self.assertIsInstance(im, IndustrialMatrixMachine)
        self.assertTrue(im.formed)
        self.assertEqual(im.PAGE_SIZE, 24)
        # 接入主干光缆（z=-6, y=64）
        occupied = set(reader.blocks.keys())
        trunk_z, trunk_y = -6, 64
        def _reg_cable(x, y, z):
            if (0, x, y, z) in occupied:
                return
            k = NodeKey(0, x, y, z)
            if server.registry.get(k) is None:
                server.registry.register(k, "endernet:ender_dense_cable")
        px, py, pz = sorted(im.functional_poses["endernet:multiblock_network_port"])[0]
        for x in range(54, max(65, px + 3)):
            _reg_cable(x, trunk_y, trunk_z)
        tap = None
        for dx, dy, dz in ((0, 0, -1), (-1, 0, 0), (1, 0, 0), (0, 0, 1)):
            cand = (px + dx, py + dy, pz + dz)
            if (0, cand[0], cand[1], cand[2]) not in occupied:
                tap = cand
                break
        tx, ty, tz = tap
        _reg_cable(tx, ty, tz)
        for y in range(min(ty, trunk_y), max(ty, trunk_y) + 1):
            _reg_cable(tx, y, tz)
        for z in range(min(tz, trunk_z), max(tz, trunk_z) + 1):
            _reg_cable(tx, trunk_y, z)
        server.topology.mark_all_dirty()
        for _ in range(5):
            server.tick()
        self.assertEqual(im.state, MachineState.ONLINE)

        # 构造「相同输入不同产物」的经典碰撞配方对：
        # 1) 压印：iron_ingot + ender_dust -> magnetic_disc ×2
        defn_disc = pattern_codec.PatternDefinition(
            pattern_codec.MODE_FACTORY,
            (
                pattern_codec.PatternStack(ResourceKey.item("minecraft:iron_ingot"), 1),
                pattern_codec.PatternStack(ResourceKey.item("endernet:ender_dust"), 1),
            ),
            (pattern_codec.PatternStack(ResourceKey.item("endernet:magnetic_disc"), 2),),
        )
        # 2) 压印 4x 批处理：4× iron_ingot + 4× ender_dust -> 8× magnetic_disc
        defn_disc_4x = pattern_codec.PatternDefinition(
            pattern_codec.MODE_FACTORY,
            (
                pattern_codec.PatternStack(ResourceKey.item("minecraft:iron_ingot"), 4),
                pattern_codec.PatternStack(ResourceKey.item("endernet:ender_dust"), 4),
            ),
            (pattern_codec.PatternStack(ResourceKey.item("endernet:magnetic_disc"), 8),),
        )
        # 3) 灌注：iron_ingot + ender_dust -> ender_steel_ingot ×1
        defn_steel = pattern_codec.PatternDefinition(
            pattern_codec.MODE_FACTORY,
            (
                pattern_codec.PatternStack(ResourceKey.item("minecraft:iron_ingot"), 1),
                pattern_codec.PatternStack(ResourceKey.item("endernet:ender_dust"), 1),
            ),
            (pattern_codec.PatternStack(ResourceKey.item("endernet:ender_steel_ingot"), 1),),
        )
        # 4) 封装：ssd_mk1
        defn_ssd = pattern_codec.PatternDefinition(
            pattern_codec.MODE_FACTORY,
            (
                pattern_codec.PatternStack(ResourceKey.item("endernet:ssd_housing"), 1),
                pattern_codec.PatternStack(ResourceKey.item("endernet:resonance_flash_array"), 1),
                pattern_codec.PatternStack(ResourceKey.item("endernet:engineering_chip"), 1),
            ),
            (pattern_codec.PatternStack(ResourceKey.item("endernet:ssd_mk1"), 1),),
        )
        # 5) 充能：charged_resonance_crystal
        defn_charge = pattern_codec.PatternDefinition(
            pattern_codec.MODE_FACTORY,
            (pattern_codec.PatternStack(ResourceKey.item("endernet:resonance_crystal"), 1),),
            (pattern_codec.PatternStack(ResourceKey.item("endernet:charged_resonance_crystal"), 1),),
        )
        _, tpl_disc = encode_template_item(defn_disc)
        _, tpl_disc_4x = encode_template_item(defn_disc_4x)
        _, tpl_steel = encode_template_item(defn_steel)
        _, tpl_ssd = encode_template_item(defn_ssd)
        _, tpl_charge = encode_template_item(defn_charge)
        dirt = {"newItemName": "minecraft:dirt", "newAuxValue": 0, "count": 1}

        native_box = _FakePortSlots(size=24)
        snaps = []
        ui = MultiblockUiService(
            server,
            publish=lambda _p, s: snaps.append(s),
            slot_factory=lambda _k: native_box,
        )
        self.assertTrue(ui.open_container_core_for_player("p1", im.core_key, "endernet:industrial_matrix_core"))
        self.assertEqual(snaps[-1]["container_screen"], "endernet_mb_industrial_matrix.main")
        self.assertEqual(im.active_tab, INSCRIBER_ID)

        # 在「压印」页签：放行压印样板与 4x 批处理压印样板，严格拒收灌注样板（同输入不同产物！）与泥土
        self.assertTrue(accepts_multiblock_container_put(server.multiblocks, im.core_key, 0, tpl_disc))
        self.assertTrue(accepts_multiblock_container_put(server.multiblocks, im.core_key, 1, tpl_disc_4x))
        self.assertFalse(accepts_multiblock_container_put(server.multiblocks, im.core_key, 0, tpl_steel))
        self.assertFalse(accepts_multiblock_container_put(server.multiblocks, im.core_key, 0, dirt))

        native_box.write(0, tpl_disc)
        self.assertTrue(ui.on_container_changed(im.core_key))
        self.assertEqual(len(im.patterns), 1)
        cands_disc = server.patterns.candidates(ResourceKey.item("endernet:magnetic_disc"))
        self.assertEqual(len(cands_disc), 1)
        self.assertEqual(cands_disc[0]["provider"].device_id, "endernet:industrial_matrix_core")

        # 切换到「灌注」页签：原 24 格被清空，放行灌注样板、拒收压印样板
        ui.handle_action("p1", {"core_pos": [0, 60, 64, 0], "action": "ind_select_tab", "tab": INFUSER_ID})
        self.assertEqual(im.active_tab, INFUSER_ID)
        self.assertIsNone(native_box.read(0))
        self.assertTrue(accepts_multiblock_container_put(server.multiblocks, im.core_key, 0, tpl_steel))
        self.assertFalse(accepts_multiblock_container_put(server.multiblocks, im.core_key, 0, tpl_disc))

        native_box.write(2, tpl_steel)
        self.assertTrue(ui.on_container_changed(im.core_key))
        self.assertEqual(len(im.patterns), 2)
        self.assertEqual(len(server.patterns.candidates(ResourceKey.item("endernet:magnetic_disc"))), 1)
        self.assertEqual(len(server.patterns.candidates(ResourceKey.item("endernet:ender_steel_ingot"))), 1)

        # 未安装核心的页签拒绝放入（模拟移除充能核心计数）
        saved_charger_cores = im.cores_by_machine.pop(CHARGER_ID, 0)
        ui.handle_action("p1", {"core_pos": [0, 60, 64, 0], "action": "ind_select_tab", "tab": CHARGER_ID})
        self.assertFalse(accepts_multiblock_container_put(server.multiblocks, im.core_key, 0, tpl_charge))
        im.cores_by_machine[CHARGER_ID] = saved_charger_cores
        self.assertTrue(accepts_multiblock_container_put(server.multiblocks, im.core_key, 0, tpl_charge))

        # 切回「压印」页签：原槽 0 无损还原磁片样板，overflow_items_for_drop() 包含灌注页签的末影钢样板
        ui.handle_action("p1", {"core_pos": [0, 60, 64, 0], "action": "ind_select_tab", "tab": INSCRIBER_ID})
        restored = native_box.read(0)
        self.assertIsNotNone(restored)
        self.assertEqual(
            pattern_codec.read_pattern(unbox_engine_value(restored.get("userData"))).digest(),
            defn_disc.digest(),
        )
        drops = im.overflow_items_for_drop()
        self.assertEqual(len(drops), 1)
        self.assertEqual(
            pattern_codec.read_pattern(unbox_engine_value(drops[0].get("userData"))).digest(),
            defn_steel.digest(),
        )

        # 持久化往返验证
        saved = im.save_state()
        im2 = IndustrialMatrixMachine(im.core_key, bp)
        im2.load_state(saved)
        self.assertEqual(im2.active_tab, INSCRIBER_ID)
        self.assertEqual(im2.tab_pattern_count(INSCRIBER_ID), 1)
        self.assertEqual(im2.tab_pattern_count(INFUSER_ID), 1)
        self.assertEqual(len(im2.patterns), 2)

        # 验证 5 个 tab 常量完备
        self.assertEqual(
            im.MACHINE_TAB_IDS,
            (INSCRIBER_ID, CHARGER_ID, INFUSER_ID, HOT_PRESS_ID, MEDIUM_FABRICATOR_ID),
        )
        # 切到封装页签验证 SSD 样板
        ui.handle_action("p1", {"core_pos": [0, 60, 64, 0], "action": "ind_select_tab", "tab": MEDIUM_FABRICATOR_ID})
        self.assertTrue(accepts_multiblock_container_put(server.multiblocks, im.core_key, 0, tpl_ssd))

    def test_all_multiblock_ui_files_have_native_stat_bar_and_popup(self):
        import json
        root_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        ui_dir = os.path.join(root_dir, "endernet_rp", "ui", "endernet", "multiblock")
        common_text = open(os.path.join(ui_dir, "common.json"), "r", encoding="utf-8").read()
        for fname in sorted(os.listdir(ui_dir)):
            if not fname.endswith(".json") or fname == "common.json":
                continue
            path = os.path.join(ui_dir, fname)
            text = open(path, "r", encoding="utf-8").read()
            json.loads(text)
            if "endernet_mb_common.dashboard_content" in text:
                self.assertIn("stat_bar@endernet_ui_common.device_stat_bar", common_text)
                self.assertIn("device_status_popup@endernet_mb_common.status_popup", common_text)
            else:
                self.assertIn("stat_bar@endernet_ui_common.device_stat_bar", text, fname)
                self.assertTrue(
                    "device_status_popup@endernet_mb_common.status_popup" in text
                    or "device_status_popup@endernet_windows.device_status_window_basic" in text,
                    fname,
                )

    def test_only_entropy_reactor_multiblock_keeps_energy_bar(self):
        """多方块中仅自带电容蓄电的终界熵能反应堆保留能量条，其余多方块移除能量条并同步调整布局。"""
        import json

        root_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        ui_dir = os.path.join(root_dir, "endernet_rp", "ui", "endernet", "multiblock")
        for fname in sorted(os.listdir(ui_dir)):
            if not fname.endswith(".json"):
                continue
            with open(os.path.join(ui_dir, fname), "r", encoding="utf-8") as fh:
                text = fh.read()
            json.loads(text)
            if fname == "entropy_reactor.json":
                self.assertIn("power_bar@endernet_production_common.energy_meter", text)
            else:
                self.assertNotIn("power_bar", text, fname)


if __name__ == "__main__":
    unittest.main()
