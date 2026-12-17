# coding=utf-8
"""公共流体提供者与主动接口、样板投料的领域接线。"""

import testsupport  # noqa: F401

from test_io import (
    BootstrapFixture, PortFixture, WATER, STONE, TEMPLATE_DEVICE, FLUID_BUS, key,
)
from endernet.common.definitions import TEMPLATE_PORT_ID
from endernet.common.identity import DeviceRef
from endernet.common.protocol import (
    CommandKind,
    CommandSource,
    DeviceCommand,
    ORIGIN_EXTERNAL,
    Reason,
    STATUS_BLOCKED,
    STATUS_OK,
    TransferStatus,
)
from endernet.common.resources import ResourceKey
from endernet.server.adapters.containers.contract import ContainerEntry, FakeContainer
from endernet.server.devices.bus_io import neighbor_key, port_blocker
from endernet.server.runtime.events import NormalizedEvent


LUBRICANT = ResourceKey.fluid("skybluetech:lubricant")
STEAM = ResourceKey.fluid("skybluetech:steam")
IRON_INGOT = ResourceKey.item("minecraft:iron_ingot")


class FluidProviderStub(object):
    def __init__(self, target, tank):
        self.tanks = {target: tank} if target is not None else {}
        self.target = target
        self.tank = tank
        self.calls = []

    def container_at(self, node_key, face):
        self.calls.append((node_key, face))
        if node_key == self.target:
            return self.tank
        return self.tanks.get(node_key)


class TemplateReturnProviderStub(object):
    def __init__(self, node_key, tank):
        self.node_key = node_key
        self.tank = tank

    def container_at(self, node_key):
        return self.tank if node_key == self.node_key else None


class QuantizedFluidContainer(FakeContainer):
    """Requires whole-step fluid transfers (e.g., 1000 mB lava cauldron)."""

    def __init__(self, step=1000, capacity=1000):
        FakeContainer.__init__(self, slots=1, max_stack=capacity)
        self.step = int(step)

    def can_accept(self, resource_key, count):
        raw = FakeContainer.can_accept(self, resource_key, count)
        return (raw // self.step) * self.step

    def insert(self, op_id, resource_key, count):
        quantized = (count // self.step) * self.step
        if quantized <= 0:
            return FakeContainer.insert(self, op_id, resource_key, 0)
        receipt = FakeContainer.insert(self, op_id, resource_key, quantized)
        if receipt.moved < count and receipt.moved > 0:
            receipt.requested = count
            receipt.status = TransferStatus.PARTIAL
            receipt.reason = Reason.CONTAINER_PARTIAL
        return receipt


class TestActiveFluidPorts(PortFixture):
    device_id = "endernet:bus_fluid_output"

    def setUp(self):
        PortFixture.setUp(self)
        self.tank = FakeContainer(slots=1, max_stack=1000)
        self.fluids = FluidProviderStub(self.state.target_key(), self.tank)
        self.ports.fluids = self.fluids
        self.network_stub.stored[WATER] = 100
        self.configure(filter=(WATER,))

    def test_output_uses_fluid_endpoint_and_leaves_item_container_untouched(self):
        self.assertIsNone(port_blocker(self.state, self.policy))
        result = self.result()
        self.assertEqual(result.payload["receipt"]["moved"], 32)
        self.assertEqual(self.network_stub.stored[WATER], 68)
        self.assertEqual(self.tank.count_of(WATER), 32)
        self.assertEqual(self.box.entries(), [])
        self.assertEqual(self.fluids.calls[-1], (self.state.target_key(), 4))

    def test_input_draws_from_public_fluid_port(self):
        self.state.device_id = "endernet:bus_fluid_input"
        self.state.role = "intake"
        self.tank.set_slot(0, ContainerEntry(WATER, 50))
        result = self.result()
        self.assertEqual(result.payload["receipt"]["moved"], 32)
        self.assertEqual(self.network_stub.stored[WATER], 132)
        self.assertEqual(self.tank.count_of(WATER), 18)
        self.assertEqual(self.box.entries(), [])

    def test_missing_fluid_provider_never_falls_back_to_item_container(self):
        self.ports.fluids = None
        result = self.result()
        self.assertEqual(result.status, STATUS_BLOCKED)
        self.assertIn(Reason.NO_ADAPTER, result.reason_codes())
        self.assertEqual(self.network_stub.stored[WATER], 100)
        self.assertEqual(self.box.entries(), [])

    def test_late_provider_becomes_available_without_recreating_port(self):
        self.fluids.tank = None
        self.assertEqual(self.result("missing").status, STATUS_BLOCKED)
        self.fluids.tank = self.tank
        self.assertEqual(self.result("ready").payload["receipt"]["moved"], 32)

    def test_all_six_faces_use_target_absolute_face(self):
        for facing, face in (("up", 0), ("down", 1), ("north", 3),
                             ("south", 2), ("west", 5), ("east", 4)):
            self.state.facing = facing
            self.fluids.target = self.state.target_key()
            endpoint, reason, _ = self.ports.facing_endpoint(self.state)
            self.assertIsNotNone(endpoint)
            self.assertEqual(reason, "")
            self.assertEqual(self.fluids.calls[-1], (self.state.target_key(), face))

    def test_external_fluid_capability_rejects_items(self):
        receipt = self.state.fluid_port.insert("item", STONE, 2)
        self.assertEqual(receipt.moved, 0)
        self.assertEqual(self.tank.entries(), [])

    def test_passive_fluid_port_blocks_only_when_local_tank_provider_is_missing(self):
        self.state.device_id = FLUID_BUS
        self.state.role = "passive"
        self.state.config.slot_fluids = (None, None, None, None)
        self.ports.passive_fluids = None
        self.assertIsNone(port_blocker(self.state, self.policy))
        result = self.result()
        self.assertEqual(result.status, STATUS_BLOCKED)
        self.assertIn(Reason.NO_ADAPTER, result.reason_codes())


class TestTemplateFluidInputs(PortFixture):
    device_id = TEMPLATE_DEVICE

    def test_top_up_replay_cannot_add_stock_twice_or_replace_a_foreign_batch(self):
        self.configure()
        self.network_stub.stored[WATER] = 500
        self.dispatcher.stage_batch(self.state, WATER, 1000, "batch", "start")
        self.network_stub.stored[WATER] = 1000
        for batch_id, attempt, expected_status in (
                ("foreign", "foreign", "stale"), ("batch", "append", "ok"),
                ("batch", "append-again", "stale")):
            result = self.dispatcher.stage_batch(
                self.state, WATER, 500, batch_id, attempt, expected_staged=500)
            self.assertEqual(result.status, expected_status)
        self.assertEqual(self.state.batch.op_id, "batch")
        self.assertEqual(self.state.batch.staged, 1000)
        self.assertEqual(self.state.buffer.total_of(WATER), 1000)
        self.assertEqual(self.network_stub.stored[WATER], 500)

    def test_template_summary_reports_separate_item_and_fluid_capacity(self):
        from endernet.server.devices.bus_io import config_view
        buffer = self.state.buffer
        for items, fluid in ((0, 0), (2, 0), (2, 1000), (0, 1000)):
            buffer.deposit("item", STONE, max(0, items - buffer.total_items()), ORIGIN_EXTERNAL)
            if buffer.total_items() > items:
                buffer.withdraw("remove", STONE, buffer.total_items() - items)
            buffer.deposit("fluid", WATER, max(0, fluid - buffer.total_fluids()), ORIGIN_EXTERNAL)
            report = buffer.describe()
            self.assertEqual((items, buffer.capacity - items), (report["total"], report["free"]))
            self.assertEqual((fluid, buffer.fluid_capacity - fluid),
                             (report["fluid_total"], report["fluid_free"]))
            summary = config_view(self.state, self.policy)["buffer_summary"]
            self.assertIn("物品备料 %d/%d 件" % (items, buffer.capacity), summary)
            self.assertIn("流体备料 %d/%d mB" % (fluid, buffer.fluid_capacity), summary)

    def test_fluid_batch_uses_fluid_capability_on_six_adjacent_faces(self):
        tank = FakeContainer(slots=1, max_stack=1000)
        target = neighbor_key(self.state.node_key, "west")
        fluids = FluidProviderStub(target, tank)
        self.ports.fluids = fluids
        self.network_stub.stored[WATER] = 100
        self.configure()
        self.dispatcher.stage_batch(self.state, WATER, 20, "batch", "stage")
        result = self.result("feed")
        self.assertEqual(result.payload["batch"]["delivered"], 20)
        self.assertEqual(tank.count_of(WATER), 20)
        self.assertEqual(self.box.entries(), [])
        self.assertEqual(self.network_stub.stored[WATER], 80)
        self.assertEqual(fluids.calls, [
            (neighbor_key(self.state.node_key, facing), face)
            for facing, face in (("up", 0), ("down", 1), ("north", 3),
                                 ("south", 2), ("west", 5), ("east", 4))])

    def test_item_batch_still_uses_item_provider(self):
        fluids = FluidProviderStub(self.state.target_key(), FakeContainer())
        self.ports.fluids = fluids
        self.configure()
        self.dispatcher.stage_batch(self.state, STONE, 10, "batch", "stage")
        self.result("feed")
        self.assertEqual(self.box.count_of(STONE), 10)
        self.assertEqual(fluids.calls, [])

    def test_large_fluid_batch_stages_beyond_item_limit_and_pushes_full_buckets(self):
        tank = FakeContainer(slots=1, max_stack=8000)
        target = neighbor_key(self.state.node_key, "north")
        self.ports.fluids = FluidProviderStub(target, tank)
        self.network_stub.stored[LUBRICANT] = 4000
        self.configure()
        staged = self.dispatcher.stage_batch(self.state, LUBRICANT, 4000, "batch-4k", "stage-4k")
        self.assertEqual(staged.status, STATUS_OK)
        self.assertEqual(staged.payload["batch"]["staged"], 4000)
        # PortFixture has max_batch=32 -> 32 * 50 = 1600 mB per fluid dispatch.
        first = self.result("feed-1")
        self.assertEqual(first.payload["batch"]["delivered"], 1600)
        second = self.result("feed-2")
        self.assertEqual(second.payload["batch"]["delivered"], 3200)
        third = self.result("feed-3")
        self.assertEqual(third.payload["batch"]["delivered"], 4000)
        self.assertTrue(self.state.batch.is_complete())
        self.assertEqual(tank.count_of(LUBRICANT), 4000)
        self.assertEqual(self.network_stub.stored[LUBRICANT], 0)

    def test_quantized_1000mb_fluid_container_receives_bucket_in_single_push(self):
        cauldron = QuantizedFluidContainer(step=1000, capacity=1000)
        target = neighbor_key(self.state.node_key, "up")
        self.ports.fluids = FluidProviderStub(target, cauldron)
        self.network_stub.stored[WATER] = 1000
        self.configure()
        self.dispatcher.stage_batch(self.state, WATER, 1000, "bucket-op", "stage")
        result = self.result("feed-bucket")
        self.assertEqual(result.payload["batch"]["delivered"], 1000)
        self.assertEqual(cauldron.count_of(WATER), 1000)

    def test_fluid_push_skips_full_face_and_falls_back_to_next_container(self):
        full_tank = FakeContainer(slots=1, max_stack=1000)
        full_tank.set_slot(0, ContainerEntry(WATER, 1000))
        open_tank = FakeContainer(slots=1, max_stack=2000)
        up = neighbor_key(self.state.node_key, "up")
        east = neighbor_key(self.state.node_key, "east")
        fluids = FluidProviderStub(up, full_tank)
        fluids.tanks[east] = open_tank
        self.ports.fluids = fluids
        self.network_stub.stored[LUBRICANT] = 1000
        self.configure()
        self.dispatcher.stage_batch(self.state, LUBRICANT, 1000, "multi-face", "stage")
        result = self.result("feed-multi")
        self.assertEqual(result.payload["batch"]["delivered"], 1000)
        self.assertEqual(open_tank.count_of(LUBRICANT), 1000)
        self.assertEqual(full_tank.count_of(WATER), 1000)

    def test_fluid_push_skips_adjacent_template_io_to_avoid_self_loop(self):
        up = neighbor_key(self.state.node_key, "up")
        east = neighbor_key(self.state.node_key, "east")
        self.registry.add(DeviceRef(up, 0), TEMPLATE_PORT_ID)
        neighbor_template_tank = FakeContainer(slots=1, max_stack=8000)
        machine_tank = FakeContainer(slots=1, max_stack=8000)
        fluids = FluidProviderStub(up, neighbor_template_tank)
        fluids.tanks[east] = machine_tank
        self.ports.fluids = fluids
        self.network_stub.stored[WATER] = 1000
        self.configure()
        self.dispatcher.stage_batch(self.state, WATER, 1000, "no-loop", "stage")
        result = self.result("feed-no-loop")
        self.assertEqual(result.payload["batch"]["delivered"], 1000)
        self.assertEqual(neighbor_template_tank.count_of(WATER), 0)
        self.assertEqual(machine_tank.count_of(WATER), 1000)

    def test_fluid_return_tank_drains_into_network_with_external_origin(self):
        return_tank = FakeContainer(slots=1, max_stack=8000)
        return_tank.set_slot(0, ContainerEntry(STEAM, 2000))
        self.ports.template_fluids = TemplateReturnProviderStub(self.state.node_key, return_tank)
        delivered = []
        self.coordinator.sink = lambda req, count, now: delivered.append((req.origin, req.resource_key, count))
        self.configure()
        first = self.result("drain-1")
        self.assertEqual(first.payload["receipt"]["moved"], 1600)
        second = self.result("drain-2")
        self.assertEqual(second.payload["receipt"]["moved"], 400)
        self.assertEqual(return_tank.count_of(STEAM), 0)
        self.assertEqual(self.network_stub.stored[STEAM], 2000)
        self.assertEqual(delivered, [
            (ORIGIN_EXTERNAL, STEAM, 1600),
            (ORIGIN_EXTERNAL, STEAM, 400),
        ])

    def test_full_item_storage_does_not_starve_fluid_return_tank(self):
        own_container = FakeContainer(slots=18, max_stack=64)
        own_container.set_slot(9, ContainerEntry(STONE, 10))
        self.containers.boxes[self.state.node_key.as_key()] = own_container
        return_tank = FakeContainer(slots=1, max_stack=8000)
        return_tank.set_slot(0, ContainerEntry(STEAM, 500))
        self.ports.template_fluids = TemplateReturnProviderStub(self.state.node_key, return_tank)
        orig_probe = self.dispatcher.network.probe_space
        self.dispatcher.network.probe_space = (
            lambda key_, count: 0 if not key_.is_fluid() else orig_probe(key_, count)
        )
        self.configure()
        result = self.result("drain-fluid-first")
        self.assertEqual(result.payload["receipt"]["moved"], 500)
        self.assertEqual(return_tank.count_of(STEAM), 0)
        self.assertEqual(self.network_stub.stored[STEAM], 500)
        self.assertEqual(own_container.count_of(STONE), 10)

    def test_template_fluid_port_capability_inserts_into_return_tank_and_refuses_extract(self):
        return_tank = FakeContainer(slots=1, max_stack=8000)
        self.ports.template_fluids = TemplateReturnProviderStub(self.state.node_key, return_tank)
        fluid_port = self.state.capabilities.get("fluid_port")
        self.assertIsNotNone(fluid_port)
        self.assertTrue(fluid_port.describe()["return_tank_available"])
        inserted = fluid_port.insert("ext-in", STEAM, 1000)
        self.assertEqual(inserted.moved, 1000)
        self.assertEqual(return_tank.count_of(STEAM), 1000)
        extracted = fluid_port.extract("ext-out", STEAM, 500)
        self.assertEqual(extracted.moved, 0)
        self.assertEqual(extracted.status, TransferStatus.REFUSED)
        self.assertEqual(return_tank.count_of(STEAM), 1000)


class TestFluidPortsThroughMaster(BootstrapFixture):
    def prepare_fluid_network(self, device_id, configure_water=True):
        self.world.facing[key(3).as_key()] = "east"
        self.build_network(port_device=device_id)
        self.mount_a_disk()
        self.tank = FakeContainer(slots=1, max_stack=1000)
        self.server.ports.fluids = FluidProviderStub(key(4), self.tank)
        ref = self.ref_at(key(3))
        if configure_water:
            configured = self.submit("config", ref, "port_configure", config={
                "enabled": True, "filter_mode": "whitelist", "filter": [WATER.to_dict()]})
            self.assertEqual(configured.status, STATUS_OK)
        self.accrue_quota()
        return ref

    def test_empty_fluid_filter_follows_mode_when_switched(self):
        ref = self.prepare_fluid_network("endernet:bus_fluid_input", configure_water=False)
        vapor = ResourceKey.fluid("skybluetech:water_vapor")
        self.tank.set_slot(0, ContainerEntry(vapor, 50))
        state = self.server.ports.get_by_ref(ref)
        self.assertEqual(state.config.filter_mode, "blacklist")
        self.assertIsNone(port_blocker(state, self.server.ports.policy))
        result = self.submit("draw", ref, "port_dispatch", intent="intake")
        self.assertEqual(result.status, STATUS_OK)
        moved = result.payload["receipt"]["moved"]
        self.assertGreater(moved, 0)
        self.assertEqual(self.tank.count_of(vapor), 50 - moved)

        self.tank.set_slot(0, ContainerEntry(vapor, 50))
        configured = self.submit("switch", ref, "port_configure", config={"filter_mode": "whitelist"})
        self.assertEqual(configured.status, STATUS_OK)
        blocked = self.submit("draw-again", ref, "port_dispatch", intent="intake")
        self.assertIn(Reason.PORT_UNCONFIGURED, blocked.reason_codes())
        self.assertEqual(self.tank.count_of(vapor), 50)

    def test_output_passes_controller_admission_and_deduplicates(self):
        ref = self.prepare_fluid_network("endernet:bus_fluid_output")
        seeded = self.submit("seed", ref, "insert", key=WATER.to_dict(),
                             count=20, op_id="seed-fluid")
        self.assertEqual(seeded.status, STATUS_OK)
        result = self.submit("dispatch", ref, "port_dispatch", intent="output")
        self.assertEqual(result.status, STATUS_OK)
        moved = result.payload["receipt"]["moved"]
        self.assertGreater(moved, 0)
        self.assertEqual(self.tank.count_of(WATER), moved)
        self.submit("dispatch", ref, "port_dispatch", intent="output")
        self.assertEqual(self.tank.count_of(WATER), moved)

    def test_intake_passes_controller_admission_and_deduplicates(self):
        ref = self.prepare_fluid_network("endernet:bus_fluid_input")
        self.tank.set_slot(0, ContainerEntry(WATER, 50))
        result = self.submit("dispatch", ref, "port_dispatch", intent="intake")
        self.assertEqual(result.status, STATUS_OK)
        moved = result.payload["receipt"]["moved"]
        self.assertGreater(moved, 0)
        self.assertEqual(self.tank.count_of(WATER), 50 - moved)
        self.submit("dispatch", ref, "port_dispatch", intent="intake")
        self.assertEqual(self.tank.count_of(WATER), 50 - moved)


class TestFluidProviderLifecycle(BootstrapFixture):
    def setUp(self):
        from test_fluids import FakeRadium
        from endernet.server.adapters.compat.fluids import RadiumFluidProvider

        BootstrapFixture.setUp(self)
        self.api = FakeRadium()
        self.provider = RadiumFluidProvider(lambda: self.api)
        self.server.fluids = self.provider
        self.server.ports.fluids = self.provider
        self.target = key(4)

    def test_replacement_and_neighbor_changes_revoke_all_faces(self):
        events = (
            NormalizedEvent.place(self.target, "example:machine"),
            NormalizedEvent.remove(self.target, "example:machine"),
            NormalizedEvent.neighbor_changed(key(3), self.target),
        )
        for event in events:
            old = [self.provider.container_at(self.target, face) for face in range(6)]
            self.server.push(event)
            self.server._drain_events()
            self.assertTrue(all(not adapter.is_valid() for adapter in old))
            self.assertTrue(self.provider.container_at(self.target, 4).is_valid())

    def test_chunk_load_and_unload_revoke_old_wrappers(self):
        for event in (NormalizedEvent.chunk_loaded(self.target.chunk_key()),
                      NormalizedEvent.chunk_unloaded(self.target.chunk_key())):
            old = self.provider.container_at(self.target, 4)
            self.server.push(event)
            self.server._drain_events()
            self.assertFalse(old.is_valid())
            self.assertTrue(self.provider.container_at(self.target, 4).is_valid())

    def test_stop_and_manual_rescan_revoke_old_wrappers(self):
        old = self.provider.container_at(self.target, 4)
        self.server.reset_backfill()
        self.assertFalse(old.is_valid())
        old = self.provider.container_at(self.target, 4)
        self.server.stop()
        self.assertFalse(old.is_valid())


class TestTemplateFluidEndToEnd(BootstrapFixture):
    """Full order flow: push item + 1000 mB fluid to adjacent machine, return fluid via 8000 mB tank."""

    def test_factory_order_pushes_item_and_fluid_and_completes_from_8000mb_return_tank(self):
        self._run_order(False)

    def test_half_bucket_read_quota_can_complete_a_whole_bucket_order(self):
        self._run_order(True)

    def _run_order(self, whole_buckets):
        from test_fluids import FakeBlockEntity, FakeFluidHandler, FakeRadium
        from endernet.common.definitions import PATTERN_MODE_FACTORY
        from endernet.server.adapters.compat.fluids import (
            RadiumFluidProvider,
            TemplateFluidReturns,
        )
        from endernet.server.bootstrap import ServerBootstrap
        from endernet.server.crafting.orders import ReturnsService
        from endernet.server.crafting.orders.jobs import OrderStatus
        from endernet.server.crafting.patterns import PatternDefinition, PatternStack
        from endernet.server.crafting.terminals import encode_template_item
        from endernet.server.network import ServiceId
        from endernet.server.network.energy import EnergyPolicy

        api = FakeRadium()
        api.faces = set()
        machine_pos = key(4)
        template_pos = key(3)
        machine_fluid_handler = FakeFluidHandler(api, capacities={0: 4000.0})
        if whole_buckets:
            from unittest.mock import patch
            from endernet.server.storage.transfer import NetworkEndpoint
            probe = NetworkEndpoint.probe_supply
            insert = machine_fluid_handler.insert
            offers = []

            def limited_supply(endpoint, resource, count):
                return probe(endpoint, resource, min(count, 500) if resource == LUBRICANT else count)

            def insert_buckets(fluid_id, amount, tx, slot=None):
                offers.append(amount)
                return insert(fluid_id, (amount // 1000) * 1000, tx, slot)

            quota = patch.object(NetworkEndpoint, "probe_supply", limited_supply)
            quota.start()
            self.addCleanup(quota.stop)
            machine_fluid_handler.insert = insert_buckets
        machine_items = FakeContainer(slots=4, max_stack=64)
        template_box = FakeContainer(slots=18, max_stack=64)
        template_entity = FakeBlockEntity()

        self.world.template_block_entity = (
            lambda node_key: template_entity if node_key == template_pos else None
        )
        api.block_ids[(template_pos.dimension, template_pos.as_tuple())] = TEMPLATE_PORT_ID
        api.block_ids[(machine_pos.dimension, machine_pos.as_tuple())] = "skybluetech:metal_press"
        api.register_provider(
            api.FLUID, "skybluetech:metal_press",
            lambda dim, pos, face: machine_fluid_handler,
        )

        returns_service = ReturnsService()
        template_fluids = TemplateFluidReturns(self.world, api_getter=lambda: api)
        fluid_provider = RadiumFluidProvider(lambda: api)
        self.server.stop()
        self.server = ServerBootstrap(
            world=self.world,
            energy_policy=EnergyPolicy.dev_stand_in(),
            container_provider=self.containers,
            inventory_provider=self.inventories,
            returns_sink=returns_service,
            fluid_provider=fluid_provider,
            template_fluid_returns=template_fluids,
        )
        self.server.start(bind_engine=False)
        self.assertTrue(template_fluids.discover())

        # Build network with controller + driver + processor + memory slot + bus_template_io.
        self.build_network(port_device=TEMPLATE_PORT_ID)
        # Put a factory pattern in slot 0 of bus_template_io:
        # 1 iron_ingot + 1000 mB lubricant -> 1000 mB steam.
        pattern = PatternDefinition(
            PATTERN_MODE_FACTORY,
            inputs=(
                PatternStack(IRON_INGOT, 1),
                PatternStack(LUBRICANT, 1000),
            ),
            outputs=(PatternStack(STEAM, 1000),),
        )
        pattern_key, _ = encode_template_item(pattern)
        template_box.set_slot(0, ContainerEntry(pattern_key, 1))
        self.containers.boxes[template_pos.as_key()] = template_box
        self.containers.boxes[machine_pos.as_key()] = machine_items

        # Wire parallel processor + memory slot directly onto the baseband at y=63.
        self.place(key(1, 63), "endernet:parallel_processor_connector")
        self.place(key(1, 62), "endernet:parallel_processor")
        self.place(key(2, 63), "endernet:memory_slot")
        mem_box = FakeContainer(slots=1, max_stack=1)
        mem_box.set_slot(0, ContainerEntry(ResourceKey.item("endernet:memory_64k"), 1))
        self.containers.boxes[key(2, 63).as_key()] = mem_box
        self.mount_a_disk()
        self.server.patterns.mark_dirty(template_pos)
        self.server.memory_slots.mark_dirty(key(2, 63))
        for _ in range(10):
            self.server.clock.advance(1)
            self.server.tick()

        ref = self.ref_at(template_pos)
        self.accrue_quota()
        self.assertEqual(
            self.submit("seed-iron", ref, "insert", key=IRON_INGOT.to_dict(),
                        count=1, op_id="seed-iron").status,
            STATUS_OK,
        )
        self.assertEqual(
            self.submit("seed-lub", ref, "insert", key=LUBRICANT.to_dict(),
                        count=1000, op_id="seed-lub").status,
            STATUS_OK,
        )
        self.accrue_quota()

        # Submit order for 1000 mB steam via master controller.
        runtime = self.server.runtimes.runtime_of(template_pos)
        self.assertIsNotNone(runtime)
        order_cmd = DeviceCommand(
            "order-steam-1",
            CommandKind.ORDER,
            CommandSource("player-1", ref, template_pos.dimension, distance_ok=True),
            payload={
                "action": "submit",
                "target": STEAM.to_dict(),
                "amount": 1000,
            },
            topology_version=runtime.topology.version,
            device_ref=ref,
        )
        submitted = runtime.master.submit(order_cmd)
        self.assertEqual(submitted.status, STATUS_OK)
        order_id = submitted.payload["order_id"]

        # Tick until both iron_ingot (1) and lubricant (1000 mB) are pushed into machine!
        for _ in range(30):
            self.server.clock.advance(1)
            self.server.tick()
        self.assertEqual(machine_items.count_of(IRON_INGOT), 1)
        self.assertEqual(machine_fluid_handler.get_resource(0), "skybluetech:lubricant")
        self.assertEqual(machine_fluid_handler.get_amount(0), 1000.0)

        # Now the external machine pushes 1000 mB steam into bus_template_io's 8000 mB return tank
        # via the public transferlib API!
        return_port = api.query(
            api.FLUID, template_pos.dimension, template_pos.as_tuple(), face=5
        )
        self.assertIsNotNone(return_port)
        with api.open_transaction() as tx:
            self.assertEqual(return_port.insert("skybluetech:steam", 1000, tx), 1000)
            tx.commit()

        # Tick so bus_template_io wakes, drains steam into network (ORIGIN_EXTERNAL),
        # ReturnsService allocates it, and the factory order completes!
        for _ in range(25):
            self.server.clock.advance(1)
            self.server.tick()

        factory = runtime.services.get(ServiceId.FACTORY)
        storage = runtime.services.get(ServiceId.STORAGE)
        order = factory.orders.get(order_id)
        self.assertEqual(order.status, OrderStatus.COMPLETED)
        self.assertEqual(return_port.get_amount(0), 0.0)
        self.assertEqual(storage.query(STEAM)["stored"], 1000)
        if whole_buckets:
            self.assertIn(500, offers)
            self.assertIn(1000, offers)
            self.assertEqual(storage.query(LUBRICANT)["stored"], 0)
            self.assertEqual(self.server.ports.get(template_pos).buffer.total_of(LUBRICANT), 0)
