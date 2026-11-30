# coding=utf-8
"""生存材料、生产机器与配方的单一数据源（materials.md）。

配方分三张表：工作台 / 熔炉（`CRAFT_RECIPES`，生成进行为包）、生产机器（`MACHINE_RECIPES`，
机器自己按表加工）、装配仓专用（`ASSEMBLY_RECIPES`，只给样板终端认，工作台做不出来）。

存储介质照 AE2 的存储元件：每一类介质一种外壳（磁带、软盘、硬盘、高密磁带），介质 = 外壳 + 存储部件。
"""


class MaterialSpec(object):
    __slots__ = ("id", "label", "tip", "max_stack_size")

    def __init__(self, name, label, tip):
        self.id = "endernet:" + name
        self.label = label
        self.tip = tip
        self.max_stack_size = 64


MATERIAL_ITEMS = (
    MaterialSpec("resonance_crystal", "谐振水晶", "末地谐振矿石产出，或由紫水晶灌注"),
    MaterialSpec("ender_dust", "末影粉", "末影灌注器燃料与合成材料"),
    MaterialSpec("charged_resonance_crystal", "充能谐振水晶", "充能后的谐振水晶"),
    MaterialSpec("resonance_glass", "谐振玻璃", "谐振光学玻璃"),
    MaterialSpec("quartz_casing", "石英机壳", "基础设备外壳"),
    MaterialSpec("ender_steel", "末影钢锭", "末影灌注钢锭"),
    MaterialSpec("reinforced_casing", "强化机壳", "高阶设备外壳"),
    MaterialSpec("quartz_dust", "石英粉", "可烧制为硅"),
    MaterialSpec("silicon", "硅", "可压印为硅板"),
    MaterialSpec("silicon_plate", "硅板", "芯片封装基板"),
    MaterialSpec("magnetic_strip", "磁性带基", "磁带存储带基"),
    MaterialSpec("logic_circuit", "逻辑电路", "未封装的逻辑电路"),
    MaterialSpec("calculation_circuit", "运算电路", "未封装的运算电路"),
    MaterialSpec("engineering_circuit", "工程电路", "未封装的工程电路"),
    MaterialSpec("logic_chip", "逻辑芯片", "基础控制芯片"),
    MaterialSpec("calculation_chip", "运算芯片", "运算与存储芯片"),
    MaterialSpec("engineering_chip", "工程芯片", "高级工程芯片"),
    MaterialSpec("network_core", "网络核心", "基础网络元件"),
    MaterialSpec("interface_core", "接口核心", "物流接口元件"),
    MaterialSpec("resonance_matrix", "谐振矩阵", "2级设备核心元件"),
    MaterialSpec("display_component", "显示组件", "终端显示组件"),
    MaterialSpec("fluid_seal", "流体密封组件", "流体接口密封件"),
    MaterialSpec("wireless_resonance_core", "无线谐振核心", "无线核心元件"),
    MaterialSpec("ender_wave_emitter", "终界波发射器", "仅限装配仓合成，3级与无线设备组件"),
    MaterialSpec("tape_housing", "磁带外壳", "磁带空壳"),
    MaterialSpec("softdisk_housing", "软盘外壳", "软盘空壳"),
    MaterialSpec("harddisk_housing", "硬盘外壳", "硬盘空壳"),
    MaterialSpec("database_tape_housing", "高密磁带外壳", "高密磁带空壳"),
    MaterialSpec("storage_component_1k", "1K 存储组件", "1K 存储元件"),
    MaterialSpec("storage_component_4k", "4K 存储组件", "4K 存储元件"),
    MaterialSpec("storage_component_16k", "16K 存储组件", "16K 存储元件"),
    MaterialSpec("archive_core", "高密归档核心", "高密磁带核心"),
)


class MachineSpec(object):
    __slots__ = ("id", "label", "slots", "screen", "tip")

    def __init__(self, name, label, slots, tip):
        self.id = "endernet:" + name
        self.label = label
        self.slots = slots
        self.screen = "endernet_" + name + ".main"
        self.tip = tip


#: 充能器、压印机加工时从网络取的能量（EN/t）。设备表的耗能与 MEI 配方页都读这一个数。
MACHINE_POWER = 32

MACHINE_BLOCKS = (
    MachineSpec("ender_infuser", "末影灌注器", 4, "消耗末影粉注入或催化材料，无需耗电"),
    MachineSpec("resonance_charger", "谐振充能器", 2, "耗能为材料充能（32 EN/t）"),
    MachineSpec("resonance_inscriber", "谐振压印机", 4, "粉碎、压印与封装材料（32 EN/t）"),
    MachineSpec("resonance_generator", "谐振燃料发电机", 1, "烧煤或木炭向网络供电（64 EN/t，0u）"),
)
ORE_BLOCKS = (("endernet:end_resonance_ore", "末地谐振矿石"),)
ORE_ID = ORE_BLOCKS[0][0]

INFUSER_ID = "endernet:ender_infuser"
CHARGER_ID = "endernet:resonance_charger"
INSCRIBER_ID = "endernet:resonance_inscriber"
GENERATOR_ID = "endernet:resonance_generator"
GENERATOR_RATE = 64  # EN/t
FUEL_TICKS = 1600
GENERATOR_FUELS = (("minecraft:coal", 0), ("minecraft:coal", 1),
                   ("minecraft:charcoal", 0))
#: 灌注器的燃料：原料格 1 只收它，每条配方耗几份写在配方的第二项原料里。
INFUSER_FUEL = "endernet:ender_dust"
#: 有模式的机器：模式按界面上按钮的顺序排，第一个是新放下的机器的模式。
MACHINE_MODES = {
    INFUSER_ID: ("infuse", "catalyze"),
    INSCRIBER_ID: ("grind", "press", "assemble"),
}


class MachineRecipe(object):
    """机器配方。原料按原料格的顺序排；产物不带命名空间时补 `endernet:`。"""

    __slots__ = ("id", "machine", "mode", "inputs", "output", "count", "duration_ticks", "power_en")

    def __init__(self, recipe_id, machine, mode, inputs, output, count=1, duration_ticks=80):
        self.id = "endernet:" + recipe_id
        self.machine = "endernet:" + machine
        self.mode = mode
        self.inputs = tuple(inputs)
        self.output = output if ":" in output else "endernet:" + output
        self.count = count
        self.duration_ticks = duration_ticks
        # 灌注器烧末影粉（原料里写着），不从网络取能
        self.power_en = 0 if self.machine == INFUSER_ID else MACHINE_POWER


MACHINE_RECIPES = (
    MachineRecipe("charge_crystal", "resonance_charger", "charge", (("endernet:resonance_crystal", 1),), "charged_resonance_crystal"),
    MachineRecipe("grind_quartz", "resonance_inscriber", "grind", (("minecraft:quartz", 1),), "quartz_dust", 2),
    MachineRecipe("grind_ender_pearl", "resonance_inscriber", "grind", (("minecraft:ender_pearl", 1),), "ender_dust", 2),
    MachineRecipe("press_logic", "resonance_inscriber", "press", (("minecraft:gold_ingot", 1),), "logic_circuit"),
    MachineRecipe("press_calculation", "resonance_inscriber", "press", (("endernet:resonance_crystal", 1), ("minecraft:amethyst_shard", 1)), "calculation_circuit"),
    MachineRecipe("press_engineering", "resonance_inscriber", "press", (("minecraft:diamond", 1),), "engineering_circuit"),
    MachineRecipe("press_silicon", "resonance_inscriber", "press", (("endernet:silicon", 1),), "silicon_plate"),
) + tuple(
    MachineRecipe("assemble_" + kind, "resonance_inscriber", "assemble",
                  (("endernet:" + kind + "_circuit", 1), ("endernet:silicon_plate", 1), ("minecraft:redstone", 1)), kind + "_chip")
    for kind in ("logic", "calculation", "engineering")
) + (
    # 灌注器：原料格 0 主料、格 1 末影粉、格 2 辅料
    MachineRecipe("infuse_resonance_crystal", "ender_infuser", "infuse", (("minecraft:amethyst_shard", 2), (INFUSER_FUEL, 1)), "resonance_crystal"),
    MachineRecipe("infuse_ender_steel", "ender_infuser", "infuse", (("minecraft:iron_ingot", 1), (INFUSER_FUEL, 1)), "ender_steel"),
    MachineRecipe("infuse_network_core", "ender_infuser", "infuse", (("endernet:resonance_crystal", 1), (INFUSER_FUEL, 2), ("minecraft:redstone", 1)), "network_core"),
    MachineRecipe("infuse_wireless_core", "ender_infuser", "infuse", (("endernet:network_core", 1), (INFUSER_FUEL, 4), ("minecraft:ender_eye", 1)), "wireless_resonance_core"),
    # 催化：一片紫水晶碎片当晶种，再长出一片（紫水晶从此能量产）
    MachineRecipe("catalyze_amethyst", "ender_infuser", "catalyze", (("minecraft:amethyst_shard", 1), (INFUSER_FUEL, 1)), "minecraft:amethyst_shard", 2, duration_ticks=200),
)


#: 加工模式的名字：机器界面与 MEI 配方页共用
MODE_LABELS = {"charge": u"充能", "grind": u"粉碎", "press": u"压印",
               "assemble": u"封装", "generate": u"燃料发电",
               "infuse": u"注入", "catalyze": u"催化"}


def inputs_of_mode(machine, mode):
    # type: (str, str) -> int
    """这台机器在这个模式下最多用几个原料格（界面据此压暗用不到的格子）。"""
    counts = [len(r.inputs) for r in MACHINE_RECIPES if r.machine == machine and r.mode == mode]
    return max(counts) if counts else 0


class CraftRecipe(object):
    """工作台 / 熔炉 / 装配仓配方。有序配方另带摆法 `shape`（去掉全空的行列）与字母表 `key`
    （字母 -> `(物品, 数据值)`）；`inputs` 一律是展开后的 `(物品, 个数, 数据值)`，数据值 None 表示任意。"""

    __slots__ = ("id", "output", "count", "inputs", "kind", "shape", "key")

    def __init__(self, recipe_id, output, count, inputs, kind="crafting", shape=None, key=None):
        self.id = "endernet:" + recipe_id
        self.output = output
        self.count = count
        self.inputs = tuple(inputs)
        self.kind = kind
        self.shape = tuple(shape) if shape is not None else None
        self.key = dict(key) if key is not None else None

    @property
    def shaped(self):
        return self.shape is not None


def _trim(rows):
    """去掉全空的行与列：有序配方可以摆在九宫格任意位置（与原版一致）。"""
    rows = [row for row in rows if row.strip()]
    used = [i for i in range(max(len(row) for row in rows)) if any(i < len(row) and row[i] != " " for row in rows)]
    return tuple(row.ljust(used[-1] + 1)[used[0]:used[-1] + 1] for row in rows)


def _shaped(recipe_id, output, count, rows, key, kind="crafting"):
    """有序配方：`rows` 是三行摆法（空格为空位），`key` 的值是物品 id 或 `(物品 id, 数据值)`。"""
    if len(rows) != 3 or any(len(row) != 3 for row in rows):
        raise ValueError("配方 %s 的摆法不是 3 × 3" % recipe_id)
    key = dict((letter, item if isinstance(item, tuple) else (item, 0)) for letter, item in key.items())
    order, counts = [], {}
    for letter in "".join(rows):
        if letter == " ":
            continue
        if letter not in key:
            raise ValueError("配方 %s 的摆法用了没定义的字母 %s" % (recipe_id, letter))
        if letter not in counts:
            order.append(letter)
        counts[letter] = counts.get(letter, 0) + 1
    if set(order) != set(key):
        raise ValueError("配方 %s 的字母表有没用到的字母" % recipe_id)
    inputs = [(key[letter][0], counts[letter], key[letter][1]) for letter in order]
    return CraftRecipe(recipe_id, output, count, inputs, kind, _trim(rows), key)


_CHEST = ("minecraft:chest", None)
_PLANKS = ("#minecraft:planks", None)

# 三元输入 (identifier, count, data)；data=None 表示任意辅助值。
# 木板使用原版 planks 标签，避免限制到橡木。材料少、摆法没讲究的保留无序，其余有序。
CRAFT_RECIPES = (
    # -- 基础材料 --
    CraftRecipe('ender_dust_craft', 'endernet:ender_dust', 1, (('minecraft:ender_pearl', 1, 0), ('minecraft:redstone', 1, 0)), 'crafting'),
    _shaped('charged_resonance_crystal_craft', 'endernet:charged_resonance_crystal', 1, ("RRR", "RCR", "RRR"),
            {"R": "minecraft:redstone", "C": "endernet:resonance_crystal"}),
    _shaped('resonance_glass_craft', 'endernet:resonance_glass', 4, ("GQG", "DCA", "GQG"),
            {"G": "minecraft:glass", "Q": "minecraft:quartz", "D": ("minecraft:dye", 6),
             "C": "endernet:resonance_crystal", "A": "minecraft:amethyst_shard"}),
    _shaped('quartz_casing_craft', 'endernet:quartz_casing', 1, ("IQI", "QRQ", "IQI"),
            {"I": "minecraft:iron_ingot", "Q": "minecraft:quartz", "R": "minecraft:redstone"}),
    _shaped('reinforced_casing_craft', 'endernet:reinforced_casing', 1, ("E E", "CMC", "E E"),
            {"E": "endernet:ender_steel", "C": "endernet:charged_resonance_crystal", "M": "endernet:quartz_casing"}),
    CraftRecipe('silicon_craft', 'endernet:silicon', 1, (('endernet:quartz_dust', 1, 0),), 'furnace'),
    CraftRecipe('magnetic_strip_craft', 'endernet:magnetic_strip', 4, (('minecraft:paper', 2, 0), ('minecraft:iron_ingot', 1, 0), ('endernet:ender_dust', 1, 0)), 'crafting'),
    CraftRecipe('interface_core_craft', 'endernet:interface_core', 2, (('endernet:logic_chip', 1, 0), ('endernet:ender_dust', 1, 0), ('endernet:resonance_crystal', 1, 0)), 'crafting'),
    _shaped('display_component_craft', 'endernet:display_component', 2, ("GLG", "RCR", "   "),
            {"G": "endernet:resonance_glass", "L": "minecraft:glowstone_dust", "R": "minecraft:redstone",
             "C": "endernet:resonance_crystal"}),
    _shaped('fluid_seal_craft', 'endernet:fluid_seal', 2, (" D ", "GBG", " I "),
            {"D": ("minecraft:dye", 4), "G": "endernet:resonance_glass", "B": "minecraft:bucket", "I": "minecraft:iron_ingot"}),
    # -- 生产机器与工具（入网前就能做）--
    _shaped('ender_infuser_craft', 'endernet:ender_infuser', 1, ("PGP", "AMA", "RHR"),
            {"P": "minecraft:ender_pearl", "G": "minecraft:glass", "A": "minecraft:amethyst_shard",
             "M": "endernet:quartz_casing", "R": "minecraft:redstone", "H": "minecraft:hopper"}),
    _shaped('resonance_charger_craft', 'endernet:resonance_charger', 1, ("ICI", "RMR", " C "),
            {"I": "minecraft:iron_ingot", "C": "endernet:resonance_crystal", "R": "minecraft:redstone",
             "M": "endernet:quartz_casing"}),
    _shaped('resonance_inscriber_craft', 'endernet:resonance_inscriber', 1, ("IPI", "CMC", "RPR"),
            {"I": "minecraft:iron_ingot", "P": "minecraft:piston", "C": "endernet:resonance_crystal",
             "M": "endernet:quartz_casing", "R": "minecraft:redstone"}),
    _shaped('resonance_generator_craft', 'endernet:resonance_generator', 1, ("ICI", "RMR", " F "),
            {"I": "minecraft:iron_ingot", "C": "endernet:resonance_crystal", "R": "minecraft:redstone",
             "M": "endernet:quartz_casing", "F": "minecraft:furnace"}),
    _shaped('network_wrench_craft', 'endernet:network_wrench', 1, ("I I", " C ", " I "),
            {"I": "minecraft:iron_ingot", "C": "endernet:resonance_crystal"}),
    # -- 1 级：DOS网络控制器（网络核心代替芯片，入网前做得出）--
    _shaped('dos_network_endpoint_craft', 'endernet:dos_network_endpoint', 1, (" Y ", "CNC", "GMG"),
            {"Y": "minecraft:ender_eye", "C": "endernet:charged_resonance_crystal", "N": "endernet:network_core",
             "G": "endernet:resonance_glass", "M": "endernet:quartz_casing"}),
    _shaped('network_baseband_8_craft', 'endernet:network_baseband_8', 1, ("EGE", "CMC", "R R"),
            {"E": "endernet:ender_steel", "G": "endernet:resonance_glass", "C": "endernet:charged_resonance_crystal",
             "M": "endernet:quartz_casing", "R": "minecraft:redstone"}),
    _shaped('ender_glass_cable_craft', 'endernet:ender_glass_cable', 8, ("GCG", "   ", "   "),
            {"G": "endernet:resonance_glass", "C": "endernet:charged_resonance_crystal"}),
    CraftRecipe('ender_cable_craft', 'endernet:ender_cable', 4, (('endernet:ender_glass_cable', 4, 0), ('minecraft:iron_ingot', 1, 0), ('minecraft:redstone', 1, 0)), 'crafting'),
    _shaped('storage_driver_craft', 'endernet:storage_driver', 1, ("GNG", "HMH", "   "),
            {"G": "endernet:resonance_glass", "N": "endernet:network_core", "H": _CHEST, "M": "endernet:quartz_casing"}),
    CraftRecipe('common_terminal_part_craft', 'endernet:common_terminal_part', 1, (('endernet:display_component', 1, 0), ('endernet:ender_glass_cable', 1, 0), ('minecraft:redstone', 1, 0)), 'crafting'),
    CraftRecipe('common_terminal_panel_craft', 'endernet:common_terminal_panel', 1, (('endernet:display_component', 1, 0), ('endernet:quartz_casing', 1, 0), ('minecraft:redstone', 1, 0)), 'crafting'),
    _shaped('crafting_terminal_part_craft', 'endernet:crafting_terminal_part', 1, (" D ", "LTA", " C "),
            {"D": "endernet:display_component", "L": "endernet:logic_chip", "T": "minecraft:crafting_table",
             "A": "endernet:calculation_chip", "C": "endernet:ender_glass_cable"}),
    _shaped('crafting_terminal_panel_craft', 'endernet:crafting_terminal_panel', 1, (" D ", "LTA", " M "),
            {"D": "endernet:display_component", "L": "endernet:logic_chip", "T": "minecraft:crafting_table",
             "A": "endernet:calculation_chip", "M": "endernet:quartz_casing"}),
    _shaped('transcriber_craft', 'endernet:transcriber', 1, ("HIH", "LML", " I "),
            {"H": _CHEST, "I": "endernet:interface_core", "L": "endernet:logic_chip", "M": "endernet:quartz_casing"}),
    _shaped('energy_input_interface_craft', 'endernet:energy_input_interface', 1, ("CAC", "RMR", "I I"),
            {"C": "endernet:charged_resonance_crystal", "A": "minecraft:amethyst_shard", "R": "minecraft:redstone",
             "M": "endernet:quartz_casing", "I": "minecraft:iron_ingot"}),
    # 存储部件：四个低一档的合一个（照 AE2）
    _shaped('storage_component_1k_craft', 'endernet:storage_component_1k', 1, ("RCR", "CLC", "RCR"),
            {"R": "minecraft:redstone", "C": "endernet:resonance_crystal", "L": "endernet:logic_chip"}),
    _shaped('storage_component_4k_craft', 'endernet:storage_component_4k', 1, ("KRK", "CAC", "KRK"),
            {"K": "endernet:storage_component_1k", "R": "minecraft:redstone", "C": "endernet:charged_resonance_crystal",
             "A": "endernet:calculation_chip"}),
    _shaped('storage_component_16k_craft', 'endernet:storage_component_16k', 1, ("KRK", "CAC", "KRK"),
            {"K": "endernet:storage_component_4k", "R": "minecraft:redstone", "C": "endernet:charged_resonance_crystal",
             "A": "endernet:calculation_chip"}),
    _shaped('archive_core_craft', 'endernet:archive_core', 1, ("KEK", "ESE", "KEK"),
            {"K": "endernet:storage_component_16k", "E": "endernet:engineering_chip", "S": "minecraft:nether_star"}),
    # 介质外壳：每一类介质一种，中间空着的那格是装存储部件的位置（照 AE2 的存储元件外壳）
    _shaped('tape_housing_craft', 'endernet:tape_housing', 1, (" P ", "I I", " P "),
            {"P": _PLANKS, "I": "minecraft:iron_ingot"}),
    _shaped('softdisk_housing_craft', 'endernet:softdisk_housing', 1, (" P ", "I I", " P "),
            {"P": "minecraft:paper", "I": "minecraft:iron_ingot"}),
    _shaped('harddisk_housing_craft', 'endernet:harddisk_housing', 1, ("GEG", "R R", "III"),
            {"G": "endernet:resonance_glass", "E": "endernet:engineering_chip", "R": "minecraft:redstone",
             "I": "minecraft:iron_ingot"}),
    _shaped('database_tape_housing_craft', 'endernet:database_tape_housing', 1, ("BYB", "E E", "BIB"),
            {"B": "endernet:magnetic_strip", "Y": "minecraft:ender_eye", "E": "endernet:engineering_chip",
             "I": "minecraft:iron_ingot"}),
    # 介质 = 外壳 + 存储部件（两样东西，无序）
    CraftRecipe('singleside_tape_craft', 'endernet:singleside_tape', 1, (('endernet:tape_housing', 1, 0), ('endernet:magnetic_strip', 1, 0)), 'crafting'),
    CraftRecipe('doubleside_tape_craft', 'endernet:doubleside_tape', 1, (('endernet:tape_housing', 1, 0), ('endernet:magnetic_strip', 2, 0)), 'crafting'),
    CraftRecipe('softdisk_1k_craft', 'endernet:softdisk_1k', 1, (('endernet:softdisk_housing', 1, 0), ('endernet:storage_component_1k', 1, 0)), 'crafting'),
    CraftRecipe('softdisk_4k_craft', 'endernet:softdisk_4k', 1, (('endernet:softdisk_housing', 1, 0), ('endernet:storage_component_4k', 1, 0)), 'crafting'),
    CraftRecipe('harddisk_1k_craft', 'endernet:harddisk_1k', 1, (('endernet:harddisk_housing', 1, 0), ('endernet:storage_component_1k', 1, 0)), 'crafting'),
    CraftRecipe('harddisk_4k_craft', 'endernet:harddisk_4k', 1, (('endernet:harddisk_housing', 1, 0), ('endernet:storage_component_4k', 1, 0)), 'crafting'),
    CraftRecipe('harddisk_16_craft', 'endernet:harddisk_16', 1, (('endernet:harddisk_housing', 1, 0), ('endernet:storage_component_16k', 1, 0)), 'crafting'),
    CraftRecipe('database_compressed_tape_craft', 'endernet:database_compressed_tape', 1, (('endernet:database_tape_housing', 1, 0), ('endernet:archive_core', 1, 0)), 'crafting'),
    # -- 2 级：小型网络控制器（谐振矩阵是这一级的锁：芯片要接网的压印机，烈焰粉要下界要塞）--
    _shaped('resonance_matrix_craft', 'endernet:resonance_matrix', 1, ("LBL", "ANA", "CBC"),
            {"L": "endernet:logic_chip", "B": "minecraft:blaze_powder", "A": "endernet:calculation_chip",
             "N": "endernet:network_core", "C": "endernet:charged_resonance_crystal"}),
    _shaped('tiny_network_endpoint_craft', 'endernet:tiny_network_endpoint', 1, (" G ", "XMX", "CNC"),
            {"G": "endernet:resonance_glass", "X": "endernet:resonance_matrix", "M": "endernet:reinforced_casing",
             "C": "endernet:charged_resonance_crystal", "N": "endernet:network_core"}),
    _shaped('network_baseband_16_craft', 'endernet:network_baseband_16', 1, ("EXE", "CBC", "   "),
            {"E": "endernet:ender_steel", "X": "endernet:resonance_matrix", "C": "endernet:charged_resonance_crystal",
             "B": "endernet:network_baseband_8"}),
    # 总线同一个摆法：上放介质（箱子 / 流体密封组件），下放方向（漏斗收、活塞送、光缆双向）
) + tuple(
    _shaped(bus + '_craft', 'endernet:' + bus, 1, (" T ", "IMI", " W "),
            {"T": top, "I": "endernet:interface_core", "M": "endernet:quartz_casing", "W": way})
    for bus, top, way in (
        ("bus_item_input_io", _CHEST, "minecraft:hopper"),
        ("bus_item_output_io", _CHEST, "minecraft:piston"),
        ("bus_item_io", _CHEST, "endernet:ender_glass_cable"),
        ("bus_fluid_input_io", "endernet:fluid_seal", "minecraft:hopper"),
        ("bus_fluid_output_io", "endernet:fluid_seal", "minecraft:piston"),
        ("bus_fluid_io", "endernet:fluid_seal", "endernet:ender_glass_cable"),
    )
) + (
    _shaped('bus_template_io_craft', 'endernet:bus_template_io', 1, (" T ", "IMI", "SXS"),
            {"T": _CHEST, "I": "endernet:interface_core", "M": "endernet:quartz_casing", "S": "endernet:silicon_plate",
             "X": "endernet:resonance_matrix"}),
    _shaped('storage_transfer_craft', 'endernet:storage_transfer', 1, ("HPH", "IMI", "LXL"),
            {"H": _CHEST, "P": "minecraft:hopper", "I": "endernet:interface_core", "M": "endernet:quartz_casing",
             "L": "endernet:logic_chip", "X": "endernet:resonance_matrix"}),
    _shaped('template_terminal_part_craft', 'endernet:template_terminal_part', 1, (" D ", "STX", " C "),
            {"D": "endernet:display_component", "S": "endernet:silicon_plate", "T": "minecraft:crafting_table",
             "X": "endernet:resonance_matrix", "C": "endernet:ender_glass_cable"}),
    _shaped('template_terminal_panel_craft', 'endernet:template_terminal_panel', 1, (" D ", "STX", " M "),
            {"D": "endernet:display_component", "S": "endernet:silicon_plate", "T": "minecraft:crafting_table",
             "X": "endernet:resonance_matrix", "M": "endernet:quartz_casing"}),
    _shaped('factoric_terminal_part_craft', 'endernet:factoric_terminal_part', 1, (" D ", "AXA", " C "),
            {"D": "endernet:display_component", "A": "endernet:calculation_chip", "X": "endernet:resonance_matrix",
             "C": "endernet:ender_glass_cable"}),
    _shaped('factoric_terminal_panel_craft', 'endernet:factoric_terminal_panel', 1, (" D ", "AXA", " M "),
            {"D": "endernet:display_component", "A": "endernet:calculation_chip", "X": "endernet:resonance_matrix",
             "M": "endernet:quartz_casing"}),
    _shaped('parallel_processor_connector_craft', 'endernet:parallel_processor_connector', 1, ("RAR", "LML", "   "),
            {"R": "minecraft:redstone", "A": "endernet:calculation_chip", "L": "endernet:ender_cable",
             "M": "endernet:quartz_casing"}),
    _shaped('parallel_processor_craft', 'endernet:parallel_processor', 1, ("CXC", "AMA", "   "),
            {"C": "endernet:charged_resonance_crystal", "X": "endernet:resonance_matrix", "A": "endernet:calculation_chip",
             "M": "endernet:reinforced_casing"}),
    _shaped('memory_slot_craft', 'endernet:memory_slot', 1, ("GAG", "RMR", " H "),
            {"G": "minecraft:gold_ingot", "A": "endernet:calculation_chip", "R": "minecraft:redstone",
             "M": "endernet:quartz_casing", "H": _CHEST}),
    _shaped('assemble_chamber_craft', 'endernet:assemble_chamber', 1, ("GTG", "IMI", " X "),
            {"G": "endernet:resonance_glass", "T": "minecraft:crafting_table", "I": "endernet:interface_core",
             "M": "endernet:quartz_casing", "X": "endernet:resonance_matrix"}),
    CraftRecipe('factorical_template_craft', 'endernet:factorical_template', 4, (('endernet:resonance_glass', 2, 0), ('minecraft:iron_ingot', 1, 0), ('minecraft:redstone', 1, 0)), 'crafting'),
    CraftRecipe('memory_128b_craft', 'endernet:memory_128b', 1, (('endernet:calculation_chip', 1, 0), ('minecraft:redstone', 2, 0), ('minecraft:iron_ingot', 1, 0)), 'crafting'),
    CraftRecipe('memory_256b_craft', 'endernet:memory_256b', 1, (('endernet:memory_128b', 2, 0), ('minecraft:redstone', 1, 0)), 'crafting'),
    CraftRecipe('memory_512b_craft', 'endernet:memory_512b', 1, (('endernet:memory_256b', 2, 0), ('minecraft:redstone', 1, 0)), 'crafting'),
    CraftRecipe('memory_1k_craft', 'endernet:memory_1k', 1, (('endernet:memory_512b', 2, 0), ('minecraft:gold_ingot', 1, 0), ('endernet:calculation_chip', 1, 0)), 'crafting'),
    CraftRecipe('memory_4k_craft', 'endernet:memory_4k', 1, (('endernet:memory_1k', 3, 0), ('endernet:calculation_chip', 1, 0), ('endernet:charged_resonance_crystal', 2, 0), ('minecraft:gold_ingot', 1, 0)), 'crafting'),
    CraftRecipe('memory_16k_craft', 'endernet:memory_16k', 1, (('endernet:memory_4k', 3, 0), ('endernet:calculation_chip', 1, 0), ('endernet:charged_resonance_crystal', 2, 0), ('minecraft:gold_ingot', 1, 0)), 'crafting'),
    CraftRecipe('memory_64k_craft', 'endernet:memory_64k', 1, (('endernet:memory_16k', 3, 0), ('endernet:calculation_chip', 2, 0), ('endernet:charged_resonance_crystal', 2, 0), ('minecraft:gold_ingot', 1, 0)), 'crafting'),
    CraftRecipe('memory_256k_craft', 'endernet:memory_256k', 1, (('endernet:memory_64k', 3, 0), ('endernet:engineering_chip', 1, 0), ('endernet:charged_resonance_crystal', 2, 0), ('minecraft:gold_ingot', 2, 0)), 'crafting'),
    # -- 3 级：末影网络控制器（终界波发射器是这一级的锁，见 ASSEMBLY_RECIPES）--
    _shaped('ender_network_endpoint_craft', 'endernet:ender_network_endpoint', 1, ("GWG", "EME", "NXN"),
            {"G": "endernet:resonance_glass", "W": "endernet:ender_wave_emitter", "E": "endernet:engineering_chip",
             "M": "endernet:reinforced_casing", "N": "endernet:network_core", "X": "endernet:resonance_matrix"}),
    _shaped('network_baseband_32_craft', 'endernet:network_baseband_32', 1, ("EWE", " B ", " A "),
            {"E": "endernet:ender_steel", "W": "endernet:ender_wave_emitter", "B": "endernet:network_baseband_16",
             "A": "endernet:engineering_chip"}),
    _shaped('ender_dense_cable_craft', 'endernet:ender_dense_cable', 2, ("LCL", "LEL", "   "),
            {"L": "endernet:ender_cable", "C": "endernet:charged_resonance_crystal", "E": "endernet:ender_steel"}),
    _shaped('wireless_connector_craft', 'endernet:wireless_connector', 1, (" W ", "DMD", " E "),
            {"W": "endernet:ender_wave_emitter", "D": "endernet:ender_dense_cable", "M": "endernet:reinforced_casing",
             "E": "endernet:engineering_chip"}),
    _shaped('p2p_network_tunnel_craft', 'endernet:p2p_network_tunnel', 2, (" P ", "LWL", " P "),
            {"P": "minecraft:ender_pearl", "L": "endernet:ender_cable", "W": "endernet:ender_wave_emitter"}),
    CraftRecipe('config_card_craft', 'endernet:config_card', 1, (('minecraft:iron_ingot', 2, 0), ('endernet:logic_chip', 1, 0), ('minecraft:redstone', 1, 0)), 'crafting'),
    _shaped('wireless_link_tool_craft', 'endernet:wireless_link_tool', 1, (" Y ", "ILI", "   "),
            {"Y": "minecraft:ender_eye", "I": "minecraft:iron_ingot", "L": "endernet:logic_chip"}),
    CraftRecipe('smelt_resonance_ore', 'endernet:resonance_crystal', 1, (('endernet:end_resonance_ore', 1, 0),), 'furnace'),
)

#: 装配仓专用配方：不生成进行为包（工作台做不出来），只有样板终端的合成模式认它，编进样板后
#: 由装配仓照常装配。
ASSEMBLY_RECIPES = (
    _shaped('ender_wave_emitter_assemble', 'endernet:ender_wave_emitter', 1, ("FGF", "EWE", "FAF"),
            {"F": "minecraft:chorus_fruit_popped", "G": "endernet:resonance_glass", "E": "endernet:ender_steel",
             "W": "endernet:wireless_resonance_core", "A": "endernet:engineering_chip"}, kind="assembly"),
)
