# coding=utf-8
"""槽位模块显示的引擎出口（2026-11-05）。

规则与载荷在 `common/channels/slot_display.py`，算读数的是 `server/devices/slot_display.py`
的 `SlotDisplayTracker`；本模块只负责收发：

- `publish_slot_display(payload)`：读数变了，**全服广播**。由启动层作为
  `SlotDisplayTracker.publish` 注入（`start_server` 里写明）。
- `SlotDisplayRequests`：接客户端的单点请求，回给请求者本人。由
  `modMain.OnServerInited` 启动，与物品目录同一形状。

引擎 import 一律在函数体内（与 `server/adapters/channels/device_identity.py` 同一手法），
本模块必须能离线导入。

**为什么广播而不是按距离发**：读数只在有人插拔时变，一条不到一百字节；
客户端只对自己已加载的位置生效，别处的读数直接丢弃（不缓存）。按距离筛
要每次查一遍玩家位置，换来的只是省掉几条本来就很小的包。
"""

import time

from ....common.channels.slot_display import (
    MAX_BATCH_REQUEST_SIZE,
    batch_update_payload,
    build_event_classes,
    parse_requests,
)

#: 进程内共享的事件类：`引擎 events 模块 -> (请求, 下发)`。
#: 广播与请求监听**必须用同一份类**：每建一份新类都是引擎侧的一次新注册
#: （见 `common/channels/device_identity.py` 的 `build_event_classes`）。
_EVENT_CLASSES = {}

_SERVICE = None

#: 槽位显示单点查询与广播的最大渲染/同步距离（格）。
MAX_DISPLAY_DISTANCE = 128.0
#: 单玩家请求槽位显示的最小间隔（秒），防止高频刷包。
MIN_REQUEST_INTERVAL = 0.05


def engine_events():
    # type: () -> object
    from .....tooldelta import events as events_module

    return events_module


def shared_event_classes(events_module):
    # type: (object) -> tuple
    cached = _EVENT_CLASSES.get(events_module)
    if cached is None:
        cached = build_event_classes(events_module)
        _EVENT_CLASSES[events_module] = cached
    return cached


def _within_display_range(player_id, dim, pos, max_distance, player_dim, player_pos):
    try:
        if int(player_dim(player_id)) != int(dim):
            return False
        p = player_pos(player_id)
        if p is None:
            return False
        dx = float(p[0]) - (float(pos[0]) + 0.5)
        dy = float(p[1]) - (float(pos[1]) + 0.5)
        dz = float(p[2]) - (float(pos[2]) + 0.5)
        return (dx * dx + dy * dy + dz * dz) <= (float(max_distance) * float(max_distance))
    except Exception:
        return False


def publish_slot_display(payload, events_module=None, max_distance=MAX_DISPLAY_DISTANCE):
    # type: (dict, object, float) -> None
    """把一台设备的读数下发给同维度可视范围内的客户端。`events_module` 是离线测试的注入点。"""
    classes = shared_event_classes(
        events_module if events_module is not None else engine_events()
    )
    if events_module is None and isinstance(payload, dict):
        try:
            from mod.server.extraServerApi import GetPlayerList
            from ..events import engine_player_dimension
            from ..messages import engine_player_position

            dim = payload.get("dimension")
            pos = payload.get("pos")
            if dim is not None and isinstance(pos, (list, tuple)) and len(pos) == 3:
                players = GetPlayerList() or ()
                for player_id in players:
                    if _within_display_range(
                        player_id, dim, pos, max_distance,
                        engine_player_dimension, engine_player_position,
                    ):
                        classes[1](payload).send(player_id)
                return
        except Exception:
            pass
    classes[1](payload).sendAll()


class SlotDisplayRequests(object):
    """客户端「这台设备现在插着什么」的请求（带同维度距离校验与单玩家限流）。"""

    def __init__(self, bus, events, tracker_of, player_dim=None, player_pos=None,
                 max_distance=MAX_DISPLAY_DISTANCE, min_interval=MIN_REQUEST_INTERVAL,
                 clock=None, max_batch=MAX_BATCH_REQUEST_SIZE):
        # type: (object, object, object, object, object, float, float, object, int) -> None
        self.bus = bus
        self.request, self.update = shared_event_classes(events)
        #: `() -> SlotDisplayTracker | None`。由装配层注入，不反向导入 bootstrap。
        self.tracker_of = tracker_of
        self.player_dim = player_dim
        self.player_pos = player_pos
        self.max_distance = float(max_distance)
        self.min_interval = float(min_interval)
        self.max_batch = int(max_batch)
        self.clock = clock
        self._last_request_at = {}
        self.stats = {"answered": 0, "unknown": 0, "rejected": 0, "throttled": 0}

    def start(self):
        # 不带 `static=True`，理由同 `server/adapters/channels/item_catalog.py`。
        self.bus.ListenEvent(self.request, 0)(self.receive)

    def stop(self):
        self.bus._dyn_unlisten(self.request, self.receive, 0)
        self._last_request_at.clear()

    def on_player_leave(self, player_id):
        if player_id:
            self._last_request_at.pop(player_id, None)

    def receive(self, event):
        player_id = getattr(event, "player_id", "")
        if not player_id:
            return
        if self.clock is not None:
            now = float(self.clock())
            prev = self._last_request_at.get(player_id)
            if prev is not None and (now - prev) < self.min_interval:
                self.stats["throttled"] += 1
                return
            self._last_request_at[player_id] = now
        try:
            node_keys = parse_requests(event.payload, max_batch=self.max_batch)
        except (KeyError, TypeError, ValueError):
            self.stats["rejected"] += 1
            return
        tracker = self.tracker_of()
        seen = set()
        updates = []
        for node_key in node_keys:
            key = node_key.as_key()
            if key in seen:
                continue
            seen.add(key)
            if self.player_dim is not None and self.player_pos is not None:
                if not _within_display_range(
                    player_id, node_key.dimension, node_key.as_tuple(),
                    self.max_distance, self.player_dim, self.player_pos,
                ):
                    self.stats["rejected"] += 1
                    continue
            payload = tracker.answer(node_key) if tracker is not None else None
            if payload is None:
                self.stats["unknown"] += 1
                continue
            updates.append(payload)
            self.stats["answered"] += 1
        if len(updates) == 1:
            self.update(updates[0]).send(player_id)
        elif len(updates) > 1:
            self.update(batch_update_payload(updates)).send(player_id)


def bind_slot_display(binder, tracker, events=None, player_dim=None, player_pos=None,
                      max_distance=MAX_DISPLAY_DISTANCE, min_interval=MIN_REQUEST_INTERVAL,
                      clock=None):
    """把槽位显示请求通道挂进 `ServerEventBinder`（生命周期统一随 `ServerBootstrap` 启停）。"""
    if events is None:
        from .....tooldelta import events
    if player_dim is None or player_pos is None:
        from ..events import engine_player_dimension
        from ..messages import engine_player_position
        player_dim = player_dim or engine_player_dimension
        player_pos = player_pos or engine_player_position
    service = SlotDisplayRequests(
        None,
        events,
        lambda: tracker,
        player_dim=player_dim,
        player_pos=player_pos,
        max_distance=max_distance,
        min_interval=min_interval,
        clock=clock if clock is not None else time.time,
    )

    def on_request(event):
        try:
            service.receive(event)
        except Exception:
            service.stats["rejected"] += 1

    binder.register(service.request, on_request)
    return service


def start_slot_display(tracker_of=None):
    global _SERVICE
    from .....tooldelta import events
    from .....tooldelta.events.event_bus import GetMCServerEventBus
    from ..events import engine_player_dimension
    from ..messages import engine_player_position

    stop_slot_display()
    _SERVICE = SlotDisplayRequests(
        GetMCServerEventBus(),
        events,
        tracker_of if tracker_of is not None else (lambda: None),
        player_dim=engine_player_dimension,
        player_pos=engine_player_position,
        clock=time.time,
    )
    _SERVICE.start()


def stop_slot_display():
    global _SERVICE
    if _SERVICE is not None:
        _SERVICE.stop()
        _SERVICE = None
