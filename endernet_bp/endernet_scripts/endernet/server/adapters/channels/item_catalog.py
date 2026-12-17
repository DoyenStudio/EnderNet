# coding=utf-8
"""Read-only catalogues for the client item and fluid selectors."""

import time

from ....common.channels import build_fluid_catalog
from ....common.channels.fluid_catalog import BucketCatalog
from ....common.channels.item_catalog import build_event_classes

#: 进程级事件类单例缓存，防止热重载时重复注册无法注销的监听器。
_EVENT_CLASSES = {}
_SERVICE = None

#: 单个玩家请求全量目录的冷却时间（秒），防止高频发包引发带宽放大 DoS。
CATALOG_COOLDOWN_SECONDS = 10.0


def shared_event_classes(events_module):
    key = id(events_module)
    entry = _EVENT_CLASSES.get(key)
    if entry is not None and entry[0] is events_module:
        return entry[1]
    cached = build_event_classes(events_module)
    _EVENT_CLASSES[key] = (events_module, cached)
    return cached


def load_catalog():
    from mod.server.extraServerApi import GetEngineCompFactory, GetLevelId
    from .....tooldelta.api.server.item import ItemExists
    from .....tooldelta.define.item import Item

    registered_ids = GetEngineCompFactory().CreateItem(GetLevelId()).GetLoadItems(True) or []
    # Fluid blocks may be excluded from creative categories; scan before filtering.
    fluid_ids, buckets = build_fluid_catalog(registered_ids, ItemExists)
    return {"item_ids": filter_item_ids(registered_ids, Item),
            "fluid_ids": fluid_ids, "bucket_fluid_ids": buckets}


def filter_item_ids(item_ids, item_factory):
    # type: (list[str], object) -> list[str]
    result = []
    for item_id in sorted(set(item_ids)):
        try:
            category = item_factory(item_id).GetBasicInfo().itemCategory
        except ValueError:
            # `GetLoadItems(True)` 会把 `minecraft:air` 这类**没有物品定义**的
            # 条目也报上来，而 `Item.GetBasicInfo()` 对它们抛 ValueError
            # （`tooldelta/define/item.py:127-128`）。它们本来就选不中，跳过即可。
            # **不能让异常穿出去**：那样症状不是「少一条」，而是整张目录为空——
            # `ItemCatalogService.receive()` 在发包之前就断了，客户端只能一直等。
            continue
        if category not in ("", "command", "none"):
            result.append(item_id)
    return result


class ItemCatalogService(object):
    def __init__(self, bus, events, loader=load_catalog,
                 cooldown_seconds=CATALOG_COOLDOWN_SECONDS, clock=None):
        self.bus = bus
        self.request, self.response = shared_event_classes(events)
        self.loader = loader
        self.catalog = None
        self._buckets = None
        self.cooldown_seconds = float(cooldown_seconds)
        self.clock = clock
        self._last_sent_at = {}
        self.stats = {"answered": 0, "throttled": 0}

    def start(self):
        # 不带 `static=True`：它会给 listener 挂 `_td_static`，而 Python 2 的
        # **绑定方法**不能挂属性（`AttributeError: 'instancemethod' object has
        # no attribute '_td_static'`），真机上会让整个模组在 `OnServerInited`
        # 里断掉。那个标记本来也只对同一个函数对象重复装饰有意义，绑定方法
        # 每次访问都是新对象，去重由 `stop()` 的注销负责。
        self.bus.ListenEvent(self.request, 0)(self.receive)

    def on_player_leave(self, player_id):
        if player_id:
            self._last_sent_at.pop(player_id, None)

    def buckets(self):
        # type: () -> BucketCatalog
        if self._buckets is None:
            if self.catalog is None:
                self.catalog = self.loader()
            self._buckets = BucketCatalog(self.catalog.get("bucket_fluid_ids"))
        return self._buckets

    def receive(self, event):
        player_id = getattr(event, "player_id", "")
        if not player_id:
            return
        if self.clock is not None:
            now = float(self.clock())
            prev = self._last_sent_at.get(player_id)
            if prev is not None and (now - prev) < self.cooldown_seconds:
                self.stats["throttled"] += 1
                return
            self._last_sent_at[player_id] = now
        if self.catalog is None:
            self.catalog = self.loader()
        self.response(**self.catalog).send(player_id)
        self.stats["answered"] += 1

    def stop(self):
        if self.bus is not None:
            self.bus._dyn_unlisten(self.request, self.receive, 0)
        self.catalog = None
        self._buckets = None
        self._last_sent_at.clear()


def bind_catalog(binder, events=None, loader=load_catalog,
                 cooldown_seconds=CATALOG_COOLDOWN_SECONDS, clock=None):
    """把物品目录通道挂进 `ServerEventBinder`（生命周期统一由 `ServerBootstrap` 管理）。"""
    if events is None:
        from .....tooldelta import events
    service = ItemCatalogService(
        None,
        events,
        loader=loader,
        cooldown_seconds=cooldown_seconds,
        clock=clock if clock is not None else time.time,
    )

    def on_request(event):
        try:
            service.receive(event)
        except Exception:
            pass

    binder.register(service.request, on_request)
    return service


def start_catalog():
    global _SERVICE
    from .....tooldelta import events
    from .....tooldelta.events.event_bus import GetMCServerEventBus

    stop_catalog()
    _SERVICE = ItemCatalogService(GetMCServerEventBus(), events, clock=time.time)
    _SERVICE.start()


def stop_catalog():
    global _SERVICE
    if _SERVICE is not None:
        _SERVICE.stop()
        _SERVICE = None
