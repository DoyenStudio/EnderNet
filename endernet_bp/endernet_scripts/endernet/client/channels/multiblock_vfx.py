# coding=utf-8
"""多方块客户端着色器特效控制器：纳米蜂群微粒动画 + 奇点 3D 黑洞与周边方块引力扭曲。

纯视觉表现层，不持有任何游戏权威状态：全部坐标与状态均来自服务端 `MultiblockVfxUpdate`。
"""

import math
import time

from ...common.channels.multiblock_vfx import build_event_classes

_SERVICE = None
_EVENT_CLASSES = {}

POST_PROCESS_NAME = "endernet_singularity"
#: 黑洞引力透镜最大可见距离（格）：延长至 128 格，84~128 格平滑渐隐避免突兀跳变
MAX_LENS_DISTANCE = 128.0
FADE_START_DISTANCE = 84.0
#: 进入/退出/切换时的指数平滑时间常数（秒^-1），约 0.55~0.75 秒完成柔顺展开与坍缩
LENS_FADE_IN_RATE = 3.2
LENS_FADE_OUT_RATE = 4.2
LENS_ACTIVE_EPSILON = 0.004

#: 奇点稳定器循环环境音效（单声道 3D 定位谐波黑洞噪声）
SINGULARITY_SOUND_NAME = "endernet.singularity.hum"
#: 网易 ModSDK PlayCustomMusic 非绑定实体音效超过 16 格返回 -6 跳过播放；
#: 15.2 格触发配合 sound_definitions.json 的 max_distance=18.0 可自然淡入
AUDIO_START_DISTANCE = 15.2
#: 滞回停止距离，避免玩家在 15~19 格临界区徘徊时反复启停
AUDIO_STOP_DISTANCE = 19.0
#: 网易 ModSDK 备注：PlayCustomMusic 后 7 帧内 StopCustomMusicById 可能失效，延迟 >= 18 tick 再停
AUDIO_MIN_STOP_TICKS = 18
AUDIO_FADE_OUT_SEC = 0.8
AUDIO_RETRY_COOLDOWN = 1.0
_AUDIO_ERROR_IDS = ("-1", "-2", "-3", "-4", "-5", "-6")


def _is_valid_music_id(music_id):
    if music_id is None or isinstance(music_id, bool):
        return False
    if isinstance(music_id, (int, float)):
        return music_id > 0
    text = str(music_id).strip()
    if not text or text in _AUDIO_ERROR_IDS or text.startswith("-"):
        return False
    return True


def _singularity_audio_profile(strength, tier):
    """按奇点强弱与规模档位返回 (profile_key, volume, pitch)。"""
    large = int(tier) >= 3
    base_pitch = 0.90 if large else 1.06
    if strength >= 0.8:
        return ("online", 3 if large else 1), 0.88, base_pitch
    if strength >= 0.35:
        return ("buffering", 3 if large else 1), 0.56, round(base_pitch * 1.07, 3)
    return ("low", 3 if large else 1), 0.30, round(base_pitch * 0.86, 3)


def _smoothstep(edge0, edge1, x):
    if edge1 <= edge0:
        return 1.0 if x >= edge1 else 0.0
    t = max(0.0, min(1.0, float(x - edge0) / float(edge1 - edge0)))
    return t * t * (3.0 - 2.0 * t)


def _post_process_definition():
    return {
        "name": POST_PROCESS_NAME,
        "enable": False,
        "paras": [
            {"name": "bh_world", "value": [0.0, 0.0, 0.0, 1.65], "range": [-1000000.0, 1000000.0]},
            {"name": "bh_ctrl", "value": [1.0, 10.0, 1.777, 0.0], "range": [0.0, 1000.0]},
        ],
        "pass_array": [
            {
                "render_target": {"width": 1.0, "height": 1.0},
                "material": "endernet_singularity_lens",
                "depth_enable": True,
            }
        ],
    }


class MultiblockVfxClient(object):
    """管理所有已加载多方块的自由模型着色器与奇点引力透镜后处理。"""

    def __init__(self, bus, events, tick_event):
        if events not in _EVENT_CLASSES:
            _EVENT_CLASSES[events] = build_event_classes(events)
        self.req_cls, self.upd_cls = _EVENT_CLASSES[events]
        self.bus = bus
        self.tick_event = tick_event
        #: {entry_id: {"entry": dict, "model": int}}
        self._models = {}
        self._entries = {}
        self._post_added = False
        self._post_enabled = False
        self._model_comp = None
        self._post_comp = None
        self._audio_comp = None
        self._started = False
        self._tick_count = 0
        # 奇点黑洞平滑缓冲状态：避免距离临界、加载或状态变化时突然跳变
        self._last_tick_time = None
        self._lens_target_id = None
        self._lens_pos = (0.0, 0.0, 0.0)
        self._lens_radius = 1.65
        self._lens_strength = 0.0
        self._lens_blend = 0.0
        self._lens_dist = MAX_LENS_DISTANCE
        # 奇点循环环境音效状态（含延迟停止队列以规避 7 帧内 StopCustomMusicById 失效问题）
        self._audio_music_id = None
        self._audio_target_id = None
        self._audio_profile = None
        self._audio_started_tick = -AUDIO_MIN_STOP_TICKS
        self._audio_retry_after = 0.0
        self._audio_pending_stops = []

    def _get_model_comp(self):
        if self._model_comp is None:
            from mod.client.extraClientApi import GetEngineCompFactory, GetLevelId
            self._model_comp = GetEngineCompFactory().CreateModel(GetLevelId())
        return self._model_comp

    def _get_post_comp(self):
        if self._post_comp is None:
            from mod.client.extraClientApi import GetEngineCompFactory, GetLevelId
            self._post_comp = GetEngineCompFactory().CreatePostProcess(GetLevelId())
        return self._post_comp

    def _get_audio_comp(self):
        if self._audio_comp is None:
            from mod.client.extraClientApi import GetEngineCompFactory, GetLevelId
            self._audio_comp = GetEngineCompFactory().CreateCustomAudio(GetLevelId())
        return self._audio_comp

    def _player_pos_or(self, fallback_pos):
        try:
            from mod.client.extraClientApi import GetEngineCompFactory, GetLocalPlayerId
            pos = GetEngineCompFactory().CreatePos(GetLocalPlayerId()).GetPos()
            if pos and len(pos) >= 3:
                return (float(pos[0]), float(pos[1]), float(pos[2]))
        except Exception:
            pass
        return fallback_pos

    def _flush_pending_audio_stops(self, force=False):
        if not self._audio_pending_stops:
            return
        remaining = []
        comp = None
        for mid, started_tick in self._audio_pending_stops:
            if force or (self._tick_count - started_tick) >= AUDIO_MIN_STOP_TICKS:
                try:
                    if comp is None:
                        comp = self._get_audio_comp()
                    comp.StopCustomMusicById(mid, 0.0 if force else AUDIO_FADE_OUT_SEC)
                except Exception:
                    pass
            else:
                remaining.append((mid, started_tick))
        self._audio_pending_stops = remaining

    def _request_stop_active_audio(self, force=False):
        mid = self._audio_music_id
        if not mid:
            return
        started_tick = self._audio_started_tick
        self._audio_music_id = None
        self._audio_target_id = None
        self._audio_profile = None
        if force or (self._tick_count - started_tick) >= AUDIO_MIN_STOP_TICKS:
            try:
                self._get_audio_comp().StopCustomMusicById(
                    mid, 0.0 if force else AUDIO_FADE_OUT_SEC
                )
            except Exception:
                pass
        else:
            self._audio_pending_stops.append((mid, started_tick))

    def _update_singularity_audio(self, nearest_audio, now):
        self._flush_pending_audio_stops(force=False)
        if nearest_audio is None:
            self._request_stop_active_audio(force=False)
            return

        eid, px, py, pz, raw_strength, tier, player_dist = nearest_audio
        profile_key, volume, pitch = _singularity_audio_profile(raw_strength, tier)

        if self._audio_music_id is not None:
            should_stop = False
            if self._audio_target_id != eid:
                # 切到更近的另一座奇点，或原奇点已失效/超出距离
                should_stop = True
            elif player_dist >= AUDIO_STOP_DISTANCE:
                should_stop = True
            elif (
                self._audio_profile != profile_key
                and (self._tick_count - self._audio_started_tick) >= AUDIO_MIN_STOP_TICKS
            ):
                should_stop = True
            if should_stop:
                self._request_stop_active_audio(force=False)

        if self._audio_music_id is None and player_dist <= AUDIO_START_DISTANCE and now >= self._audio_retry_after:
            try:
                mid = self._get_audio_comp().PlayCustomMusic(
                    SINGULARITY_SOUND_NAME,
                    (px, py, pz),
                    volume,
                    pitch,
                    True,
                    None,
                )
            except Exception:
                mid = None
            if _is_valid_music_id(mid):
                self._audio_music_id = str(mid)
                self._audio_target_id = eid
                self._audio_profile = profile_key
                self._audio_started_tick = self._tick_count
                self._audio_retry_after = 0.0
            else:
                self._audio_retry_after = now + AUDIO_RETRY_COOLDOWN

    def _ensure_post_process(self):
        if self._post_added:
            return True
        try:
            comp = self._get_post_comp()
            comp.AddPostProcess(_post_process_definition(), -1)
            self._post_added = True
            self._post_enabled = False
            return True
        except Exception:
            return False

    def _set_post_enabled(self, enabled):
        if not self._post_added:
            if not enabled:
                return
            if not self._ensure_post_process():
                return
        if self._post_enabled == bool(enabled):
            return
        try:
            self._get_post_comp().SetEnableByName(POST_PROCESS_NAME, bool(enabled))
            self._post_enabled = bool(enabled)
        except Exception:
            pass

    def _camera_pos_dim_aspect(self):
        from mod.client.extraClientApi import GetEngineCompFactory, GetLevelId, GetLocalPlayerId
        from ....tooldelta.api.client.player import GetPlayerDimensionId

        cf = GetEngineCompFactory()
        lid = GetLevelId()
        cam_pos = None
        try:
            cam_pos = cf.CreateCamera(lid).GetPosition()
        except Exception:
            cam_pos = None
        if not cam_pos:
            try:
                cam_pos = cf.CreatePos(GetLocalPlayerId()).GetPos()
            except Exception:
                cam_pos = (0.0, 0.0, 0.0)
        try:
            dim = int(GetPlayerDimensionId())
        except Exception:
            dim = 0
        aspect = 16.0 / 9.0
        try:
            size = cf.CreateGame(lid).GetScreenSize()
            if size and size[1] > 0:
                aspect = float(size[0]) / float(size[1])
        except Exception:
            pass
        return (float(cam_pos[0]), float(cam_pos[1]), float(cam_pos[2])), dim, aspect

    def receive(self, event):
        payload = getattr(event, "payload", None) or {}
        raw = payload.get("entries")
        if not isinstance(raw, list):
            return
        self.apply_entries(raw)

    def apply_entries(self, entries):
        desired = {}
        for item in entries:
            if not isinstance(item, dict) or not item.get("id"):
                continue
            eid = str(item["id"])
            kind = item.get("kind")
            if kind == "nano_matrix" and not item.get("active"):
                continue
            if kind == "singularity" and float(item.get("strength", 0.0)) <= 0.05:
                continue
            desired[eid] = item

        comp = self._get_model_comp()
        for old_id in list(self._models.keys()):
            if old_id not in desired or self._models[old_id]["entry"].get("kind") != desired[old_id].get("kind") or self._models[old_id]["entry"].get("dim") != desired[old_id].get("dim"):
                rec = self._models.pop(old_id)
                if rec.get("model"):
                    try:
                        comp.RemoveFreeModel(rec["model"])
                    except Exception:
                        pass

        for eid, item in desired.items():
            rec = self._models.get(eid)
            kind = item["kind"]
            dim = int(item.get("dim", 0))
            pos = item["pos"]
            radius = float(item.get("radius", 1.5))
            strength = float(item.get("strength", 1.0))
            tier = float(item.get("tier", 1))
            if rec is None:
                # 奇点主效果由深度感知后处理一体化渲染（黑洞+吸积盘+周边方块扭曲）；仅在后处理不可用时创建兜底自由模型
                if kind == "singularity" and self._ensure_post_process():
                    rec = {"model": None, "entry": item}
                    self._models[eid] = rec
                else:
                    model_name = "endernet_singularity_bh" if kind == "singularity" else "endernet_nanite_swarm"
                    try:
                        mid = comp.CreateFreeModel(model_name, dim)
                    except Exception:
                        mid = None
                    if not mid:
                        continue
                    rec = {"model": mid, "entry": item}
                    self._models[eid] = rec
            else:
                rec["entry"] = item

            mid = rec["model"]
            if not mid:
                continue
            ext = 4.5 if kind == "singularity" else 4.0
            try:
                comp.SetFreeModelPos(mid, float(pos[0]), float(pos[1]), float(pos[2]))
                comp.SetFreeModelBoundingBox(mid, (-ext, -ext, -ext), (ext, ext, ext))
                if kind == "singularity":
                    comp.SetExtraUniformValue(mid, 1, (radius, strength, tier, 1.0))
                else:
                    speed = 1.35 if tier >= 2.0 else 1.0
                    comp.SetExtraUniformValue(mid, 1, (radius, speed, strength, tier))
            except Exception:
                pass

        self._entries = desired

    def tick(self, _event=None):
        self._tick_count += 1
        now = time.time()
        if self._last_tick_time is None:
            dt = 0.05
        else:
            dt = max(0.001, min(0.25, now - self._last_tick_time))
        self._last_tick_time = now

        if not self._models and self._lens_blend <= LENS_ACTIVE_EPSILON:
            self._lens_blend = 0.0
            self._lens_target_id = None
            self._set_post_enabled(False)
            self._update_singularity_audio(None, now)
            return
        cam_pos, dim, aspect = self._camera_pos_dim_aspect()
        cx, cy, cz = cam_pos
        plx, ply, plz = self._player_pos_or(cam_pos)
        comp = self._get_model_comp()

        nearest = None
        nearest_d2 = MAX_LENS_DISTANCE * MAX_LENS_DISTANCE
        nearest_audio = None
        nearest_audio_d2 = (AUDIO_STOP_DISTANCE + 4.0) * (AUDIO_STOP_DISTANCE + 4.0)
        anim_t = float(now % 3600.0)
        for eid, rec in self._models.items():
            entry = rec["entry"]
            kind = entry.get("kind")
            if int(entry.get("dim", 0)) != dim:
                continue
            if kind == "nano_matrix":
                if rec.get("model"):
                    try:
                        comp.SetExtraUniformValue(rec["model"], 2, (anim_t, 0.0, 0.0, 0.0))
                    except Exception:
                        pass
                continue
            if kind != "singularity":
                continue
            px, py, pz = float(entry["pos"][0]), float(entry["pos"][1]), float(entry["pos"][2])
            dx = cx - px
            dy = cy - py
            dz = cz - pz
            if rec.get("model"):
                try:
                    comp.SetExtraUniformValue(rec["model"], 2, (dx, dy, dz, 0.0))
                except Exception:
                    pass
            d2 = dx * dx + dy * dy + dz * dz
            raw_strength = float(entry.get("strength", 0.0))
            if d2 < nearest_d2 and raw_strength > 0.05:
                nearest_d2 = d2
                nearest = (eid, px, py, pz, float(entry.get("radius", 1.65)), raw_strength, math.sqrt(d2))
            if raw_strength > 0.05:
                pdx = plx - px
                pdy = ply - py
                pdz = plz - pz
                pd2 = pdx * pdx + pdy * pdy + pdz * pdz
                if pd2 < nearest_audio_d2:
                    nearest_audio_d2 = pd2
                    nearest_audio = (
                        eid,
                        px,
                        py,
                        pz,
                        raw_strength,
                        int(entry.get("tier", 1)),
                        math.sqrt(pd2),
                    )

        self._update_singularity_audio(nearest_audio, now)

        # 缓冲动画：距离渐隐 + 时间指数平滑（展开/坍缩/切换目标均无硬跳变）
        if nearest is not None:
            eid, px, py, pz, radius, raw_strength, dist = nearest
            dist_fade = 1.0 - _smoothstep(FADE_START_DISTANCE, MAX_LENS_DISTANCE, dist)
            if self._lens_target_id is not None and self._lens_target_id != eid and self._lens_blend > 0.02:
                # 切换到另一座奇点前，先把当前奇点平滑坍缩到 0 再展开新奇点
                target_blend = 0.0
                target_strength = self._lens_strength
            else:
                self._lens_target_id = eid
                self._lens_pos = (px, py, pz)
                self._lens_radius = radius
                self._lens_dist = dist
                target_blend = dist_fade
                target_strength = raw_strength
        else:
            target_blend = 0.0
            target_strength = self._lens_strength

        rate = LENS_FADE_IN_RATE if target_blend > self._lens_blend else LENS_FADE_OUT_RATE
        alpha = 1.0 - math.exp(-dt * rate)
        self._lens_blend += (target_blend - self._lens_blend) * alpha
        self._lens_strength += (target_strength - self._lens_strength) * alpha
        if self._lens_blend < LENS_ACTIVE_EPSILON and target_blend <= 0.0:
            self._lens_blend = 0.0
            if nearest is None or (self._lens_target_id is not None and self._lens_target_id != nearest[0]):
                self._lens_target_id = None

        if self._lens_blend > LENS_ACTIVE_EPSILON:
            px, py, pz = self._lens_pos
            if self._ensure_post_process():
                self._set_post_enabled(True)
                try:
                    pcomp = self._get_post_comp()
                    pcomp.SetParameter(POST_PROCESS_NAME, "bh_world", [px, py, pz, self._lens_radius])
                    pcomp.SetParameter(
                        POST_PROCESS_NAME,
                        "bh_ctrl",
                        [max(0.0, self._lens_strength), self._lens_dist, aspect, min(1.0, self._lens_blend)],
                    )
                except Exception:
                    pass
        else:
            self._set_post_enabled(False)

    def start(self):
        if self._started:
            return
        self.bus.ListenEvent(self.upd_cls, 0)(self.receive)
        self.bus.ListenEvent(self.tick_event, 0)(self.tick)
        self._started = True
        try:
            self.req_cls({}).send()
        except Exception:
            pass

    def stop(self):
        if not self._started:
            return
        self.bus.RemoveEventListener(self.upd_cls, self.receive, 0)
        self.bus.RemoveEventListener(self.tick_event, self.tick, 0)
        self._set_post_enabled(False)
        self._request_stop_active_audio(force=True)
        self._flush_pending_audio_stops(force=True)
        if self._audio_comp is not None:
            try:
                self._audio_comp.StopCustomMusic(SINGULARITY_SOUND_NAME, 0.0)
            except Exception:
                pass
        if self._models and self._model_comp is not None:
            for rec in self._models.values():
                if rec.get("model"):
                    try:
                        self._model_comp.RemoveFreeModel(rec["model"])
                    except Exception:
                        pass
        self._models.clear()
        self._entries.clear()
        self._last_tick_time = None
        self._lens_target_id = None
        self._lens_blend = 0.0
        self._lens_strength = 0.0
        self._audio_retry_after = 0.0
        self._started = False

    def diagnostics(self):
        return {
            "started": self._started,
            "models": len(self._models),
            "post_added": self._post_added,
            "post_enabled": self._post_enabled,
            "audio_active": bool(self._audio_music_id),
            "audio_target": self._audio_target_id,
            "audio_pending_stops": len(self._audio_pending_stops),
            "ticks": self._tick_count,
        }


def start_multiblock_vfx():
    global _SERVICE
    from ....tooldelta import events
    from ....tooldelta.events.client import OnScriptTickClient
    from ....tooldelta.events.event_bus import GetMCClientEventBus

    stop_multiblock_vfx()
    _SERVICE = MultiblockVfxClient(GetMCClientEventBus(), events, OnScriptTickClient)
    _SERVICE.start()


def stop_multiblock_vfx():
    global _SERVICE
    if _SERVICE is not None:
        _SERVICE.stop()
        _SERVICE = None


def get_multiblock_vfx():
    return _SERVICE
