# coding=utf-8
"""多方块客户端视觉特效（奇点黑洞 / 纳米蜂群）只读同步通道，不碰引擎。"""

REQUEST = "endernet:mb_vfx_sync_req"
UPDATE = "endernet:mb_vfx_sync_upd"


def build_event_classes(events):
    class MultiblockVfxRequest(events.CustomC2SEvent):
        name = REQUEST

        def __init__(self, payload=None, player_id=None):
            self.payload = payload if isinstance(payload, dict) else {}
            self.player_id = player_id

        def marshal(self):
            return self.payload

        @classmethod
        def unmarshal(cls, data):
            payload = dict(data) if isinstance(data, dict) else {}
            return cls(payload, payload.pop("__id__", None))

    class MultiblockVfxUpdate(events.CustomS2CEvent):
        name = UPDATE

        def __init__(self, payload=None):
            self.payload = payload if isinstance(payload, dict) else {}

        def marshal(self):
            return self.payload

        @classmethod
        def unmarshal(cls, data):
            return cls(data)

    return MultiblockVfxRequest, MultiblockVfxUpdate
