# coding=utf-8
"""安全漏洞（S-01/S-02/S-03/多方块鉴权）、分页容器防丢物/防双掉与代码缺陷（Q-01/Q-03/Q-04/Q-05）专项回归测试。"""

import copy
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "endernet_bp", "endernet_scripts")
TESTS = os.path.dirname(os.path.abspath(__file__))
for p in (SCRIPTS, TESTS):
    if p not in sys.path:
        sys.path.insert(0, p)

import testsupport  # noqa: F401
from endernet.common.identity import DeviceRef, NodeKey
from endernet.common.materials import CHARGER_ID, INSCRIBER_ID
from endernet.common.protocol import (
    CommandKind,
    CommandSource,
    DeviceCommand,
    MSG_COMMAND_RESULT,
    Reason,
    TerminalCommand,
    VIEW_DEVICE,
    VIEW_ITEM,
    VIEW_ORDER,
)
from endernet.common.resources import ResourceKey, is_empty_item
from endernet.server.adapters.channels.item_catalog import ItemCatalogService
from endernet.server.adapters.channels.multiblock_ui import MultiblockUiService
from endernet.server.adapters.channels.slot_display import SlotDisplayRequests
from endernet.server.adapters.multiblock import (
    drop_industrial_matrix_overflow_items,
    drop_nano_matrix_overflow_items,
    hydrate_nano_matrix_container,
    switch_industrial_matrix_page,
    switch_industrial_matrix_tab,
    switch_nano_matrix_page,
    sync_nano_matrix_container,
)
from endernet.server.adapters.production import ProductionService
from endernet.server.bootstrap import ServerBootstrap
from endernet.server.crafting import patterns as pcodec
from endernet.server.crafting.orders.assembly import AssemblyChamberExecution
from endernet.server.crafting.terminals import encode_template_item
from endernet.server.network import EnergyPolicy, ServiceId
from test_multiblock import FakeBlockWorld, FakeKeepalive, MemoryStateStore


class _ReentrantNativeSlots(object):
    """模拟网易真机引擎：每次 `write()` 都会同步触发 `ContainerItemChangedServerEvent` 回调。"""

    def __init__(self, slot_count=24, on_change=None, fail_on_write_slot=None):
        self._size = int(slot_count)
        self._items = {}
        self.on_change = on_change
        self.fail_on_write_slot = fail_on_write_slot
        self.readable = True
        self.raise_on_read_slot = None

    def size(self):
        return self._size if self.readable else -1

    def read(self, idx):
        if not self.readable:
            return None
        if self.raise_on_read_slot == idx:
            raise RuntimeError("transient read error")
        item = self._items.get(int(idx))
        return copy.deepcopy(item) if item is not None else None

    def write(self, idx, item):
        idx = int(idx)
        if self.fail_on_write_slot == idx:
            return False
        if not item or is_empty_item(item):
            self._items.pop(idx, None)
        else:
            self._items[idx] = copy.deepcopy(item)
        # 真机核心触发点：SpawnItemToContainer 内部同步派发 ContainerItemChangedServerEvent
        if self.on_change is not None:
            self.on_change()
        return True


def _make_crafting_tpl(out_name, in_name, count=1):
    defn = pcodec.PatternDefinition(
        pcodec.MODE_CRAFTING,
        (pcodec.PatternStack(ResourceKey.item(in_name), count),),
        (pcodec.PatternStack(ResourceKey.item(out_name), 1),),
    )
    _, item = encode_template_item(defn)
    return item


def _make_factory_tpl(inputs, out_name, out_count=1):
    defn = pcodec.PatternDefinition(
        pcodec.MODE_FACTORY,
        tuple(pcodec.PatternStack(ResourceKey.item(n), c) for n, c in inputs),
        (pcodec.PatternStack(ResourceKey.item(out_name), out_count),),
    )
    _, item = encode_template_item(defn)
    return item


class TestPagedContainerZeroLossAndBreakDrops(unittest.TestCase):
    def _setup_matrix(self, bp_id, core_pos, variant):
        world = FakeBlockWorld()
        store = MemoryStateStore()
        server = ServerBootstrap(
            energy_policy=EnergyPolicy.dev_stand_in(),
            multiblock_reader=world,
            multiblock_keepalive=FakeKeepalive(),
            multiblock_state_store=store,
        )
        server.start(bind_engine=False)
        blocks = world.build_blueprint(0, bp_id, core_pos, variant_id=variant, manager=server.multiblocks)
        for pos, bid in blocks.items():
            if server.definitions.has(bid):
                server.registry.register(NodeKey.from_tuple(0, pos), bid)
        server.multiblocks.detector.flush_dirty()
        key = NodeKey.from_tuple(0, core_pos)
        return server, server.multiblocks.machine_at(key), key

    def test_reentrant_container_changed_event_never_wipes_items_on_page_switch_or_hydrate(self):
        """回归核心 Bug：SpawnItemToContainer 同步触发 ContainerItemChangedServerEvent 时翻页与回填零丢物。"""
        server, nm, core_key = self._setup_matrix("nano_matrix", (24, 64, 0), "nm_5x5_hi")
        try:
            ui = MultiblockUiService(server, publish=lambda _p, _s: None)
            box = _ReentrantNativeSlots(24, on_change=lambda: ui.on_container_changed(core_key))
            ui.slot_factory = lambda _k: box

            tpl_a = _make_crafting_tpl("minecraft:iron_block", "minecraft:iron_ingot", 9)
            tpl_b = _make_crafting_tpl("minecraft:gold_block", "minecraft:gold_ingot", 9)
            tpl_c = _make_crafting_tpl("minecraft:diamond_block", "minecraft:diamond", 9)

            # 第 0 页放 2 张样板
            box._items[0] = copy.deepcopy(tpl_a)
            box._items[5] = copy.deepcopy(tpl_b)
            # 翻到第 1 页（期间 write() 会 24 次同步重入 ui.on_container_changed）
            self.assertTrue(switch_nano_matrix_page(nm, 1, slot_factory=lambda _k: box))
            self.assertEqual(nm.current_page, 1)
            self.assertEqual(len(nm.get_page_slots(0)), 2)

            # 第 1 页放第 3 张样板
            box._items[2] = copy.deepcopy(tpl_c)
            # 翻回第 0 页，再翻回第 1 页：两页全部样板必须完好无损！
            self.assertTrue(switch_nano_matrix_page(nm, 0, slot_factory=lambda _k: box))
            self.assertEqual(nm.current_page, 0)
            self.assertIsNotNone(box.read(0))
            self.assertIsNotNone(box.read(5))
            self.assertIsNone(box.read(2))

            self.assertTrue(switch_nano_matrix_page(nm, 1, slot_factory=lambda _k: box))
            self.assertEqual(nm.current_page, 1)
            self.assertIsNotNone(box.read(2))
            self.assertEqual(len(nm.patterns), 3)

            # 模拟存档回填 hydrate（期间也会同步重入 on_container_changed）：2 张样板全部回填不互相抹掉
            self.assertTrue(switch_nano_matrix_page(nm, 0, slot_factory=lambda _k: box))
            box._items.clear()
            self.assertTrue(hydrate_nano_matrix_container(nm, slot_factory=lambda _k: box))
            self.assertIsNotNone(box.read(0))
            self.assertIsNotNone(box.read(5))
            self.assertEqual(len(nm.get_page_slots(0)), 2)
        finally:
            server.stop()

    def test_industrial_matrix_reentrant_tab_and_page_switch_preserves_all_patterns(self):
        server, im, core_key = self._setup_matrix("industrial_matrix", (60, 64, 0), "im_5x5")
        try:
            ui = MultiblockUiService(server, publish=lambda _p, _s: None)
            box = _ReentrantNativeSlots(24, on_change=lambda: ui.on_container_changed(core_key))
            ui.slot_factory = lambda _k: box

            tpl_disc = _make_factory_tpl(
                (("minecraft:iron_ingot", 1), ("endernet:ender_dust", 1)),
                "endernet:magnetic_disc", 2,
            )
            tpl_chg = _make_factory_tpl(
                (("endernet:resonance_crystal", 1),),
                "endernet:charged_resonance_crystal", 1,
            )
            box._items[0] = copy.deepcopy(tpl_disc)
            self.assertTrue(switch_industrial_matrix_tab(im, CHARGER_ID, slot_factory=lambda _k: box))
            self.assertEqual(im.active_tab, CHARGER_ID)
            self.assertIsNone(box.read(0))
            box._items[1] = copy.deepcopy(tpl_chg)
            self.assertTrue(switch_industrial_matrix_tab(im, INSCRIBER_ID, slot_factory=lambda _k: box))
            self.assertIsNotNone(box.read(0))
            self.assertEqual(len(im.patterns), 2)
        finally:
            server.stop()

    def test_unreadable_invalid_item_write_failure_and_multiplayer_guard(self):
        server, nm, core_key = self._setup_matrix("nano_matrix", (24, 64, 0), "nm_5x5_hi")
        try:
            box = _ReentrantNativeSlots(24)
            tpl_a = _make_crafting_tpl("minecraft:iron_block", "minecraft:iron_ingot", 9)
            box._items[0] = copy.deepcopy(tpl_a)
            self.assertTrue(sync_nano_matrix_container(nm, slot_factory=lambda _k: box))

            # 1) 容器不可读或单槽读异常时绝不清空页表
            box.readable = False
            self.assertFalse(sync_nano_matrix_container(nm, slot_factory=lambda _k: box))
            self.assertEqual(len(nm.get_page_slots(0)), 1)
            box.readable = True
            box.raise_on_read_slot = 3
            self.assertFalse(sync_nano_matrix_container(nm, slot_factory=lambda _k: box))
            self.assertEqual(len(nm.get_page_slots(0)), 1)
            box.raise_on_read_slot = None

            # 2) 槽内含非法物品（非合成样板）时拒绝翻页且不删除该物品
            box._items[4] = {"newItemName": "minecraft:stone", "newAuxValue": 0, "count": 1}
            errs = []
            self.assertFalse(switch_nano_matrix_page(nm, 1, slot_factory=lambda _k: box, error_out=errs))
            self.assertEqual(nm.current_page, 0)
            self.assertEqual(box.read(4)["newItemName"], "minecraft:stone")
            self.assertTrue(errs)
            box._items.pop(4)

            # 3) 目标页写入失败时完整回滚原页，不切 current_page
            box.fail_on_write_slot = 7
            errs = []
            self.assertFalse(switch_nano_matrix_page(nm, 1, slot_factory=lambda _k: box, error_out=errs))
            self.assertEqual(nm.current_page, 0)
            self.assertIsNotNone(box.read(0))
            box.fail_on_write_slot = None

            # 4) 多人同时打开时禁止翻页
            notices = []
            ui = MultiblockUiService(
                server,
                publish=lambda pid, snap: notices.append((pid, snap.get("notice"))),
                slot_factory=lambda _k: box,
            )
            ui.watchers["p1"] = core_key
            ui.watchers["p2"] = core_key
            ui.handle_action("p1", {"core_pos": [0, 24, 64, 0], "action": "nano_next_page"})
            self.assertEqual(nm.current_page, 0)
            self.assertTrue(any(u"其他玩家" in (n or u"") for pid, n in notices if pid == "p1"))

            # 5) 破坏溢出掉落使用旧式 itemName/auxValue 且清空页表防止二次重复掉落
            ui.watchers.pop("p2", None)
            self.assertTrue(switch_nano_matrix_page(nm, 1, slot_factory=lambda _k: box))
            dropped = []
            cnt1 = drop_nano_matrix_overflow_items(
                nm, drop_fn=lambda payload, dim, pos: (dropped.append((payload, dim, pos)) or True)
            )
            from endernet.server.adapters.engine_text import engine_text
            self.assertEqual(cnt1, 1)
            self.assertIn(engine_text("itemName"), dropped[0][0])
            self.assertIn(engine_text("auxValue"), dropped[0][0])
            cnt2 = drop_nano_matrix_overflow_items(
                nm, drop_fn=lambda payload, dim, pos: (dropped.append((payload, dim, pos)) or True)
            )
            self.assertEqual(cnt2, 0)
            self.assertEqual(len(dropped), 1)
        finally:
            server.stop()

    def test_shrink_preserves_populated_pages_without_clamping_current_page(self):
        server, nm, _ = self._setup_matrix("nano_matrix", (24, 64, 0), "nm_5x5_hi")
        try:
            box = _ReentrantNativeSlots(24)
            tpl_a = _make_crafting_tpl("minecraft:iron_block", "minecraft:iron_ingot", 9)
            self.assertTrue(switch_nano_matrix_page(nm, 2, slot_factory=lambda _k: box))
            box._items[0] = copy.deepcopy(tpl_a)
            sync_nano_matrix_container(nm, slot_factory=lambda _k: box)
            # 模拟移除全部全息样板库（结构页数缩回 1），current_page 不得静默改回 0，第 2 页仍可访问
            nm.functional_poses["endernet:holographic_pattern_vault"] = ()
            nm._recompute_structure_metrics()
            self.assertEqual(nm.current_page, 2)
            self.assertGreaterEqual(nm.page_count(), 3)
        finally:
            server.stop()


class TestSecurityAndCodeQualityFixes(unittest.TestCase):
    def test_s01_terminal_blocks_internal_storage_primitives_and_cross_view_actions(self):
        from test_sync_publish import Fixture, STONE

        fx = Fixture()
        fx.setUp()
        try:
            session, _ = fx.open_view()
            fx.settle(session)
            for forbidden in ("insert", "extract", "reserve", "release", "mount", "unmount", "snapshot", "port_clear"):
                fx.submissions[:] = []
                fx.send(session, TerminalCommand("bad-%s" % forbidden, forbidden, key=STONE.to_dict(), count=64))
                self.assertEqual(len(fx.submissions), 0, "S-01: %s should never reach submit()" % forbidden)
                results = fx.of_kind(MSG_COMMAND_RESULT, session.player_id)
                self.assertTrue(results and results[-1].message.result["status"] == "rejected")

            # VIEW_ORDER / VIEW_DEVICE 跨视图命令被拦截，仅放行所属视图动作
            ord_session, _ = fx.open_order_view()
            fx.settle(ord_session)
            fx.submissions[:] = []
            fx.send(ord_session, TerminalCommand("bad-ord-take", "inv_take", count=1))
            self.assertEqual(len(fx.submissions), 0)
            ord_session.view_kind = VIEW_DEVICE
            fx.send(ord_session, TerminalCommand("bad-dev-take", "inv_take", count=1))
            self.assertEqual(len(fx.submissions), 0)
            fx.send(ord_session, TerminalCommand("ok-dev-cfg", "port_configure", config={}))
            self.assertEqual(len(fx.submissions), 1)
        finally:
            fx.tearDown()

    def test_s01_storage_service_defense_in_depth_rejects_session_internal_calls(self):
        server = ServerBootstrap(energy_policy=EnergyPolicy.dev_stand_in())
        server.start(bind_engine=False)
        try:
            server.registry.register(NodeKey(0, 0, 64, 0), "endernet:network_baseband_32")
            server.registry.register(NodeKey(0, 1, 64, 0), "endernet:dos_network_controller")
            server.registry.register(NodeKey(0, 2, 64, 0), "endernet:factory_terminal")
            server.topology.mark_all_dirty()
            server.tick()
            rt = server.runtimes.runtime_of(NodeKey(0, 1, 64, 0))
            storage = rt.services.get(ServiceId.STORAGE)
            ref = server.registry.get(NodeKey(0, 2, 64, 0)).ref
            cmd = DeviceCommand(
                "forge-1",
                CommandKind.STORAGE,
                CommandSource("attacker", ref, 0, distance_ok=True, session_id="sess-1", client_origin=True),
                payload={"action": "insert", "key": ResourceKey.item("minecraft:diamond").to_dict(), "count": 64},
            )
            res = storage.handle(object(), cmd)
            self.assertEqual(res.status, "rejected")
            self.assertEqual(res.reasons[0].code, Reason.UNSUPPORTED)
        finally:
            server.stop()

    def test_q01_inv_merge_partial_rollback_preserves_all_items(self):
        """Q-01 回归：整槽取出后部分放入目标槽触发回滚时，使用刷新后的槽版本锚，0 物品丢失。"""
        from test_io import TestInventoryCommands, STONE

        tc = TestInventoryCommands("test_merge_needs_two_distinct_slots")
        tc.setUp()
        try:
            ep = tc.inventories.endpoint_of("p1")
            # 槽 0 放 64 石头，槽 1 放 50 石头（合并只能放入 14，余下 50 必须带最新版本号退回槽 0）
            ep.adapter.insert("seed0", STONE, 64)
            ep.adapter.insert("seed1", STONE, 50)
            v0 = ep.slot_view(0)["version"]
            v1 = ep.slot_view(1)["version"]
            res = tc.submit(
                "merge-rollback-1",
                tc.ref,
                "inv_merge",
                slot=0,
                slot_version=v0,
                into_slot=1,
                into_slot_version=v1,
                key=STONE.to_dict(),
                count=64,
            )
            self.assertNotEqual(res.status, "blocked", "Q-01 rollback failed: %s" % (res.reasons,))
            self.assertEqual(ep.slot_view(0)["count"], 50)
            self.assertEqual(ep.slot_view(1)["count"], 64)
        finally:
            tc.tearDown()

    def test_s02_slot_display_and_catalog_rate_limit_and_distance(self):
        class _FakeBus(object):
            def ListenEvent(self, *_a, **_k):
                return lambda fn: fn

            def _dyn_unlisten(self, *_a, **_k):
                pass

        class _FakeTracker(object):
            def answer(self, nk):
                return {"dimension": nk.dimension, "pos": list(nk.as_tuple()), "slots": []}

        sent = []

        class _FakeEvtBase(object):
            def __init__(self, payload=None, **kw):
                self.payload = payload if payload is not None else kw

            def send(self, pid):
                sent.append((pid, self.payload))

        events = testsupport.FakeEventsModule()
        now = [10.0]
        req_srv = SlotDisplayRequests(
            _FakeBus(), events, lambda: _FakeTracker(),
            player_dim=lambda _p: 0,
            player_pos=lambda p: (0.0, 64.0, 0.0) if p == "near" else (500.0, 64.0, 0.0),
            max_distance=64.0, min_interval=0.5, clock=lambda: now[0],
        )

        class _Ev(object):
            def __init__(self, pid, payload):
                self.player_id = pid
                self.payload = payload

        req_srv.receive(_Ev("far", {"dimension": 0, "pos": [0, 64, 0]}))
        self.assertEqual(req_srv.stats["rejected"], 1)
        req_srv.receive(_Ev("near", {"dimension": 0, "pos": [0, 64, 0]}))
        self.assertEqual(req_srv.stats["answered"], 1)
        req_srv.receive(_Ev("near", {"dimension": 0, "pos": [0, 64, 0]}))
        self.assertEqual(req_srv.stats["throttled"], 1)

        # ItemCatalogService 冷却与事件类单例缓存
        from test_select_item_window import EVENTS as cat_events

        cat1 = ItemCatalogService(_FakeBus(), cat_events, loader=lambda: {"item_ids": [], "fluid_ids": [], "bucket_fluid_ids": []},
                                  cooldown_seconds=10.0, clock=lambda: now[0])
        cat2 = ItemCatalogService(_FakeBus(), cat_events, loader=lambda: {"item_ids": [], "fluid_ids": [], "bucket_fluid_ids": []},
                                  cooldown_seconds=10.0, clock=lambda: now[0])
        self.assertIs(cat1.request, cat2.request)
        cat1.receive(_Ev("near", {}))
        cat1.receive(_Ev("near", {}))
        self.assertEqual(cat1.stats["answered"], 1)
        self.assertEqual(cat1.stats["throttled"], 1)

    def test_multiblock_ui_security_reach_bounds_and_leave_cleanup(self):
        world = FakeBlockWorld()
        server = ServerBootstrap(
            energy_policy=EnergyPolicy.dev_stand_in(),
            multiblock_reader=world,
            multiblock_keepalive=FakeKeepalive(),
            multiblock_state_store=MemoryStateStore(),
        )
        server.start(bind_engine=False)
        try:
            blocks = world.build_blueprint(0, "chunk_anchor", (48, 64, 0), variant_id="ca_7", manager=server.multiblocks)
            for pos, bid in blocks.items():
                if server.definitions.has(bid):
                    server.registry.register(NodeKey.from_tuple(0, pos), bid)
            server.multiblocks.detector.flush_dirty()
            ca = server.multiblocks.machine_at(NodeKey(0, 48, 64, 0))

            ui = MultiblockUiService(
                server,
                publish=lambda _p, _s: None,
                reach=lambda center, pos: abs(center[0] - pos[0]) <= 8.0,
                player_dim=lambda _p: 0,
                player_pos=lambda p: (48.5, 64.5, 0.5) if p == "near" else (500.0, 64.5, 0.5),
            )
            server.multiblock_ui = ui

            # 远距玩家被拒绝
            self.assertFalse(ui.handle_action("far", {"core_pos": [0, 48, 64, 0], "action": "watch"}))
            # 非法坐标/布尔值不抛异常且不会修改锚定表
            before_chunks = set(ca.anchored_chunks)
            self.assertFalse(ui.handle_action("near", {"core_pos": ["bad", 48, 64, 0], "action": "watch"}))
            ui.handle_action("near", {"core_pos": [0, 48, 64, 0], "action": "anchor_toggle_chunk", "dim": True, "cx": 0, "cz": 0})
            self.assertEqual(set(ca.anchored_chunks), before_chunks)
            # 5×5 网格外远程坐标被拒绝（防任意区块加载 DoS）
            ui.handle_action("near", {"core_pos": [0, 48, 64, 0], "action": "anchor_toggle_chunk", "dim": 0, "cx": 999, "cz": 999})
            self.assertNotIn((0, 999, 999), ca.anchored_chunks)

            # 玩家离线清理 production / multiblock_ui / cable_intents
            ui.watchers["near"] = NodeKey(0, 48, 64, 0)
            server.production.watchers["near"] = NodeKey(0, 0, 64, 0)
            server.cable_intents._handled_tick["near"] = 1
            server._on_player_leave("near")
            self.assertNotIn("near", ui.watchers)
            self.assertNotIn("near", server.production.watchers)
            self.assertNotIn("near", server.cable_intents._handled_tick)
        finally:
            server.stop()

    def test_s03_verify_crafting_pattern_rejects_forged_output(self):
        class _FakeRecipeSource(object):
            def recipes_for_input(self, key):
                return []

        server = ServerBootstrap(energy_policy=EnergyPolicy.dev_stand_in())
        server.template_recipes = _FakeRecipeSource()
        server.start(bind_engine=False)
        try:
            forged = pcodec.PatternDefinition(
                pcodec.MODE_CRAFTING,
                (pcodec.PatternStack(ResourceKey.item("minecraft:dirt"), 1),),
                (pcodec.PatternStack(ResourceKey.item("minecraft:diamond_block"), 64),),
            )
            blocker = server._verify_crafting_pattern(forged)
            self.assertIsNotNone(blocker)
            self.assertEqual(blocker.code, Reason.PATTERN_INVALID)

            asm = AssemblyChamberExecution(verify_recipe=server._verify_crafting_pattern)
            state, blk = asm._prepare(object(), forged, "h")
            self.assertIsNone(state)
            self.assertIsNotNone(blk)
            self.assertEqual(blk.code, Reason.PATTERN_INVALID)
        finally:
            server.stop()


if __name__ == "__main__":
    unittest.main()
