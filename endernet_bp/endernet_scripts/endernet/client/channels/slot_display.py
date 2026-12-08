# coding=utf-8
"""槽位模块显示的客户端一侧（2026-11-05）：把服务端的读数写进方块实体外观的 molang 变量。

规则与载荷在 `common/channels/slot_display.py`。流程：

1. 方块实体外观加载好（`ModBlockEntityLoadedClientEvent`，只认驱动器与内存槽）
   → 记下这个位置，向服务端要一次读数。**变量必须等这个事件之后才写得进去**
   （`SetBlockEntityMolangValue` 的前提，照 SkyblueTech 挖掘机的做法）。
2. 收到读数（请求的回答或服务端的广播）→ 位置已加载就写：朝向角一个、
   每槽一个；没加载就丢掉——下次加载时会重新要，不缓存。
3. 方块实体外观卸载（`ModBlockEntityRemoveClientEvent`）→ 忘掉这个位置。

能挂面板的两种光缆（阶段 D）走同一条路：种类是 `PANEL`，写的是 `variable.p0`～`p5`
（`variable_of`），不写朝向角（`has_facing`）。

**不持有权威状态**：只是把服务端说的数转交给渲染。坏包只计数、永不抛出
（同 `DeviceIdentityLatch.offer`：总线回调里抛出去会打断同一批派发）。
"""

import time

from ...common.identity import NodeKey
from ...common.channels.slot_display import (
    FACING_VARIABLE,
    MAX_BATCH_REQUEST_SIZE,
    batch_request_payload,
    build_event_classes,
    facing_yaw,
    has_facing,
    kind_of,
    parse_updates,
    request_payload,
    slot_count,
    variable_of,
)

_SERVICE = None
_REQUEST_POOL = None

#: 客户端全局调度池：首个请求入池后延迟 0.1s 发送，期间入池的其他请求一并合并。
REQUEST_BATCH_DELAY = 0.1
#: 客户端全局调度池：相邻两批发送之间的最小间隔 0.1s（安全高于服务端 50ms 限流）。
REQUEST_BATCH_INTERVAL = 0.1

#: 进程内共享的事件类，理由同 `client/channels/device_identity.py` 的 `_EVENT_CLASSES`。
_EVENT_CLASSES = {}


def _engine_schedule(delay, callback):
    # type: (float, object) -> object
    from mod.client.extraClientApi import GetEngineCompFactory, GetLevelId

    return GetEngineCompFactory().CreateGame(GetLevelId()).AddTimer(float(delay), callback)


def _engine_cancel_timer(handle):
    # type: (object) -> None
    from mod.client.extraClientApi import GetEngineCompFactory, GetLevelId

    GetEngineCompFactory().CreateGame(GetLevelId()).CancelTimer(handle)


class SlotDisplayRequestPool(object):
    """客户端全局槽位/面板外观请求调度池。

    规则：
    - 首个请求进入空池后延迟 `delay`（0.1s）发送，等待窗口内新进入的请求去重并一并发送；
    - 相邻两批发送间隔不少于 `interval`（0.1s，避开服务端 50ms 单玩家限流）；
    - 单批最多 `max_batch` 个坐标，超出部分留在池中在下一个 `interval` 后继续发送；
    - 不注入 `schedule` 时直接同步发出，便于离线单元测试沿用旧的同步断言。
    """

    def __init__(
        self,
        send_batch=None,
        delay=REQUEST_BATCH_DELAY,
        interval=REQUEST_BATCH_INTERVAL,
        max_batch=MAX_BATCH_REQUEST_SIZE,
        schedule=None,
        cancel_timer=None,
        clock=None,
    ):
        # type: (object, float, float, int, object, object, object) -> None
        self.send_batch = send_batch
        self.delay = float(delay)
        self.interval = float(interval)
        self.max_batch = max(1, int(max_batch))
        self.schedule = schedule
        self.cancel_timer = cancel_timer
        self.clock = clock if clock is not None else time.time
        self._pending = []
        self._nodes = {}
        self._timer_handle = None
        self._timer_armed = False
        self._timer_due = None
        self._generation = 0
        self._last_sent_at = None
        self.stats = {
            "enqueued": 0,
            "deduplicated": 0,
            "cancelled": 0,
            "batches_sent": 0,
            "items_sent": 0,
            "schedule_failures": 0,
        }

    def bind(self, send_batch):
        # type: (object) -> None
        self.send_batch = send_batch

    def enqueue(self, node_key):
        # type: (NodeKey) -> bool
        key = node_key.as_key()
        if key in self._nodes:
            self.stats["deduplicated"] += 1
            return False
        self._nodes[key] = node_key
        self._pending.append(key)
        self.stats["enqueued"] += 1
        if self.schedule is None:
            self.flush(force=True)
            return True
        if not self._timer_armed:
            now = float(self.clock())
            due = now + self.delay
            if self._last_sent_at is not None:
                due = max(due, self._last_sent_at + self.interval)
            self._arm_timer(max(0.0, due - now), due)
        return True

    def cancel_key(self, key):
        # type: (tuple) -> bool
        if key not in self._nodes:
            return False
        self._nodes.pop(key, None)
        try:
            self._pending.remove(key)
        except ValueError:
            pass
        self.stats["cancelled"] += 1
        if not self._pending:
            self._disarm_timer()
        return True

    def flush(self, force=False):
        # type: (bool) -> int
        self._disarm_timer()
        if not self._pending:
            return 0
        now = float(self.clock())
        if not force and self.schedule is not None and self._last_sent_at is not None:
            remaining = (self._last_sent_at + self.interval) - now
            if remaining > 1e-6:
                self._arm_timer(remaining, self._last_sent_at + self.interval)
                return 0
        batch_keys = self._pending[:self.max_batch]
        self._pending = self._pending[self.max_batch:]
        batch = [self._nodes.pop(key) for key in batch_keys]
        self._last_sent_at = now
        self.stats["batches_sent"] += 1
        self.stats["items_sent"] += len(batch)
        if self._pending and self.schedule is not None:
            self._arm_timer(self.interval, now + self.interval)
        if self.send_batch is not None:
            self.send_batch(batch)
        return len(batch)

    def clear(self):
        # type: () -> None
        self._disarm_timer()
        self._pending = []
        self._nodes = {}
        self._last_sent_at = None

    def _arm_timer(self, delay, due):
        # type: (float, float) -> None
        self._disarm_timer()
        gen = self._generation
        self._timer_armed = True
        self._timer_due = due

        def fire():
            self._on_timer(gen)

        try:
            self._timer_handle = self.schedule(float(delay), fire)
        except Exception:
            self._timer_handle = None
            self._timer_armed = False
            self._timer_due = None
            self.stats["schedule_failures"] += 1

    def _disarm_timer(self):
        # type: () -> None
        self._generation += 1
        handle = self._timer_handle
        self._timer_handle = None
        self._timer_armed = False
        self._timer_due = None
        if handle is not None and self.cancel_timer is not None:
            try:
                self.cancel_timer(handle)
            except Exception:
                pass

    def _on_timer(self, gen):
        # type: (int) -> int
        if gen != self._generation:
            return 0
        self._timer_handle = None
        self._timer_armed = False
        self._timer_due = None
        return self.flush(force=False)

    def diagnostics(self):
        # type: () -> dict
        return dict(
            self.stats,
            pending=len(self._pending),
            scheduled=self._timer_armed,
        )


def shared_event_classes(events_module):
    # type: (object) -> tuple
    cached = _EVENT_CLASSES.get(events_module)
    if cached is None:
        cached = build_event_classes(events_module)
        _EVENT_CLASSES[events_module] = cached
    return cached


class SlotDisplayClient(object):
    """可以脱离引擎构造：总线、引擎事件类与变量写入口都由调用方注入。"""

    def __init__(self, bus, events, loaded_event, removed_event, set_variable,
                 request_pool=None):
        # type: (object, object, object, object, object, object) -> None
        self.bus = bus
        self.request, self.update = shared_event_classes(events)
        self.loaded_event = loaded_event
        self.removed_event = removed_event
        #: `(pos_tuple, 变量名, float) -> bool`，生产实现是 `SetBlockEntityMolangValue`。
        self.set_variable = set_variable
        self.request_pool = request_pool
        if self.request_pool is not None:
            self.request_pool.bind(self._send_request_batch)
        #: `(dimension, x, y, z) -> 模块种类`：外观已加载、可以写变量的位置。
        self._loaded = {}
        self._listening = False
        self.stats = {
            "requested": 0,
            "applied": 0,
            "ignored": 0,
            "rejected": 0,
            "set_failures": 0,
        }

    def _listeners(self):
        return (
            (self.update, self.receive),
            (self.loaded_event, self.on_loaded),
            (self.removed_event, self.on_removed),
        )

    def start(self):
        if self._listening:
            return
        # 不带 `static=True`，理由同 `client/channels/device_identity.py`。
        for event_cls, handler in self._listeners():
            self.bus.ListenEvent(event_cls, 0)(handler)
        self._listening = True

    def stop(self):
        if not self._listening:
            return
        for event_cls, handler in self._listeners():
            self.bus.RemoveEventListener(event_cls, handler, 0)
        self._listening = False
        self._loaded = {}
        if self.request_pool is not None:
            self.request_pool.clear()

    # -- 引擎事件 ------------------------------------------------------

    def _send_request_batch(self, node_keys):
        # type: (list) -> None
        if not node_keys:
            return
        if len(node_keys) == 1:
            payload = request_payload(node_keys[0])
        else:
            payload = batch_request_payload(node_keys)
        self.request(payload).send()

    def on_loaded(self, event):
        kind = kind_of(getattr(event, "blockName", None))
        if kind is None:
            return
        try:
            node_key = NodeKey(event.dimensionId, event.posX, event.posY, event.posZ)
        except (TypeError, ValueError):
            self.stats["rejected"] += 1
            return
        self._loaded[node_key.as_key()] = kind
        self.stats["requested"] += 1
        if self.request_pool is not None:
            self.request_pool.enqueue(node_key)
        else:
            self._send_request_batch([node_key])

    def on_removed(self, event):
        if kind_of(getattr(event, "blockName", None)) is None:
            return
        key = (event.dimensionId, event.posX, event.posY, event.posZ)
        self._loaded.pop(key, None)
        if self.request_pool is not None:
            self.request_pool.cancel_key(key)

    def receive(self, event):
        """服务端的读数（单条或批量）。**永不抛出**。"""
        try:
            updates = parse_updates(getattr(event, "payload", None))
        except (KeyError, TypeError, ValueError):
            self.stats["rejected"] += 1
            return False
        applied_any = False
        for node_key, facing, slots in updates:
            kind = self._loaded.get(node_key.as_key())
            if kind is None:
                self.stats["ignored"] += 1
                continue
            self.apply(node_key, kind, facing, slots)
            applied_any = True
        return applied_any

    def apply(self, node_key, kind, facing, slots):
        # type: (NodeKey, str, str, tuple) -> None
        pos = node_key.as_tuple()
        writes = [(FACING_VARIABLE, facing_yaw(facing))] if has_facing(kind) else []
        for slot in range(min(len(slots), slot_count(kind))):
            writes.append((variable_of(kind, slot), slots[slot]))
        for name, value in writes:
            try:
                ok = self.set_variable(pos, name, float(value))
            except Exception:
                ok = False
            if not ok:
                # 返回 False 多半是外观还没就绪；下次加载会重新要一次。
                self.stats["set_failures"] += 1
        self.stats["applied"] += 1

    def diagnostics(self):
        # type: () -> dict
        info = dict(self.stats, listening=self._listening, loaded=len(self._loaded))
        if self.request_pool is not None:
            info["request_pool"] = self.request_pool.diagnostics()
        return info


def get_slot_display():
    # type: () -> SlotDisplayClient
    return _SERVICE


def get_slot_display_request_pool():
    # type: () -> SlotDisplayRequestPool
    return _REQUEST_POOL


def start_slot_display():
    # type: () -> SlotDisplayClient
    """由 `client/bootstrap.py::start_client` 调用。"""
    global _SERVICE, _REQUEST_POOL
    from ....tooldelta import events
    from ....tooldelta.api.client.block import SetBlockEntityMolangValue
    from ....tooldelta.events.client import (
        ModBlockEntityLoadedClientEvent,
        ModBlockEntityRemoveClientEvent,
    )
    from ....tooldelta.events.event_bus import GetMCClientEventBus

    stop_slot_display()
    _REQUEST_POOL = SlotDisplayRequestPool(
        delay=REQUEST_BATCH_DELAY,
        interval=REQUEST_BATCH_INTERVAL,
        max_batch=MAX_BATCH_REQUEST_SIZE,
        schedule=_engine_schedule,
        cancel_timer=_engine_cancel_timer,
        clock=time.time,
    )
    _SERVICE = SlotDisplayClient(
        GetMCClientEventBus(),
        events,
        ModBlockEntityLoadedClientEvent,
        ModBlockEntityRemoveClientEvent,
        SetBlockEntityMolangValue,
        request_pool=_REQUEST_POOL,
    )
    _SERVICE.start()
    return _SERVICE


def stop_slot_display():
    # type: () -> None
    global _SERVICE, _REQUEST_POOL
    if _SERVICE is not None:
        _SERVICE.stop()
        _SERVICE = None
    if _REQUEST_POOL is not None:
        _REQUEST_POOL.clear()
        _REQUEST_POOL = None
