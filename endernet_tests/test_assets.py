# coding=utf-8
"""资源一致性：方块 JSON、资源包映射、贴图文件与设备定义表必须对得上。

这些检查在离线状态下完全可做，而且正是最容易悄悄坏掉的地方——
新增一个设备却忘了加方块 JSON，或者贴图键拼错导致游戏里显示紫黑块，
都不会有任何测试失败，直到进游戏才发现。
"""

import io
import json
import os
import re
import struct
import sys
import unittest

import testsupport  # noqa: F401  设置 sys.path

from endernet.common.definitions import (
    STORAGE_DRIVER_SLOT_COUNT, DefinitionSet, MACHINE_BLOCKS, ORE_BLOCKS, Value,
)
from endernet.common.multiblocks import MULTIBLOCK_BLOCKS, MULTIBLOCK_GROUPS

REPO = testsupport.REPO_ROOT
BP_BLOCKS = os.path.join(REPO, "endernet_bp", "blocks")
RP_ROOT = os.path.join(REPO, "endernet_rp")
RP_BLOCKS = os.path.join(RP_ROOT, "blocks.json")
RP_TERRAIN = os.path.join(RP_ROOT, "textures", "terrain_texture.json")
TEXTURE_DIR = os.path.join(RP_ROOT, "textures", "endernet", "devices")
BP_ITEMS = os.path.join(REPO, "endernet_bp", "netease_items_beh")
RP_ITEMS = os.path.join(RP_ROOT, "netease_items_res")
RP_ITEM_TEXTURE = os.path.join(RP_ROOT, "textures", "item_texture.json")
ITEM_TEXTURE_DIR = os.path.join(RP_ROOT, "textures", "endernet", "items")
RP_UI = os.path.join(RP_ROOT, "ui")
#: 本模组的界面都在 `ui/endernet/<分组>/` 下；`ui/` 根只留登记表 `_ui_defs.json`。
RP_UI_ENDERNET = os.path.join(RP_UI, "endernet")
DRIVER = "endernet:storage_driver"

#: 运行时销毁流程依赖它；缺了引擎不会派发 BlockRemoveServerEvent。
REQUIRED_COMPONENTS = ("netease:block_entity", "netease:listen_block_remove")


def read_json(path):
    with io.open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def iter_ui_files():
    """`(相对 ui/ 的路径, 绝对路径)`：递归枚举 `ui/endernet/**/*.json`。"""
    for directory, dirnames, filenames in os.walk(RP_UI_ENDERNET):
        dirnames.sort()
        for name in sorted(filenames):
            if name.endswith(".json"):
                full = os.path.join(directory, name)
                yield os.path.relpath(full, RP_UI).replace(os.sep, "/"), full


def short_name(device_id):
    return device_id.split(":", 1)[1]


def block_file_name(device_id):
    """与 scripts/gen_blocks.py 保持一致：命名空间作前缀，冒号换成下划线。"""
    return device_id.replace(":", "_") + ".json"


def item_file_name(item_id):
    """与 scripts/gen_items.py 保持一致。"""
    return item_id.replace(":", "_") + ".json"


def item_texture_name(item_id):
    """与 scripts/gen_items.py 保持一致：`<短名>`（目录 `textures/endernet/items/` 已标明归属）。"""
    return item_id.split(":", 1)[1]


#: 界面 JSON 里引用本模组贴图的字符串
UI_TEXTURE_PATTERN = re.compile(r'"(textures/endernet/[^"]+)"')


def _gen_blocks():
    scripts = os.path.join(REPO, "scripts")
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    import gen_blocks

    return gen_blocks


def declared_layouts():
    """`gen_blocks.BLOCK_LAYOUTS` 的读数：设备 -> uniform / front / port / model。"""
    return _gen_blocks().BLOCK_LAYOUTS


def declared_models():
    """`gen_blocks.MODELS` 的读数：设备 -> (几何体标识, 基名)。"""
    return _gen_blocks().MODELS


def png_size(path):
    """读 PNG 头里的宽高，不依赖 PIL。"""
    with open(path, "rb") as handle:
        header = handle.read(24)
    return struct.unpack(">II", header[16:24])


class AssetFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.definitions = DefinitionSet()
        cls.blocks_json = read_json(RP_BLOCKS)
        cls.terrain = read_json(RP_TERRAIN)
        cls.terrain_data = cls.terrain.get("texture_data", {})
        cls.block_ids = sorted(cls.definitions.devices)
        cls.item_texture = read_json(RP_ITEM_TEXTURE)
        cls.item_texture_data = cls.item_texture.get("texture_data", {})
        #: 三种光缆、面板底座与四种终端面板的展示方块也是方块（`gen_blocks.build_cable_json`
        #: / `build_part_holder_json` / `build_part_item_json`），但不按 `BLOCK_LAYOUTS` 出外观：
        #: 「每个方块都要有 JSON、组件、名字、资源映射」这类覆盖检查查 `all_block_ids`，外观布局
        #: 那几条仍只查整方块设备 `block_ids`（它们自己的检查在 `test_cable_blocks`）。
        #: 终端面板 2026-11-10 起是方块物品（方案 B：物品栏显示 3D），不再是普通物品；P2P 网络
        #: 隧道（2026-11-13）同样是展示方块，屏幕取默认面板那一块。
        cls.cable_ids = sorted(cls.definitions.cables)
        cls.holder_ids = sorted(cls.definitions.part_holders)
        cls.part_ids = sorted(cls.definitions.parts)
        cls.part_specs = [cls.definitions.get(part_id) for part_id in cls.part_ids]
        cls.machine_ids = [spec.id for spec in MACHINE_BLOCKS]
        cls.ore_ids = [block_id for block_id, _label in ORE_BLOCKS]
        cls.multiblock_ids = [spec.id for spec in MULTIBLOCK_BLOCKS]
        cls.all_block_ids = sorted(cls.block_ids + cls.cable_ids + cls.holder_ids + cls.part_ids
                                   + cls.machine_ids + cls.ore_ids + cls.multiblock_ids)
        # **各类物品一起查**（介质 + 样板 + 内存条 + 工具）。分成几份清单的代价是新增一类时
        # 总有一处漏掉，而漏掉的表现是「游戏里有这件物品、但没人检查它的贴图与语言」——
        # 一个只在真机上才看得见的空洞。
        cls.item_ids = list(cls.definitions.item_keys())
        cls.item_specs = cls.definitions.item_specs()

    def block_json_path(self, device_id):
        return os.path.join(BP_BLOCKS, block_file_name(device_id))

    def read_block_json(self, device_id):
        return read_json(self.block_json_path(device_id))


class TestBlockJsonCoverage(AssetFixture):
    def test_active_item_ports_support_six_way_placement(self):
        for device_id in ("endernet:bus_item_input", "endernet:bus_item_output"):
            description = self.read_block_json(device_id)["minecraft:block"]["description"]
            placement = description["traits"]["minecraft:placement_direction"]
            self.assertEqual(placement["enabled_states"], ["minecraft:facing_direction"])
            self.assertEqual(placement["y_rotation_offset"], 180)

    def test_every_device_has_a_block_json(self):
        missing = [
            device_id
            for device_id in self.all_block_ids
            if not os.path.isfile(self.block_json_path(device_id))
        ]
        self.assertEqual(missing, [], "缺少方块 JSON：%r" % (missing,))

    def test_no_orphan_block_json(self):
        """方块目录里不该有定义表之外的方块。"""
        known = set(block_file_name(d) for d in self.all_block_ids)
        present = set(
            name for name in os.listdir(BP_BLOCKS) if name.endswith(".json")
        )
        self.assertEqual(present - known, set(), "存在定义表之外的方块 JSON")

    def test_identifier_matches_file_name(self):
        for device_id in self.all_block_ids:
            payload = self.read_block_json(device_id)
            identifier = payload["minecraft:block"]["description"]["identifier"]
            self.assertEqual(identifier, device_id, block_file_name(device_id))

    def placed_block_ids(self):
        """会被放进世界的方块：整方块设备、光缆、面板底座。终端面板的展示方块只为物品形态而
        注册、放不下（2026-11-10 方案 B），不需要方块实体与拆除监听。"""
        return [device_id for device_id in self.all_block_ids
                if device_id not in self.part_ids + self.ore_ids + self.multiblock_ids]

    def test_required_components_present(self):
        """缺少 block_entity 会没有方块实体数据；缺 listen_block_remove 会收不到拆除事件。"""
        for device_id in self.placed_block_ids():
            components = self.read_block_json(device_id)["minecraft:block"]["components"]
            for required in REQUIRED_COMPONENTS:
                self.assertIn(required, components, "%s 缺少 %s" % (device_id, required))

    def test_block_remove_listener_is_enabled(self):
        for device_id in self.placed_block_ids():
            components = self.read_block_json(device_id)["minecraft:block"]["components"]
            self.assertTrue(
                components["netease:listen_block_remove"].get("value"),
                "%s 的移除事件白名单未开启" % (device_id,),
            )

    def test_ticking_matches_definition_expectations(self):
        """需要被动推进的设备必须开 tick，否则它永远不会被推进。"""
        expected_ticking = (
            "endernet:tiny_network_controller",
            "endernet:dos_network_controller",
            "endernet:assembly_chamber",
            "endernet:parallel_processor",
            "endernet:energy_input_interface",
        )
        for device_id in expected_ticking:
            components = self.read_block_json(device_id)["minecraft:block"]["components"]
            self.assertTrue(
                components["netease:block_entity"].get("tick"),
                "%s 应该开启 tick" % (device_id,),
            )

    def test_baseband_does_not_tick(self):
        """基带靠事件驱动，不该逐 tick 扫描。"""
        for device_id in (
            "endernet:network_baseband_8",
            "endernet:network_baseband_16",
            "endernet:network_baseband_32",
        ):
            components = self.read_block_json(device_id)["minecraft:block"]["components"]
            self.assertFalse(components["netease:block_entity"].get("tick"), device_id)

    def test_textures_component_points_at_terrain_key(self):
        for device_id in self.all_block_ids:
            components = self.read_block_json(device_id)["minecraft:block"]["components"]
            for face, instance in components["minecraft:material_instances"].items():
                texture = instance["texture"]
                self.assertIn(
                    texture,
                    self.terrain_data,
                    "%s 的 %s 面引用了未登记的地形贴图 %s" % (device_id, face, texture),
                )

    def test_material_instances_follow_the_layout(self):
        """各布局有固定的贴图名，测试**独立写出**期望值，不从生成器反推。

        - `uniform`：只有 `*`，指向 `<短名>_all`；
        - `front`：north 是 `<短名>_front`，其余面是通用机壳；
        - `port`：up 是 top，down 是 bottom，四周是 side；
        - `model`：只有 `*`，指向 `<基名>_model`。
        """
        for device_id in self.block_ids:
            components = self.read_block_json(device_id)["minecraft:block"]["components"]
            actual = dict(
                (face, item["texture"])
                for face, item in components["minecraft:material_instances"].items()
            )
            name = short_name(device_id)
            layout = declared_layouts()[device_id]
            if layout == "uniform":
                expected = {"*": "endernet:%s_all" % name}
            elif layout == "model":
                expected = {"*": "endernet:%s_model" % declared_models()[device_id][1]}
            elif layout == "port":
                side = "endernet:%s_side" % name
                expected = {"*": side, "up": "endernet:%s_top" % name,
                            "down": "endernet:%s_bottom" % name,
                            "north": side, "south": side, "east": side, "west": side}
            else:
                side = "endernet:common_device_side"
                expected = {
                    "*": side,
                    "up": "endernet:common_device_top",
                    "down": "endernet:common_device_bottom",
                    "north": "endernet:%s_front" % name,
                    "south": side,
                    "east": side,
                    "west": side,
                }
            self.assertEqual(actual, expected, device_id)

    def test_every_device_declares_a_layout(self):
        self.assertEqual(sorted(declared_layouts()), self.block_ids)

    def test_rotating_layouts_turn_with_the_facing(self):
        """正面与模型布局必须带朝向 trait，并为四个朝向各写一条旋转。

        数值与 SkyblueTech 逐字一致：正面画在 north，`y_rotation_offset = 180`，
        south 180 / north 0 / east -90 / west 90。少一条，那个朝向放下去正面就朝错。
        """
        expected = {"south": 180, "north": 0, "east": -90, "west": 90}
        for device_id in self.block_ids:
            block = self.read_block_json(device_id)["minecraft:block"]
            # 外观状态（在线 / 离线）的排列另有用例，这里只看朝向那几条
            permutations = [
                permutation for permutation in block.get("permutations", [])
                if "minecraft:cardinal_direction" in permutation["condition"]
            ]
            if declared_layouts()[device_id] in ("uniform", "port"):
                self.assertEqual(permutations, [], device_id)
                continue
            trait = block["description"]["traits"]["minecraft:placement_direction"]
            self.assertEqual(trait["enabled_states"], ["minecraft:cardinal_direction"], device_id)
            self.assertEqual(trait["y_rotation_offset"], 180.0, device_id)
            rotations = {}
            for permutation in permutations:
                facing = permutation["condition"].split("==")[1].strip().strip("'")
                rotation = permutation["components"]["minecraft:transformation"]["rotation"]
                self.assertEqual((rotation[0], rotation[2]), (0, 0), device_id)
                rotations[facing] = rotation[1]
            self.assertEqual(rotations, expected, device_id)

    def test_front_blocks_use_the_full_block_geometry(self):
        for device_id in self.block_ids:
            if declared_layouts()[device_id] not in ("front", "port"):
                continue
            components = self.read_block_json(device_id)["minecraft:block"]["components"]
            self.assertEqual(
                components["minecraft:geometry"],
                {"identifier": "minecraft:geometry.full_block"},
                device_id,
            )

    def test_item_port_textures_rotate_together_in_all_six_directions(self):
        expected = {"north": [-90, 0, 0], "south": [90, 0, 0],
                    "east": [0, 0, -90], "west": [0, 0, 90],
                    "up": [0, 0, 0], "down": [180, 0, 0]}
        for device_id in ("endernet:bus_item_input", "endernet:bus_item_output"):
            block = self.read_block_json(device_id)["minecraft:block"]
            self.assertEqual(declared_layouts()[device_id], "port")
            rotations = {}
            for permutation in block["permutations"]:
                if "minecraft:facing_direction" not in permutation["condition"]:
                    continue
                facing = permutation["condition"].split("==")[1].strip().strip("'")
                rotations[facing] = permutation["components"]["minecraft:transformation"]["rotation"]
            self.assertEqual(rotations, expected, device_id)
            # RP fallback 与 BP 模型同样声明三种贴图，不能残留已删除的 all。
            textures = self.blocks_json[device_id]["textures"]
            self.assertEqual(textures["up"], device_id + "_top")
            self.assertEqual(textures["down"], device_id + "_bottom")
            for face in ("north", "south", "east", "west"):
                self.assertEqual(textures[face], device_id + "_side")
            self.assertNotIn(device_id + "_all", self.terrain_data)
            self.assertNotIn(device_id + "_all_offline", self.terrain_data)

    def test_item_port_side_arrows_follow_the_transfer_axis_on_every_face(self):
        """检查 UV 的图片方向和实际面法线，避免只验正面位置漏掉四周箭头。

        原生 full_block 四周图片的下方都是 -Y，上下面图片的下方沿 Z。
        存货口原图箭头向下（top → bottom），取货口原图箭头向上（bottom → top）。
        """
        from math import cos, sin, radians

        normals = {"up": (0, 1, 0), "down": (0, -1, 0),
                   "north": (0, 0, -1), "south": (0, 0, 1),
                   "east": (1, 0, 0), "west": (-1, 0, 0)}
        image_down = dict((face, (0, -1, 0)) for face in ("north", "south", "east", "west"))
        image_down.update({"up": (0, 0, 1), "down": (0, 0, -1)})

        def rotate(vector, angles):
            x, y, z = vector
            for axis, angle in enumerate(angles):
                c, s = cos(radians(angle)), sin(radians(angle))
                if axis == 0:
                    y, z = y * c - z * s, y * s + z * c
                elif axis == 1:
                    x, z = x * c + z * s, -x * s + z * c
                else:
                    x, y = x * c - y * s, x * s + y * c
            return tuple(int(round(value)) for value in (x, y, z))

        for device_id, sign in (("endernet:bus_item_input", -1),
                                ("endernet:bus_item_output", 1)):
            block = self.read_block_json(device_id)["minecraft:block"]
            materials = [block["components"]["minecraft:material_instances"]]
            materials.extend(p["components"]["minecraft:material_instances"]
                             for p in block["permutations"]
                             if "minecraft:material_instances" in p["components"])
            for permutation in block["permutations"]:
                if "minecraft:facing_direction" not in permutation["condition"]:
                    continue
                facing = permutation["condition"].split("==")[1].strip().strip("'")
                angles = permutation["components"]["minecraft:transformation"]["rotation"]
                for instances in materials:
                    # 离线那一套是同样三张图的 `_offline` 变体，箭头方向一样要对
                    plain = dict((face, instances[face]["texture"].replace("_offline", "")) for face in normals)
                    side_faces = [face for face in normals if plain[face] == device_id + "_side"]
                    self.assertEqual(len(side_faces), 4)
                    for face in normals:
                        texture = plain[face]
                        context = (device_id, facing, face)
                        if texture == device_id + "_top":
                            self.assertEqual(rotate(normals[face], angles), normals[facing], context)
                        elif texture == device_id + "_bottom":
                            self.assertEqual(rotate(normals[face], angles),
                                             tuple(-v for v in normals[facing]), context)
                    for face in side_faces:
                        # 图片下方为存货箭头方向，图片上方为取货箭头方向。
                        arrow = tuple(-sign * v for v in image_down[face])
                        self.assertEqual(rotate(arrow, angles),
                                         tuple(sign * v for v in normals[facing]),
                                         (device_id, facing, face))


class TestBlockModels(AssetFixture):
    """自定义模型：行为包引用的几何体必须真的在资源包里，且贴图尺寸对得上。"""

    def geometry_of(self, device_id):
        base = declared_models()[device_id][1]
        path = os.path.join(RP_ROOT, "models", "blocks", base + ".geo.json")
        self.assertTrue(os.path.isfile(path), path)
        return read_json(path)

    def test_block_points_at_an_existing_geometry(self):
        for device_id, (identifier, _base) in sorted(declared_models().items()):
            components = self.read_block_json(device_id)["minecraft:block"]["components"]
            self.assertEqual(components["minecraft:geometry"], {"identifier": identifier})
            geometries = self.geometry_of(device_id)["minecraft:geometry"]
            names = [g["description"]["identifier"] for g in geometries]
            self.assertEqual(names, [identifier], device_id)

    def test_geometry_format_is_one_the_netease_runtime_loads(self):
        """`1.21.110`（Blockbench 默认导出）在网易运行时上没有证据能加载；

        SkyblueTech 在同一环境里实际用的是 1.12.0 / 1.21.0 / 1.21.70，
        其中带逐面 `uv_rotation` 的模型用的是 1.21.0 与 1.21.70。
        """
        for device_id in sorted(declared_models()):
            version = self.geometry_of(device_id)["format_version"]
            self.assertIn(version, ("1.12.0", "1.21.0", "1.21.70"), device_id)

    def test_model_texture_size_matches_the_geometry(self):
        for device_id, (_identifier, base) in sorted(declared_models().items()):
            description = self.geometry_of(device_id)["minecraft:geometry"][0]["description"]
            path = os.path.join(RP_ROOT, "textures", "endernet", "models", base + ".png")
            self.assertTrue(os.path.isfile(path), path)
            self.assertEqual(
                png_size(path),
                (description["texture_width"], description["texture_height"]),
                device_id,
            )

    def test_model_block_lets_light_through(self):
        """非整块模型若挡光，凹进去的部分会落在自己的阴影里发黑。"""
        for device_id in sorted(declared_models()):
            components = self.read_block_json(device_id)["minecraft:block"]["components"]
            self.assertEqual(components.get("minecraft:light_dampening"), 0, device_id)


class TestResourcePackMapping(AssetFixture):
    def test_blocks_json_covers_every_device(self):
        missing = [d for d in self.all_block_ids if d not in self.blocks_json]
        self.assertEqual(missing, [], "blocks.json 缺少：%r" % (missing,))

    def test_blocks_json_texture_keys_are_registered(self):
        """六面同图写一个键；正面布局逐面写；模型方块不写（照 SkyblueTech 充电器）。"""
        for device_id in self.block_ids:
            entry = self.blocks_json[device_id]
            layout = declared_layouts()[device_id]
            if layout == "model":
                self.assertNotIn("textures", entry, device_id)
                continue
            textures = entry["textures"]
            if layout == "uniform":
                textures = {"*": textures}
            else:
                self.assertEqual(
                    sorted(textures), ["down", "east", "north", "south", "up", "west"], device_id
                )
            for face, key in sorted(textures.items()):
                self.assertIsNotNone(
                    key, "%s 的 %s 面贴图为 null，游戏内会显示为缺失贴图" % (device_id, face)
                )
                self.assertIn(key, self.terrain_data, "%s.%s -> %s 未登记" % (device_id, face, key))

    def test_ui_textures_of_this_pack_exist(self):
        """界面 JSON 引用本模组的贴图时，文件必须真的在。

        2026-11-05 之前，四个接口界面的装饰带引用了 `devices/network_baseband_8`；
        贴图改名后这里不会报错，界面上只是静默缺图——这条测试就是为它加的。
        原版贴图（`textures/ui/...`）不在本资源包里，不查。
        """
        missing = []
        for name, full in iter_ui_files():
            with io.open(full, encoding="utf-8") as handle:
                text = handle.read()
            for path in sorted(set(UI_TEXTURE_PATTERN.findall(text))):
                base = os.path.join(RP_ROOT, *path.split("/"))
                if not any(os.path.isfile(base + ext) for ext in (".png", ".jpg", ".tga")):
                    missing.append((name, path))
        self.assertEqual(missing, [], "界面引用了不存在的贴图：%r" % (missing,))

    def test_terrain_entries_have_texture_paths(self):
        for key, entry in self.terrain_data.items():
            self.assertIn("textures", entry, key)
            self.assertTrue(entry["textures"], key)

    def test_every_referenced_texture_file_exists(self):
        """贴图路径必须真的落到文件上，且设备贴图不能含全透明/空白像素，否则游戏里是紫黑块或黑洞。"""
        sys.path.insert(0, os.path.join(REPO, "scripts"))
        from _png import read_png
        missing = []
        transparent_devices = []
        for key, entry in self.terrain_data.items():
            value = entry["textures"]
            paths = value if isinstance(value, list) else [value]
            for path in paths:
                full = os.path.join(RP_ROOT, path.replace("/", os.sep) + ".png")
                if not os.path.isfile(full):
                    missing.append((key, path))
                elif path.startswith("textures/endernet/devices/"):
                    rows = read_png(full)
                    if any(px[3] < 255 for row in rows for px in row):
                        transparent_devices.append((key, path))
        self.assertEqual(missing, [], "地形贴图缺少文件：%r" % (missing,))
        self.assertEqual(transparent_devices, [], "不透明设备贴图含透明像素：%r" % (transparent_devices,))

    def test_no_unreferenced_device_textures(self):
        """设备贴图与多方块贴图目录里不应有没人引用的散图。"""
        used = set()
        used_mb = set()
        for entry in self.terrain_data.values():
            value = entry["textures"]
            paths = value if isinstance(value, list) else [value]
            for path in paths:
                if path.startswith("textures/endernet/devices/"):
                    used.add(os.path.basename(path) + ".png")
                elif path.startswith("textures/endernet/multiblocks/"):
                    used_mb.add(os.path.basename(path) + ".png")
        present = set(
            name for name in os.listdir(TEXTURE_DIR) if name.endswith(".png")
        )
        self.assertEqual(present - used, set(), "存在未被引用的设备贴图")
        mb_dir = os.path.join(RP_ROOT, "textures", "endernet", "multiblocks")
        if os.path.isdir(mb_dir):
            present_mb = set(name for name in os.listdir(mb_dir) if name.endswith(".png"))
            self.assertEqual(present_mb - used_mb, set(), "存在未被引用的多方块贴图")

    def test_every_multiblock_block_belongs_to_its_creative_group(self):
        """全部多方块组件均已归入对应的创造模式折叠组，且组名与中文名匹配。"""
        group_path = os.path.join(REPO, "endernet_bp", "netease_group", "endernet_group_config.json")
        by_name = dict((g["group_name"], g["list"]) for g in read_json(group_path)["groups"])
        for suffix, _label, icon_short in MULTIBLOCK_GROUPS:
            gname = "itemGroup.name." + suffix
            self.assertIn(gname, by_name, "缺少多方块折叠组：%s" % gname)
            expected = [spec.id for spec in MULTIBLOCK_BLOCKS if spec.group == suffix]
            self.assertEqual(by_name[gname], expected, gname)
            self.assertIn("endernet:" + icon_short, expected, gname)

    def test_json_files_are_valid_utf8(self):
        for path in (RP_BLOCKS, RP_TERRAIN):
            with io.open(path, "r", encoding="utf-8") as handle:
                json.load(handle)


class TestLocalisation(AssetFixture):
    """方块在游戏里要有中文名，否则创造栏里显示的是标识符。"""

    @classmethod
    def setUpClass(cls):
        AssetFixture.setUpClass()
        path = os.path.join(RP_ROOT, "texts", "zh_CN.lang")
        cls.lang = {}
        with io.open(path, "r", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                cls.lang[key.strip()] = value.strip()

    def test_every_block_has_a_display_name(self):
        missing = [
            device_id
            for device_id in self.all_block_ids
            if ("tile.%s.name" % device_id) not in self.lang
        ]
        self.assertEqual(missing, [], "缺少中文名：%r" % (missing,))

    def test_display_names_are_not_identifiers(self):
        for device_id in self.all_block_ids:
            name = self.lang["tile.%s.name" % device_id]
            self.assertTrue(name, device_id)
            self.assertNotEqual(name, device_id, "%s 的名字没有本地化" % device_id)

    def test_part_holder_name_is_the_definition_label(self):
        """面板底座不进创造栏，玩家只在准星提示、破坏进度里看到它的名字；与定义表同一个叫法。"""
        self.assertEqual(self.holder_ids, ["endernet:part_holder"])
        for device_id in self.holder_ids:
            self.assertEqual(
                self.lang["tile.%s.name" % device_id], self.definitions.get(device_id).label
            )

    def test_part_names_are_the_definition_labels(self):
        """终端面板是方块物品，名字走 `tile.` 键，与定义表同一个叫法。"""
        for spec in self.part_specs:
            self.assertEqual(self.lang["tile.%s.name" % spec.id], spec.label, spec.id)

    def test_no_orphan_lang_entries(self):
        known = set("tile.%s.name" % d for d in self.all_block_ids)
        orphans = set(
            key for key in self.lang
            if key.startswith("tile.endernet:") and key not in known
        )
        self.assertEqual(orphans, set(), "存在已删除方块的语言条目")


class TestCreativeTab(AssetFixture):
    def test_category_matches_creative_tab_config(self):
        """方块分类必须与创造栏配置的 name 一致，否则方块不会出现在该分页下。

        面板底座除外：它没有对应物品、只由脚本放置，**刻意**不进创造栏（见下一条）。
        """
        tab_path = os.path.join(REPO, "endernet_bp", "netease_tab",
                                "endernet_category_config.json")
        tab = read_json(tab_path)
        names = set(category["name"] for category in tab["category"])
        for device_id in self.all_block_ids:
            if device_id in self.holder_ids:
                continue
            payload = self.read_block_json(device_id)
            category = payload["minecraft:block"]["description"]["category"]
            self.assertIn(
                category, names,
                "%s 的分类 %s 不在创造栏配置里" % (device_id, category),
            )

    def test_part_holder_stays_out_of_the_creative_tab(self):
        """`"category": "none"`（照 SkyblueTech 的 `skybluetech_flowing_brine.json`）。"""
        self.assertTrue(self.holder_ids)
        for device_id in self.holder_ids:
            payload = self.read_block_json(device_id)
            self.assertEqual(payload["minecraft:block"]["description"]["category"], "none")

    def test_creative_tab_icon_exists(self):
        """分页图标如果非空，必须指向资源包里真实存在的 png。"""
        tab_path = os.path.join(REPO, "endernet_bp", "netease_tab",
                                "endernet_category_config.json")
        tab = read_json(tab_path)
        for category in tab["category"]:
            icon = category.get("icon", "")
            self.assertTrue(icon, "分页 %s 未配置图标" % category["name"])
            png_path = os.path.join(RP_ROOT, icon + ".png")
            self.assertTrue(
                os.path.isfile(png_path),
                "分页 %s 的图标文件不存在：%s" % (category["name"], png_path),
            )

    def test_creative_groups_valid_and_localized(self):
        """创造栏分组需满足网易引擎约束：每组至少 2 项、图标在组内、成员唯一且可显示、有中文名。"""
        group_path = os.path.join(REPO, "endernet_bp", "netease_group",
                                  "endernet_group_config.json")
        config = read_json(group_path)
        groups = config.get("groups", [])
        self.assertTrue(groups, "netease_group 至少应包含一个分组")

        lang_path = os.path.join(RP_ROOT, "texts", "zh_CN.lang")
        lang = {}
        with io.open(lang_path, "r", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                lang[key.strip()] = value.strip()

        creative_ids = (
            (set(self.all_block_ids) - set(self.holder_ids))
            | (set(self.item_ids) - {"endernet:encoded_template"})
        )
        seen_groups = set()
        seen_items = {}
        for group in groups:
            name = group["group_name"]
            items = group["list"]
            icon = group["icon"]
            self.assertTrue(
                name.startswith("itemGroup.name.endernet_"),
                "分组名必须带 endernet_ 前缀以避开原版保留名：%s" % name,
            )
            self.assertNotIn(name, seen_groups, "重复分组名：%s" % name)
            seen_groups.add(name)
            self.assertIn(name, lang, "分组缺少中文名：%s" % name)
            self.assertTrue(lang[name], "分组中文名为空：%s" % name)
            self.assertGreaterEqual(
                len(items), 2, "分组 %s 少于 2 项会注册失败" % name
            )
            self.assertIn(
                icon, items, "分组 %s 的图标 %s 必须在 list 内" % (name, icon)
            )
            for item_id in items:
                self.assertIn(
                    item_id, creative_ids,
                    "分组 %s 包含无效或非创造栏成员：%s" % (name, item_id),
                )
                self.assertNotIn(
                    item_id, seen_items,
                    "成员 %s 同时出现在 %s 与 %s" % (item_id, seen_items.get(item_id), name),
                )
                seen_items[item_id] = name


def declared_containers():
    """`gen_blocks.CONTAINERS` 的读数。

    **不另抄一份清单。** 生成器里那张表是唯一的声明处，测试从它派生——
    两边各写一份的话，新增一个容器方块时测试会照样通过，而它本来要防的
    正是「声明与产物对不上」。
    """
    scripts_dir = os.path.join(REPO, "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import gen_blocks

    out = dict(gen_blocks.CONTAINERS)
    out.update((spec.id, (spec.screen, Value(spec.slots))) for spec in MACHINE_BLOCKS)
    out.update(
        (block_id, (screen, Value(slots)))
        for block_id, (screen, slots) in gen_blocks.MULTIBLOCK_CONTAINERS.items()
    )
    return out


#: 引擎的容器集合名，公共网格和显式索引槽模板都提供该集合上下文。
ENGINE_CONTAINER_COLLECTION = "netease_container"

#: 网格、原生单槽和带显式索引的单槽包装模板。
#:
#: 短名与全名都收：控件键写成 `X@ns.template`，两侧各自可能被省略。
ENGINE_CONTAINER_TEMPLATES = frozenset(
    [
        "container_grid_items",
        "container_grid_item",
        "endernet_container_common.container_grid_items",
        "endernet_container_common.container_grid_item",
        "indexed_container_slot",
        "endernet_container_common.indexed_container_slot",
    ]
)


def _iter_dicts(node, out):
    """收集 payload 中全部 dict 节点（键与列表都下探）。"""
    if isinstance(node, dict):
        out.append(node)
        for value in node.values():
            _iter_dicts(value, out)
    elif isinstance(node, list):
        for value in node:
            _iter_dicts(value, out)


def _instantiates_engine_container_template(key):
    """`X@ns.template` 形式的控件键是否指向引擎容器集合的模板。"""
    local, _, template = key.partition("@")
    return (
        local in ENGINE_CONTAINER_TEMPLATES or template in ENGINE_CONTAINER_TEMPLATES
    )


def screens_rendering_the_engine_container():
    """`命名空间 -> 界面文件名`：哪些界面画了引擎的 `netease_container` 集合。

    不能只查 `collection_name` 字面量：设备界面可能直接声明集合，
    也可能继承公共网格或单槽模板，由模板提供集合上下文。

    只算「界面」：公共模板文件没有 `main` 屏幕，不计入。
    """
    drawn = {}
    for name, full in iter_ui_files():
        payload = read_json(full)
        namespace = payload.get("namespace")
        if not namespace:
            continue
        if not any(key == "main" or key.startswith("main@") for key in payload):
            continue
        nodes = []
        _iter_dicts(payload, nodes)
        for node in nodes:
            if node.get("collection_name") == ENGINE_CONTAINER_COLLECTION:
                drawn[namespace] = name
                break
            if any(_instantiates_engine_container_template(key) for key in node):
                drawn[namespace] = name
                break
    return drawn


#: 声明了容器组件、但界面上**刻意不画**引擎集合的设备。
#:
#: 只有两个流体口。它们挂的是 User 2026-09-29 指定的**占位**容器：
#: 1 格，装的是**物品**，与流体无关（引擎根本没有流体容器，真实流体适配属
#: 13-03）。界面上不画那个集合是刻意的——画出来玩家会看见一个和流体毫无
#: 关系的物品格，比不画更糟。由
#: `test_fluid_port_containers_stay_hidden_from_the_screen` 单独钉住。
UI_HIDDEN_CONTAINERS = frozenset(
    ["endernet:bus_fluid_input", "endernet:bus_fluid_output", "endernet:bus_fluid_io"]
)


def declared_container_namespaces():
    """声明了容器组件的设备所用**全部**界面的命名空间（含刻意隐藏的两个）。"""
    return set(screen.partition(".")[0] for screen, _ in declared_containers().values())


def visible_container_namespaces():
    """声明了容器组件、且界面上**应该**画出集合的那些界面命名空间。

    即从 `declared_container_namespaces()` 里去掉 `UI_HIDDEN_CONTAINERS`。
    """
    return set(
        screen.partition(".")[0]
        for device_id, (screen, _) in declared_containers().items()
        if device_id not in UI_HIDDEN_CONTAINERS
    )


class TestBlockContainers(AssetFixture):
    """声明了 `netease:block_container` 的方块：组件、槽数与屏幕名三者必须对得上。

    这里只验证「资源声明正确」，**不验证它在游戏里真的能打开**——那件事
    只能在真机上定论，属交付说明的未验证项。
    """

    def components(self, device_id):
        return self.read_block_json(device_id)["minecraft:block"]["components"]

    def container_of(self, device_id):
        return self.components(device_id)["netease:block_container"]

    def test_container_set_matches_the_generator(self):
        """**容器方块的集合必须恰好是生成器声明的那几个。**

        两个方向都要查：产物多了一个（懒得改生成器、手改了 JSON）会让一台
        设备莫名其妙变成可开箱的方块；少了一个则是容器压进方块却没生效，
        表现为「外部物流放进去的东西不见了」。
        """
        declared = set(declared_containers())
        present = set(
            device_id
            for device_id in self.block_ids + self.machine_ids + self.multiblock_ids
            if "netease:block_container" in self.components(device_id)
        )
        self.assertEqual(present, declared)

    def test_container_size_matches_the_domain_definition(self):
        """界面格数、领域层槽数、方块容器格数必须是同一个数。

        分成三份的话会出现「界面上能放 10 格、领域层只认 8 格」，
        而那种错误在离线测试里不会有任何征兆。
        """
        for device_id, (_, size_value) in sorted(declared_containers().items()):
            self.assertEqual(
                self.container_of(device_id)["container_size"],
                size_value.value,
                device_id,
            )

    def test_container_requires_the_netease_container_base_block(self):
        """声明了容器组件却不设 base_block，引擎不会按自定义容器处理它。"""
        for device_id in sorted(declared_containers()):
            description = self.read_block_json(device_id)["minecraft:block"]["description"]
            self.assertEqual(description.get("base_block"), "netease_container", device_id)

    def test_the_storage_driver_is_still_a_container(self):
        """**独立于生成器的断言。** 其余几条都从 `gen_blocks.CONTAINERS`
        派生期望值，因此把驱动器那一项从生成器里删掉之后它们照样全绿——
        而驱动器必须是容器（05 的介质槽位就存在那个方块容器里）。
        这里把这条**钉死在测试里**，不让它跟着生成器一起漂走。
        """
        self.assertIn("netease:block_container", self.components(DRIVER))
        self.assertEqual(
            self.container_of(DRIVER)["container_size"],
            STORAGE_DRIVER_SLOT_COUNT.value,
        )

    def test_every_declared_container_is_a_known_device(self):
        for device_id in sorted(declared_containers()):
            self.assertIn(device_id, self.block_ids + self.machine_ids + self.multiblock_ids)

    def test_non_container_blocks_have_neither_component_nor_base_block(self):
        """没声明容器的设备不该顺手获得容器组件——那会让它们变成可开箱的方块。"""
        for device_id in self.block_ids:
            if device_id in declared_containers():
                continue
            self.assertNotIn(
                "netease:block_container", self.components(device_id), device_id
            )
            description = self.read_block_json(device_id)["minecraft:block"]["description"]
            self.assertNotIn("base_block", description, device_id)

    def test_screen_name_resolves_to_a_real_screen(self):
        """`screen_name` 形如 `namespace.screenName`，两边都得真的存在。

        写错不会报错，只会让玩家右键时打开一个空界面。

        **不按文件名拼路径**：文件名虽是命名空间去掉 `endernet_`（`endernet_storage_driver`
        → `storage_driver.json`），所在的分组目录（`ui/endernet/storage/`）却拼不出来。
        因此按 `_ui_defs.json` 登记的清单逐个找命名空间。
        """
        registry = read_json(os.path.join(RP_UI, "_ui_defs.json"))
        screens = {}
        for relative in registry["ui_defs"]:
            path = os.path.join(RP_ROOT, relative.replace("/", os.sep))
            payload = read_json(path)
            namespace = payload.get("namespace")
            if namespace:
                screens[namespace] = (path, payload)

        for device_id, (screen_name, _) in sorted(declared_containers().items()):
            namespace, _, screen = screen_name.partition(".")
            self.assertTrue(
                namespace and screen,
                "%s 的 screen_name 应形如 namespace.screen：%r" % (device_id, screen_name),
            )
            found = screens.get(namespace)
            self.assertIsNotNone(
                found, "没有命名空间为 %s 的界面文件（%s）" % (namespace, device_id)
            )
            path, payload = found
            # 屏幕可以在定义处写 `main@common.inventory_screen_common` 继承原型，
            # 而外部引用只写 `namespace.main`。因此前缀匹配才是正确的判定。
            names = set(payload)
            self.assertTrue(
                screen in names or any(name.startswith(screen + "@") for name in names),
                "%s 里没有名为 %s 的屏幕（现有：%s）"
                % (
                    path,
                    screen,
                    ", ".join(sorted(n for n in names if not n.startswith("_"))[:8]),
                ),
            )

    def test_medium_bay_slots_have_native_collection_context(self):
        common = read_json(os.path.join(
            RP_UI, "endernet", "common", "container_common.json"))
        wrapper = common["indexed_container_slot"]
        self.assertEqual(wrapper["type"], "stack_panel")
        self.assertEqual(wrapper["collection_name"], ENGINE_CONTAINER_COLLECTION)
        slot = wrapper["controls"][0][
            "slot@endernet_container_common.container_grid_item"]
        self.assertEqual(slot["collection_index"], "$container_slot_index")
        for name, size in (("transcriber", 8), ("storage_transfer", 4)):
            payload = read_json(os.path.join(
                RP_UI, "endernet", "storage", name + ".json"))
            nodes = []
            _iter_dicts(payload, nodes)
            indices = []
            for node in nodes:
                # A plain panel cannot supply collection context to its children.
                if node.get("type") == "panel":
                    self.assertNotIn("collection_name", node, name)
                for key, value in node.items():
                    if key.startswith("medium_"):
                        self.assertTrue(key.endswith(
                            "@endernet_container_common.indexed_container_slot"), key)
                        self.assertNotIn("collection_index", value, key)
                        indices.append(value["$container_slot_index"])
            self.assertEqual(sorted(indices), list(range(size)), name)

    def test_container_screens_actually_render_the_engine_collection(self):
        """声明了容器组件的方块，其界面必须真的画了 `netease_container` 集合。

        这条是**真不变量**：容器组件让引擎把方块实体的数据填进那个集合，
        界面不画它，这批数据在界面上就没有出口——表现是「箱子里有东西，
        打开却是空界面」，而离线门禁本来对此毫无征兆。上面几条只比对
        组件与领域层的数字，管不到界面画了什么。

        **例外只有两个流体口**（`UI_HIDDEN_CONTAINERS`）：它们的容器是占位，
        界面上刻意不画；那两台由下面那条**反向**断言单独管，不在这里放行后
        就不管了。

        注意本断言**只查画没画，不查格数**。2026-09-29 修掉的那次分叉
        （存货口界面 5 格／文档 9 格）正是从这个缺口漏过去的。
        """
        missing = visible_container_namespaces() - set(
            screens_rendering_the_engine_container()
        )
        self.assertEqual(
            missing,
            set(),
            "以下界面声明了容器组件却没画 %s 集合：%s"
            % (ENGINE_CONTAINER_COLLECTION, sorted(missing)),
        )

    def test_fluid_port_containers_stay_hidden_from_the_screen(self):
        """两个流体口的占位容器**必须不出现在界面上**。

        这是 User 2026-09-29 明确要求的「界面内隐藏」。理由不是审美：那 1 格
        是**物品**容器（引擎没有流体容器），真画到流体界面上，玩家会看见一个
        与流体毫无关系、又能真放东西的物品格——比没有更糟。

        与上一条相反，这里钉的是**反向**不变量：谁把那两台界面的
        `netease_container` 集合画上去，都会在此被拦下，去面对「流体口的容器
        到底该不该可见」这个仍属 13-03 的问题。
        """
        drawn = screens_rendering_the_engine_container()
        self.assertTrue(UI_HIDDEN_CONTAINERS.issubset(set(declared_containers())))
        for device_id in sorted(UI_HIDDEN_CONTAINERS):
            screen_name, _ = declared_containers()[device_id]
            namespace = screen_name.partition(".")[0]
            self.assertNotIn(
                namespace,
                drawn,
                "%s 的容器是刻意隐藏的，界面 %s 不该画 %s 集合"
                % (device_id, namespace, ENGINE_CONTAINER_COLLECTION),
            )

    def test_screens_rendering_the_engine_collection_without_a_container_block(self):
        """**画了引擎集合却没有容器方块**的界面：今天必须是空的。

        2026-09-29 之前这里钉着三个界面（存货口／取货口／内存槽）——它们画了
        `netease_container` 集合却没有容器组件，那些格子（5／5／10 格）因此
        没有任何权威数据源。User 当天定案「不是终端类方块且能存储物品且有 UI
        有物品槽的都要有网易容器」，三台都补上了组件，差异清零。

        断言留在 `== set()` 而不是删掉：**下一次**再出现「界面画了集合、方块
        没有容器」时，这里会立刻拦下。给方块加容器会一并改变 06/12 的语义
        （方块实体从此有 `Items`、外部模组可存取），属玩法定案，不由测试替选。
        """
        self.assertEqual(
            set(screens_rendering_the_engine_container())
            - declared_container_namespaces(),
            set(),
        )


class TestItemResources(AssetFixture):
    """物品（介质与样板）的行为包定义、资源包定义、图集与贴图必须四者齐全。"""

    def test_every_item_has_behavior_and_resource_json(self):
        missing = []
        for item_id in self.item_ids:
            name = item_file_name(item_id)
            for directory in (BP_ITEMS, RP_ITEMS):
                if not os.path.isfile(os.path.join(directory, name)):
                    missing.append(os.path.join(directory, name))
        self.assertEqual(missing, [], "缺少物品 JSON：%r" % (missing,))

    def test_no_orphan_item_json(self):
        known = set(item_file_name(m) for m in self.item_ids)
        for directory in (BP_ITEMS, RP_ITEMS):
            present = set(n for n in os.listdir(directory) if n.endswith(".json"))
            self.assertEqual(present - known, set(), "%s 存在定义表之外的物品 JSON" % directory)

    def test_item_identifiers_match_file_names(self):
        for item_id in self.item_ids:
            for directory in (BP_ITEMS, RP_ITEMS):
                payload = read_json(os.path.join(directory, item_file_name(item_id)))
                identifier = payload["minecraft:item"]["description"]["identifier"]
                self.assertEqual(identifier, item_id)

    def test_stack_limits_match_the_definition_table(self):
        """堆叠上限与定义表逐项一致。

        **写成「与定义表一致」而不是「都等于 1」**：后者会在玩法数值一改时
        先红一次、然后被人顺手改成常数，那条断言就再也拦不住「定义表改了、
        生成物没跟上」。

        介质取 1（要携带自己的身份与内容／配方编码在 `userData` 里）；
        工厂样板由 User 2026-10-02 定为 64（样板终端的输入槽要能一次放一叠），
        代价是一条尚未验证的引擎风险，见 `plans/items.md` 的样板一节。
        """
        for spec in self.item_specs:
            payload = read_json(os.path.join(BP_ITEMS, item_file_name(spec.id)))
            self.assertEqual(
                payload["minecraft:item"]["components"]["minecraft:max_stack_size"],
                getattr(spec, "max_stack_size", 1),
                spec.id,
            )

    def test_tunnel_is_a_display_block_with_the_default_screen(self):
        """P2P 网络隧道与终端面板一样是展示方块（物品栏显示 3D 面板），几何用默认面板的屏幕。"""
        tunnel = "endernet:p2p_network_tunnel"
        self.assertIn(tunnel, self.part_ids)
        components = self.read_block_json(tunnel)["minecraft:block"]["components"]
        self.assertEqual(components["minecraft:geometry"], "geometry.endernet.p2p_network_tunnel")
        self.assertTrue(os.path.isfile(os.path.join(RP_ROOT, "models", "blocks",
                                                    "p2p_network_tunnel.geo.json")))
        self.assertFalse(os.path.isfile(os.path.join(BP_ITEMS, item_file_name(tunnel))))

    def test_part_items_are_display_blocks(self):
        """终端面板是方块物品（2026-11-10 方案 B）：没有物品 JSON，只有同名的展示方块；
        堆叠照方块物品默认的 64，同整方块终端。面板物品不带身份数据，挂上光缆之后的状态按
        「位置 + 面」记，堆叠不会混掉谁的东西。P2P 网络隧道同样（2026-11-13）。"""
        self.assertEqual(len(self.part_ids), 5)
        for part_id in self.part_ids:
            self.assertFalse(os.path.isfile(os.path.join(BP_ITEMS, item_file_name(part_id))),
                             part_id)
            self.assertFalse(os.path.isfile(os.path.join(RP_ITEMS, item_file_name(part_id))),
                             part_id)
            self.assertNotIn(part_id, self.item_texture_data)
            payload = self.read_block_json(part_id)
            self.assertNotIn("minecraft:max_stack_size", payload["minecraft:block"]["components"])

    def test_wrench_does_not_stack(self):
        payload = read_json(os.path.join(BP_ITEMS, item_file_name("endernet:network_wrench")))
        self.assertEqual(payload["minecraft:item"]["components"]["minecraft:max_stack_size"], 1)

    def test_only_factory_template_is_registered_with_stack_limit_64(self):
        """仅注册工厂样板，保留堆叠上限 64。"""
        self.assertFalse(self.definitions.has_template("endernet:crafting_template"))
        factory = self.definitions.get_template("endernet:encoded_template")
        self.assertEqual(factory.max_stack_size, 64)

    def test_items_carry_a_tip(self):
        """物品说明里要有内容：样板是塞在容器里的实物，玩家只能靠悬停分辨。"""
        for item_id in self.item_ids:
            payload = read_json(os.path.join(BP_ITEMS, item_file_name(item_id)))
            tip = payload["minecraft:item"]["components"]["netease:customtips"]["value"]
            self.assertTrue(tip.strip(), item_id)

    def test_part_items_carry_a_tip(self):
        """面板展示方块均带简短说明，且与其它方块一样使用 netease:custom_tips。"""
        self.assertEqual(len(self.part_ids), 5)
        for part_id in self.part_ids:
            components = self.read_block_json(part_id)["minecraft:block"]["components"]
            self.assertIn("netease:custom_tips", components, part_id)
            self.assertTrue(components["netease:custom_tips"]["value"].strip(), part_id)
            self.assertNotIn("netease:customtips", components, part_id)

    def test_wrench_tip_matches_tool_definition(self):
        """扳手的物品说明与定义表 ToolSpec.tip 同源。"""
        payload = read_json(os.path.join(BP_ITEMS, item_file_name("endernet:network_wrench")))
        expected = "\n§7" + self.definitions.get_tool("endernet:network_wrench").tip
        self.assertEqual(
            payload["minecraft:item"]["components"]["netease:customtips"],
            {"value": expected},
        )

    def test_resource_json_has_no_category(self):
        """资源侧不写 category，与行为侧的分工不同。"""
        for item_id in self.item_ids:
            payload = read_json(os.path.join(RP_ITEMS, item_file_name(item_id)))
            self.assertNotIn("category", payload["minecraft:item"]["description"])

    def test_item_icon_points_at_a_registered_atlas_key(self):
        for item_id in self.item_ids:
            payload = read_json(os.path.join(RP_ITEMS, item_file_name(item_id)))
            icon = payload["minecraft:item"]["components"]["minecraft:icon"]
            self.assertIn(icon, self.item_texture_data, item_id)
            self.assertEqual(icon, item_id)

    def test_atlas_has_no_orphan_entries(self):
        known = set(self.item_ids)
        self.assertEqual(set(self.item_texture_data) - known, set(), "物品图集存在多余条目")

    def test_every_atlas_texture_file_exists(self):
        missing = []
        blank = []
        sys.path.insert(0, os.path.join(REPO, "scripts"))
        from _png import read_png
        for key, entry in self.item_texture_data.items():
            path = os.path.join(RP_ROOT, entry["textures"].replace("/", os.sep) + ".png")
            if not os.path.isfile(path):
                missing.append((key, entry["textures"]))
            else:
                rows = read_png(path)
                if not any(px[3] > 0 for row in rows for px in row):
                    blank.append((key, entry["textures"]))
        self.assertEqual(missing, [], "物品图集缺少贴图文件：%r" % (missing,))
        self.assertEqual(blank, [], "物品贴图全透明无可见像素：%r" % (blank,))

    def test_no_unreferenced_item_textures(self):
        used = set(
            os.path.basename(entry["textures"]) + ".png"
            for entry in self.item_texture_data.values()
        )
        present = set(n for n in os.listdir(ITEM_TEXTURE_DIR) if n.endswith(".png"))
        self.assertEqual(present - used, set(), "存在未被引用的物品贴图")

    def test_item_category_matches_creative_tab_config(self):
        tab_path = os.path.join(
            REPO, "endernet_bp", "netease_tab", "endernet_category_config.json"
        )
        names = set(category["name"] for category in read_json(tab_path)["category"])
        hidden = {"endernet:encoded_template"}
        for item_id in self.item_ids:
            payload = read_json(os.path.join(BP_ITEMS, item_file_name(item_id)))
            category = payload["minecraft:item"]["description"]["category"]
            if item_id in hidden:
                self.assertEqual(category, "none", "%s 应隐藏于创造栏外" % item_id)
            else:
                self.assertIn(category, names, "%s 的分类 %s 不在创造栏配置里" % (item_id, category))


class TestItemLocalisation(AssetFixture):
    """物品在游戏里要有中文名。"""

    @classmethod
    def setUpClass(cls):
        AssetFixture.setUpClass()
        path = os.path.join(RP_ROOT, "texts", "zh_CN.lang")
        cls.lang = {}
        with io.open(path, "r", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                cls.lang[key.strip()] = value.strip()

    def test_every_item_has_a_display_name(self):
        missing = [
            item_id
            for item_id in self.item_ids
            if ("item.%s.name" % item_id) not in self.lang
        ]
        self.assertEqual(missing, [], "缺少中文名：%r" % (missing,))

    def test_display_name_matches_the_definition_label(self):
        """语言文件里的名字要与定义表的 label 一致，不另起一套叫法。"""
        for spec in self.item_specs:
            self.assertEqual(self.lang["item.%s.name" % spec.id], spec.label, spec.id)

    def test_no_orphan_item_lang_entries(self):
        known = set("item.%s.name" % m for m in self.item_ids)
        orphans = set(
            key
            for key in self.lang
            if key.startswith("item.endernet:") and key not in known
        )
        self.assertEqual(orphans, set(), "存在已删除物品的语言条目")


if __name__ == "__main__":
    unittest.main()
