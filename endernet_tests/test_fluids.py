# coding=utf-8
"""Public radium protocol regression tests, without importing another addon.

The transaction fake deliberately keeps speculative writes separate from real
storage. These tests verify EnderNet's integer boundary, not radium internals.
"""

from copy import deepcopy
import math
import unittest

import testsupport  # noqa: F401

from endernet.common.definitions import TEMPLATE_FLUID_RETURN_CAPACITY_MB, TEMPLATE_PORT_ID
from endernet.common.identity import NodeKey
from endernet.common.protocol import TransferStatus
from endernet.common.resources.key import ResourceKey, canonical_tree
from endernet.server.adapters.compat.fluids import (
    RadiumFluidProvider,
    TEMPLATE_FLUID_RETURN_FIELD,
    TemplateFluidReturns,
)
from endernet.server.persistence.repository import ExtraDataRepository


WATER = ResourceKey.fluid("minecraft:water")
LAVA = ResourceKey.fluid("minecraft:lava")


class FakeTransactionError(Exception):
    pass


class FakeRecoveryError(FakeTransactionError):
    pass


class FakeTransaction(object):
    def __init__(self, api, parent=None):
        self.api = api
        self.parent = parent
        self.states = {}

    def __enter__(self):
        return self

    def __exit__(self, kind, value, traceback):
        self.api.current = self.parent

    def state(self, handler):
        if handler not in self.states:
            previous = self.parent.state(handler) if self.parent else handler.contents
            self.states[handler] = dict(previous)
        return self.states[handler]

    def commit(self):
        if self.api.fail_commit:
            raise FakeTransactionError("Machine unloaded before commit")
        if self.api.fail_recovery:
            raise FakeRecoveryError("Unconfirmed native compensation")
        if self.parent is not None:
            self.parent.states.update(self.states)
        else:
            changed_handlers = []
            for handler, state in self.states.items():
                before = dict(handler.contents)
                handler.contents = dict(state)
                if before != handler.contents:
                    changed_handlers.append((handler, before, dict(handler.contents)))
            self.api.commits += 1
            for handler, before, after in changed_handlers:
                if handler.persist is not None:
                    if handler.persist not in self.api.dirty_persists:
                        self.api.dirty_persists.append(handler.persist)
                    self.api.flush()
                if handler.changed is not None:
                    diff = [
                        (slot, before[slot], after[slot])
                        for slot in sorted(after)
                        if before.get(slot) != after[slot]
                    ]
                    if diff:
                        handler.changed(diff)
            if self.api.fail_after_commit:
                raise RuntimeError("Unexpected notification failure after application")


class FakeFluidHandler(object):
    def __init__(self, api, capacities=None, persist=None, changed=None,
                 owner=None, valid=None):
        self.api = api
        self.capacities = dict(capacities) if capacities is not None else {0: 1000.0, 3: 1000.0}
        self.contents = dict((slot, (None, 0.0)) for slot in self.capacities)
        self.inputs = set(self.capacities)
        self.outputs = set(self.capacities)
        self.accepts = lambda slot, resource: True
        self.persist = persist
        self.changed = changed
        self.owner = owner
        self.valid = valid
        self.calls = []
        self.responses = []
        self.reported_results = []
        self.stale = False

    def get_slots(self):
        self.check()
        return tuple(sorted(self.capacities))

    def check(self):
        if self.stale or (self.valid is not None and not self.valid()):
            raise FakeTransactionError("Stale query proxy")

    def get_resource(self, slot, tx=None):
        self.check()
        return (tx.state(self) if tx else self.contents)[slot][0]

    def get_amount(self, slot, tx=None):
        self.check()
        return (tx.state(self) if tx else self.contents)[slot][1]

    def get_capacity(self, slot, fluid_id=None):
        self.check()
        if fluid_id is not None and not self.is_valid(slot, fluid_id):
            return 0.0
        return self.capacities[slot]

    def is_valid(self, slot, fluid_id):
        self.check()
        return slot in self.inputs and self.accepts(slot, fluid_id)

    def insert(self, fluid_id, amount, tx, slot=None):
        return self.move(fluid_id, amount, tx, slot, True)

    def extract(self, fluid_id, amount, tx, slot=None):
        return self.move(fluid_id, amount, tx, slot, False)

    def move(self, resource, amount, tx, slot, insert):
        self.check()
        self.calls.append((insert, resource, amount, slot))
        if self.reported_results:
            return self.reported_results.pop(0)
        if self.responses:
            limit = self.responses.pop(0)
            if not isinstance(limit, (int, float)) or not math.isfinite(limit) or limit < 0:
                return limit
            amount = min(amount, limit)
        state = tx.state(self)
        moved = 0.0
        for current in sorted(self.capacities) if slot is None else [slot]:
            before_resource, before = state[current]
            infinite = math.isinf(self.capacities[current])
            if insert:
                if not self.is_valid(current, resource) or before_resource not in (None, resource):
                    continue
                if infinite and before_resource is not None:
                    continue
                actual = min(amount - moved, self.capacities[current] - before)
                if actual > 0:
                    state[current] = (resource, float("inf") if infinite else before + actual)
            else:
                if current not in self.outputs or before_resource != resource:
                    continue
                actual = min(amount - moved, before)
                if actual > 0 and not infinite:
                    state[current] = (resource if before > actual else None, before - actual)
            moved += actual
            if moved >= amount:
                break
        return moved


class FakeFluidView(object):
    def __init__(self, handler, slots=None, input_slots=None, output_slots=None,
                 valid=None, accepts=None):
        self.handler = handler
        self.slots = tuple(handler.get_slots() if slots is None else slots)
        self.input_slots = set(self.slots if input_slots is None else input_slots)
        self.output_slots = set(self.slots if output_slots is None else output_slots)
        self.valid = valid
        self.accepts = accepts

    def _check(self):
        if self.valid is not None and not self.valid():
            raise FakeTransactionError("View invalidated")
        self.handler.check()

    def get_slots(self):
        self._check()
        return self.slots

    def get_resource(self, slot, tx=None):
        self._check()
        return self.handler.get_resource(slot, tx)

    def get_amount(self, slot, tx=None):
        self._check()
        return self.handler.get_amount(slot, tx)

    def get_capacity(self, slot, fluid_id=None):
        self._check()
        if fluid_id is not None and not self.is_valid(slot, fluid_id):
            return 0.0
        return self.handler.get_capacity(slot, fluid_id)

    def is_valid(self, slot, fluid_id):
        self._check()
        if slot not in self.input_slots:
            return False
        if self.accepts is not None and not self.accepts(slot, fluid_id):
            return False
        return self.handler.is_valid(slot, fluid_id)

    def insert(self, fluid_id, amount, tx, slot=None):
        self._check()
        targets = [slot] if slot is not None else list(self.slots)
        moved = 0.0
        for current in targets:
            if not self.is_valid(current, fluid_id):
                continue
            moved += self.handler.insert(fluid_id, amount - moved, tx, slot=current)
            if moved >= amount:
                break
        return moved

    def extract(self, fluid_id, amount, tx, slot=None):
        self._check()
        targets = [slot] if slot is not None else list(self.slots)
        moved = 0.0
        for current in targets:
            if current not in self.output_slots:
                continue
            moved += self.handler.extract(fluid_id, amount - moved, tx, slot=current)
            if moved >= amount:
                break
        return moved


class FakeRadium(object):
    API_VERSION = (1, 3, 0)
    FLUID = "radium:fluid"
    TransactionError = FakeTransactionError
    RecoveryError = FakeRecoveryError

    def __init__(self):
        self.handler = FakeFluidHandler(self)
        self.current = None
        self.commits = 0
        self.fail_commit = False
        self.fail_recovery = False
        self.fail_after_commit = False
        self.queries = []
        self.faces = set(range(6))
        self.properties = {}
        self.providers = {}
        self.block_ids = {}
        self.invalidations = 0
        self.flushes = 0
        self.dirty_persists = []

    def register_provider(self, capability, block_id, provider):
        if self.current is not None:
            raise FakeTransactionError("register_provider inside transaction")
        key = (capability, block_id)
        existing = self.providers.get(key)
        if existing is not None and existing is not provider:
            raise ValueError("provider already registered")
        self.providers[key] = provider

    def unregister_provider(self, capability, block_id, provider):
        if self.current is not None:
            raise FakeTransactionError("unregister_provider inside transaction")
        key = (capability, block_id)
        if self.providers.get(key) is provider:
            del self.providers[key]
            self.invalidate()
            return True
        return False

    def invalidate(self):
        self.invalidations += 1

    def flush(self):
        self.flushes += 1
        pending = list(self.dirty_persists)
        self.dirty_persists = []
        for callback in pending:
            try:
                callback()
            except IOError:
                # radium keeps committed state and retries persistence on later ticks.
                self.dirty_persists.append(callback)

    def create_fluid_storage(self, capacities, saved=None, persist=None,
                             changed=None, owner=None):
        if self.current is not None:
            raise FakeTransactionError("create_fluid_storage inside transaction")
        handler = FakeFluidHandler(
            self, capacities=capacities, persist=persist, changed=changed, owner=owner
        )
        if saved is not None:
            if not isinstance(saved, dict) or saved.get("schema") != 2:
                raise ValueError("invalid fluid snapshot schema")
            slots = saved.get("slots")
            if not isinstance(slots, dict) or set(slots) != set(str(s) for s in capacities):
                raise ValueError("invalid fluid snapshot slots")
            for slot, limit in capacities.items():
                row = slots[str(slot)]
                amount = float.fromhex(row["amount"])
                if amount < 0 or amount > limit:
                    raise ValueError("fluid snapshot out of range")
                raw_res = row.get("resource")
                if raw_res is None:
                    res = None
                elif isinstance(raw_res, dict):
                    res = self.fluid_resource(raw_res["id"], raw_res.get("properties"))
                else:
                    res = raw_res
                handler.contents[slot] = (res, amount)
        return handler

    def fluid_view(self, handler, slots=None, input_slots=None, output_slots=None,
                   valid=None, accepts=None):
        return FakeFluidView(
            handler, slots=slots, input_slots=input_slots,
            output_slots=output_slots, valid=valid, accepts=accepts,
        )

    def save_fluid(self, handler):
        slots = {}
        for slot in handler.get_slots():
            res = handler.get_resource(slot)
            amount = float(handler.get_amount(slot))
            if res is None:
                encoded = None
            elif isinstance(res, tuple):
                encoded = {
                    "id": self.get_fluid_id(res),
                    "properties": self.get_fluid_properties(res),
                }
            else:
                encoded = res
            slots[str(slot)] = {
                "resource": encoded,
                "amount": amount.hex(),
                "infinite": math.isinf(amount),
            }
        return {"schema": 2, "slots": slots}

    def query(self, capability, dimension, pos, face=None):
        self.queries.append((capability, dimension, pos, face))
        block_id = self.block_ids.get((dimension, pos))
        if block_id is not None:
            provider = self.providers.get((capability, block_id))
            return provider(dimension, pos, face) if provider is not None else None
        return self.handler if face in self.faces else None

    def open_transaction(self, parent=None):
        if self.current is not parent:
            raise AssertionError("A parent transaction must be explicit")
        self.current = FakeTransaction(self, parent)
        return self.current

    def fluid_resource(self, fluid_id, properties=None):
        if not properties:
            return fluid_id
        resource = (fluid_id, canonical_tree(properties))
        self.properties[resource] = deepcopy(properties)
        return resource

    def get_fluid_id(self, resource):
        return resource[0] if isinstance(resource, tuple) else resource

    def get_fluid_properties(self, resource):
        return deepcopy(self.properties.get(resource, {}))


class TestRadiumFluidAdapter(unittest.TestCase):
    def setUp(self):
        self.api = FakeRadium()
        self.available = self.api
        self.provider = RadiumFluidProvider(lambda: self.available)
        self.position = NodeKey(2, -7, 65, 11)
        self.adapter = self.provider.container_at(self.position, 4)

    def test_provider_uses_dimension_position_and_target_absolute_face(self):
        self.assertEqual(self.api.queries[-1], (self.api.FLUID, 2, (-7, 65, 11), 4))
        self.api.faces.remove(5)
        self.assertIsNone(self.provider.container_at(self.position, 5))

    def test_missing_component_is_not_cached_forever(self):
        self.available = None
        self.assertIsNone(self.provider.container_at(self.position, 4))
        self.available = self.api
        self.assertIsNotNone(self.provider.container_at(self.position, 4))

    def test_incompatible_api_versions_are_not_used(self):
        for version in ((1, 0, 0), (0, 9, 0), (2, 0, 0)):
            self.api.API_VERSION = version
            self.assertIsNone(self.provider.container_at(self.position, 4))
        self.api.API_VERSION = (1, 2, 0)
        self.assertIsNotNone(self.provider.container_at(self.position, 4))

    def test_each_operation_queries_again_after_machine_replacement(self):
        old = self.api.handler
        self.adapter.insert("first", WATER, 40)
        replacement = FakeFluidHandler(self.api)
        self.api.handler = replacement
        self.adapter.insert("second", WATER, 20)
        self.assertEqual(old.contents[0][1], 40)
        self.assertEqual(replacement.contents[0][1], 20)

    def test_sparse_slots_preserve_indices_and_drop_fractional_remainders_from_view(self):
        self.api.handler.contents = {0: (WATER.name, 14.75), 3: (LAVA.name, 9.25)}
        entries = self.adapter.entries()
        self.assertEqual([(slot, entry.resource_key, entry.count) for slot, entry in entries],
                         [(0, WATER, 14), (3, LAVA, 9)])
        self.assertEqual(self.adapter.count_of(WATER), 14)

    def test_simulated_insertion_does_not_change_storage_or_commit(self):
        self.api.handler.capacities = {0: 10.5, 3: 0.0}
        self.assertEqual(self.adapter.can_accept(WATER, 20), 10)
        self.assertEqual(self.api.handler.contents[0], (None, 0.0))
        self.assertEqual(self.api.commits, 0)

    def test_fractional_capacity_commits_only_whole_millibuckets(self):
        self.api.handler.capacities = {0: 10.5, 3: 0.0}
        receipt = self.adapter.insert("insert", WATER, 20)
        self.assertEqual(receipt.status, TransferStatus.PARTIAL)
        self.assertEqual(receipt.moved, 10)
        self.assertEqual(receipt.remainder, 10)
        self.assertEqual(self.api.handler.contents[0], (WATER.name, 10.0))

    def test_fractional_extraction_leaves_remainder_in_machine(self):
        self.api.handler.contents[3] = (WATER.name, 25.75)
        receipt = self.adapter.extract("extract", WATER, 40)
        self.assertEqual(receipt.moved, 25)
        self.assertEqual(self.api.handler.contents[3], (WATER.name, 0.75))

    def test_second_fractional_result_rolls_back_without_guessing(self):
        self.api.handler.responses = [4.5, 3.5]
        receipt = self.adapter.insert("changing-limit", WATER, 10)
        self.assertEqual(receipt.moved, 0)
        self.assertEqual(self.api.handler.contents[0], (None, 0.0))
        self.assertEqual(self.api.commits, 0)

    def test_less_than_one_millibucket_is_never_committed(self):
        self.api.handler.contents[0] = (WATER.name, 0.75)
        receipt = self.adapter.extract("tiny", WATER, 1)
        self.assertEqual(receipt.moved, 0)
        self.assertEqual(self.api.handler.contents[0], (WATER.name, 0.75))
        self.assertEqual(self.api.commits, 0)

    def test_properties_round_trip_without_merging_same_base_id(self):
        properties = {"grade": 2, "additives": [True, None, {"density": 0.5}]}
        coolant = ResourceKey.fluid("test:coolant", user_data=properties)
        self.assertEqual(self.adapter.insert("insert", coolant, 50).moved, 50)
        self.assertEqual(self.adapter.entries()[0][1].resource_key, coolant)
        self.assertEqual(self.adapter.count_of(ResourceKey.fluid("test:coolant")), 0)
        self.assertEqual(self.adapter.extract("wrong", ResourceKey.fluid("test:coolant"), 50).moved, 0)
        self.assertEqual(self.adapter.extract("correct", coolant, 50).moved, 50)

    def test_typed_properties_stay_distinct(self):
        first = ResourceKey.fluid("test:coolant", user_data={"grade": 1})
        second = ResourceKey.fluid("test:coolant", user_data={"grade": True})
        self.adapter.insert("first", first, 10)
        self.adapter.insert("second", second, 20)
        self.assertEqual(self.adapter.count_of(first), 10)
        self.assertEqual(self.adapter.count_of(second), 20)

    def test_port_input_output_restrictions_are_respected(self):
        self.api.handler.inputs = {3}
        self.api.handler.outputs = {0}
        self.assertEqual(self.adapter.insert("insert", WATER, 10).moved, 10)
        self.assertEqual(self.api.handler.contents[3], (WATER.name, 10.0))
        self.assertEqual(self.adapter.extract("extract", WATER, 10).moved, 0)

    def test_visible_input_tank_does_not_hide_a_later_extractable_resource(self):
        self.api.handler.contents = {0: (WATER.name, 100.0), 3: (LAVA.name, 20.0)}
        self.api.handler.outputs = {3}
        entries = self.adapter.entries()
        self.assertEqual([(slot, entry.resource_key, entry.count) for slot, entry in entries],
                         [(3, LAVA, 20)])
        self.assertEqual(self.adapter.count_of(WATER), 0)
        self.assertEqual(self.api.handler.contents[3], (LAVA.name, 20.0))
        self.assertEqual(self.api.commits, 0)

    def test_resource_filter_refusal_does_not_consume_fluid(self):
        self.api.handler.accepts = lambda slot, resource: resource == LAVA.name
        receipt = self.adapter.insert("insert", WATER, 10)
        self.assertEqual(receipt.moved, 0)
        self.assertEqual(receipt.status, TransferStatus.REFUSED)

    def test_infinite_source_uses_committed_receipt_not_inventory_delta(self):
        self.api.handler.capacities[3] = float("inf")
        self.api.handler.contents[3] = (WATER.name, float("inf"))
        self.assertEqual(self.adapter.entries()[0][1].count, 2 ** 53 - 1)
        receipt = self.adapter.extract("creative", WATER, 250)
        self.assertEqual(receipt.status, TransferStatus.COMPLETE)
        self.assertEqual(receipt.moved, 250)
        self.assertEqual(self.api.handler.contents[3][1], float("inf"))

    def test_commit_invalidation_rolls_back_and_reports_zero(self):
        self.api.fail_commit = True
        receipt = self.adapter.insert("stale-at-commit", WATER, 10)
        self.assertEqual(receipt.moved, 0)
        self.assertEqual(self.api.handler.contents[0], (None, 0.0))
        self.assertEqual(self.api.commits, 0)

    def test_unexpected_commit_error_is_uncertain_and_not_replayed(self):
        self.api.fail_after_commit = True
        receipt = self.adapter.insert("unknown-commit-result", WATER, 10)
        self.assertEqual(receipt.status, TransferStatus.UNCERTAIN)
        self.assertEqual(receipt.moved, 0)
        self.assertEqual(self.api.handler.contents[0], (WATER.name, 10.0))
        self.assertEqual(self.api.commits, 1)
        self.assertEqual(len(self.api.handler.calls), 1)

    def test_invalid_public_transfer_results_never_commit(self):
        for invalid in (True, float("nan"), float("inf"), -1, 11, "10", None):
            self.api.handler.reported_results = [invalid]
            receipt = self.adapter.insert("bad-public-result", WATER, 10)
            self.assertEqual(receipt.moved, 0)
            self.assertEqual(self.api.commits, 0)

    def test_empty_property_record_is_not_silently_merged_with_no_properties(self):
        empty_properties = ResourceKey.fluid(WATER.name, user_data={})
        self.assertNotEqual(empty_properties, WATER)
        self.assertEqual(self.adapter.insert("empty-properties", empty_properties, 10).moved, 0)
        self.assertEqual(self.api.commits, 0)

    def test_non_integer_request_is_rejected_before_contacting_machine(self):
        for invalid in (True, 0.5, -1):
            with self.assertRaises((TypeError, ValueError)):
                self.adapter.insert("bad-request", WATER, invalid)
        self.assertEqual(self.api.handler.calls, [])

    def test_missing_component_after_discovery_refuses_without_old_handler_write(self):
        self.available = None
        self.assertEqual(self.adapter.insert("component-gone", WATER, 10).moved, 0)
        self.assertFalse(self.adapter.is_valid())
        self.assertEqual(self.api.handler.calls, [])

    def test_stale_operation_reports_zero_without_committing(self):
        self.api.handler.stale = True
        receipt = self.adapter.extract("stale", WATER, 10)
        self.assertEqual(receipt.moved, 0)
        self.assertEqual(self.api.commits, 0)

    def test_provider_invalidation_invalidates_existing_adapters(self):
        self.provider.invalidate(self.position)
        self.assertFalse(self.adapter.is_valid())
        self.assertEqual(self.adapter.insert("invalid", WATER, 10).moved, 0)
        fresh = self.provider.container_at(self.position, 4)
        self.assertTrue(fresh.is_valid())
        self.provider.invalidate_all()
        self.assertFalse(fresh.is_valid())

    def test_item_keys_cannot_be_passed_to_fluid_endpoint(self):
        item = ResourceKey.item("minecraft:water_bucket")
        self.assertEqual(self.adapter.insert("wrong-kind", item, 1).moved, 0)
        self.assertEqual(self.adapter.extract("wrong-kind", item, 1).moved, 0)
        self.assertEqual(self.api.commits, 0)

    def test_recovery_error_returns_uncertain_instead_of_retrying(self):
        self.api.fail_recovery = True
        receipt = self.adapter.insert("recovery-fault", WATER, 10)
        self.assertEqual(receipt.status, TransferStatus.UNCERTAIN)
        self.assertEqual(receipt.moved, 0)


class FakeBlockEntity(dict):
    def __init__(self, fail_write=False):
        dict.__init__(self)
        self.fail_write = fail_write

    def __getitem__(self, key):
        return self.get(key)

    def __setitem__(self, key, value):
        if self.fail_write:
            return
        dict.__setitem__(self, key, deepcopy(value))


class FakeTemplateWorld(object):
    def __init__(self):
        self.entities = {}

    def add_template(self, key, entity=None):
        self.entities[key] = entity if entity is not None else FakeBlockEntity()
        return self.entities[key]

    def template_block_entity(self, key):
        return self.entities.get(key)


class TestTemplateFluidReturns(unittest.TestCase):
    def setUp(self):
        self.api = FakeRadium()
        self.available = self.api
        self.world = FakeTemplateWorld()
        self.received = []
        self.pos = NodeKey(0, 3, 64, 5)
        self.entity = self.world.add_template(self.pos)
        self.backend = testsupport.MemoryExtraDataBackend()
        self.api.block_ids[(self.pos.dimension, self.pos.as_tuple())] = TEMPLATE_PORT_ID
        self.returns = TemplateFluidReturns(
            self.world,
            api_getter=lambda: self.available,
            on_received=self.received.append,
            repository=ExtraDataRepository(self.backend),
        )

    def test_registers_8000mb_input_only_provider_for_template_io(self):
        self.assertEqual(TEMPLATE_FLUID_RETURN_CAPACITY_MB.value, 8000)
        self.assertTrue(self.returns.discover())
        self.assertIn((self.api.FLUID, TEMPLATE_PORT_ID), self.api.providers)
        for face in (0, 1, 2, 3, 4, 5, None):
            port = self.api.query(self.api.FLUID, self.pos.dimension, self.pos.as_tuple(), face=face)
            self.assertIsNotNone(port)
            self.assertEqual(port.get_slots(), (0,))
            self.assertEqual(port.get_capacity(0), 8000)
        port = self.api.query(self.api.FLUID, self.pos.dimension, self.pos.as_tuple(), face=2)
        with self.api.open_transaction() as tx:
            self.assertEqual(port.insert("minecraft:water", 6000, tx), 6000)
            self.assertEqual(port.insert("minecraft:water", 3000, tx), 2000)
            self.assertEqual(port.extract("minecraft:water", 1000, tx), 0)
            tx.commit()
        self.assertEqual(port.get_amount(0), 8000)
        self.assertEqual(self.received, [self.pos])

    def test_persistence_round_trip_and_reload_restores_fluid_and_properties(self):
        self.returns.discover()
        coolant = self.api.fluid_resource("skybluetech:lubricant", {"grade": 2})
        port = self.api.query(self.api.FLUID, self.pos.dimension, self.pos.as_tuple(), face=0)
        with self.api.open_transaction() as tx:
            self.assertEqual(port.insert(coolant, 1750, tx), 1750)
            tx.commit()
        saved = self.entity[TEMPLATE_FLUID_RETURN_FIELD]
        self.assertEqual(saved["schema"], 2)
        self.returns.unload_chunk(self.pos.chunk_key())
        self.assertGreater(self.api.flushes, 0)
        self.assertGreater(self.api.invalidations, 0)
        with self.assertRaises(FakeTransactionError):
            port.get_amount(0)
        reloaded = self.returns.load(self.pos)
        self.assertIsNotNone(reloaded)
        self.assertEqual(reloaded.storage.get_amount(0), 1750.0)
        self.assertEqual(reloaded.storage.get_resource(0), coolant)

    def test_corrupted_saved_tank_is_refused_without_overwriting(self):
        self.entity[TEMPLATE_FLUID_RETURN_FIELD] = {"schema": 99, "slots": {}}
        self.returns.discover()
        self.assertIsNone(self.returns.load(self.pos))
        self.assertTrue(self.returns.error)
        self.assertEqual(self.entity[TEMPLATE_FLUID_RETURN_FIELD], {"schema": 99, "slots": {}})

    def _return_port(self):
        self.returns.discover()
        return self.api.query(self.api.FLUID, self.pos.dimension, self.pos.as_tuple(), face=1)

    def _restart(self):
        self.returns.close()
        backend = testsupport.MemoryExtraDataBackend()
        backend.committed = deepcopy(self.backend.committed)
        self.backend = backend
        self.api = FakeRadium()
        self.api.block_ids[(self.pos.dimension, self.pos.as_tuple())] = TEMPLATE_PORT_ID
        self.returns = TemplateFluidReturns(
            self.world, api_getter=lambda: self.api, repository=ExtraDataRepository(self.backend))
        return self._return_port()

    def test_unwritten_insert_recovers_before_exposing_port(self):
        port = self._return_port()
        self.entity.fail_write = True
        with self.api.open_transaction() as tx:
            port.insert("minecraft:water", 1000, tx)
            tx.commit()
        self.returns.unload_chunk(self.pos.chunk_key())
        self.assertIsNone(self._restart())
        self.entity.fail_write = False
        self.assertEqual(self._return_port().get_amount(0), 1000)
        self.assertEqual(self._restart().get_amount(0), 1000)

    def test_unwritten_empty_tank_does_not_duplicate_drained_fluid_after_restart(self):
        port = self._return_port()
        with self.api.open_transaction() as tx:
            port.insert("minecraft:water", 1000, tx)
            tx.commit()
        self.entity.fail_write = True
        self.assertEqual(self.returns.container_at(self.pos).extract("drain", WATER, 1000).moved, 1000)
        self.returns.close()
        self.entity.fail_write = False
        self.assertEqual(self._restart().get_amount(0), 0)

    def test_new_block_at_same_position_does_not_claim_recovery(self):
        port = self._return_port()
        self.entity.fail_write = True
        with self.api.open_transaction() as tx:
            port.insert("minecraft:water", 1000, tx)
            tx.commit()
        self.returns.unload_chunk(self.pos.chunk_key())
        self.world.add_template(self.pos)
        self.assertEqual(self._restart().get_amount(0), 0)

    def test_failed_backup_commit_retries_while_chunk_is_unloaded(self):
        port = self._return_port()
        self.entity.fail_write = True
        with self.api.open_transaction() as tx:
            port.insert("minecraft:water", 750, tx)
            tx.commit()
        save = self.backend.save
        self.backend.save = lambda: False
        self.returns.unload_chunk(self.pos.chunk_key())
        self.assertEqual(self.returns.diagnostics()["pending_recovery_writes"], 1)
        with self.assertRaises(FakeTransactionError):
            port.get_amount(0)
        self.backend.save = save
        self.returns.discover()
        self.assertEqual(self.returns.diagnostics()["pending_recovery_writes"], 0)
        self.entity.fail_write = False
        self.assertEqual(self._restart().get_amount(0), 750)

    def test_fractional_write_can_drain_completely_and_switch_fluid(self):
        port = self._return_port()
        with self.api.open_transaction() as tx:
            self.assertEqual(port.insert("minecraft:water", 1000.5, tx), 1000)
        self.assertEqual(port.get_amount(0), 0)
        with self.api.open_transaction() as tx:
            self.assertEqual(port.insert("minecraft:water", 1000.5, tx), 1000)
            self.assertEqual(port.insert("minecraft:water", 0.5, tx), 0)
            tx.commit()
        self.assertEqual(self.returns.container_at(self.pos).extract("drain", WATER, 1000).moved, 1000)
        with self.api.open_transaction() as tx:
            self.assertEqual(port.insert("minecraft:lava", 1000, tx), 1000)
            tx.commit()

    def test_old_fraction_can_be_completed_only_by_the_same_fluid(self):
        storage = self.api.create_fluid_storage({0: 8000})
        with self.api.open_transaction() as tx:
            storage.insert("minecraft:water", 0.5, tx)
            tx.commit()
        self.entity[TEMPLATE_FLUID_RETURN_FIELD] = self.api.save_fluid(storage)
        port = self._return_port()
        with self.api.open_transaction() as tx:
            self.assertEqual(port.insert("minecraft:lava", 0.5, tx), 0)
            self.assertEqual(port.insert("minecraft:water", 0.25, tx), 0)
            self.assertEqual(port.insert("minecraft:water", 0.5, tx), 0.5)
            self.assertEqual(port.insert("minecraft:water", 0.5, tx), 0)
            tx.commit()
        self.assertEqual(self.returns.container_at(self.pos).extract("drain", WATER, 1).moved, 1)
        self.assertEqual(port.get_amount(0), 0)

    def test_on_received_fires_only_on_committed_insert_not_abort_or_extract(self):
        self.returns.discover()
        port = self.api.query(self.api.FLUID, self.pos.dimension, self.pos.as_tuple(), face=3)
        with self.api.open_transaction() as tx:
            port.insert("minecraft:water", 1000, tx)
            # No commit: aborted on exit.
        self.assertEqual(self.received, [])
        with self.api.open_transaction() as tx:
            port.insert("minecraft:water", 1000, tx)
            tx.commit()
        self.assertEqual(self.received, [self.pos])
        adapter = self.returns.container_at(self.pos)
        self.assertEqual(adapter.extract("drain", WATER, 1000).moved, 1000)
        self.assertEqual(self.received, [self.pos])

    def test_internal_adapter_extracts_and_returns_leftover_in_whole_mb(self):
        self.returns.discover()
        port = self.api.query(self.api.FLUID, self.pos.dimension, self.pos.as_tuple(), face=4)
        with self.api.open_transaction() as tx:
            port.insert("minecraft:water", 2500.75, tx)
            tx.commit()
        adapter = self.returns.container_at(self.pos)
        self.assertEqual([(s, e.resource_key, e.count) for s, e in adapter.entries()],
                         [(0, WATER, 2500)])
        self.assertEqual(adapter.extract("drain", WATER, 1000).moved, 1000)
        self.assertEqual(adapter.insert("undo", WATER, 400).moved, 400)
        self.assertEqual(adapter.count_of(WATER), 1900)
        self.assertEqual(adapter.insert("item", ResourceKey.item("minecraft:stone"), 1).moved, 0)

    def test_provider_does_not_create_storage_inside_active_transaction(self):
        self.returns.discover()
        with self.api.open_transaction():
            self.assertIsNone(
                self.api.query(self.api.FLUID, self.pos.dimension, self.pos.as_tuple(), face=0)
            )
        self.assertIsNotNone(
            self.api.query(self.api.FLUID, self.pos.dimension, self.pos.as_tuple(), face=0)
        )

    def test_close_flushes_and_unregisters_provider_and_late_discover_works(self):
        self.available = None
        self.assertFalse(self.returns.discover())
        self.available = self.api
        self.assertTrue(self.returns.discover())
        adapter = self.returns.container_at(self.pos)
        self.assertTrue(adapter.is_valid())
        self.returns.close()
        self.assertNotIn((self.api.FLUID, TEMPLATE_PORT_ID), self.api.providers)
        self.assertFalse(adapter.is_valid())
        self.assertIsNone(self.returns.api)


if __name__ == "__main__":
    unittest.main()
