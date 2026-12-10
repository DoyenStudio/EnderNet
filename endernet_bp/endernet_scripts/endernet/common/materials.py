# coding=utf-8
"""生存材料、生产机器与配方的单一数据源（materials.md / .claude/20 / .claude/21）。

配方分三张表：工作台 / 熔炉（`CRAFT_RECIPES`，生成进行为包）、生产机器（`MACHINE_RECIPES`，
机器自己按表加工）、装配仓专用（`ASSEMBLY_RECIPES`，只给样板终端认，工作台做不出来）。

2026-12-01 材料与存储介质改革：
- 退役 AE2 式 4 合 1 递归存储组件（`storage_component_1k/4k/16k`），落成 G1–G6 代际交叠存储介质：
  磁带 → 软盘（软磁圆片）→ 机械硬盘（末影钢碟片 + 精密磁头）→ 固态硬盘（谐振闪存阵）
  → 光学全息盘（全息棱镜片，破 64 类上限）→ 量子存储盘（量子态晶格）。
- 强化 T2–T3 工艺深度：新增 `终界合金锭`（哭泣黑曜石灌注，猪灵可量产）、`谐振稳态结晶`、
  `算力核心`、`亚空间机壳`，将装配仓专用配方扩充至 4 条；并补充末影灌注器的紫水晶碎片催化量产配方。
- 少量战略性引入终极稀有材料：`下界合金碎片`（3 级末影控制器）、`龙息`（末影控制器与 G6 纠缠阵列盘）、
  `潜影壳`（G6 量子约束盒）、`下界之星`（G6 纠缠阵列盘），常规量产件全部保持除矿产外可自动化量产。
"""


class MaterialSpec(object):
    __slots__ = ("id", "label", "tip", "max_stack_size")

    def __init__(self, name, label, tip):
        self.id = "endernet:" + name
        self.label = label
        self.tip = tip
        self.max_stack_size = 64


MATERIAL_ITEMS = (
    # -- 基础晶体、粉尘与金属 --
    MaterialSpec("resonance_crystal", "谐振水晶", "开采§f末地谐振矿石§7获得，或用§f末影灌注器§7灌注紫水晶。"),
    MaterialSpec("ender_dust", "末影粉", "§f末影灌注器§7的专用燃料，也是常用§f基础材料§7。"),
    MaterialSpec("charged_resonance_crystal", "充能谐振水晶", "蕴含高能的谐振水晶，用于制造§f光缆§7与§f网络设备§7。"),
    MaterialSpec("resonance_glass", "谐振玻璃", "制造§f末影光缆§7、§f终端屏幕§7与§f高阶玻璃§7的材料。"),
    MaterialSpec("quartz_casing", "石英机壳", "终界网络§f基础设备§7的通用外壳。"),
    MaterialSpec("ender_steel_ingot", "末影钢锭", "经§f末影灌注器§7淬炼的金属，用于制造§f进阶设备§7。"),
    MaterialSpec("reinforced_casing", "强化机壳", "高强度设备外壳，用于制造§f进阶机器§7与§f总线接口§7。"),
    MaterialSpec("ender_alloy_ingot", "终界合金锭", "由§f谐振热压机§7烧结而成，用于构筑§f大型多方块结构§7。"),
    MaterialSpec("subspace_casing", "亚空间机壳", "须在§f装配仓§7合成，用于制造§f高阶设备§7与§f多方块核心§7。"),
    MaterialSpec("resonance_stabilizer_crystal", "谐振稳态结晶", "由§f谐振热压机§7烧结而成，可用于§f反应堆§7与§f高阶硬盘§7。"),
    MaterialSpec("quantum_glass_substrate", "量子玻璃基材", "由§f谐振热压机§7烧结而成，用于制造§f量子约束玻璃§7。"),
    MaterialSpec("dense_mass_cube", "致密质量块", "由大宗方块压缩而成，可供§f奇点稳定器§7或§f反应堆§7使用。"),
    MaterialSpec("hyper_mass_core", "超密质量核", "经二次坍缩的高密核心，用于制造§f量子盘§7与§f奇点组件§7。"),
    MaterialSpec("nanite_capsule", "纳米蜂群胶囊", "须在§f装配仓§7合成，用于构筑§f纳米装配矩阵§7。"),
    MaterialSpec("singularity_embryo", "奇点胚胎", "须在§f装配仓§7合成，用于构筑§f物质奇点稳定器§7。"),
    MaterialSpec("quartz_dust", "石英粉", "置入§f熔炉§7可烧炼为§f硅§7，是芯片制造的起点。"),
    MaterialSpec("silicon", "硅", "置入§f谐振压印机§7可压制为§f硅板§7，用于封装芯片。"),
    MaterialSpec("silicon_plate", "硅板", "在§f谐振压印机§7中用于封装§f各类芯片§7与§f闪存阵§7。"),
    # -- 三类电路与芯片 --
    MaterialSpec("logic_circuit", "逻辑电路", "半成品电路，置入§f谐振压印机§7封装为§f逻辑芯片§7。"),
    MaterialSpec("calculation_circuit", "运算电路", "半成品电路，置入§f谐振压印机§7封装为§f运算芯片§7。"),
    MaterialSpec("engineering_circuit", "工程电路", "半成品电路，置入§f谐振压印机§7封装为§f工程芯片§7。"),
    MaterialSpec("logic_chip", "逻辑芯片", "基础电子芯片，广泛用于制造§f终端、接口§7与§f磁带硬盘§7。"),
    MaterialSpec("calculation_chip", "运算芯片", "负责计算与存储，用于制造§f内存条、硬盘§7与§f合成设备§7。"),
    MaterialSpec("engineering_chip", "工程芯片", "高阶控制芯片，用于制造§f控制器、处理器§7与§f固态盘§7。"),
    # -- 功能核心与精密组件 --
    MaterialSpec("network_core", "网络核心", "终界网络的核心元件，用于制造§f控制器§7与§f存储驱动器§7。"),
    MaterialSpec("interface_core", "接口核心", "物流传输的核心元件，用于制造各类§f总线接口§7。"),
    MaterialSpec("resonance_matrix", "谐振矩阵", "精密能量组件，用于制造§f进阶中枢§7、§f高密硬盘§7等。"),
    MaterialSpec("processing_core", "算力核心", "高算力核心元件，用于制造§f并行处理器§7与§f大容量内存§7。"),
    MaterialSpec("display_component", "显示组件", "自发光显示模块，用于制造各类§f终端§7与§f查看器§7。"),
    MaterialSpec("fluid_seal", "流体密封组件", "高密流体密封件，用于制造各类§f总线流体接口§7。"),
    MaterialSpec("wireless_resonance_core", "无线谐振核心", "无线信号核心，用于制造§f无线连接器§7与§f便携终端§7。"),
    MaterialSpec("ender_wave_emitter", "终界波发射器", "须在§f装配仓§7合成，用于制造§f高阶无线设备§7与§f全息盘§7。"),
    # -- G1–G6 存储介质工艺件与外壳 --
    MaterialSpec("magnetic_strip", "磁性带基", "装入外壳以制造§f磁带§7的基础磁性存储带基。"),
    MaterialSpec("archive_core", "高密归档核心", "高密度归档核心，用于制造§f高密归档磁带§7。"),
    MaterialSpec("magnetic_disc", "软磁圆片", "经§f谐振压印机§7压制成型，用于制造§f软盘§7。"),
    MaterialSpec("ender_steel_platter", "末影钢碟片", "用于记录数据的金属碟片，制造§f机械硬盘§7的核心。"),
    MaterialSpec("precision_read_head", "精密磁头", "高速读写碟片的精密磁头，用于制造§f机械硬盘§7。"),
    MaterialSpec("resonance_flash_array", "谐振闪存阵", "高速闪存阵列，置入§f介质封装机§7制造§f固态硬盘§7。"),
    MaterialSpec("holographic_prism", "全息棱镜片", "须在§f装配仓§7合成，用于制造§f全息盘§7与§f光学组件§7。"),
    MaterialSpec("quantum_lattice", "量子态晶格", "须在§f装配仓§7合成，用于制造§f量子盘§7与§f算力集群§7。"),
    MaterialSpec("tape_housing", "磁带外壳", "空置的§f磁带§7外壳，搭配§f磁性带基§7可合成磁带。"),
    MaterialSpec("archive_tape_housing", "高密磁带外壳", "空置的§f归档磁带§7外壳，搭配§f归档核心§7合成归档磁带。"),
    MaterialSpec("softdisk_housing", "软盘外壳", "空置的§f软盘§7外壳，搭配§f软磁圆片§7可合成软盘。"),
    MaterialSpec("hdd_housing", "机械硬盘外壳", "空置的§f机械硬盘§7外壳，搭配§f碟片与磁头§7合成硬盘。"),
    MaterialSpec("ssd_housing", "固态硬盘外壳", "空置的§f固态硬盘§7外壳，在§f介质封装机§7中封装成型。"),
    MaterialSpec("holodisk_housing", "全息盘盒", "空置的§f全息盘§7外壳，在§f介质封装机§7中封装成型。"),
    MaterialSpec("quantum_disk_housing", "量子约束盒", "空置的§f量子盘§7外壳，在§f介质封装机§7中封装成型。"),
)


class MachineSpec(object):
    __slots__ = ("id", "label", "slots", "screen", "tip")

    def __init__(self, name, label, slots, tip):
        self.id = "endernet:" + name
        self.label = label
        self.slots = slots
        self.screen = "endernet_" + name + ".main"
        self.tip = tip


#: 充能器、压印机加工时从网络取的能量（EN/t）；硬盘装配机与压缩烧结机取更高一档功耗。设备表的耗能与 MEI 配方页都读这里。
MACHINE_POWER = 32
MEDIUM_FABRICATOR_POWER = 64
HOT_PRESS_POWER = 64

MACHINE_BLOCKS = (
    MachineSpec(
        "ender_infuser",
        "末影灌注器",
        4,
        "消耗§f末影粉§7将基础材料灌注为§f终界材料§7。\n§7无需接入电网，放下即可独立运行。",
    ),
    MachineSpec(
        "resonance_charger",
        "谐振充能器",
        2,
        "接入终界网络取能，为§f谐振水晶§7等材料§f注入能量§7。",
    ),
    MachineSpec(
        "resonance_inscriber",
        "谐振压印机",
        4,
        "接入终界网络取能，支持§f粉碎、压印、封装§7三种模式。\n§7用于加工各类§f芯片§7与§f存储组件§7。",
    ),
    MachineSpec(
        "resonance_medium_fabricator",
        "谐振介质封装机",
        4,
        "接入终界网络取能，专用于封装§f高阶存储介质§7。\n§7可制造§f固态盘、全息盘与量子盘§7。",
    ),
    MachineSpec(
        "resonance_hot_press",
        "谐振热压机",
        4,
        "接入终界网络取能，支持§f烧结§7与§f压缩§7两种模式。\n§7可烧结§f终界合金§7，或将大宗方块压制成§f质量块§7。",
    ),
    MachineSpec(
        "resonance_generator",
        "谐振发电机",
        1,
        "烧煤或木炭供电， 为终界网络供能。",
    ),
)
ORE_BLOCKS = (("endernet:end_resonance_ore", "末地谐振矿石"),)
ORE_ID = ORE_BLOCKS[0][0]

INFUSER_ID = "endernet:ender_infuser"
CHARGER_ID = "endernet:resonance_charger"
INSCRIBER_ID = "endernet:resonance_inscriber"
MEDIUM_FABRICATOR_ID = "endernet:resonance_medium_fabricator"
HOT_PRESS_ID = "endernet:resonance_hot_press"
GENERATOR_ID = "endernet:resonance_generator"
GENERATOR_RATE = 64  # EN/t
FUEL_TICKS = 1600
GENERATOR_FUELS = (("minecraft:coal", 0), ("minecraft:coal", 1),
                   ("minecraft:charcoal", 0))
#: 灌注器的燃料：原料格 1 只收它，每条配方耗几份写在配方的第二项原料里。
INFUSER_FUEL = "endernet:ender_dust"
#: 有模式的机器：模式按界面上按钮的顺序排，第一个是新放下的机器的模式。
MACHINE_MODES = {
    INSCRIBER_ID: ("grind", "press", "assemble"),
    HOT_PRESS_ID: ("sinter", "compress"),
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
        # 灌注器烧末影粉（原料里写着），不从网络取能；硬盘装配机与压缩烧结机取 64 EN/t
        if self.machine == INFUSER_ID:
            self.power_en = 0
        elif self.machine == MEDIUM_FABRICATOR_ID:
            self.power_en = MEDIUM_FABRICATOR_POWER
        elif self.machine == HOT_PRESS_ID:
            self.power_en = HOT_PRESS_POWER
        else:
            self.power_en = MACHINE_POWER


MACHINE_RECIPES = (
    # -- 充能器 --
    MachineRecipe("charge_crystal", "resonance_charger", "charge", (("endernet:resonance_crystal", 1),),
                  "charged_resonance_crystal", duration_ticks=40),
    # -- 压印机：粉碎 --
    MachineRecipe("grind_quartz", "resonance_inscriber", "grind", (("minecraft:quartz", 1),),
                  "quartz_dust", 2, duration_ticks=40),
    MachineRecipe("grind_ender_pearl", "resonance_inscriber", "grind", (("minecraft:ender_pearl", 1),),
                  "ender_dust", 2, duration_ticks=40),
    # -- 压印机：压印（三类电路、硅板、G2 软磁圆片、G3 末影钢碟片）--
    MachineRecipe("press_logic", "resonance_inscriber", "press", (("minecraft:gold_ingot", 1),),
                  "logic_circuit", duration_ticks=40),
    MachineRecipe("press_calculation", "resonance_inscriber", "press",
                  (("endernet:resonance_crystal", 1), ("minecraft:amethyst_shard", 1)),
                  "calculation_circuit", duration_ticks=40),
    MachineRecipe("press_engineering", "resonance_inscriber", "press", (("minecraft:diamond", 1),),
                  "engineering_circuit", duration_ticks=40),
    MachineRecipe("press_silicon", "resonance_inscriber", "press", (("endernet:silicon", 1),),
                  "silicon_plate", 2, duration_ticks=40),
    MachineRecipe("press_magnetic_disc", "resonance_inscriber", "press",
                  (("minecraft:iron_ingot", 1), ("endernet:ender_dust", 1)),
                  "magnetic_disc", 2, duration_ticks=40),
    MachineRecipe("press_ender_steel_platter", "resonance_inscriber", "press", (("endernet:ender_steel_ingot", 1),),
                  "ender_steel_platter", duration_ticks=40),
) + tuple(
    # -- 压印机：封装（三类芯片）--
    MachineRecipe("assemble_" + kind, "resonance_inscriber", "assemble",
                  (("endernet:" + kind + "_circuit", 1), ("endernet:silicon_plate", 1), ("minecraft:redstone", 1)),
                  kind + "_chip", duration_ticks=50)
    for kind in ("logic", "calculation", "engineering")
) + (
    # -- 压印机：封装（G3 精密磁头、G4 谐振闪存阵）--
    MachineRecipe("assemble_read_head", "resonance_inscriber", "assemble",
                  (("minecraft:iron_ingot", 1), ("endernet:logic_chip", 1), ("endernet:charged_resonance_crystal", 1)),
                  "precision_read_head", duration_ticks=50),
    MachineRecipe("assemble_resonance_flash_array", "resonance_inscriber", "assemble",
                  (("endernet:calculation_chip", 1), ("endernet:silicon_plate", 2), ("endernet:charged_resonance_crystal", 1)),
                  "resonance_flash_array", duration_ticks=60),
    # -- 灌注器：原料格 0 主料、格 1 末影粉、格 2 辅料（格 2 有无自然区分注入与紫水晶催化，免冲突）--
    MachineRecipe("infuse_resonance_crystal", "ender_infuser", "infuse",
                  (("minecraft:amethyst_shard", 2), (INFUSER_FUEL, 1)), "resonance_crystal"),
    MachineRecipe("catalyze_amethyst", "ender_infuser", "infuse",
                  (("minecraft:amethyst_shard", 1), (INFUSER_FUEL, 1), ("minecraft:quartz", 1)),
                  "minecraft:amethyst_shard", 3, duration_ticks=160),
    MachineRecipe("infuse_ender_steel_ingot", "ender_infuser", "infuse",
                  (("minecraft:iron_ingot", 1), (INFUSER_FUEL, 1)), "ender_steel_ingot"),
    MachineRecipe("infuse_network_core", "ender_infuser", "infuse",
                  (("endernet:resonance_crystal", 1), (INFUSER_FUEL, 2), ("minecraft:redstone", 1)), "network_core"),
    MachineRecipe("infuse_wireless_core", "ender_infuser", "infuse",
                  (("endernet:network_core", 1), (INFUSER_FUEL, 4), ("minecraft:ender_eye", 1)),
                  "wireless_resonance_core", duration_ticks=100),
    # -- 谐振压缩烧结机：烧结（T3 终界合金、稳态结晶、量子玻璃基材）--
    MachineRecipe("sinter_ender_alloy_ingot", "resonance_hot_press", "sinter",
                  (("endernet:ender_steel_ingot", 3), ("minecraft:crying_obsidian", 1), ("minecraft:popped_chorus_fruit", 1)),
                  "ender_alloy_ingot", 4, duration_ticks=100),
    MachineRecipe("sinter_stabilizer_crystal", "resonance_hot_press", "sinter",
                  (("minecraft:amethyst_shard", 2), (INFUSER_FUEL, 2), ("minecraft:popped_chorus_fruit", 1)),
                  "resonance_stabilizer_crystal", 2, duration_ticks=100),
    MachineRecipe("sinter_quantum_glass_substrate", "resonance_hot_press", "sinter",
                  (("endernet:resonance_glass", 2), ("endernet:charged_resonance_crystal", 1), ("minecraft:obsidian", 1)),
                  "quantum_glass_substrate", 2, duration_ticks=100),
    # -- 谐振压缩烧结机：压缩（废品大宗方块 → 致密质量块 → 超密质量核）--
    MachineRecipe("compress_cobblestone", "resonance_hot_press", "compress",
                  (("minecraft:cobblestone", 64),), "dense_mass_cube", duration_ticks=80),
    MachineRecipe("compress_deepslate", "resonance_hot_press", "compress",
                  (("minecraft:cobbled_deepslate", 64),), "dense_mass_cube", duration_ticks=80),
    MachineRecipe("compress_netherrack", "resonance_hot_press", "compress",
                  (("minecraft:netherrack", 64),), "dense_mass_cube", duration_ticks=80),
    MachineRecipe("compress_obsidian", "resonance_hot_press", "compress",
                  (("minecraft:obsidian", 16),), "dense_mass_cube", duration_ticks=80),
    MachineRecipe("compress_hyper_mass", "resonance_hot_press", "compress",
                  (("endernet:dense_mass_cube", 8), (INFUSER_FUEL, 4)), "hyper_mass_core", duration_ticks=120),
    # -- 谐振介质封装机：格 0 外壳、格 1 介质核心件、格 2 主控/催化件（同代三档槽 2 互异，自动化 0 冲突）--
    # G4 固态硬盘（MK1 白灯 / MK2 紫灯 / MK3 加厚品红灯）
    MachineRecipe("fabricate_ssd_mk1", "resonance_medium_fabricator", "fabricate",
                  (("endernet:ssd_housing", 1), ("endernet:resonance_flash_array", 1), ("endernet:engineering_chip", 1)),
                  "ssd_mk1", duration_ticks=120),
    MachineRecipe("fabricate_ssd_mk2", "resonance_medium_fabricator", "fabricate",
                  (("endernet:ssd_housing", 1), ("endernet:resonance_flash_array", 2), ("endernet:resonance_matrix", 1)),
                  "ssd_mk2", duration_ticks=140),
    MachineRecipe("fabricate_ssd_mk3", "resonance_medium_fabricator", "fabricate",
                  (("endernet:ssd_housing", 2), ("endernet:resonance_flash_array", 4), ("endernet:processing_core", 1)),
                  "ssd_mk3", duration_ticks=160),
    # G5 光学全息盘（MK1 黄灯 / MK2 橙金灯 / MK3 加厚赤红灯）
    MachineRecipe("fabricate_holodisk_mk1", "resonance_medium_fabricator", "fabricate",
                  (("endernet:holodisk_housing", 1), ("endernet:holographic_prism", 1), ("endernet:charged_resonance_crystal", 2)),
                  "holodisk_mk1", duration_ticks=160),
    MachineRecipe("fabricate_holodisk_mk2", "resonance_medium_fabricator", "fabricate",
                  (("endernet:holodisk_housing", 1), ("endernet:holographic_prism", 2), ("endernet:resonance_stabilizer_crystal", 2)),
                  "holodisk_mk2", duration_ticks=180),
    MachineRecipe("fabricate_holodisk_mk3", "resonance_medium_fabricator", "fabricate",
                  (("endernet:holodisk_housing", 2), ("endernet:holographic_prism", 4), ("endernet:ender_wave_emitter", 1)),
                  "holodisk_mk3", duration_ticks=200),
    # G6 量子存储盘（MK1 翠绿灯 / MK2 冰蓝灯 / MK3 加厚赤红灯）
    MachineRecipe("fabricate_quantum_disk_mk1", "resonance_medium_fabricator", "fabricate",
                  (("endernet:quantum_disk_housing", 1), ("endernet:quantum_lattice", 1), ("endernet:resonance_stabilizer_crystal", 2)),
                  "quantum_disk_mk1", duration_ticks=200),
    MachineRecipe("fabricate_quantum_disk_mk2", "resonance_medium_fabricator", "fabricate",
                  (("endernet:quantum_disk_housing", 1), ("endernet:quantum_lattice", 2), ("endernet:hyper_mass_core", 1)),
                  "quantum_disk_mk2", duration_ticks=220),
    MachineRecipe("fabricate_quantum_disk_mk3", "resonance_medium_fabricator", "fabricate",
                  (("endernet:quantum_disk_housing", 1), ("endernet:quantum_lattice", 4), ("minecraft:nether_star", 1)),
                  "quantum_disk_mk3", duration_ticks=240),
)


#: 加工模式的名字：机器界面与 MEI 配方页共用
MODE_LABELS = {"charge": u"充能", "grind": u"粉碎", "press": u"压印",
               "assemble": u"封装", "fabricate": u"介质封装",
               "sinter": u"烧结", "compress": u"压缩",
               "generate": u"燃料发电", "infuse": u"灌注"}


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
    _shaped('reinforced_casing_craft', 'endernet:reinforced_casing', 1, ("ECE", "SMS", "ECE"),
            {"E": "endernet:ender_steel_ingot", "C": "endernet:charged_resonance_crystal",
             "S": "endernet:silicon_plate", "M": "endernet:quartz_casing"}),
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
    _shaped('network_visualizer_craft', 'endernet:network_visualizer', 1, (" G ", "LDC", " I "),
            {"G": "endernet:resonance_glass", "L": "endernet:logic_chip",
             "D": "endernet:display_component", "C": "endernet:charged_resonance_crystal",
             "I": "minecraft:iron_ingot"}),
    # -- 1 级：DOS网络控制器（网络核心代替芯片，用末影珍珠不锁下界要塞，入网前做得出）--
    _shaped('dos_network_controller_craft', 'endernet:dos_network_controller', 1, (" P ", "CNC", "GMG"),
            {"P": "minecraft:ender_pearl", "C": "endernet:charged_resonance_crystal", "N": "endernet:network_core",
             "G": "endernet:resonance_glass", "M": "endernet:quartz_casing"}),
    _shaped('network_baseband_8_craft', 'endernet:network_baseband_8', 1, ("EGE", "CMC", "R R"),
            {"E": "endernet:ender_steel_ingot", "G": "endernet:resonance_glass", "C": "endernet:charged_resonance_crystal",
             "M": "endernet:quartz_casing", "R": "minecraft:redstone"}),
    _shaped('ender_glass_cable_craft', 'endernet:ender_glass_cable', 8, ("GCG", "   ", "   "),
            {"G": "endernet:resonance_glass", "C": "endernet:charged_resonance_crystal"}),
    _shaped('ender_cable_craft', 'endernet:ender_cable', 6, ("GRG", "GIG", "GRG"),
            {"G": "endernet:ender_glass_cable", "I": "minecraft:iron_ingot", "R": "minecraft:redstone"}),
    _shaped('storage_driver_craft', 'endernet:storage_driver', 1, ("GNG", "HMH", "   "),
            {"G": "endernet:resonance_glass", "N": "endernet:network_core", "H": _CHEST, "M": "endernet:quartz_casing"}),
    CraftRecipe('common_terminal_panel_craft', 'endernet:common_terminal_panel', 1, (('endernet:display_component', 1, 0), ('endernet:ender_glass_cable', 1, 0), ('minecraft:redstone', 1, 0)), 'crafting'),
    CraftRecipe('common_terminal_craft', 'endernet:common_terminal', 1, (('endernet:display_component', 1, 0), ('endernet:quartz_casing', 1, 0), ('minecraft:redstone', 1, 0)), 'crafting'),
    _shaped('crafting_terminal_panel_craft', 'endernet:crafting_terminal_panel', 1, (" D ", "LTA", " C "),
            {"D": "endernet:display_component", "L": "endernet:logic_chip", "T": "minecraft:crafting_table",
             "A": "endernet:calculation_chip", "C": "endernet:ender_glass_cable"}),
    _shaped('crafting_terminal_craft', 'endernet:crafting_terminal', 1, (" D ", "LTA", " M "),
            {"D": "endernet:display_component", "L": "endernet:logic_chip", "T": "minecraft:crafting_table",
             "A": "endernet:calculation_chip", "M": "endernet:quartz_casing"}),
    _shaped('transcriber_craft', 'endernet:transcriber', 1, ("HIH", "LML", " I "),
            {"H": _CHEST, "I": "endernet:interface_core", "L": "endernet:logic_chip", "M": "endernet:quartz_casing"}),
    _shaped('energy_input_interface_craft', 'endernet:energy_input_interface', 1, ("CAC", "RMR", "I I"),
            {"C": "endernet:charged_resonance_crystal", "A": "minecraft:amethyst_shard", "R": "minecraft:redstone",
             "M": "endernet:quartz_casing", "I": "minecraft:iron_ingot"}),
    # -- G1–G6 存储介质外壳（中间留空装介质核心，各代换工艺基底）--
    _shaped('tape_housing_craft', 'endernet:tape_housing', 1, (" P ", "I I", " P "),
            {"P": _PLANKS, "I": "minecraft:iron_ingot"}),
    _shaped('archive_tape_housing_craft', 'endernet:archive_tape_housing', 1, ("BIB", "E E", "BIB"),
            {"B": "endernet:magnetic_strip", "I": "minecraft:iron_ingot", "E": "endernet:ender_steel_ingot"}),
    _shaped('archive_core_craft', 'endernet:archive_core', 1, ("ECE", "BAB", "ECE"),
            {"E": "endernet:ender_steel_ingot", "C": "endernet:charged_resonance_crystal",
             "B": "endernet:magnetic_strip", "A": "endernet:calculation_chip"}),
    _shaped('softdisk_housing_craft', 'endernet:softdisk_housing', 1, (" P ", "I I", "RPR"),
            {"P": "minecraft:paper", "I": "minecraft:iron_ingot", "R": "minecraft:redstone"}),
    _shaped('hdd_housing_craft', 'endernet:hdd_housing', 1, ("GEG", "R R", "MMM"),
            {"G": "endernet:resonance_glass", "E": "endernet:engineering_chip", "R": "minecraft:redstone",
             "M": "endernet:ender_steel_ingot"}),
    _shaped('ssd_housing_craft', 'endernet:ssd_housing', 1, ("GEG", "C C", "MSM"),
            {"G": "endernet:resonance_glass", "E": "endernet:engineering_chip",
             "C": "endernet:charged_resonance_crystal", "M": "endernet:ender_steel_ingot", "S": "endernet:silicon_plate"}),
    _shaped('holodisk_housing_craft', 'endernet:holodisk_housing', 1, ("GSG", "A A", "GCG"),
            {"G": "endernet:resonance_glass", "S": "endernet:resonance_stabilizer_crystal",
             "A": "endernet:ender_alloy_ingot", "C": "endernet:charged_resonance_crystal"}),
    _shaped('quantum_disk_housing_craft', 'endernet:quantum_disk_housing', 1, ("KDK", "G G", "AEA"),
            {"K": "minecraft:shulker_shell", "D": "minecraft:dragon_breath", "A": "endernet:ender_alloy_ingot",
             "G": "endernet:resonance_glass", "E": "endernet:engineering_chip"}),
    # -- G1–G3 存储介质（工作台有序对称装配；G4 固态起改由「谐振介质封装机」精密封装，见 MACHINE_RECIPES）--
    # G1 磁带 + 冷归档支线
    _shaped('singleside_tape_craft', 'endernet:singleside_tape', 1, (" M ", " H ", "   "),
            {"M": "endernet:magnetic_strip", "H": "endernet:tape_housing"}),
    _shaped('doubleside_tape_craft', 'endernet:doubleside_tape', 1, (" M ", " H ", " M "),
            {"M": "endernet:magnetic_strip", "H": "endernet:tape_housing"}),
    _shaped('archive_tape_craft', 'endernet:archive_tape', 1, (" C ", " H ", "   "),
            {"C": "endernet:archive_core", "H": "endernet:archive_tape_housing"}),
    # G2 软盘
    _shaped('softdisk_standard_craft', 'endernet:softdisk_standard', 1, (" L ", " D ", " H "),
            {"L": "endernet:logic_chip", "D": "endernet:magnetic_disc", "H": "endernet:softdisk_housing"}),
    _shaped('softdisk_high_craft', 'endernet:softdisk_high', 1, (" A ", "DCD", " H "),
            {"A": "endernet:calculation_chip", "D": "endernet:magnetic_disc",
             "C": "endernet:charged_resonance_crystal", "H": "endernet:softdisk_housing"}),
    # G3 机械硬盘（MK1 标准 → MK2 高密 → MK3 加厚扩容）
    _shaped('hdd_mk1_craft', 'endernet:hdd_mk1', 1, (" R ", " P ", " H "),
            {"R": "endernet:precision_read_head", "P": "endernet:ender_steel_platter", "H": "endernet:hdd_housing"}),
    _shaped('hdd_mk2_craft', 'endernet:hdd_mk2', 1, (" R ", "PCP", " H "),
            {"R": "endernet:precision_read_head", "P": "endernet:ender_steel_platter",
             "C": "endernet:charged_resonance_crystal", "H": "endernet:hdd_housing"}),
    _shaped('hdd_mk3_craft', 'endernet:hdd_mk3', 1, ("PRP", "HXH", "PRP"),
            {"P": "endernet:ender_steel_platter", "R": "endernet:precision_read_head",
             "H": "endernet:hdd_housing", "X": "endernet:resonance_matrix"}),
    # -- 2 级：小型网络控制器（谐振矩阵是这一级的锁：芯片要接网的压印机，烈焰粉要下界要塞）--
    _shaped('resonance_medium_fabricator_craft', 'endernet:resonance_medium_fabricator', 1, ("GEG", "PMP", "IXI"),
            {"G": "endernet:resonance_glass", "E": "endernet:engineering_chip", "P": "minecraft:piston",
             "M": "endernet:reinforced_casing", "I": "endernet:interface_core", "X": "endernet:resonance_matrix"}),
    _shaped('resonance_hot_press_craft', 'endernet:resonance_hot_press', 1, ("PFP", "XMX", "EIE"),
            {"P": "minecraft:piston", "F": "minecraft:furnace", "X": "endernet:resonance_matrix",
             "M": "endernet:reinforced_casing", "E": "endernet:engineering_chip", "I": "endernet:interface_core"}),
    _shaped('resonance_matrix_craft', 'endernet:resonance_matrix', 1, ("LBL", "ANA", "CBC"),
            {"L": "endernet:logic_chip", "B": "minecraft:blaze_powder", "A": "endernet:calculation_chip",
             "N": "endernet:network_core", "C": "endernet:charged_resonance_crystal"}),
    _shaped('processing_core_craft', 'endernet:processing_core', 1, ("LAL", "SXS", "CAC"),
            {"L": "endernet:logic_chip", "A": "endernet:calculation_chip", "S": "endernet:silicon_plate",
             "X": "endernet:resonance_matrix", "C": "endernet:charged_resonance_crystal"}),
    _shaped('tiny_network_controller_craft', 'endernet:tiny_network_controller', 1, ("GNG", "XMX", "EBE"),
            {"G": "endernet:resonance_glass", "N": "endernet:network_core", "X": "endernet:resonance_matrix",
             "M": "endernet:reinforced_casing", "E": "endernet:engineering_chip", "B": "minecraft:blaze_powder"}),
    _shaped('network_baseband_16_craft', 'endernet:network_baseband_16', 1, ("EXE", "CBC", "S S"),
            {"E": "endernet:ender_steel_ingot", "X": "endernet:resonance_matrix", "C": "endernet:charged_resonance_crystal",
             "B": "endernet:network_baseband_8", "S": "endernet:silicon_plate"}),
    # 总线同一个摆法：上放介质（箱子 / 流体密封组件），下放方向（漏斗收、活塞送、光缆双向）
) + tuple(
    _shaped(bus + '_craft', 'endernet:' + bus, 1, (" T ", "IMI", " W "),
            {"T": top, "I": "endernet:interface_core", "M": "endernet:quartz_casing", "W": way})
    for bus, top, way in (
        ("bus_item_input", _CHEST, "minecraft:hopper"),
        ("bus_item_output", _CHEST, "minecraft:piston"),
        ("bus_item_io", _CHEST, "endernet:ender_glass_cable"),
        ("bus_fluid_input", "endernet:fluid_seal", "minecraft:hopper"),
        ("bus_fluid_output", "endernet:fluid_seal", "minecraft:piston"),
        ("bus_fluid_io", "endernet:fluid_seal", "endernet:ender_glass_cable"),
    )
) + (
    _shaped('bus_template_io_craft', 'endernet:bus_template_io', 1, (" T ", "IMI", "SXS"),
            {"T": _CHEST, "I": "endernet:interface_core", "M": "endernet:reinforced_casing", "S": "endernet:silicon_plate",
             "X": "endernet:resonance_matrix"}),
    _shaped('storage_transfer_craft', 'endernet:storage_transfer', 1, ("HPH", "IMI", "LXL"),
            {"H": _CHEST, "P": "minecraft:hopper", "I": "endernet:interface_core", "M": "endernet:reinforced_casing",
             "L": "endernet:logic_chip", "X": "endernet:resonance_matrix"}),
    _shaped('template_terminal_panel_craft', 'endernet:template_terminal_panel', 1, (" D ", "STX", " C "),
            {"D": "endernet:display_component", "S": "endernet:silicon_plate", "T": "minecraft:crafting_table",
             "X": "endernet:resonance_matrix", "C": "endernet:ender_glass_cable"}),
    _shaped('template_terminal_craft', 'endernet:template_terminal', 1, (" D ", "STX", " M "),
            {"D": "endernet:display_component", "S": "endernet:silicon_plate", "T": "minecraft:crafting_table",
             "X": "endernet:resonance_matrix", "M": "endernet:quartz_casing"}),
    _shaped('factory_terminal_panel_craft', 'endernet:factory_terminal_panel', 1, (" D ", "PXP", " C "),
            {"D": "endernet:display_component", "P": "endernet:processing_core", "X": "endernet:resonance_matrix",
             "C": "endernet:ender_glass_cable"}),
    _shaped('factory_terminal_craft', 'endernet:factory_terminal', 1, (" D ", "PXP", " M "),
            {"D": "endernet:display_component", "P": "endernet:processing_core", "X": "endernet:resonance_matrix",
             "M": "endernet:quartz_casing"}),
    _shaped('parallel_processor_connector_craft', 'endernet:parallel_processor_connector', 1, ("RAR", "LML", " S "),
            {"R": "minecraft:redstone", "A": "endernet:calculation_chip", "L": "endernet:ender_cable",
             "M": "endernet:reinforced_casing", "S": "endernet:silicon_plate"}),
    _shaped('parallel_processor_craft', 'endernet:parallel_processor', 1, ("CPC", "AMA", "CXC"),
            {"C": "endernet:charged_resonance_crystal", "P": "endernet:processing_core",
             "A": "endernet:calculation_chip", "M": "endernet:reinforced_casing", "X": "endernet:resonance_matrix"}),
    _shaped('memory_slot_craft', 'endernet:memory_slot', 1, ("GAG", "RMR", "SHS"),
            {"G": "minecraft:gold_ingot", "A": "endernet:calculation_chip", "R": "minecraft:redstone",
             "M": "endernet:reinforced_casing", "S": "endernet:silicon_plate", "H": _CHEST}),
    _shaped('assembly_chamber_craft', 'endernet:assembly_chamber', 1, ("GTG", "IMI", "EXE"),
            {"G": "endernet:resonance_glass", "T": "minecraft:crafting_table", "I": "endernet:interface_core",
             "M": "endernet:reinforced_casing", "E": "endernet:engineering_chip", "X": "endernet:resonance_matrix"}),
    CraftRecipe('blank_template_craft', 'endernet:blank_template', 8, (('endernet:resonance_glass', 2, 0), ('endernet:silicon_plate', 1, 0), ('minecraft:redstone', 1, 0)), 'crafting'),
    # 内存条：全档统一 2× 平滑递进，高阶纳入硅板、算力核心与终界合金，避免 3× 递归爆炸
    CraftRecipe('memory_128b_craft', 'endernet:memory_128b', 1, (('endernet:calculation_chip', 1, 0), ('minecraft:redstone', 2, 0), ('minecraft:iron_ingot', 1, 0)), 'crafting'),
    CraftRecipe('memory_256b_craft', 'endernet:memory_256b', 1, (('endernet:memory_128b', 2, 0), ('minecraft:redstone', 1, 0)), 'crafting'),
    CraftRecipe('memory_512b_craft', 'endernet:memory_512b', 1, (('endernet:memory_256b', 2, 0), ('minecraft:redstone', 1, 0)), 'crafting'),
    CraftRecipe('memory_1k_craft', 'endernet:memory_1k', 1, (('endernet:memory_512b', 2, 0), ('minecraft:gold_ingot', 1, 0), ('endernet:calculation_chip', 1, 0)), 'crafting'),
    CraftRecipe('memory_4k_craft', 'endernet:memory_4k', 1, (('endernet:memory_1k', 2, 0), ('endernet:calculation_chip', 1, 0), ('endernet:charged_resonance_crystal', 2, 0), ('endernet:silicon_plate', 1, 0)), 'crafting'),
    CraftRecipe('memory_16k_craft', 'endernet:memory_16k', 1, (('endernet:memory_4k', 2, 0), ('endernet:calculation_chip', 1, 0), ('endernet:charged_resonance_crystal', 2, 0), ('endernet:silicon_plate', 1, 0)), 'crafting'),
    CraftRecipe('memory_64k_craft', 'endernet:memory_64k', 1, (('endernet:memory_16k', 2, 0), ('endernet:processing_core', 1, 0), ('endernet:charged_resonance_crystal', 2, 0), ('minecraft:gold_ingot', 1, 0)), 'crafting'),
    CraftRecipe('memory_256k_craft', 'endernet:memory_256k', 1, (('endernet:memory_64k', 2, 0), ('endernet:processing_core', 1, 0), ('endernet:engineering_chip', 1, 0), ('endernet:ender_alloy_ingot', 2, 0)), 'crafting'),
    # -- 3 级：末影网络控制器（终界波发射器与亚空间机壳是这一级的装配仓锁；主控少量融入下界合金碎片与龙息）--
    _shaped('ender_network_controller_craft', 'endernet:ender_network_controller', 1, ("NWN", "DMB", "PXP"),
            {"N": "minecraft:netherite_scrap", "W": "endernet:ender_wave_emitter",
             "D": "minecraft:dragon_breath", "M": "endernet:subspace_casing",
             "B": "endernet:holographic_prism", "P": "endernet:processing_core",
             "X": "endernet:resonance_matrix"}),
    _shaped('network_baseband_32_craft', 'endernet:network_baseband_32', 1, ("AWA", "SBS", "AEA"),
            {"A": "endernet:ender_alloy_ingot", "W": "endernet:ender_wave_emitter",
             "S": "endernet:resonance_stabilizer_crystal", "B": "endernet:network_baseband_16",
             "E": "endernet:engineering_chip"}),
    _shaped('ender_dense_cable_craft', 'endernet:ender_dense_cable', 4, ("LSL", "LAL", "   "),
            {"L": "endernet:ender_cable", "S": "endernet:resonance_stabilizer_crystal", "A": "endernet:ender_alloy_ingot"}),
    _shaped('wireless_connector_craft', 'endernet:wireless_connector', 1, ("SWS", "DMD", "AEA"),
            {"S": "endernet:resonance_stabilizer_crystal", "W": "endernet:ender_wave_emitter",
             "D": "endernet:ender_dense_cable", "M": "endernet:subspace_casing",
             "A": "endernet:ender_alloy_ingot", "E": "endernet:engineering_chip"}),
    _shaped('p2p_network_tunnel_craft', 'endernet:p2p_network_tunnel', 2, ("AYA", "LWL", "ASA"),
            {"A": "endernet:ender_alloy_ingot", "Y": "minecraft:ender_eye", "L": "endernet:ender_cable",
             "W": "endernet:ender_wave_emitter", "S": "endernet:resonance_stabilizer_crystal"}),
    CraftRecipe('config_card_craft', 'endernet:config_card', 1, (('endernet:silicon_plate', 2, 0), ('endernet:logic_chip', 1, 0), ('minecraft:redstone', 1, 0)), 'crafting'),
    _shaped('wireless_link_tool_craft', 'endernet:wireless_link_tool', 1, (" Y ", "ALA", "   "),
            {"Y": "minecraft:ender_eye", "A": "endernet:ender_steel_ingot", "L": "endernet:logic_chip"}),
    CraftRecipe('smelt_resonance_ore', 'endernet:resonance_crystal', 1, (('endernet:end_resonance_ore', 1, 0),), 'furnace'),
    # -- 3.5 / 4 级：T4 多方块通用建材、端口与无状态模块（工作台可手搓；核心件与高阶模块走装配仓）--
    _shaped('ender_alloy_frame_craft', 'endernet:ender_alloy_frame', 4, ("ACA", "CQC", "ACA"),
            {"A": "endernet:ender_alloy_ingot", "C": "endernet:charged_resonance_crystal",
             "Q": "endernet:quartz_casing"}),
    _shaped('quantum_glass_craft', 'endernet:quantum_glass', 4, ("GBG", "BSB", "GBG"),
            {"G": "endernet:resonance_glass", "B": "endernet:quantum_glass_substrate",
             "S": "endernet:resonance_stabilizer_crystal"}),
    _shaped('multiblock_network_port_craft', 'endernet:multiblock_network_port', 1, ("ADA", "IFI", "ANA"),
            {"A": "endernet:ender_alloy_ingot", "D": "endernet:ender_dense_cable",
             "I": "endernet:interface_core", "F": "endernet:ender_alloy_frame",
             "N": "endernet:nanite_capsule"}),
    _shaped('multiblock_io_port_craft', 'endernet:multiblock_io_port', 1, ("AHA", "IFI", "APA"),
            {"A": "endernet:ender_alloy_ingot", "H": "minecraft:hopper",
             "I": "endernet:interface_core", "F": "endernet:ender_alloy_frame",
             "P": "minecraft:piston"}),
    _shaped('resonance_fuel_core_craft', 'endernet:resonance_fuel_core', 1, ("ABA", "FMF", "ASA"),
            {"A": "endernet:ender_alloy_ingot", "B": "minecraft:blaze_powder",
             "F": "minecraft:furnace", "M": "endernet:ender_alloy_frame",
             "S": "endernet:resonance_stabilizer_crystal"}),
    _shaped('resonance_capacitor_block_craft', 'endernet:resonance_capacitor_block', 1, ("ACA", "SFS", "ACA"),
            {"A": "endernet:ender_alloy_ingot", "C": "endernet:charged_resonance_crystal",
             "S": "endernet:resonance_stabilizer_crystal", "F": "endernet:ender_alloy_frame"}),
    _shaped('remote_channel_modem_craft', 'endernet:remote_channel_modem', 1, ("SHS", "DMD", "AWA"),
            {"S": "endernet:resonance_stabilizer_crystal", "H": "endernet:holographic_prism",
             "D": "endernet:ender_dense_cable", "M": "endernet:subspace_casing",
             "A": "endernet:ender_alloy_ingot", "W": "endernet:ender_wave_emitter"}),
    _shaped('quantum_coupler_craft', 'endernet:quantum_coupler', 1, ("SCS", "CFC", "SNS"),
            {"S": "endernet:resonance_stabilizer_crystal", "C": "endernet:charged_resonance_crystal",
             "F": "endernet:ender_alloy_frame", "N": "endernet:nanite_capsule"}),
    _shaped('mass_intake_port_craft', 'endernet:mass_intake_port', 1, ("ADA", "HFH", "AIA"),
            {"A": "endernet:ender_alloy_ingot", "D": "endernet:dense_mass_cube",
             "H": "minecraft:hopper", "F": "endernet:ender_alloy_frame",
             "I": "endernet:interface_core"}),
    # -- 便携无线终端（绑定 4 级终界骨干主控，信号覆盖范围内随时随地打开对应终端）--
    _shaped('wireless_terminal_craft', 'endernet:wireless_terminal', 1, (" E ", "QDQ", "ACA"),
            {"E": "endernet:ender_wave_emitter", "D": "endernet:display_component",
             "Q": "endernet:quantum_lattice", "A": "endernet:ender_alloy_ingot",
             "C": "endernet:charged_resonance_crystal"}),
    _shaped('wireless_crafting_terminal_craft', 'endernet:wireless_crafting_terminal', 1, (" E ", "QWQ", "ADA"),
            {"E": "endernet:ender_wave_emitter", "W": "minecraft:crafting_table",
             "D": "endernet:display_component", "Q": "endernet:quantum_lattice",
             "A": "endernet:ender_alloy_ingot"}),
    _shaped('wireless_template_terminal_craft', 'endernet:wireless_template_terminal', 1, (" E ", "QHQ", "ADA"),
            {"E": "endernet:ender_wave_emitter", "H": "endernet:holographic_prism",
             "D": "endernet:display_component", "Q": "endernet:quantum_lattice",
             "A": "endernet:ender_alloy_ingot"}),
)

#: 装配仓专用配方：不生成进行为包（工作台做不出来），只有样板终端的合成模式认它，编进样板后
#: 由装配仓照常装配。3 级核心件、G5/G6 核心与 T4 多方块核心及高阶模块均走此线，强驱动自动合成落地。
ASSEMBLY_RECIPES = (
    _shaped('ender_wave_emitter_assemble', 'endernet:ender_wave_emitter', 1, ("FGF", "EWE", "FAF"),
            {"F": "minecraft:popped_chorus_fruit", "G": "endernet:resonance_glass", "E": "endernet:ender_alloy_ingot",
             "W": "endernet:wireless_resonance_core", "A": "endernet:engineering_chip"}, kind="assembly"),
    _shaped('subspace_casing_assemble', 'endernet:subspace_casing', 1, ("AQA", "CMC", "ASA"),
            {"A": "endernet:ender_alloy_ingot", "Q": "endernet:quantum_glass_substrate",
             "C": "endernet:charged_resonance_crystal", "M": "endernet:reinforced_casing",
             "S": "endernet:resonance_stabilizer_crystal"}, kind="assembly"),
    _shaped('holographic_prism_assemble', 'endernet:holographic_prism', 1, ("GSG", "CAC", "GEG"),
            {"G": "endernet:resonance_glass", "S": "endernet:resonance_stabilizer_crystal",
             "C": "endernet:charged_resonance_crystal", "A": "endernet:calculation_chip",
             "E": "endernet:engineering_chip"}, kind="assembly"),
    _shaped('quantum_lattice_assemble', 'endernet:quantum_lattice', 1, ("AWA", "XSX", "APA"),
            {"A": "endernet:ender_alloy_ingot", "W": "endernet:ender_wave_emitter",
             "X": "endernet:resonance_matrix", "S": "endernet:resonance_stabilizer_crystal",
             "P": "endernet:processing_core"}, kind="assembly"),
    _shaped('nanite_capsule_assemble', 'endernet:nanite_capsule', 1, ("ECE", "ASA", "ECE"),
            {"E": "endernet:ender_steel_ingot", "C": "endernet:charged_resonance_crystal",
             "A": "endernet:calculation_chip", "S": "endernet:resonance_stabilizer_crystal"}, kind="assembly"),
    _shaped('singularity_embryo_assemble', 'endernet:singularity_embryo', 1, ("QWQ", "HSH", "NDN"),
            {"Q": "endernet:quantum_lattice", "W": "endernet:ender_wave_emitter",
             "H": "endernet:hyper_mass_core", "S": "minecraft:nether_star",
             "N": "minecraft:netherite_scrap", "D": "minecraft:dragon_breath"}, kind="assembly"),
    # -- T3.5 / T4 终界熵能反应堆 --
    _shaped('entropy_reactor_core_assemble', 'endernet:entropy_reactor_core', 1, ("AWA", "CMC", "PSP"),
            {"A": "endernet:ender_alloy_ingot", "W": "endernet:ender_wave_emitter",
             "C": "endernet:charged_resonance_crystal", "M": "endernet:subspace_casing",
             "P": "endernet:processing_core", "S": "minecraft:nether_star"}, kind="assembly"),
    _shaped('entropy_annihilation_core_assemble', 'endernet:entropy_annihilation_core', 1, ("HQH", "RFR", "HNH"),
            {"H": "endernet:hyper_mass_core", "Q": "endernet:quantum_lattice",
             "R": "endernet:resonance_fuel_core", "F": "endernet:ender_alloy_frame",
             "N": "endernet:nanite_capsule"}, kind="assembly"),
    # -- T4 终界骨干中枢 --
    _shaped('backbone_matrix_core_assemble', 'endernet:backbone_matrix_core', 1, ("QWQ", "NEN", "SMS"),
            {"Q": "endernet:quantum_lattice", "W": "endernet:ender_wave_emitter",
             "N": "endernet:nanite_capsule", "E": "endernet:singularity_embryo",
             "S": "endernet:resonance_stabilizer_crystal", "M": "endernet:subspace_casing"}, kind="assembly"),
    _shaped('baseband_coupling_port_assemble', 'endernet:baseband_coupling_port', 1, ("ABA", "WFW", "ANA"),
            {"A": "endernet:ender_alloy_ingot", "B": "endernet:network_baseband_32",
             "W": "endernet:ender_wave_emitter", "F": "endernet:ender_alloy_frame",
             "N": "endernet:nanite_capsule"}, kind="assembly"),
    _shaped('routing_accelerator_core_assemble', 'endernet:routing_accelerator_core', 1, ("SHS", "PFP", "SWS"),
            {"S": "endernet:resonance_stabilizer_crystal", "H": "endernet:holographic_prism",
             "P": "endernet:processing_core", "F": "endernet:ender_alloy_frame",
             "W": "endernet:ender_wave_emitter"}, kind="assembly"),
    _shaped('dense_channel_modem_assemble', 'endernet:dense_channel_modem', 1, ("AWA", "RQR", "ANA"),
            {"A": "endernet:ender_alloy_ingot", "W": "endernet:ender_wave_emitter",
             "R": "endernet:remote_channel_modem", "Q": "endernet:quantum_lattice",
             "N": "endernet:nanite_capsule"}, kind="assembly"),
    # -- T4 量子算力集群 --
    _shaped('quantum_cluster_core_assemble', 'endernet:quantum_cluster_core', 1, ("QPQ", "NEN", "PMP"),
            {"Q": "endernet:quantum_lattice", "P": "endernet:processing_core",
             "N": "endernet:nanite_capsule", "E": "endernet:singularity_embryo",
             "M": "endernet:subspace_casing"}, kind="assembly"),
    _shaped('quantum_memory_unit_assemble', 'endernet:quantum_memory_unit', 1, ("ACA", "CQM", "APA"),
            {"A": "endernet:ender_alloy_ingot", "C": "endernet:charged_resonance_crystal",
             "M": "endernet:memory_256k", "Q": "endernet:quantum_lattice",
             "P": "endernet:processing_core"}, kind="assembly"),
    _shaped('quantum_parallel_unit_assemble', 'endernet:quantum_parallel_unit', 1, ("AXA", "UQU", "APA"),
            {"A": "endernet:ender_alloy_ingot", "X": "endernet:resonance_matrix",
             "U": "endernet:parallel_processor", "Q": "endernet:quantum_lattice",
             "P": "endernet:processing_core"}, kind="assembly"),
    _shaped('entangled_memory_unit_assemble', 'endernet:entangled_memory_unit', 1, ("HQH", "UNU", "HPH"),
            {"Q": "endernet:quantum_lattice", "H": "endernet:hyper_mass_core",
             "U": "endernet:quantum_memory_unit", "N": "endernet:nanite_capsule",
             "P": "endernet:processing_core"}, kind="assembly"),
    _shaped('entangled_parallel_unit_assemble', 'endernet:entangled_parallel_unit', 1, ("HQH", "UNU", "NPN"),
            {"Q": "endernet:quantum_lattice", "H": "endernet:hyper_mass_core",
             "U": "endernet:quantum_parallel_unit", "N": "endernet:nanite_capsule",
             "P": "endernet:processing_core"}, kind="assembly"),
    # -- T4 纳米装配矩阵 --
    _shaped('nano_matrix_core_assemble', 'endernet:nano_matrix_core', 1, ("NWN", "AEA", "NMN"),
            {"N": "endernet:nanite_capsule", "W": "endernet:ender_wave_emitter",
             "A": "endernet:assembly_chamber", "E": "endernet:singularity_embryo",
             "M": "endernet:subspace_casing"}, kind="assembly"),
    _shaped('holographic_pattern_vault_assemble', 'endernet:holographic_pattern_vault', 1, ("GHG", "TFK", "NTN"),
            {"H": "endernet:holographic_prism", "G": "endernet:quantum_glass",
             "K": "minecraft:shulker_shell", "F": "endernet:ender_alloy_frame",
             "T": "endernet:bus_template_io", "N": "endernet:nanite_capsule"}, kind="assembly"),
    _shaped('nanite_swarm_core_assemble', 'endernet:nanite_swarm_core', 1, ("NCN", "IFI", "PXN"),
            {"N": "endernet:nanite_capsule", "C": "endernet:charged_resonance_crystal",
             "I": "endernet:interface_core", "F": "endernet:ender_alloy_frame",
             "P": "endernet:processing_core", "X": "endernet:resonance_matrix"}, kind="assembly"),
    _shaped('hyper_nanite_core_assemble', 'endernet:hyper_nanite_core', 1, ("NQN", "CWC", "NPN"),
            {"N": "endernet:nanite_capsule", "Q": "endernet:quantum_lattice",
             "C": "endernet:nanite_swarm_core", "W": "endernet:ender_wave_emitter",
             "P": "endernet:processing_core"}, kind="assembly"),
    _shaped('molecular_overclock_unit_assemble', 'endernet:molecular_overclock_unit', 1, ("SPS", "NFN", "SQS"),
            {"S": "endernet:resonance_stabilizer_crystal", "P": "endernet:processing_core",
             "N": "endernet:nanite_capsule", "F": "endernet:ender_alloy_frame",
             "Q": "endernet:quantum_lattice"}, kind="assembly"),
    # -- T4 物质奇点稳定器 --
    _shaped('singularity_stabilizer_core_assemble', 'endernet:singularity_stabilizer_core', 1, ("HQH", "KEK", "HMH"),
            {"H": "endernet:hyper_mass_core", "Q": "endernet:quantum_lattice",
             "K": "minecraft:shulker_shell", "E": "endernet:singularity_embryo",
             "M": "endernet:subspace_casing"}, kind="assembly"),
    _shaped('singularity_matter_port_assemble', 'endernet:singularity_matter_port', 1, ("AHA", "IFI", "NQN"),
            {"A": "endernet:ender_alloy_ingot", "H": "endernet:hyper_mass_core",
             "I": "endernet:interface_core", "F": "endernet:ender_alloy_frame",
             "N": "endernet:nanite_capsule", "Q": "endernet:quantum_lattice"}, kind="assembly"),
    _shaped('gravity_containment_ring_assemble', 'endernet:gravity_containment_ring', 2, ("ASA", "NFN", "AHA"),
            {"A": "endernet:ender_alloy_ingot", "S": "endernet:resonance_stabilizer_crystal",
             "N": "endernet:nanite_capsule", "F": "endernet:ender_alloy_frame",
             "H": "endernet:hyper_mass_core"}, kind="assembly"),
    # -- T4 谐振工业加工矩阵 --
    _shaped('industrial_matrix_core_assemble', 'endernet:industrial_matrix_core', 1, ("NPN", "CEC", "NMN"),
            {"N": "endernet:nanite_capsule", "P": "endernet:processing_core",
             "C": "endernet:resonance_hot_press", "E": "endernet:singularity_embryo",
             "M": "endernet:subspace_casing"}, kind="assembly"),
    _shaped('proc_inscriber_core_assemble', 'endernet:proc_inscriber_core', 1, ("ASA", "MFM", "ANA"),
            {"A": "endernet:ender_alloy_ingot", "S": "endernet:resonance_stabilizer_crystal",
             "M": "endernet:resonance_inscriber", "F": "endernet:ender_alloy_frame",
             "N": "endernet:nanite_capsule"}, kind="assembly"),
    _shaped('proc_charger_core_assemble', 'endernet:proc_charger_core', 1, ("ASA", "MFM", "ANA"),
            {"A": "endernet:ender_alloy_ingot", "S": "endernet:resonance_stabilizer_crystal",
             "M": "endernet:resonance_charger", "F": "endernet:ender_alloy_frame",
             "N": "endernet:nanite_capsule"}, kind="assembly"),
    _shaped('proc_infuser_core_assemble', 'endernet:proc_infuser_core', 1, ("ASA", "MFM", "ANA"),
            {"A": "endernet:ender_alloy_ingot", "S": "endernet:resonance_stabilizer_crystal",
             "M": "endernet:ender_infuser", "F": "endernet:ender_alloy_frame",
             "N": "endernet:nanite_capsule"}, kind="assembly"),
    _shaped('proc_hot_press_core_assemble', 'endernet:proc_hot_press_core', 1, ("ASA", "MFM", "ANA"),
            {"A": "endernet:ender_alloy_ingot", "S": "endernet:resonance_stabilizer_crystal",
             "M": "endernet:resonance_hot_press", "F": "endernet:ender_alloy_frame",
             "N": "endernet:nanite_capsule"}, kind="assembly"),
    _shaped('proc_fabricator_core_assemble', 'endernet:proc_fabricator_core', 1, ("ASA", "MFM", "ANA"),
            {"A": "endernet:ender_alloy_ingot", "S": "endernet:resonance_stabilizer_crystal",
             "M": "endernet:resonance_medium_fabricator", "F": "endernet:ender_alloy_frame",
             "N": "endernet:nanite_capsule"}, kind="assembly"),
    # -- T4 亚空间区块锚定塔 --
    _shaped('chunk_anchor_core_assemble', 'endernet:chunk_anchor_core', 1, ("SWS", "QEQ", "SMS"),
            {"S": "endernet:resonance_stabilizer_crystal", "W": "endernet:ender_wave_emitter",
             "Q": "endernet:quantum_lattice", "E": "endernet:singularity_embryo",
             "M": "endernet:subspace_casing"}, kind="assembly"),
    _shaped('anchor_coil_block_assemble', 'endernet:anchor_coil_block', 1, ("ASA", "WFW", "ACA"),
            {"A": "endernet:ender_alloy_ingot", "S": "endernet:resonance_stabilizer_crystal",
             "W": "endernet:ender_wave_emitter", "F": "endernet:ender_alloy_frame",
             "C": "endernet:charged_resonance_crystal"}, kind="assembly"),
    _shaped('anchor_spire_cap_assemble', 'endernet:anchor_spire_cap', 1, (" H ", "SQS", "AFA"),
            {"H": "endernet:holographic_prism", "S": "endernet:resonance_stabilizer_crystal",
             "Q": "endernet:quantum_lattice", "A": "endernet:ender_alloy_ingot",
             "F": "endernet:ender_alloy_frame"}, kind="assembly"),
)
