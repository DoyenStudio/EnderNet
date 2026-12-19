# coding=utf-8
"""MEI public-component contract, source data fidelity and unload regression."""
import unittest
import json
import os
import re
from types import SimpleNamespace as NS
from unittest.mock import Mock

import testsupport  # noqa: F401
from endernet.client import mei
from test_cable_blocks import scripts_module
from endernet.common.materials import MACHINE_BLOCKS, MACHINE_RECIPES
from endernet.server.production.machine import fuel_item, FUEL_TICKS, GENERATOR_RATE


class Ingredient(object):
    def __init__(self, stacks, amount=1):
        self.stacks, self.amount = stacks, amount

    def get_stacks(self):
        return self.stacks

    def get_amount(self):
        return self.amount

    def get_chance(self):
        return 1


class Recipe(object):
    def __init__(self, recipe_type, inputs, outputs, recipe_id=None, data=None):
        self.Type, self.Inputs, self.Outputs = recipe_type, inputs, outputs
        self.Id, self.Data = recipe_id, data

    def GetInputs(self):
        return self.Inputs

    def GetPrimaryOutput(self):
        return self.Outputs[0] if self.Outputs else None

    def GetOutputs(self):
        return self.Outputs

    def GetCatalysts(self):
        return []


class Source(object):
    def __init__(self, category_id):
        self.CategoryId, self.recipes = category_id, []

    def AddAll(self, recipes):
        self.recipes.extend(recipes)


class Factory(object):
    def __init__(self):
        self.missing = set()

    def GetItem(self, ItemId, AuxValue=0):
        if (ItemId, AuxValue) in self.missing:
            raise ValueError(ItemId)
        return NS(stack=lambda count=1: (ItemId, AuxValue, count))

    def GetStacksFromIds(self, ids):
        return [self.GetItem(name).stack() for name in ids]


class Registry(object):
    def __init__(self):
        self.categories, self.sources, self.scripts = {}, {}, {}

    def RegisterCategory(self, category):
        if category.category_id in self.categories:
            return False
        self.categories[category.category_id] = category
        return True

    def RegisterSource(self, source):
        self.sources[source.CategoryId] = source
        return True

    def RegisterScript(self, category_id, script):
        self.scripts[category_id] = script
        return True

    def UnRegisterScript(self, category_id):
        self.scripts.pop(category_id, None)

    def UnRegisterCategory(self, category_id):
        self.categories.pop(category_id, None)
        self.sources.pop(category_id, None)


def context():
    registry = Registry()
    return NS(
        Types=NS(Ingredient=Ingredient, Recipe=Recipe, RecipeCategory=NS, StaticRecipeSource=Source),
        Registry=NS(ItemFactory=Factory(), SourceRegistry=registry, RecipeUIManager=registry),
        UI=NS(Binding=NS(RecipeUIScript=object, RecipeBinder=NS(Group=lambda prefixes: lambda fn: fn)),
              Slots=NS(render_slot=lambda control, ingredient: (control, ingredient))),
        Log=Mock(),
    )


def registered_ui_documents():
    root = os.path.join(testsupport.REPO_ROOT, 'endernet_rp')
    with open(os.path.join(root, 'ui', '_ui_defs.json'), encoding='utf-8') as handle:
        paths = json.load(handle)['ui_defs']
    documents = {}
    for relative in paths:
        with open(os.path.join(root, relative), encoding='utf-8') as handle:
            document = json.load(handle)
        documents[document['namespace']] = document
    return documents


def ui_control_references(value):
    """Find inherited controls and qualified control templates, excluding inputs."""
    if isinstance(value, dict):
        for key, child in value.items():
            if '@' in key:
                reference = key.split('@', 1)[1]
                if not reference.startswith('$') and '.' in reference:
                    yield reference
            if ((key.startswith('$') or key.endswith('_template')) and isinstance(child, str)
                    and re.match(r'^[A-Za-z_]\w*\.[A-Za-z_]\w*$', child)
                    and not child.startswith('button.')):
                yield child
            for reference in ui_control_references(child):
                yield reference
    elif isinstance(value, list):
        for child in value:
            for reference in ui_control_references(child):
                yield reference


def local_ui_instance(documents, key, value):
    """Resolve the local inheritance needed by the recipe script's control paths."""
    result = {}
    if '@' in key:
        reference = key.split('@', 1)[1]
        if reference.split('.', 1)[0] in documents:
            result.update(local_ui_control(documents, reference))
    result.update(value)
    return result


def local_ui_control(documents, reference):
    namespace, name = reference.split('.', 1)
    document = documents[namespace]
    key = next(key for key in document if key.split('@', 1)[0] == name)
    return local_ui_instance(documents, key, document[key])


def local_ui_path(documents, reference, path):
    control = local_ui_control(documents, reference)
    for segment in path.split('/'):
        children = [(key, child) for entry in control.get('controls', [])
                    for key, child in entry.items() if key.split('@', 1)[0] == segment]
        if len(children) != 1:
            raise AssertionError('%s/%s: missing or ambiguous %s' % (reference, path, segment))
        control = local_ui_instance(documents, *children[0])
    return control


class MeiUiDependencyTests(unittest.TestCase):
    def test_registered_ui_uses_only_bundled_vanilla_and_mei_namespaces(self):
        documents = registered_ui_documents()
        allowed = set(documents) | {
            'common', 'common_toggles', 'container', 'gameplay',
            'netease_container_pocket', 'netease_editor_template_namespace',
            'mei_common', 'mei_recipe_common',
        }
        missing = sorted((namespace, reference)
                         for namespace, document in documents.items()
                         for reference in ui_control_references(document)
                         if reference.split('.', 1)[0] not in allowed)
        self.assertEqual(missing, [], 'UI controls require an unbundled optional mod')

    def test_recipe_pages_do_not_use_skybluetech_resource_paths(self):
        documents = registered_ui_documents()
        for namespace, document in documents.items():
            with self.subTest(namespace=namespace):
                self.assertFalse('textures/ui/skybluetech/' in json.dumps(document),
                                 '%s requires an unbundled SkyBlueTech texture' % namespace)

    def test_three_recipe_layouts_keep_real_animation_masks_and_mei_hover(self):
        documents = registered_ui_documents()
        for layout in mei.ROW_LAYOUTS:
            reference = layout.namespace + '.content_panel'
            generating = layout.generating
            with self.subTest(namespace=layout.namespace):
                if layout.powered:
                    power_mask = local_ui_path(documents, reference, 'power/bar/mask')
                    self.assertEqual(power_mask['type'], 'image')
                    texture = power_mask['texture']
                    self.assertTrue(texture.startswith('textures/endernet/'), texture)
                    self.assertTrue(os.path.isfile(os.path.join(
                        testsupport.REPO_ROOT, 'endernet_rp', texture + '.png')), texture)
                    info = local_ui_path(documents, reference, 'power/info')
                    overlay = next(key for entry in info['controls'] for key in entry
                                   if key.split('@', 1)[0] == 'overlay')
                    self.assertEqual(overlay, 'overlay@mei_common.slot_overlay')
                else:
                    # 灌注器不耗 EN：页上没有能量条
                    with self.assertRaises(AssertionError):
                        local_ui_path(documents, reference, 'power/bar/mask')
                self.assertEqual(local_ui_path(documents, reference, 'body/progress/mask')['type'], 'image')
                self.assertEqual(local_ui_path(documents, reference, 'body/mode')['type'], 'label')
                for index in range(layout.inputs):
                    slot = local_ui_path(documents, reference, 'body/input%d' % index)
                    self.assertIn('0@mei_common.item_panel', slot['controls'][0])
                if layout.output:
                    slot = local_ui_path(documents, reference, 'body/output')
                    self.assertIn('0@mei_common.item_panel', slot['controls'][0])

    def test_recipe_pages_are_generated(self):
        """配方页由 `scripts/gen_mei_recipes.py` 按 `mei.ROW_LAYOUTS` 生成，仓库里的就是生成的那份，
        `_ui_defs` 里 mei_recipes 下只登记生成的这几份。"""
        generator = scripts_module('gen_mei_recipes')
        outputs = generator.documents()
        self.assertEqual(len(outputs), len(mei.ROW_LAYOUTS) + 1)
        for relative, expected in outputs.items():
            with open(os.path.join(testsupport.REPO_ROOT, 'endernet_rp', relative), encoding='utf-8') as handle:
                self.assertEqual(json.load(handle), expected, relative)
        with open(os.path.join(testsupport.REPO_ROOT, 'endernet_rp', 'ui', '_ui_defs.json'),
                  encoding='utf-8') as handle:
            defs = json.load(handle)['ui_defs']
        self.assertEqual(sorted(entry for entry in defs if entry.startswith(generator.UI_DIR + '/')),
                         sorted(outputs))

    def test_recipe_rows_are_compact_and_inside_their_panel(self):
        """矮行（高 44）按钮横排在下方（照 SkyBlueTech MetalHammer / MEI 切石机页）；
        高行（高 68，压印机/热压机）按钮竖排在右边（照 SkyBlueTech Compressor）。
        格子、进度、能量条都在内容区里，原料格数够这台机器最多的配方用。"""
        documents = registered_ui_documents()
        common = documents['endernet_recipe_common']
        bar = common['energy_meter']['controls'][0]['bar']
        self.assertEqual(bar['size'], ['100%+-2px', '100%+-2px'])
        mask = bar['controls'][1]['mask']
        self.assertNotIn('tiled', mask)
        self.assertEqual(mask['size'], ['100%', '100%'])
        font_scale = common['mode_label'].get('font_scale_factor', 1.0)
        self.assertEqual(font_scale, 0.8)
        for layout in mei.ROW_LAYOUTS:
            with self.subTest(machine=layout.machine):
                width, height = layout.size
                x, y, w, h = layout.energy_bar
                self.assertEqual((h - 2 - 1) % 3, 0, '刻度区按整格 3 像素')
                self.assertEqual(height, 68 if layout.stacked else 44)
                if layout.horizontal_buttons:
                    self.assertEqual(layout.size, (164, 44))
                    self.assertEqual(layout.panel_size, (188, 64))
                else:
                    self.assertEqual(layout.size, (148, 68))
                    self.assertEqual(layout.panel_size, (188, 72))
                page = documents[layout.namespace]
                self.assertEqual(
                    page['PREVIEW@mei_recipe_common.preview']['$recipe_content_template'],
                    layout.namespace + '.content_panel',
                )
                panel = page['recipe@mei_recipe_common.recipe_panel']
                self.assertEqual(panel['size'], list(layout.panel_size))
                self.assertEqual(panel['size'][0], mei.PANEL_WIDTH)
                wrapper = panel['controls'][0]['wrapper']
                self.assertEqual(wrapper['size'], [width, height])
                self.assertEqual(wrapper.get('offset', [0, 0]), list(layout.wrapper_offset))
                # 验证 wrapper 与动作按钮都在 MEI 对话框内框 [DIALOG_MARGIN, panel_w - DIALOG_MARGIN] 里不超界
                panel_w, panel_h = panel['size']
                ox, oy = wrapper.get('offset', [0, 0])
                wrapper_left = (panel_w - width) / 2.0 + ox
                wrapper_right = wrapper_left + width
                visual_right = wrapper_right + (0 if layout.horizontal_buttons else mei.BUTTON_COL_WIDTH)
                self.assertGreaterEqual(wrapper_left, mei.DIALOG_MARGIN)
                self.assertLessEqual(visual_right, panel_w - mei.DIALOG_MARGIN)
                self.assertEqual(wrapper_left, panel_w - visual_right, '内容区与按钮栏整体应水平居中')
                if layout.horizontal_buttons:
                    self.assertGreaterEqual(oy, 0)
                    self.assertLessEqual(oy + height + 3 + 13, panel_h)
                else:
                    wrapper_top = (panel_h - height) / 2.0 + oy
                    self.assertGreaterEqual(wrapper_top, 0)
                    self.assertLessEqual(max(wrapper_top + height, wrapper_top + 56), panel_h)
                buttons = [key for entry in wrapper['controls'] for key in entry if key.startswith('buttons@')]
                self.assertEqual(buttons, ['buttons@mei_recipe_common.buttons_panel_'
                                           + ('horizontal' if layout.horizontal_buttons else 'vertical')])
                body = local_ui_path(documents, layout.namespace + '.content_panel', 'body')
                for entry in body['controls']:
                    name, control = next(iter(entry.items()))
                    if 'offset' not in control:
                        continue
                    left, top = control['offset']
                    size = control.get('size') or local_ui_instance(documents, name, control).get('size')
                    if isinstance(size, list) and all(isinstance(v, int) for v in size):
                        self.assertLessEqual(left + size[0], width - x, name)
                        self.assertLessEqual(top + size[1], height - y, name)
                mode_ctrl = local_ui_path(documents, layout.namespace + '.content_panel', 'body/mode')
                avail_text_w = width - mode_ctrl['offset'][0] - mei.PAD
                texts = [mei.recipe_text({'mode': r.mode, 'ticks': r.duration_ticks, 'power': r.power_en})
                         for r in MACHINE_RECIPES if r.machine == layout.machine]
                if layout.machine == mei.GENERATOR:
                    texts.append(mei.recipe_text(
                        {'mode': 'generate', 'ticks': FUEL_TICKS, 'power': GENERATOR_RATE}))
                for raw_text in texts:
                    clean = re.sub(r'§[0-9a-fk-or]', '', raw_text)
                    est_w = sum(10.0 if ord(ch) >= 0x4e00 else (3.0 if ch in ' .·' else 6.0)
                                for ch in clean) * font_scale
                    self.assertLessEqual(est_w, avail_text_w, (layout.machine, raw_text))
                most = max([len(r.inputs) for r in MACHINE_RECIPES if r.machine == layout.machine] or [1])
                self.assertEqual(layout.inputs, most)
                self.assertIn(layout.machine, [machine.id for machine in MACHINE_BLOCKS])

    def test_inscriber_page_stacks_inputs_like_the_machine(self):
        """压印机配方行照机器界面：主料（输入 0）在中间、与进度箭头和产物同一行，副料 1 / 2 在上 / 下。"""
        documents = registered_ui_documents()
        layout = mei.LAYOUT_OF['endernet:resonance_inscriber']
        self.assertTrue(layout.stacked)
        reference = layout.namespace + '.content_panel'
        main = local_ui_path(documents, reference, 'body/input0')['offset']
        top = local_ui_path(documents, reference, 'body/input1')['offset']
        bottom = local_ui_path(documents, reference, 'body/input2')['offset']
        self.assertEqual({main[0], top[0], bottom[0]}, {main[0]})
        self.assertEqual((top[1] + 20, bottom[1] - 20), (main[1], main[1]))
        self.assertEqual(local_ui_path(documents, reference, 'body/output')['offset'][1], main[1])


class MeiRecipesTests(unittest.TestCase):
    def test_optional_slots_hide_parent_outside_mei_visibility_binding(self):
        path = os.path.join(testsupport.REPO_ROOT, 'endernet_rp', 'ui', 'endernet',
                            'mei_recipes', 'resonance_inscriber_recipes.json')
        with open(path, encoding='utf-8') as handle:
            page = json.load(handle)
        content = dict(next(iter(control.items())) for control in page['content_panel']['controls'])
        controls = dict(next(iter(control.items())) for control in content['body']['controls'])
        for name in ('input0', 'input1', 'input2', 'output'):
            holder = controls[name]
            self.assertEqual(holder['type'], 'panel')
            self.assertNotIn('bindings', holder)
            self.assertIn('0@mei_common.item_panel', holder['controls'][0])

    def test_all_machine_recipes_keep_identity_counts_and_modes(self):
        ctx = context()
        # 1.20+/3.10 引擎里爆裂紫颂果的运行时 ID 是 minecraft:popped_chorus_fruit，不是旧别名 chorus_fruit_popped
        ctx.Registry.ItemFactory.missing.add(('minecraft:chorus_fruit_popped', 0))
        actual = {}
        for machine in MACHINE_BLOCKS:
            actual.update((r.Id, r) for r in mei.build_recipes(ctx, machine.id))
        self.assertEqual(len(actual), len(MACHINE_RECIPES) + 1)
        self.assertEqual(ctx.Log.warn.call_count, 0)
        for spec in MACHINE_RECIPES:
            recipe = actual[spec.id]
            self.assertEqual(recipe.Type, spec.machine)
            self.assertEqual([(v.stacks[0][0], v.amount) for v in recipe.Inputs], list(spec.inputs))
            self.assertEqual(recipe.Outputs[0].stacks, [(spec.output, 0, spec.count)])
            self.assertEqual(recipe.Outputs[0].amount, spec.count)
            self.assertEqual(recipe.Data, dict(mode=spec.mode, ticks=spec.duration_ticks, power=spec.power_en))

    def test_fuel_is_queryable_with_exact_aux_and_no_fake_output(self):
        recipe = mei.build_recipes(context(), mei.GENERATOR)[0]
        self.assertEqual(recipe.Outputs, [])
        self.assertEqual(recipe.Data['ticks'] * recipe.Data['power'], FUEL_TICKS * GENERATOR_RATE)
        self.assertEqual(recipe.Inputs[0].amount, 1)
        self.assertEqual(recipe.Inputs[0].stacks,
                         [('minecraft:coal', 0, 1), ('minecraft:coal', 1, 1), ('minecraft:charcoal', 0, 1)])
        for name, aux, count in recipe.Inputs[0].stacks:
            self.assertTrue(fuel_item(dict(newItemName=name, newAuxValue=aux, count=count)))
        self.assertFalse(fuel_item(dict(newItemName='minecraft:coal', newAuxValue=2, count=1)))

    def test_missing_input_skips_whole_recipe_not_a_free_recipe(self):
        ctx = context()
        ctx.Registry.ItemFactory.missing.add(('endernet:silicon_plate', 0))
        recipes = mei.build_recipes(ctx, 'endernet:resonance_inscriber')
        # 封装三条芯片 + 谐振闪存阵要硅板；压印硅板那条的产物也是它，共跳过 5 条（13 - 5 = 8）
        self.assertEqual(len(recipes), 8)
        self.assertEqual([r.Data['mode'] for r in recipes].count('assemble'), 1)
        self.assertEqual(ctx.Log.warn.call_count, 5)

    def test_unavailable_charcoal_alias_preserves_coal_aux_one(self):
        ctx = context()
        ctx.Registry.ItemFactory.missing.add(('minecraft:charcoal', 0))
        recipe = mei.build_recipes(ctx, mei.GENERATOR)[0]
        self.assertEqual(recipe.Inputs[0].stacks, [('minecraft:coal', 0, 1), ('minecraft:coal', 1, 1)])

    def test_registration_unload_and_world_reentry(self):
        ctx = context()
        cls = mei.build_extension(object)
        self.assertIs(cls, mei.build_extension(object))
        registry = ctx.Registry.SourceRegistry
        for _ in range(2):
            extension = cls()
            extension.OnRegister(ctx)
            self.assertEqual(len(registry.categories), 6)
            self.assertEqual(sorted(len(s.recipes) for s in registry.sources.values()), [1, 1, 5, 8, 9, 13])
            for name, category in registry.categories.items():
                self.assertEqual(category.stations, [(name, 0, 1)])
                self.assertIn(name, registry.scripts)
            extension.OnUnload(ctx)
            extension.OnUnload(ctx)
            self.assertEqual((registry.categories, registry.sources, registry.scripts), ({}, {}, {}))

    def test_assembly_recipes_use_the_crafting_grid_page(self):
        """装配仓专用配方借 MEI 工作台的九宫格页：有序配方、空位是空原料，工作台台面是装配仓。"""
        ctx = context()
        ctx.Registry.ItemFactory.missing.add(('minecraft:chorus_fruit_popped', 0))

        class ShapedRecipe(Recipe):
            def __init__(self, recipe_type, inputs, outputs, width, height, pattern, catalysts=None,
                         data=None, recipe_id=None):
                Recipe.__init__(self, recipe_type, inputs, outputs, recipe_id, data)
                self.Width, self.Height, self.Pattern = width, height, pattern

        ctx.Types.get_recipe_class = {'ShapedRecipe': ShapedRecipe}.get
        extension = mei.build_extension(object)()
        extension.OnRegister(ctx)
        registry = ctx.Registry.SourceRegistry
        category = registry.categories[mei.ASSEMBLY_CATEGORY]
        self.assertEqual(category.control_def, mei.CRAFTING_GRID_DEF)
        self.assertEqual(category.stations, [(mei.ASSEMBLY_STATION, 0, 1)])
        recipe = registry.sources[mei.ASSEMBLY_CATEGORY].recipes[0]
        self.assertEqual((recipe.Type, recipe.Width, recipe.Height), (mei.ASSEMBLY_CATEGORY, 3, 3))
        self.assertEqual(len(recipe.Inputs), 9)
        self.assertEqual(recipe.GetPrimaryOutput().stacks, [('endernet:ender_wave_emitter', 0, 1)])
        self.assertIn(mei.ASSEMBLY_CATEGORY, registry.scripts)
        extension.OnUnload(ctx)
        self.assertNotIn(mei.ASSEMBLY_CATEGORY, registry.categories)

    def test_category_conflict_does_not_remove_foreign_registration(self):
        ctx = context()
        registry = ctx.Registry.SourceRegistry
        foreign = NS(category_id=MACHINE_BLOCKS[0].id)
        registry.RegisterCategory(foreign)
        extension = mei.build_extension(object)()
        extension.OnRegister(ctx)
        extension.OnUnload(ctx)
        self.assertEqual(registry.categories, {foreign.category_id: foreign})

    def test_no_mei_no_player_old_api_and_component_exception(self):
        api = Mock()
        api.GetLocalPlayerId.return_value = None
        self.assertFalse(mei.setup(api))
        api.CreateComponent.assert_not_called()
        api.GetLocalPlayerId.return_value = 'player'
        api.CreateComponent.return_value = None
        self.assertFalse(mei.setup(api))
        api.CreateComponent.return_value = NS(GetApiVersion=lambda: 1)
        self.assertFalse(mei.setup(api))
        api.CreateComponent.side_effect = RuntimeError('MEI absent')
        self.assertFalse(mei.setup(api))

    def test_setup_passes_same_class_and_waits_for_ui_ready(self):
        component = NS(GetApiVersion=lambda: 2, GetExtensionCls=lambda: object, RegisterExtension=Mock(return_value=True))
        api = Mock()
        api.GetLocalPlayerId.return_value = 'player'
        api.CreateComponent.return_value = component
        bus = Mock()
        ready = object()
        service = mei.MeiClient(bus, ready, api)
        service.start()
        api.CreateComponent.assert_not_called()
        self.assertTrue(service.on_ready(None))
        self.assertTrue(service.on_ready(None))
        self.assertIs(component.RegisterExtension.call_args_list[0].args[0],
                      component.RegisterExtension.call_args_list[1].args[0])
        service.stop()
        bus.RemoveEventListener.assert_called_once_with(ready, service.on_ready, 0)

    def test_ui_slots_energy_tooltips_and_animation(self):
        ctx = context()
        for machine in MACHINE_BLOCKS:
            layout = mei.LAYOUT_OF[machine.id]
            generating = layout.generating
            script_cls = mei.build_ui_script(ctx, layout)
            for recipe in mei.build_recipes(ctx, machine.id):
                controls = {}
                def get_control(path):
                    return controls.setdefault(path.replace('/wrapper/content/', ''), Mock())
                script = script_cls()
                script.Recipe = recipe
                script.RecipeControl = NS(GetChildByPath=get_control)
                script.OnCreate()
                for i in range(layout.inputs):
                    controls['body/input%d' % i].SetVisible.assert_called_with(i < len(recipe.Inputs))
                    self.assertIs(script.InputPanel(i)[1], recipe.Inputs[i] if i < len(recipe.Inputs) else None)
                text = controls['body/mode'].asLabel().SetText.call_args.args[0].decode('utf-8')
                unit = 'EN'
                self.assertTrue(text.startswith(mei.MODE_LABELS[recipe.Data['mode']] + u'\u00a78'), text)
                self.assertIn(u'%g 秒' % (recipe.Data['ticks'] / 20.0), text)
                controls['body/progress/mask'].asImage().SetClipDirection.assert_called_with(layout.clip)
                if not generating:
                    self.assertIs(script.OutputPanel(0)[1], recipe.GetPrimaryOutput())
                else:
                    self.assertFalse(hasattr(script, 'OutputPanel'))
                self.assertEqual(script.period, min(100, recipe.Data['ticks'] // 4))
                if not layout.powered:
                    # 灌注器烧末影粉：文字不写功率，没有能量条与耗能悬停
                    self.assertNotIn(u'/t', text)
                    self.assertFalse(hasattr(script, 'PowerPanel'))
                    self.assertNotIn('power/bar/mask', controls)
                    script.OnAnimTick(script.period)
                    continue
                self.assertIn(u'%d %s/t' % (recipe.Data['power'], unit), text)
                power = script.PowerPanel(0)
                self.assertTrue(power.OverlayControlVisible)
                self.assertIn(('%d %s/t' % (recipe.Data['power'], unit)).encode('utf-8'), power.HoverText)
                self.assertIn(('%d %s' % (recipe.Data['power'] * recipe.Data['ticks'], unit)).encode('utf-8'), power.HoverText)
                self.assertIn(mei.MODE_LABELS[recipe.Data['mode']].encode('utf-8'), script.ProgressPanel(0).HoverText)
                mask = controls['power/bar/mask']
                axis, pos_data = mask.SetFullSize.call_args.args
                self.assertEqual(axis, 'y')
                self.assertEqual(pos_data['followType'], 'parent')
                self.assertEqual(pos_data['absoluteValue'], 0.0)
                initial = pos_data['relativeValue']
                # 满格是整格 × 3 像素：刻度区高 34 是 33 / 34，高 58 是 57 / 58
                inner = layout.energy_bar[3] - 2
                full = float(inner - 1) / inner
                self.assertAlmostEqual(initial, 0 if generating else full)
                script.OnAnimTick(script.period)
                axis, pos_data = mask.SetFullSize.call_args.args
                self.assertEqual(axis, 'y')
                self.assertEqual(pos_data['followType'], 'parent')
                self.assertEqual(pos_data['absoluteValue'], 0.0)
                final = pos_data['relativeValue']
                self.assertAlmostEqual(final, full if generating else 0)
                progress = controls['body/progress/mask'].asImage()
                progress.SetSpriteClipRatio.assert_called_with(1 if generating else 0)
                script.OnAnimTick(script.period + 1)
                self.assertEqual(
                    mask.SetFullSize.call_args.args[1],
                    {'followType': 'parent', 'relativeValue': initial, 'absoluteValue': 0.0},
                )
                power.Destroy()


def stack(name='minecraft:stone', aux=0, kind='item', **item_fields):
    item = NS(ItemId=name, AuxValue=aux, **item_fields)
    return NS(Item=item, KIND=kind, Count=1, is_empty=lambda: False)


def fluid_stack(name='skybluetech:lubricant', aux=0, **item_fields):
    return stack(name=name, aux=aux, kind='fluid', **item_fields)


def transfer_request(category='crafting_table', counts=(1,), indices=None, outputs=None, inputs=None):
    if inputs is None:
        inputs = [Ingredient([stack('minecraft:stone', i)], count) for i, count in enumerate(counts)]
    recipe = Recipe(category, inputs, outputs if outputs is not None else [Ingredient([stack()], 4)])
    cells = [NS(Index=i if indices is None else indices[i], Ingredient=value,
                Need=value.amount, Have=0, Stack=value.stacks[0])
             for i, value in enumerate(inputs) if value.stacks]
    return NS(Recipe=recipe, CategoryId=category, Slots=cells, Catalysts=[], Fits=True,
              Max=True, MaxTimes=Mock(return_value=99))


class MeiTemplateTransferTests(unittest.TestCase):
    def setUp(self):
        self.view = NS(mei_import_error=Mock(return_value=None), on_mei_import=Mock(return_value='request-1'))
        mei.set_template_view(self.view)

    def tearDown(self):
        mei.clear_template_view(self.view)

    def test_crafting_preserves_grid_holes_aux_and_output_amount_without_items(self):
        request = transfer_request(counts=(1, 1, 1, 1), indices=(0, 1, 3, 4))
        handler = mei.TemplateTransferHandler(True)
        self.assertIsNone(handler.Check(request))
        self.assertTrue(handler.Transfer(request))
        config = self.view.on_mei_import.call_args.args[0]
        self.assertEqual(config['mode'], 'crafting')
        self.assertEqual([i for i, value in enumerate(config['inputs']) if value], [0, 1, 3, 4])
        self.assertEqual(config['inputs'][4]['key']['aux'], 3)
        self.assertEqual(config['outputs'][0]['count'], 4)
        self.assertEqual(len(config['inputs']), 9)
        request.MaxTimes.assert_not_called()

    def test_factory_keeps_large_quantities_in_one_slot_and_all_outputs(self):
        outputs = [Ingredient([stack('minecraft:iron_ingot')], 8),
                   Ingredient([stack('minecraft:gold_ingot')], 2)]
        request = transfer_request('furnace', counts=(64, 2), outputs=outputs)
        handler = mei.TemplateTransferHandler(False)
        self.assertIsNone(handler.GRID)
        self.assertTrue(handler.Transfer(request))
        config = self.view.on_mei_import.call_args.args[0]
        self.assertEqual(config['mode'], 'factory')
        self.assertEqual([v['count'] for v in config['inputs'] if v], [64, 2])
        self.assertEqual([v['count'] for v in config['outputs']], [8, 2])
        self.assertEqual(outputs[0].stacks[0].Count, 1)

    def test_factory_imports_mixed_fluid_and_item_inputs_and_fluid_outputs(self):
        metal_press = transfer_request(
            'skybluetech:metal_press',
            inputs=[
                Ingredient([fluid_stack('skybluetech:lubricant')], 10),
                Ingredient([stack('minecraft:iron_ingot')], 1),
                Ingredient([stack('skybluetech:inscriber_press_stick')], 1),
            ],
            outputs=[Ingredient([stack('skybluetech:iron_stick')], 2)],
        )
        handler = mei.TemplateTransferHandler(False)
        self.assertIsNone(handler.Check(metal_press))
        self.assertTrue(handler.Transfer(metal_press))
        config = self.view.on_mei_import.call_args.args[0]
        self.assertEqual(config['mode'], 'factory')
        self.assertEqual(
            [(v['key']['kind'], v['key']['name'], v['key']['aux'], v['count']) for v in config['inputs'] if v],
            [
                ('fluid', 'skybluetech:lubricant', 0, 10),
                ('item', 'minecraft:iron_ingot', 0, 1),
                ('item', 'skybluetech:inscriber_press_stick', 0, 1),
            ],
        )
        self.assertEqual(
            [(v['key']['kind'], v['key']['name'], v['count']) for v in config['outputs']],
            [('item', 'skybluetech:iron_stick', 2)],
        )

        electrolyzer = transfer_request(
            'skybluetech:electrolyzer',
            inputs=[Ingredient([], 1), Ingredient([fluid_stack('minecraft:water')], 1000)],
            outputs=[
                Ingredient([fluid_stack('skybluetech:hydrogen')], 1000),
                Ingredient([fluid_stack('skybluetech:oxygen')], 500),
            ],
        )
        self.assertIsNone(handler.Check(electrolyzer))
        self.assertTrue(handler.Transfer(electrolyzer))
        config = self.view.on_mei_import.call_args.args[0]
        self.assertEqual(config['inputs'][0]['key']['kind'], 'fluid')
        self.assertEqual(config['inputs'][0]['key']['name'], 'minecraft:water')
        self.assertEqual(config['inputs'][0]['count'], 1000)
        self.assertIsNone(config['inputs'][1])
        self.assertEqual(
            [(v['key']['kind'], v['key']['name'], v['count']) for v in config['outputs']],
            [('fluid', 'skybluetech:hydrogen', 1000), ('fluid', 'skybluetech:oxygen', 500)],
        )

    def test_crafting_still_rejects_fluid_inputs_and_outputs(self):
        fluid_in = transfer_request(
            'crafting_table',
            inputs=[Ingredient([fluid_stack('minecraft:water')], 1)],
            outputs=[Ingredient([stack('minecraft:clay')], 1)],
        )
        fluid_out = transfer_request(
            'crafting_table',
            inputs=[Ingredient([stack('minecraft:ice')], 1)],
            outputs=[Ingredient([fluid_stack('minecraft:water')], 1000)],
        )
        handler = mei.TemplateTransferHandler(True)
        for request in (fluid_in, fluid_out):
            self.assertIsInstance(handler.Check(request), str)
            self.assertIsInstance(handler.Transfer(request), str)
        self.view.on_mei_import.assert_not_called()

    def test_factory_accepts_up_to_18_inputs(self):
        request = transfer_request('machine', counts=tuple(range(1, 19)))
        handler = mei.TemplateTransferHandler(False)
        self.assertIsNone(handler.Check(request))
        self.assertTrue(handler.Transfer(request))
        config = self.view.on_mei_import.call_args.args[0]
        self.assertEqual(config['mode'], 'factory')
        self.assertEqual(len(config['inputs']), 18)
        self.assertEqual([v['count'] for v in config['inputs']], list(range(1, 19)))

    def test_factory_ignores_non_consumed_catalysts_while_crafting_still_rejects_them(self):
        # 机件加工台等机器把不消耗的工具/模版放进 MEI Catalysts，工厂样板仅导入消耗原料与产物
        workstation = transfer_request('skybluetech:machinery_workstation', counts=(1, 1, 1))
        workstation.Catalysts = [NS(Stack=stack('skybluetech:wrench_iron')), NS(Stack=stack('skybluetech:pincer_iron'))]
        workstation.Recipe.GetCatalysts = lambda: [
            Ingredient([stack('skybluetech:wrench_iron')], 1),
            Ingredient([stack('skybluetech:pincer_iron')], 1),
        ]
        factory_handler = mei.TemplateTransferHandler(False)
        self.assertIsNone(factory_handler.Check(workstation))
        self.assertTrue(factory_handler.Transfer(workstation))
        config = self.view.on_mei_import.call_args.args[0]
        self.assertEqual(config['mode'], 'factory')
        self.assertEqual([v['count'] for v in config['inputs'] if v], [1, 1, 1])

        crafting = transfer_request('crafting_table', counts=(1,))
        crafting.Catalysts = [NS(Stack=stack('skybluetech:wrench_iron'))]
        crafting_handler = mei.TemplateTransferHandler(True)
        self.assertIsInstance(crafting_handler.Check(crafting), str)
        self.assertIsInstance(crafting_handler.Transfer(crafting), str)

    def test_invalid_recipes_never_submit_a_partial_import(self):
        cases = []
        oversized = transfer_request('machine', counts=(1,) * 19)
        cases.append(oversized)
        cases.append(transfer_request('machine', outputs=[Ingredient([stack()])] * 4))
        cases.append(transfer_request('machine', outputs=[]))
        cases.append(transfer_request('machine', counts=()))
        for field in ('UserData', 'EnchantData', 'ModEnchantData', 'CustomTips', 'ExtraId', 'Durability'):
            attr = NS(**{field: {'x': 1} if field == 'UserData' else 1})
            cases.append(transfer_request('machine', outputs=[Ingredient([stack(Attr=attr)])]))
            cases.append(transfer_request('machine', outputs=[Ingredient([fluid_stack(Attr=attr)])]))
        cases.append(transfer_request('machine', outputs=[Ingredient([stack(ExtraData={'x': 1})])]))
        cases.append(transfer_request('machine', outputs=[Ingredient([fluid_stack(aux=1)])]))
        cases.append(transfer_request('machine', outputs=[Ingredient([fluid_stack('minecraft:air')])]))
        cases.append(transfer_request('machine', outputs=[Ingredient([stack('minecraft:air')])]))
        omitted_fluid = transfer_request('machine')
        omitted_fluid.Recipe.Inputs.append(Ingredient([fluid_stack('minecraft:water')], 1000))
        cases.append(omitted_fluid)  # omitted by MEI's item matcher, still rejected
        unknown_kind = transfer_request('machine')
        unknown_kind.Recipe.Inputs.append(Ingredient([NS(KIND='energy', is_empty=lambda: False)], 100))
        cases.append(unknown_kind)
        itemless_fluid = transfer_request('machine')
        itemless_fluid.Recipe.Inputs.append(Ingredient([NS(KIND='fluid', Item=None, is_empty=lambda: False)], 100))
        cases.append(itemless_fluid)
        probability = Ingredient([stack()])
        probability.get_chance = lambda: 0.5
        cases.append(transfer_request('machine', outputs=[probability]))
        cases.append(transfer_request('machine', outputs=[Ingredient([stack(), stack('minecraft:dirt')])]))
        cases.append(transfer_request('machine', counts=(0,)))
        self.view.limits = {'max_count': 65535}
        cases.append(transfer_request(
            'machine',
            inputs=[Ingredient([fluid_stack('minecraft:water')], 65536)],
            outputs=[Ingredient([stack()], 1)],
        ))
        for request in cases:
            with self.subTest(request=request):
                handler = mei.TemplateTransferHandler(False)
                self.assertIsInstance(handler.Check(request), str)
                self.assertIsInstance(handler.Transfer(request), str)
        self.view.on_mei_import.assert_not_called()

    def test_stale_check_closed_editor_and_failed_submission_do_not_report_success(self):
        handler = mei.TemplateTransferHandler(True)
        request = transfer_request()
        self.assertIsNone(handler.Check(request))
        self.view.mei_import_error.return_value = '等待配置更新'
        self.assertEqual(handler.Transfer(request), '等待配置更新')
        self.view.on_mei_import.assert_not_called()
        self.view.mei_import_error.return_value = None
        self.view.on_mei_import.return_value = None
        self.assertFalse(handler.Transfer(request))
        mei.clear_template_view(self.view)
        self.assertEqual(handler.Transfer(request), '请先打开样板终端')

    def test_old_screen_destroy_does_not_unbind_the_new_editor(self):
        old = NS()
        mei.clear_template_view(old)
        self.assertTrue(mei.TemplateTransferHandler(True).Transfer(transfer_request()))

    def test_pending_edit_does_not_cache_a_disabled_button_but_blocks_transfer(self):
        self.view.mei_import_error.side_effect = lambda include_pending=True: (
            '等待配置更新' if include_pending else None)
        handler = mei.TemplateTransferHandler(True)
        request = transfer_request()
        self.assertIsNone(handler.Check(request))
        self.assertEqual(handler.Transfer(request), '等待配置更新')
        self.view.on_mei_import.assert_not_called()

    def test_worktable_rejects_oversized_shapes_and_stack_per_cell(self):
        request = transfer_request()
        request.Fits = False
        self.assertIsInstance(mei.TemplateTransferHandler(True).Check(request), str)
        request = transfer_request(counts=(2,))
        self.assertIsInstance(mei.TemplateTransferHandler(True).Check(request), str)
        self.view.on_mei_import.assert_not_called()

    def test_registration_uses_public_facades_two_layouts_and_owned_cleanup(self):
        ctx = context()
        screens = NS(IsRegistered=Mock(return_value=False), Register=Mock(return_value=True), Unregister=Mock())
        transfers = NS(Register=Mock(side_effect=['factory', 'crafting']), Unregister=Mock())
        drops = NS(Register=Mock(side_effect=['drop-source', 'drop-outputs']), Unregister=Mock())
        ctx.UI.Screens, ctx.UI.Transfers, ctx.UI.Drops = screens, transfers, drops
        extension = mei.build_extension(object)()
        extension.OnRegister(ctx)
        screens.Register.assert_called_once_with(mei.TEMPLATE_SCREEN, {'ContentPaths': ['/window']})
        factory, crafting = transfers.Register.call_args_list
        self.assertEqual(factory.args[0], mei.TEMPLATE_SCREEN)
        self.assertIsNone(factory.args[1].GRID)
        self.assertFalse(factory.args[1].CONSUMES)
        self.assertFalse(factory.kwargs['accepts'](Recipe('crafting_table', [], [])))
        self.assertTrue(factory.kwargs['accepts'](Recipe('furnace', [], [])))
        self.assertEqual(crafting.args[1].GRID, (3, 3))
        self.assertEqual(crafting.kwargs['categories'], ['crafting_table', mei.ASSEMBLY_CATEGORY])
        self.assertFalse(factory.kwargs['accepts'](Recipe(mei.ASSEMBLY_CATEGORY, [], [])),
                         '装配仓专用配方按合成样板导入')
        source_drop, outputs_drop = drops.Register.call_args_list
        self.assertEqual(
            source_drop.args,
            (mei.TEMPLATE_SCREEN, mei.template_drop_path('source'), mei.on_template_drop),
        )
        self.assertEqual(source_drop.kwargs, {'alias': 'source', 'point': True})
        self.assertEqual(
            outputs_drop.args,
            (mei.TEMPLATE_SCREEN, mei.template_drop_path('outputs'), mei.on_template_drop),
        )
        self.assertEqual(outputs_drop.kwargs, {'alias': 'outputs', 'point': True})
        extension.OnUnload(ctx)
        extension.OnUnload(ctx)
        self.assertEqual([c.args[0] for c in drops.Unregister.call_args_list], ['drop-source', 'drop-outputs'])
        self.assertEqual([c.args[0] for c in transfers.Unregister.call_args_list], ['factory', 'crafting'])
        screens.Unregister.assert_called_once_with(mei.TEMPLATE_SCREEN)

    def test_existing_screen_proxy_is_not_removed_and_missing_facades_are_optional(self):
        ctx = context()
        screens = NS(IsRegistered=Mock(return_value=True), Register=Mock(), Unregister=Mock())
        ctx.UI.Screens, ctx.UI.Transfers = screens, NS(Register=Mock(return_value='token'), Unregister=Mock())
        extension = mei.build_extension(object)()
        extension.OnRegister(ctx)
        self.assertEqual(extension.drop_tokens, [])
        extension.OnUnload(ctx)
        screens.Register.assert_not_called()
        screens.Unregister.assert_not_called()
        ctx = context()
        screens = NS(IsRegistered=Mock(return_value=False), Register=Mock(return_value=True), Unregister=Mock())
        drops = NS(Register=Mock(side_effect=['d1', 'd2']), Unregister=Mock())
        ctx.UI.Screens, ctx.UI.Drops = screens, drops
        extension = mei.build_extension(object)()
        extension.OnRegister(ctx)
        self.assertEqual(extension.transfer_tokens, [])
        self.assertEqual(extension.drop_tokens, ['d1', 'd2'])
        extension.OnUnload(ctx)
        self.assertEqual([c.args[0] for c in drops.Unregister.call_args_list], ['d1', 'd2'])
        screens.Unregister.assert_called_once_with(mei.TEMPLATE_SCREEN)
        ctx = context()
        extension = mei.build_extension(object)()
        extension.OnRegister(ctx)
        self.assertEqual(extension.transfer_tokens, [])
        self.assertEqual(extension.drop_tokens, [])
        extension.OnUnload(ctx)

    def test_tool_mode_drop_validates_item_and_routes_to_hit_cell(self):
        self.view.mode = 'crafting'
        self.view.cell_at = Mock(return_value=4)
        self.view.on_mei_drop = Mock(return_value=True)
        self.assertTrue(mei.on_template_drop('source', stack('minecraft:planks', 2), (50.0, 90.0)))
        self.view.cell_at.assert_called_once_with('source', (50.0, 90.0))
        surface, index, key = self.view.on_mei_drop.call_args.args
        self.assertEqual((surface, index, key.name, key.aux, key.kind), ('source', 4, 'minecraft:planks', 2, 'item'))

    def test_tool_mode_drop_ignores_misses_and_rejects_invalid_items_or_closed_view(self):
        self.view.mode = 'crafting'
        self.view.cell_at = Mock(return_value=None)
        self.view.on_mei_drop = Mock(return_value=True)
        self.assertIs(mei.on_template_drop('source', stack('minecraft:air'), (1.0, 2.0)), False)
        self.view.on_mei_drop.assert_not_called()

        self.view.cell_at.return_value = 0
        for bad in (
            stack('minecraft:air'),
            stack(Attr=NS(EnchantData=[1])),
            stack(ExtraData={'tag': 1}),
            fluid_stack('minecraft:water'),
            NS(KIND='energy', Item=None),
        ):
            result = mei.on_template_drop('source', bad, (50.0, 90.0))
            self.assertIsInstance(result, str)
            self.assertTrue(result)
        self.view.on_mei_drop.assert_not_called()

        self.view.mode = 'factory'
        self.assertTrue(mei.on_template_drop('source', fluid_stack('minecraft:water'), (50.0, 90.0)))
        _, _, key = self.view.on_mei_drop.call_args.args
        self.assertEqual((key.kind, key.name, key.aux), ('fluid', 'minecraft:water', 0))

        mei.clear_template_view(self.view)
        self.assertEqual(mei.on_template_drop('source', stack('minecraft:stone'), (50.0, 90.0)), '请先打开样板终端')

    def test_machine_pages_enable_import_but_fuel_without_output_stays_disabled(self):
        for name, ignored in [('resonance_inscriber_recipes', False), ('resonance_charger_recipes', False),
                              ('resonance_generator_recipes', True)]:
            path = os.path.join(testsupport.REPO_ROOT, 'endernet_rp', 'ui', 'endernet',
                                'mei_recipes', name + '.json')
            with open(path, encoding='utf-8') as handle:
                page = json.load(handle)
            wrapper = page['recipe@mei_recipe_common.recipe_panel']['controls'][0]['wrapper']
            buttons = next(value for entry in wrapper['controls'] for key, value in entry.items()
                           if key.startswith('buttons@'))
            self.assertEqual(buttons['$plus_button_ignored'], ignored)


if __name__ == '__main__':
    unittest.main()
