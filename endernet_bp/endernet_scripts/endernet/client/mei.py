# coding=utf-8
"""Optional MEI v2 integration, accessed only through its public component."""

from ..common.materials import (
    ASSEMBLY_RECIPES, MACHINE_BLOCKS, MACHINE_RECIPES, GENERATOR_FUELS, GENERATOR_RATE, FUEL_TICKS, MODE_LABELS,
)
from ..common.resources import ResourceKey
from .ui.shared import slot_layout
from .ui.shared.production_gauges import ENERGY_UNIT, energy_display

_BUILT = {}
_SERVICE = None
_TEMPLATE_VIEW = None
TEMPLATE_SCREEN = "endernet_template_terminal_panel.main"
#: 工具模式可放置物品的样板虚格区（原料九宫格、工厂产物三格）。
TEMPLATE_DROP_SURFACES = ("source", "outputs")
CRAFTING_CATEGORY = "crafting_table"
#: 装配仓专用配方（`ASSEMBLY_RECIPES`）：借 MEI 工作台的九宫格页显示，导入样板时与工作台配方同走合成模式
ASSEMBLY_CATEGORY = "endernet:assembly"
CRAFTING_CATEGORIES = (CRAFTING_CATEGORY, ASSEMBLY_CATEGORY)
ASSEMBLY_STATION = "endernet:assembly_chamber"
#: MEI 工作台页的界面（MoreEnoughItems `ui/mei/recipes/crafting_table.json`）
CRAFTING_GRID_DEF = "MeiCraftingTable.RECIPES_GRID"
GENERATOR = "endernet:resonance_generator"

# -- 配方行的版式 ------------------------------------------------------------
#
# `scripts/gen_mei_recipes.py` 按这里出界面 JSON（`ui/endernet/mei_recipes/`），`build_ui_script`
# 按同样的控件名找控件，两边只认这一份。部件与机器界面同一套：能量条、进度箭头 / 闪电 / 火焰取
# `endernet_production_common`，物品格用 MEI 的 20 × 20（`mei_common.item_panel`），悬停说明走 MEI 的
# 格子悬停。两种版式：
#
# 横排矮行（灌注器、充能器、介质封装机、发电机）：内容高 44，不足 56 放不下 4 个竖排按钮，
# 照 SkyBlueTech MetalHammer / MEI 切石机页把按钮横排在内容下方（上留 2、按钮条 18，总高 64，
# 内容宽 164 居中在 188 宽行内，左右各留 12，干净落在 MEI 对话框 [6, 182] 内框里）：
#
#     ┌────────────────────────────────────┐
#     │█  充能 · 4 秒 · 32 EN/t            │   文字行：模式、耗时、功率
#     │█  [  ] ⚡ [  ]                     │   格子行：原料、进度、产物
#     └────────────────────────────────────┘
#                               [按钮][按钮]…
#
# 竖排高行（压印机、热压机，原料三格竖排、主料在中间正对箭头）：内容高 68，足够放下 4 个竖排按钮，
# 照 SkyBlueTech Compressor 把按钮竖排在右边（内容宽 148 + 右侧 3 像素间隔 + 13 像素按钮 = 164，
# wrapper 左移 8 像素使整组水平居中在 188 宽行内，左右同样各留 12，上下共留 4，整行 188 × 72）：
#
#     ┌────────────────────────────────────┐ [树]
#     │█ [副料1]  封装 · 4 秒 · 32 EN/t    │ [顶]
#     │█ [主料 ]  ━━▶  [  ]                │ [★]
#     │█ [副料2]                           │ [+]
#     └────────────────────────────────────┘
#
# 不耗 EN 的机器（灌注器）没有能量条，内容从左留白 PAD 起排，不空出能量条宽度。
# 能量条：耗电机器随加工动画往下掉，发电机往上涨。

PAD = 4
ENERGY_WIDTH = 12
#: 耗电机器：文字行与格子从能量条右边隔 6 起排，进度部件与两边格子各隔 6
BODY_X = PAD + ENERGY_WIDTH + 6
#: MEI 配方详情窗标准宽 188；`dialog_background_opaque` 左右边框各占 4、顶栏 `top` 各留 6，内框范围 [6, 182]
PANEL_WIDTH = 188
DIALOG_MARGIN = 6
#: 竖排按钮条相对 wrapper 右侧的占位宽（`mei_recipe_common.buttons_panel_vertical`：隔 3 + 按钮宽 13 = 16）
BUTTON_COL_GAP = 3
BUTTON_COL_SIZE = 13
BUTTON_COL_WIDTH = BUTTON_COL_GAP + BUTTON_COL_SIZE
#: 内容区默认宽：横排 164、竖排 148（竖排加右侧 16 像素按钮栏同为 164，左右均距行边 12）
CONTENT_W_HORIZONTAL = 164
CONTENT_W_STACKED = 148
TEXT_Y = 5
SLOT_SIZE = 20
GAP = 6
#: 横排：格子行的 y
SLOT_Y = 20


class RowLayout(object):
    """一台机器的配方行：界面文件名（命名空间 = `endernet_` + 它）、原料格数、进度部件、进度
    裁切方向（与机器界面 `ProductionPanel.PROGRESS_DIRECTION` 相同）、有没有产物格、原料是否竖排、
    有没有能量条、内容区宽度。"""

    __slots__ = ("machine", "page", "inputs", "progress", "clip", "output", "stacked", "powered", "content_w")

    def __init__(self, machine, page, inputs, progress, clip, output=True, stacked=False, powered=True,
                 content_w=None):
        self.machine = machine
        self.page = page
        self.inputs = inputs
        self.progress = progress
        self.clip = clip
        self.output = output
        self.stacked = stacked
        self.powered = powered
        self.content_w = content_w if content_w is not None else (
            CONTENT_W_STACKED if stacked else CONTENT_W_HORIZONTAL
        )

    @property
    def namespace(self):
        return "endernet_" + self.page

    @property
    def generating(self):
        return not self.output

    @property
    def body_x(self):
        """内容主体起点 x：有能量条的在能量条右边隔 6，无能量条的直接从左留白 PAD 起排。"""
        return BODY_X if self.powered else PAD

    @property
    def horizontal_buttons(self):
        """矮行（高 44 < 56）按钮横排在下方，高行（高 68）按钮竖排在右侧（照 SkyBlueTech）。"""
        return not self.stacked

    @property
    def size(self):
        """内容区（不含 MEI 的动作按钮）。"""
        return (self.content_w, 68 if self.stacked else 44)

    @property
    def panel_size(self):
        """整行：宽统一为 MEI 配方页标准宽 188；矮行按钮横排在下方（上留 2、按钮条 18），高行上下各留 2。"""
        _w, h = self.size
        if self.horizontal_buttons:
            return (PANEL_WIDTH, 2 + h + 18)
        return (PANEL_WIDTH, h + 4)

    @property
    def wrapper_offset(self):
        """wrapper 在 recipe_panel 内的偏移：矮行贴顶留 2 居中；高行左移半个按钮栏（-8），使内容与按钮整体居中。"""
        if self.horizontal_buttons:
            return (0, 2)
        return (-(BUTTON_COL_WIDTH // 2), 0)

    @property
    def energy_bar(self):
        """能量条 (x, y, 宽, 高)，上下各留 PAD；刻度区上下左右各让 1 像素（高 34 / 58 都是整格 3 + 1）。"""
        return (PAD, PAD, ENERGY_WIDTH, self.size[1] - 2 * PAD)

    @property
    def slot_y(self):
        """格子行（竖排时是主料那一格）的 y。"""
        return PAD + SLOT_SIZE if self.stacked else SLOT_Y


ROW_LAYOUTS = (
    RowLayout("endernet:ender_infuser", "ender_infuser_recipes", 3,
              "progress_arrow", "fromRightToLeft", stacked=False, powered=False, content_w=CONTENT_W_HORIZONTAL),
    RowLayout("endernet:resonance_charger", "resonance_charger_recipes", 1,
              "progress_icon_bolt", "fromTopToBottom", content_w=CONTENT_W_HORIZONTAL),
    RowLayout("endernet:resonance_inscriber", "resonance_inscriber_recipes", 3,
              "progress_arrow", "fromRightToLeft", stacked=True, content_w=CONTENT_W_STACKED),
    RowLayout("endernet:resonance_medium_fabricator", "resonance_medium_fabricator_recipes", 3,
              "progress_arrow", "fromRightToLeft", stacked=False, powered=True, content_w=CONTENT_W_HORIZONTAL),
    RowLayout("endernet:resonance_hot_press", "resonance_hot_press_recipes", 3,
              "progress_arrow", "fromRightToLeft", stacked=True, content_w=CONTENT_W_STACKED),
    RowLayout(GENERATOR, "resonance_generator_recipes", 1,
              "burn_flame", "fromTopToBottom", output=False, content_w=CONTENT_W_HORIZONTAL),
)
LAYOUT_OF = dict((layout.machine, layout) for layout in ROW_LAYOUTS)


def recipe_text(data):
    # type: (dict) -> unicode
    """配方行的文字：模式深色，耗时与功率浅一档（`§8`）；不耗 EN 的（灌注器）不写功率。"""
    text = u"%s§8 · %g 秒" % (MODE_LABELS[data["mode"]], data["ticks"] / 20.0)
    if data["power"]:
        text += u" · %d %s/t" % (data["power"], ENERGY_UNIT)
    return text

try:
    INTEGER_TYPES = (int, long)
    TEXT_TYPES = (str, unicode)
except NameError:
    INTEGER_TYPES = (int,)
    TEXT_TYPES = (str,)


def set_template_view(view):
    # type: (object) -> None
    """Bind the live editor; MEI's transfer request carries no screen instance."""
    global _TEMPLATE_VIEW
    _TEMPLATE_VIEW = view


def clear_template_view(view):
    # type: (object) -> None
    global _TEMPLATE_VIEW
    if _TEMPLATE_VIEW is view:
        _TEMPLATE_VIEW = None


def template_drop_path(surface):
    # type: (str) -> str
    """MEI `ctx.UI.Drops` 登记用的全路径（从 ScreenNode 根算起）。"""
    return slot_layout.full_path(slot_layout.DEVICE_GRIDS[surface][0])


def on_template_drop(surface, stack, pos):
    # type: (str, object, object) -> object
    """MEI 工具模式拖放到样板虚格：先命中可见格子，再校验物品并写入配置。"""
    view = _TEMPLATE_VIEW
    if view is None:
        return u"请先打开样板终端"
    index = view.cell_at(surface, pos)
    if index is None:
        return False
    allow_fluid = getattr(view, "mode", None) == "factory"
    try:
        key = ResourceKey.from_dict(_stack_key(stack, allow_fluid=allow_fluid))
    except (AttributeError, TypeError, ValueError) as error:
        return error.args[0] if error.args else u"不支持此物品"
    return view.on_mei_drop(surface, index, key)


def _positive_count(count, max_count=None):
    if isinstance(count, bool) or not isinstance(count, INTEGER_TYPES) or count <= 0:
        raise ValueError(u"配方数量必须是正整数")
    if max_count is not None and count > max_count:
        raise ValueError(u"配方数量超出样板上限")
    return count


def _max_config_count(view):
    limits = getattr(view, "limits", None)
    if not isinstance(limits, dict):
        return None
    limit = limits.get("max_count")
    if isinstance(limit, bool) or not isinstance(limit, INTEGER_TYPES) or limit < 1:
        return None
    return limit


def _stack_key(stack, allow_fluid=False):
    """Translate plain item or fluid stacks into EnderNet resource keys."""
    kind = getattr(stack, "KIND", None)
    item = getattr(stack, "Item", None)
    if kind == "fluid":
        if not allow_fluid:
            raise ValueError(u"合成样板不支持流体配方")
        if item is None:
            raise ValueError(u"配方流体无效")
    elif kind != "item" or item is None:
        raise ValueError(u"不支持非物品配方")
    name, aux = getattr(item, "ItemId", None), getattr(item, "AuxValue", None)
    if (not isinstance(name, TEXT_TYPES) or not name or ":" not in name
            or name == "minecraft:air"
            or isinstance(aux, bool) or not isinstance(aux, INTEGER_TYPES) or aux < 0):
        raise ValueError(u"配方流体无效" if kind == "fluid" else u"配方物品无效")
    if kind == "fluid" and aux != 0:
        raise ValueError(u"配方流体附加值无效")
    attr = getattr(item, "Attr", None)
    if getattr(item, "ExtraData", None) or any(
            getattr(attr, field, None) for field in (
                "UserData", "EnchantData", "ModEnchantData", "CustomTips", "ExtraId", "Durability")):
        raise ValueError(u"不支持含特殊属性的物品")
    if kind == "fluid":
        return ResourceKey.fluid(name).to_dict()
    return ResourceKey.item(name, aux).to_dict()


def _ingredient_stacks(ingredient, allow_fluid=False, max_count=None):
    if ingredient is None:
        return []
    if ingredient.get_chance() != 1:
        raise ValueError(u"不支持概率配方")
    stacks = [stack for stack in ingredient.get_stacks() or () if stack and not stack.is_empty()]
    for stack in stacks:
        _stack_key(stack, allow_fluid=allow_fluid)
    if stacks:
        _positive_count(ingredient.get_amount(), max_count=max_count)
    return stacks


def template_config(request, crafting, max_count=None):
    # type: (object, bool, object) -> dict
    """Translate public MEI data without mutating shared recipes or moving items."""
    recipe = request.Recipe
    allow_fluid = not crafting
    if (request.CategoryId in CRAFTING_CATEGORIES) != crafting:
        raise ValueError(u"配方类型与样板模式不匹配")
    if not getattr(request, "Fits", True):
        raise ValueError(u"配方超出九宫格")
    # MEI 的 Catalysts 表示留在机器内、单次合成不消耗的工具/催化剂/模版（如机件加工台的扳手与钳、
    # 模版成型机的刻印模版等）；工厂样板只记录每次消耗的原料与产物，不应因为催化剂阻断导入。
    if crafting and (request.Catalysts or recipe.GetCatalysts()):
        raise ValueError(u"不支持含催化剂或工具的配方")
    # MEI's transfer matcher may omit stacks without item identities. Check the
    # recipe itself too, so an unsupported or fluid entry cannot silently vanish.
    expected = 0
    for ingredient in recipe.GetInputs():
        if _ingredient_stacks(ingredient, allow_fluid=allow_fluid, max_count=max_count):
            expected += ingredient.get_amount()
    max_inputs = 9 if crafting else 18
    inputs = [None] * max_inputs
    slots = request.Slots
    if len(slots) > max_inputs:
        raise ValueError(u"输入格超过 %d 个" % max_inputs)
    actual = 0
    seen_indices = set()
    for position, slot in enumerate(slots):
        index = slot.Index
        count = _positive_count(slot.Need, max_count=max_count)
        if (isinstance(index, bool) or not isinstance(index, INTEGER_TYPES)
                or index < 0 or index in seen_indices):
            raise ValueError(u"输入槽位无效或重复")
        seen_indices.add(index)
        if crafting:
            if index >= 9 or inputs[index] is not None:
                raise ValueError(u"输入槽位无效或重复")
            if count != 1:
                raise ValueError(u"合成格每格仅限 1 个物品")
            target = index
        else:
            target = position
        inputs[target] = {"key": _stack_key(slot.Stack, allow_fluid=allow_fluid), "count": count}
        actual += count
    if not actual or actual != expected:
        raise ValueError(u"配方原料无法完整导入")
    outputs = []
    for ingredient in recipe.GetOutputs():
        stacks = _ingredient_stacks(ingredient, allow_fluid=allow_fluid, max_count=max_count)
        if not stacks:
            continue
        if len(stacks) != 1:
            raise ValueError(u"不支持多候选产物")
        outputs.append({"key": _stack_key(stacks[0], allow_fluid=allow_fluid),
                        "count": ingredient.get_amount()})
    if not outputs or len(outputs) > 3:
        raise ValueError(u"产物需为 1~3 个确定条目")
    return {"mode": "crafting" if crafting else "factory", "inputs": inputs, "outputs": outputs}


class TemplateTransferHandler(object):
    CONSUMES = False
    HINT = u"§7导入配方至样板终端"
    SCREEN_HINT = u"§7需先打开样板终端"

    def __init__(self, crafting):
        self.crafting = crafting
        # Machine quantities must stay in one slot; GRID expands shapeless
        # ingredient amounts into separate crafting cells in MEI.
        self.GRID = (3, 3) if crafting else None

    def Check(self, request):
        view = _TEMPLATE_VIEW
        if view is None:
            return u"请先打开样板终端"
        # MEI caches this decision for the open recipe page. Pending edits are
        # transient, so only Transfer may reject them at click time.
        error = view.mei_import_error(include_pending=False)
        if error:
            return error
        try:
            template_config(request, self.crafting, max_count=_max_config_count(view))
        except (AttributeError, TypeError, ValueError) as error:
            return error.args[0] if error.args else u"无法导入此配方"
        return None

    def Transfer(self, request):
        # MEI caches Check while the page is open. Recheck the live session and
        # pending edits at the moment of clicking, then submit one atomic edit.
        error = self.Check(request)
        if error:
            return error
        error = _TEMPLATE_VIEW.mei_import_error()
        if error:
            return error
        config = template_config(request, self.crafting, max_count=_max_config_count(_TEMPLATE_VIEW))
        return bool(_TEMPLATE_VIEW.on_mei_import(config))


def _factory_recipe(recipe):
    return getattr(recipe, "Type", None) not in CRAFTING_CATEGORIES


def _ingredient(ctx, candidates, count=1):
    stacks = []
    for name, aux in candidates:
        try:
            item = ctx.Registry.ItemFactory.GetItem(ItemId=name, AuxValue=aux)
        except ValueError:
            item = None
        if item is not None:
            stacks.append(item.stack(count))
    return ctx.Types.Ingredient(stacks, count) if stacks else None


def build_recipes(ctx, machine_id):
    """Keep quantities, modes and energy tied to the actual machine rules."""
    recipes = []
    for spec in MACHINE_RECIPES:
        if spec.machine != machine_id:
            continue
        inputs = [_ingredient(ctx, [(name, 0)], count) for name, count in spec.inputs]
        output = _ingredient(ctx, [(spec.output, 0)], spec.count)
        if output is None or any(value is None for value in inputs):
            ctx.Log.warn("[EnderNet/MEI] Missing item for %s" % spec.id)
            continue
        recipes.append(ctx.Types.Recipe(
            machine_id, inputs, [output], recipe_id=spec.id,
            data={"mode": spec.mode, "ticks": spec.duration_ticks, "power": spec.power_en},
        ))
    if machine_id == GENERATOR:
        fuel = _ingredient(ctx, GENERATOR_FUELS)
        if fuel is not None:
            # Energy is display metadata, never a fictitious item output.
            recipes.append(ctx.Types.Recipe(
                machine_id, [fuel], [], recipe_id="endernet:generator_fuel",
                data={"mode": "generate", "ticks": FUEL_TICKS, "power": GENERATOR_RATE},
            ))
    return recipes


def build_assembly_recipes(ctx):
    """装配仓专用配方做成 MEI 的有序配方（MEI 原版扩展登记的 `ShapedRecipe`），与工作台页同一套九宫格。"""
    lookup = getattr(ctx.Types, "get_recipe_class", None)
    shaped = lookup("ShapedRecipe") if lookup is not None else None
    if shaped is None:
        ctx.Log.warn("[EnderNet/MEI] ShapedRecipe is not registered")
        return []
    recipes = []
    for spec in ASSEMBLY_RECIPES:
        key = dict((letter, _ingredient(ctx, [(name, data or 0)])) for letter, (name, data) in spec.key.items())
        output = _ingredient(ctx, [(spec.output, 0)], spec.count)
        if output is None or any(value is None for value in key.values()):
            ctx.Log.warn("[EnderNet/MEI] Missing item for %s" % spec.id)
            continue
        width = max(len(row) for row in spec.shape)
        inputs = [key[letter] if letter != " " else ctx.Types.Ingredient([])
                  for row in spec.shape for letter in row.ljust(width)]
        recipes.append(shaped(ASSEMBLY_CATEGORY, inputs, [output], width, len(spec.shape), list(spec.shape),
                              recipe_id=spec.id))
    return recipes


def build_grid_ui_script(ctx):
    """九宫格配方页的脚本：照 MEI 工作台页（`CraftingTableUIScript`）的控件路径与绑定名。"""
    binding = ctx.UI.Binding
    slots = ctx.UI.Slots

    class GridRecipeUI(binding.RecipeUIScript):
        def OnCreate(self):
            root = self.RecipeControl
            self.inputs = [root.GetChildByPath("/wrapper/content/input/%d" % i) for i in range(9)]
            self.output = root.GetChildByPath("/wrapper/content/output/0")

        @binding.RecipeBinder.Group(["mei_ui.recipe.input%d" % i for i in range(9)])
        def InputPanel(self, index):
            return slots.render_slot(self.inputs[index], slots.resolve_input_slot(self.Recipe, index, 3))

        @binding.RecipeBinder.Group(["mei_ui.recipe.output"])
        def OutputPanel(self, index):
            return slots.render_slot(self.output, self.Recipe.GetPrimaryOutput())

        def OnDestroy(self):
            self.DestroyBindings()

    return GridRecipeUI


class RecipeInfoPanel(object):
    """MEI overlay-only panel for energy and duration, without a fake item."""
    def __init__(self, text):
        self.HoverText = text.encode("utf-8")
        self.OverlayControlVisible = True

    def Destroy(self):
        pass


def build_ui_script(ctx, layout):
    binding = ctx.UI.Binding
    render_slot = ctx.UI.Slots.render_slot
    input_count = layout.inputs
    generating = layout.generating

    class MachineRecipeUI(binding.RecipeUIScript):
        def OnCreate(self):
            root = self.RecipeControl
            base = "/wrapper/content/"
            self.inputs = [root.GetChildByPath(base + "body/input%d/0" % i)
                           for i in range(input_count)]
            # Slot bindings control their own visibility, so hide the parent.
            for i in range(input_count):
                root.GetChildByPath(base + "body/input%d" % i).SetVisible(i < len(self.Recipe.GetInputs()))
            if layout.output:
                self.output = root.GetChildByPath(base + "body/output/0")
            root.GetChildByPath(base + "body/mode").asLabel().SetText(
                recipe_text(self.Recipe.Data).encode("utf-8"))
            self.power_mask = root.GetChildByPath(base + "power/bar/mask") if layout.powered else None
            self.progress_mask = root.GetChildByPath(base + "body/progress/mask").asImage()
            self.progress_mask.SetClipDirection(layout.clip)
            # MEI ticks every 0.2 s; cap long fuel previews at the same 20 s as SkyBlueTech.
            self.period = max(1, min(100, int(self.Recipe.Data["ticks"]) // 4))
            self.energy_shown = None
            self.OnAnimTick(0)

        @binding.RecipeBinder.Group(["mei_ui.recipe.input%d" % i for i in range(input_count)])
        def InputPanel(self, index):
            inputs = self.Recipe.GetInputs()
            return render_slot(self.inputs[index], inputs[index] if index < len(inputs) else None)

        if layout.output:
            @binding.RecipeBinder.Group(["mei_ui.recipe.output0"])
            def OutputPanel(self, index):
                return render_slot(self.output, self.Recipe.GetPrimaryOutput())

        if layout.powered:
            @binding.RecipeBinder.Group(["mei_ui.recipe.power"])
            def PowerPanel(self, index):
                data = self.Recipe.Data
                label = u"产能" if generating else u"耗能"
                return RecipeInfoPanel(u"§7%s：§f%d %s/t\n§7合计：§f%d %s" % (
                    label, data["power"], ENERGY_UNIT, data["ticks"] * data["power"], ENERGY_UNIT))

        @binding.RecipeBinder.Group(["mei_ui.recipe.progress"])
        def ProgressPanel(self, index):
            data = self.Recipe.Data
            return RecipeInfoPanel(u"§7%s\n§7耗时：§f%g 秒" % (
                MODE_LABELS[data["mode"]], data["ticks"] / 20.0))

        def OnAnimTick(self, ticks):
            ratio = float(ticks % (self.period + 1)) / self.period
            self.progress_mask.SetSpriteClipRatio(ratio if generating else 1.0 - ratio)
            if self.power_mask is None:
                return
            level = ratio if generating else 1.0 - ratio
            # 与机器界面同一套刻度：整格 3 像素
            shown = energy_display(level, 1.0, layout.energy_bar[3] - 2, generating)[0]
            if shown != self.energy_shown:
                self.power_mask.SetFullSize(
                    "y", {"followType": "parent", "relativeValue": shown, "absoluteValue": 0.0}
                )
                self.energy_shown = shown

        def OnDestroy(self):
            self.DestroyBindings()

    return MachineRecipeUI


def build_extension(base):
    """Cache the class across worlds so MEI's duplicate-ID guard accepts it."""
    if base in _BUILT:
        return _BUILT[base]

    class EnderNetMachines(base):
        ID = "endernet:production"
        NAME = "endernet.mei.name"
        AUTHOR = "EnderNet"
        VERSION = "1.0.0"
        MIN_API_VERSION = 2

        def __init__(self):
            self.registered = []
            self.transfer_tokens = []
            self.drop_tokens = []
            self.registered_screen = False

        def OnRegister(self, ctx):
            screens = getattr(ctx.UI, "Screens", None)
            transfers = getattr(ctx.UI, "Transfers", None)
            drops = getattr(ctx.UI, "Drops", None)
            if screens is not None and (transfers is not None or drops is not None):
                is_registered = getattr(screens, "IsRegistered", lambda _name: False)
                attached = is_registered(TEMPLATE_SCREEN)
                if not attached:
                    # screen_root owns a centered /window; avoid and hide only
                    # that panel, never the full-screen overlay root.
                    self.registered_screen = screens.Register(
                        TEMPLATE_SCREEN, {"ContentPaths": ["/window"]})
                    attached = self.registered_screen
                if attached and transfers is not None:
                    for handler, options in (
                            (TemplateTransferHandler(False), {"accepts": _factory_recipe}),
                            (TemplateTransferHandler(True), {"categories": list(CRAFTING_CATEGORIES)})):
                        token = transfers.Register(TEMPLATE_SCREEN, handler, **options)
                        if token:
                            self.transfer_tokens.append(token)
                if attached and drops is not None:
                    for surface in TEMPLATE_DROP_SURFACES:
                        token = drops.Register(
                            TEMPLATE_SCREEN,
                            template_drop_path(surface),
                            on_template_drop,
                            alias=surface,
                            point=True,
                        )
                        if token:
                            self.drop_tokens.append(token)
            registry = ctx.Registry.SourceRegistry
            for index, machine in enumerate(MACHINE_BLOCKS):
                layout = LAYOUT_OF[machine.id]
                category = ctx.Types.RecipeCategory(
                    category_id=machine.id, name_key="tile.%s.name" % machine.id,
                    icon=(machine.id, 0), control_def=layout.namespace + ".RECIPES_GRID",
                    stations=ctx.Registry.ItemFactory.GetStacksFromIds([machine.id]),
                    sort_index=100 + index,
                )
                source = ctx.Types.StaticRecipeSource(machine.id)
                source.AddAll(build_recipes(ctx, machine.id))
                if not registry.RegisterCategory(category):
                    continue
                self.registered.append(machine.id)
                if not registry.RegisterSource(source):
                    raise ValueError("Cannot register MEI source: %s" % machine.id)
                if not ctx.Registry.RecipeUIManager.RegisterScript(machine.id, build_ui_script(ctx, layout)):
                    raise ValueError("Cannot register MEI UI: %s" % machine.id)
            self.register_assembly(ctx, len(MACHINE_BLOCKS))

        def register_assembly(self, ctx, index):
            recipes = build_assembly_recipes(ctx)
            if not recipes:
                return
            registry = ctx.Registry.SourceRegistry
            category = ctx.Types.RecipeCategory(
                category_id=ASSEMBLY_CATEGORY, name_key="tile.%s.name" % ASSEMBLY_STATION,
                icon=(ASSEMBLY_STATION, 0), control_def=CRAFTING_GRID_DEF,
                stations=ctx.Registry.ItemFactory.GetStacksFromIds([ASSEMBLY_STATION]),
                sort_index=100 + index,
            )
            source = ctx.Types.StaticRecipeSource(ASSEMBLY_CATEGORY)
            source.AddAll(recipes)
            if not registry.RegisterCategory(category):
                return
            self.registered.append(ASSEMBLY_CATEGORY)
            if not registry.RegisterSource(source):
                raise ValueError("Cannot register MEI source: %s" % ASSEMBLY_CATEGORY)
            if not ctx.Registry.RecipeUIManager.RegisterScript(ASSEMBLY_CATEGORY, build_grid_ui_script(ctx)):
                raise ValueError("Cannot register MEI UI: %s" % ASSEMBLY_CATEGORY)

        def OnUnload(self, ctx):
            drops = getattr(ctx.UI, "Drops", None)
            if drops is not None:
                for token in self.drop_tokens:
                    drops.Unregister(token)
            self.drop_tokens = []
            transfers = getattr(ctx.UI, "Transfers", None)
            if transfers is not None:
                for token in self.transfer_tokens:
                    transfers.Unregister(token)
            self.transfer_tokens = []
            screens = getattr(ctx.UI, "Screens", None)
            if self.registered_screen and screens is not None:
                screens.Unregister(TEMPLATE_SCREEN)
            self.registered_screen = False
            for category_id in self.registered:
                ctx.Registry.RecipeUIManager.UnRegisterScript(category_id)
                ctx.Registry.SourceRegistry.UnRegisterCategory(category_id)
            self.registered = []

    _BUILT[base] = EnderNetMachines
    return EnderNetMachines


def setup(client_api):
    """Called after UiInitFinished; absent MEI is a normal soft dependency."""
    try:
        player = client_api.GetLocalPlayerId()
        mei = client_api.CreateComponent(player, "MoreEnoughItems", "MeiApi") if player else None
    except Exception:
        return False
    if not mei or mei.GetApiVersion() < 2:
        return False
    return mei.RegisterExtension(build_extension(mei.GetExtensionCls()))


class MeiClient(object):
    def __init__(self, bus, ready_event, client_api):
        self.bus = bus
        self.ready_event = ready_event
        self.client_api = client_api

    def start(self):
        self.bus.ListenEvent(self.ready_event, 0)(self.on_ready)

    def on_ready(self, event):
        return setup(self.client_api)

    def stop(self):
        # MEI owns extension unloading when leaving the world.
        self.bus.RemoveEventListener(self.ready_event, self.on_ready, 0)


def start_mei():
    global _SERVICE
    import mod.client.extraClientApi as client_api
    from ...tooldelta.events.client import UiInitFinishedEvent
    from ...tooldelta.events.event_bus import GetMCClientEventBus

    stop_mei()
    _SERVICE = MeiClient(GetMCClientEventBus(), UiInitFinishedEvent, client_api)
    _SERVICE.start()


def stop_mei():
    global _SERVICE
    if _SERVICE is not None:
        _SERVICE.stop()
        _SERVICE = None
