# coding=utf-8
"""奇点稳定器黑洞波动着色器与循环环境音效离线测试。"""

import io
import json
import os
import re
import unittest

import testsupport  # noqa: F401

from endernet.client.channels.multiblock_vfx import (
    AUDIO_MIN_STOP_TICKS,
    AUDIO_START_DISTANCE,
    AUDIO_STOP_DISTANCE,
    SINGULARITY_SOUND_NAME,
    MultiblockVfxClient,
    _is_valid_music_id,
    _singularity_audio_profile,
)

REPO = testsupport.REPO_ROOT
RP_ROOT = os.path.join(REPO, "endernet_rp")


class _FakeEvent(object):
    def send(self, *args, **kwargs):
        pass


class _FakeEventsModule(object):
    CustomC2SEvent = _FakeEvent
    CustomS2CEvent = _FakeEvent


class _FakeBus(object):
    def __init__(self):
        self.listeners = []

    def ListenEvent(self, event_cls, priority):
        def _reg(fn):
            self.listeners.append((event_cls, fn, priority))
            return fn
        return _reg

    def RemoveEventListener(self, event_cls, fn, priority):
        self.listeners = [
            item for item in self.listeners
            if item != (event_cls, fn, priority)
        ]


class _FakeModelComp(object):
    def __init__(self):
        self.removed = []

    def RemoveFreeModel(self, mid):
        self.removed.append(mid)


class _FakePostComp(object):
    def __init__(self):
        self.added = []
        self.enabled = False
        self.params = {}

    def AddPostProcess(self, definition, idx):
        self.added.append((definition, idx))
        return True

    def SetEnableByName(self, name, enabled):
        self.enabled = bool(enabled)

    def SetParameter(self, name, param, value):
        self.params[(name, param)] = list(value)


class _FakeAudioComp(object):
    def __init__(self, next_ids=None):
        self.played = []
        self.stopped_by_id = []
        self.stopped_by_name = []
        self._next_ids = list(next_ids) if next_ids is not None else []
        self._seq = 0

    def PlayCustomMusic(self, name, pos, volume, pitch, loop, entity_id):
        self.played.append((name, pos, volume, pitch, loop, entity_id))
        if self._next_ids:
            return self._next_ids.pop(0)
        self._seq += 1
        return "mid_%d" % self._seq

    def StopCustomMusicById(self, music_id, fade):
        self.stopped_by_id.append((music_id, fade))
        return True

    def StopCustomMusic(self, name, fade):
        self.stopped_by_name.append((name, fade))
        return True


def _make_client(audio_comp=None):
    client = MultiblockVfxClient(_FakeBus(), _FakeEventsModule(), "tick")
    client._model_comp = _FakeModelComp()
    client._post_comp = _FakePostComp()
    client._audio_comp = audio_comp if audio_comp is not None else _FakeAudioComp()
    return client


def _singularity_entry(eid="0:10,70,10", dim=0, pos=(10.0, 72.0, 10.0), strength=1.0, tier=4, radius=1.65):
    return {
        "id": eid,
        "dim": dim,
        "kind": "singularity",
        "pos": list(pos),
        "state": "ONLINE" if strength >= 0.8 else "BUFFERING",
        "active": strength >= 0.35,
        "tier": tier,
        "radius": radius,
        "strength": strength,
    }


class SingularityShaderAndAudioAssetTests(unittest.TestCase):
    def test_singularity_shaders_use_210s_integer_harmonics_and_fluctuations(self):
        lens_path = os.path.join(RP_ROOT, "shaders", "glsl", "endernet_singularity_lens.fragment")
        bh_path = os.path.join(RP_ROOT, "shaders", "glsl", "endernet_singularity_bh.fragment")
        with io.open(lens_path, "r", encoding="utf-8") as handle:
            lens = handle.read()
        with io.open(bh_path, "r", encoding="utf-8") as handle:
            bh = handle.read()

        # 必须具备 210 秒无缝时间基频以及多谐波波动项
        for text, label in ((lens, "lens"), (bh, "bh")):
            self.assertIn("6.2831853 / 210.0", text, label)
            self.assertIn("breathe", text, label)
            self.assertIn("ringShimmer", text, label)
            # 所有 tBase * N 倍率必须为整数（避免 210 秒边界回绕跳变）
            for match in re.finditer(r"tBase\s*\*\s*([0-9]+(?:\.[0-9]+)?)", text):
                val = float(match.group(1))
                self.assertEqual(val, float(int(val)), "%s 中 tBase 乘数非整数: %s" % (label, match.group(0)))

        # 主后处理着色器需包含视界角向波动、中心悬浮脉动、吸积盘波浪与时空引力波纹
        for token in ("bhSway", "ehAngular", "rWave", "gravWave1", "diskWaveY", "crossFlow"):
            self.assertIn(token, lens)
        # 避免 GLSL ES 1.00 中对负数调用 pow(x, 2.0)
        self.assertNotIn("pow(", lens)

    def test_singularity_sound_definition_and_ogg_asset(self):
        defs_path = os.path.join(RP_ROOT, "sounds", "sound_definitions.json")
        with io.open(defs_path, "r", encoding="utf-8") as handle:
            payload = json.load(handle)

        defs = payload["sound_definitions"]
        self.assertIn(SINGULARITY_SOUND_NAME, defs)
        entry = defs[SINGULARITY_SOUND_NAME]
        self.assertEqual(entry.get("category"), "block")
        self.assertGreater(float(entry.get("max_distance", 0.0)), AUDIO_START_DISTANCE)
        sounds = entry.get("sounds", [])
        self.assertTrue(sounds)
        first = sounds[0]
        self.assertFalse(first.get("stream", False), "循环短音效不应启用 stream 以防循环停顿")
        ogg_rel = first["name"] + ".ogg"
        ogg_path = os.path.join(RP_ROOT, *ogg_rel.split("/"))
        self.assertTrue(os.path.isfile(ogg_path), "缺少奇点音效文件: %s" % ogg_path)
        with open(ogg_path, "rb") as handle:
            head = handle.read(4)
        self.assertEqual(head, b"OggS")


class SingularityAudioLifecycleTests(unittest.TestCase):
    def test_valid_music_id_rejects_netease_error_codes(self):
        for bad in (None, "", "-1", "-2", "-3", "-4", "-5", "-6", -6, 0, False, True):
            self.assertFalse(_is_valid_music_id(bad), repr(bad))
        for good in ("1", "music_42", 7):
            self.assertTrue(_is_valid_music_id(good), repr(good))

    def test_audio_profile_scales_with_tier_and_strength(self):
        key_big, vol_big, pitch_big = _singularity_audio_profile(1.0, 4)
        key_small, vol_small, pitch_small = _singularity_audio_profile(1.0, 1)
        key_buf, vol_buf, _pitch_buf = _singularity_audio_profile(0.55, 4)
        self.assertNotEqual(key_big, key_small)
        self.assertLess(pitch_big, pitch_small, "大型奇点应具备更深沉的基频")
        self.assertGreater(vol_big, vol_buf)
        self.assertEqual(vol_big, vol_small)
        self.assertNotEqual(key_big, key_buf)

    def test_hysteresis_start_hold_and_stop(self):
        audio = _FakeAudioComp()
        client = _make_client(audio)
        client.apply_entries([_singularity_entry(pos=(0.0, 70.0, 0.0))])
        pos_box = [(20.0, 70.0, 0.0)]
        client._camera_pos_dim_aspect = lambda: (pos_box[0], 0, 1.777)
        client._player_pos_or = lambda _fb: pos_box[0]

        # 20 格处不启动
        client.tick()
        self.assertEqual(audio.played, [])
        self.assertFalse(client.diagnostics()["audio_active"])

        # 进入 12 格（<= AUDIO_START_DISTANCE）启动循环音效
        pos_box[0] = (12.0, 70.0, 0.0)
        client.tick()
        self.assertEqual(len(audio.played), 1)
        self.assertEqual(audio.played[0][0], SINGULARITY_SOUND_NAME)
        self.assertTrue(audio.played[0][4], "必须启用 loop=True")
        self.assertIsNone(audio.played[0][5])
        self.assertTrue(client.diagnostics()["audio_active"])

        # 走到 17 格（介于 START 与 STOP 之间）：滞回保持播放，不停止也不重播
        pos_box[0] = (17.0, 70.0, 0.0)
        for _ in range(AUDIO_MIN_STOP_TICKS):
            client.tick()
        self.assertEqual(len(audio.played), 1)
        self.assertEqual(audio.stopped_by_id, [])

        # 超过 AUDIO_STOP_DISTANCE（20 格）且已超过最小保持帧数：平滑停止
        pos_box[0] = (AUDIO_STOP_DISTANCE + 1.0, 70.0, 0.0)
        client.tick()
        self.assertEqual(len(audio.stopped_by_id), 1)
        self.assertEqual(audio.stopped_by_id[0][0], "mid_1")
        self.assertFalse(client.diagnostics()["audio_active"])

    def test_early_stop_is_deferred_past_netease_7_frame_hazard(self):
        audio = _FakeAudioComp()
        client = _make_client(audio)
        client.apply_entries([_singularity_entry(pos=(0.0, 70.0, 0.0))])
        pos_box = [(5.0, 70.0, 0.0)]
        client._camera_pos_dim_aspect = lambda: (pos_box[0], 0, 1.777)
        client._player_pos_or = lambda _fb: pos_box[0]

        # 第 1 tick 启动
        client.tick()
        self.assertEqual(len(audio.played), 1)

        # 第 2 tick 奇点立刻拆除（仅经过 1 tick < AUDIO_MIN_STOP_TICKS）
        client.apply_entries([])
        client.tick()
        # 不能立即 StopCustomMusicById，应进入延迟队列
        self.assertEqual(audio.stopped_by_id, [])
        self.assertEqual(client.diagnostics()["audio_pending_stops"], 1)

        # 推进到满 AUDIO_MIN_STOP_TICKS 后自动冲刷停止
        for _ in range(AUDIO_MIN_STOP_TICKS):
            client.tick()
        self.assertEqual(len(audio.stopped_by_id), 1)
        self.assertEqual(audio.stopped_by_id[0][0], "mid_1")
        self.assertEqual(client.diagnostics()["audio_pending_stops"], 0)

    def test_error_code_triggers_backoff_and_shutdown_stops_all(self):
        audio = _FakeAudioComp(next_ids=["-6", "mid_ok"])
        client = _make_client(audio)
        client.start()
        client.apply_entries([_singularity_entry(pos=(0.0, 70.0, 0.0))])
        client._camera_pos_dim_aspect = lambda: ((8.0, 70.0, 0.0), 0, 1.777)
        client._player_pos_or = lambda _fb: (8.0, 70.0, 0.0)

        # 第一次返回 -6，不记为激活，并进入退避冷却
        client.tick()
        self.assertEqual(len(audio.played), 1)
        self.assertFalse(client.diagnostics()["audio_active"])

        # 冷却期内连续 tick 不重复刷接口
        client.tick()
        self.assertEqual(len(audio.played), 1)

        # 冷却结束后重试成功
        client._audio_retry_after = 0.0
        client.tick()
        self.assertEqual(len(audio.played), 2)
        self.assertTrue(client.diagnostics()["audio_active"])

        # stop() 清理立即强制停音并按名称兜底停音
        client.stop()
        self.assertEqual(len(audio.stopped_by_id), 1)
        self.assertEqual(audio.stopped_by_id[0], ("mid_ok", 0.0))
        self.assertEqual(audio.stopped_by_name, [(SINGULARITY_SOUND_NAME, 0.0)])


if __name__ == "__main__":
    unittest.main()
