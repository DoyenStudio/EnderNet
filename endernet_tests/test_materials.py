# coding=utf-8
"""生存内容的可达性、状态安全及生成文件回归。"""

import json
import os
import sys
import unittest

import testsupport

from endernet.common.definitions import DefinitionSet, MATERIAL_ITEMS, MACHINE_BLOCKS, ORE_BLOCKS
from endernet.common.materials import ASSEMBLY_RECIPES, CRAFT_RECIPES, MACHINE_RECIPES, ORE_ID, GENERATOR_ID
from endernet.common.multiblocks import MULTIBLOCK_BLOCKS

SCRIPTS = os.path.join(testsupport.REPO_ROOT, "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
import gen_materials  # noqa: E402
import gen_blocks  # noqa: E402


class TestSurvivalRecipes(unittest.TestCase):
    def test_recipe_ids_and_ingredient_multisets_are_unique(self):
        ids = [recipe.id for recipe in CRAFT_RECIPES]
        self.assertEqual(len(ids), len(set(ids)))
        keys = [(recipe.kind, tuple(sorted(recipe.inputs))) for recipe in CRAFT_RECIPES]
        self.assertEqual(len(keys), len(set(keys)))

    def test_crafting_slots_and_batch_yields(self):
        outputs = {}
        for recipe in CRAFT_RECIPES:
            self.assertGreater(recipe.count, 0)
            self.assertLessEqual(sum(count for _, count, _ in recipe.inputs), 9)
            outputs[recipe.output] = recipe.count
        for short, count in (("ender_glass_cable", 8), ("ender_cable", 6),
                             ("ender_dense_cable", 4), ("p2p_network_tunnel", 2),
                             ("blank_template", 8), ("quartz_casing", 1), ("reinforced_casing", 1),
                             ("interface_core", 2), ("ender_alloy_frame", 4), ("quantum_glass", 4)):
            self.assertEqual(outputs["endernet:" + short], count)

    def test_retired_ae2_recursive_storage_components_are_gone(self):
        """2026-12-01 存储改革：退役 AE2 式 4 合 1 递归存储组件，改为 G1–G6 代际工艺线。"""
        material_ids = set(spec.id for spec in MATERIAL_ITEMS)
        for retired in ("endernet:storage_component_1k",
                        "endernet:storage_component_4k",
                        "endernet:storage_component_16k"):
            self.assertNotIn(retired, material_ids)
        self.assertGreaterEqual(len(ASSEMBLY_RECIPES), 4)

    def test_every_medium_is_its_own_housing_plus_generation_cores(self):
        """G1–G3 工作台有序对称装配（外壳 + 核心介质件），G4–G6 改由谐振介质封装机精密封装（不在工作台）。"""
        craft_recipes = dict((r.output, r) for r in CRAFT_RECIPES)
        machine_recipes = dict((r.output, r) for r in MACHINE_RECIPES)
        craft_expected = {
            "singleside_tape": ("tape_housing", 1, "magnetic_strip", 1),
            "doubleside_tape": ("tape_housing", 1, "magnetic_strip", 2),
            "archive_tape": ("archive_tape_housing", 1, "archive_core", 1),
            "softdisk_standard": ("softdisk_housing", 1, "magnetic_disc", 1),
            "softdisk_high": ("softdisk_housing", 1, "magnetic_disc", 2),
            "hdd_mk1": ("hdd_housing", 1, "ender_steel_platter", 1),
            "hdd_mk2": ("hdd_housing", 1, "ender_steel_platter", 2),
            "hdd_mk3": ("hdd_housing", 2, "ender_steel_platter", 4),
        }
        assembler_expected = {
            "ssd_mk1": ("ssd_housing", 1, "resonance_flash_array", 1),
            "ssd_mk2": ("ssd_housing", 1, "resonance_flash_array", 2),
            "ssd_mk3": ("ssd_housing", 2, "resonance_flash_array", 4),
            "holodisk_mk1": ("holodisk_housing", 1, "holographic_prism", 1),
            "holodisk_mk2": ("holodisk_housing", 1, "holographic_prism", 2),
            "holodisk_mk3": ("holodisk_housing", 2, "holographic_prism", 4),
            "quantum_disk_mk1": ("quantum_disk_housing", 1, "quantum_lattice", 1),
            "quantum_disk_mk2": ("quantum_disk_housing", 1, "quantum_lattice", 2),
            "quantum_disk_mk3": ("quantum_disk_housing", 1, "quantum_lattice", 4),
        }
        defs = DefinitionSet()
        all_expected = set("endernet:" + short for short in craft_expected) | set(
            "endernet:" + short for short in assembler_expected)
        self.assertEqual(all_expected, set(defs.item_mediums))
        for medium, (housing, h_count, core, count) in craft_expected.items():
            recipe = craft_recipes["endernet:" + medium]
            self.assertTrue(recipe.shaped, medium)
            counts = dict((name, qty) for name, qty, _ in recipe.inputs)
            self.assertEqual(counts.get("endernet:" + housing), h_count, medium)
            self.assertEqual(counts.get("endernet:" + core), count, medium)
            self.assertEqual(craft_recipes["endernet:" + housing].count, 1)
        for medium, (housing, h_count, core, count) in assembler_expected.items():
            self.assertNotIn("endernet:" + medium, craft_recipes, medium)
            recipe = machine_recipes["endernet:" + medium]
            self.assertEqual(recipe.machine, "endernet:resonance_medium_fabricator", medium)
            counts = dict(recipe.inputs)
            self.assertEqual(counts.get("endernet:" + housing), h_count, medium)
            self.assertEqual(counts.get("endernet:" + core), count, medium)
            self.assertEqual(craft_recipes["endernet:" + housing].count, 1)

    def test_shaped_recipes_fit_the_grid_and_match_their_inputs(self):
        """有序配方：摆法去掉了全空的行列、不超过 3 × 3，展开的原料与摆法逐个对得上。"""
        for recipe in CRAFT_RECIPES + ASSEMBLY_RECIPES:
            if not recipe.shaped:
                continue
            rows = recipe.shape
            self.assertTrue(1 <= len(rows) <= 3 and all(len(row) == len(rows[0]) <= 3 for row in rows), recipe.id)
            self.assertTrue(rows[0].strip() and rows[-1].strip(), recipe.id)
            self.assertTrue(any(row[0] != " " for row in rows) and any(row[-1] != " " for row in rows), recipe.id)
            letters = [letter for row in rows for letter in row if letter != " "]
            expected = sorted((recipe.key[letter][0], letters.count(letter), recipe.key[letter][1])
                              for letter in set(letters))
            self.assertEqual(sorted(recipe.inputs, key=repr), sorted(expected, key=repr), recipe.id)

    def test_charged_crystal_is_eight_redstone_around_a_crystal(self):
        recipe = dict((r.output, r) for r in CRAFT_RECIPES)["endernet:charged_resonance_crystal"]
        self.assertEqual(recipe.shape, ("RRR", "RCR", "RRR"))
        payload = gen_materials.recipe_json(recipe)["minecraft:recipe_shaped"]
        self.assertEqual(payload["key"]["R"], {"item": "minecraft:redstone", "data": 0})
        self.assertEqual(payload["tags"], ["crafting_table"])

    def test_assembly_only_recipes_never_reach_the_crafting_table(self):
        """终界波发射器只有装配仓能做：不在工作台表里，也不生成配方文件。"""
        outputs = set(recipe.output for recipe in CRAFT_RECIPES)
        files = gen_materials.generated_files()
        for recipe in ASSEMBLY_RECIPES:
            self.assertEqual(recipe.kind, "assembly")
            self.assertNotIn(recipe.output, outputs)
            self.assertFalse(any(recipe.output.split(":")[1] in path for path in files), recipe.id)

    def test_removed_items_have_no_recipe_files_left(self):
        self.assertEqual(gen_materials.stale_recipes(gen_materials.generated_files()), [])

    def test_all_registered_survival_content_has_a_reachable_recipe(self):
        defs = DefinitionSet()
        targets = set(defs.devices) | set(defs.cables) | set(defs.parts) | set(defs.item_keys())
        targets.update(spec.id for spec in MACHINE_BLOCKS)
        targets.update(spec.id for spec in MULTIBLOCK_BLOCKS)
        targets.difference_update(("endernet:creative_energy_source",))
        # 矿石由世界生成提供，原版材料由原版玩法提供。
        available = {ORE_ID}
        all_recipes = [(r.output, [name for name, _, _ in r.inputs]) for r in CRAFT_RECIPES + ASSEMBLY_RECIPES]
        all_recipes += [(r.output, [name for name, _ in r.inputs] + [r.machine]) for r in MACHINE_RECIPES]
        # 已写入配方的工厂样板由样板终端编码空样板获得
        all_recipes.append(("endernet:encoded_template", ["endernet:blank_template", "endernet:template_terminal"]))
        for _output, inputs in all_recipes:
            available.update(name for name in inputs if name.startswith(("minecraft:", "#minecraft:")))
        while True:
            before = len(available)
            for output, inputs in all_recipes:
                if all(name in available for name in inputs):
                    available.add(output)
            if len(available) == before:
                break
        self.assertEqual(targets - available, set())

    def test_stateful_products_are_never_consumed_by_native_recipes(self):
        defs = DefinitionSet()
        forbidden = set(defs.devices) | set(defs.parts) | set(defs.item_mediums) | set(defs.item_templates) | set(defs.item_tools)
        forbidden.difference_update(("endernet:network_baseband_8", "endernet:network_baseband_16"))
        for recipe in CRAFT_RECIPES:
            self.assertFalse(forbidden.intersection(name for name, _, _ in recipe.inputs), recipe.id)

    def test_four_terminal_shapes_are_distinct_outputs(self):
        """整方块终端与面板同一个配方，只是面板的光缆换成石英机壳。"""
        recipes = dict((r.output, r) for r in CRAFT_RECIPES)
        swap = {"endernet:ender_glass_cable": "endernet:quartz_casing"}
        for kind in ("common", "crafting", "template", "factory"):
            part = recipes["endernet:" + kind + "_terminal_panel"]
            block = recipes["endernet:" + kind + "_terminal"]
            self.assertNotEqual(part.id, block.id)
            self.assertEqual(sorted(block.inputs),
                             sorted((swap.get(name, name), count, data) for name, count, data in part.inputs))
            if part.shaped:
                grid = lambda recipe, rename: [rename(recipe.key[letter][0]) if letter != " " else None
                                               for row in recipe.shape for letter in row]
                self.assertEqual(grid(block, lambda name: name), grid(part, lambda name: swap.get(name, name)))

    def test_netease_dye_data_and_planks_tag_are_explicit(self):
        recipes = dict((r.output, r) for r in CRAFT_RECIPES)
        self.assertIn(("minecraft:dye", 1, 6), recipes["endernet:resonance_glass"].inputs)
        self.assertIn(("minecraft:dye", 1, 4), recipes["endernet:fluid_seal"].inputs)
        payload = gen_materials.recipe_json(recipes["endernet:tape_housing"])
        self.assertIn({"tag": "minecraft:planks"}, payload["minecraft:recipe_shaped"]["key"].values())

    def test_chests_use_vanilla_unrestricted_ingredient_metadata(self):
        count = 0
        for recipe in CRAFT_RECIPES:
            payload = gen_materials.recipe_json(recipe)
            if recipe.kind != "crafting":
                continue
            body = payload.get("minecraft:recipe_shapeless") or payload["minecraft:recipe_shaped"]
            for ingredient in body.get("ingredients") or body["key"].values():
                if ingredient.get("item") == "minecraft:chest":
                    count += 1
                    self.assertNotIn("data", ingredient, recipe.id)
        self.assertGreater(count, 0)


class TestProductionAssets(unittest.TestCase):
    def test_ore_normal_loot_does_not_require_a_nonexistent_enchantment(self):
        pools = gen_materials.ore_loot()["pools"]
        self.assertEqual(len(pools), 1)
        self.assertNotIn("conditions", pools[0])
        self.assertEqual(pools[0]["rolls"], 1)
        self.assertEqual(pools[0]["entries"], [
            {"type": "item", "name": "endernet:resonance_crystal", "weight": 1,
             "functions": [{"function": "set_count", "count": {"min": 2, "max": 3}}]}])

    def test_feature_filenames_match_their_identifiers(self):
        for relative, payload in gen_materials.generated_files().items():
            if "/netease_features/" in relative:
                body = payload["minecraft:ore_feature"]
            elif "/netease_feature_rules/" in relative:
                body = payload["minecraft:feature_rules"]
            else:
                continue
            short_id = body["description"]["identifier"].split(":", 1)[1]
            self.assertEqual(os.path.basename(relative), short_id + ".json")

    def test_all_generated_files_match_source(self):
        for relative, expected in gen_materials.generated_files().items():
            path = os.path.join(testsupport.REPO_ROOT, relative)
            with open(path, "rb") as handle:
                actual = json.loads(handle.read().decode("utf-8"))
            self.assertEqual(actual, expected, relative)

    def test_every_machine_is_a_network_device_and_native_containers_remain(self):
        """2026-11-18 作者定：生产机器全部允许接网，容器照旧由引擎管。"""
        defs = DefinitionSet()
        for spec in MACHINE_BLOCKS:
            self.assertTrue(defs.has(spec.id), spec.id)
            payload = gen_blocks.build_independent_machine_json(spec)["minecraft:block"]
            self.assertEqual(payload["components"]["netease:block_container"]["container_size"], spec.slots)
            self.assertTrue(payload["components"]["netease:block_entity"]["tick"])

    def test_ore_only_replaces_end_stone_in_end_biomes(self):
        self.assertEqual(gen_materials.ore_feature()["format_version"], "1.14.0")
        ore = gen_materials.ore_feature()["minecraft:ore_feature"]
        self.assertEqual(ore["replace_rules"], [{"places_block": ORE_ID, "may_replace": ["minecraft:end_stone"]}])
        rule = gen_materials.ore_rule()["minecraft:feature_rules"]
        self.assertEqual(rule["conditions"]["minecraft:biome_filter"][0]["value"], "the_end")
        self.assertEqual(rule["distribution"]["y"]["extent"], [32, 72])
        self.assertEqual(gen_blocks.build_ore_json(ORE_ID)["minecraft:block"]["components"]["netease:tier"]["level"], 2)

    def test_source_materials_and_blocks_are_named(self):
        names = gen_materials.localization()
        for spec in MATERIAL_ITEMS:
            self.assertEqual(names["item.%s.name" % spec.id], spec.label)
        for block_id, label in ORE_BLOCKS:
            self.assertEqual(names["tile.%s.name" % block_id], label)
