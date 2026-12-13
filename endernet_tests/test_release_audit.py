# coding=utf-8
"""Release audit & R1-R3 regression tests (Milestone 4).

1. TestUserVisibleCopyAudit:
   - Scans zh_CN.lang, block/item customtips/custom_tips, UI JSON text fields,
     and ALL AST non-docstring string literals in user-facing/copy modules.
   - Strips Minecraft § color codes; rejects any remaining tier codes
     (G1..G9, T1..T9, Tier x, [GT]%d) with an explicit allowlist ONLY for
     genuine internal identifiers (sg_t1..sg_t4, sg_t%d, *_mk1..*_mk3).
   - Enforces item/block customtips line-length bounds (<=26 chars per line).
2. TestMeiUiCompleteness:
   - Verifies all 6 MACHINE_BLOCKS have registered MEI recipe pages with
     panel_size[0] == 188, wrapper['size'] == [content_w, content_h],
     non-overlapping contained widgets, mode_label estimated pixel width
     (with font_scale_factor) <= available width, powered machines having
     power/bar/mask + power/info hover bindings (ender_infuser unpowered),
     and MachineRecipeUI.OnAnimTick invoking SetFullSize with absoluteValue=0.0.
3. TestMachineCompletenessAudit:
   - Cross-checks every block JSON and item JSON against definitions,
     materials, multiblocks, recipes/loot tables (only 4 intentional
     exceptions lack recipes), UI/server handlers (bus_fluid_io intentionally
     omits local item container), and asserts zero .pyc/.pyo files under
     endernet_bp/endernet_scripts/.
4. TestSecurityAndPerfRegressions:
   - events._on_block_use cancels event on remote/dense modem inspect.
   - RemoteModemService.bind_modem rejects empty, >64, and non-ASCII codes.
   - RemoteModemService.observe(REMOVED/UNLOADED) immediately clears both
     modem-side and coupler-side (_coupler_to_modems) state & links_of().
   - RemoteModemService.sync_allocations() O(1) idle fast-path avoids
     registry.all_records(), while discovering direct registry.register()
     additions via DeviceRegistry.version.
   - MultiblockUiService anchor_feed_crystal rejects non-zero aux on
     endernet:resonance_stabilizer_crystal.
"""

import ast
import io
import json
import os
import re
import unittest
from types import SimpleNamespace as NS

import testsupport  # noqa: F401

from endernet.client import mei
from endernet.common.channels.multiblock_ui import (
    MULTIBLOCK_CONTAINER_CORE_SCREENS,
    MULTIBLOCK_PORT_UI_SCREENS,
    MULTIBLOCK_UI_SCREENS,
)
from endernet.common.definitions import (
    CONFIG_CARD_ID,
    CONTAINER_SCREENS,
    DENSE_CHANNEL_MODEM_ID,
    DefinitionSet,
    INFO_SCREENS,
    REMOTE_CHANNEL_MODEM_ID,
    REMOTE_MODEM_IDS,
    TERMINAL_SCREENS,
    WIRELESS_TERMINAL_IDS,
    WRENCH_ID,
)
from endernet.common.identity import NodeKey
from endernet.common.materials import (
    ASSEMBLY_RECIPES,
    FUEL_TICKS,
    GENERATOR_RATE,
    MACHINE_BLOCKS,
    MACHINE_RECIPES,
    ORE_BLOCKS,
)
from endernet.common.multiblock_palette import CORE_BLOCK_IDS
from endernet.common.multiblocks import MULTIBLOCK_BLOCKS
from endernet.server.adapters.channels.multiblock_ui import MultiblockUiService
from endernet.server.adapters.events import ServerEventBinder
from endernet.server.bootstrap import ServerBootstrap
from endernet.server.devices.registry import DeviceRegistry
from endernet.server.devices.remote_modems import RemoteModemService
from endernet.server.multiblock.machines import MACHINE_CLASSES, MachineState
from endernet.server.network import EnergyPolicy
from endernet.server.production.machine import MACHINE_IDS as SERVER_MACHINE_IDS
from endernet.server.runtime import ChangeKind, EventQueue
from endernet.server.runtime.lifecycle import LifecycleChange

from test_mei import (
    Factory as MeiFactory,
    Ingredient as MeiIngredient,
    Recipe as MeiRecipe,
    Registry as MeiRegistry,
    Source as MeiSource,
    local_ui_instance,
    local_ui_path,
    registered_ui_documents,
)
from test_multiblock import FakeBlockWorld, FakeKeepalive, MemoryStateStore


REPO = testsupport.REPO_ROOT
BP_ROOT = os.path.join(REPO, "endernet_bp")
RP_ROOT = os.path.join(REPO, "endernet_rp")
SCRIPTS_ROOT = os.path.join(BP_ROOT, "endernet_scripts")
ENDERNET_PKG = os.path.join(SCRIPTS_ROOT, "endernet")

COLOR_CODE_RE = re.compile(r"§[0-9a-fk-or]")
# Matches G1..G9 / T1..T9 / Tier N / G%d / T%d with ASCII-only boundaries so
# CJK adjacency (e.g. "T4多方块", "第G1代") is caught while words like
# "input%d" or "UTF8" are not misflagged.
TIER_CODE_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:[GT]\d+|[Tt][Ii][Ee][Rr]\s*\d+|[GT]%d)(?![A-Za-z0-9])"
)
# Also catch lowercase standalone t1..t9 / g1..g9 after removing allowlisted IDs.
LOWER_TIER_RE = re.compile(r"(?<![A-Za-z0-9_])[gt]\d+(?![A-Za-z0-9_])")
ALLOWLIST_INTERNAL_RE = re.compile(r"\b(?:sg_t[1-4]|sg_t%d|[a-z0-9_]+_mk[1-3])\b")


def _read_json(path):
    with io.open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def _strip_colors(text):
    return COLOR_CODE_RE.sub("", text)


def _find_tier_code(text):
    clean = _strip_colors(text)
    m = TIER_CODE_RE.search(clean)
    if m:
        return m.group(0)
    without_internal = ALLOWLIST_INTERNAL_RE.sub("", clean)
    m2 = LOWER_TIER_RE.search(without_internal)
    if m2:
        return m2.group(0)
    return None


def _collect_docstring_nodes(tree):
    docs = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            if (
                node.body
                and isinstance(node.body[0], ast.Expr)
                and isinstance(node.body[0].value, ast.Constant)
                and isinstance(node.body[0].value.value, str)
            ):
                docs.add(node.body[0].value)
    return docs


def _iter_copy_module_files():
    targets = (
        os.path.join(ENDERNET_PKG, "client"),
        os.path.join(ENDERNET_PKG, "common", "definitions.py"),
        os.path.join(ENDERNET_PKG, "common", "materials.py"),
        os.path.join(ENDERNET_PKG, "common", "multiblocks.py"),
        os.path.join(ENDERNET_PKG, "common", "channels"),
        os.path.join(ENDERNET_PKG, "server", "devices"),
        os.path.join(ENDERNET_PKG, "server", "multiblock"),
        os.path.join(ENDERNET_PKG, "server", "adapters"),
    )
    for target in targets:
        if os.path.isfile(target):
            yield target
        elif os.path.isdir(target):
            for dp, dirnames, filenames in os.walk(target):
                dirnames.sort()
                for fn in sorted(filenames):
                    if fn.endswith(".py"):
                        yield os.path.join(dp, fn)


def _iter_ui_text_values(obj, path=""):
    text_keys = ("text", "title", "label", "tooltip", "placeholder")
    if isinstance(obj, dict):
        for key, val in obj.items():
            sub_path = "%s/%s" % (path, key)
            if isinstance(val, str) and (
                key in text_keys
                or (
                    key.startswith("$")
                    and any(tok in key.lower() for tok in ("text", "title", "label", "tip"))
                )
            ):
                yield sub_path, val
            else:
                for item in _iter_ui_text_values(val, sub_path):
                    yield item
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            for found in _iter_ui_text_values(item, "%s[%d]" % (path, idx)):
                yield found


class TestUserVisibleCopyAudit(unittest.TestCase):
    """R3 audit: zero tier codes in user-visible copy & bounded customtips."""

    def test_detector_catches_synthetic_tier_codes_and_allows_internal_ids(self):
        self.assertIsNotNone(_find_tier_code(u"T%d %s"))
        self.assertIsNotNone(_find_tier_code(u"§7T4 多方块通用骨架"))
        self.assertIsNotNone(_find_tier_code(u"G7 终局核心"))
        self.assertIsNotNone(_find_tier_code(u"Tier 3 加工"))
        self.assertIsNotNone(_find_tier_code(u"主骨干T4"))
        self.assertIsNone(_find_tier_code("sg_t1"))
        self.assertIsNone(_find_tier_code("sg_t4"))
        self.assertIsNone(_find_tier_code("sg_t%d"))
        self.assertIsNone(_find_tier_code("endernet:quantum_disk_mk3"))
        self.assertIsNone(_find_tier_code("mei_ui.recipe.input%d"))

    def test_zh_cn_lang_has_zero_tier_codes(self):
        lang_path = os.path.join(RP_ROOT, "texts", "zh_CN.lang")
        violations = []
        with io.open(lang_path, "r", encoding="utf-8") as handle:
            for lineno, line in enumerate(handle, 1):
                stripped = line.strip()
                if not stripped or stripped.startswith("#"):
                    continue
                val = stripped.split("=", 1)[1] if "=" in stripped else stripped
                hit = _find_tier_code(val)
                if hit is not None:
                    violations.append((lineno, hit, val))
        self.assertEqual(violations, [], "zh_CN.lang contains tier codes: %r" % (violations,))

    def test_block_and_item_customtips_clean_and_bounded(self):
        tier_violations = []
        length_violations = []
        wrench_tip = None

        folders = (
            (os.path.join(BP_ROOT, "blocks"), "minecraft:block", ("netease:custom_tips", "netease:customtips")),
            (os.path.join(BP_ROOT, "netease_items_beh"), "minecraft:item", ("netease:customtips", "netease:custom_tips")),
        )
        for folder, root_key, comp_keys in folders:
            for fn in sorted(os.listdir(folder)):
                if not fn.endswith(".json"):
                    continue
                payload = _read_json(os.path.join(folder, fn))
                root_obj = payload.get(root_key, {})
                ident = root_obj.get("description", {}).get("identifier", fn)
                comps = root_obj.get("components", {})
                for ck in comp_keys:
                    if ck not in comps:
                        continue
                    raw = comps[ck].get("value", "")
                    if ident == WRENCH_ID:
                        wrench_tip = raw
                    hit = _find_tier_code(raw)
                    if hit is not None:
                        tier_violations.append((ident, ck, hit, raw))
                    clean = _strip_colors(raw)
                    lines = [ln for ln in clean.split("\n") if ln]
                    for ln in lines:
                        if len(ln) > 26:
                            length_violations.append((ident, len(ln), ln))

        self.assertEqual(tier_violations, [], "customtips contain tier codes: %r" % (tier_violations,))
        self.assertEqual(length_violations, [], "customtips exceed length bounds: %r" % (length_violations,))
        expected_wrench_tip = "\n§7" + DefinitionSet().get_tool(WRENCH_ID).tip
        self.assertEqual(wrench_tip, expected_wrench_tip)

    def test_ui_json_text_fields_have_zero_tier_codes(self):
        ui_dir = os.path.join(RP_ROOT, "ui", "endernet")
        violations = []
        for dp, dirnames, filenames in os.walk(ui_dir):
            dirnames.sort()
            for fn in sorted(filenames):
                if not fn.endswith(".json"):
                    continue
                full = os.path.join(dp, fn)
                rel = os.path.relpath(full, ui_dir).replace(os.sep, "/")
                doc = _read_json(full)
                for field_path, text_val in _iter_ui_text_values(doc):
                    hit = _find_tier_code(text_val)
                    if hit is not None:
                        violations.append((rel, field_path, hit, text_val))
        self.assertEqual(violations, [], "UI JSON text fields contain tier codes: %r" % (violations,))

    def test_ast_non_docstring_string_literals_have_zero_tier_codes(self):
        violations = []
        for path in _iter_copy_module_files():
            with io.open(path, "r", encoding="utf-8") as handle:
                source = handle.read()
            tree = ast.parse(source, filename=path)
            docstrings = _collect_docstring_nodes(tree)
            rel = os.path.relpath(path, ENDERNET_PKG).replace(os.sep, "/")
            for node in ast.walk(tree):
                if isinstance(node, ast.Constant) and isinstance(node.value, str) and node not in docstrings:
                    hit = _find_tier_code(node.value)
                    if hit is not None:
                        violations.append((rel, node.lineno, hit, node.value))
        self.assertEqual(violations, [], "AST string literals contain tier codes: %r" % (violations,))


class _MockLabel(object):
    def __init__(self):
        self.text = ""

    def SetText(self, value):
        self.text = value


class _MockImage(object):
    def __init__(self):
        self.clip_direction = None
        self.clip_ratios = []

    def SetClipDirection(self, direction):
        self.clip_direction = direction

    def SetSpriteClipRatio(self, ratio):
        self.clip_ratios.append(ratio)


class _MockControl(object):
    def __init__(self, children=None):
        self.children = dict(children or {})
        self.visible = True
        self.full_size_calls = []
        self._label = _MockLabel()
        self._image = _MockImage()

    def GetChildByPath(self, path):
        if path not in self.children:
            raise KeyError(path)
        return self.children[path]

    def SetVisible(self, visible):
        self.visible = bool(visible)

    def SetFullSize(self, axis, spec):
        self.full_size_calls.append((axis, spec))

    def asLabel(self):
        return self._label

    def asImage(self):
        return self._image


def _mei_test_ctx():
    reg = MeiRegistry()
    return NS(
        Types=NS(Ingredient=MeiIngredient, Recipe=MeiRecipe, RecipeCategory=NS, StaticRecipeSource=MeiSource),
        Registry=NS(ItemFactory=MeiFactory(), SourceRegistry=reg, RecipeUIManager=reg),
        UI=NS(
            Binding=NS(RecipeUIScript=object, RecipeBinder=NS(Group=lambda prefixes: lambda fn: fn)),
            Slots=NS(render_slot=lambda control, ingredient: (control, ingredient)),
        ),
        Log=NS(warn=lambda *_a, **_k: None),
    )


def _rects_overlap(r1, r2):
    x1, y1, w1, h1 = r1
    x2, y2, w2, h2 = r2
    return (x1 + w1 > x2) and (x2 + w2 > x1) and (y1 + h1 > y2) and (y2 + h2 > y1)


class TestMeiUiCompleteness(unittest.TestCase):
    """R2 audit: MEI recipe pages layout, non-overlap, font scaling, energy bar & hover."""

    def test_all_six_machines_have_complete_mei_pages_and_layout_bounds(self):
        documents = registered_ui_documents()
        common = documents["endernet_recipe_common"]
        font_scale = float(common["mode_label"].get("font_scale_factor", 1.0))

        self.assertEqual(len(MACHINE_BLOCKS), 6)
        for machine in MACHINE_BLOCKS:
            with self.subTest(machine=machine.id):
                self.assertIn(machine.id, mei.LAYOUT_OF)
                layout = mei.LAYOUT_OF[machine.id]
                self.assertIn(layout.namespace, documents)

                content_w, content_h = layout.size
                self.assertEqual(layout.panel_size[0], 188)

                page = documents[layout.namespace]
                panel = page["recipe@mei_recipe_common.recipe_panel"]
                self.assertEqual(panel["size"][0], 188)
                self.assertEqual(panel["size"], list(layout.panel_size))

                wrapper = panel["controls"][0]["wrapper"]
                self.assertEqual(wrapper["size"], [content_w, content_h])
                panel_w, panel_h = panel["size"]
                wox, woy = wrapper.get("offset", [0, 0])
                w_left = (panel_w - content_w) / 2.0 + wox
                w_right = w_left + content_w + (0 if layout.horizontal_buttons else mei.BUTTON_COL_WIDTH)
                self.assertGreaterEqual(w_left, mei.DIALOG_MARGIN, (machine.id, w_left))
                self.assertLessEqual(w_right, panel_w - mei.DIALOG_MARGIN, (machine.id, w_right))
                if layout.horizontal_buttons:
                    self.assertGreaterEqual(woy, 0, machine.id)
                    self.assertLessEqual(woy + content_h + 16, panel_h, machine.id)
                else:
                    w_top = (panel_h - content_h) / 2.0 + woy
                    self.assertGreaterEqual(w_top, 0, machine.id)
                    self.assertLessEqual(max(w_top + content_h, w_top + 56), panel_h, machine.id)

                content_ref = layout.namespace + ".content_panel"
                content_ctrl = documents[layout.namespace]["content_panel"]
                self.assertEqual(content_ctrl["size"], [content_w, content_h])

                rects = []
                if layout.powered:
                    self.assertNotEqual(machine.id, "endernet:ender_infuser")
                    power_ctrl = local_ui_path(documents, content_ref, "power")
                    px, py = power_ctrl["offset"]
                    pw, ph = power_ctrl["size"]
                    rects.append(("power", (px, py, pw, ph)))

                    power_mask = local_ui_path(documents, content_ref, "power/bar/mask")
                    self.assertEqual(power_mask["type"], "image")
                    power_info = local_ui_path(documents, content_ref, "power/info")
                    self.assertEqual(power_info.get("$binding_name_prefix|default"), "mei_ui.recipe.power")
                    overlays = [k for e in power_info["controls"] for k in e if k.split("@", 1)[0] == "overlay"]
                    self.assertEqual(overlays, ["overlay@mei_common.slot_overlay"])
                else:
                    self.assertEqual(machine.id, "endernet:ender_infuser")
                    with self.assertRaises(AssertionError):
                        local_ui_path(documents, content_ref, "power")

                body = local_ui_path(documents, content_ref, "body")
                for entry in body["controls"]:
                    key, ctrl = next(iter(entry.items()))
                    short = key.split("@", 1)[0]
                    if short in ("mode", "progress_hover"):
                        continue
                    resolved = local_ui_instance(documents, key, ctrl)
                    ox, oy = resolved["offset"]
                    sz = resolved["size"]
                    self.assertIsInstance(sz, list, (machine.id, short))
                    rects.append((short, (int(ox), int(oy), int(sz[0]), int(sz[1]))))

                for name, (rx, ry, rw, rh) in rects:
                    self.assertGreaterEqual(rx, 0, (machine.id, name))
                    self.assertGreaterEqual(ry, 0, (machine.id, name))
                    self.assertLessEqual(rx + rw, content_w, (machine.id, name))
                    self.assertLessEqual(ry + rh, content_h, (machine.id, name))

                for idx in range(len(rects)):
                    n1, r1 = rects[idx]
                    for jdx in range(idx + 1, len(rects)):
                        n2, r2 = rects[jdx]
                        self.assertFalse(
                            _rects_overlap(r1, r2),
                            "%s widgets overlap: %s=%r vs %s=%r" % (machine.id, n1, r1, n2, r2),
                        )

                mode_ctrl = local_ui_path(documents, content_ref, "body/mode")
                text_x = mode_ctrl["offset"][0]
                avail_w = content_w - text_x - mei.PAD
                texts = [
                    mei.recipe_text({"mode": r.mode, "ticks": r.duration_ticks, "power": r.power_en})
                    for r in MACHINE_RECIPES
                    if r.machine == machine.id
                ]
                if machine.id == mei.GENERATOR:
                    texts.append(mei.recipe_text({"mode": "generate", "ticks": FUEL_TICKS, "power": GENERATOR_RATE}))
                self.assertTrue(texts, machine.id)
                for raw_text in texts:
                    clean = _strip_colors(raw_text)
                    est_px = sum(10.0 if ord(ch) >= 0x4E00 else (3.0 if ch in " .·" else 6.0) for ch in clean) * font_scale
                    self.assertLessEqual(est_px, avail_w, (machine.id, raw_text, est_px, avail_w))

    def test_machine_recipe_ui_anim_tick_updates_power_mask_full_size(self):
        ctx = _mei_test_ctx()
        for layout in mei.ROW_LAYOUTS:
            with self.subTest(machine=layout.machine):
                cls = mei.build_ui_script(ctx, layout)
                base = "/wrapper/content/"
                children = {}
                for idx in range(layout.inputs):
                    children[base + "body/input%d" % idx] = _MockControl()
                    children[base + "body/input%d/0" % idx] = _MockControl()
                if layout.output:
                    children[base + "body/output/0"] = _MockControl()
                children[base + "body/mode"] = _MockControl()
                children[base + "body/progress/mask"] = _MockControl()
                power_mask = _MockControl()
                if layout.powered:
                    children[base + "power/bar/mask"] = power_mask

                script = cls()
                script.RecipeControl = _MockControl(children)
                script.Recipe = MeiRecipe(
                    layout.machine,
                    [MeiIngredient([("minecraft:coal", 0, 1)], 1)],
                    [] if layout.generating else [MeiIngredient([("endernet:ender_dust", 0, 1)], 1)],
                    recipe_id="test:recipe",
                    data={"mode": "generate" if layout.generating else "charge", "ticks": 80, "power": 64 if layout.powered else 0},
                )
                script.OnCreate()
                for tick in (1, 5, 10, script.period):
                    script.OnAnimTick(tick)

                if layout.powered:
                    self.assertGreaterEqual(len(power_mask.full_size_calls), 2)
                    for axis, spec in power_mask.full_size_calls:
                        self.assertEqual(axis, "y")
                        self.assertEqual(spec.get("followType"), "parent")
                        self.assertEqual(spec.get("absoluteValue"), 0.0)
                        self.assertIsInstance(spec.get("relativeValue"), float)
                        self.assertGreaterEqual(spec["relativeValue"], 0.0)
                        self.assertLessEqual(spec["relativeValue"], 1.0)
                else:
                    self.assertIsNone(script.power_mask)


class TestMachineCompletenessAudit(unittest.TestCase):
    """R1 audit: blocks, items, recipes/loot tables, UI/server handlers, and zero .pyc residue."""

    def test_all_blocks_and_items_match_definitions_and_have_recipes_or_loot(self):
        defs = DefinitionSet()
        expected_blocks = (
            set(defs.devices)
            | set(defs.cables)
            | set(defs.parts)
            | set(defs.part_holders)
            | {b for b, _ in ORE_BLOCKS}
            | {spec.id for spec in MULTIBLOCK_BLOCKS}
        )
        bp_blocks_dir = os.path.join(BP_ROOT, "blocks")
        actual_blocks = set()
        blocks_with_container = set()
        for fn in sorted(os.listdir(bp_blocks_dir)):
            if not fn.endswith(".json"):
                continue
            doc = _read_json(os.path.join(bp_blocks_dir, fn))["minecraft:block"]
            bid = doc["description"]["identifier"]
            actual_blocks.add(bid)
            if "netease:block_container" in doc.get("components", {}):
                blocks_with_container.add(bid)

        self.assertEqual(actual_blocks, expected_blocks)

        bp_items_dir = os.path.join(BP_ROOT, "netease_items_beh")
        actual_items = set()
        for fn in sorted(os.listdir(bp_items_dir)):
            if not fn.endswith(".json"):
                continue
            doc = _read_json(os.path.join(bp_items_dir, fn))["minecraft:item"]
            actual_items.add(doc["description"]["identifier"])

        self.assertEqual(actual_items, set(defs.item_keys()))

        recipe_outputs = set()
        recipes_dir = os.path.join(BP_ROOT, "netease_recipes")
        for fn in sorted(os.listdir(recipes_dir)):
            if not fn.endswith(".json"):
                continue
            rdoc = _read_json(os.path.join(recipes_dir, fn))
            for key in ("minecraft:recipe_shaped", "minecraft:recipe_shapeless", "minecraft:recipe_furnace"):
                if key not in rdoc:
                    continue
                res = rdoc[key].get("result") or rdoc[key].get("output")
                if isinstance(res, dict) and "item" in res:
                    recipe_outputs.add(res["item"])
                elif isinstance(res, list):
                    for entry in res:
                        if isinstance(entry, dict) and "item" in entry:
                            recipe_outputs.add(entry["item"])
                elif isinstance(res, str):
                    recipe_outputs.add(res)

        for r in MACHINE_RECIPES:
            recipe_outputs.add(r.output)
        for r in ASSEMBLY_RECIPES:
            recipe_outputs.add(r.output)

        missing_recipes = (actual_blocks | actual_items) - recipe_outputs
        self.assertEqual(
            missing_recipes,
            {
                "endernet:creative_energy_source",
                "endernet:end_resonance_ore",
                "endernet:part_holder",
                "endernet:encoded_template",
            },
        )

        # Worldgen ore has a valid loot table dropping resonance_crystal.
        ore_loot = _read_json(os.path.join(BP_ROOT, "loot_tables", "endernet", "end_resonance_ore.json"))
        drops = [
            entry.get("name")
            for pool in ore_loot.get("pools", [])
            for entry in pool.get("entries", [])
        ]
        self.assertIn("endernet:resonance_crystal", drops)

        # Every block container JSON matches screen registries; bus_fluid_io intentionally omits it.
        self.assertEqual(
            blocks_with_container,
            set(CONTAINER_SCREENS) | set(MULTIBLOCK_CONTAINER_CORE_SCREENS) | set(MULTIBLOCK_PORT_UI_SCREENS),
        )
        self.assertNotIn("endernet:bus_fluid_io", blocks_with_container)
        self.assertNotIn("endernet:bus_fluid_io", CONTAINER_SCREENS)

    def test_every_machine_terminal_info_and_multiblock_core_has_ui_and_server_handler(self):
        ui_defs = set(_read_json(os.path.join(RP_ROOT, "ui", "_ui_defs.json"))["ui_defs"])

        for machine in MACHINE_BLOCKS:
            self.assertIn(machine.id, CONTAINER_SCREENS)
            self.assertIn(machine.id, SERVER_MACHINE_IDS)
            self.assertIn(machine.id, mei.LAYOUT_OF)
            short = machine.id.split(":", 1)[1]
            self.assertIn("ui/endernet/production/%s.json" % short, ui_defs)

        for bid in sorted(TERMINAL_SCREENS) + sorted(INFO_SCREENS):
            self.assertIn(bid, DefinitionSet().devices)

        for core_id in CORE_BLOCK_IDS:
            # Verify every multiblock core maps to a blueprint & machine handler class.
            from endernet.common.multiblock_palette import BLUEPRINTS_BY_CORE

            bp = BLUEPRINTS_BY_CORE[core_id]
            self.assertIn(bp.blueprint_id, MACHINE_CLASSES)
            self.assertIn(bp.blueprint_id, MULTIBLOCK_UI_SCREENS)

        mb_ids = {spec.id for spec in MULTIBLOCK_BLOCKS}
        for modem_id in REMOTE_MODEM_IDS:
            self.assertIn(modem_id, mb_ids)

    def test_zero_pyc_or_pyo_files_under_endernet_scripts(self):
        leftovers = []
        for dp, _dirnames, filenames in os.walk(SCRIPTS_ROOT):
            for fn in filenames:
                if fn.endswith((".pyc", ".pyo")):
                    leftovers.append(os.path.relpath(os.path.join(dp, fn), REPO))
        self.assertEqual(leftovers, [], "Found compiled bytecode residue: %r" % (leftovers,))


class _FakeWorldNoModem(object):
    def modem_master_code(self, _nk):
        return ""

    def write_modem_master_code(self, _nk, _code):
        return True


class _FakeEvent(object):
    def __init__(self, block_name, x=10, y=64, z=10, dim=0, player_id="p1", item_name=""):
        self.blockName = block_name
        self.x = x
        self.y = y
        self.z = z
        self.dimensionId = dim
        self.playerId = player_id
        self.item = {"newItemName": item_name, "count": 1} if item_name else None
        self.cancelled = False

    def cancel(self):
        self.cancelled = True


class _FakeInvOps(object):
    def __init__(self, slots):
        self._slots = dict(slots)
        self.consumed = []

    def all_slots(self, _player_id):
        return dict(self._slots)

    def consume_slot(self, _player_id, eslot, count):
        self.consumed.append((eslot, count))
        item = self._slots.get(eslot)
        if not item or item.get("count", 0) < count:
            return 0, item
        item["count"] -= count
        return count, dict(item)


class TestSecurityAndPerfRegressions(unittest.TestCase):
    """R1 security and performance regression checks."""

    def test_on_block_use_cancels_event_on_remote_and_dense_modem_inspect(self):
        defs = DefinitionSet()
        reg = DeviceRegistry(defs)
        inspected = []
        binder = ServerEventBinder(
            queue=EventQueue(),
            world=_FakeWorldNoModem(),
            registry=reg,
            definitions=defs,
            player_dimension=lambda _pid: 0,
            on_remote_modem_inspect=lambda pid, nk: inspected.append((pid, nk)),
        )
        binder._held_item_id = lambda _pid, fb="": fb

        for modem_id in (REMOTE_CHANNEL_MODEM_ID, DENSE_CHANNEL_MODEM_ID):
            # Non-sneaking empty-hand inspect -> MUST cancel event & invoke callback.
            binder._is_sneaking = lambda _pid: False
            binder._open_limiter = type(binder._open_limiter)(0.0)
            ev = _FakeEvent(modem_id, x=5, y=64, z=7, player_id="p_" + modem_id)
            binder._on_block_use(ev)
            self.assertTrue(ev.cancelled, "Expected event.cancel() for %s" % modem_id)
            self.assertEqual(inspected[-1], ("p_" + modem_id, NodeKey(0, 5, 64, 7)))

            # Sneaking -> MUST NOT cancel or inspect.
            binder._is_sneaking = lambda _pid: True
            ev_sneak = _FakeEvent(modem_id, x=5, y=64, z=7, player_id="p_sneak")
            before = len(inspected)
            binder._on_block_use(ev_sneak)
            self.assertFalse(ev_sneak.cancelled)
            self.assertEqual(len(inspected), before)

            # Holding Config Card / Wrench / Wireless Terminal -> bypasses inspect branch.
            binder._is_sneaking = lambda _pid: False
            for tool_id in (CONFIG_CARD_ID, WRENCH_ID) + tuple(WIRELESS_TERMINAL_IDS):
                ev_tool = _FakeEvent(modem_id, x=5, y=64, z=7, player_id="p_tool", item_name=tool_id)
                before = len(inspected)
                binder._on_block_use(ev_tool)
                self.assertFalse(ev_tool.cancelled, "Tool %s should not trigger inspect cancel" % tool_id)
                self.assertEqual(len(inspected), before)

    def test_bind_modem_rejects_empty_oversized_and_non_ascii_master_codes(self):
        defs = DefinitionSet()
        reg = DeviceRegistry(defs)
        topo = NS(is_idle=lambda: True, mark_dirty=lambda _k: None)
        svc = RemoteModemService(defs, reg, topo, multiblocks=None, world=_FakeWorldNoModem())
        mk = NodeKey(0, 1, 64, 1)
        reg.register(mk, REMOTE_CHANNEL_MODEM_ID)

        for bad in ("", "   ", None, 123, "A" * 65, u"主骨干1", "abc\ndef", "abc\x7f", "ab cd"):
            ok, _msg = svc.bind_modem(mk, bad)
            self.assertFalse(ok, "Expected rejection for %r" % (bad,))
            self.assertEqual(reg.get(mk).config.get("modem_master_code", ""), "")

        ok_max, _msg_max = svc.bind_modem(mk, "A" * 64)
        self.assertTrue(ok_max)
        self.assertEqual(reg.get(mk).config.get("modem_master_code"), "A" * 64)

    def _build_online_master_with_modem(self):
        world = FakeBlockWorld()
        server = ServerBootstrap(
            multiblock_reader=world,
            multiblock_keepalive=FakeKeepalive(),
            multiblock_state_store=MemoryStateStore(),
            energy_policy=EnergyPolicy.dev_stand_in(),
        )
        server.start(bind_engine=False)
        bm_blocks = world.build_blueprint(
            0, "backbone", (0, 64, 4), variant_id="master_spire", facing="south", manager=server.multiblocks
        )
        for pos, bid in bm_blocks.items():
            if bid in ("endernet:multiblock_network_port", "endernet:baseband_coupling_port"):
                server.registry.register(NodeKey.from_tuple(0, pos), bid)
        cp_pos = [p for p, b in bm_blocks.items() if b == "endernet:baseband_coupling_port"][0]
        cp_key = NodeKey.from_tuple(0, cp_pos)
        server.registry.register(NodeKey(0, cp_pos[0], cp_pos[1], cp_pos[2] - 1), "endernet:network_baseband_32")
        server.registry.register(NodeKey(0, cp_pos[0] + 1, cp_pos[1], cp_pos[2] - 1), "endernet:creative_energy_source")
        server.topology.mark_all_dirty()
        for _ in range(6):
            server.tick()
        bm = server.multiblocks.machine_at(NodeKey(0, 0, 64, 4))
        self.assertEqual(bm.state, MachineState.ONLINE)

        modem_key = NodeKey(0, 100, 64, 100)
        server.registry.register(modem_key, REMOTE_CHANNEL_MODEM_ID)
        server.registry.register(NodeKey(0, 101, 64, 100), "endernet:common_terminal")
        server.remote_modems.observe(LifecycleChange(ChangeKind.ADDED, modem_key, REMOTE_CHANNEL_MODEM_ID))
        ok, msg = server.remote_modems.bind_modem(modem_key, bm.network_code)
        self.assertTrue(ok, msg)
        for _ in range(10):
            server.tick()
        return server, bm, modem_key, cp_key

    def test_observe_removed_and_unloaded_immediately_clear_modem_and_coupler_state(self):
        for kind in (ChangeKind.REMOVED, ChangeKind.UNLOADED):
            with self.subTest(side="modem", kind=kind):
                server, bm, modem_key, cp_key = self._build_online_master_with_modem()
                rm = server.remote_modems
                self.assertIn(modem_key, rm._modem_to_coupler)
                self.assertIn(cp_key, rm._coupler_to_modems)
                self.assertTrue(rm.links_of(modem_key))
                self.assertTrue(rm.links_of(cp_key))

                # Observe directly without running sync_allocations().
                rm.observe(LifecycleChange(kind, modem_key, REMOTE_CHANNEL_MODEM_ID))
                self.assertNotIn(modem_key, rm._states)
                self.assertNotIn(modem_key, rm._modem_to_coupler)
                self.assertNotIn(modem_key, rm._last_root_cap_q)
                self.assertNotIn(modem_key, rm._modem_keys)
                self.assertNotIn(cp_key, rm._coupler_to_modems)
                self.assertEqual(rm.links_of(modem_key), [])
                self.assertEqual(rm.links_of(cp_key), [])
                self.assertEqual(bm.remote_allocations, {})

            with self.subTest(side="coupler", kind=kind):
                server, bm, modem_key, cp_key = self._build_online_master_with_modem()
                rm = server.remote_modems
                rm.observe(LifecycleChange(kind, cp_key, "endernet:baseband_coupling_port"))
                self.assertNotIn(cp_key, rm._coupler_to_modems)
                self.assertNotIn(modem_key, rm._modem_to_coupler)
                self.assertNotIn(modem_key, rm._states)
                self.assertNotIn(modem_key, rm._last_root_cap_q)
                self.assertEqual(rm.links_of(cp_key), [])
                self.assertEqual(rm.links_of(modem_key), [])
                self.assertEqual(bm.remote_allocations, {})

    def test_sync_allocations_idle_fast_path_and_direct_registry_version_discovery(self):
        world = FakeBlockWorld()
        server = ServerBootstrap(multiblock_reader=world, energy_policy=EnergyPolicy.dev_stand_in())
        server.start(bind_engine=False)
        server.registry.register(NodeKey(0, 1, 64, 1), "endernet:common_terminal")
        for _ in range(3):
            server.tick()

        calls = []
        orig_all_records = server.registry.all_records

        def tracked_all_records():
            calls.append(1)
            return orig_all_records()

        server.registry.all_records = tracked_all_records

        # Zero modems & unchanged registry.version -> O(1) fast path without all_records().
        for _ in range(10):
            dirty = server.remote_modems.sync_allocations(admission=server.admission)
            self.assertEqual(dirty, 0)
        self.assertEqual(calls, [])

        # Direct registry.register() bypasses observe(), bumped version triggers discovery.
        modem_key = NodeKey(0, 50, 64, 50)
        v_before = server.registry.version
        server.registry.register(modem_key, DENSE_CHANNEL_MODEM_ID)
        self.assertGreater(server.registry.version, v_before)

        server.remote_modems.sync_allocations(admission=server.admission)
        self.assertEqual(len(calls), 1)
        st = server.remote_modems.status_of(modem_key)
        self.assertIsNotNone(st)
        self.assertEqual(st.max_u, 64)

        # Verify DeviceRegistry.version increments on mark_unloaded, reload, convert, and unregister.
        v1 = server.registry.version
        self.assertTrue(server.registry.mark_unloaded(modem_key))
        self.assertGreater(server.registry.version, v1)
        v2 = server.registry.version
        server.registry.register(modem_key, DENSE_CHANNEL_MODEM_ID)
        self.assertGreater(server.registry.version, v2)
        v3 = server.registry.version
        server.registry.convert(NodeKey(0, 1, 64, 1), "endernet:crafting_terminal")
        self.assertGreater(server.registry.version, v3)
        v4 = server.registry.version
        server.registry.unregister(modem_key)
        self.assertGreater(server.registry.version, v4)

    def test_anchor_feed_crystal_rejects_non_zero_aux_and_accepts_aux_zero(self):
        world = FakeBlockWorld()
        server = ServerBootstrap(
            multiblock_reader=world,
            multiblock_keepalive=FakeKeepalive(),
            multiblock_state_store=MemoryStateStore(),
            energy_policy=EnergyPolicy.dev_stand_in(),
        )
        server.start(bind_engine=False)
        core_pos = (0, 64, 0)
        blocks = world.build_blueprint(
            0, "chunk_anchor", core_pos, facing="south", manager=server.multiblocks
        )
        for pos, bid in blocks.items():
            if server.definitions.has(bid):
                server.registry.register(NodeKey.from_tuple(0, pos), bid)
        server.multiblocks.detector.flush_dirty()
        core_key = NodeKey.from_tuple(0, core_pos)
        machine = server.multiblocks.machine_at(core_key)
        self.assertTrue(machine.formed)
        initial_buf = machine.crystal_buffer
        action_payload = {
            "action": "anchor_feed_crystal",
            "core_pos": [0, core_pos[0], core_pos[1], core_pos[2]],
        }

        # Non-zero aux (newAuxValue=1 and auxValue=2) MUST be rejected.
        inv_bad = _FakeInvOps({
            0: {"newItemName": "endernet:resonance_stabilizer_crystal", "newAuxValue": 1, "count": 4},
            1: {"newItemName": "endernet:resonance_stabilizer_crystal", "auxValue": 2, "count": 4},
        })
        ui_bad = MultiblockUiService(server, inv_ops=inv_bad, publish=lambda _p, _s: None)
        ui_bad.handle_action("p1", action_payload)
        self.assertEqual(inv_bad.consumed, [])
        self.assertEqual(machine.crystal_buffer, initial_buf)

        # Malformed string aux ("bad") MUST NOT raise ValueError and MUST NOT consume slot 0.
        inv_malformed = _FakeInvOps({
            0: {"newItemName": "endernet:resonance_stabilizer_crystal", "newAuxValue": "bad", "count": 2},
        })
        ui_malformed = MultiblockUiService(server, inv_ops=inv_malformed, publish=lambda _p, _s: None)
        ui_malformed.handle_action("p1", action_payload)
        self.assertEqual(inv_malformed.consumed, [])
        self.assertEqual(machine.crystal_buffer, initial_buf)

        # Malformed slot 0 MUST be skipped so valid aux=0 in slot 1 is consumed instead.
        inv_skip = _FakeInvOps({
            0: {"newItemName": "endernet:resonance_stabilizer_crystal", "newAuxValue": "bad", "count": 2},
            1: {"newItemName": "endernet:resonance_stabilizer_crystal", "newAuxValue": 0, "count": 2},
        })
        ui_skip = MultiblockUiService(server, inv_ops=inv_skip, publish=lambda _p, _s: None)
        ui_skip.handle_action("p1", action_payload)
        self.assertEqual(inv_skip.consumed, [(1, 1)])
        self.assertEqual(machine.crystal_buffer, initial_buf + 1)

        # newAuxValue=None with auxValue=1, plus bool/float/negative aux values MUST be rejected.
        rejected_items = [
            ("none_with_aux1", {"newItemName": "endernet:resonance_stabilizer_crystal", "newAuxValue": None, "auxValue": 1, "count": 2}),
            ("bool_true", {"newItemName": "endernet:resonance_stabilizer_crystal", "newAuxValue": True, "count": 2}),
            ("bool_false", {"newItemName": "endernet:resonance_stabilizer_crystal", "newAuxValue": False, "count": 2}),
            ("float_zero", {"newItemName": "endernet:resonance_stabilizer_crystal", "newAuxValue": 0.0, "count": 2}),
            ("float_half", {"newItemName": "endernet:resonance_stabilizer_crystal", "newAuxValue": 0.5, "count": 2}),
            ("negative_one", {"newItemName": "endernet:resonance_stabilizer_crystal", "newAuxValue": -1, "count": 2}),
            ("aux_bool_false", {"newItemName": "endernet:resonance_stabilizer_crystal", "newAuxValue": None, "auxValue": False, "count": 2}),
            ("aux_float_zero", {"newItemName": "endernet:resonance_stabilizer_crystal", "newAuxValue": None, "auxValue": 0.0, "count": 2}),
            ("aux_negative_one", {"newItemName": "endernet:resonance_stabilizer_crystal", "newAuxValue": None, "auxValue": -1, "count": 2}),
        ]
        for label, item_dict in rejected_items:
            with self.subTest(rejected=label):
                buf_before = machine.crystal_buffer
                inv = _FakeInvOps({0: dict(item_dict)})
                ui = MultiblockUiService(server, inv_ops=inv, publish=lambda _p, _s: None)
                ui.handle_action("p1", action_payload)
                self.assertEqual(inv.consumed, [], label)
                self.assertEqual(machine.crystal_buffer, buf_before, label)

        # Valid aux=0, newAuxValue=None with auxValue=0, missing aux keys, and "0" MUST be accepted.
        accepted_items = [
            ("int_zero", {"newItemName": "endernet:resonance_stabilizer_crystal", "newAuxValue": 0, "count": 2}),
            ("none_with_aux0", {"newItemName": "endernet:resonance_stabilizer_crystal", "newAuxValue": None, "auxValue": 0, "count": 2}),
            ("missing_aux", {"newItemName": "endernet:resonance_stabilizer_crystal", "count": 2}),
            ("str_zero", {"newItemName": "endernet:resonance_stabilizer_crystal", "newAuxValue": "0", "count": 2}),
        ]
        for label, item_dict in accepted_items:
            with self.subTest(accepted=label):
                buf_before = machine.crystal_buffer
                inv = _FakeInvOps({0: dict(item_dict)})
                ui = MultiblockUiService(server, inv_ops=inv, publish=lambda _p, _s: None)
                ui.handle_action("p1", action_payload)
                self.assertEqual(inv.consumed, [(0, 1)], label)
                self.assertEqual(machine.crystal_buffer, buf_before + 1, label)


if __name__ == "__main__":
    unittest.main()
