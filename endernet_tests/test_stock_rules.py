# coding=utf-8
"""主动存取货口库存阈值及配置链路回归。"""

import json
import unittest

import testsupport  # noqa: F401
import test_io as io
import test_storage as storage
from test_fluid_ports import FluidProviderStub, STEAM
from test_port_config_model import ModelFixture
from endernet.common.protocol import PROTOCOL_MAX_COUNT
from endernet.common.resources import ResourceKey
from endernet.server.adapters.containers.contract import ContainerEntry, FakeContainer
from endernet.server.devices.bus_io import PortConfig, PortStore


def rules(key, value):
    return [{"id": key.name, "threshold": value}]


class Availability(storage.Fixture):
    def test_variants_reservations_rebuild_and_removal(self):
        self.new_medium(storage.TAPE)
        key = storage.STONE
        variant = ResourceKey.item(key.name, aux=1)
        self.seed(variant, 3, self.seed(key, 8))
        available = self.service.available_by_id
        self.assertEqual(available("item", key.name), 11)
        self.assertEqual(available("fluid", key.name), 0)
        reservation = self.service.reserve("order", key, 5, tick=100)
        self.assertEqual(available("item", key.name), 6)
        self.service.rebuild_index()
        self.assertEqual(available("item", key.name), 6)
        self.service.release(reservation.reservation_id)
        self.service.commit_extract("empty", variant, 3, now_tick=200)
        self.assertEqual(available("item", key.name), 8)
        self.service.remove_node(self.node)
        self.assertEqual(available("item", key.name), 0)


class ItemOutput(io.PortFixture):
    def test_direct_clips_across_variants_and_resumes_at_equality(self):
        variant = ResourceKey.item(io.STONE.name, aux=1)
        self.network_stub.stored[variant] = 7
        self.configure(cache_enabled=False, stock_rules=rules(io.STONE, 44))
        self.result("first")
        self.assertEqual(sum(self.network_stub.stored.values()), 43)
        self.result("stopped")
        self.assertEqual(sum(self.network_stub.stored.values()), 43)
        self.network_stub.stored[io.STONE] += 1
        self.result("resume")
        self.assertEqual(sum(self.network_stub.stored.values()), 43)

    def test_cached_delivery_survives_threshold_and_other_items_continue(self):
        cache = FakeContainer(slots=5)
        self.containers.boxes[self.ref.node_key.as_key()] = cache
        self.configure(filter=(io.STONE, io.DIRT), stock_rules=rules(io.STONE, 30))
        self.result("fill")
        self.assertEqual(cache.count_of(io.STONE), 11)
        self.result("deliver")
        self.assertEqual(self.box.count_of(io.STONE), 11)
        self.network_stub.stored[io.DIRT] = 2
        self.result("next")
        self.assertEqual(cache.count_of(io.DIRT), 2)
        self.assertEqual(self.network_stub.stored[io.STONE], 29)

    def test_zero_and_rule_alone_does_not_create_a_target(self):
        self.configure(cache_enabled=False, filter=(io.DIRT,), stock_rules=rules(io.STONE, 0))
        self.result("other")
        self.assertEqual(self.network_stub.stored[io.STONE], 40)
        self.configure(cache_enabled=False, stock_rules=rules(io.STONE, 0))
        self.result("normal")
        self.assertEqual(self.network_stub.stored[io.STONE], 8)

    def test_two_ports_observe_same_network_after_first_transfer(self):
        second = io.DeviceRef(io.key(6), 0)
        self.registry.add(second, self.device_id, "east")
        state = self.ports.ensure(second, self.device_id, "east")
        self.containers.boxes[io.key(7).as_key()] = FakeContainer(slots=4)
        self.ports.configure(second, self.configure(cache_enabled=False, stock_rules=rules(io.STONE, 35)))
        self.result("one")
        self.dispatcher.dispatch(state, "two")
        self.assertEqual(self.network_stub.stored[io.STONE], 34)
        self.assertEqual(self.box.count_of(io.STONE), 6)


class ItemInput(io.PortFixture):
    device_id = io.INPUT

    def setUp(self):
        super().setUp()
        self.cache = FakeContainer(slots=5)
        self.containers.boxes[self.ref.node_key.as_key()] = self.cache
        self.configure(filter=(io.STONE, io.DIRT), stock_rules=rules(io.STONE, 50))
        self.box.set_slot(0, ContainerEntry(io.STONE, 24))

    def test_recheck_during_drain_and_skip_blocked_leftovers(self):
        self.result("prefetch")
        self.assertEqual(self.cache.count_of(io.STONE), 11)
        self.network_stub.stored[io.STONE] = 50
        self.result("drain")
        self.assertEqual(self.network_stub.stored[io.STONE], 51)
        self.assertEqual(self.cache.count_of(io.STONE), 10)
        self.box.set_slot(1, ContainerEntry(io.DIRT, 3))
        self.result("next")
        self.result("send")
        self.assertEqual(self.network_stub.stored[io.DIRT], 3)
        self.assertEqual(self.box.count_of(io.STONE), 13)
        self.assertEqual(self.cache.count_of(io.STONE), 10)
        self.network_stub.stored[io.STONE] = 41
        self.result("resume")
        self.assertEqual(self.cache.count_of(io.STONE), 0)
        self.assertEqual(self.network_stub.stored[io.STONE], 51)

    def test_blocked_before_prefetch(self):
        self.network_stub.stored[io.STONE] = 51
        self.result()
        self.assertEqual(self.box.count_of(io.STONE), 24)
        self.assertEqual(self.cache.count_of(io.STONE), 0)

    def test_archive_and_old_config(self):
        raw = json.loads(json.dumps(self.ports.save_all()))
        other = PortStore(None, self.registry, containers=self.containers)
        other.restore(raw)
        restored = other.get(self.ref.node_key)
        self.assertEqual(restored.config.to_dict()["stock_rules"], rules(io.STONE, 50))
        self.assertEqual(PortConfig.from_dict({}).to_dict()["stock_rules"], [])


class FluidOutput(io.PortFixture):
    device_id = "endernet:bus_fluid_output"

    def setUp(self):
        super().setUp()
        self.tank = FakeContainer(slots=2, max_stack=1000)
        self.ports.fluids = FluidProviderStub(self.state.target_key(), self.tank)
        self.configure(filter=(io.WATER, STEAM), stock_rules=rules(io.WATER, 100))
        self.network_stub.stored[io.WATER] = 110

    def test_output_mb_and_skip(self):
        self.result("first")
        self.assertEqual(self.tank.count_of(io.WATER), 11)
        self.network_stub.stored[STEAM] = 5
        self.result("next")
        self.assertEqual(self.tank.count_of(STEAM), 5)
        self.network_stub.stored[io.WATER] = 100
        self.result("resume")
        self.assertEqual(self.tank.count_of(io.WATER), 12)

    def test_input_mb_and_skip(self):
        self.state.device_id = "endernet:bus_fluid_input"
        self.state.role = "intake"
        self.tank.set_slot(0, ContainerEntry(io.WATER, 45))
        self.tank.set_slot(1, ContainerEntry(STEAM, 5))
        self.result("other")
        self.assertEqual(self.network_stub.stored[STEAM], 5)
        self.assertEqual(self.tank.count_of(io.WATER), 45)
        self.network_stub.stored[io.WATER] = 90
        self.result("resume")
        self.result("pause")
        self.assertEqual(self.tank.count_of(io.WATER), 34)
        self.assertEqual(self.network_stub.stored[io.WATER], 101)


class Configuration(io.BootstrapFixture):
    def test_command_merge_and_invalid_rules_are_atomic(self):
        self.build_network(port_device=io.INPUT)
        ref = self.ref_at(io.key(3))
        rows = [{"id": "test:r%d" % i, "threshold": i} for i in range(16)]
        result = self.submit("set", ref, "port_configure", config={"stock_rules": rows})
        self.assertTrue(result.is_applied(), result.reason_codes())
        self.submit("mode", ref, "port_configure", config={"filter_mode": "whitelist"})
        for i, invalid in enumerate([rows + rules(io.STONE, 0), rows[:1] * 2, None, {},
                                     [{"id": "bad", "threshold": 1}], [{"id": "test:missing"}],
                                     rules(io.STONE, -1), rules(io.STONE, True), rules(io.STONE, "1"),
                                     rules(io.STONE, 1.2), rules(io.STONE, PROTOCOL_MAX_COUNT + 1)]):
            result = self.submit("invalid%d" % i, ref, "port_configure", config={"stock_rules": invalid})
            self.assertFalse(result.is_applied(), invalid)
        self.assertEqual(self.server.ports.get_by_ref(ref).config.to_dict()["stock_rules"], rows)

    def test_passive_port_rejects_rules(self):
        self.build_network(port_device=io.BUS)
        result = self.submit("invalid", self.ref_at(io.key(3)), "port_configure",
                             config={"stock_rules": rules(io.STONE, 3)})
        self.assertFalse(result.is_applied())


class RuleModel(ModelFixture):
    def test_edits_do_not_mutate_authority_and_rejection_restores_it(self):
        self.apply()
        new = self.model.intent_rule(None, io.STONE.name, 0)
        self.model.expect("add", new)
        self.assertTrue(self.model.busy("stock_rules"))
        self.model.settle("add", dict(self.model.applied, **new))
        self.model.expect("change", self.model.intent_rule(0, io.DIRT.name, 12))
        self.assertEqual(self.model.stock_rules(), rules(io.DIRT, 12))
        self.model.settle("change", detail="failed")
        self.assertEqual(self.model.stock_rules(), rules(io.STONE, 0))
        self.assertEqual(self.model.intent_rule(0), {"stock_rules": []})
        with self.assertRaises(ValueError):
            self.model.intent_rule(None, io.STONE.name, 6)
