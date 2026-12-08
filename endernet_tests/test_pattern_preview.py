# coding=utf-8
"""样板目标产物预览模块（客户端视图层 + 移动端切换 + PC Shift 瞬时翻转 + 服务端数据）单测。"""

import importlib
import json
import os
import sys
import types
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import testsupport  # noqa: E402,F401

from endernet.common.protocol import DeviceInfoMessage
from endernet.common.resources import ResourceKey
from endernet.server.crafting import patterns as pattern_codec
from endernet.server.crafting.terminals import encode_template_item

PREFIX = "endernet_bp.endernet_scripts."


def _load_preview_modules():
    """在不污染顶层 `tooldelta` 的前提下以与真机一致的相对导入加载客户端模块。"""
    saved = {}
    td_pkg = PREFIX + "tooldelta"
    td_ui = td_pkg + ".ui"
    if td_ui not in sys.modules:
        for pkg_name in ("endernet_bp", "endernet_bp.endernet_scripts", td_pkg):
            if pkg_name not in sys.modules:
                mod = types.ModuleType(pkg_name)
                if pkg_name == "endernet_bp":
                    mod.__path__ = [os.path.join(ROOT, "endernet_bp")]
                elif pkg_name == "endernet_bp.endernet_scripts":
                    mod.__path__ = [os.path.join(ROOT, "endernet_bp", "endernet_scripts")]
                else:
                    mod.__path__ = []
                sys.modules[pkg_name] = mod
                saved[pkg_name] = None

        ui_mod = types.ModuleType(td_ui)

        class _Binder(object):
            BF_BindBool = 1
            BF_BindInt = 2
            BF_BindString = 3
            BF_ButtonClickUp = 4

            @staticmethod
            def binding(*args, **kwargs):
                return lambda fn: fn

            @staticmethod
            def binding_collection(*args, **kwargs):
                return lambda fn: fn

        class _ToolDeltaScreen(object):
            @staticmethod
            def Listen(*args, **kwargs):
                return lambda fn: fn

        ui_mod.Binder = _Binder
        ui_mod.ToolDeltaScreen = _ToolDeltaScreen
        sys.modules[td_ui] = ui_mod
        sys.modules[td_pkg].ui = ui_mod
        saved[td_ui] = None

    pp = importlib.import_module(PREFIX + "endernet.client.ui.shared.pattern_preview")
    ss = importlib.import_module(PREFIX + "endernet.client.ui.shared.stack_size")
    return pp, ss, saved


class _FakeScreenNode(object):
    def __init__(self):
        self.updates = 0

    def UpdateScreen(self, sync):
        self.updates += 1


class _FakeKeyEvent(object):
    def __init__(self, key, is_down):
        self.key = key
        self.isDown = is_down


class TestPatternPreview(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pp, cls.ss, cls._saved_mods = _load_preview_modules()

    @classmethod
    def tearDownClass(cls):
        for name, prev in cls._saved_mods.items():
            if prev is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = prev

    def setUp(self):
        self.pp.get_pattern_preview_state().reset()
        self.pp.clear_preview_cache()
        self._orig_id_aux = self.ss.id_aux
        self._table = {
            ("minecraft:diamond_block", 0): 57001,
            ("endernet:ender_network_controller", 0): 90012,
            ("endernet:ssd_mk1", 0): 90034,
            ("endernet:encoded_template", 0): 90099,
            ("minecraft:stone", 0): 10001,
        }
        self.ss.id_aux = lambda name, aux=0: self._table.get((name, int(aux or 0)), 0)

    def tearDown(self):
        self.ss.id_aux = self._orig_id_aux
        self.pp.get_pattern_preview_state().reset()
        self.pp.clear_preview_cache()

    def test_state_xor_supports_mobile_lock_and_pc_shift_flip(self):
        st = self.pp.get_pattern_preview_state()
        self.assertFalse(st.is_active(False))
        self.assertTrue(st.is_active(True))
        # 移动端点击锁定按钮 -> 常驻开启；此时 PC 按住 Shift 临时回看原始样板
        self.assertTrue(st.toggle_lock())
        self.assertTrue(st.is_active(False))
        self.assertFalse(st.is_active(True))
        # 再次点击取消锁定
        self.assertFalse(st.toggle_lock())
        self.assertFalse(st.is_active(False))

    def test_extract_and_resolve_real_encoded_patterns(self):
        defn = pattern_codec.PatternDefinition(
            pattern_codec.MODE_CRAFTING,
            (pattern_codec.PatternStack(ResourceKey.item("minecraft:diamond"), 9),),
            (pattern_codec.PatternStack(ResourceKey.item("minecraft:diamond_block"), 1),),
        )
        key, _item = encode_template_item(defn)
        self.assertEqual(self.pp.pattern_output_of_key(key), ("minecraft:diamond_block", 0))

        # 预览关闭：保持原始样板图标
        aid_off, prev_off = self.pp.resolve_key_preview_id_aux(key, False)
        self.assertEqual(aid_off, 90099)
        self.assertFalse(prev_off)

        # 预览开启：切换为目标 3D 方块钻石块
        aid_on, prev_on = self.pp.resolve_key_preview_id_aux(key, True)
        self.assertEqual(aid_on, 57001)
        self.assertTrue(prev_on)
        self.assertTrue(self.pp.is_key_previewed(key, True))

        # 普通物品不受影响
        stone = ResourceKey.item("minecraft:stone")
        self.assertEqual(self.pp.resolve_key_preview_id_aux(stone, True), (10001, False))
        self.assertFalse(self.pp.is_key_previewed(stone, True))

    def test_native_pattern_preview_mixin_toggle_shift_and_bindings(self):
        pp = self.pp

        class _FakeNativePanel(pp.NativePatternPreviewMixin):
            def __init__(self, slots):
                self._slots = dict(slots)
                self._activated = True
                self._screen_node = _FakeScreenNode()

            def _pattern_preview_slots(self):
                return self._slots

        panel = _FakeNativePanel({
            0: ("minecraft:diamond_block", 0),
            1: ("endernet:ender_network_controller", 0),
            2: ("endernet:ssd_mk1", 0),
        })
        # 默认关闭
        self.assertFalse(panel.bind_pattern_preview_active())
        self.assertFalse(panel.bind_pattern_preview_slot_visible(0))
        self.assertEqual(panel.bind_pattern_preview_slot_id_aux(0), 0)

        # PC 按住 Shift -> 立即显示 3D/2D 产物
        panel.on_pattern_preview_shift_key(_FakeKeyEvent(16, 1))
        self.assertTrue(panel.bind_pattern_preview_active())
        self.assertTrue(panel.bind_pattern_preview_slot_visible(0))
        self.assertEqual(panel.bind_pattern_preview_slot_id_aux(0), 57001)
        self.assertEqual(panel.bind_pattern_preview_slot_id_aux(1), 90012)
        self.assertEqual(panel.bind_pattern_preview_slot_id_aux(2), 90034)
        self.assertFalse(panel.bind_pattern_preview_slot_visible(5))
        self.assertEqual(panel._screen_node.updates, 1)

        # 松开 Shift -> 自动恢复
        panel.on_pattern_preview_shift_key(_FakeKeyEvent(16, 0))
        self.assertFalse(panel.bind_pattern_preview_active())
        self.assertFalse(panel.bind_pattern_preview_slot_visible(0))

        # 移动端点击切换按钮 -> 常驻开启并跨屏保留
        panel.on_pattern_preview_toggle({})
        self.assertTrue(panel.bind_pattern_preview_active())
        self.assertEqual(panel.bind_pattern_preview_slot_id_aux(0), 57001)

        # 模拟按住 Shift 后关闭界面，reset_pattern_preview_shift 清零防卡键
        panel.on_pattern_preview_shift_key(_FakeKeyEvent(16, 1))
        panel.reset_pattern_preview_shift()
        self.assertFalse(panel._pattern_shift_held)
        self.assertTrue(panel.bind_pattern_preview_active())

    def test_device_info_message_optional_pattern_outputs_backward_compatible(self):
        plain = DeviceInfoMessage("endernet:storage_driver", 1)
        plain_dict = plain.to_dict()
        self.assertNotIn("pattern_outputs", plain_dict)
        restored_plain = DeviceInfoMessage.from_dict(plain_dict)
        self.assertIsNone(restored_plain.pattern_outputs)

        with_pat = DeviceInfoMessage(
            "endernet:bus_template_io", 2, pattern_outputs={"0": ["minecraft:diamond_block", 0]}
        )
        raw = with_pat.to_dict()
        self.assertEqual(raw["pattern_outputs"], {"0": ["minecraft:diamond_block", 0]})
        restored = DeviceInfoMessage.from_dict(raw)
        self.assertEqual(restored.pattern_outputs, {"0": ["minecraft:diamond_block", 0]})

    def test_all_target_ui_files_wire_shared_pattern_preview_controls(self):
        ui_root = os.path.join(ROOT, "endernet_rp", "ui", "endernet")
        for rel in (
            os.path.join("terminal", "common_terminal_panel.json"),
            os.path.join("terminal", "crafting_terminal_panel.json"),
            os.path.join("terminal", "template_terminal_panel.json"),
        ):
            with open(os.path.join(ui_root, rel), "r", encoding="utf-8") as f:
                text = f.read()
            json.loads(text)
            self.assertIn("terminal_pattern_preview_button", text, rel)

        for rel in (
            os.path.join("bus", "bus_template_io.json"),
            os.path.join("crafting", "assembly_chamber.json"),
            os.path.join("multiblock", "nano_matrix.json"),
            os.path.join("multiblock", "industrial_matrix.json"),
        ):
            with open(os.path.join(ui_root, rel), "r", encoding="utf-8") as f:
                text = f.read()
            json.loads(text)
            self.assertIn("container_pattern_preview_button", text, rel)
            self.assertIn("endernet_container_common.pattern_preview_slot_overlay", text, rel)

    def test_native_backpack_and_hotbar_pattern_preview_mapping_and_refresh(self):
        pp = self.pp
        def _pat_ud(item_id):
            return {
                "endernet:pattern": {
                    "outputs": [{"resource": {"kind": "item", "name": item_id, "aux": 0}, "count": 1}]
                }
            }
        diamond_pat = {
            "newItemName": "endernet:encoded_template",
            "newAuxValue": 0,
            "count": 1,
            "userData": _pat_ud("minecraft:diamond_block"),
        }
        ctrl_pat = {
            "newItemName": "endernet:encoded_template",
            "newAuxValue": 0,
            "count": 1,
            "userData": _pat_ud("endernet:ender_network_controller"),
        }
        stone_item = {"newItemName": "minecraft:stone", "newAuxValue": 0, "count": 16}

        bag = [None] * 36
        bag[2] = diamond_pat       # hotbar index 2 -> engine slot 2
        bag[13] = ctrl_pat         # inventory index 4 -> engine slot 9 + 4 = 13
        bag[15] = stone_item       # 普通物品

        reads = []

        class _FakeNativeBagPanel(pp.NativePatternPreviewMixin):
            def __init__(self):
                self._activated = True
                self._screen_node = _FakeScreenNode()

            def _read_player_inventory(self):
                reads.append(True)
                return list(bag)

        panel = _FakeNativeBagPanel()

        # 未开启预览时：背包与快捷栏均不触发预览、tick 不轮询背包
        for _ in range(12):
            panel.tick_pattern_preview_backpack()
        self.assertEqual(reads, [])
        self.assertFalse(panel.bind_pattern_preview_hotbar_visible(2))
        self.assertFalse(panel.bind_pattern_preview_inv_visible(4))

        # 开启锁定预览 -> 快捷栏槽 2 与背包槽 4 立即渲染目标产物
        panel.on_pattern_preview_toggle({})
        self.assertTrue(panel.bind_pattern_preview_hotbar_visible(2))
        self.assertEqual(panel.bind_pattern_preview_hotbar_id_aux(2), 57001)
        self.assertFalse(panel.bind_pattern_preview_hotbar_visible(0))
        self.assertTrue(panel.bind_pattern_preview_inv_visible(4))
        self.assertEqual(panel.bind_pattern_preview_inv_id_aux(4), 90012)
        self.assertFalse(panel.bind_pattern_preview_inv_visible(6))

        # 玩家在背包内移动样板：从槽 13 移到槽 20，节流轮询检测到变化并刷新屏
        bag[13] = None
        bag[20] = ctrl_pat  # inventory index 11
        before_updates = panel._screen_node.updates
        for _ in range(pp.BACKPACK_REFRESH_FRAMES):
            panel.tick_pattern_preview_backpack()
        self.assertGreater(panel._screen_node.updates, before_updates)
        self.assertFalse(panel.bind_pattern_preview_inv_visible(4))
        self.assertTrue(panel.bind_pattern_preview_inv_visible(11))
        self.assertEqual(panel.bind_pattern_preview_inv_id_aux(11), 90012)

        # 按住 Shift 临时翻转回原始样板
        panel.on_pattern_preview_shift_key(_FakeKeyEvent(16, 1))
        self.assertFalse(panel.bind_pattern_preview_hotbar_visible(2))
        self.assertFalse(panel.bind_pattern_preview_inv_visible(11))

    def test_container_common_wires_backpack_and_hotbar_preview_overlays(self):
        ui_root = os.path.join(ROOT, "endernet_rp", "ui", "endernet")
        common_path = os.path.join(ui_root, "common", "container_common.json")
        with open(common_path, "r", encoding="utf-8") as f:
            doc = json.load(f)
        self.assertIn("pattern_preview_inv_overlay@endernet_container_common.pattern_preview_slot_overlay", doc)
        self.assertIn("pattern_preview_hotbar_overlay@endernet_container_common.pattern_preview_slot_overlay", doc)
        self.assertEqual(
            doc["grid_item_for_inventory@endernet_container_common.container_item"]["$cell_overlay_ref"],
            "endernet_container_common.pattern_preview_inv_overlay",
        )
        self.assertEqual(
            doc["grid_item_for_hotbar@endernet_container_common.container_item"]["$cell_overlay_ref"],
            "endernet_container_common.pattern_preview_hotbar_overlay",
        )
        # 所有使用原生背包模板的容器屏 flying_item_renderer 层级 >= 30，高于 layer=20 的格子边框
        for root_dir, _dirs, files in os.walk(ui_root):
            for fname in files:
                if not fname.endswith(".json"):
                    continue
                fpath = os.path.join(root_dir, fname)
                with open(fpath, "r", encoding="utf-8") as handle:
                    raw = handle.read()
                if "endernet_container_common.inventory" not in raw or "flying_item_renderer" not in raw:
                    continue
                data = json.loads(raw)
                for ctrl in data.get("content", {}).get("controls", []):
                    for k, v in ctrl.items():
                        if "flying_item_renderer" in k:
                            self.assertGreaterEqual(int(v.get("layer", 0)), 30, fpath)

    def test_pattern_preview_cover_bg_matches_slot_inner_pixels(self):
        import struct

        common_path = os.path.join(
            ROOT, "endernet_rp", "ui", "endernet", "common", "container_common.json"
        )
        with open(common_path, "r", encoding="utf-8") as f:
            doc = json.load(f)
        overlay = doc["pattern_preview_slot_overlay"]
        cover = None
        for ctrl in overlay.get("controls", []):
            if "cover" in ctrl:
                cover = ctrl["cover"]
                break
        self.assertIsNotNone(cover)
        self.assertEqual(cover.get("size"), [16, 16])
        bg = None
        for ctrl in cover.get("controls", []):
            if "bg" in ctrl:
                bg = ctrl["bg"]
                break
        self.assertIsNotNone(bg)
        self.assertEqual(bg.get("size"), [16, 16])
        self.assertEqual(bg.get("texture"), "textures/endernet/ui/container_item_slot_inner")

        tex_dir = os.path.join(ROOT, "endernet_rp", "textures", "endernet", "ui")
        inner_path = os.path.join(tex_dir, "container_item_slot_inner.png")
        base_path = os.path.join(tex_dir, "container_item_slot_background.png")
        self.assertTrue(os.path.isfile(inner_path), inner_path)
        with open(inner_path, "rb") as fh:
            hdr = fh.read(24)
        self.assertEqual(hdr[:8], b"\x89PNG\r\n\x1a\n")
        w, h = struct.unpack(">II", hdr[16:24])
        self.assertEqual((w, h), (16, 16))
        try:
            from PIL import Image
        except ImportError:
            return
        base_img = Image.open(base_path).convert("RGBA")
        inner_img = Image.open(inner_path).convert("RGBA")
        top_shadow = base_img.getpixel((1, 1))
        fill_color = base_img.getpixel((1, 2))
        for x in range(16):
            self.assertEqual(inner_img.getpixel((x, 0)), top_shadow)
            for y in range(1, 16):
                self.assertEqual(inner_img.getpixel((x, y)), fill_color)

    def test_pattern_badge_is_ignored_unless_slot_explicitly_enables_preview(self):
        """未绑定 `#EnderNetPatternPreview.none` 的槽位必须忽略 pattern_badge，避免空槽常显角标。"""
        ui_root = os.path.join(ROOT, "endernet_rp", "ui", "endernet")
        with open(os.path.join(ui_root, "common", "windows.json"), "r", encoding="utf-8") as f:
            windows = json.load(f)
        shared = windows["item_can_be_selected"]
        self.assertIs(shared["$item_pattern_badge_ignored|default"], True)
        badge = next(c["pattern_badge"] for c in shared["controls"] if "pattern_badge" in c)
        self.assertEqual(badge["ignored"], "$item_pattern_badge_ignored")

        expected = {
            ("common", "ui_common.json", "terminal_slot@endernet_windows.item_can_be_selected"): (
                False, "#EnderNetTerminal.pattern_badge"
            ),
            ("common", "terminal_inventory.json", "backpack_slot@endernet_windows.item_can_be_selected"): (
                False, "#EnderNetTerminal.backpack_pattern_badge"
            ),
            ("common", "terminal_inventory.json", "hotbar_slot@endernet_windows.item_can_be_selected"): (
                False, "#EnderNetTerminal.hotbar_pattern_badge"
            ),
            ("terminal", "template_terminal_panel.json", "template_result_cell@endernet_windows.item_can_be_selected"): (
                False, "#EnderNetTemplate.result_pattern_badge"
            ),
            ("terminal", "template_terminal_panel.json", "template_source_cell@endernet_windows.item_can_be_selected"): (
                True, "#EnderNetPatternPreview.none"
            ),
            ("terminal", "template_terminal_panel.json", "template_outputs_cell@endernet_windows.item_can_be_selected"): (
                True, "#EnderNetPatternPreview.none"
            ),
            ("terminal", "template_terminal_panel.json", "template_input_cell@endernet_windows.item_can_be_selected"): (
                True, "#EnderNetPatternPreview.none"
            ),
            ("terminal", "crafting_terminal_panel.json", "craft_slot@endernet_windows.item_can_be_selected"): (
                True, "#EnderNetPatternPreview.none"
            ),
            ("terminal", "crafting_terminal_panel.json", "craft_output_slot@endernet_windows.item_can_be_selected"): (
                True, "#EnderNetPatternPreview.none"
            ),
        }
        for (subdir, fname, key), (ignored, binding) in expected.items():
            with open(os.path.join(ui_root, subdir, fname), "r", encoding="utf-8") as f:
                doc = json.load(f)
            wrapper = doc[key]
            self.assertIs(wrapper["$item_pattern_badge_ignored"], ignored, (fname, key))
            self.assertEqual(wrapper["$item_pattern_badge_binding"], binding, (fname, key))


if __name__ == "__main__":
    unittest.main()
