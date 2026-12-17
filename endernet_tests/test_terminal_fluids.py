# coding=utf-8
"""End-to-end bucket commands with actual storage, inventory and cursor adapters."""
from unittest import TestCase, mock

from test_crafting_handlers import Fixture, PLANKS
from test_terminal_cursor import CursorPrimitives
from endernet.common.channels.fluid_catalog import BucketCatalog
from endernet.common.resources import ResourceKey, item_dict_from_key
from endernet.server.adapters.containers.engine import EngineInventoryProvider, build_stack_limit
from endernet.client.ui.shared.resource_display import count_label

EMPTY = ResourceKey.item("minecraft:bucket")
FULL = ResourceKey.item("minecraft:water_bucket")
WATER = ResourceKey.fluid("minecraft:water")


class TestBuckets(Fixture):
    medium_model = "endernet:softdisk_high"

    def setUp(self):
        super().setUp()
        self.engine = CursorPrimitives()
        self.provider = EngineInventoryProvider(self.engine, build_stack_limit(self.engine))
        self.service.inventories = self.provider
        self.hand = self.provider.cursor_of("p1")
        self.bag = self.provider.endpoint_of("p1")
        self.incoming = []
        self.service.transfer().sink = lambda req, count, tick: self.incoming.append((req.resource_key, count))

    def seed(self, resource, count):
        self.stand.seed(resource, count, tick=self.stand.next_tick + 20)
        self.service.advance_clock(self.stand.next_tick + 100)

    def action(self, mode="fill", target="cursor", fluid=WATER, slot=0):
        opt = {"gesture": mode, "revision": self.hand.snapshot()["revision"]}
        cmd = {"action": "bucket_transfer", "target": target, "config": opt}
        if mode == "fill":
            cmd["key"] = fluid.to_dict()
        if target == "bag":
            view = self.bag.slot_view(slot)
            cmd.update(slot=slot, slot_version=view["version"])
            opt["fingerprint"] = view["canonical"]
        return cmd

    def stored(self, key):
        return self.service.query(key)["stored"]

    def ok(self, cmd, rid="op"):
        result = self.send(cmd, rid)
        self.assertTrue(result.is_applied(), result.to_dict())

    def test_auto_fill_drain_and_replay(self):
        self.seed(WATER, 2000)
        self.seed(EMPTY, 2)
        cmd = self.action()
        self.ok(cmd)
        self.send(cmd, "op")
        self.assertEqual((self.stored(EMPTY), self.stored(WATER)), (1, 1000))
        self.assertEqual(self.hand.snapshot()["key"], FULL.to_dict())
        self.ok(self.action("drain"), "return")
        self.assertEqual(self.hand.snapshot()["key"], EMPTY.to_dict())
        self.assertEqual(self.stored(WATER), 2000)
        self.assertEqual(self.incoming, [(WATER, 1000)])

    def test_quick_to_bag(self):
        self.seed(WATER, 1000)
        self.seed(EMPTY, 1)
        self.ok(self.action(target="quick"))
        self.assertFalse(self.hand.snapshot()["key"])
        self.assertEqual(self.bag.adapter.count_of(FULL), 1)

    def test_touch_auto_uses_selected_empty_slot(self):
        self.seed(WATER, 1000)
        self.seed(EMPTY, 1)
        self.ok(self.action(target="bag", slot=18))
        self.assertEqual(self.bag.slot_view(18)["key"], FULL.to_dict())
        self.ok(self.action("drain", "bag", slot=18), "back")
        self.assertEqual(self.bag.slot_view(18)["key"], EMPTY.to_dict())

    def test_mod_bucket_stack_and_slot_anchor(self):
        oil = ResourceKey.fluid("example:oil")
        self.service.bucket_catalog = lambda: BucketCatalog({"example:oil_bucket": oil.name})
        self.seed(oil, 2000)
        self.engine.slots[1] = item_dict_from_key(EMPTY, 3)
        self.ok(self.action(target="bag", fluid=oil, slot=1))
        self.assertEqual(self.bag.slot_view(1)["count"], 2)
        self.assertEqual(self.bag.adapter.count_of(ResourceKey.item("example:oil_bucket")), 1)
        cmd = self.action(target="bag", fluid=oil, slot=1)
        self.engine.slots[1] = item_dict_from_key(PLANKS, 1)
        self.assertFalse(self.send(cmd, "stale").is_applied())
        self.assertEqual(self.stored(oil), 1000)

    def test_no_partial_or_implicit_conversion(self):
        self.seed(WATER, 999)
        self.hand.write_slot(0, item_dict_from_key(EMPTY, 1))
        self.assertFalse(self.send(self.action()).is_applied())
        self.assertEqual(self.stored(WATER), 999)
        self.assertEqual(self.hand.snapshot()["key"], EMPTY.to_dict())
        self.assertFalse(self.send(self.action(fluid=ResourceKey.fluid(WATER.name, {"x": 1})), "tags").is_applied())

    def test_full_bag_rejects_entire_stack_operation(self):
        self.seed(WATER, 1000)
        for i in range(36):
            self.engine.slots[i] = item_dict_from_key(PLANKS, 64)
        self.hand.write_slot(0, item_dict_from_key(EMPTY, 2))
        self.assertFalse(self.send(self.action()).is_applied())
        self.assertEqual(self.stored(WATER), 1000)
        self.assertEqual(self.hand.snapshot()["count"], 2)

    def test_network_bucket_required_and_reserved_fluid_cannot_be_taken(self):
        self.seed(WATER, 1000)
        self.assertFalse(self.send(self.action()).is_applied())
        self.assertEqual(self.stored(WATER), 1000)
        self.seed(EMPTY, 1)
        self.service.reserve("another", WATER, 1)
        self.assertFalse(self.send(self.action(), "reserved").is_applied())
        self.assertEqual((self.stored(WATER), self.stored(EMPTY)), (1000, 1))

    def test_joint_read_quota_includes_one_bucket(self):
        self.seed(WATER, 1000)
        self.seed(EMPTY, 1)
        quota = self.stand.medium.read_bucket
        quota.last_tick = self.service._now()
        quota.balance_micro = WATER.micro_units(1000)
        self.assertFalse(self.send(self.action()).is_applied())
        self.assertEqual(quota.balance_micro, 1000)
        self.assertEqual((self.stored(WATER), self.stored(EMPTY)), (1000, 1))
        quota.balance_micro += EMPTY.micro_units(1)
        self.ok(self.action(), "retry")

    def test_partial_write_reverses_before_reflow(self):
        self.hand.write_slot(0, item_dict_from_key(FULL, 1))
        insert = self.service.commit_insert

        def partial(op, key, count, owner):
            return insert(op, key, count // 2, owner)

        with mock.patch.object(self.service, "commit_insert", side_effect=partial):
            self.assertFalse(self.send(self.action("drain")).is_applied())
        self.assertEqual(self.hand.snapshot()["key"], FULL.to_dict())
        self.assertEqual(self.stored(WATER), 0)
        self.assertFalse(self.incoming)

    def test_racing_players_only_get_one_bucket(self):
        self.seed(WATER, 1000)
        self.seed(EMPTY, 2)
        cmd = self.action()
        self.ok(cmd)
        other = EngineInventoryProvider(CursorPrimitives(), build_stack_limit(self.engine))
        self.service.inventories = other
        command = self.command(cmd, "other")
        command.source.player_id = "p2"
        self.assertFalse(self.service.handle(None, command).is_applied())
        self.assertEqual(self.stored(EMPTY), 1)
        self.assertEqual(self.stored(WATER), 0)
        self.assertFalse(other.cursor_of("p2").snapshot()["key"])

    def test_partial_capacity_never_drains(self):
        self.hand.write_slot(0, item_dict_from_key(FULL, 1))
        with mock.patch.object(self.service, "simulate_insert", return_value={"accepted": 999, "reason": ""}):
            self.assertFalse(self.send(self.action("drain")).is_applied())
        self.assertEqual(self.hand.snapshot()["key"], FULL.to_dict())
        self.assertEqual(self.stored(WATER), 0)
        self.assertFalse(self.incoming)

    def test_failed_secondary_write_restores_stack_and_fluid(self):
        self.seed(WATER, 1000)
        self.hand.write_slot(0, item_dict_from_key(EMPTY, 3))
        with mock.patch.object(self.bag.adapter, "write_slot", return_value=False):
            self.assertFalse(self.send(self.action()).is_applied())
        self.assertEqual(self.hand.snapshot()["count"], 3)
        self.assertEqual(self.stored(WATER), 1000)

    def test_ambiguous_write_is_not_replayed(self):
        self.seed(WATER, 1000)
        self.hand.write_slot(0, item_dict_from_key(EMPTY, 1))
        cmd = self.action()
        with mock.patch.object(self.engine, "save_cursor", return_value=None) as write:
            for _ in range(2):
                self.assertFalse(self.send(cmd).is_applied())
            self.assertEqual(write.call_count, 1)
        self.assertEqual(len(self.service.transfer().pending_reconcile()), 1)

    def test_failed_cursor_write_returns_water_and_bucket(self):
        self.seed(WATER, 1000)
        self.seed(EMPTY, 1)
        with mock.patch.object(self.engine, "save_cursor", return_value=False):
            self.assertFalse(self.send(self.action()).is_applied())
        self.assertEqual((self.stored(WATER), self.stored(EMPTY)), (1000, 1))
        self.assertEqual(self.incoming, [])


class TestFluidDisplay(TestCase):
    def test_texture_calls_are_independent_of_item_count_and_quantity_updates(self):
        from endernet.client.ui.terminal.item_list_model import ItemListModel
        from endernet.client.ui.shared import fluid_texture
        model = ItemListModel()
        fluid_texture.clear_cache()
        self.addCleanup(fluid_texture.clear_cache)
        with mock.patch.object(fluid_texture, "_get_block_textures",
                               return_value={"Up": {"paths": ["water_still"]}}) as lookup:
            for index in range(1000):
                model.upsert(ResourceKey.item("mod:i%d" % index), 100, 0)
            self.assertEqual(lookup.call_count, 0)
            model.upsert(WATER, 1, 0)
            model.query()
            rebuilds = model.rebuilds()
            for index in range(100):
                model.upsert(WATER, 2500 + index, 0)
                model.query()
            self.assertEqual(lookup.call_count, 1)
            self.assertEqual(model.rebuilds(), rebuilds)

    def test_missing_block_info_uses_static_texture_without_masking_later_overrides(self):
        from endernet.client.ui.shared import fluid_texture
        fluid_texture.clear_cache()
        self.addCleanup(fluid_texture.clear_cache)
        with mock.patch.object(fluid_texture, "_get_block_textures",
                               side_effect=[None, None, None, {"Up": {"paths": ["textures/custom/oil"]}}]):
            resolve = fluid_texture.resolve_fluid_texture
            self.assertEqual(resolve("minecraft:water")[0], "textures/blocks/water_still_grey")
            self.assertEqual(resolve("minecraft:lava")[0], "textures/blocks/lava_still")
            self.assertEqual(resolve("skybluetech:tree_oil")[0],
                             "textures/fluid/baked/skybluetech.tree_oil/static")
            self.assertEqual(resolve("skybluetech:tree_oil")[0], "textures/custom/oil")

    def test_slot_amounts_truncate_to_one_decimal_and_omit_units(self):
        for n, text in (
            (1, "<0.1"), (99, "<0.1"), (100, "0.1"), (250, "0.2"), (999, "0.9"),
            (1000, "1k"), (1500, "1.5k"), (12000, "12k"), (12100, "12.1k"),
            (12199, "12.1k"), (999999, "999.9k"), (1000000, "1M"), (1500000, "1.5M"),
            (2 ** 53 - 1, "9P"), (2 ** 63 - 1, "9.2E"),
        ):
            with self.subTest(amount=n):
                self.assertEqual(count_label(n, 0, False, True), text)
                self.assertEqual(count_label(n, 0, True, True), text + "+")

    def test_slot_amounts_distinguish_available_stock_and_patterns(self):
        self.assertEqual(count_label(12100, 100, False, True), "12k")
        self.assertEqual(count_label(12100, 100, True, True), "12.1k+")
        self.assertEqual(count_label(100, 100, False, True), "0")
        self.assertEqual(count_label(0, 0, True, True), "+")
