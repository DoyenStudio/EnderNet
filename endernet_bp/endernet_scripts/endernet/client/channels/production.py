# coding=utf-8
"""生产机器界面的快照通道：屏按设备身份（`device_ref`）登记、切模式，服务端每几刻推一次快照。

哪块屏对应哪台机器由容器屏的身份推送决定（`ProxyPanelBase`），这里不按方块 id 猜；
快照按机器位置存，屏按自己的设备身份取。
"""
from ...common.channels.production import build_event_classes
from ...common.materials import MACHINE_BLOCKS, MODE_LABELS
from ...common.resources.key import _INT_TYPES, _TEXT_TYPES

_SERVICE = None
_EVENT_CLASSES = {}
MACHINE_IDS = frozenset(spec.id for spec in MACHINE_BLOCKS)
#: 快照里必须有、且是整数的字段
COUNT_FIELDS = ("energy", "capacity", "progress", "duration", "burn", "burn_duration")


def position_of(device_ref):
    """`(维度, x, y, z)`：快照按它存，屏按它取。"""
    key = device_ref.node_key
    return (key.dimension,) + tuple(key.as_tuple())


def valid_snapshot(payload):
    """服务端快照的形状校验：id、位置、状态码与计数字段都对才收。"""
    if not isinstance(payload, dict) or payload.get("device_id") not in MACHINE_IDS:
        return False
    pos = payload.get("pos")
    if not isinstance(pos, (list, tuple)) or len(pos) != 3 or not all(isinstance(v, _INT_TYPES) for v in pos):
        return False
    if not isinstance(payload.get("dimension"), _INT_TYPES) or not isinstance(payload.get("status"), _TEXT_TYPES):
        return False
    mode = payload.get("mode")
    if mode not in MODE_LABELS and mode != "charge":
        return False
    return all(isinstance(payload.get(field), _INT_TYPES) and not isinstance(payload.get(field), bool)
               and payload[field] >= 0 for field in COUNT_FIELDS)


class ProductionClient(object):
    def __init__(self, bus, events):
        if events not in _EVENT_CLASSES:
            _EVENT_CLASSES[events] = build_event_classes(events)
        self.request, self.update = _EVENT_CLASSES[events]
        self.bus = bus
        #: `(维度, x, y, z)` -> 最近一份快照
        self.current = {}

    def start(self):
        self.bus.ListenEvent(self.update, 0)(self.receive)

    def receive(self, event):
        payload = event.payload
        if not valid_snapshot(payload):
            return False
        self.current[(payload["dimension"],) + tuple(payload["pos"])] = dict(payload)
        return True

    def snapshot(self, device_ref):
        return self.current.get(position_of(device_ref), {})

    def send(self, device_ref, action, mode=None):
        payload = {"action": action, "device_ref": device_ref.to_dict()}
        if mode is not None:
            payload["mode"] = mode
        self.request(payload).send()
        return True

    def close(self, device_ref):
        self.send(device_ref, "close")
        self.current.pop(position_of(device_ref), None)

    def stop(self):
        self.current.clear()
        self.bus.RemoveEventListener(self.update, self.receive, 0)


def get_production_client():
    return _SERVICE


def start_production_client():
    global _SERVICE
    from ....tooldelta import events
    from ....tooldelta.events.event_bus import GetMCClientEventBus

    stop_production_client()
    _SERVICE = ProductionClient(GetMCClientEventBus(), events)
    _SERVICE.start()
    return _SERVICE


def stop_production_client():
    global _SERVICE
    if _SERVICE is not None:
        _SERVICE.stop()
        _SERVICE = None
