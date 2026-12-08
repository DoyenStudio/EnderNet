# coding=utf-8
"""多方块全息投影服务端桥接：处理网络扳手点击核心方块并推送投影状态。"""

from ....common.channels.cable_intent import ACTION_HOLOGRAM
from ....common.channels.multiblock_hologram import (
    HologramCycleTracker,
    build_event_classes,
    variant_label,
)
from ....common.multiblock_palette import BLUEPRINTS_BY_CORE, FACING_ROTATIONS
from ...devices.cable_intents import IntentResult

_EVENT_CLASSES = {}


def shared_event_classes(events):
    if events not in _EVENT_CLASSES:
        _EVENT_CLASSES[events] = build_event_classes(events)
    return _EVENT_CLASSES[events]


def facing_from_interaction(face, core_pos, player_pos, fallback="south"):
    # type: (object, tuple, object, str) -> str
    """根据玩家交互面或相对位置推导多方块核心的水平朝向（面向玩家）。"""
    if face in FACING_ROTATIONS:
        return str(face)
    if player_pos is not None and len(player_pos) >= 3:
        dx = float(player_pos[0]) - (float(core_pos[0]) + 0.5)
        dz = float(player_pos[2]) - (float(core_pos[2]) + 0.5)
        if abs(dx) > 1e-4 or abs(dz) > 1e-4:
            if abs(dx) >= abs(dz):
                return "east" if dx > 0.0 else "west"
            return "south" if dz > 0.0 else "north"
    return fallback if fallback in FACING_ROTATIONS else "south"


def _apply_core_facing(dim, pos, facing):
    # type: (int, tuple, str) -> bool
    """将核心方块的 `minecraft:cardinal_direction` 状态同步为玩家交互朝向。"""
    try:
        from .....tooldelta.api.server.block import UpdateBlockStates
        from ..engine_text import engine_text

        UpdateBlockStates(int(dim), pos, {"minecraft:cardinal_direction": engine_text(facing)})
        return True
    except Exception:
        return False


def register_multiblock_hologram(server, send_update=None):
    # type: (object, object) -> HologramCycleTracker
    """在 `server.cable_intents` 注册 `ACTION_HOLOGRAM`，纯逻辑与引擎发送解耦，便于离线单测。"""
    tracker = HologramCycleTracker()
    server._hologram_tracker = tracker

    def _on_hologram_intent(context):
        block_id = context.block or context.intent.block
        bp = BLUEPRINTS_BY_CORE.get(block_id)
        if bp is None:
            return IntentResult(False, "not_multiblock_core")
        dim = int(context.dimension)
        pos = tuple(int(v) for v in context.intent.pos)

        # 已成型的多方块保留原成型朝向；未成型核心随玩家交互朝向动态旋转核心状态与检测区！
        facing = "south"
        mbm = getattr(server, "multiblocks", None)
        if mbm is not None:
            from ....common.identity import NodeKey

            key = NodeKey.from_tuple(dim, pos)
            machine = mbm.machine_at(key)
            if machine is not None and machine.formed and getattr(machine, "facing", None) in FACING_ROTATIONS:
                facing = machine.facing
            else:
                fallback = "south"
                reader = getattr(mbm, "world_reader", None)
                if reader is not None:
                    try:
                        read_f = reader.get_facing(dim, pos)
                        if read_f in FACING_ROTATIONS:
                            fallback = read_f
                    except Exception:
                        pass
                facing = facing_from_interaction(
                    getattr(context, "face", None),
                    pos,
                    getattr(context, "position", None),
                    fallback=fallback,
                )
                _apply_core_facing(dim, pos, facing)
                try:
                    mbm.register_core(key, block_id, facing=facing)
                    mbm.detector.flush_dirty()
                except Exception:
                    pass

        payload = tracker.cycle(context.player_id, dim, pos, bp)
        payload["facing"] = facing
        payload["blueprint_label"] = bp.label
        payload["variant_label"] = variant_label(payload.get("variant_id", ""))
        if send_update is not None:
            try:
                send_update(context.player_id, payload)
            except Exception:
                pass
        return IntentResult(True, "hologram_cycle")

    server.cable_intents.register(
        ACTION_HOLOGRAM,
        _on_hologram_intent,
        server.cable_intents.is_wrench,
        u"请手持网络扳手",
        any_block=True,
        needs_hit=False,
        silent=True,
    )
    return tracker


def bind_multiblock_hologram(binder, server, events=None):
    """绑定真实引擎 S2C 发送与 C2S 自动隐藏同步，并注册到 `server.cable_intents`。"""
    if events is None:
        from .....tooldelta import events
    upd_cls, dismiss_cls = shared_event_classes(events)

    def _send(player_id, payload):
        upd_cls(payload).send(player_id)

    tracker = register_multiblock_hologram(server, send_update=_send)

    def _on_dismiss(event):
        player_id = getattr(event, "player_id", None)
        if player_id:
            tracker.clear_player(player_id)

    if binder is not None:
        binder.register(dismiss_cls, _on_dismiss)
    return tracker
