# coding=utf-8
"""设备界面数据（2026-11-18）：线上消息、上行发布与去重、各类数据行、客户端能量条的口径、
信息屏的右键打开。

能量条画「供能满足度」= 本刻实供 ÷ 网络需求（作者 2026-11-18 定）：接入口与发电机缺多少补多少，
所以正常时满格，供不上时按比例变红。
"""

import json
import unittest

import testsupport  # noqa: F401  (放进 sys.path)
from endernet.client.ui.devices import info_gauges
from endernet.common import protocol
from endernet.common.definitions import CONTAINER_SCREENS, INFO_SCREENS, TERMINAL_SCREENS
from endernet.common.identity import DeviceRef, NodeKey
from endernet.common.protocol import (
    MSG_DEVICE_INFO,
    DeviceInfoMessage,
    SessionOpen,
    SyncEnvelope,
    VIEW_DEVICE,
)
from endernet.server.sync import device_info
from endernet.server.sync.sessions import SessionContext
from endernet.server.sync.terminal import TerminalSyncHub

from test_rate_limit import _FakeClockFixture, _FakeEvent, _FakeQueue, _FakeRegistry

ENERGY = {"demand": 40, "supplied": 40, "own": 4, "stored": 48000, "power_ok": True}


def info_view(ref, **overrides):
    view = {
        "device_id": "endernet:storage_driver",
        "generation": ref.generation,
        "energy": dict(ENERGY),
        "rows": [],
        "progress": None,
    }
    view.update(overrides)
    return view


class TestMessage(unittest.TestCase):
    def roundtrip(self, message):
        wire = json.loads(json.dumps(message.to_dict()))
        return protocol.decode_sync_message(wire)

    def test_roundtrip_keeps_every_field(self):
        message = DeviceInfoMessage("endernet:transcriber", 3, energy=ENERGY,
                                    rows=[["状态", "正在转写"]], progress=1.0)
        back = self.roundtrip(message)
        self.assertEqual(back.to_dict(), message.to_dict())
        self.assertEqual(back.kind, MSG_DEVICE_INFO)

    def test_a_device_outside_any_network_carries_no_energy(self):
        back = self.roundtrip(DeviceInfoMessage("endernet:storage_driver", 1))
        self.assertIsNone(back.energy)
        self.assertEqual(back.rows, [])

    def test_bad_shapes_are_rejected(self):
        base = DeviceInfoMessage("endernet:storage_driver", 1, energy=ENERGY).to_dict()
        bad = []
        for field, value in (("demand", -1), ("supplied", True), ("stored", 1.5)):
            data = json.loads(json.dumps(base))
            data["energy"][field] = value
            bad.append(data)
        data = json.loads(json.dumps(base))
        data["energy"]["power_ok"] = "yes"
        bad.append(data)
        data = json.loads(json.dumps(base))
        del data["energy"]["own"]
        bad.append(data)
        data = json.loads(json.dumps(base))
        data["rows"] = [["a", "b"]] * (protocol.DEVICE_INFO_MAX_ROWS + 1)
        bad.append(data)
        data = json.loads(json.dumps(base))
        data["rows"] = [["只有名目"]]
        bad.append(data)
        for progress in (1.5, -0.1, True, "1"):
            data = json.loads(json.dumps(base))
            data["progress"] = progress
            bad.append(data)
        for data in bad:
            with self.assertRaises((TypeError, ValueError)):
                protocol.decode_sync_message(data)


class TestRows(unittest.TestCase):
    def test_energy_part_drops_values_that_are_not_counts(self):
        energy = device_info.energy_part(
            {"demand_total": 40, "supply_total": 36}, object(), None, -5)
        self.assertEqual(energy, {"demand": 40, "supplied": 36, "own": None,
                                  "stored": None, "power_ok": None})

    def test_controller_rows(self):
        rows = device_info.controller_rows("运行中", 12, 2, ENERGY)
        self.assertEqual(rows, [["网络状态", "运行中"], ["设备", "12 台"], ["供能设备", "2 台"],
                                ["需求 / 实供", "40 / 40 EN/t"]])
        self.assertEqual(device_info.controller_rows("", 0, 0, None)[3][1], device_info.UNKNOWN_TEXT)

    def test_energy_input_rows_convert_at_the_definition_rate(self):
        rows = device_info.input_rows(12801, 2, 24)
        self.assertEqual(rows, [["缓存", "12801 FE"], ["折合", "6400 EN"], ["换算", "2 FE = 1 EN"],
                                ["本刻供给", "24 EN/t"]])
        self.assertEqual(device_info.input_rows(None, 2, None)[0], ["缓存", "未接入外部能源"])

    def test_every_row_set_fits_the_screen(self):
        for rows in (device_info.controller_rows("运行中", 1, 1, ENERGY),
                     device_info.processor_rows("运行中", True, 32),
                     device_info.connector_rows("运行中", 4, 1),
                     device_info.source_rows(1000, ENERGY),
                     device_info.input_rows(10, 2, 5)):
            self.assertLessEqual(len(rows), protocol.DEVICE_INFO_MAX_ROWS)
            DeviceInfoMessage("endernet:storage_driver", 1, rows=rows)

    def test_read_info_guards(self):
        ref = DeviceRef(NodeKey(0, 1, 2, 3), 4)

        def boom(_ref):
            raise RuntimeError("读表失败")

        self.assertIsNone(device_info.read_info(ref, boom))
        self.assertIsNone(device_info.read_info(ref, lambda _ref: None))
        self.assertIsNone(device_info.read_info(ref, lambda _ref: info_view(ref, generation=3)))
        self.assertIsNone(device_info.read_info(ref, lambda _ref: info_view(ref, device_id="")))
        self.assertEqual(device_info.read_info(ref, lambda _ref: info_view(ref))["generation"], 4)


class FakePort(object):
    def __init__(self):
        self.sent = []

    def send(self, player_id, payload):
        self.sent.append((player_id, payload))
        return True


class TestPublish(unittest.TestCase):
    def setUp(self):
        self.port = FakePort()
        self.device = DeviceRef(NodeKey(0, 10, 64, 0), 1)
        self.view = info_view(self.device)
        self.hub = TerminalSyncHub(info_of=self._info_of, context_of=self._context_of, port=self.port)

    def _info_of(self, device_ref):
        if isinstance(self.view, BaseException):
            raise self.view
        return self.view

    def _context_of(self, player_id, device_ref):
        return SessionContext(player_id, device_ref, "net-1", "epoch-1", "master-1",
                              network_workable=True, player_dimension=0,
                              player_position=device_ref.node_key.as_tuple())

    def open_view(self):
        reply = self.hub.handle(SyncEnvelope(SessionOpen("r1", self.device, 0), view_kind=VIEW_DEVICE), "p1")
        return self.hub.registry.get(reply.session_id)

    def infos(self):
        return [payload["message"] for _pid, payload in self.port.sent
                if payload.get("message", {}).get("kind") == MSG_DEVICE_INFO]

    def test_first_frame_sends_and_unchanged_frames_do_not(self):
        self.open_view()
        self.hub.tick()
        self.hub.tick()
        self.assertEqual(len(self.infos()), 1)
        self.assertEqual(self.infos()[0]["energy"], ENERGY)

    def test_a_change_is_sent_again(self):
        self.open_view()
        self.hub.tick()
        self.view = info_view(self.device, energy=dict(ENERGY, supplied=20, power_ok=False))
        self.hub.tick()
        self.assertEqual([info["energy"]["supplied"] for info in self.infos()], [40, 20])

    def test_failed_or_stale_reads_send_nothing(self):
        self.open_view()
        self.view = RuntimeError("读表失败")
        self.hub.tick()
        self.view = info_view(self.device, generation=2)
        self.hub.tick()
        self.assertEqual(self.infos(), [])

    def test_closing_the_session_drops_the_bookkeeping(self):
        session = self.open_view()
        self.hub.tick()
        self.assertEqual(self.hub.info.count(), 1)
        self.hub.close_session(session.session_id, "closed")
        self.assertEqual(self.hub.info.count(), 0)
        self.assertEqual(self.hub.diagnostics()["device_info"]["published"], 1)


class TestGauges(unittest.TestCase):
    def test_powered_network_shows_a_full_bar(self):
        self.assertEqual(info_gauges.supply_level(ENERGY), (1.0, info_gauges.LEVEL_OK))
        self.assertEqual(info_gauges.supply_level(dict(ENERGY, demand=0, supplied=0)),
                         (1.0, info_gauges.LEVEL_OK))

    def test_brownout_shows_the_supplied_share_in_red(self):
        energy = dict(ENERGY, supplied=10, power_ok=False)
        self.assertEqual(info_gauges.supply_level(energy), (0.25, info_gauges.LEVEL_SHORT))
        # 无供能设备、网络总需求为 0 且断电时必须报供能不足 0%，不能误显示 100% 满格紫条
        self.assertEqual(
            info_gauges.supply_level(dict(ENERGY, demand=0, supplied=0, power_ok=False)),
            (0.0, info_gauges.LEVEL_SHORT),
        )

    def test_unknown_or_outside_shows_an_empty_bar(self):
        self.assertEqual(info_gauges.supply_level(dict(ENERGY, power_ok=None)), (0.0, None))
        self.assertEqual(info_gauges.supply_level(None), (0.0, None))

    def test_duration_text(self):
        self.assertEqual(info_gauges.duration_text(48000, 40), "约 1 分钟")
        self.assertEqual(info_gauges.duration_text(400, 40), "约 0 秒")
        self.assertEqual(info_gauges.duration_text(40 * 20 * 7200, 40), "约 2 小时")

    def test_tip_lists_demand_own_and_storage(self):
        tip = info_gauges.energy_tip(ENERGY)
        for text in ("100%", "40 EN/t", "本机耗能： §f4 EN/t", "网络储能", "约 1 分钟"):
            self.assertIn(text, tip)
        self.assertIn("待定", info_gauges.energy_tip(dict(ENERGY, own=None)))
        self.assertEqual(info_gauges.energy_tip(None), "§7未入网")

    def test_signature_ignores_disabled_widgets(self):
        """未启用能量条时，仅 energy 变化的更新不应命中脏签名或重写控件。"""
        class _FakeControl(object):
            def __init__(self):
                self._vars = {}
                self.texts = []
                self.clips = []
                self.visibles = []
                self.children = {}

            def __getitem__(self, key):
                return self.children.setdefault(key, _FakeControl())

            def asImage(self):
                return self

            def asLabel(self):
                return self

            def SetText(self, text):
                self.texts.append(text)

            def SetSpriteClipRatio(self, direction, ratio):
                self.clips.append((direction, ratio))

            def SetPropertyBag(self, bag):
                pass

            def SetVisible(self, flag):
                self.visibles.append(flag)

        class _FakeScreen(object):
            def __init__(self):
                self.elements = {}

            def GetElement(self, path):
                return self.elements.setdefault(path, _FakeControl())

        screen = _FakeScreen()
        gauges = info_gauges.DeviceInfoGauges(
            screen, "/bg", power=False, progress=True, summary=True, rows=0)
        msg1 = protocol.DeviceInfoMessage(
            "endernet:transcriber", 1,
            energy=dict(ENERGY, stored=1000),
            rows=[["状态", "空闲"]],
            progress=0.0,
        )
        msg2 = protocol.DeviceInfoMessage(
            "endernet:transcriber", 1,
            energy=dict(ENERGY, stored=2000, demand=80, supplied=80),
            rows=[["状态", "空闲"]],
            progress=0.0,
        )
        msg3 = protocol.DeviceInfoMessage(
            "endernet:transcriber", 1,
            energy=dict(ENERGY, stored=3000),
            rows=[["状态", "转写中"]],
            progress=1.0,
        )
        self.assertTrue(gauges.update(msg1))
        self.assertFalse(gauges.update(msg2), "power=False 时仅 energy 变动不应触发重绘")
        self.assertEqual(len(gauges.summary.texts), 1)
        self.assertTrue(gauges.update(msg3))
        self.assertEqual(gauges.summary.texts, ["空闲", "转写中"])

        # 全部仪表都禁用时，永远返回 False
        empty = info_gauges.DeviceInfoGauges(screen, "/bg", power=False, progress=False, summary=False, rows=0)
        self.assertFalse(empty.update(msg1))
        self.assertFalse(empty.update(msg3))


class TestInfoScreenOpener(unittest.TestCase, _FakeClockFixture):
    def setUp(self):
        from endernet.server.adapters.events import ServerEventBinder

        self.install_clock()
        self.binder = ServerEventBinder(_FakeQueue(), None, _FakeRegistry(), definitions=None)
        self.pushed = []
        self.binder._notify_ui = lambda player_id, ui_key, params: self.pushed.append((ui_key, params))
        self.binder._is_sneaking = lambda player_id: False

    def test_tables_do_not_overlap(self):
        self.assertFalse(set(INFO_SCREENS) & set(TERMINAL_SCREENS))
        self.assertFalse(set(INFO_SCREENS) & set(CONTAINER_SCREENS))

    def test_right_click_pushes_the_info_screen_with_the_device_ref(self):
        for block, ui_key in sorted(INFO_SCREENS.items()):
            self.pushed = []
            self.clock.now += 1.0
            self.binder._on_block_use(_FakeEvent(block))
            self.assertEqual(len(self.pushed), 1, block)
            self.assertEqual(self.pushed[0][0], ui_key)
            self.assertIn("device_ref", self.pushed[0][1])


if __name__ == "__main__":
    unittest.main()
