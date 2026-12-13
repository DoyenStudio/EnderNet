# coding=utf-8
"""槽位模块显示（2026-11-05）：协议、服务端追踪器、客户端写变量、生成的资源。

被测的是**规则与接线**，不是引擎：总线、事件基类、变量写入口都是替身。
真机上要另外核对的几条（实体与方块几何能否并存、朝向正负号、物品栏图标）
写在 `common/channels/slot_display.py` 与交付说明里，这里测不出来。
"""

import io
import json
import os
import sys
import unittest

import testsupport  # noqa: F401  设置 sys.path

from endernet.common.definitions import DefinitionSet
from endernet.common.identity import NodeKey
from endernet.common.channels.slot_display import (
    DISK,
    DISK_STATES,
    DISK_STATE_FULL,
    DISK_STATE_NORMAL,
    DISK_STATE_STRIDE,
    DISK_STATE_SUFFIXES,
    DISK_STATE_WARN,
    DISPLAY_DEVICES,
    EMPTY,
    FACING_VARIABLE,
    FACING_YAW,
    FIRST_MODEL,
    MAX_BATCH_REQUEST_SIZE,
    MEMORY,
    UNKNOWN,
    batch_request_payload,
    batch_update_payload,
    build_event_classes,
    decode_disk_slot_value,
    disk_slot_value,
    model_items,
    model_value,
    parse_request,
    parse_requests,
    parse_update,
    parse_updates,
    request_payload,
    slot_count,
    slot_variable,
    update_payload,
)
from endernet.client.channels.slot_display import (
    REQUEST_BATCH_DELAY,
    REQUEST_BATCH_INTERVAL,
    SlotDisplayClient,
    SlotDisplayRequestPool,
)
from endernet.server.adapters.channels.slot_display import (
    MIN_REQUEST_INTERVAL,
    SlotDisplayRequests,
)
from endernet.server.devices.slot_display import SlotDisplayTracker

REPO = testsupport.REPO_ROOT
RP_ROOT = os.path.join(REPO, "endernet_rp")
DRIVER = "endernet:storage_driver"
MEMORY_SLOT = "endernet:memory_slot"


def read_json(path):
    with io.open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def _scripts_module(name):
    scripts = os.path.join(REPO, "scripts")
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    return __import__(name)


# -- 替身 ------------------------------------------------------------------


class FakeEvents(object):
    """假的 `tooldelta.events`：C2S 的 `send()` 与 S2C 的 `send/sendAll` 都只记账。"""

    def __init__(self):
        self.to_server = []
        self.to_client = []
        self.broadcast = []
        events = self

        class CustomC2SEvent(object):
            def send(self):
                events.to_server.append(self.marshal())

        class CustomS2CEvent(object):
            def send(self, client_id):
                events.to_client.append((client_id, self.marshal()))

            def sendAll(self):
                events.broadcast.append(self.marshal())

        self.CustomC2SEvent = CustomC2SEvent
        self.CustomS2CEvent = CustomS2CEvent


class FakeBus(object):
    def __init__(self):
        self.handlers = {}

    def ListenEvent(self, event_cls, priority, static=False):
        if static:
            raise AssertionError("绑定方法不能带 static=True（py2 挂不住 _td_static）")

        def wrapper(func):
            self.handlers.setdefault(event_cls, []).append(func)
            return func

        return wrapper

    def RemoveEventListener(self, event_cls, func, priority=0):
        self.handlers.get(event_cls, []).remove(func)

    def _dyn_unlisten(self, event_cls, func, priority=0):
        self.RemoveEventListener(event_cls, func, priority)

    def dispatch(self, event_cls, event):
        for func in list(self.handlers.get(event_cls, [])):
            func(event)


class EngineEvent(object):
    """`ModBlockEntityLoaded/RemoveClientEvent` 的形状。"""

    def __init__(self, block, x, y, z, dimension=0):
        self.blockName = block
        self.posX, self.posY, self.posZ = x, y, z
        self.dimensionId = dimension


class Ref(object):
    def __init__(self, node_key, generation=1):
        self.node_key = node_key
        self.generation = generation


class Assignment(object):
    def __init__(self, slot, medium_id):
        self.slot = slot
        self.medium_id = medium_id


class Medium(object):
    def __init__(self, model_id, indicator=None):
        self.model_id = model_id
        self._indicator = indicator

    def indicator_state(self):
        return self._indicator if self._indicator is not None else "normal"


class FakeState(object):
    def __init__(self, node_key, generation=1):
        self.ref = Ref(node_key, generation)
        self.node_key = node_key
        self.revision = 0
        #: 驱动器用
        self.assignments = []
        #: 内存槽用：slot -> 带 memory_id 的对象
        self.entries = {}

    def occupied(self):
        return list(self.assignments)


class FakeStore(object):
    def __init__(self):
        self._states = {}
        self.mediums = {}

    def add(self, state):
        self._states[state.node_key.as_key()] = state
        return state

    def remove(self, state):
        del self._states[state.node_key.as_key()]

    def states(self):
        return [self._states[key] for key in sorted(self._states)]

    def get(self, node_key):
        return self._states.get(node_key.as_key())

    def medium(self, medium_id):
        return self.mediums.get(medium_id)


class Entry(object):
    def __init__(self, memory_id):
        self.memory_id = memory_id


# -- 规则 ------------------------------------------------------------------


class TestRules(unittest.TestCase):
    def setUp(self):
        self.definitions = DefinitionSet()

    def test_value_encodes_empty_unknown_and_item_position(self):
        items = model_items(self.definitions, MEMORY)
        self.assertEqual(model_value(items, None), EMPTY)
        self.assertEqual(model_value(items, ""), EMPTY)
        self.assertEqual(model_value(items, "minecraft:dirt"), UNKNOWN)
        for index, item_id in enumerate(items):
            self.assertEqual(model_value(items, item_id), FIRST_MODEL + index)

    def test_disk_slot_value_encodes_and_decodes_states(self):
        disks = model_items(self.definitions, DISK)
        self.assertLessEqual(FIRST_MODEL + len(disks), DISK_STATE_STRIDE)
        self.assertEqual(disk_slot_value(disks, None, DISK_STATE_WARN), EMPTY)
        self.assertEqual(
            disk_slot_value(disks, None, DISK_STATE_FULL, allow_unknown=True),
            UNKNOWN + DISK_STATE_FULL * DISK_STATE_STRIDE,
        )
        for state in DISK_STATES:
            val = disk_slot_value(disks, disks[2], state)
            self.assertEqual(decode_disk_slot_value(val), (FIRST_MODEL + 2, state))
        self.assertEqual(decode_disk_slot_value(EMPTY), (EMPTY, DISK_STATE_NORMAL))

    def test_item_tables_are_the_definition_tables(self):
        self.assertEqual(model_items(self.definitions, DISK), tuple(self.definitions.item_mediums))
        self.assertEqual(model_items(self.definitions, MEMORY), tuple(self.definitions.item_memories))

    def test_slot_counts_follow_the_container_sizes(self):
        gen_blocks = _scripts_module("gen_blocks")
        for device_id, (kind, _entity) in DISPLAY_DEVICES.items():
            self.assertEqual(slot_count(kind), gen_blocks.container_size_of(device_id), device_id)

    def test_entity_yaw_matches_the_block_rotation(self):
        """2026-12-13 真机实测确认：实体骨骼 Y 轴旋转正负号与方块 `minecraft:transformation`
        相反，故 `east`/`west` 须取 `FACING_ROTATIONS` 的相反数，`north`/`south` 同值。"""
        gen_blocks = _scripts_module("gen_blocks")
        expected = dict(
            (facing, -angle if facing in ("east", "west") else angle)
            for facing, angle in gen_blocks.FACING_ROTATIONS
        )
        self.assertEqual(FACING_YAW, expected)

    def test_variable_names_fit_the_engine_limit(self):
        """`SetBlockEntityMolangValue`：以 `variable.` 开头，且不超过两个点。"""
        for name in [FACING_VARIABLE] + [slot_variable(i) for i in range(10)]:
            self.assertTrue(name.startswith("variable."), name)
            self.assertLessEqual(name.count("."), 2, name)


class TestPayloads(unittest.TestCase):
    def test_update_round_trip(self):
        node_key = NodeKey(0, -12, 64, 7)
        payload = update_payload(node_key, "east", (0, 2, 1) + (0,) * 7)
        self.assertEqual(parse_update(payload), (node_key, "east", (0, 2, 1) + (0,) * 7))

    def test_update_is_strict(self):
        good = update_payload(NodeKey(0, 1, 2, 3), "north", (0,) * 10)
        for broken in (
            dict(good, extra=1),
            dict((k, v) for k, v in good.items() if k != "facing"),
            dict(good, slots=[0, -1]),
            dict(good, slots=[True]),
            dict(good, pos=[1, 2]),
            dict(good, pos=[1, 2, "3"]),
            dict(good, facing=3),
        ):
            with self.assertRaises((KeyError, TypeError, ValueError)):
                parse_update(broken)

    def test_request_round_trip(self):
        node_key = NodeKey(1, 5, 70, -9)
        self.assertEqual(parse_request(request_payload(node_key)), node_key)

    def test_request_identity_comes_from_the_engine_only(self):
        request_cls, _update_cls = build_event_classes(FakeEvents())
        event = request_cls.unmarshal(dict(request_payload(NodeKey(0, 1, 2, 3)), __id__="p1"))
        self.assertEqual(event.player_id, "p1")
        self.assertNotIn("__id__", event.payload)
        self.assertEqual(parse_request(event.payload), NodeKey(0, 1, 2, 3))

    def test_batch_request_and_update_round_trip_and_limits(self):
        keys = (NodeKey(0, 1, 64, 2), NodeKey(0, 2, 64, 2))
        batch_req = batch_request_payload(keys)
        self.assertEqual(parse_requests(batch_req), keys)
        self.assertEqual(parse_requests(request_payload(keys[0])), (keys[0],))
        for broken in (
            {"requests": []},
            {"requests": "bad"},
            {"requests": [request_payload(keys[0])], "extra": 1},
            {"requests": [request_payload(NodeKey(0, i, 64, 0)) for i in range(MAX_BATCH_REQUEST_SIZE + 1)]},
        ):
            with self.assertRaises((KeyError, TypeError, ValueError)):
                parse_requests(broken)
        u1 = update_payload(keys[0], "north", (0, 2) + (0,) * 8)
        u2 = update_payload(keys[1], "", (0, 3, 0, 0, 0, 0))
        batch_upd = batch_update_payload([u1, u2])
        self.assertEqual(
            parse_updates(batch_upd),
            ((keys[0], "north", (0, 2) + (0,) * 8), (keys[1], "", (0, 3, 0, 0, 0, 0))),
        )
        self.assertEqual(parse_updates(u1), ((keys[0], "north", (0, 2) + (0,) * 8),))
        for broken in ({"updates": []}, {"updates": "bad"}, {"updates": [u1], "extra": 1}):
            with self.assertRaises((KeyError, TypeError, ValueError)):
                parse_updates(broken)


# -- 服务端 ----------------------------------------------------------------


class TrackerFixture(unittest.TestCase):
    def setUp(self):
        self.definitions = DefinitionSet()
        self.drivers = FakeStore()
        self.memories = FakeStore()
        self.sent = []
        self.facings = {}
        self.tracker = SlotDisplayTracker(
            self.definitions,
            self.drivers,
            self.memories,
            facing_of=lambda node_key: self.facings.get(node_key.as_key()),
            publish=self.sent.append,
        )
        self.disks = model_items(self.definitions, DISK)
        self.sticks = model_items(self.definitions, MEMORY)


class TestTracker(TrackerFixture):
    def test_empty_device_is_not_published(self):
        self.memories.add(FakeState(NodeKey(0, 0, 64, 0)))
        self.assertEqual(self.tracker.advance(), 0)
        self.assertEqual(self.sent, [])

    def test_publishes_once_per_change(self):
        node_key = NodeKey(0, 0, 64, 0)
        self.facings[node_key.as_key()] = "west"
        state = self.memories.add(FakeState(node_key))
        state.entries = {0: Entry(self.sticks[3]), 7: Entry(self.sticks[0])}
        state.revision = 1
        self.assertEqual(self.tracker.advance(), 1)
        expected = [EMPTY] * 10
        expected[0] = FIRST_MODEL + 3
        expected[7] = FIRST_MODEL
        self.assertEqual(self.sent, [update_payload(node_key, "west", expected)])
        # 没有新读数：不再发
        self.assertEqual(self.tracker.advance(), 0)
        # 读数版本变了但内容没变（例如同型号换了一根）：不发
        state.revision = 2
        self.assertEqual(self.tracker.advance(), 0)
        # 拔掉一根：发
        state.entries = {0: Entry(self.sticks[3])}
        state.revision = 3
        self.assertEqual(self.tracker.advance(), 1)
        self.assertEqual(self.sent[-1]["slots"][7], EMPTY)

    def test_driver_reads_the_medium_model(self):
        node_key = NodeKey(0, 3, 64, 0)
        state = self.drivers.add(FakeState(node_key))
        self.drivers.mediums = {"m1": Medium(self.disks[1])}
        state.assignments = [Assignment(2, "m1"), Assignment(9, "orphan")]
        state.revision = 1
        self.tracker.advance()
        slots = self.sent[-1]["slots"]
        self.assertEqual(slots[2], FIRST_MODEL + 1)
        # 载体记录缺失：插着，但认不出型号且不可写 -> 默认模块 + 红灯异常
        self.assertEqual(
            slots[9],
            disk_slot_value(self.disks, None, DISK_STATE_FULL, allow_unknown=True),
        )
        self.assertEqual(slots.count(EMPTY), 8)

    def test_driver_publishes_when_disk_indicator_changes_without_unplugging(self):
        """硬盘插在槽里不动、仅因存取导致正常 -> 将满(黄) -> 已满(红) -> 正常时应实时广播。"""
        node_key = NodeKey(0, 4, 64, 0)
        state = self.drivers.add(FakeState(node_key))
        medium = Medium(self.disks[0], indicator="normal")
        self.drivers.mediums = {"m1": medium}
        self.drivers.medium_change_seq = 0
        state.assignments = [Assignment(0, "m1")]
        state.revision = 1

        self.assertEqual(self.tracker.advance(), 1)
        self.assertEqual(self.sent[-1]["slots"][0], disk_slot_value(self.disks, self.disks[0], DISK_STATE_NORMAL))

        # 发生存取但状态仍是正常：重算后值不变，不应发冗余包
        self.drivers.medium_change_seq += 1
        self.assertEqual(self.tracker.advance(), 0)

        # 变为将满（黄灯）
        medium._indicator = "warn"
        self.drivers.medium_change_seq += 1
        self.assertEqual(self.tracker.advance(), 1)
        self.assertEqual(self.sent[-1]["slots"][0], disk_slot_value(self.disks, self.disks[0], DISK_STATE_WARN))

        # 空闲帧短路，不重复发送
        self.assertEqual(self.tracker.advance(), 0)

        # 变为已满（红灯）
        medium._indicator = "full"
        self.drivers.medium_change_seq += 1
        self.assertEqual(self.tracker.advance(), 1)
        self.assertEqual(self.sent[-1]["slots"][0], disk_slot_value(self.disks, self.disks[0], DISK_STATE_FULL))

        # 取出后恢复正常（天蓝灯）
        medium._indicator = "normal"
        self.drivers.medium_change_seq += 1
        self.assertEqual(self.tracker.advance(), 1)
        self.assertEqual(self.sent[-1]["slots"][0], disk_slot_value(self.disks, self.disks[0], DISK_STATE_NORMAL))

    def test_answer_does_not_swallow_the_broadcast(self):
        """单点回答**不记成已发**：否则别的已加载玩家会错过这次变化。"""
        node_key = NodeKey(0, 0, 64, 0)
        state = self.memories.add(FakeState(node_key))
        state.entries = {1: Entry(self.sticks[0])}
        state.revision = 1
        answer = self.tracker.answer(node_key)
        self.assertEqual(answer["slots"][1], FIRST_MODEL)
        self.assertEqual(self.tracker.advance(), 1)

    def test_unknown_position_gets_no_answer(self):
        self.assertIsNone(self.tracker.answer(NodeKey(0, 9, 9, 9)))
        self.assertEqual(self.tracker.stats["unknown_requests"], 1)

    def test_facing_is_read_once_and_failures_fall_back_to_north(self):
        calls = []

        def facing_of(node_key):
            calls.append(node_key)
            raise RuntimeError("engine unavailable")

        self.tracker.facing_of = facing_of
        node_key = NodeKey(0, 0, 64, 0)
        self.memories.add(FakeState(node_key))
        self.assertEqual(self.tracker.answer(node_key)["facing"], "")
        self.assertEqual(self.tracker.stats["errors"], 1)
        self.tracker.facing_of = lambda key: "south"
        self.assertEqual(self.tracker.answer(node_key)["facing"], "south")
        self.tracker.facing_of = lambda key: "east"
        self.assertEqual(self.tracker.answer(node_key)["facing"], "south", "同一代次只读一次")

    def test_new_generation_starts_over(self):
        node_key = NodeKey(0, 0, 64, 0)
        state = self.memories.add(FakeState(node_key, generation=1))
        state.entries = {0: Entry(self.sticks[0])}
        state.revision = 1
        self.tracker.advance()
        self.memories.remove(state)
        self.tracker.advance()
        self.assertEqual(self.tracker.diagnostics()["tracked"], 0)
        replaced = self.memories.add(FakeState(node_key, generation=2))
        replaced.entries = {0: Entry(self.sticks[0])}
        replaced.revision = 1
        self.assertEqual(self.tracker.advance(), 1, "换了一台方块，即使内容一样也要重发")

    def test_one_broken_device_does_not_stop_the_others(self):
        broken = self.memories.add(FakeState(NodeKey(0, 0, 64, 0)))
        broken.entries = {0: object()}
        broken.revision = 1
        good = self.memories.add(FakeState(NodeKey(0, 1, 64, 0)))
        good.entries = {0: Entry(self.sticks[0])}
        good.revision = 1
        self.assertEqual(self.tracker.advance(), 1)
        self.assertEqual(self.tracker.stats["errors"], 1)

    def test_publish_failure_is_counted_not_raised(self):
        def explode(payload):
            raise RuntimeError("send failed")

        self.tracker.publish = explode
        state = self.memories.add(FakeState(NodeKey(0, 0, 64, 0)))
        state.entries = {0: Entry(self.sticks[0])}
        state.revision = 1
        self.assertEqual(self.tracker.advance(), 0)
        self.assertEqual(self.tracker.stats["errors"], 1)

    def test_without_publisher_nothing_is_sent(self):
        self.tracker.publish = None
        state = self.memories.add(FakeState(NodeKey(0, 0, 64, 0)))
        state.entries = {0: Entry(self.sticks[0])}
        state.revision = 1
        self.assertEqual(self.tracker.advance(), 0)


class TestServerRequests(TrackerFixture):
    def test_request_is_answered_to_the_sender_only(self):
        events = FakeEvents()
        bus = FakeBus()
        service = SlotDisplayRequests(bus, events, lambda: self.tracker)
        service.start()
        node_key = NodeKey(0, 0, 64, 0)
        state = self.memories.add(FakeState(node_key))
        state.entries = {4: Entry(self.sticks[2])}
        state.revision = 1
        request = service.request.unmarshal(dict(request_payload(node_key), __id__="p7"))
        bus.dispatch(service.request, request)
        self.assertEqual(len(events.to_client), 1)
        player, payload = events.to_client[0]
        self.assertEqual(player, "p7")
        self.assertEqual(payload["slots"][4], FIRST_MODEL + 2)
        self.assertEqual(events.broadcast, [])
        # 坏包与不认识的位置都安静地丢掉
        bus.dispatch(service.request, service.request.unmarshal({"pos": [1], "__id__": "p7"}))
        bus.dispatch(service.request, service.request.unmarshal(
            dict(request_payload(NodeKey(0, 50, 50, 50)), __id__="p7")))
        self.assertEqual(len(events.to_client), 1)
        self.assertEqual(service.stats["rejected"], 1)
        self.assertEqual(service.stats["unknown"], 1)
        service.stop()
        self.assertEqual(bus.handlers[service.request], [])


class TestBootstrapWiring(unittest.TestCase):
    def test_bootstrap_owns_a_tracker_and_reports_it(self):
        from endernet.server.bootstrap import ServerBootstrap
        from test_bootstrap import FakeWorld

        sent = []
        server = ServerBootstrap(world=FakeWorld(), on_slot_display=sent.append)
        self.assertIs(server.slot_displays.drivers, server.drivers)
        self.assertIs(server.slot_displays.memory_slots, server.memory_slots)
        self.assertIs(server.slot_displays.publish.__self__, sent)
        server.start(bind_engine=False)
        try:
            self.assertIn("slot_displays", server.diagnostics())
            self.assertEqual(server.tick()["slot_displays"], 0)
        finally:
            server.stop()
        self.assertEqual(sent, [])


    def test_bootstrap_wiring_broadcasts_disk_led_changes_on_transfer(self):
        """端到端接线：驱动器插盘后经 StorageDriverProvider 写入达到种类满 / 容量满时自动广播黄 / 红灯。"""
        from endernet.common.resources.key import ResourceKey
        from endernet.server.bootstrap import ServerBootstrap
        from endernet.server.runtime.events import NormalizedEvent
        from endernet.server.storage.medium import MediumPolicy, TransferBudget
        from test_bootstrap import FakeWorld

        sent = []
        containers = testsupport.FakeSlotContainerProvider()
        server = ServerBootstrap(
            world=FakeWorld(),
            container_provider=containers,
            on_slot_display=sent.append,
            medium_policy=MediumPolicy(frames_per_second=1, bucket_seconds=10 ** 6),
        )
        server.start(bind_engine=False)
        try:
            nk = NodeKey(0, 2, 64, 0)
            server.push(NormalizedEvent.place(nk, DRIVER))
            server.tick()
            record = server.registry.get(nk)
            state = server.drivers.get_by_ref(record.ref)
            tape_id = "endernet:singleside_tape"
            medium, _, _ = server.drivers.create_medium(tape_id)
            ok, _, _ = server.drivers.place_medium(state, 1, medium.medium_id)
            self.assertTrue(ok)
            server.tick()
            disks = model_items(server.definitions, DISK)
            self.assertEqual(sent[-1]["slots"][1], disk_slot_value(disks, tape_id, DISK_STATE_NORMAL))

            provider = state.provider
            budget = TransferBudget(now_tick=10 ** 7)
            for idx in range(12):
                receipt = provider.write(medium.medium_id, ResourceKey.item("minecraft:t_%d" % idx), 1, budget)
                self.assertEqual(receipt.moved, 1)
            server.tick()
            self.assertEqual(sent[-1]["slots"][1], disk_slot_value(disks, tape_id, DISK_STATE_WARN))

            rem = medium.remaining_capacity_units()
            receipt = provider.write(medium.medium_id, ResourceKey.item("minecraft:t_11"), rem, budget)
            self.assertEqual(receipt.moved, rem)
            server.tick()
            self.assertEqual(sent[-1]["slots"][1], disk_slot_value(disks, tape_id, DISK_STATE_FULL))

            receipt = provider.read(medium.medium_id, ResourceKey.item("minecraft:t_11"), rem + 1, budget)
            self.assertEqual(receipt.moved, rem + 1)
            server.tick()
            self.assertEqual(sent[-1]["slots"][1], disk_slot_value(disks, tape_id, DISK_STATE_NORMAL))
        finally:
            server.stop()


# -- 客户端 ----------------------------------------------------------------


class Loaded(object):
    pass


class Removed(object):
    pass


class TestClient(unittest.TestCase):
    def setUp(self):
        self.events = FakeEvents()
        self.bus = FakeBus()
        self.writes = []
        self.result = True
        self.client = SlotDisplayClient(self.bus, self.events, Loaded, Removed, self.set_variable)
        self.client.start()

    def set_variable(self, pos, name, value):
        self.writes.append((pos, name, value))
        return self.result

    def load(self, block=DRIVER, x=1, y=64, z=2):
        self.bus.dispatch(Loaded, EngineEvent(block, x, y, z))

    def push(self, payload):
        self.bus.dispatch(self.client.update, self.client.update.unmarshal(payload))

    def test_loading_a_display_block_requests_its_reading(self):
        self.load()
        self.assertEqual(self.events.to_server, [request_payload(NodeKey(0, 1, 64, 2))])

    def test_other_blocks_are_ignored(self):
        self.load(block="endernet:network_baseband_8")
        self.assertEqual(self.events.to_server, [])

    def test_reading_is_written_into_molang_variables(self):
        self.load()
        slots = [EMPTY] * 10
        slots[3] = FIRST_MODEL
        self.push(update_payload(NodeKey(0, 1, 64, 2), "east", slots))
        written = dict((name, value) for _pos, name, value in self.writes)
        self.assertEqual(written[FACING_VARIABLE], float(FACING_YAW["east"]))
        self.assertEqual(written[slot_variable(3)], float(FIRST_MODEL))
        self.assertEqual(len(written), 11)
        self.assertTrue(all(pos == (1, 64, 2) for pos, _n, _v in self.writes))
        self.assertTrue(all(isinstance(value, float) for _p, _n, value in self.writes))

    def test_readings_for_unloaded_positions_are_dropped(self):
        self.push(update_payload(NodeKey(0, 1, 64, 2), "north", [EMPTY] * 10))
        self.assertEqual(self.writes, [])
        self.load()
        self.bus.dispatch(Removed, EngineEvent(DRIVER, 1, 64, 2))
        self.push(update_payload(NodeKey(0, 1, 64, 2), "north", [EMPTY] * 10))
        self.assertEqual(self.writes, [])
        self.assertEqual(self.client.stats["ignored"], 2)

    def test_bad_payload_never_raises(self):
        self.load()
        self.push({"pos": "nope"})
        self.assertEqual(self.client.stats["rejected"], 1)
        self.assertEqual(self.writes, [])

    def test_failed_writes_are_counted(self):
        self.result = False
        self.load()
        self.push(update_payload(NodeKey(0, 1, 64, 2), "north", [EMPTY] * 10))
        self.assertEqual(self.client.stats["set_failures"], 11)

    def test_stop_unlistens_everything(self):
        self.client.stop()
        self.assertTrue(all(handlers == [] for handlers in self.bus.handlers.values()))


class _FakeTimerScheduler(object):
    """可控虚拟时钟与定时器，离线精确验证 0.1s 延迟与 0.1s 间隔调度。"""

    def __init__(self, start=100.0):
        self.now = float(start)
        self._next_id = 1
        self.timers = {}  # id -> (due, callback)
        self.scheduled_delays = []
        self.cancelled = []

    def clock(self):
        return self.now

    def schedule(self, delay, callback):
        handle = self._next_id
        self._next_id += 1
        self.scheduled_delays.append(delay)
        self.timers[handle] = (self.now + float(delay), callback)
        return handle

    def cancel(self, handle):
        if handle in self.timers:
            self.cancelled.append(handle)
            self.timers.pop(handle, None)

    def advance(self, seconds):
        target = self.now + float(seconds)
        while True:
            ready = [(due, hid, cb) for hid, (due, cb) in self.timers.items() if due <= target + 1e-9]
            if not ready:
                break
            ready.sort(key=lambda item: (item[0], item[1]))
            due, hid, cb = ready[0]
            self.timers.pop(hid, None)
            if due > self.now:
                self.now = due
            cb()
        self.now = target


class TestClientRequestPool(TrackerFixture):
    def test_delay_coalesces_requests_and_respects_interval(self):
        sched = _FakeTimerScheduler(start=10.0)
        sent = []
        pool = SlotDisplayRequestPool(
            send_batch=lambda batch: sent.append((round(sched.now, 4), list(batch))),
            delay=REQUEST_BATCH_DELAY,
            interval=REQUEST_BATCH_INTERVAL,
            max_batch=3,
            schedule=sched.schedule,
            cancel_timer=sched.cancel,
            clock=sched.clock,
        )
        k1 = NodeKey(0, 1, 64, 0)
        k2 = NodeKey(0, 2, 64, 0)
        k3 = NodeKey(0, 3, 64, 0)
        k4 = NodeKey(0, 4, 64, 0)
        pool.enqueue(k1)
        sched.advance(0.03)
        pool.enqueue(k2)
        pool.enqueue(k2)  # 重复入池应去重
        sched.advance(0.02)
        pool.enqueue(k3)
        pool.enqueue(k4)
        self.assertEqual(sent, [], "未满 0.1s 延迟前不应发送")
        sched.advance(0.05)  # 总计 0.10s：发出第一批（最多 3 个）
        self.assertEqual(len(sent), 1)
        self.assertAlmostEqual(sent[0][0], 10.1, places=4)
        self.assertEqual(sent[0][1], [k1, k2, k3])
        self.assertEqual(pool.stats["deduplicated"], 1)
        # 剩余 k4 在下一个 0.1s 间隔后发送
        sched.advance(0.09)
        self.assertEqual(len(sent), 1)
        sched.advance(0.01)
        self.assertEqual(len(sent), 2)
        self.assertAlmostEqual(sent[1][0], 10.2, places=4)
        self.assertEqual(sent[1][1], [k4])

    def test_cancel_and_clear_suppress_stale_timers(self):
        sched = _FakeTimerScheduler(start=20.0)
        sent = []
        pool = SlotDisplayRequestPool(
            send_batch=sent.append,
            schedule=sched.schedule,
            cancel_timer=sched.cancel,
            clock=sched.clock,
        )
        k1 = NodeKey(0, 1, 64, 0)
        pool.enqueue(k1)
        self.assertTrue(pool.cancel_key(k1.as_key()))
        sched.advance(0.5)
        self.assertEqual(sent, [])
        self.assertEqual(pool.stats["cancelled"], 1)
        # 即使外部定时回调未被取消器拦截，clear 后旧代次也必须静默忽略
        stale_callbacks = []
        pool2 = SlotDisplayRequestPool(
            send_batch=sent.append,
            schedule=lambda _d, cb: stale_callbacks.append(cb) or None,
            clock=sched.clock,
        )
        pool2.enqueue(k1)
        pool2.clear()
        for cb in stale_callbacks:
            cb()
        self.assertEqual(sent, [])

    def test_rejoin_burst_passes_50ms_server_rate_limit_without_dropping_panels(self):
        """回归测试：重进游戏同帧加载大量空光缆 + 多个终端面板 + 驱动器，
        服务端保持 50ms 限流，经客户端 0.1s 调度池合批后全部正常渲染且零丢包。"""
        sched = _FakeTimerScheduler(start=50.0)
        events = FakeEvents()
        bus = FakeBus()
        writes = []
        # 构造 3 格挂有终端面板的光缆 + 5 格空光缆 + 1 台内存槽
        panel_values = {
            NodeKey(0, 1, 64, 0).as_key(): (0, 0, 3, 0, 0, 0),
            NodeKey(0, 2, 64, 0).as_key(): (0, 0, 4, 0, 0, 0),
            NodeKey(0, 3, 64, 0).as_key(): (0, 0, 5, 0, 0, 0),
        }
        empty_cables = set(NodeKey(0, x, 64, 0).as_key() for x in range(10, 15))

        def panels_of(nk):
            if nk.as_key() in panel_values:
                return panel_values[nk.as_key()]
            if nk.as_key() in empty_cables:
                return (0, 0, 0, 0, 0, 0)
            return None

        self.tracker.panels = panels_of
        mem_key = NodeKey(0, 20, 64, 0)
        mem_state = self.memories.add(FakeState(mem_key))
        mem_state.entries = {0: Entry(self.sticks[0])}
        mem_state.revision = 1
        self.facings[mem_key.as_key()] = "east"

        server_srv = SlotDisplayRequests(
            bus, events, lambda: self.tracker,
            player_dim=lambda _p: 0,
            player_pos=lambda _p: (5.0, 64.0, 0.0),
            max_distance=128.0,
            min_interval=MIN_REQUEST_INTERVAL,
            clock=sched.clock,
        )
        server_srv.start()
        pool = SlotDisplayRequestPool(
            delay=REQUEST_BATCH_DELAY,
            interval=REQUEST_BATCH_INTERVAL,
            max_batch=4,  # 故意设小以验证多批 0.1s 间隔发送同样不会触发 50ms 限流
            schedule=sched.schedule,
            cancel_timer=sched.cancel,
            clock=sched.clock,
        )
        client = SlotDisplayClient(
            bus, events, Loaded, Removed,
            lambda pos, name, value: writes.append((pos, name, value)) or True,
            request_pool=pool,
        )
        client.start()

        # 模拟重进游戏瞬间：空光缆先于面板光缆触发加载事件
        for x in range(10, 15):
            bus.dispatch(Loaded, EngineEvent("endernet:ender_glass_cable", x, 64, 0))
        for x in (1, 2, 3):
            bus.dispatch(Loaded, EngineEvent("endernet:ender_glass_cable", x, 64, 0))
        bus.dispatch(Loaded, EngineEvent(MEMORY_SLOT, 20, 64, 0))

        self.assertEqual(events.to_server, [], "入池后应等待 0.1s 再发送")

        # 逐步推进虚拟时间，把客户端发出的每批请求投递到服务端并把回包投递回客户端
        for _step in range(4):
            before = len(events.to_server)
            sched.advance(0.1)
            for raw_req in events.to_server[before:]:
                ev = server_srv.request.unmarshal(dict(raw_req, __id__="p1"))
                bus.dispatch(server_srv.request, ev)
            while events.to_client:
                _pid, raw_upd = events.to_client.pop(0)
                bus.dispatch(client.update, client.update.unmarshal(raw_upd))

        # 服务端 50ms 限流仍生效，但经 0.1s 调度池发送全程零限流
        self.assertEqual(server_srv.stats["throttled"], 0)
        self.assertEqual(server_srv.stats["answered"], 4)
        self.assertEqual(pool.stats["batches_sent"], 3)
        by_pos = {}
        for pos, name, value in writes:
            by_pos.setdefault(pos, {})[name] = value
        self.assertEqual(by_pos[(1, 64, 0)]["variable.p2"], 3.0)
        self.assertEqual(by_pos[(2, 64, 0)]["variable.p2"], 4.0)
        self.assertEqual(by_pos[(3, 64, 0)]["variable.p2"], 5.0)
        self.assertEqual(by_pos[(20, 64, 0)][slot_variable(0)], float(FIRST_MODEL))
        self.assertEqual(by_pos[(20, 64, 0)][FACING_VARIABLE], float(FACING_YAW["east"]))

        # 验证服务端 50ms 限流本身仍保持启用（直接短间隔连发会被拦）
        bus.dispatch(
            server_srv.request,
            server_srv.request.unmarshal(dict(request_payload(NodeKey(0, 1, 64, 0)), __id__="p1")),
        )
        bus.dispatch(
            server_srv.request,
            server_srv.request.unmarshal(dict(request_payload(NodeKey(0, 2, 64, 0)), __id__="p1")),
        )
        self.assertEqual(server_srv.stats["throttled"], 1)

        client.stop()
        server_srv.stop()


# -- 生成的资源 ------------------------------------------------------------


def molang_true(expression, variables):
    """只认生成器写出的那几种形状：`variable.sN OP K` 用 ` && ` 连起来。"""
    ops = {
        ">=": lambda a, b: a >= b,
        "<": lambda a, b: a < b,
        "==": lambda a, b: a == b,
        "!=": lambda a, b: a != b,
    }
    for term in expression.split(" && "):
        name, op, value = term.split(" ")
        if not ops[op](variables.get(name, 0), float(value)):
            return False
    return True


class TestSlotModelAssets(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.gen = _scripts_module("gen_slot_models")
        cls.definitions = DefinitionSet()
        cls.blocks_json = read_json(os.path.join(RP_ROOT, "blocks.json"))
        cls.controllers = read_json(cls.gen.CONTROLLER_FILE)["render_controllers"]

    def test_generated_files_are_up_to_date(self):
        stale = [path for path, payload in self.gen.outputs(self.definitions)
                 if not self.gen.same_content(path, payload)]
        self.assertEqual(stale, [], "请运行 python scripts/gen_slot_models.py")

    def test_blocks_json_points_at_the_entities(self):
        for device_id, (_kind, entity_id) in DISPLAY_DEVICES.items():
            client_entity = self.blocks_json[device_id]["client_entity"]
            self.assertEqual(client_entity["identifier"], entity_id)
            self.assertFalse(client_entity["hand_model_use_client_entity"])
            entity = read_json(self.gen.entity_file(device_id))["minecraft:client_entity"]["description"]
            self.assertEqual(entity["identifier"], entity_id)

    def test_entity_references_resolve(self):
        animation = read_json(self.gen.ANIMATION_FILE)["animations"]
        for device_id in DISPLAY_DEVICES:
            entity = read_json(self.gen.entity_file(device_id))["minecraft:client_entity"]["description"]
            geometry = read_json(self.gen.geometry_file(device_id))["minecraft:geometry"][0]
            self.assertEqual(entity["geometry"]["default"], geometry["description"]["identifier"])
            for controller in entity["render_controllers"]:
                self.assertIn(controller, self.controllers)
            for animation_id in entity["animations"].values():
                self.assertIn(animation_id, animation)
            texture = os.path.join(RP_ROOT, *(entity["textures"]["default"] + ".png").split("/"))
            self.assertTrue(os.path.isfile(texture), texture)
            size = testsupport_png_size(texture)
            self.assertEqual(
                size,
                (geometry["description"]["texture_width"], geometry["description"]["texture_height"]),
            )

    def test_every_variable_is_initialised(self):
        """`SetBlockEntityMolangValue` 只能写 entity.json 里初始化过的变量。"""
        for device_id, (kind, _entity) in DISPLAY_DEVICES.items():
            entity = read_json(self.gen.entity_file(device_id))["minecraft:client_entity"]["description"]
            declared = set(line.split(" = ")[0] for line in entity["scripts"]["initialize"])
            expected = set([FACING_VARIABLE] + [slot_variable(i) for i in range(slot_count(kind))])
            self.assertEqual(declared, expected, device_id)

    def test_each_slot_shows_exactly_the_right_module(self):
        """把每种取值代进渲染控制器：空槽一根都不显示，其余恰好一根，
        有专属模型的型号显示专属骨骼，其余显示默认模块；驱动器同时校验正常/黄/红三种状态。"""
        for device_id, (kind, _entity) in DISPLAY_DEVICES.items():
            items = model_items(self.definitions, kind)
            geometry = read_json(self.gen.geometry_file(device_id))["minecraft:geometry"][0]
            bones = set(bone["name"] for bone in geometry["bones"])
            rules = {}
            for entry in self.controllers[self.gen.controller_id(device_id)]["part_visibility"]:
                rules.update(entry)
            self.assertTrue(set(rules) <= bones, device_id)
            names = set(bone.split("_", 1)[1] for bone in rules)
            states = DISK_STATES if kind == DISK else (DISK_STATE_NORMAL,)
            for slot in range(slot_count(kind)):
                # 空槽
                shown_empty = [
                    bone for bone, expression in rules.items()
                    if bone.startswith("s%d_" % slot)
                    and molang_true(expression, {slot_variable(slot): float(EMPTY)})
                ]
                self.assertEqual(shown_empty, [], (device_id, slot))
                for state in states:
                    offset = state * DISK_STATE_STRIDE
                    suffix = DISK_STATE_SUFFIXES[state]
                    for base in range(UNKNOWN, len(items) + FIRST_MODEL):
                        value = base + offset
                        variables = {slot_variable(slot): float(value)}
                        shown = [
                            bone for bone, expression in rules.items()
                            if bone.startswith("s%d_" % slot) and molang_true(expression, variables)
                        ]
                        if base >= FIRST_MODEL:
                            name = items[base - FIRST_MODEL].split(":", 1)[1]
                            candidate = name + suffix
                            expected = candidate if candidate in names else ("default" + suffix)
                        else:
                            expected = "default" + suffix
                        self.assertEqual(
                            shown,
                            ["s%d_%s" % (slot, expected)],
                            (device_id, slot, state, value),
                        )

    def test_disk_atlas_recolors_led_pixels_only(self):
        """图集里硬盘的 _warn / _full 切片只替换天蓝指示灯像素，外壳与金色触点保持不变。"""
        png_mod = _scripts_module("_png")
        atlas = png_mod.read_png(self.gen.atlas_file())
        src = png_mod.read_png(os.path.join(self.gen.SOURCE_TEX_DIR, DISK, "default.png"))
        h = len(src)
        w = len(src[0])
        led_coords = set([(1, 0), (4, 6), (4, 7)])
        for state, expected_bright, expected_dark in (
            (DISK_STATE_WARN, (255, 210, 63, 255), (143, 103, 20, 255)),
            (DISK_STATE_FULL, (255, 77, 77, 255), (140, 27, 27, 255)),
        ):
            y0 = state * h
            self.assertEqual(atlas[y0 + 0][1], expected_bright)
            self.assertEqual(atlas[y0 + 6][4], expected_bright)
            self.assertEqual(atlas[y0 + 7][4], expected_dark)
            for y in range(h):
                for x in range(w):
                    if (x, y) not in led_coords:
                        self.assertEqual(atlas[y0 + y][x], src[y][x], (state, x, y))

    def test_modules_sit_inside_the_block(self):
        """方块实体模型的原点在方块**角点**：这一格在文件坐标里是 x -16..0、z 0..16
        （照 SkyblueTech 挖掘机）。按中心原点写会整体偏出半格——2026-11-06 真机
        「插了东西看不见」就是这个。朝向旋转绕方块中心。"""
        for device_id in DISPLAY_DEVICES:
            geometry = read_json(self.gen.geometry_file(device_id))["minecraft:geometry"][0]
            root = [bone for bone in geometry["bones"] if bone["name"] == "root"][0]
            self.assertEqual(root["pivot"], [-8, 8, 8], device_id)
            for bone in geometry["bones"]:
                for cube in bone.get("cubes", []):
                    for axis, (low, high) in enumerate(((-16, 0), (0, 16), (0, 16))):
                        self.assertGreaterEqual(cube["origin"][axis], low, (device_id, bone["name"]))
                        self.assertLessEqual(
                            cube["origin"][axis] + cube["size"][axis], high, (device_id, bone["name"])
                        )

    def test_probe_mode_shows_every_slot_without_the_server(self):
        """`--probe`：实体初始变量全是 1（默认模块），不依赖消息链路；正常版全是 0。"""
        for probe, expected in ((True, UNKNOWN), (False, EMPTY)):
            for device_id, (kind, _entity) in DISPLAY_DEVICES.items():
                entity = self.gen.build_entity(device_id, kind, probe)
                lines = entity["minecraft:client_entity"]["description"]["scripts"]["initialize"]
                values = dict(line.rstrip(";").split(" = ") for line in lines)
                self.assertEqual(values.pop(FACING_VARIABLE), "0")
                self.assertEqual(set(values.values()), {str(expected)}, (device_id, probe))

    def test_every_kind_has_a_default_module(self):
        for kind in (DISK, MEMORY):
            names = self.gen.module_names(kind, model_items(self.definitions, kind))
            self.assertEqual(names[0], "default", kind)

    def test_memory_slot_is_a_half_height_model(self):
        components = read_json(
            os.path.join(REPO, "endernet_bp", "blocks", "endernet_memory_slot.json")
        )["minecraft:block"]["components"]
        box = {"origin": [-8, 0, -8], "size": [16, 8, 16]}
        self.assertEqual(components["minecraft:collision_box"], box)
        self.assertEqual(components["minecraft:selection_box"], box)
        self.assertEqual(components["minecraft:geometry"], {"identifier": "geometry.endernet.memory_slot"})

    def test_display_blocks_render_their_own_geometry_as_item(self):
        """不写 `item_visual`：它不吃朝向旋转，加过一版图标就背面朝外（2026-11-06），
        用户判定转 180° 的物品几何体多余、删掉。物品栏直接用方块几何体。"""
        for device_id in DISPLAY_DEVICES:
            components = read_json(
                os.path.join(REPO, "endernet_bp", "blocks", device_id.replace(":", "_") + ".json")
            )["minecraft:block"]["components"]
            self.assertNotIn("minecraft:item_visual", components, device_id)


class TestSpecificModules(unittest.TestCase):
    """有专属模型的型号显示专属骨骼（仓库里暂时只有默认模块，这条路径靠临时源走一遍）。"""

    def setUp(self):
        import shutil
        import tempfile

        self.gen = _scripts_module("gen_slot_models")
        self.definitions = DefinitionSet()
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root)
        geo_dir = os.path.join(self.root, "geo")
        tex_dir = os.path.join(self.root, "tex")
        for kind in (DISK, MEMORY):
            os.makedirs(os.path.join(geo_dir, kind))
            os.makedirs(os.path.join(tex_dir, kind))
            shutil.copy(os.path.join(self.gen.SOURCE_GEO_DIR, kind, "default.geo.json"),
                        os.path.join(geo_dir, kind, "default.geo.json"))
            shutil.copy(os.path.join(self.gen.SOURCE_TEX_DIR, kind, "default.png"),
                        os.path.join(tex_dir, kind, "default.png"))
        self.special = model_items(self.definitions, MEMORY)[4]
        name = self.special.split(":", 1)[1]
        shutil.copy(os.path.join(geo_dir, MEMORY, "default.geo.json"),
                    os.path.join(geo_dir, MEMORY, name + ".geo.json"))
        shutil.copy(os.path.join(tex_dir, MEMORY, "default.png"),
                    os.path.join(tex_dir, MEMORY, name + ".png"))
        self.name = name
        self.saved = (self.gen.SOURCE_GEO_DIR, self.gen.SOURCE_TEX_DIR)
        self.gen.SOURCE_GEO_DIR, self.gen.SOURCE_TEX_DIR = geo_dir, tex_dir

    def tearDown(self):
        self.gen.SOURCE_GEO_DIR, self.gen.SOURCE_TEX_DIR = self.saved

    def test_specific_module_takes_over_its_item_only(self):
        modules = self.gen.load_modules(self.definitions)
        self.assertEqual([m.name for m in modules[MEMORY]], ["default", self.name])
        atlas = self.gen.build_atlas(modules)
        expected_height = (
            sum(m.height * len(DISK_STATES) for m in modules[DISK])
            + sum(m.height for m in modules[MEMORY])
        )
        self.assertEqual(len(atlas), expected_height)
        rules = {}
        for entry in self.gen.build_controllers(self.definitions, modules)[
                "render_controllers"][self.gen.controller_id(MEMORY_SLOT)]["part_visibility"]:
            rules.update(entry)
        special_value = FIRST_MODEL + 4
        for value, expected in ((special_value, "s2_" + self.name), (FIRST_MODEL, "s2_default"),
                                (UNKNOWN, "s2_default")):
            shown = [bone for bone, expression in rules.items()
                     if bone.startswith("s2_") and molang_true(expression, {"variable.s2": value})]
            self.assertEqual(shown, [expected], value)
        geometry = self.gen.build_geometry(MEMORY_SLOT, MEMORY, modules, (len(atlas[0]), len(atlas)))
        bones = dict((b["name"], b) for b in geometry["minecraft:geometry"][0]["bones"])
        offset = modules[MEMORY][1].v_offset
        self.assertGreater(offset, 0)
        default_uv = bones["s2_default"]["cubes"][0]["uv"]["north"]["uv"]
        special_uv = bones["s2_" + self.name]["cubes"][0]["uv"]["north"]["uv"]
        self.assertEqual(special_uv[1] - default_uv[1], offset - modules[MEMORY][0].v_offset)

    def test_specific_disk_module_generates_all_three_led_states(self):
        import shutil

        disk_item = model_items(self.definitions, DISK)[3]
        disk_name = disk_item.split(":", 1)[1]
        shutil.copy(
            os.path.join(self.gen.SOURCE_GEO_DIR, DISK, "default.geo.json"),
            os.path.join(self.gen.SOURCE_GEO_DIR, DISK, disk_name + ".geo.json"),
        )
        shutil.copy(
            os.path.join(self.gen.SOURCE_TEX_DIR, DISK, "default.png"),
            os.path.join(self.gen.SOURCE_TEX_DIR, DISK, disk_name + ".png"),
        )
        modules = self.gen.load_modules(self.definitions)
        self.assertEqual([m.name for m in modules[DISK]], ["default", disk_name])
        atlas = self.gen.build_atlas(modules)
        rules = {}
        for entry in self.gen.build_controllers(self.definitions, modules)[
                "render_controllers"][self.gen.controller_id(DRIVER)]["part_visibility"]:
            rules.update(entry)
        for state in DISK_STATES:
            suffix = DISK_STATE_SUFFIXES[state]
            val_specific = disk_slot_value(model_items(self.definitions, DISK), disk_item, state)
            val_other = disk_slot_value(
                model_items(self.definitions, DISK), model_items(self.definitions, DISK)[0], state
            )
            shown_specific = [
                bone for bone, expr in rules.items()
                if bone.startswith("s0_") and molang_true(expr, {"variable.s0": float(val_specific)})
            ]
            shown_other = [
                bone for bone, expr in rules.items()
                if bone.startswith("s0_") and molang_true(expr, {"variable.s0": float(val_other)})
            ]
            self.assertEqual(shown_specific, ["s0_" + disk_name + suffix], state)
            self.assertEqual(shown_other, ["s0_default" + suffix], state)
        geometry = self.gen.build_geometry(DRIVER, DISK, modules, (len(atlas[0]), len(atlas)))
        bones = dict((b["name"], b) for b in geometry["minecraft:geometry"][0]["bones"])
        for suffix in ("", "_warn", "_full"):
            self.assertIn("s0_" + disk_name + suffix, bones)

    def test_misnamed_or_oversized_sources_are_rejected(self):
        bad = os.path.join(self.gen.SOURCE_GEO_DIR, MEMORY, "memory_9999.geo.json")
        with io.open(bad, "w", encoding="utf-8") as handle:
            handle.write(u"{}")
        with self.assertRaises(self.gen.SlotModelError):
            self.gen.load_modules(self.definitions)
        os.remove(bad)
        path = os.path.join(self.gen.SOURCE_GEO_DIR, DISK, "default.geo.json")
        geo = read_json(path)
        geo["minecraft:geometry"][0]["bones"][0]["cubes"][0]["size"][1] = 3
        with io.open(path, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(geo, ensure_ascii=False))
        with self.assertRaises(self.gen.SlotModelError):
            self.gen.load_modules(self.definitions)


def testsupport_png_size(path):
    import struct

    with open(path, "rb") as handle:
        header = handle.read(24)
    return struct.unpack(">II", header[16:24])


if __name__ == "__main__":
    unittest.main()
