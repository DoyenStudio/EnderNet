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
    ):
        self.id = "endernet:" + name
        self.label = label
        self.tip = tip
        self.group = group
        self.render_method = render_method
        self.sound = sound
        self.destroy_seconds = destroy_seconds
        self.light_dampening = light_dampening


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
        u"T4 多方块通用结构骨架",
        "endernet_mb_common",
    ),
    MultiblockBlockSpec(
        "quantum_glass",
        u"量子约束玻璃",
        u"T4 多方块透明观察窗与约束屏障",
        "endernet_mb_common",
        render_method="blend",
        sound="glass",
        destroy_seconds=1.2,
        light_dampening=0,
    ),
    MultiblockBlockSpec(
        "multiblock_network_port",
        u"多方块网络端口",
        u"嵌入 T4 多方块外壳接入终界网络",
        "endernet_mb_common",
    ),
    MultiblockBlockSpec(
        "multiblock_io_port",
        u"多方块物流端口",
        u"供多方块对接漏斗与总线输入输出",
        "endernet_mb_common",
    ),
    # -- 终界骨干中枢组件 (5) --
    MultiblockBlockSpec(
        "backbone_matrix_core",
        u"骨干中枢核心",
        u"终界骨干中枢核心：4 级唯一主控 / 跨维中继",
        "endernet_mb_backbone",
    ),
    MultiblockBlockSpec(
        "baseband_coupling_port",
        u"基带耦合端口",
        u"贴靠基带核心汲取频道汇入宏域频道池",
        "endernet_mb_backbone",
    ),
    MultiblockBlockSpec(
        "routing_accelerator_core",
        u"路由加速核",
        u"骨干中枢内置加速核，降低同维无线调制损耗",
        "endernet_mb_backbone",
    ),
    MultiblockBlockSpec(
        "remote_channel_modem",
        u"远程信道接入器",
        u"标准终界光猫：动态从宏域池申领最多 32u",
        "endernet_mb_backbone",
    ),
    MultiblockBlockSpec(
        "dense_channel_modem",
        u"致密远程信道接入器",
        u"致密终界光猫：动态从宏域池申领最多 64u",
        "endernet_mb_backbone",
    ),
    # -- 量子算力集群组件 (6) --
    MultiblockBlockSpec(
        "quantum_cluster_core",
        u"算力集群核心",
        u"量子算力集群核心：5×5×5 四塔超算大脑",
        "endernet_mb_quantum",
    ),
    MultiblockBlockSpec(
        "quantum_memory_unit",
        u"量子缓存单元",
        u"单块提供 4 MB 自动合成订单运行内存",
        "endernet_mb_quantum",
    ),
    MultiblockBlockSpec(
        "quantum_parallel_unit",
        u"量子并行单元",
        u"单块提供 16 个低功耗并行处理槽位",
        "endernet_mb_quantum",
    ),
    MultiblockBlockSpec(
        "quantum_coupler",
        u"量子耦合器",
        u"每与相邻缓存/并行单元贴面提供 +25% 协同加成",
        "endernet_mb_quantum",
    ),
    MultiblockBlockSpec(
        "entangled_memory_unit",
        u"纠缠缓存单元",
        u"高配算力刀片：单块提供 32 MB 订单内存",
        "endernet_mb_quantum",
    ),
    MultiblockBlockSpec(
        "entangled_parallel_unit",
        u"纠缠并行单元",
        u"高配算力刀片：单块提供 64 个并行处理槽位",
        "endernet_mb_quantum",
    ),
    # -- 纳米装配矩阵组件 (5) --
    MultiblockBlockSpec(
        "nano_matrix_core",
        u"装配矩阵核心",
        u"纳米装配矩阵核心：5×5×5 十字龙门装配中枢",
        "endernet_mb_nano",
    ),
    MultiblockBlockSpec(
        "holographic_pattern_vault",
        u"全息样板库块",
        u"单块提供 36 个统一可检索合成样板槽",
        "endernet_mb_nano",
    ),
    MultiblockBlockSpec(
        "nanite_swarm_core",
        u"纳米蜂群核心",
        u"单块提供 8 路并发分子装配通道",
        "endernet_mb_nano",
    ),
    MultiblockBlockSpec(
        "hyper_nanite_core",
        u"高阶纳米蜂群核心",
        u"高配纳米核：单块提供 16 路超高速并发装配通道",
        "endernet_mb_nano",
    ),
    MultiblockBlockSpec(
        "molecular_overclock_unit",
        u"分子超频模块",
        u"解锁同配方 64× 单 tick 原子批处理",
        "endernet_mb_nano",
    ),
    # -- 物质奇点稳定器组件 (4) --
    MultiblockBlockSpec(
        "singularity_stabilizer_core",
        u"奇点稳定器核心",
        u"G7 终局中央存储核心：戴森球镂空奇点笼",
        "endernet_mb_singularity",
    ),
    MultiblockBlockSpec(
        "singularity_matter_port",
        u"奇点物质端口",
        u"单口提供 1,024 单位物/s 奇点并发读写吞吐",
        "endernet_mb_singularity",
    ),
    MultiblockBlockSpec(
        "mass_intake_port",
        u"质量投料口",
        u"向奇点喂养废弃方块、流体与致密质量块",
        "endernet_mb_singularity",
    ),
    MultiblockBlockSpec(
        "gravity_containment_ring",
        u"引力约束环",
        u"戴森球外环约束块：提升奇点视界等级至无上限",
        "endernet_mb_singularity",
    ),
    # -- 终界熵能反应堆组件 (4) --
    MultiblockBlockSpec(
        "entropy_reactor_core",
        u"反应堆控制核",
        u"5×6×5 玻璃包环反应堆主控：自给终局电源",
        "endernet_mb_reactor",
    ),
    MultiblockBlockSpec(
        "resonance_fuel_core",
        u"谐振燃耗核",
        u"模式 A 发电核：燃耗烈焰粉/紫颂果/稳态结晶",
        "endernet_mb_reactor",
    ),
    MultiblockBlockSpec(
        "entropy_annihilation_core",
        u"熵能湮灭核",
        u"模式 B 终局核：吞入质量块与末影粉质能发电",
        "endernet_mb_reactor",
    ),
    MultiblockBlockSpec(
        "resonance_capacitor_block",
        u"谐振电容块",
        u"单块提供 5,000,000 EN 网络级超大能量缓存",
        "endernet_mb_reactor",
    ),
    # -- 谐振工业加工矩阵组件 (6) --
    MultiblockBlockSpec(
        "industrial_matrix_core",
        u"加工矩阵核心",
        u"5×5×5 十字精密加工转塔主控",
        "endernet_mb_industrial",
    ),
    MultiblockBlockSpec(
        "proc_inscriber_core",
        u"压印加工核心",
        u"加工矩阵内提供高并发粉碎、压印与芯片封装",
        "endernet_mb_industrial",
    ),
    MultiblockBlockSpec(
        "proc_charger_core",
        u"充能加工核心",
        u"加工矩阵内提供高并发晶体充能",
        "endernet_mb_industrial",
    ),
    MultiblockBlockSpec(
        "proc_infuser_core",
        u"灌注加工核心",
        u"加工矩阵内提供高并发末影灌注与紫水晶催化",
        "endernet_mb_industrial",
    ),
    MultiblockBlockSpec(
        "proc_hot_press_core",
        u"热压加工核心",
        u"加工矩阵内提供高并发烧结与质量压缩",
        "endernet_mb_industrial",
    ),
    MultiblockBlockSpec(
        "proc_fabricator_core",
        u"介质封装核心",
        u"加工矩阵内提供高并发高阶存储介质封装",
        "endernet_mb_industrial",
    ),
    # -- 亚空间区块锚定塔组件 (3) --
    MultiblockBlockSpec(
        "chunk_anchor_core",
        u"区块锚定核心",
        u"亚空间区块锚定塔核心：常驻加载骨干与远端区块",
        "endernet_mb_anchor",
    ),
    MultiblockBlockSpec(
        "anchor_coil_block",
        u"亚空间锚定线圈",
        u"按塔高扩展常驻区块配额（4 / 9 / 16 区块）",
        "endernet_mb_anchor",
    ),
    MultiblockBlockSpec(
        "anchor_spire_cap",
        u"空间稳态塔顶",
        u"锚定塔顶部信标，维持跨区块量子相位锁定",
        "endernet_mb_anchor",
    ),
)
