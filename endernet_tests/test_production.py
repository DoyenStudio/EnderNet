# coding=utf-8
"""Production rules: conserved material, resumed progress and native EN supply."""

import copy
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import testsupport  # noqa: F401
from endernet.common.identity import DeviceRef, NodeKey
from endernet.common.materials import MACHINE_RECIPES
from endernet.server.adapters import production as adapter
from endernet.server.production.machine import (
    ProductionMachine, INFUSER, CHARGER, INSCRIBER, DISK_ASSEMBLER, COMPRESSOR, GENERATOR,
    SLOT_COUNTS, STATE_FIELD, FUEL_TICKS, WRITE_FAILURE_LIMIT, plain_item, item_count, same_item,
)

CHARGE_TICKS = next(r.duration_ticks for r in MACHINE_RECIPES if r.id == "endernet:charge_crystal")


class Saved(dict):
    def __getitem__(self, key):
        return copy.deepcopy(self.get(key))


class Slots(object):
    def __init__(self, size):
        self.items = [None] * size
        self.fail_slot = None

    def read(self, slot):
        return copy.deepcopy(self.items[slot])

    def write(self, slot, data):
        if slot == self.fail_slot:
            return False
        self.items[slot] = copy.deepcopy(data) if item_count(data) else None
        return True


class Tx(object):
    def __init__(self):
        self.writes = {}
        self.guards = []
        self.committed = False

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def guard(self, function):
        self.guards.append(function)

    def commit(self):
        if not all(f() for f in self.guards):
            raise ValueError("invalidated")
        for store, amount in self.writes.items():
            store.amount = amount
        for store in self.writes:
            if store.persist:
                store.persist()
        self.committed = True


class Energy(object):
    def __init__(self, capacity, amount=0, persist=None, owner=None):
        self.capacity = capacity
        self.amount = amount
        self.persist = persist
        self.manager = None
        self.storage_ids = frozenset([self])

    def get_amount(self, tx=None):
        return tx.writes.get(self, self.amount) if tx else self.amount

    def get_capacity(self):
        return self.capacity

    def insert(self, count, tx):
        current = self.get_amount(tx)
        moved = min(count, self.capacity - current)
        tx.writes[self] = current + moved
        return moved

    def extract(self, count, tx):
        current = self.get_amount(tx)
        moved = min(count, current)
        tx.writes[self] = current - moved
        return moved


class FakeApi(object):
    TransactionError = ValueError

    def create_energy_storage(self, capacity, amount=0, **kwargs):
        return Energy(capacity, amount, **kwargs)

    def energy_view(self, store, **kwargs):
        return store

    def open_transaction(self):
        return Tx()

    def move_energy(self, source, target, maximum, tx):
        count = min(maximum, source.get_amount(tx), target.get_capacity() - target.get_amount(tx))
        moved = source.extract(count, tx)
        self_count = target.insert(moved, tx)
        if self_count != moved:
            raise ValueError("test transfer mismatch")
        return moved


def make_machine(device_id, items=None, amount=0, power=True, entity=None):
    """`power` 是所在网络有没有电；`amount` 只对发电机有意义（它自己的 EN 缓存）。
    机器报给网络的开工 / 停工记在 `machine.states`。"""
    slots = Slots(SLOT_COUNTS[device_id])
    if items:
        for index, item in enumerate(items):
            slots.items[index] = item
    saved = entity if entity is not None else Saved({STATE_FIELD: {"energy": amount}})
    states = []
    machine = ProductionMachine(device_id, saved, slots, MACHINE_RECIPES,
                                power=lambda: power, on_state=states.append)
    machine.states = states
    return machine, slots, saved


class ProductionServiceTests(unittest.TestCase):
    """适配器这一层：挖掘不拦、坏存档只报一次、坏机器只出不进。"""

    KEY = NodeKey(0, 0, 64, 0)

    def setUp(self):
        self.world = SimpleNamespace(block_name_at=lambda key: CHARGER)
        self.service = adapter.ProductionService(self.world)
        self.records = {}
        self.service.record_of = self.records.get

    def event(self, **fields):
        event = SimpleNamespace(cancelled=False, x=0, y=64, z=0, **fields)
        event.cancel = lambda: setattr(event, "cancelled", True)
        return event

    def test_failed_recovery_never_cancels_destroy(self):
        machine, slots, _ = make_machine(CHARGER, [plain_item("endernet:resonance_crystal", 1)])
        slots.fail_slot = 1
        for _ in range(CHARGE_TICKS):
            machine.tick()
        self.service.load = lambda dimension, pos, expected=None: machine
        # 尝试拆除只转一行过来，没有可取消的事件：挖掘从不被拦
        self.service.on_try_destroy(0, 0, 64, 0, CHARGER)
        self.assertIsNotNone(machine.journal, "写不完也放行挖掘")

    def test_broken_save_logs_once_and_does_not_rebuild_every_tick(self):
        built = []

        def refuse(*args, **kwargs):
            built.append(args)
            raise RuntimeError("坏存档")

        self.service.entity_of = lambda key: Saved()
        with patch.object(adapter, "ProductionMachine", refuse), \
                patch.object(self.service.world, "block_name_at", lambda key: CHARGER):
            self.assertIsNone(self.service.load(0, (0, 64, 0)))
            self.assertIsNone(self.service.load(0, (0, 64, 0)))
        self.assertEqual(len(built), 1)
        self.assertIn("坏存档", self.service.broken[self.KEY])
        self.service.unload(self.KEY)
        self.assertNotIn(self.KEY, self.service.broken)

    def test_broken_machine_takes_nothing_but_lets_items_out(self):
        self.service.broken[self.KEY] = "RuntimeError: 坏存档"
        self.records[self.KEY] = SimpleNamespace(device_id=CHARGER)
        self.service.load = lambda dimension, pos, expected=None: None
        put = self.event(playerId="p1", collectionIndex=0)
        self.service.on_container(put, 0, True, False)
        take = self.event(playerId="p1", collectionIndex=1)
        self.service.on_container(take, 0, False, False)
        automatic = self.event(dimension=0, collectionIndex=1)
        self.service.on_container(automatic, 0, False, True)
        self.assertEqual((put.cancelled, take.cancelled, automatic.cancelled), (True, False, True))

    def test_requests_need_the_current_identity_and_reach(self):
        machine, _, _ = make_machine(INSCRIBER, [plain_item("minecraft:quartz", 1)])
        sent = []
        self.service.publish = lambda player, payload: sent.append(payload)
        self.service.load = lambda dimension, pos, expected=None: machine
        self.service.machines[self.KEY] = machine
        ref = DeviceRef(self.KEY, 3)
        self.records[self.KEY] = SimpleNamespace(device_id=INSCRIBER, ref=ref)
        near = [True]
        self.service._near = lambda player, key: near[0]
        self.service.receive("p1", {"action": "watch", "device_ref": DeviceRef(self.KEY, 2).to_dict()})
        self.assertEqual(sent, [], "旧代次的身份不认")
        near[0] = False
        self.service.receive("p1", {"action": "watch", "device_ref": ref.to_dict()})
        self.assertEqual(sent, [], "够不着不认")
        near[0] = True
        self.service.receive("p1", {"action": "watch", "device_ref": ref.to_dict()})
        self.assertEqual((sent[-1]["pos"], self.service.watchers), ([0, 64, 0], {"p1": self.KEY}))
        machine.tick()
        self.service.receive("p1", {"action": "mode", "mode": "press", "device_ref": ref.to_dict()})
        self.assertEqual(sent[-1]["status"], "mode_locked")
        self.assertEqual(machine.mode, "grind")
        self.service.receive("p1", {"action": "close"})
        self.assertEqual(self.service.watchers, {})

    def test_steady_processing_writes_block_entity_at_most_every_n_ticks(self):
        machine, _, saved = make_machine(
            INFUSER, [plain_item("minecraft:iron_ingot", 1), plain_item("endernet:ender_dust", 1)])
        writes = []
        original = saved.__setitem__
        saved.__class__ = type("Counting", (Saved,), {
            "__setitem__": lambda self, key, value: (writes.append(value["progress"]), original(key, value))})
        self.service.load = lambda dimension, pos, expected=None: machine
        for _ in range(40):
            self.service.on_block_entity_tick(0, 0, 64, 0, INFUSER)
        # 第一刻状态码从 idle 变成 working 写一次，之后每 FLUSH_EVERY_TICKS 刻一次
        self.assertEqual(len(writes), 1 + 40 // adapter.FLUSH_EVERY_TICKS)
        self.assertEqual(writes[-1], 40)

    def test_journal_and_mode_writes_are_immediate(self):
        machine, slots, saved = make_machine(INSCRIBER)
        self.assertTrue(machine.set_mode("press"))
        self.assertEqual(saved[STATE_FIELD]["mode"], "press")
        charger, slots, saved = make_machine(CHARGER, [plain_item("endernet:resonance_crystal", 1)])
        slots.fail_slot = 1
        for _ in range(CHARGE_TICKS):
            charger.tick()
        self.assertIsNotNone(saved[STATE_FIELD]["journal"], "流水账一落就写盘")

    def test_cached_tick_does_not_query_block_name(self):
        reads = []
        self.world.block_name_at = lambda key: reads.append(key) or CHARGER
        self.service.entity_of = lambda key: Saved({STATE_FIELD: {}})
        self.service.slots_of = lambda key: Slots(2)
        for _ in range(adapter.CHECK_EVERY_TICKS):
            self.service.on_block_entity_tick(0, 0, 64, 0, CHARGER)
        self.assertEqual(len(reads), 1, "只有第一刻（抽查）读方块名")

    def test_replaced_block_invalidates_cache(self):
        self.service.entity_of = lambda key: Saved({STATE_FIELD: {}})
        self.service.slots_of = lambda key: Slots(4)
        self.service.on_block_entity_tick(0, 0, 64, 0, CHARGER)
        self.assertEqual(self.service.machines[self.KEY].device_id, CHARGER)
        self.service.on_block_entity_tick(0, 0, 64, 0, INSCRIBER)
        self.assertEqual(self.service.machines[self.KEY].device_id, INSCRIBER)

    def test_tick_errors_reach_diagnostics_not_the_snapshot(self):
        machine, _, _ = make_machine(CHARGER, [plain_item("endernet:resonance_crystal", 1)])

        def explode():
            raise TypeError("unsupported operand")

        machine.tick = explode
        self.service.load = lambda dimension, pos, expected=None: machine
        self.service.on_block_entity_tick(0, 0, 64, 0, CHARGER)
        self.assertEqual(machine.status, "error")
        self.assertIn("unsupported operand", self.service.errors[self.KEY])
        self.assertNotIn("unsupported", json.dumps(machine.snapshot()))


class TestProduction(unittest.TestCase):
    def test_native_default_fields_do_not_poison_completed_journal(self):
        class NativeDefaults(Slots):
            def read(self, slot):
                item = super(NativeDefaults, self).read(slot)
                if not item_count(item):
                    return item
                item.update({"canPlaceOn": [], "canDestroy": [], "enchantData": [],
                             "isDiggerItem": False, "durability": 0, "itemId": -1,
                             "customTips": "", "extraId": "", "userData": {},
                             "showInHand": True, "modEnchantData": []})
                return item
        slots = NativeDefaults(2)
        slots.items[0] = plain_item("endernet:resonance_crystal", 1)
        saved = Saved({STATE_FIELD: {"energy": 32000}})
        machine = ProductionMachine(CHARGER, saved, slots, MACHINE_RECIPES, power=lambda: True)
        for _ in range(CHARGE_TICKS):
            machine.tick()
        self.assertEqual(machine.status, "complete")
        self.assertEqual(machine.progress, 0)
        self.assertIsNone(machine.journal)
        altered = plain_item("endernet:charged_resonance_crystal", 1)
        altered["userData"] = {"custom": "must-survive"}
        self.assertFalse(same_item(altered, slots.read(1)))

    def test_every_recipe_consumes_once_after_its_duration(self):
        for recipe in MACHINE_RECIPES:
            with self.subTest(recipe=recipe.id):
                items = [plain_item(name, count * 2) for name, count in recipe.inputs]
                machine, slots, _ = make_machine(recipe.machine, items)
                machine.mode = recipe.mode
                for _ in range(recipe.duration_ticks - 1):
                    machine.tick()
                self.assertFalse(item_count(slots.items[-1]))
                self.assertEqual(machine.progress, recipe.duration_ticks - 1)
                machine.tick()
                self.assertEqual(slots.items[-1]["newItemName"], recipe.output)
                self.assertEqual(slots.items[-1]["count"], recipe.count)
                for index, (_, count) in enumerate(recipe.inputs):
                    self.assertEqual(slots.items[index]["count"], count)

    def test_infuser_burns_ender_dust_without_network_power(self):
        """灌注器不问网络：断网照样做，耗的是格 1 的末影粉。"""
        items = [plain_item("minecraft:iron_ingot", 1), plain_item("endernet:ender_dust", 3)]
        machine, slots, _ = make_machine(INFUSER, items, power=False)
        for _ in range(80):
            machine.tick()
        self.assertEqual(slots.items[-1]["newItemName"], "endernet:ender_steel_ingot")
        self.assertEqual(slots.items[1]["count"], 2)
        self.assertIsNone(slots.items[0])

    def test_infuser_runs_infuse_without_mode_switching(self):
        """灌注器无模式切换：固定按注入运行，并兼容旧存档里的 catalyze 模式字段。"""
        items = [plain_item("minecraft:amethyst_shard", 2), plain_item("endernet:ender_dust", 1)]
        machine, slots, _ = make_machine(INFUSER, items)
        self.assertEqual(machine.mode, "infuse")
        self.assertFalse(machine.set_mode("catalyze"))
        self.assertFalse(machine.set_mode("grind"), "压印机的模式不归灌注器")
        for _ in range(80):
            machine.tick()
        self.assertEqual(slots.items[-1]["newItemName"], "endernet:resonance_crystal")
        legacy = Saved({STATE_FIELD: {"mode": "catalyze"}})
        migrated, _, _ = make_machine(INFUSER, entity=legacy)
        self.assertEqual(migrated.mode, "infuse")

    def test_infuser_fuel_slot_only_takes_ender_dust(self):
        machine, _slots, _ = make_machine(INFUSER)
        self.assertTrue(machine.accepts(1, plain_item("endernet:ender_dust", 1)))
        self.assertFalse(machine.accepts(1, plain_item("minecraft:redstone", 1)))
        self.assertTrue(machine.accepts(2, plain_item("minecraft:redstone", 1)))

    def test_no_network_power_reports_work_but_keeps_progress_and_inputs(self):
        machine, slots, _ = make_machine(CHARGER, [plain_item("endernet:resonance_crystal", 1)], power=False)
        for _ in range(5):
            machine.tick()
        self.assertEqual(machine.progress, 0)
        self.assertEqual(slots.items[0]["count"], 1)
        self.assertEqual(machine.status, "no_power")
        self.assertEqual(machine.states, [True], "先报开工，网络才会把这台的需求算进去")

    def test_work_state_follows_inputs(self):
        machine, slots, _ = make_machine(CHARGER, [plain_item("endernet:resonance_crystal", 1)])
        machine.tick()
        slots.items[0] = None
        machine.tick()
        self.assertEqual(machine.states, [True, False])
        self.assertEqual(machine.status, "waiting_input")

    def test_full_output_does_not_report_work(self):
        machine, slots, _ = make_machine(CHARGER, [plain_item("endernet:resonance_crystal", 1),
                                                  plain_item("endernet:charged_resonance_crystal", 64)])
        machine.tick()
        self.assertEqual(machine.progress, 0)
        self.assertEqual(machine.states, [])
        slots.items[1] = plain_item("minecraft:stone", 1)
        machine.tick()
        self.assertEqual(machine.status, "output_full")

    def test_save_reload_resumes_without_double_consumption(self):
        machine, slots, saved = make_machine(CHARGER, [plain_item("endernet:resonance_crystal", 1)])
        half = CHARGE_TICKS // 2
        for _ in range(half):
            machine.tick()
        machine.flush()  # 适配器按 FLUSH_EVERY_TICKS 合并写，重载前那一次
        restored = ProductionMachine(CHARGER, saved, slots, MACHINE_RECIPES, power=lambda: True)
        for _ in range(CHARGE_TICKS - half):
            restored.tick()
        self.assertIsNone(slots.items[0])
        self.assertEqual(slots.items[1]["count"], 1)

    def test_interrupted_slot_commit_recovers_before_accepting_inputs(self):
        machine, slots, saved = make_machine(CHARGER, [plain_item("endernet:resonance_crystal", 1)])
        slots.fail_slot = 1
        for _ in range(CHARGE_TICKS):
            machine.tick()
        self.assertIsNone(slots.items[0])
        self.assertIsNotNone(machine.journal)
        self.assertFalse(machine.accepts(0, plain_item("endernet:resonance_crystal", 1)))
        restored = ProductionMachine(CHARGER, saved, slots, MACHINE_RECIPES, power=lambda: True)
        slots.fail_slot = None
        restored.tick()
        self.assertEqual(slots.items[1]["count"], 1)
        self.assertIsNone(restored.journal)

    def test_foreign_mutation_abandons_the_batch_without_overwriting(self):
        machine, slots, _ = make_machine(CHARGER, [plain_item("endernet:resonance_crystal", 1)])
        slots.fail_slot = 1
        for _ in range(CHARGE_TICKS):
            machine.tick()
        slots.items[0] = plain_item("minecraft:diamond", 4)
        slots.fail_slot = None
        machine.tick()
        self.assertIsNone(machine.journal)
        self.assertIn("容器", machine.detail)
        self.assertEqual(slots.items[0]["count"], 4)
        self.assertIsNone(slots.items[1])

    def test_manual_removal_abandons_and_the_machine_keeps_working(self):
        """取出事件取消不了：作废这一批，机器继续工作，物品总数不超过开工前。"""
        machine, slots, saved = make_machine(CHARGER, [plain_item("endernet:resonance_crystal", 2)])
        slots.fail_slot = 1
        for _ in range(CHARGE_TICKS):
            machine.tick()
        self.assertIsNotNone(machine.journal)
        machine.abandon_journal("手动取出打断了未完成的提交")
        slots.fail_slot = None
        restored = ProductionMachine(CHARGER, saved, slots, MACHINE_RECIPES, power=lambda: True)
        self.assertIsNone(restored.journal)
        for _ in range(CHARGE_TICKS):
            restored.tick()
        self.assertTrue(restored.accepts(0, plain_item("endernet:resonance_crystal", 1)))
        self.assertLessEqual(sum(item_count(item) for item in slots.items), 2)
        self.assertEqual(item_count(slots.items[1]), 1)

    def test_repeated_write_failure_abandons_after_limit(self):
        machine, slots, _ = make_machine(CHARGER, [plain_item("endernet:resonance_crystal", 1)])
        slots.fail_slot = 1
        for _ in range(CHARGE_TICKS + WRITE_FAILURE_LIMIT - 2):
            machine.tick()
        self.assertIsNotNone(machine.journal)
        self.assertEqual(machine.status, "write_failed")
        machine.tick()
        self.assertIsNone(machine.journal)
        self.assertEqual(machine.status, "recovery_abandoned")
        self.assertIsNone(slots.items[1], "作废只会少给，不会多给")

    def test_legacy_blocked_journal_is_unstuck_on_load(self):
        source = plain_item("endernet:resonance_crystal", 1)
        output = plain_item("endernet:charged_resonance_crystal", 1)
        journal = {"before": [source, None], "after": [None, output],
                   "post": {"progress": 0, "recipe": ""}, "blocked": True}
        saved = Saved({STATE_FIELD: {"version": 2, "energy": 0, "journal": json.dumps(journal)}})
        machine, slots, _ = make_machine(CHARGER, [None, None], entity=saved)
        self.assertIsNone(machine.journal)
        self.assertIsNone(saved[STATE_FIELD]["journal"])
        self.assertTrue(machine.accepts(0, source))

    def test_corrupt_journal_is_abandoned_once(self):
        for journal in ("{not json", json.dumps([1, 2]), json.dumps({"before": [None], "after": [None],
                                                                     "post": {}})):
            saved = Saved({STATE_FIELD: {"version": 2, "energy": 0, "journal": journal}})
            machine, _, _ = make_machine(CHARGER, entity=saved)
            self.assertIsNone(machine.journal)
            self.assertEqual(machine.status, "recovery_abandoned")
            self.assertIsNone(saved[STATE_FIELD]["journal"])

    def test_out_of_range_progress_is_clamped_not_raised(self):
        recipe = [r for r in MACHINE_RECIPES if r.machine == CHARGER][0]
        saved = Saved({STATE_FIELD: {"progress": 999, "recipe": recipe.id, "burn": -4,
                                     "energy": 10 ** 9, "mode": "nonsense"}})
        machine, _, _ = make_machine(CHARGER, entity=saved)
        self.assertEqual(machine.progress, recipe.duration_ticks)
        self.assertEqual(machine.burn, 0)
        generator, _, _ = make_machine(GENERATOR, entity=Saved({STATE_FIELD: {"energy": 10 ** 9}}))
        self.assertEqual(generator.stored, 32000)
        inscriber, _, _ = make_machine(INSCRIBER, entity=Saved({STATE_FIELD: {"mode": "nonsense"}}))
        self.assertEqual(inscriber.mode, "grind")
        garbage, _, _ = make_machine(CHARGER, entity=Saved({STATE_FIELD: "garbage"}))
        self.assertEqual(garbage.progress, 0)

    def test_unknown_saved_recipe_resets_progress(self):
        saved = Saved({STATE_FIELD: {"progress": 40, "recipe": "removed_recipe", "energy": 0}})
        machine, _, _ = make_machine(CHARGER, entity=saved)
        self.assertEqual((machine.progress, machine.recipe_id), (0, ""))

    def test_snapshot_duration_follows_recipe(self):
        machine, _, _ = make_machine(CHARGER, [plain_item("endernet:resonance_crystal", 1)])
        machine.tick()
        recipe = machine.recipe_of(machine.recipe_id)
        self.assertEqual(machine.snapshot()["duration"], recipe.duration_ticks)

    def test_snapshot_never_carries_exception_text(self):
        machine, _, _ = make_machine(CHARGER)
        machine.detail = "IOError: production state did not persist"
        machine.status = "error"
        self.assertNotIn("production state", json.dumps(machine.snapshot(), ensure_ascii=False))

    def test_failed_journal_save_must_persist_before_retry_writes_slots(self):
        class RefusingSave(Saved):
            refusing = False

            def __setitem__(self, key, value):
                if not self.refusing:
                    super(RefusingSave, self).__setitem__(key, value)

        saved = RefusingSave({STATE_FIELD: {"energy": 32000}})
        machine, slots, _ = make_machine(
            CHARGER, [plain_item("endernet:resonance_crystal", 1)], entity=saved)
        before = machine._items()
        after = [None, plain_item("endernet:charged_resonance_crystal", 1)]
        saved.refusing = True
        with self.assertRaises(IOError):
            machine._commit_slots(before, after, {"progress": 0, "recipe": ""})
        with self.assertRaises(IOError):
            machine.recover()
        self.assertEqual(slots.items, before)
        saved.refusing = False
        self.assertTrue(machine.recover())
        self.assertEqual(slots.items, after)

    def test_journal_persists_when_native_store_rejects_mixed_slot_lists(self):
        class NativeSave(Saved):
            def __setitem__(self, key, value):
                # Observed engine failure: a journal with dict/None slot lists
                # rejects the entire field update and keeps the previous state.
                if isinstance(value.get("journal"), dict):
                    return
                super(NativeSave, self).__setitem__(key, value)

        saved = NativeSave({STATE_FIELD: {"energy": 32000}})
        source = plain_item("endernet:resonance_crystal", 1)
        source["userData"] = {"custom_name": "保留元数据", "number": 7}
        machine, slots, _ = make_machine(CHARGER, [source], entity=saved)
        slots.fail_slot = 1
        for _ in range(CHARGE_TICKS):
            machine.tick()
        record = saved[STATE_FIELD]
        self.assertEqual(record["version"], 3)
        self.assertIsInstance(record["journal"], str)
        decoded = json.loads(record["journal"])
        self.assertEqual(decoded["before"][0]["userData"], source["userData"])
        self.assertIsNone(decoded["after"][0])
        restored = ProductionMachine(CHARGER, saved, slots, MACHINE_RECIPES, power=lambda: True)
        slots.fail_slot = None
        restored.tick()
        self.assertEqual(slots.items[1]["count"], 1)
        self.assertIsNone(saved[STATE_FIELD]["journal"])

    def test_version_one_dictionary_journal_migrates_without_replaying_output(self):
        source = plain_item("endernet:resonance_crystal", 1)
        output = plain_item("endernet:charged_resonance_crystal", 1)
        saved = Saved({STATE_FIELD: {"version": 1, "energy": 0, "progress": 80,
                      "journal": {"before": [source, None], "after": [None, output],
                                  "post": {"progress": 0, "recipe": ""}}}})
        machine, slots, _ = make_machine(CHARGER, [None, output], entity=saved)
        self.assertIsInstance(saved[STATE_FIELD]["journal"], str)
        machine.tick()
        self.assertIsNone(machine.journal)
        self.assertEqual(slots.items[1]["count"], 1)

    def test_successful_tick_replaces_a_prior_error_status(self):
        machine, _, _ = make_machine(CHARGER, [plain_item("endernet:resonance_crystal", 1)])
        machine.status = "error"
        machine.tick()
        self.assertEqual(machine.status, "working")

    def test_filters_modes_and_manual_input_cancellation(self):
        machine, slots, _ = make_machine(INSCRIBER, [plain_item("minecraft:quartz", 1)])
        self.assertFalse(machine.accepts(3, plain_item("minecraft:quartz", 1)))
        self.assertFalse(machine.removable(0, automatic=True))
        self.assertTrue(machine.removable(3, automatic=True))
        machine.tick()
        self.assertFalse(machine.set_mode("press"))
        slots.items[0] = None
        machine.tick()
        self.assertTrue(machine.set_mode("press"))
        self.assertTrue(machine.accepts(1, plain_item("minecraft:amethyst_shard", 1)))
        self.assertFalse(machine.accepts(0, plain_item("minecraft:amethyst_shard", 1)))

    def test_one_coal_generates_exactly_102400_en(self):
        machine, slots, _ = make_machine(GENERATOR, [plain_item("minecraft:coal", 1)], amount=0)
        taken = 0
        for _ in range(1600):
            machine.tick()
            taken += machine.take(64)
        self.assertEqual(taken, 102400)
        self.assertEqual(machine.burn, 0)
        self.assertIsNone(slots.items[0])
        machine.tick()
        self.assertEqual(machine.status, "waiting_fuel")

    def test_full_generator_pauses_fuel_and_does_not_burn_another_coal(self):
        machine, slots, _ = make_machine(GENERATOR, [plain_item("minecraft:coal", 2)], amount=32000)
        machine.tick()
        self.assertEqual(machine.burn, 0)
        self.assertEqual(slots.items[0]["count"], 2)
        self.assertEqual(machine.status, "buffer_full")

    def test_network_settlements_share_64_en_budget(self):
        machine, _, _ = make_machine(GENERATOR, amount=1000)
        machine.tick()
        self.assertEqual(machine.take(30), 30)
        self.assertEqual(machine.take(1000), 34)
        self.assertEqual(machine.take(1), 0)
        self.assertEqual(machine.stored, 936)

    def test_refund_restores_budget_and_energy(self):
        machine, _, saved = make_machine(GENERATOR, amount=1000)
        machine.tick()
        self.assertEqual(machine.take(64), 64)
        machine.refund(64)
        self.assertEqual((machine.stored, machine.available()), (1000, 64))
        self.assertEqual(saved[STATE_FIELD]["energy"], 1000)

    def test_generator_reload_retains_partially_burned_coal(self):
        machine, slots, saved = make_machine(GENERATOR, [plain_item("minecraft:coal", 2)], amount=0)
        for _ in range(7):
            machine.tick()
        machine.flush()
        restored = ProductionMachine(GENERATOR, saved, slots, MACHINE_RECIPES, power=lambda: True)
        self.assertEqual(restored.burn, 1593)
        restored.tick()
        self.assertEqual(restored.burn, 1592)
        self.assertEqual(slots.items[0]["count"], 1)
        self.assertEqual(restored.stored, 512)

    def test_snapshot_burn_ratio_survives_pause_and_reload(self):
        machine, slots, saved = make_machine(GENERATOR, amount=0)
        empty = machine.snapshot()
        self.assertEqual(empty["burn"], 0)
        self.assertEqual(empty["burn_duration"], FUEL_TICKS)
        slots.items[0] = plain_item("minecraft:coal", 1)
        machine.tick()
        burning = machine.snapshot()
        self.assertEqual(burning["burn"], FUEL_TICKS - 1)
        self.assertEqual(float(burning["burn"]) / burning["burn_duration"], 1599.0 / 1600)
        machine.stored = 32000
        machine.tick()
        paused = machine.snapshot()
        self.assertEqual(paused["status"], "buffer_full")
        self.assertEqual(paused["burn"], burning["burn"])
        self.assertEqual(paused["burn_duration"], burning["burn_duration"])
        machine.flush()
        restored = ProductionMachine(GENERATOR, saved, slots, MACHINE_RECIPES, power=lambda: True)
        self.assertEqual(restored.snapshot()["burn"], paused["burn"])
        self.assertEqual(restored.snapshot()["burn_duration"], paused["burn_duration"])

    def test_snapshot_keeps_existing_fields_and_is_json_serializable(self):
        expected = set(("device_id", "energy", "capacity", "progress", "duration",
                        "mode", "status", "burn"))
        for device_id in (CHARGER, INSCRIBER, DISK_ASSEMBLER, COMPRESSOR, GENERATOR):
            machine, _, _ = make_machine(device_id)
            data = machine.snapshot()
            self.assertEqual(set(data), expected | set(("burn_duration",)))
            self.assertEqual(json.loads(json.dumps(data)), data)

    def test_compressor_sinters_ender_alloy_and_compresses_mass_blocks(self):
        machine, slots, _ = make_machine(
            COMPRESSOR,
            [
                plain_item("endernet:ender_steel_ingot", 3),
                plain_item("minecraft:crying_obsidian", 1),
                plain_item("minecraft:popped_chorus_fruit", 1),
            ],
        )
        self.assertEqual(machine.mode, "sinter")
        for _ in range(100):
            machine.tick()
        self.assertEqual(slots.items[3], plain_item("endernet:ender_alloy_ingot", 4))
        self.assertTrue(machine.set_mode("compress"))
        slots.items[0] = plain_item("minecraft:cobblestone", 64)
        slots.items[3] = None
        for _ in range(80):
            machine.tick()
        self.assertEqual(slots.items[3], plain_item("endernet:dense_mass_cube", 1))

    def test_disk_assembler_crafts_ssd_and_never_stacks_unstackable_mediums(self):
        machine, slots, _ = make_machine(
            DISK_ASSEMBLER,
            [
                plain_item("endernet:ssd_housing", 2),
                plain_item("endernet:resonance_flash_array", 2),
                plain_item("endernet:engineering_chip", 2),
            ],
        )
        for _ in range(120):
            machine.tick()
        self.assertEqual(slots.items[3], plain_item("endernet:ssd_mk1", 1))
        self.assertEqual(slots.items[0]["count"], 1)
        # 成品槽已有 1 张堆叠上限为 1 的介质，即使原料充足也必须停在 output_full，绝不叠成 2 张
        machine.tick()
        self.assertEqual(machine.status, "output_full")
        self.assertEqual(machine.progress, 0)
        self.assertEqual(slots.items[3]["count"], 1)


if __name__ == "__main__":
    unittest.main()
