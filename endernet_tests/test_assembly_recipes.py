# coding=utf-8
"""装配仓专用配方（2026-11-19 配方改革）：只有样板终端的合成模式认，工作台做不出来。

终界波发射器是 3 级控制器的进度锁：配方不进行为包（`gen_materials` 不生成），由
`AssemblyRecipeSource` 叠在引擎配方来源上，只接给样板终端；合成终端的工作台照旧只认引擎配方。
"""

import unittest

import testsupport  # noqa: F401
from endernet.common.materials import ASSEMBLY_RECIPES
from endernet.common.resources import ResourceKey
from endernet.server.adapters.recipes import AssemblyRecipeSource, EngineRecipeSource
from endernet.server.crafting.terminals.template import detect_crafting_output

EMITTER = "endernet:ender_wave_emitter"


def empty_engine():
    """引擎那边查不到任何配方（工作台做不出发射器）。"""
    return EngineRecipeSource(fetch=lambda *args: [], input_fetch=lambda *args: [])


def emitter_cells():
    spec = ASSEMBLY_RECIPES[0]
    cells = []
    for row in spec.shape:
        for letter in row:
            cells.append(None if letter == " " else (spec.key[letter][0], 0, 1))
    return tuple(cells)


class AssemblyRecipeSourceTests(unittest.TestCase):
    def test_template_detects_the_emitter_but_the_workbench_source_does_not(self):
        engine = empty_engine()
        template = AssemblyRecipeSource(engine)
        cells = emitter_cells()
        self.assertEqual(detect_crafting_output(cells, template), {"name": EMITTER, "aux": 0, "count": 1})
        self.assertIsNone(detect_crafting_output(cells, engine))

    def test_lookup_by_output_and_by_input(self):
        template = AssemblyRecipeSource(empty_engine())
        self.assertEqual(len(template.recipes_for(ResourceKey.item(EMITTER))), 1)
        self.assertEqual(template.recipes_for(ResourceKey.item("endernet:network_core")), [])
        uses = template.recipes_for_input(ResourceKey.item("minecraft:chorus_fruit_popped"))
        self.assertEqual([recipe.output_preview().name for recipe in uses], [EMITTER])

    def test_engine_recipes_come_first(self):
        """引擎给的顺序就是游戏里生效的顺序：装配仓配方排在后面。"""
        engine = empty_engine()
        marker = object()
        engine.recipes_for = lambda key: [marker]
        self.assertIs(AssemblyRecipeSource(engine).recipes_for(ResourceKey.item(EMITTER))[0], marker)


if __name__ == "__main__":
    unittest.main()
