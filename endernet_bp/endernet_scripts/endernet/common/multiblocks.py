# coding=utf-8
"""T4 多方块结构组件方块声明表（外观、创造模式分组与方块提示）。

按多方块归属划分 8 组（与 `endernet_bp/netease_group/endernet_group_config.json` 对应），
供 `scripts/gen_blocks.py` 与 `endernet_tests/test_assets.py` 作为单一事实来源读取。
"""


class MultiblockBlockSpec(object):
    __slots__ = (
        "id",
        "label",
        "tip",
        "group",
        "render_method",
        "sound",
        "destroy_seconds",
        "light_dampening",
        "cull_same_layer",
    )

    def __init__(
        self,
        name,
        label,
        tip,
        group,
        render_method="opaque",
        sound="stone",
        destroy_seconds=2.0,
        light_dampening=None,
        cull_same_layer=False,
    ):
        self.id = "endernet:" + name
        self.label = label
        self.tip = tip
        self.group = group
        self.render_method = render_method
        self.sound = sound
        self.destroy_seconds = destroy_seconds
        self.light_dampening = light_dampening
        self.cull_same_layer = bool(cull_same_layer)


#: 创造模式折叠分组定义：(分组键后缀, 中文分组名, 组图标短名)
MULTIBLOCK_GROUPS = (
    ("endernet_mb_common", u"多方块通用建材", "ender_alloy_frame"),
    ("endernet_mb_backbone", u"终界骨干中枢组件", "backbone_matrix_core"),
    ("endernet_mb_quantum", u"量子算力集群组件", "quantum_cluster_core"),
    ("endernet_mb_nano", u"纳米装配矩阵组件", "nano_matrix_core"),
    ("endernet_mb_singularity", u"物质奇点稳定器组件", "singularity_stabilizer_core"),
    ("endernet_mb_reactor", u"终界熵能反应堆组件", "entropy_reactor_core"),
    ("endernet_mb_industrial", u"谐振工业加工矩阵组件", "industrial_matrix_core"),
    ("endernet_mb_anchor", u"亚空间区块锚定塔组件", "chunk_anchor_core"),
)


#: 37 个 T4 多方块整方块组件（信道接入面板属线缆面板形态，待后续面板建模阶段接入）
MULTIBLOCK_BLOCKS = (
    # -- 通用多方块建材与端口 (4) --
    MultiblockBlockSpec(
        "ender_alloy_frame",
        u"终界合金框架",
        u"强度较高， 大型多方块结构通用骨架方块。",
        "endernet_mb_common",
    ),
    MultiblockBlockSpec(
        "quantum_glass",
        u"量子约束玻璃",
        u"大型多方块结构的§f透明外壳§7，方便观察内部运行状态。",
        "endernet_mb_common",
        render_method="blend",
        sound="glass",
        destroy_seconds=1.2,
        light_dampening=0,
        cull_same_layer=True,
    ),
    MultiblockBlockSpec(
        "multiblock_network_port",
        u"多方块网络端口",
        u"嵌入多方块外壳，用§f光缆或基带§7把它接入§f终界网络§7。",
        "endernet_mb_common",
    ),
    MultiblockBlockSpec(
        "multiblock_io_port",
        u"多方块物流端口",
        u"嵌入多方块外壳，方便用§f漏斗或总线§7自动§f送入/取出§7物品。",
        "endernet_mb_common",
    ),
    # -- 终界骨干中枢组件 (5) --
    MultiblockBlockSpec(
        "backbone_matrix_core",
        u"骨干中枢核心",
        u"§f终界骨干中枢§7的核心，可作§f终极网络主控§7。\n§7也可构筑§f跨维度中继塔§7，延伸无线网络信号。",
        "endernet_mb_backbone",
    ),
    MultiblockBlockSpec(
        "baseband_coupling_port",
        u"基带耦合端口",
        u"嵌入终界骨干中枢，须§f紧贴网络基带§7放置。\n§7将基带带宽汇入骨干，供§f远程接入器§7调用。",
        "endernet_mb_backbone",
    ),
    MultiblockBlockSpec(
        "routing_accelerator_core",
        u"路由加速核",
        u"嵌入终界骨干中枢，用于§f强化无线信标§7。\n§7数量越多，§f信号覆盖越广§7，无线能耗也越低。",
        "endernet_mb_backbone",
    ),
    MultiblockBlockSpec(
        "remote_channel_modem",
        u"远程信道接入器",
        u"绑定终界骨干中枢后，可§f远程接入§7终界网络。\n§7最多可向骨干申请 §f32u§7 带宽。",
        "endernet_mb_backbone",
    ),
    MultiblockBlockSpec(
        "dense_channel_modem",
        u"致密远程信道接入器",
        u"绑定终界骨干中枢后，可§f远程接入§7终界网络。\n§7最多可向骨干申请 §f64u§7 带宽。",
        "endernet_mb_backbone",
    ),
    # -- 量子算力集群组件 (6) --
    MultiblockBlockSpec(
        "quantum_cluster_core",
        u"算力集群核心",
        u"§f量子算力集群§7的控制核心（5×5×5 大型结构）。\n§7为终界网络提供海量§f合成缓存§7与§f并行算力§7。",
        "endernet_mb_quantum",
    ),
    MultiblockBlockSpec(
        "quantum_memory_unit",
        u"量子缓存单元",
        u"嵌入量子算力集群，每块提供 §f4 MB§7 合成缓存。\n§7可轻松承载大型复杂的§f自动合成订单§7。",
        "endernet_mb_quantum",
    ),
    MultiblockBlockSpec(
        "quantum_parallel_unit",
        u"量子并行单元",
        u"嵌入量子算力集群，每块增加 §f16 路并行算力§7。\n§7让自动合成得以多线程同步推进。",
        "endernet_mb_quantum",
    ),
    MultiblockBlockSpec(
        "quantum_coupler",
        u"量子耦合器",
        u"嵌入量子算力集群，相邻缓存或并行单元\n§7效能额外提升 §f+25%§7。",
        "endernet_mb_quantum",
    ),
    MultiblockBlockSpec(
        "entangled_memory_unit",
        u"纠缠缓存单元",
        u"高阶量子缓存块，每块提供 §f32 MB§7 合成缓存。\n§7嵌入量子算力集群，支撑超大型§f自动合成§7。",
        "endernet_mb_quantum",
    ),
    MultiblockBlockSpec(
        "entangled_parallel_unit",
        u"纠缠并行单元",
        u"高阶量子并行块，每块增加 §f64 路并行算力§7。\n§7嵌入量子算力集群，大幅加速§f自动合成§7。",
        "endernet_mb_quantum",
    ),
    # -- 纳米装配矩阵组件 (5) --
    MultiblockBlockSpec(
        "nano_matrix_core",
        u"装配矩阵核心",
        u"§f纳米装配矩阵§7的控制核心（5×5×5 大型结构）。\n§7集中收纳海量§f合成样板§7，极速执行§f自动合成§7。",
        "endernet_mb_nano",
    ),
    MultiblockBlockSpec(
        "holographic_pattern_vault",
        u"全息样板库块",
        u"嵌入纳米装配矩阵，每块扩容 §f36 个样板槽位§7。\n§7用于集中存放大量§f合成样板§7。",
        "endernet_mb_nano",
    ),
    MultiblockBlockSpec(
        "nanite_swarm_core",
        u"纳米蜂群核心",
        u"嵌入纳米装配矩阵，每块提供 §f8 路并发自动合成§7。",
        "endernet_mb_nano",
    ),
    MultiblockBlockSpec(
        "hyper_nanite_core",
        u"高阶纳米蜂群核心",
        u"嵌入纳米装配矩阵，每块提供 §f16 路并发自动合成§7。",
        "endernet_mb_nano",
    ),
    MultiblockBlockSpec(
        "molecular_overclock_unit",
        u"分子超频模块",
        u"嵌入纳米装配矩阵，解锁§f超频批量合成§7。\n§7同一配方单次最多瞬时合成 §f64 份§7。",
        "endernet_mb_nano",
    ),
    # -- 物质奇点稳定器组件 (4) --
    MultiblockBlockSpec(
        "singularity_stabilizer_core",
        u"奇点稳定器核心",
        u"§f物质奇点稳定器§7的控制核心。\n§7成型后可为终界网络提供§f无上限存储空间§7。",
        "endernet_mb_singularity",
    ),
    MultiblockBlockSpec(
        "singularity_matter_port",
        u"奇点物质端口",
        u"嵌入奇点稳定器，提升物质§f存取速率§7。\n§7每块每秒可高速读写 §f1,024 单位物§7。",
        "endernet_mb_singularity",
    ),
    MultiblockBlockSpec(
        "mass_intake_port",
        u"质量投料口",
        u"嵌入奇点稳定器，用于向奇点§f注入物质§7。\n§7投入方块、流体或§f质量块§7即可扩张存储上限。",
        "endernet_mb_singularity",
    ),
    MultiblockBlockSpec(
        "gravity_containment_ring",
        u"引力约束环",
        u"构筑奇点稳定器外环，用于§f约束奇点引力§7。\n§7外环成型后即可彻底解锁§f无上限存储§7。",
        "endernet_mb_singularity",
    ),
    # -- 终界熵能反应堆组件 (4) --
    MultiblockBlockSpec(
        "entropy_reactor_core",
        u"反应堆控制核",
        u"§f终界熵能反应堆§7的控制核心（5×6×5 大型结构）。\n§7大型发电与储能中枢，为终界网络§f强力供能§7。",
        "endernet_mb_reactor",
    ),
    MultiblockBlockSpec(
        "resonance_fuel_core",
        u"谐振燃耗核",
        u"反应堆的§f谐振燃耗核心§7。\n§7消耗§f烈焰粉、紫颂果§7或§f稳态结晶§7持续供能。",
        "endernet_mb_reactor",
    ),
    MultiblockBlockSpec(
        "entropy_annihilation_core",
        u"熵能湮灭核",
        u"反应堆的§f熵能湮灭核心§7。\n§7消耗§f质量块§7与§f末影粉§7，释放海量终界能量。",
        "endernet_mb_reactor",
    ),
    MultiblockBlockSpec(
        "resonance_capacitor_block",
        u"谐振电容块",
        u"反应堆的§f高能储能单元§7。\n§7每块可储存 §f500 万 EN§7 能量，保障网络不断电。",
        "endernet_mb_reactor",
    ),
    # -- 谐振工业加工矩阵组件 (6) --
    MultiblockBlockSpec(
        "industrial_matrix_core",
        u"加工矩阵核心",
        u"§f谐振工业加工矩阵§7的控制核心（5×5×5 大型结构）。\n§7集多种加工工艺于一体，§f高速批量制造§7材料。",
        "endernet_mb_industrial",
    ),
    MultiblockBlockSpec(
        "proc_inscriber_core",
        u"压印加工核心",
        u"嵌入加工矩阵，每块提供 §f16 路压印与封装§7。",
        "endernet_mb_industrial",
    ),
    MultiblockBlockSpec(
        "proc_charger_core",
        u"充能加工核心",
        u"嵌入加工矩阵，每块提供 §f16 路材料充能§7。",
        "endernet_mb_industrial",
    ),
    MultiblockBlockSpec(
        "proc_infuser_core",
        u"灌注加工核心",
        u"嵌入加工矩阵，每块提供 §f16 路末影灌注§7。",
        "endernet_mb_industrial",
    ),
    MultiblockBlockSpec(
        "proc_hot_press_core",
        u"热压加工核心",
        u"嵌入加工矩阵，每块提供 §f16 路烧结与压缩§7。",
        "endernet_mb_industrial",
    ),
    MultiblockBlockSpec(
        "proc_fabricator_core",
        u"介质封装核心",
        u"嵌入加工矩阵，每块提供 §f8 路介质封装§7。",
        "endernet_mb_industrial",
    ),
    # -- 亚空间区块锚定塔组件 (3) --
    MultiblockBlockSpec(
        "chunk_anchor_core",
        u"区块锚定核心",
        u"§f亚空间区块锚定塔§7的控制核心。\n§7即使身处远方，基地内的网络与机器仍可§f持续运转§7。",
        "endernet_mb_anchor",
    ),
    MultiblockBlockSpec(
        "anchor_coil_block",
        u"亚空间锚定线圈",
        u"搭在区块锚定塔中段，用于§f扩张常驻加载范围§7。\n§7塔身越高，常驻区域越广（§f4/9/16 区块§7）。",
        "endernet_mb_anchor",
    ),
    MultiblockBlockSpec(
        "anchor_spire_cap",
        u"空间稳态塔顶",
        u"安置于§f区块锚定塔顶端§7的信标尖顶。\n§7落成后锚定塔方可§f启动生效§7。",
        "endernet_mb_anchor",
    ),
)
