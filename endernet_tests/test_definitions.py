# coding=utf-8
"""01-03 验收：设备、介质与连接定义表逐项对应 blocks.md / items.md。

重点验证两件事：
1. 数值确实与文档一致（逐条核对，而不是「有个表就行」）。
2. 未定玩法没有被悄悄定案——`assert_no_silent_unresolved()` 真的会拦下。
"""

import unittest

import testsupport  # noqa: F401  设置 sys.path

from endernet.common.definitions import (
    CABLES,
    CATEGORY_ASSEMBLY,
    CATEGORY_CABLE,
    CATEGORY_MEMORY,
    DYNAMIC_SUPPLY,
    DEVICE_CATEGORIES,
    DEVICE_PASSTHROUGH_QUARTERS,
    FORM_BLOCK,
    FORM_PART,
    ITEM_TOOLS,
    MATERIAL_ITEMS,
    PART_KIND_TUNNEL,
    TERMINAL_PARTS,
    TUNNEL_CAPACITY_QUARTERS,
    TUNNEL_PARTS,
    WIRELESS_MAX_DISTANCE,
    wireless_distance_units,
    TERMINAL_SCREENS,
    TOOLS,
    ToolSpec,
    BandwidthSpec,
    CAP_ITEM_PORT,
    CAP_PATTERN_PROVIDER,
    CAP_STORAGE_PROVIDER,
    CAP_TERMINAL_ENDPOINT,
    CATEGORY_BASEBAND,
    CATEGORY_BUS,
    CATEGORY_CONTROLLER,
    CATEGORY_ENERGY_INPUT,
    CATEGORY_PROCESSOR,
    CATEGORY_PROCESSOR_CONNECTOR,
    CATEGORY_STORAGE,
    CATEGORY_TERMINAL,
    DEVICES,
    DefinitionSet,
    DeviceDefinition,
    EnergySpec,
    ITEM_MEDIUMS,
    ITEM_MEMORIES,
    ITEM_TEMPLATES,
    MEDIUMS,
    MEMORIES,
    MemorySpec,
    PATTERN_MODES,
    PATTERN_TEMPLATES,
    PER_DISK_ENERGY,
    PER_MEMORY_ENERGY,
    UNCONFIGURED,
    Value,
    ConnectionRules,
    TemplateSpec,
    devices_for_mode,
)

#: blocks.md 中「网络控制器」分组下的全部方块
DOCUMENTED_CONTROLLERS = {
    "endernet:dos_network_controller",
    "endernet:tiny_network_controller",
    "endernet:ender_network_controller",
}

#: blocks.md 列出的全部网络设备方块。
DOCUMENTED_BLOCKS = {
    "endernet:transcriber",
    "endernet:storage_transfer",
    "endernet:dos_network_controller",
    "endernet:tiny_network_controller",
    "endernet:network_baseband_8",
    "endernet:network_baseband_16",
    "endernet:network_baseband_32",
    "endernet:bus_item_io",
    "endernet:bus_fluid_io",
    "endernet:bus_item_output",
    "endernet:bus_fluid_output",
    "endernet:bus_item_input",
    "endernet:bus_fluid_input",
    "endernet:bus_template_io",
    "endernet:storage_driver",
    "endernet:common_terminal",
    "endernet:crafting_terminal",
    "endernet:template_terminal",
    "endernet:factory_terminal",
    "endernet:parallel_processor_connector",
    "endernet:parallel_processor",
    "endernet:memory_slot",
    "endernet:assembly_chamber",
    "endernet:energy_input_interface",
    "endernet:resonance_generator",
    "endernet:ender_network_controller",
    # 2026-11-18 作者定：生产机器全部允许接网
    "endernet:resonance_charger",
    "endernet:resonance_inscriber",
    # 2026-11-19 配方改革：末影灌注器（烧末影粉，不耗 EN）
    "endernet:ender_infuser",
    # 2026-12-01 存储改革：硬盘装配机（G4–G6 硬盘精密装配，64 EN/t，2 级）与谐振压缩烧结机（64 EN/t，2 级）
    "endernet:resonance_medium_fabricator",
    "endernet:resonance_hot_press",
    "endernet:creative_energy_source",
    "endernet:wireless_connector",
}


class TestUnconfiguredSentinel(unittest.TestCase):
    """UNCONFIGURED 必须与 0 严格区分。"""

    def test_not_equal_to_zero(self):
        self.assertIsNot(UNCONFIGURED, 0)
        self.assertNotEqual(UNCONFIGURED, 0)

    def test_truthiness_raises(self):
        """禁止 `if spec.energy:` 这类写法把缺项当成免费。"""
        with self.assertRaises(TypeError):
            bool(UNCONFIGURED)


class TestValueDiscipline(unittest.TestCase):
    """未定数值的三种状态必须可区分。"""

    def test_concrete_value_is_settled(self):
        self.assertTrue(Value(4).is_settled())

    def test_unconfigured_value_is_not_settled(self):
        self.assertFalse(Value(UNCONFIGURED).is_settled())
        self.assertFalse(Value(UNCONFIGURED).is_configured())

    def test_marked_test_value_is_not_settled(self):
        """带未定标签的就是未定案，哪怕它是测试替身。"""
        test_value = Value(30, unresolved="R08", is_test_value=True)
        self.assertFalse(test_value.is_settled())

    def test_silent_resolution_detected(self):
        """带未定标签、却不是测试值的条目会被点名。"""
        defs = DefinitionSet(
            devices=DEVICES,
            config={"rf_per_en": Value(4, unresolved="R08", is_test_value=False)},
        )
        with self.assertRaises(AssertionError):
            defs.assert_no_silent_unresolved()

    def test_marked_test_config_passes_guard(self):
        defs = DefinitionSet(
            devices=DEVICES,
            config={"rf_per_en": Value(4, unresolved="R08", is_test_value=True)},
        )
        defs.assert_no_silent_unresolved()

    def test_default_definition_set_passes_guard(self):
        """当前定义表不得包含任何悄悄定案的玩法数值。"""
        DefinitionSet().assert_no_silent_unresolved()


class TestDeviceCoverage(unittest.TestCase):
    """23 个方块逐项对应，不多不少。"""

    def setUp(self):
        self.defs = DefinitionSet()

    def test_all_documented_blocks_present(self):
        self.assertEqual(set(self.defs.devices.keys()), DOCUMENTED_BLOCKS)

    def test_no_duplicate_ids(self):
        self.assertEqual(len(DEVICES), len(set(d.id for d in DEVICES)))

    def test_no_duplicate_medium_ids(self):
        self.assertEqual(len(MEDIUMS), len(set(m.id for m in MEDIUMS)))


class TestControllerTypeSet(unittest.TestCase):
    """控制器按显式分类计数，不按名称猜测。"""

    def test_controller_ids_match_document(self):
        self.assertEqual(DefinitionSet().controller_ids, DOCUMENTED_CONTROLLERS)

    def test_is_controller(self):
        defs = DefinitionSet()
        self.assertTrue(defs.is_controller("endernet:tiny_network_controller"))
        self.assertTrue(defs.is_controller("endernet:dos_network_controller"))
        self.assertFalse(defs.is_controller("endernet:network_baseband_8"))

    def test_new_controller_type_joins_group_automatically(self):
        """新增一个分类为 controller 的类型，自动参与分组计数校验。"""
        extra = type(DEVICES[0])(
            "endernet:test_endpoint",
            "测试控制器",
            CATEGORY_CONTROLLER,
            controller_tier=4,
        )
        defs = DefinitionSet(devices=DEVICES + (extra,))
        self.assertIn("endernet:test_endpoint", defs.controller_ids)
        self.assertEqual(len(defs.controller_ids), 4)

    def test_name_containing_controller_but_wrong_category_is_not_a_controller(self):
        """名字里有 controller 但分类不对，不得被算作控制器。"""
        impostor = type(DEVICES[0])(
            "endernet:not_a_controller_block",
            "冒名方块",
            CATEGORY_BASEBAND,
        )
        defs = DefinitionSet(devices=(impostor,))
        self.assertEqual(defs.controller_ids, frozenset())


class TestBandwidthNumbers(unittest.TestCase):
    """带宽数值逐条对应 blocks.md，以四分之一 u 整数记账。"""

    def setUp(self):
        self.defs = DefinitionSet()

    def demand(self, device_id, disks=0, memories=0):
        return self.defs.get(device_id).bandwidth.demand_quarters(disks, memories)

    def test_basebands_hold_8_16_32_units(self):
        self.assertEqual(self.defs.get("endernet:network_baseband_8").notes.count("8u"), 1)
        self.assertEqual(self.defs.get("endernet:network_baseband_16").notes.count("16u"), 1)
        self.assertEqual(self.defs.get("endernet:network_baseband_32").notes.count("32u"), 1)

    def test_bus_and_terminal_demand_one_unit(self):
        for device_id in (
            "endernet:bus_item_io",
            "endernet:bus_fluid_io",
            "endernet:bus_item_output",
            "endernet:bus_item_input",
            "endernet:bus_template_io",
            "endernet:common_terminal",
            "endernet:crafting_terminal",
            "endernet:template_terminal",
            "endernet:factory_terminal",
            "endernet:assembly_chamber",
        ):
            self.assertEqual(self.demand(device_id), 4, device_id)

    def test_parallel_processor_demands_four_units(self):
        self.assertEqual(self.demand("endernet:parallel_processor"), 16)

    def test_memory_slot_demands_two_units(self):
        self.assertEqual(self.demand("endernet:memory_slot"), 8)

    def test_energy_input_does_not_use_bandwidth(self):
        self.assertEqual(self.demand("endernet:energy_input_interface"), 0)

    def test_creative_energy_source_does_not_use_bandwidth(self):
        """blocks.md：不占用带宽。0 是**已定案**的 0，不是缺项。"""
        self.assertEqual(self.demand("endernet:creative_energy_source"), 0)
        self.assertTrue(
            self.defs.get("endernet:creative_energy_source").bandwidth.base_quarters
            is not UNCONFIGURED
        )

    def test_storage_driver_bandwidth_is_disk_count_quarters(self):
        """(硬盘个数/4)u 精确等于「每盘 1 个四分之一 u」，无需取整。"""
        self.assertEqual(self.demand("endernet:storage_driver", disks=0), 0)
        self.assertEqual(self.demand("endernet:storage_driver", disks=1), 1)
        self.assertEqual(self.demand("endernet:storage_driver", disks=4), 4)
        self.assertEqual(self.demand("endernet:storage_driver", disks=4), 4 * 1)

    def test_storage_driver_four_disks_equals_one_unit(self):
        self.assertEqual(self.demand("endernet:storage_driver", disks=4), 4)

    def test_unlisted_bandwidth_is_unconfigured_not_zero(self):
        """控制器的带宽 blocks.md 未列，必须是缺项而不是 0。"""
        for device_id in (
            "endernet:dos_network_controller",
            "endernet:tiny_network_controller",
        ):
            self.assertIs(self.demand(device_id), UNCONFIGURED, device_id)

    def test_processor_connector_does_not_charge_bandwidth(self):
        """处理器组整组按一台处理器的 4u 计入连接器所在线路（2026-11-09 作者定案），连接器自己
        不另占；以前写成未配置，准入永远「带宽状态未知」，连接器一直离线。"""
        self.assertEqual(self.demand("endernet:parallel_processor_connector"), 0)


class TestEnergyNumbers(unittest.TestCase):
    """能耗数值逐条对应 blocks.md。"""

    def setUp(self):
        self.defs = DefinitionSet()

    def energy(self, device_id, state="idle", units=0):
        return self.defs.get(device_id).energy.value_for_state(state, units)

    def test_controllers(self):
        self.assertEqual(self.energy("endernet:dos_network_controller"), 4)

    def test_tiny_controller_energy_follows_bandwidth(self):
        spec = self.defs.get("endernet:tiny_network_controller").energy
        self.assertTrue(spec.follows_bandwidth)

    def test_buses_that_document_energy(self):
        for device_id in (
            "endernet:bus_item_output",
            "endernet:bus_fluid_output",
            "endernet:bus_item_input",
            "endernet:bus_fluid_input",
            "endernet:bus_template_io",
        ):
            self.assertEqual(self.energy(device_id), 4, device_id)

    def test_terminals_draw_four(self):
        for device_id in (
            "endernet:common_terminal",
            "endernet:crafting_terminal",
            "endernet:template_terminal",
            "endernet:factory_terminal",
        ):
            self.assertEqual(self.energy(device_id), 4, device_id)

    def test_parallel_processor_idle_and_work(self):
        self.assertEqual(self.energy("endernet:parallel_processor", "idle"), 1)
        self.assertEqual(self.energy("endernet:parallel_processor", "work"), 32)

    def test_assemble_chamber_idle_and_work(self):
        self.assertEqual(self.energy("endernet:assembly_chamber", "idle"), 1)
        self.assertEqual(self.energy("endernet:assembly_chamber", "work"), 8)

    def test_storage_driver_scales_with_disk_count(self):
        self.assertEqual(self.energy("endernet:storage_driver", units=0), 0)
        self.assertEqual(self.energy("endernet:storage_driver", units=1), 1)
        self.assertEqual(self.energy("endernet:storage_driver", units=4), 4)

    def test_memory_slot_scales_with_memory_count(self):
        self.assertEqual(self.energy("endernet:memory_slot", units=0), 0)
        self.assertEqual(self.energy("endernet:memory_slot", units=2), 16)

    def test_per_unit_rules_are_recorded(self):
        self.assertEqual(PER_DISK_ENERGY.value, 1)
        self.assertEqual(PER_MEMORY_ENERGY.value, 8)

    def test_buses_without_documented_energy_are_unconfigured(self):
        """blocks.md 只给了带宽没给耗能的接口，必须是缺项而不是免费。"""
        for device_id in ("endernet:bus_item_io", "endernet:bus_fluid_io"):
            self.assertIs(self.energy(device_id), UNCONFIGURED, device_id)

    def test_energy_input_interface_energy_unconfigured(self):
        """「不占带宽」不等于耗能为零，blocks.md 未列即缺项。"""
        self.assertIs(self.energy("endernet:energy_input_interface"), UNCONFIGURED)

    def test_creative_energy_source_energy_unconfigured(self):
        """blocks.md 只写了它**提供**多少，没写它**消耗**多少——那是缺项。"""
        self.assertIs(self.energy("endernet:creative_energy_source"), UNCONFIGURED)


class TestSupplyNumbers(unittest.TestCase):
    """供能数值逐条对应 blocks.md。

    **供能与耗能分开测**：`TestEnergyNumbers` 管「花多少」，这里管「给多少」。
    合成一个字段的话，「能耗未知」与「供能未知」就分不开了。
    """

    def setUp(self):
        self.defs = DefinitionSet()

    def test_creative_source_supplies_the_documented_rate(self):
        """blocks.md：为网络提供 2147483647 EN/t。这是定案值，不是替身。"""
        definition = self.defs.get("endernet:creative_energy_source")
        self.assertTrue(definition.supplies())
        self.assertEqual(definition.supply_rate(), 2147483647)
        self.assertTrue(definition.supply.is_settled())

    def test_energy_input_interface_supplies_but_rate_is_undecided(self):
        """它供能，但 FE→EN 的折算比例属 R08——**不能省略成「不供能」**。

        写成 `None` 会被读成「它不供能」，于是只接了能源接入口的网络会报
        「确认没电」，而正确答案是「供能速率未定」。两者对用户是两句完全不同
        的话，因此这里必须留着一个**带标记**的未定值。
        """
        definition = self.defs.get("endernet:energy_input_interface")
        self.assertTrue(definition.supplies())
        self.assertIs(definition.supply_rate(), UNCONFIGURED)
        self.assertEqual(definition.supply.unresolved, "R08")
        self.assertTrue(definition.supply.is_test_value)
        self.assertFalse(definition.supply.is_settled())

    def test_ordinary_devices_do_not_supply(self):
        """不供能是**结构性事实**，不是缺项：`supplies()` 假、`supply_rate()` None。"""
        for device_id in (
            "endernet:network_baseband_8",
            "endernet:storage_driver",
            "endernet:common_terminal",
            "endernet:dos_network_controller",
        ):
            definition = self.defs.get(device_id)
            self.assertFalse(definition.supplies(), device_id)
            self.assertIsNone(definition.supply_rate(), device_id)

    def test_supply_is_registered_in_iter_values(self):
        """**新字段必须真的进 `iter_values()`**，否则守卫覆盖不到它。

        这条是防「加了字段忘了登记」：那样一个「带未定标签却不是测试值」的
        供能速率会**恰好**落在 `assert_no_silent_unresolved()` 的范围之外，
        而那正是这个守卫存在的唯一理由。
        """
        paths = dict(self.defs.iter_values())
        self.assertIn("endernet:creative_energy_source.supply", paths)
        self.assertIn("endernet:energy_input_interface.supply", paths)
        self.assertEqual(
            paths["endernet:creative_energy_source.supply"].value, 2147483647
        )

    def test_devices_without_supply_emit_no_supply_path(self):
        """不供能的设备不产出路径，否则 21 台设备的「不供能」会被报成缺项。"""
        paths = [path for path, _ in self.defs.iter_values()]
        self.assertNotIn("endernet:network_baseband_8.supply", paths)
        self.assertNotIn("endernet:storage_driver.supply", paths)
        self.assertEqual(
            sorted(path for path in paths if path.endswith(".supply")),
            [
                "endernet:creative_energy_source.supply",
                "endernet:energy_input_interface.supply",
            ],
        )

    def test_generator_supply_is_settled_each_tick_not_unresolved(self):
        """发电机的供能每刻按缓存与额度结算，是 `DYNAMIC_SUPPLY` 而不是未定数值：不进未定项报告，
        能源服务读到的仍是 `UNCONFIGURED`，实际供给由结算填上。"""
        generator = self.defs.get("endernet:resonance_generator")
        self.assertIs(generator.supply, DYNAMIC_SUPPLY)
        self.assertIs(generator.supply_rate(), UNCONFIGURED)
        self.assertTrue(generator.supplies())
        reported = [path for path, _ in self.defs.unconfigured_report()]
        self.assertNotIn("endernet:resonance_generator.supply", reported)

    def test_silent_supply_resolution_is_caught(self):
        """供能速率若被悄悄定案（带标记却不是测试值），装配期守卫必须报错。"""
        silent = DeviceDefinition(
            "endernet:test_supplier",
            "测试电源",
            CATEGORY_ENERGY_INPUT,
            bandwidth=BandwidthSpec(0),
            supply=Value(64, unresolved="R08", is_test_value=False),
        )
        defs = DefinitionSet(devices=(silent,), mediums=())
        with self.assertRaises(AssertionError):
            defs.assert_no_silent_unresolved()

    def test_tagged_supply_stand_in_passes_the_guard(self):
        """带标记的**测试替身**合法：它没有把未定规则定案。"""
        tagged = DeviceDefinition(
            "endernet:test_supplier",
            "测试电源",
            CATEGORY_ENERGY_INPUT,
            bandwidth=BandwidthSpec(0),
            supply=Value(UNCONFIGURED, unresolved="R08", is_test_value=True),
        )
        defs = DefinitionSet(devices=(tagged,), mediums=())
        defs.assert_no_silent_unresolved()


class TestMediums(unittest.TestCase):
    """介质规格逐项对应 items.md。"""

    EXPECTED = {
        "endernet:singleside_tape": (12, 1728, 4, 4),
        "endernet:doubleside_tape": (24, 3456, 6, 6),
        "endernet:archive_tape": (8, 1048576, 24, 12),
        "endernet:softdisk_standard": (32, 3072, 24, 24),
        "endernet:softdisk_high": (40, 8192, 36, 36),
        "endernet:hdd_mk1": (64, 32768, 48, 24),
        "endernet:hdd_mk2": (64, 131072, 64, 32),
        "endernet:hdd_mk3": (64, 524288, 96, 48),
        "endernet:ssd_mk1": (64, 131072, 128, 128),
        "endernet:ssd_mk2": (64, 524288, 256, 256),
        "endernet:ssd_mk3": (64, 2097152, 512, 512),
        "endernet:holodisk_mk1": (128, 1048576, 512, 384),
        "endernet:holodisk_mk2": (192, 4194304, 768, 512),
        "endernet:holodisk_mk3": (256, 16777216, 1024, 768),
        "endernet:quantum_disk_mk1": (384, 16777216, 1536, 1536),
        "endernet:quantum_disk_mk2": (512, 67108864, 2560, 2560),
        "endernet:quantum_disk_mk3": (768, 268435456, 4096, 4096),
    }

    def test_all_documented_mediums_present(self):
        self.assertEqual(set(m.id for m in MEDIUMS), set(self.EXPECTED))

    def test_each_spec_matches_document(self):
        defs = DefinitionSet()
        for medium_id, (types, capacity, read, write) in self.EXPECTED.items():
            spec = defs.get_medium(medium_id)
            self.assertEqual(spec.max_types, types, medium_id)
            self.assertEqual(spec.capacity_units, capacity, medium_id)
            self.assertEqual(spec.read_units_per_second, read, medium_id)
            self.assertEqual(spec.write_units_per_second, write, medium_id)

    def test_legacy_ae2_medium_ids_are_retired(self):
        """2026-12-01 存储改革：旧 1k/4k/16 与 database_compressed_tape 全面迁移为语义化 ID。"""
        defs = DefinitionSet()
        for legacy in ("endernet:softdisk_1k", "endernet:softdisk_4k",
                       "endernet:harddisk_1k", "endernet:harddisk_4k",
                       "endernet:harddisk_16", "endernet:harddisk_16k",
                       "endernet:database_compressed_tape"):
            self.assertNotIn(legacy, defs.mediums)

    def test_unknown_medium_rejected_loudly(self):
        with self.assertRaises(KeyError):
            DefinitionSet().get_medium("endernet:floppy_from_nowhere")


class TestMemorySpecs(unittest.TestCase):
    """内存条逐项对应 items.md 的「内存」一节（User 2026-10-03 定）。

    **这一节没有省略号**，八条型号是列全的，因此「规格表」与「已注册为物品」
    两张表在这里内容相同——与介质那边（表里有省略号、只注册了两个）不同。
    """

    #: 型号 -> `(中文名, 字节数)`。数字就是 items.md 上写的那个。
    #:
    #: 16KB／64KB／256KB 三条原文都写着「4K 字节」（与型号名矛盾，是同一次
    #: 复制粘贴留下的），2026-10-03 由 User 确认按型号名修正，文档已同步；
    #: `test_capacity_matches_the_model_name` 就是防它再犯的那一条。
    EXPECTED = {
        "endernet:memory_128b": ("128B 感应式内存块", 128),
        "endernet:memory_256b": ("256B 感应式内存块", 256),
        "endernet:memory_512b": ("512B 感应式内存块", 512),
        "endernet:memory_1k": ("1KB 集成式内存卡", 1024),
        "endernet:memory_4k": ("4KB 集成式内存卡", 4096),
        "endernet:memory_16k": ("16KB 集成式内存卡", 16384),
        "endernet:memory_64k": ("64KB 集成式内存卡", 65536),
        "endernet:memory_256k": ("256KB 内存条", 262144),
    }

    def test_all_documented_memories_present(self):
        self.assertEqual(set(m.id for m in MEMORIES), set(self.EXPECTED))

    def test_each_spec_matches_document(self):
        defs = DefinitionSet()
        for memory_id, (label, capacity) in self.EXPECTED.items():
            spec = defs.get_memory(memory_id)
            self.assertEqual(spec.label, label, memory_id)
            self.assertEqual(spec.capacity_bytes, capacity, memory_id)

    def test_capacity_matches_the_model_name(self):
        """型号名里的数字与容量必须一致。

        名字与数字分叉过一次（16KB 的内存卡写着「4K 字节」），而那种错误
        在界面上看不出来——玩家只会觉得「这根 16K 的怎么没比 4K 的多多少」。
        """
        for spec in MEMORIES:
            token = spec.label.split(" ", 1)[0]
            if token.endswith("KB"):
                named = int(token[:-2]) * 1024
            else:
                self.assertTrue(token.endswith("B"), spec.label)
                named = int(token[:-1])
            self.assertEqual(named, spec.capacity_bytes, spec.label)

    def test_all_eight_are_registered_as_items(self):
        defs = DefinitionSet()
        self.assertEqual(set(defs.item_memories), set(self.EXPECTED))
        self.assertEqual(len(defs.item_memory_specs()), len(self.EXPECTED))

    def test_has_memory_only_for_registered_memory_items(self):
        """判据是「这件物品在游戏里真的存在」，不是「规格表里提过一嘴」。"""
        defs = DefinitionSet()
        self.assertTrue(defs.has_memory("endernet:memory_128b"))
        self.assertFalse(defs.has_memory("minecraft:iron_ingot"))
        self.assertFalse(defs.has_memory("endernet:singleside_tape"))
        self.assertFalse(defs.has_memory("endernet:crafting_template"))

    def test_memory_bytes_of_a_non_memory_is_zero(self):
        """读容器那条路径靠它：槽里不是内存条是常规情形，不该抛异常。"""
        defs = DefinitionSet()
        self.assertEqual(defs.memory_bytes("endernet:memory_16k"), 16384)
        self.assertEqual(defs.memory_bytes("minecraft:iron_ingot"), 0)

    def test_unknown_memory_rejected_loudly(self):
        with self.assertRaises(KeyError):
            DefinitionSet().get_memory("endernet:memory_from_nowhere")

    def test_a_memory_without_a_spec_is_rejected(self):
        with self.assertRaises(KeyError):
            DefinitionSet().get_item_memory("endernet:memory_from_nowhere")

    def test_a_registered_memory_must_have_a_spec(self):
        """注册清单指向一个不存在的规格时，构造定义表就要炸。"""
        with self.assertRaises(ValueError):
            DefinitionSet(item_memories=("endernet:memory_from_nowhere",))

    def test_capacity_must_be_a_positive_integer(self):
        for bad in (0, -1, 128.0, True):
            with self.assertRaises(ValueError):
                MemorySpec("endernet:x", "x", bad)


class TestPatternTemplates(unittest.TestCase):
    """工厂样板逐项对应 items.md 的「样板」一节（任务 07-01/07-02）。"""

    #: items.md 给出的标识与中文名。**不擅自补全 items.md 之外的型号。**
    EXPECTED = {
        "endernet:blank_template": ("空样板", "factory"),
        "endernet:encoded_template": ("工厂样板", "factory"),
    }

    def test_all_documented_templates_present(self):
        self.assertEqual(set(t.id for t in PATTERN_TEMPLATES), set(self.EXPECTED))

    def test_each_spec_matches_document(self):
        defs = DefinitionSet()
        for template_id, (label, mode) in self.EXPECTED.items():
            spec = defs.get_template(template_id)
            self.assertEqual(spec.label, label, template_id)
            self.assertEqual(spec.mode, mode, template_id)
            self.assertTrue(spec.usage, template_id)

    def test_the_documented_spelling_is_kept(self):
        """items.md 的标识就是 encoded_template（不是 factory_）。"""
        defs = DefinitionSet()
        self.assertIn("endernet:encoded_template", defs.templates)
        self.assertNotIn("endernet:factory_template", defs.templates)

    def test_factory_template_is_registered_as_item(self):
        """**工厂样板在「已注册为物品」的清单里。**

        **断言写成派生式**（三类注册表之并），不写死那串标识：写死的话，
        每加一件物品都要来改一次这条，而改的人只会把数字加上去——
        那时它拦不住任何东西，只是又多一处需要同步的副本。
        写死「某个标识在不在」的用例另有其人（`test_the_documented_spelling_is_kept`）。
        """
        defs = DefinitionSet()
        self.assertEqual(
            set(defs.item_keys()),
            set(ITEM_MEDIUMS) | set(ITEM_TEMPLATES) | set(ITEM_MEMORIES) | set(ITEM_TOOLS)
            | set(spec.id for spec in MATERIAL_ITEMS),
        )
        self.assertTrue(set(ITEM_TEMPLATES).issubset(set(defs.item_keys())))
        self.assertEqual(len(defs.item_specs()), len(defs.item_keys()))

    def test_unknown_template_rejected_loudly(self):
        with self.assertRaises(KeyError):
            DefinitionSet().get_template("endernet:ghost_template")

    def test_a_template_without_an_item_is_rejected(self):
        with self.assertRaises(KeyError):
            DefinitionSet().get_item_template("endernet:ghost_template")

    def test_mode_must_be_known(self):
        with self.assertRaises(ValueError):
            TemplateSpec("endernet:x", "x", "smelting", "")

    def test_item_id_is_found_by_mode(self):
        """两种模式均输出同一工厂样板物品。"""
        defs = DefinitionSet()
        self.assertEqual(
            defs.item_id_for_template_mode("crafting"), "endernet:encoded_template"
        )
        self.assertEqual(
            defs.item_id_for_template_mode("factory"), "endernet:encoded_template"
        )
        self.assertEqual(defs.item_id_for_template_mode("smelting"), "")

    def test_template_mode_of_only_answers_for_templates(self):
        defs = DefinitionSet()
        self.assertEqual(
            defs.template_mode_of("endernet:crafting_template"), ""
        )
        self.assertEqual(defs.template_mode_of("endernet:singleside_tape"), "")
        self.assertEqual(defs.template_mode_of("minecraft:stone"), "")

    def test_the_mode_mapping_points_at_real_devices(self):
        """`PATTERN_DEVICES` 里的每台设备都必须在设备表里，且**都声明了**
        `pattern_provider` 能力——否则「样板放进了收它的设备」之后没人会去读。"""
        defs = DefinitionSet()
        for mode in PATTERN_MODES:
            allowed = devices_for_mode(mode)
            self.assertTrue(allowed, mode)
            for device_id in allowed:
                self.assertTrue(defs.has(device_id), device_id)
                self.assertTrue(
                    defs.get(device_id).has_capability(CAP_PATTERN_PROVIDER),
                    device_id,
                )

    def test_every_pattern_provider_is_somewhere_in_the_mapping(self):
        """反过来也要成立：没有哪个提供者是谁都不收样板的。"""
        defs = DefinitionSet()
        mapped = set()
        for mode in PATTERN_MODES:
            mapped |= set(devices_for_mode(mode))
        providers = set(
            device_id
            for device_id in defs.devices
            if defs.get(device_id).has_capability(CAP_PATTERN_PROVIDER)
        )
        self.assertEqual(providers, mapped)

    def test_unknown_mode_has_no_devices(self):
        self.assertEqual(devices_for_mode("smelting"), frozenset())


class TestConnectionRules(unittest.TestCase):
    """相邻不等于连通：端口规则必须显式。"""

    def test_baseband_connects_to_devices(self):
        for category in (
            CATEGORY_CONTROLLER,
            "bus",
            "terminal",
            "storage",
            "memory",
            "assembly",
            "energy_input",
            CATEGORY_PROCESSOR_CONNECTOR,
        ):
            self.assertTrue(ConnectionRules.accepts(CATEGORY_BASEBAND, category), category)

    def test_baseband_connects_to_baseband(self):
        self.assertTrue(ConnectionRules.accepts(CATEGORY_BASEBAND, CATEGORY_BASEBAND))

    def test_connector_connects_to_processor_and_baseband(self):
        self.assertTrue(
            ConnectionRules.accepts(CATEGORY_PROCESSOR_CONNECTOR, CATEGORY_PROCESSOR)
        )
        self.assertTrue(
            ConnectionRules.accepts(CATEGORY_PROCESSOR_CONNECTOR, CATEGORY_BASEBAND)
        )

    def test_processor_connects_to_processor(self):
        self.assertTrue(ConnectionRules.accepts(CATEGORY_PROCESSOR, CATEGORY_PROCESSOR))

    def test_processor_must_not_connect_directly_to_baseband(self):
        """blocks.md：处理器不能直接连接网络基带或控制器。"""
        self.assertFalse(ConnectionRules.accepts(CATEGORY_PROCESSOR, CATEGORY_BASEBAND))
        self.assertEqual(
            ConnectionRules.reason_for_reject(CATEGORY_PROCESSOR, CATEGORY_BASEBAND),
            "processor_must_use_connector",
        )

    def test_processor_must_not_connect_directly_to_controller(self):
        self.assertFalse(ConnectionRules.accepts(CATEGORY_PROCESSOR, CATEGORY_CONTROLLER))

    def test_connector_reaches_cables_and_devices(self):
        """13 §3：连接器原来只接基带，现扩到光缆与设备。"""
        for category in ("terminal", "storage", "bus", "memory", "assembly", CATEGORY_CABLE):
            self.assertTrue(
                ConnectionRules.accepts(CATEGORY_PROCESSOR_CONNECTOR, category), category
            )
        self.assertFalse(
            ConnectionRules.accepts(CATEGORY_PROCESSOR_CONNECTOR, CATEGORY_PROCESSOR_CONNECTOR)
        )

    def test_devices_pass_through_each_other(self):
        """13 §0.5：设备彼此透传（同类也连）。"""
        self.assertTrue(ConnectionRules.accepts("bus", "terminal"))
        self.assertTrue(ConnectionRules.accepts("terminal", "terminal"))
        self.assertTrue(ConnectionRules.accepts("storage", "assembly"))
        self.assertTrue(ConnectionRules.accepts("energy_input", "memory"))

    def test_the_table_matches_section_3_exactly(self):
        """逐对核对 13 §3 的连接表（期望值在这里独立写出，不从实现推）。

        表外的一律不连：主控只接基带；处理器只接处理器与连接器；连接器之间不连；
        面板不是方块，不在表里。
        """
        devices = ["bus", "terminal", "storage", "memory", "assembly", "energy_input", "transcriber", "storage_transfer",
                   "production", "multiblock_port"]
        expected = set()

        def allow(first, second):
            expected.add(frozenset([first, second]))

        allow("controller", "baseband")
        allow("baseband_coupler", "baseband")
        allow("baseband", "baseband")
        allow("baseband", "cable")
        allow("baseband", "processor_connector")
        allow("cable", "cable")
        allow("cable", "processor_connector")
        allow("processor_connector", "processor")
        allow("processor", "processor")
        for device in devices:
            allow("baseband", device)
            allow("cable", device)
            allow("processor_connector", device)
            for other in devices:
                allow(device, other)
        categories = [
            "controller", "baseband_coupler", "baseband", "cable", "processor_connector", "processor"
        ] + devices
        for first in categories:
            for second in categories:
                self.assertEqual(
                    ConnectionRules.accepts(first, second),
                    frozenset([first, second]) in expected,
                    "%s <-> %s" % (first, second),
                )
        self.assertEqual(DEVICE_CATEGORIES, frozenset(devices))

    def test_controller_only_accepts_baseband(self):
        """13 §0.6：主控只接基带。"""
        for category in (CATEGORY_CABLE, "terminal", "storage", CATEGORY_PROCESSOR_CONNECTOR):
            self.assertFalse(ConnectionRules.accepts(CATEGORY_CONTROLLER, category), category)
            self.assertEqual(
                ConnectionRules.reason_for_reject(CATEGORY_CONTROLLER, category),
                "controller_only_accepts_baseband",
            )

    def test_rules_are_symmetric(self):
        """白名单必须双向一致，否则会出现单向连通。"""
        categories = [
            CATEGORY_BASEBAND,
            CATEGORY_CONTROLLER,
            CATEGORY_CABLE,
            CATEGORY_BUS,
            CATEGORY_TERMINAL,
            CATEGORY_STORAGE,
            CATEGORY_MEMORY,
            CATEGORY_ASSEMBLY,
            CATEGORY_ENERGY_INPUT,
            CATEGORY_PROCESSOR,
            CATEGORY_PROCESSOR_CONNECTOR,
        ]
        for first in categories:
            for second in categories:
                self.assertEqual(
                    ConnectionRules.accepts(first, second),
                    ConnectionRules.accepts(second, first),
                    "%s <-> %s 不对称" % (first, second),
                )

    def test_reject_reason_is_specific(self):
        """业务错误不得只显示为「离线」，要有可定位原因。"""
        reason = ConnectionRules.reason_for_reject(CATEGORY_PROCESSOR, CATEGORY_BASEBAND)
        self.assertNotEqual(reason, "")


class TestNetworkRedesignDefinitions(unittest.TestCase):
    """2026-11-09 网络改版（13 §2）的定义：光缆、面板形态、扳手、透传容量。"""

    def setUp(self):
        self.defs = DefinitionSet()

    def test_three_cables_carry_8_16_32_units_and_consume_nothing(self):
        expected = {
            "endernet:ender_glass_cable": ("末影玻璃光缆", 8, True),
            "endernet:ender_cable": ("末影光缆", 16, True),
            "endernet:ender_dense_cable": ("致密末影光缆", 32, False),
        }
        self.assertEqual(set(self.defs.cables), set(expected))
        self.assertEqual(len(CABLES), 3)
        for device_id, (label, units, accepts_parts) in expected.items():
            definition = self.defs.get(device_id)
            self.assertEqual(definition.label, label)
            self.assertEqual(definition.category, CATEGORY_CABLE)
            self.assertEqual(definition.bandwidth.capacity_quarters, units * 4)
            self.assertEqual(definition.bandwidth.base_quarters, 0)
            self.assertTrue(definition.bandwidth.is_carrier())
            self.assertEqual(definition.accepts_parts, accepts_parts)
            self.assertEqual(self.defs.accepts_parts(device_id), accepts_parts)
            self.assertTrue(self.defs.is_cable(device_id))

    def test_cables_are_not_whole_block_devices(self):
        """光缆的方块按面生成，归阶段 C 的生成器，不进整方块那张表。"""
        for device_id in self.defs.cables:
            self.assertNotIn(device_id, self.defs.devices)
            self.assertTrue(self.defs.has(device_id))

    def test_cable_energy_is_unconfigured_not_zero(self):
        """blocks.md 没列光缆耗能：未配置（R10），不是 0。"""
        paths = [path for path, _ in self.defs.unconfigured_report()]
        for device_id in self.defs.cables:
            self.assertIn("%s.energy.idle" % device_id, paths)

    def test_terminal_parts_mirror_their_whole_block_terminal(self):
        expected = {
            "endernet:common_terminal_panel": ("通用终端面板", "endernet:common_terminal"),
            "endernet:crafting_terminal_panel": ("合成终端面板", "endernet:crafting_terminal"),
            "endernet:template_terminal_panel": ("样板终端面板", "endernet:template_terminal"),
            "endernet:factory_terminal_panel": ("工厂终端面板", "endernet:factory_terminal"),
        }
        self.assertEqual(set(definition.id for definition in TERMINAL_PARTS), set(expected))
        self.assertEqual(set(self.defs.parts), set(expected) | set(d.id for d in TUNNEL_PARTS))
        self.assertEqual(len(TERMINAL_PARTS), 4)
        for part_id, (label, panel_id) in expected.items():
            part = self.defs.get(part_id)
            panel = self.defs.get(panel_id)
            self.assertEqual(part.label, label)
            self.assertEqual(part.form, FORM_PART)
            self.assertTrue(part.is_part())
            self.assertEqual(part.whole_block_id, panel_id)
            self.assertEqual(part.category, panel.category)
            self.assertIs(part.bandwidth, panel.bandwidth)
            self.assertIs(part.energy, panel.energy)
            self.assertEqual(part.capabilities, panel.capabilities)
            self.assertEqual(part.bandwidth.demand_quarters(), 4)
            self.assertEqual(part.energy.value_for_state("idle"), 4)
            self.assertNotIn(part_id, self.defs.devices)
            self.assertTrue(self.defs.is_part(part_id))
            # 面板名称为整方块终端名称加「面板」，形态不同。
            self.assertEqual(panel.form, FORM_BLOCK)
            self.assertEqual(part.label, panel.label + "面板")

    def test_parts_open_the_same_screen_as_their_whole_block(self):
        for part_id in self.defs.parts:
            panel_id = self.defs.get(part_id).whole_block_id
            if panel_id is None:
                # P2P 隧道没有整方块对应物，也没有界面
                self.assertIsNone(self.defs.terminal_screen_of(part_id), part_id)
                continue
            self.assertEqual(self.defs.terminal_screen_of(part_id), TERMINAL_SCREENS[panel_id])
        self.assertEqual(
            self.defs.terminal_screen_of("endernet:common_terminal"),
            TERMINAL_SCREENS["endernet:common_terminal"],
        )
        self.assertIsNone(self.defs.terminal_screen_of("endernet:storage_driver"))
        self.assertIsNone(self.defs.terminal_screen_of("endernet:ghost"))

    def test_terminal_category_includes_both_forms(self):
        terminals = self.defs.devices_in_category(CATEGORY_TERMINAL)
        self.assertIn("endernet:common_terminal", terminals)
        self.assertIn("endernet:common_terminal_panel", terminals)
        self.assertEqual(len(terminals), 8)

    def test_wrench_is_registered_as_an_item(self):
        """扳手的物品 JSON 与图标由 gen_items 生成：规格与物品登记都在。配置卡与无线连接工具
        （2026-11-13）同一张表。"""
        self.assertEqual(
            [(tool.id, tool.label) for tool in TOOLS],
            [
                ("endernet:network_wrench", "网络扳手"),
                ("endernet:config_card", "配置卡"),
                ("endernet:wireless_link_tool", "无线连接工具"),
                ("endernet:network_visualizer", "网络可视化查看器"),
                ("endernet:wireless_terminal", "便携无线终端"),
                ("endernet:wireless_crafting_terminal", "便携无线合成终端"),
                ("endernet:wireless_template_terminal", "便携无线样板终端"),
            ],
        )
        self.assertEqual(
            ITEM_TOOLS,
            ("endernet:network_wrench", "endernet:config_card", "endernet:wireless_link_tool",
             "endernet:network_visualizer",
             "endernet:wireless_terminal", "endernet:wireless_crafting_terminal",
             "endernet:wireless_template_terminal"),
        )
        self.assertTrue(self.defs.has_tool("endernet:network_wrench"))
        self.assertIsInstance(self.defs.get_tool("endernet:network_wrench"), ToolSpec)
        self.assertIn("endernet:network_wrench", self.defs.item_keys())
        self.assertIs(
            self.defs.get_item_tool("endernet:network_wrench"),
            self.defs.get_tool("endernet:network_wrench"),
        )

    def test_registering_the_wrench_as_an_item_needs_a_spec(self):
        defs = DefinitionSet(item_tools=("endernet:network_wrench",))
        self.assertIn("endernet:network_wrench", defs.item_keys())
        self.assertEqual([spec.id for spec in defs.item_tool_specs()], ["endernet:network_wrench"])
        with self.assertRaises(ValueError):
            DefinitionSet(item_tools=("endernet:no_such_tool",))

    def test_tunnel_is_a_part_without_a_whole_block(self):
        """P2P 网络隧道（2026-11-13）：只有面板形态，占宿主 1u、2 EN/t，物品形态与终端面板一样是
        展示方块（不登记为普通物品）。"""
        tunnel = self.defs.get("endernet:p2p_network_tunnel")
        self.assertTrue(tunnel.is_part())
        self.assertIsNone(tunnel.whole_block_id)
        self.assertEqual(tunnel.part_kind, PART_KIND_TUNNEL)
        self.assertEqual(tunnel.label, "P2P 网络隧道")
        self.assertEqual(tunnel.bandwidth.demand_quarters(), 4)
        self.assertEqual(tunnel.energy.value_for_state("idle"), 2)
        self.assertNotIn("endernet:p2p_network_tunnel", self.defs.item_keys())
        self.assertNotIn("endernet:p2p_network_tunnel", self.defs.devices)
        self.assertEqual(self.defs.tunnel_capacity_quarters(), 32 * 4)
        self.assertTrue(TUNNEL_CAPACITY_QUARTERS.is_settled())

    def test_wireless_connector_is_a_32u_carrier(self):
        """无线连接器（2026-11-13）：整方块载体 32u，不占带宽；接光缆、基带、设备，不接主控。"""
        connector = self.defs.get("endernet:wireless_connector")
        self.assertEqual(connector.bandwidth.capacity_quarters, 32 * 4)
        self.assertEqual(connector.bandwidth.demand_quarters(), 0)
        self.assertEqual(connector.energy.value_for_state("idle", 0), 4)
        self.assertEqual(connector.energy.value_for_state("idle", 3), 7)
        self.assertTrue(ConnectionRules.accepts("wireless", CATEGORY_CABLE))
        self.assertTrue(ConnectionRules.accepts("wireless", CATEGORY_BASEBAND))
        self.assertTrue(ConnectionRules.accepts("wireless", CATEGORY_STORAGE))
        self.assertTrue(ConnectionRules.accepts("wireless", "wireless"))
        self.assertFalse(ConnectionRules.accepts("wireless", CATEGORY_CONTROLLER))
        self.assertFalse(ConnectionRules.accepts("wireless", CATEGORY_PROCESSOR))
        self.assertEqual(self.defs.wireless_max_distance(), 256)
        self.assertTrue(WIRELESS_MAX_DISTANCE.is_settled())

    def test_wireless_distance_energy_curve(self):
        """每台 4 + ceil(0.025 × 距离^1.5) EN/t：没配对 0 个单位，64 格 13 个，256 格 103 个。"""
        self.assertEqual(wireless_distance_units(0), 0)
        self.assertEqual(wireless_distance_units(1), 1)
        self.assertEqual(wireless_distance_units(64), 13)
        self.assertEqual(wireless_distance_units(256), 103)

    def test_passthrough_is_a_settled_8u(self):
        """R14-a：2026-11-09 作者定案 8u。已定数值，不进 unresolved 报告。"""
        self.assertEqual(DEVICE_PASSTHROUGH_QUARTERS.value, 8 * 4)
        self.assertTrue(DEVICE_PASSTHROUGH_QUARTERS.is_settled())
        self.assertEqual(self.defs.device_passthrough_quarters(), 8 * 4)
        unresolved = [value.unresolved for _, value in self.defs.unresolved_report()]
        self.assertNotIn("R14", unresolved)
        self.assertNotIn("R14-a", unresolved)
        self.assertNotIn("R02", unresolved)

    def test_missing_passthrough_is_unconfigured_not_zero(self):
        defs = DefinitionSet(config={"network.device_passthrough_quarters": Value(UNCONFIGURED)})
        self.assertIs(defs.device_passthrough_quarters(), UNCONFIGURED)

    def test_basebands_output_their_tier_on_every_exposed_face(self):
        for units in (8, 16, 32):
            definition = self.defs.get("endernet:network_baseband_%d" % units)
            self.assertEqual(definition.bandwidth.capacity_quarters, units * 4)
            self.assertIn("每个外露面", definition.notes)

    def test_part_form_is_validated(self):
        with self.assertRaises(ValueError):
            DeviceDefinition("endernet:x_part", "x", CATEGORY_TERMINAL, form=FORM_PART)
        with self.assertRaises(ValueError):
            DeviceDefinition(
                "endernet:x", "x", CATEGORY_TERMINAL, whole_block_id="endernet:common_terminal"
            )
        with self.assertRaises(ValueError):
            DeviceDefinition("endernet:x", "x", CATEGORY_TERMINAL, accepts_parts=True)
        with self.assertRaises(ValueError):
            DeviceDefinition("endernet:x", "x", CATEGORY_TERMINAL, form="hologram")

    def test_ids_are_unique_across_the_three_tables(self):
        clash = DeviceDefinition(
            "endernet:ender_cable", "冒名", CATEGORY_CABLE, accepts_parts=True
        )
        with self.assertRaises(ValueError):
            DefinitionSet(cables=CABLES + (clash,))
        with self.assertRaises(ValueError):
            DefinitionSet(devices=DEVICES + (CABLES[0],))

    def test_every_new_device_passes_the_guard(self):
        self.defs.assert_no_silent_unresolved()
        paths = [path for path, _ in self.defs.iter_values()]
        for device_id in list(self.defs.cables) + list(self.defs.parts):
            self.assertIn("%s.bandwidth.base" % device_id, paths)
        for device_id in self.defs.cables:
            self.assertIn("%s.bandwidth.capacity" % device_id, paths)


class TestCapabilities(unittest.TestCase):
    def test_driver_exposes_storage_provider(self):
        defs = DefinitionSet()
        self.assertTrue(
            defs.get("endernet:storage_driver").has_capability(CAP_STORAGE_PROVIDER)
        )

    def test_terminals_expose_terminal_endpoint(self):
        defs = DefinitionSet()
        for device_id in defs.devices_in_category("terminal"):
            self.assertTrue(defs.get(device_id).has_capability(CAP_TERMINAL_ENDPOINT), device_id)

    def test_buses_expose_item_or_fluid_port(self):
        defs = DefinitionSet()
        for device_id in defs.devices_in_category("bus"):
            definition = defs.get(device_id)
            self.assertTrue(
                definition.has_capability(CAP_ITEM_PORT)
                or definition.has_capability("fluid_port"),
                device_id,
            )

    def test_baseband_has_no_capability(self):
        defs = DefinitionSet()
        for device_id in defs.devices_in_category(CATEGORY_BASEBAND):
            self.assertEqual(defs.get(device_id).capabilities, (), device_id)


class TestControllerAllowance(unittest.TestCase):
    """DOS 控制器只能控制 blocks.md 列举的方块。"""

    def setUp(self):
        self.defs = DefinitionSet()

    def test_controllers_are_tiered_one_two_three(self):
        tiers = dict((device_id, self.defs.get(device_id).controller_tier) for device_id in DOCUMENTED_CONTROLLERS)
        self.assertEqual(tiers, {"endernet:dos_network_controller": 1, "endernet:tiny_network_controller": 2,
                                 "endernet:ender_network_controller": 3})

    def test_every_device_states_its_minimum_controller_tier(self):
        """2026-11-18 作者定的档位：1 档 DOS 起，2 档小型起（总线、自动合成），3 档末影起（无线）。"""
        expected = {
            2: {"endernet:bus_item_io", "endernet:bus_fluid_io", "endernet:bus_item_output",
                "endernet:bus_fluid_output", "endernet:bus_item_input", "endernet:bus_fluid_input",
                "endernet:bus_template_io", "endernet:storage_transfer", "endernet:template_terminal",
                "endernet:factory_terminal", "endernet:parallel_processor_connector",
                "endernet:parallel_processor", "endernet:memory_slot", "endernet:assembly_chamber",
                "endernet:resonance_medium_fabricator", "endernet:resonance_hot_press"},
            3: {"endernet:wireless_connector", "endernet:p2p_network_tunnel"},
        }
        actual = {}
        for definition in list(self.defs.devices.values()) + list(self.defs.parts.values()):
            if definition.min_controller_tier > 1:
                actual.setdefault(definition.min_controller_tier, set()).add(definition.id)
        self.assertEqual(actual, expected)
        for device_id in ("endernet:creative_energy_source", "endernet:network_baseband_32"):
            self.assertEqual(self.defs.get(device_id).min_controller_tier, 1, device_id)

    def test_a_controller_serves_devices_up_to_its_tier(self):
        dos, tiny, ender = (self.defs.get(device_id) for device_id in (
            "endernet:dos_network_controller", "endernet:tiny_network_controller", "endernet:ender_network_controller"))
        driver, bus, wireless = (self.defs.get(device_id) for device_id in (
            "endernet:storage_driver", "endernet:bus_item_io", "endernet:wireless_connector"))
        self.assertEqual([dos.serves(d) for d in (driver, bus, wireless)], [True, False, False])
        self.assertEqual([tiny.serves(d) for d in (driver, bus, wireless)], [True, True, False])
        self.assertEqual([ender.serves(d) for d in (driver, bus, wireless)], [True, True, True])

    def test_the_refusal_names_the_controller_to_use(self):
        from endernet.common.definitions import ORDER_MIN_CONTROLLER_TIER
        from endernet.server.devices.catalog import DeviceCatalog
        catalog = DeviceCatalog(self.defs)
        verdict = catalog.controller_serves("endernet:tiny_network_controller", "endernet:p2p_network_tunnel")
        self.assertFalse(verdict.allowed)
        self.assertEqual(verdict.detail, "需要末影网络控制器或更高级的控制器")
        verdict = catalog.controller_serves("endernet:dos_network_controller", "endernet:template_terminal_panel")
        self.assertEqual(verdict.detail, "需要小型网络控制器或更高级的控制器", "面板按整方块终端算")
        self.assertLess(catalog.controller_tier_of("endernet:dos_network_controller"), ORDER_MIN_CONTROLLER_TIER)
        self.assertGreaterEqual(catalog.controller_tier_of("endernet:tiny_network_controller"), ORDER_MIN_CONTROLLER_TIER)

    def test_tier_fields_are_validated(self):
        make = type(DEVICES[0])
        with self.assertRaises(ValueError):
            make("endernet:x", "x", CATEGORY_CONTROLLER)
        with self.assertRaises(ValueError):
            make("endernet:x", "x", CATEGORY_BASEBAND, controller_tier=1)
        with self.assertRaises(ValueError):
            make("endernet:x", "x", CATEGORY_BASEBAND, min_controller_tier=0)


class TestDiagnostics(unittest.TestCase):
    """缺项与未定项必须可被上层列举，而不是散落在各处。"""

    def setUp(self):
        self.defs = DefinitionSet()

    def test_unconfigured_report_is_not_empty(self):
        self.assertTrue(self.defs.unconfigured_report())

    def test_unconfigured_report_names_the_device(self):
        paths = [path for path, _ in self.defs.unconfigured_report()]
        self.assertIn("endernet:bus_item_io.energy.idle", paths)
        self.assertIn("endernet:dos_network_controller.bandwidth.base", paths)

    def test_unconfigured_report_excludes_settled_devices(self):
        """已定案的设备不得出现在缺项清单里，否则清单会失去意义。"""
        paths = [path for path, _ in self.defs.unconfigured_report()]
        self.assertNotIn("endernet:parallel_processor.energy.idle", paths)
        self.assertNotIn("endernet:common_terminal.energy.idle", paths)
        self.assertNotIn("endernet:storage_driver.bandwidth.base", paths)

    def test_unresolved_report_captures_r08(self):
        unresolved = set(
            value.unresolved
            for _, value in self.defs.unresolved_report()
            if value is not None
        )
        self.assertIn("R08", unresolved)

    def test_silent_resolutions_empty_by_default(self):
        self.assertEqual(self.defs.silent_resolutions(), [])

    def test_get_unknown_device_raises(self):
        with self.assertRaises(KeyError):
            self.defs.get("endernet:nonexistent")


class TestEnergySpecUnitScaling(unittest.TestCase):
    def test_per_unit_accepts_plain_int(self):
        spec = EnergySpec(2, per_unit=3)
        self.assertEqual(spec.value_for_state("idle", unit_count=4), 14)

    def test_unconfigured_base_stays_unconfigured_regardless_of_units(self):
        spec = EnergySpec(UNCONFIGURED, per_unit=3)
        self.assertIs(spec.value_for_state("idle", unit_count=4), UNCONFIGURED)

    def test_unconfigured_per_unit_makes_result_unconfigured(self):
        spec = EnergySpec(0, per_unit=Value(UNCONFIGURED))
        self.assertIs(spec.value_for_state("idle", unit_count=4), UNCONFIGURED)

    def test_work_state_defaults_to_idle_when_not_given(self):
        spec = EnergySpec(5)
        self.assertEqual(spec.value_for_state("work"), 5)


if __name__ == "__main__":
    unittest.main()
