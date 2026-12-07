# coding=utf-8
"""T4 多方块 GUI 客户端通道单例（接收服务端快照、发送玩家交互动作）。"""

from ...common.channels.multiblock_ui import build_event_classes

_SERVICE = None
_EVENT_CLASSES = {}


class MultiblockUiClient(object):
    def __init__(self, bus, events):
        if events not in _EVENT_CLASSES:
            _EVENT_CLASSES[events] = build_event_classes(events)
        self._action_cls, self._snap_cls = _EVENT_CLASSES[events]
        self._bus = bus
        self._started = False
        self._handler = None
        self._snapshots = {}
        self._port_snapshots = {}
        self._listeners = []

    def start(self):
        if self._started:
            return
        def _handle(event):
            self._on_snapshot(event)
        self._handler = _handle
        self._bus.AddEventListener(self._snap_cls, self._handler, 0)
        self._started = True

    def stop(self):
        if not self._started:
            return
        try:
            self._bus.RemoveEventListener(self._snap_cls, self._handler, 0)
        except Exception:
            pass
        self._handler = None
        self._started = False
        self._snapshots.clear()
        self._port_snapshots.clear()
        self._listeners[:] = []

    def _on_snapshot(self, event):
        payload = getattr(event, "payload", None)
        if not isinstance(payload, dict):
            return
        port_screen = payload.get("port_screen") or payload.get("container_screen")
        if port_screen:
            self._port_snapshots[str(port_screen)] = payload
        pos = payload.get("core_pos")
        if isinstance(pos, (list, tuple)) and len(pos) == 4:
            key = (int(pos[0]), int(pos[1]), int(pos[2]), int(pos[3]))
            self._snapshots[key] = payload
            for cb in list(self._listeners):
                try:
                    cb(key, payload)
                except Exception:
                    pass
        elif port_screen:
            for cb in list(self._listeners):
                try:
                    cb(("port", str(port_screen)), payload)
                except Exception:
                    pass

    def port_snapshot(self, screen_key):
        return self._port_snapshots.get(str(screen_key))

    def clear_port_snapshot(self, screen_key, expected_pos=None):
        key = str(screen_key)
        cached = self._port_snapshots.get(key)
        if cached is None:
            return
        if expected_pos is not None:
            pos = cached.get("core_pos")
            if isinstance(pos, (list, tuple)) and len(pos) == 4:
                if [int(pos[0]), int(pos[1]), int(pos[2]), int(pos[3])] != list(expected_pos):
                    return
        self._port_snapshots.pop(key, None)

    def snapshot(self, core_pos):
        if isinstance(core_pos, (list, tuple)) and len(core_pos) == 4:
            key = (int(core_pos[0]), int(core_pos[1]), int(core_pos[2]), int(core_pos[3]))
            return self._snapshots.get(key)
        return None

    def send(self, core_pos, action, **extra):
        if not self._started or self._action_cls is None:
            return False
        payload = {"core_pos": list(core_pos), "action": str(action)}
        payload.update(extra)
        self._action_cls(payload).send()
        return True

    def add_listener(self, cb):
        if cb not in self._listeners:
            self._listeners.append(cb)

    def remove_listener(self, cb):
        if cb in self._listeners:
            self._listeners.remove(cb)


def start_multiblock_ui_client():
    global _SERVICE
    from ....tooldelta import events
    from ....tooldelta.events.event_bus import GetMCClientEventBus

    stop_multiblock_ui_client()
    _SERVICE = MultiblockUiClient(GetMCClientEventBus(), events)
    _SERVICE.start()
    return _SERVICE


def stop_multiblock_ui_client():
    global _SERVICE
    if _SERVICE is not None:
        _SERVICE.stop()
        _SERVICE = None


def get_multiblock_ui_client():
    return _SERVICE
