# coding=utf-8
"""多方块客户端全息投影与错块高亮渲染器。

渲染策略（学习自 SkyblueTech 的 `BlockPalette` + `AddActorBlockGeometry` 透明几何体，
并按玩家手感优化为每格居中微缩方块）：
- 每个待放置槽位在格子中心 `(x + 0.5, y + 0.5, z + 0.5)` 显示一个 `0.52×` 缩放的半透明微缩方块，
  相同方块 ID 复用同一份 1×1×1 `CombineBlockPaletteToGeometry` 几何体，格间留白清晰可辨、
  边搭边消无需整座重建；
- 不正确方块（槽位放错方块或必空空腔被异物侵入）用自由模型 `endernet_hologram_error`
  渲染脉冲红色透视线框高亮；
- **客户端全局严格仅允许存在 1 个活跃预览**：触发新核心或重新初始化前，强制销毁全局唯一
  活跃实例的旧微缩方块与旧高亮盒，杜绝多预览并存或实体残留；
- 客户端每 6 tick（约 0.3 秒）增量比对真实方块；玩家离开核心超过 24 格、切换维度、
  全部搭完或核心被拆除时自动隐藏，并通知服务端归零切档状态。
"""

import math
import time

from ...common.channels.multiblock_hologram import (
    HOLOGRAM_GHOST_OPACITY,
    HOLOGRAM_MAX_DISTANCE,
    HOLOGRAM_MINI_SCALE,
    MAX_ERROR_HIGHLIGHTS,
    build_event_classes,
    diff_hologram_blocks,
    hologram_lacked_requirements,
    variant_label,
)
from ...common.multiblock_palette import AIR_BLOCK_ID, BLUEPRINTS_BY_ID
from ...common.multiblocks import MULTIBLOCK_BLOCKS

_BLOCK_LABELS = dict((spec.id, spec.label) for spec in MULTIBLOCK_BLOCKS)

_SERVICE = None
_EVENT_CLASSES = {}

#: 模块级全局单预览防护（即使热重载或异常重建也绝不会出现多个预览并存）
_GLOBAL_OWNER = None

HOLOGRAM_ANCHOR_ENTITY = "endernet:hologram_anchor"
ERROR_FREE_MODEL_NAME = "endernet_hologram_error"
#: 增量重扫间隔（客户端 tick）
SCAN_INTERVAL_TICKS = 6


def shared_event_classes(events):
    if events not in _EVENT_CLASSES:
        _EVENT_CLASSES[events] = build_event_classes(events)
    return _EVENT_CLASSES[events]


class _EngineHologramPort(object):
    """客户端引擎渲染端口封装（全量 mod.* 延迟导入，便于离线单测注入替身）。"""

    def __init__(self):
        #: {block_id: combined_geo_id}，同种方块只编译一次 1x1x1 BlockPalette 几何体
        self._block_geos = {}

    def _cf(self):
        from mod.client.extraClientApi import GetEngineCompFactory, GetLevelId
        return GetEngineCompFactory(), GetLevelId()

    def _client(self):
        from ....tooldelta.internal import GetClient
        return GetClient()

    def _get_block_geo(self, block_id):
        cached = self._block_geos.get(block_id)
        if cached:
            return cached
        cf, lid = self._cf()
        try:
            pal = cf.CreateBlock(lid).GetBlankBlockPalette()
            if not pal or not pal.DeserializeBlockPalette({
                "volume": (1, 1, 1),
                "common": {(str(block_id), 0): [0]},
                "states": {(str(block_id), 0): {}},
                "extra": {},
                "actor": {},
                "void": False,
                "eliminateAir": True,
            }):
                return None
            safe_id = str(block_id).replace(":", "_").replace(".", "_")
            geo_id = "geometry.endernet.mini_%s" % safe_id
            combined = cf.CreateBlockGeometry(lid).CombineBlockPaletteToGeometry(pal, geo_id)
            if combined:
                self._block_geos[block_id] = combined
                return combined
        except Exception:
            pass
        return None

    def player_pos_and_dim(self):
        from mod.client.extraClientApi import GetLocalPlayerId
        from ....tooldelta.api.client.player import GetPlayerDimensionId

        cf, _lid = self._cf()
        pos = None
        try:
            pos = cf.CreatePos(GetLocalPlayerId()).GetPos()
        except Exception:
            pos = None
        try:
            dim = int(GetPlayerDimensionId())
        except Exception:
            dim = 0
        if not pos:
            return None, dim
        return (float(pos[0]), float(pos[1]), float(pos[2])), dim

    def get_block_name(self, pos):
        """客户端读取世界方块名：ModSDK 客户端 `BlockInfoComponentClient` 使用 `GetBlock(pos) -> (name, aux)`。"""
        cf, lid = self._cf()
        coord = (int(pos[0]), int(pos[1]), int(pos[2]))
        try:
            bi = cf.CreateBlockInfo(lid)
            info = bi.GetBlock(coord)
            if isinstance(info, (tuple, list)) and info:
                name = info[0]
                if name:
                    return str(name)
            elif isinstance(info, dict) and info.get("name"):
                return str(info["name"])
        except Exception:
            pass
        return AIR_BLOCK_ID

    def show_tip(self, text):
        if not text:
            return
        cf, lid = self._cf()
        try:
            if isinstance(text, type(u"")):
                encoded = text.encode("utf-8")
            else:
                encoded = str(text)
            cf.CreateGame(lid).SetTipMessage(encoded)
        except Exception:
            pass

    def create_mini_block(self, pos, block_id, scale, opacity):
        """在指定方块格正中心创建一个微缩半透明方块实体。"""
        cf, _lid = self._cf()
        client = self._client()
        if client is None:
            return None
        geo_id = self._get_block_geo(block_id)
        if not geo_id:
            return None
        try:
            s = float(scale)
            # 1x1x1 BlockPalette 几何体以底面中心 (0, 0, 0) 为锚点：缩放 s 后 Y 抬高 (1 - s) / 2 即精确居中
            spawn_pos = (
                float(pos[0]) + 0.5,
                float(pos[1]) + (1.0 - s) * 0.5,
                float(pos[2]) + 0.5,
            )
            entity_id = client.CreateClientEntityByTypeStr(HOLOGRAM_ANCHOR_ENTITY, spawn_pos, (0, 180))
            if not entity_id:
                return None
            try:
                cf.CreateModel(entity_id).SetEntityShadowShow(False)
            except Exception:
                pass
            render = cf.CreateActorRender(entity_id)
            if not render.AddActorBlockGeometry(geo_id, (0, 0, 0), (0, 0, 0)):
                client.DestroyClientEntity(entity_id)
                return None
            try:
                render.SetActorBlockGeometryScale(geo_id, (s, s, s))
                render.EnableActorBlockGeometryTransparent(geo_id, True)
                render.SetActorBlockGeometryTransparency(geo_id, float(opacity))
            except Exception:
                pass
            return (entity_id, geo_id)
        except Exception:
            return None

    def destroy_mini_block(self, handle):
        if not handle:
            return
        entity_id, geo_id = handle
        cf, _lid = self._cf()
        try:
            cf.CreateActorRender(entity_id).DeleteActorBlockGeometry(geo_id)
        except Exception:
            pass
        try:
            client = self._client()
            if client is not None:
                client.DestroyClientEntity(entity_id)
        except Exception:
            pass

    def create_error_box(self, dim, pos):
        cf, lid = self._cf()
        try:
            comp = cf.CreateModel(lid)
            mid = comp.CreateFreeModel(ERROR_FREE_MODEL_NAME, int(dim))
            if not mid:
                return None
            cx, cy, cz = float(pos[0]) + 0.5, float(pos[1]) + 0.5, float(pos[2]) + 0.5
            comp.SetFreeModelPos(mid, cx, cy, cz)
            comp.SetFreeModelBoundingBox(mid, (-0.6, -0.6, -0.6), (0.6, 0.6, 0.6))
            comp.SetExtraUniformValue(mid, 1, (1.0, 0.16, 0.16, 0.92))
            comp.SetExtraUniformValue(mid, 2, (0.512, 0.085, 0.24, 0.0))
            return mid
        except Exception:
            return None

    def pulse_error_box(self, mid, alpha):
        cf, lid = self._cf()
        try:
            cf.CreateModel(lid).SetExtraUniformValue(mid, 1, (1.0, 0.16, 0.16, float(alpha)))
        except Exception:
            pass

    def remove_error_box(self, mid):
        if not mid:
            return
        cf, lid = self._cf()
        try:
            cf.CreateModel(lid).RemoveFreeModel(mid)
        except Exception:
            pass


class MultiblockHologramClient(object):
    """客户端多方块全息投影控制器（全局单预览，每格居中微缩方块 + 错块透视红框）。"""

    def __init__(self, bus, events, tick_event, dim_change_event=None, port=None,
                 max_distance=HOLOGRAM_MAX_DISTANCE, opacity=HOLOGRAM_GHOST_OPACITY,
                 mini_scale=HOLOGRAM_MINI_SCALE, send_dismiss=None):
        self.upd_cls, self.dismiss_cls = shared_event_classes(events)
        self.bus = bus
        self.tick_event = tick_event
        self.dim_change_event = dim_change_event
        self.port = port if port is not None else _EngineHologramPort()
        self.max_distance = float(max_distance)
        self.opacity = float(opacity)
        self.mini_scale = float(mini_scale)
        self._send_dismiss_cb = send_dismiss
        self._started = False
        self._tick_count = 0

        #: 当前唯一活跃投影配置 dict | None
        self._active = None
        #: 每格微缩虚影 {(x, y, z): (block_id, handle)}
        self._ghost_cells = {}
        #: 错块高亮自由模型 {(x, y, z): model_id}
        self._error_models = {}
        self._had_pending = False
        self._last_missing_count = 0
        self._last_wrong_count = 0
        self._last_lacked = {}

    def _notify_dismiss(self):
        if self._send_dismiss_cb is not None:
            try:
                self._send_dismiss_cb()
            except Exception:
                pass
            return
        try:
            self.dismiss_cls({}).send()
        except Exception:
            pass

    def start(self):
        if self._started:
            return
        self.bus.ListenEvent(self.upd_cls, 0)(self.receive)
        if self.tick_event is not None:
            self.bus.ListenEvent(self.tick_event, 0)(self.on_tick)
        if self.dim_change_event is not None:
            self.bus.ListenEvent(self.dim_change_event, 0)(self.on_dim_change)
        self._started = True

    def stop(self):
        if not self._started:
            self.clear(notify_server=False)
            return
        self._started = False
        try:
            self.bus.RemoveEventListener(self.upd_cls, self.receive, 0)
        except Exception:
            pass
        if self.tick_event is not None:
            try:
                self.bus.RemoveEventListener(self.tick_event, self.on_tick, 0)
            except Exception:
                pass
        if self.dim_change_event is not None:
            try:
                self.bus.RemoveEventListener(self.dim_change_event, self.on_dim_change, 0)
            except Exception:
                pass
        self.clear(notify_server=False)

    def clear(self, tip_text=None, notify_server=False):
        global _GLOBAL_OWNER
        was_active = self._active is not None
        for _bid, handle in list(self._ghost_cells.values()):
            self.port.destroy_mini_block(handle)
        self._ghost_cells.clear()
        for mid in list(self._error_models.values()):
            self.port.remove_error_box(mid)
        self._error_models.clear()
        self._active = None
        self._had_pending = False
        self._last_missing_count = 0
        self._last_wrong_count = 0
        self._last_lacked = {}
        if _GLOBAL_OWNER is self:
            _GLOBAL_OWNER = None
        if notify_server and was_active:
            self._notify_dismiss()
        if tip_text:
            self.port.show_tip(tip_text)

    def on_dim_change(self, _event=None):
        if self._active is not None:
            self.clear(notify_server=True)

    def receive(self, event):
        payload = getattr(event, "payload", None)
        if not isinstance(payload, dict):
            return
        self.apply_update(payload)

    def apply_update(self, payload):
        global _GLOBAL_OWNER
        # 全局单预览：若有其他实例仍持着预览，立刻清空它
        if _GLOBAL_OWNER is not None and _GLOBAL_OWNER is not self:
            try:
                _GLOBAL_OWNER.clear(notify_server=False)
            except Exception:
                pass
            _GLOBAL_OWNER = None

        if not payload.get("active"):
            self.clear(tip_text=u"§7[全息投影] 已关闭", notify_server=False)
            return
        bp_id = str(payload.get("blueprint_id") or "")
        var_id = str(payload.get("variant_id") or "")
        core_raw = payload.get("core_pos")
        if bp_id not in BLUEPRINTS_BY_ID or not core_raw or len(core_raw) != 3:
            self.clear(notify_server=False)
            return
        dim = int(payload.get("dim", 0))
        core_pos = (int(core_raw[0]), int(core_raw[1]), int(core_raw[2]))
        facing = str(payload.get("facing") or "south")
        tier_index = int(payload.get("tier_index", 1))
        tier_count = int(payload.get("tier_count", 1))
        bp = BLUEPRINTS_BY_ID[bp_id]
        bp_label = payload.get("blueprint_label") or bp.label
        v_label = payload.get("variant_label") or variant_label(var_id)

        # 切换到任何新核心或新等级前，强制清除自身上一个预览
        self.clear(notify_server=False)
        self._active = {
            "dim": dim,
            "core_pos": core_pos,
            "blueprint_id": bp_id,
            "variant_id": var_id,
            "facing": facing,
            "tier_index": tier_index,
            "tier_count": tier_count,
            "blueprint_label": bp_label,
            "variant_label": v_label,
        }
        _GLOBAL_OWNER = self
        missing_n, wrong_n = self._refresh_visuals(force_tip=True)
        self._had_pending = (missing_n > 0 or wrong_n > 0 or bool(self._last_lacked))

    def _within_range(self):
        if self._active is None:
            return False
        ppos, pdim = self.port.player_pos_and_dim()
        if int(pdim) != int(self._active["dim"]):
            return False
        if ppos is None:
            return True
        cx, cy, cz = self._active["core_pos"]
        dx = ppos[0] - (cx + 0.5)
        dy = ppos[1] - (cy + 0.5)
        dz = ppos[2] - (cz + 0.5)
        return (dx * dx + dy * dy + dz * dz) <= (self.max_distance * self.max_distance)

    def _refresh_visuals(self, force_tip=False):
        cfg = self._active
        if cfg is None:
            return 0, 0
        bp = BLUEPRINTS_BY_ID.get(cfg["blueprint_id"])
        if bp is None:
            self.clear(notify_server=True)
            return 0, 0

        # 核心方块被拆掉则立即自动关闭投影
        core_actual = self.port.get_block_name(cfg["core_pos"])
        if core_actual != bp.core_id:
            self.clear(notify_server=True)
            return 0, 0

        # 复用单次方块读缓存，同时计算缺失/错块与必需端口/核心数量约束
        read_cache = {}

        def _cached_read(pos):
            val = read_cache.get(pos)
            if val is None:
                val = self.port.get_block_name(pos)
                read_cache[pos] = val
            return val

        missing, wrong = diff_hologram_blocks(
            cfg["blueprint_id"],
            cfg["variant_id"],
            cfg["core_pos"],
            cfg["facing"],
            _cached_read,
        )
        lacked = hologram_lacked_requirements(
            cfg["blueprint_id"],
            cfg["variant_id"],
            cfg["core_pos"],
            cfg["facing"],
            _cached_read,
        )
        prev_lacked = self._last_lacked
        self._last_missing_count = len(missing)
        self._last_wrong_count = len(wrong)
        self._last_lacked = dict(lacked)

        # 1. 增量更新每格居中微缩方块（放好一块只消那一格，无整座闪烁）
        for old_pos in list(self._ghost_cells.keys()):
            old_bid, old_handle = self._ghost_cells[old_pos]
            if missing.get(old_pos) != old_bid:
                self.port.destroy_mini_block(old_handle)
                self._ghost_cells.pop(old_pos, None)
        for pos, bid in sorted(missing.items()):
            if pos not in self._ghost_cells:
                handle = self.port.create_mini_block(pos, bid, self.mini_scale, self.opacity)
                if handle is not None:
                    self._ghost_cells[pos] = (bid, handle)

        # 2. 更新错块红色透视线框高亮（按坐标增量增删）
        capped_wrong = set(wrong[:MAX_ERROR_HIGHLIGHTS])
        for old_pos in list(self._error_models.keys()):
            if old_pos not in capped_wrong:
                self.port.remove_error_box(self._error_models.pop(old_pos))
        for wpos in sorted(capped_wrong):
            if wpos not in self._error_models:
                mid = self.port.create_error_box(cfg["dim"], wpos)
                if mid:
                    self._error_models[wpos] = mid

        def _lacked_text(items):
            segs = []
            for key, cnt in sorted(items.items()):
                name = _BLOCK_LABELS.get(key, key)
                segs.append(u"%s×%d" % (name, int(cnt)))
            return u"、".join(segs)

        # 3. 提示反馈
        if force_tip:
            parts = [
                u"§b[全息投影] §f%s · %s (%d/%d)"
                % (cfg["blueprint_label"], cfg["variant_label"], cfg["tier_index"], cfg["tier_count"])
            ]
            if not missing and not wrong and not lacked:
                parts.append(u"§a · 已全部就位")
            else:
                if missing:
                    parts.append(u"§7 · 待放 %d 块" % len(missing))
                if wrong:
                    parts.append(u"§c · 错块 %d 处" % len(wrong))
                if not missing and not wrong and lacked:
                    parts.append(u"§e · 还需替换放入: %s" % _lacked_text(lacked))
            self.port.show_tip(u"".join(parts))
        elif not missing and not wrong and lacked and lacked != prev_lacked:
            self.port.show_tip(
                u"§e[全息投影] 外壳已齐，还需替换放入: %s" % _lacked_text(lacked)
            )
        elif self._had_pending and not missing and not wrong and not lacked:
            self.clear(
                tip_text=u"§a[全息投影] %s · %s 已搭建完成！"
                % (cfg["blueprint_label"], cfg["variant_label"]),
                notify_server=True,
            )
        if missing or wrong or lacked:
            self._had_pending = True
        return len(missing), len(wrong)

    def on_tick(self, _event=None):
        if self._active is None:
            return
        self._tick_count += 1
        if self._error_models:
            pulse = 0.62 + 0.35 * (0.5 + 0.5 * math.sin(time.time() * 5.2))
            for mid in self._error_models.values():
                self.port.pulse_error_box(mid, pulse)
        if self._tick_count % SCAN_INTERVAL_TICKS != 0:
            return
        if not self._within_range():
            self.clear(tip_text=u"§7[全息投影] 距离过远，已自动隐藏", notify_server=True)
            return
        self._refresh_visuals(force_tip=False)

    def diagnostics(self):
        return {
            "started": self._started,
            "active": self._active is not None,
            "core_pos": list(self._active["core_pos"]) if self._active else None,
            "blueprint_id": self._active["blueprint_id"] if self._active else None,
            "variant_id": self._active["variant_id"] if self._active else None,
            "has_ghost": bool(self._ghost_cells),
            "ghost_count": len(self._ghost_cells),
            "missing_count": self._last_missing_count,
            "error_highlights": len(self._error_models),
        }


def get_multiblock_hologram():
    return _SERVICE


def start_multiblock_hologram():
    global _SERVICE
    from ....tooldelta import events
    from ....tooldelta.events.client import DimensionChangeClientEvent, OnScriptTickClient
    from ....tooldelta.events.event_bus import GetMCClientEventBus

    stop_multiblock_hologram()
    _SERVICE = MultiblockHologramClient(
        GetMCClientEventBus(),
        events,
        OnScriptTickClient,
        dim_change_event=DimensionChangeClientEvent,
    )
    _SERVICE.start()
    return _SERVICE


def stop_multiblock_hologram():
    global _SERVICE
    if _SERVICE is not None:
        _SERVICE.stop()
        _SERVICE = None
