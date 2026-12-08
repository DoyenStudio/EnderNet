# coding=utf-8
"""多方块全息投影切档、错块高亮、离远自动隐藏与区块锚定塔外扩边距测试。"""

import json
import os
import unittest

import testsupport  # noqa: F401

from endernet.client.channels.multiblock_hologram import MultiblockHologramClient
from endernet.common.channels.cable_intent import (
    ACTION_HOLOGRAM,
    WRENCH_ID,
    action_for,
)
from endernet.common.channels.multiblock_hologram import (
    HOLOGRAM_MAX_DISTANCE,
    HologramCycleTracker,
    build_palette_dict,
    diff_hologram_blocks,
    ordered_variants,
)
from endernet.common.multiblock_palette import (
    AIR_BLOCK_ID,
    BLUEPRINTS_BY_ID,
    CORE_BLOCK_IDS,
)
from endernet.server.adapters.multiblock import ANCHOR_AREA_MARGIN


class _FakeBus(object):
    def __init__(self):
        self.handlers = {}

    def ListenEvent(self, evt_cls, priority=0):
        def _reg(fn):
            self.handlers.setdefault(evt_cls, []).append((priority, fn))
            return fn
        return _reg

    def RemoveEventListener(self, evt_cls, fn, priority=0):
        if evt_cls in self.handlers:
            self.handlers[evt_cls] = [
                (p, f) for p, f in self.handlers[evt_cls] if not (p == priority and f is fn)
            ]


class _FakeEvents(object):
    class CustomS2CEvent(object):
        name = ""

    class CustomC2SEvent(object):
        name = ""

        def send(self):
            pass


class _FakeHologramPort(object):
    def __init__(self, blocks=None, player_pos=(0.5, 64.5, 2.5), player_dim=0):
        self.blocks = dict(blocks or {})
        self.player_pos = player_pos
        self.player_dim = player_dim
        self.ghost_created = []
        self.ghost_destroyed = []
        self.error_boxes = {}
        self.next_mid = 1
        self.tips = []
        self.pulses = []

    def player_pos_and_dim(self):
        return self.player_pos, self.player_dim

    def get_block_name(self, pos):
        return self.blocks.get(tuple(pos), AIR_BLOCK_ID)

    def show_tip(self, text):
        self.tips.append(text)

    def create_mini_block(self, pos, block_id, scale, opacity):
        handle = ("ent_%d" % (len(self.ghost_created) + 1), tuple(pos), block_id, scale, opacity)
        self.ghost_created.append(handle)
        return handle

    def destroy_mini_block(self, handle):
        self.ghost_destroyed.append(handle)

    def create_error_box(self, dim, pos):
        mid = self.next_mid
        self.next_mid += 1
        self.error_boxes[mid] = (dim, tuple(pos))
        return mid

    def pulse_error_box(self, mid, alpha):
        self.pulses.append((mid, alpha))

    def remove_error_box(self, mid):
        self.error_boxes.pop(mid, None)


class TestMultiblockHologram(unittest.TestCase):
    def test_wrench_action_for_all_7_cores(self):
        self.assertEqual(len(CORE_BLOCK_IDS), 7)
        for core_id in CORE_BLOCK_IDS:
            self.assertEqual(action_for(WRENCH_ID, False, core_id), ACTION_HOLOGRAM)

    def test_ordered_variants_ascending_and_cycle_state_machine(self):
        sg = BLUEPRINTS_BY_ID["singularity"]
        self.assertEqual(
            [v.variant_id for v in ordered_variants(sg)],
            ["sg_t1", "sg_t2", "sg_t3", "sg_t4"],
        )
        bm = BLUEPRINTS_BY_ID["backbone"]
        self.assertEqual(
            [v.variant_id for v in ordered_variants(bm)],
            ["relay_tower", "master_spire"],
        )
        ca = BLUEPRINTS_BY_ID["chunk_anchor"]
        self.assertEqual(
            [v.variant_id for v in ordered_variants(ca)],
            ["ca_3", "ca_5", "ca_7"],
        )

        tracker = HologramCycleTracker()
        seq = []
        for _ in range(6):
            p = tracker.cycle("p1", 0, (10, 64, 10), sg)
            seq.append((p["active"], p["variant_id"], p["tier_index"], p["tier_count"]))
        self.assertEqual(
            seq,
            [
                (True, "sg_t1", 1, 4),
                (True, "sg_t2", 2, 4),
                (True, "sg_t3", 3, 4),
                (True, "sg_t4", 4, 4),
                (False, "", 0, 4),
                (True, "sg_t1", 1, 4),
            ],
        )

        # 切换到另一座核心时，直接从该核心最低等级开始
        p_other = tracker.cycle("p1", 0, (30, 64, 10), bm)
        self.assertTrue(p_other["active"])
        self.assertEqual(p_other["variant_id"], "relay_tower")
        self.assertEqual(p_other["tier_index"], 1)

    def test_diff_hologram_blocks_and_palette_indexing(self):
        bp = BLUEPRINTS_BY_ID["singularity"]
        core_pos = (0, 64, 0)
        canonical = bp.canonical_blocks(core_pos, variant_id="sg_t1", facing="south")
        # 放好核心 + 一个合法块，再故意放一个错块和一个空腔侵入块
        world = {core_pos: bp.core_id}
        pal = bp.variant_by_id("sg_t1").rotated("south")
        sample_slots = sorted(pal.slots.keys())
        good_rel = sample_slots[0]
        bad_rel = sample_slots[1]
        good_world = (core_pos[0] + good_rel[0], core_pos[1] + good_rel[1], core_pos[2] + good_rel[2])
        bad_world = (core_pos[0] + bad_rel[0], core_pos[1] + bad_rel[1], core_pos[2] + bad_rel[2])
        world[good_world] = pal.slots[good_rel][0]
        world[bad_world] = "minecraft:cobblestone"
        air_rel = sorted(pal.air_poses)[0]
        air_world = (core_pos[0] + air_rel[0], core_pos[1] + air_rel[1], core_pos[2] + air_rel[2])
        world[air_world] = "minecraft:stone"

        missing, wrong = diff_hologram_blocks(
            "singularity", "sg_t1", core_pos, "south",
            lambda p: world.get(p, AIR_BLOCK_ID),
        )
        self.assertNotIn(core_pos, missing)
        self.assertNotIn(good_world, missing)
        self.assertNotIn(bad_world, missing)
        self.assertEqual(len(missing), len(canonical) - 3)
        self.assertEqual(wrong, sorted([bad_world, air_world]))

        low, size, pal_dict = build_palette_dict(missing)
        self.assertIsNotNone(pal_dict)
        sx, sy, sz = size
        self.assertEqual(pal_dict["volume"], (sz, sx, sy))
        total_indices = sum(len(v) for v in pal_dict["common"].values())
        self.assertEqual(total_indices, len(missing))

    def test_client_hologram_live_diff_error_highlight_and_auto_hide(self):
        bp = BLUEPRINTS_BY_ID["chunk_anchor"]
        core_pos = (0, 64, 0)
        canonical = bp.canonical_blocks(core_pos, variant_id="ca_3", facing="south")
        world = {core_pos: bp.core_id}
        other_positions = [p for p in sorted(canonical.keys()) if p != core_pos]
        wrong_pos = other_positions[0]
        world[wrong_pos] = "minecraft:dirt"

        bus = _FakeBus()
        dismissed = []
        port = _FakeHologramPort(blocks=world, player_pos=(0.5, 65.0, 2.0), player_dim=0)
        client = MultiblockHologramClient(
            bus, _FakeEvents, "tick", dim_change_event="dim", port=port,
            send_dismiss=lambda: dismissed.append(1),
        )
        client.start()
        self.assertTrue(client.diagnostics()["started"])
        client.apply_update({
            "active": True,
            "dim": 0,
            "core_pos": list(core_pos),
            "blueprint_id": "chunk_anchor",
            "variant_id": "ca_3",
            "facing": "south",
            "tier_index": 1,
            "tier_count": 3,
        })
        self.assertEqual(len(port.ghost_created), len(canonical) - 2)
        self.assertEqual(client.diagnostics()["ghost_count"], len(canonical) - 2)
        self.assertEqual(len(port.error_boxes), 1)
        self.assertEqual(list(port.error_boxes.values())[0], (0, wrong_pos))

        # 拆掉错块并全部按规范放好 -> 虚影与红框自动清除并弹出完成提示
        for p, bid in canonical.items():
            port.blocks[p] = bid
        for _ in range(6):
            client.on_tick()
        self.assertFalse(client.diagnostics()["active"])
        self.assertEqual(client.diagnostics()["ghost_count"], 0)
        self.assertEqual(len(port.error_boxes), 0)
        self.assertEqual(len(dismissed), 1)
        self.assertTrue(any(u"已搭建完成" in t for t in port.tips))

        # 全局单预览校验：触发核心 A 后再触发核心 B，核心 A 的全部微缩虚影与红框被立即销毁，全局只剩核心 B
        core_b = (5, 64, 0)
        port.blocks = {
            core_pos: bp.core_id,
            wrong_pos: "minecraft:dirt",
            core_b: BLUEPRINTS_BY_ID["backbone"].core_id,
        }
        client.apply_update({
            "active": True,
            "dim": 0,
            "core_pos": list(core_pos),
            "blueprint_id": "chunk_anchor",
            "variant_id": "ca_3",
            "facing": "south",
            "tier_index": 1,
            "tier_count": 3,
        })
        first_batch = list(port.ghost_created[len(canonical) - 2:])
        self.assertEqual(len(port.error_boxes), 1)
        client.apply_update({
            "active": True,
            "dim": 0,
            "core_pos": list(core_b),
            "blueprint_id": "backbone",
            "variant_id": "relay_tower",
            "facing": "south",
            "tier_index": 1,
            "tier_count": 2,
        })
        for h in first_batch:
            self.assertIn(h, port.ghost_destroyed)
        self.assertEqual(client.diagnostics()["blueprint_id"], "backbone")
        self.assertEqual(client.diagnostics()["core_pos"], list(core_b))
        self.assertEqual(client.diagnostics()["ghost_count"], 42)
        self.assertEqual(len(port.error_boxes), 0)

        # 远离超过 HOLOGRAM_MAX_DISTANCE -> 自动隐藏并通知服务端归零
        port.player_pos = (HOLOGRAM_MAX_DISTANCE + 10.0, 65.0, 0.0)
        for _ in range(6):
            client.on_tick()
        self.assertFalse(client.diagnostics()["active"])
        self.assertEqual(len(port.error_boxes), 0)
        self.assertEqual(len(dismissed), 2)
        client.stop()

    def test_hologram_assets_and_keepalive_margin_exist(self):
        self.assertGreaterEqual(ANCHOR_AREA_MARGIN, 48)
        bp_ent = os.path.join(testsupport.REPO_ROOT, "endernet_bp", "entities", "endernet_hologram_anchor.json")
        rp_ent = os.path.join(testsupport.REPO_ROOT, "endernet_rp", "entity", "hologram_anchor.entity.json")
        rp_geo = os.path.join(testsupport.REPO_ROOT, "endernet_rp", "models", "entity", "hologram_anchor.geo.json")
        rp_rc = os.path.join(
            testsupport.REPO_ROOT, "endernet_rp", "render_controllers", "endernet_hologram_anchor.render_controllers.json"
        )
        rp_models = os.path.join(testsupport.REPO_ROOT, "endernet_rp", "models", "netease_models.json")
        for p in (bp_ent, rp_ent, rp_geo, rp_rc, rp_models):
            self.assertTrue(os.path.isfile(p), p)
            with open(p, "r", encoding="utf-8") as fh:
                json.load(fh)


if __name__ == "__main__":
    unittest.main()
