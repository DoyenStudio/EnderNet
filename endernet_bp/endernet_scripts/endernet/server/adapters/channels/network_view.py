# coding=utf-8
"""Engine bridge for the private viewer channel; lifecycle owned by ServerEventBinder."""
from ....common.channels.network_view import build_event_classes

_EVENT_CLASSES = {}


def shared_event_classes(events):
    if events not in _EVENT_CLASSES:
        _EVENT_CLASSES[events] = build_event_classes(events)
    return _EVENT_CLASSES[events]


def alive(player):
    from mod.server.extraServerApi import GetEngineCompFactory, GetMinecraftEnum
    value = GetEngineCompFactory().CreateAttr(player).GetAttrValue(GetMinecraftEnum().AttrType.HEALTH)
    return value is not None and value > 0


def bind_viewer(binder, viewer, events):
    if events is None:
        from .....tooldelta import events
    request, update = shared_event_classes(events)
    viewer.publish = lambda player, payload: update(payload).send(player)
    viewer.alive = alive

    def on_request(event):
        try:
            viewer.receive(getattr(event, "player_id", ""), getattr(event, "payload", None))
        except Exception:
            viewer.stats["rejected"] = viewer.stats.get("rejected", 0) + 1

    binder.register(request, on_request)
