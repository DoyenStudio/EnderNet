# coding=utf-8
"""多方块客户端特效通道服务端桥接；监听器生命周期由 ServerEventBinder 统一托管。"""

from ....common.channels.multiblock_vfx import build_event_classes

_EVENT_CLASSES = {}


def shared_event_classes(events):
    if events not in _EVENT_CLASSES:
        _EVENT_CLASSES[events] = build_event_classes(events)
    return _EVENT_CLASSES[events]


def bind_multiblock_vfx(binder, server, events=None):
    import time

    if events is None:
        from .....tooldelta import events
    req_cls, upd_cls = shared_event_classes(events)
    last_request_at = {}

    def broadcast(entries):
        try:
            from mod.server.extraServerApi import GetPlayerList
        except ImportError:
            return

        payload = {"entries": list(entries or ())}
        for player_id in GetPlayerList() or ():
            upd_cls(payload).send(player_id)

    def on_request(event):
        try:
            player_id = getattr(event, "player_id", "")
            if not player_id:
                return
            now = time.time()
            prev = last_request_at.get(player_id)
            if prev is not None and (now - prev) < 2.0:
                return
            last_request_at[player_id] = now
            upd_cls({"entries": server.multiblocks.vfx_snapshot()}).send(player_id)
        except Exception:
            pass

    server._multiblock_vfx_publisher = broadcast
    server._last_multiblock_vfx = []
    server._multiblock_vfx_cooldowns = last_request_at
    binder.register(req_cls, on_request)
