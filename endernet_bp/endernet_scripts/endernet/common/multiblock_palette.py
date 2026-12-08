# coding=utf-8
"""多方块结构调色板与 7 座 T4 多方块蓝图单一数据源（Python 2.7 兼容）。

设计参考 SkyblueTech 的 `StructureBlockPalette`：
- 核心方块永远固定在相对坐标 `(0, 0, 0)`，基准朝向为 `south`（即核心面朝 +Z 面向玩家），
  支持按核心方块朝向（`north / east / south / west`）做 4 向精确旋转；
- 每个相对位置可声明单一期望方块或「可选方块族」（tuple[str, ...]）；
- 支持 `air_poses`（必须为空的空腔位置，防止玩家把功能接口藏在空腔内）与
  `require_counts`（仅在调色板允许该方块的位置上计数）；
- `MultiblockBlueprint` 支持多变体按优先级从高到低匹配（如奇点视界 IV -> I、
  骨干主控 5x6x5 -> 中继 5x5x5、锚定塔 7 -> 5 -> 3 高）。
"""

AIR_BLOCK_ID = "minecraft:air"
#: 单次结构校验最多上报的缺失/错误坐标数（防大结构缺块时刷屏与写盘卡顿）
MAX_MISMATCH_POSES = 20

#: 基准蓝图以核心朝向 south（+Z 朝玩家）定义；旋转次数为绕 Y 轴顺时针 90° 的次数（从上往下看 +X->+Z->-X->-Z）
FACING_ROTATIONS = {
    "south": 0,
    "west": 1,
    "north": 2,
    "east": 3,
}


def rotate_rel_cw(x, y, z, times=1):
    # type: (int, int, int, int) -> tuple
    """绕 Y 轴顺时针旋转 90° * times（俯视：+Z(南) -> -X(西) -> -Z(北) -> +X(东)）。"""
    t = times % 4
    if t == 0:
        return (x, y, z)
    if t == 1:
        return (-z, y, x)
    if t == 2:
        return (-x, y, -z)
    return (z, y, -x)


class StructureValidationResult(object):
    """单次结构校验结论（纯数据值对象，可直接序列化给 UI 或聊天诊断）。"""

    __slots__ = (
        "formed",
        "blueprint_id",
        "variant_id",
        "facing",
        "lacked_blocks",
        "mismatches",
        "functional_poses",
        "member_poses",
        "actual_blocks",
    )

    def __init__(
        self,
        formed,
        blueprint_id,
        variant_id,
        facing,
        lacked_blocks=None,
        mismatches=None,
        functional_poses=None,
        member_poses=None,
        actual_blocks=None,
    ):
        self.formed = bool(formed)
        self.blueprint_id = blueprint_id
        self.variant_id = variant_id
        self.facing = facing
        self.lacked_blocks = dict(lacked_blocks) if lacked_blocks else {}
        self.mismatches = list(mismatches) if mismatches else []
        self.functional_poses = dict(functional_poses) if functional_poses else {}
        self.member_poses = frozenset(member_poses) if member_poses else frozenset()
        #: {(wx, wy, wz): block_id}，仅在成型时填入供机器计算内部布局（如量子耦合器邻接）
        self.actual_blocks = dict(actual_blocks) if actual_blocks else {}

    def to_dict(self):
        return {
            "formed": self.formed,
            "blueprint_id": self.blueprint_id,
            "variant_id": self.variant_id,
            "facing": self.facing,
            "lacked_blocks": dict(self.lacked_blocks),
            "mismatches": list(self.mismatches),
            "functional_counts": dict(
                (k, len(v)) for k, v in self.functional_poses.items()
            ),
            "member_count": len(self.member_poses),
        }


class StructurePalette(object):
    """单个多方块形态的相对坐标调色板（核心恒在 (0, 0, 0)）。"""

    def __init__(
        self,
        variant_id,
        core_id,
        slots,
        air_poses=None,
        require_counts=None,
        functional_ids=None,
        require_any_counts=None,
    ):
        # type: (str, str, dict, object, object, object, object) -> None
        self.variant_id = variant_id
        self.core_id = core_id
        #: {(rx, ry, rz): tuple[str, ...]}，不含 (0, 0, 0)
        norm_slots = {}
        for pos, allowed in slots.items():
            if pos == (0, 0, 0):
                continue
            if isinstance(allowed, tuple):
                norm_slots[pos] = allowed
            elif isinstance(allowed, list):
                norm_slots[pos] = tuple(allowed)
            else:
                norm_slots[pos] = (allowed,)
        self.slots = norm_slots
        self.air_poses = frozenset(p for p in (air_poses or ()) if p != (0, 0, 0))
        self.require_counts = dict(require_counts) if require_counts else {}
        #: 组数量约束：tuple[(frozenset[str], int, unicode)]，要求组内任意方块合计不少于 min_count
        norm_any = []
        for entry in (require_any_counts or ()):
            bids, req, lbl = entry
            norm_any.append((frozenset(bids), int(req), lbl))
        self.require_any_counts = tuple(norm_any)
        self.functional_ids = frozenset(functional_ids) if functional_ids else frozenset()

        # 预计算包围盒（包含核心、全部槽位与必空空腔）
        all_poses = [(0, 0, 0)] + list(self.slots.keys()) + list(self.air_poses)
        self.min_x = min(p[0] for p in all_poses)
        self.max_x = max(p[0] for p in all_poses)
        self.min_y = min(p[1] for p in all_poses)
        self.max_y = max(p[1] for p in all_poses)
        self.min_z = min(p[2] for p in all_poses)
        self.max_z = max(p[2] for p in all_poses)

        # 预计算每种方块被允许出现的位置集合（防藏块与计数校验共用）
        allowed_map = {}
        for pos, block_ids in self.slots.items():
            for bid in block_ids:
                allowed_map.setdefault(bid, set()).add(pos)
        self.allowed_poses_by_block = dict(
            (bid, frozenset(poses)) for bid, poses in allowed_map.items()
        )
        # 校验 require_counts 中的方块必须存在于调色板
        for bid in self.require_counts:
            if bid not in self.allowed_poses_by_block:
                raise ValueError(
                    "%s: require_counts block %s not in palette" % (variant_id, bid)
                )
        for bids, _req, _lbl in self.require_any_counts:
            if not any(bid in self.allowed_poses_by_block for bid in bids):
                raise ValueError(
                    "%s: require_any_counts group %r not in palette" % (variant_id, tuple(sorted(bids)))
                )

    def rotated(self, facing):
        # type: (str) -> StructurePalette
        times = FACING_ROTATIONS.get(facing, 0)
        if times == 0:
            return self
        new_slots = dict(
            (rotate_rel_cw(x, y, z, times), allowed)
            for (x, y, z), allowed in self.slots.items()
        )
        new_air = frozenset(
            rotate_rel_cw(x, y, z, times) for (x, y, z) in self.air_poses
        )
        return StructurePalette(
            self.variant_id,
            self.core_id,
            new_slots,
            air_poses=new_air,
            require_counts=self.require_counts,
            functional_ids=self.functional_ids,
            require_any_counts=self.require_any_counts,
        )

    def all_monitored_block_ids(self):
        # type: () -> set
        out = {self.core_id}
        out.update(self.allowed_poses_by_block.keys())
        out.update(self.functional_ids)
        return out

    def canonical_blocks(self, center_pos, facing="south"):
        # type: (tuple, str) -> dict
        """返回搭建该形态的标准世界坐标 -> 方块 ID 映射（取每个可选族的首选方块）。"""
        pal = self.rotated(facing)
        cx, cy, cz = center_pos
        out = {(cx, cy, cz): self.core_id}
        for (rx, ry, rz), allowed in pal.slots.items():
            out[(cx + rx, cy + ry, cz + rz)] = allowed[0]
        return out

    def evaluate(self, blueprint_id, center_pos, block_map, facing="south"):
        # type: (str, tuple, dict, str) -> StructureValidationResult
        """对照世界方块快照 `block_map: {(wx, wy, wz): block_id}` 校验结构完整性。"""
        pal = self.rotated(facing)
        cx, cy, cz = center_pos
        mismatches = []
        actual_blocks = {(cx, cy, cz): self.core_id}
        member_poses = {(cx, cy, cz)}
        found_counts = {}
        functional_poses = dict((fid, []) for fid in pal.functional_ids)

        # 1. 核心本身必须存在且匹配
        core_actual = block_map.get((cx, cy, cz), AIR_BLOCK_ID)
        if core_actual != self.core_id:
            mismatches.append({
                "x": cx, "y": cy, "z": cz,
                "expected": [self.core_id],
                "actual": core_actual,
            })
            return StructureValidationResult(
                False, blueprint_id, self.variant_id, facing, mismatches=mismatches
            )

        # 2. 逐槽校验期望方块 / 可选方块族
        for (rx, ry, rz) in sorted(pal.slots.keys()):
            allowed = pal.slots[(rx, ry, rz)]
            wx, wy, wz = cx + rx, cy + ry, cz + rz
            actual = block_map.get((wx, wy, wz), AIR_BLOCK_ID)
            if actual not in allowed:
                if len(mismatches) < MAX_MISMATCH_POSES:
                    mismatches.append({
                        "x": wx, "y": wy, "z": wz,
                        "expected": list(allowed),
                        "actual": actual,
                    })
            else:
                member_poses.add((wx, wy, wz))
                actual_blocks[(wx, wy, wz)] = actual
                found_counts[actual] = found_counts.get(actual, 0) + 1
                if actual in functional_poses:
                    functional_poses[actual].append((wx, wy, wz))

        if mismatches:
            return StructureValidationResult(
                False, blueprint_id, self.variant_id, facing, mismatches=mismatches
            )

        # 3. 校验最少必需方块数量（仅计允许位置；含单品与组内合计约束）
        lacked = {}
        for bid, req in pal.require_counts.items():
            have = found_counts.get(bid, 0)
            if have < req:
                lacked[bid] = req - have
        for bids, req, lbl in pal.require_any_counts:
            have = sum(found_counts.get(bid, 0) for bid in bids)
            if have < req:
                lacked[lbl] = req - have
        if lacked:
            return StructureValidationResult(
                False, blueprint_id, self.variant_id, facing, lacked_blocks=lacked
            )

        # 4. 校验必空空腔与防藏功能块
        for (rx, ry, rz) in sorted(pal.air_poses):
            wx, wy, wz = cx + rx, cy + ry, cz + rz
            actual = block_map.get((wx, wy, wz), AIR_BLOCK_ID)
            if actual != AIR_BLOCK_ID:
                if len(mismatches) < MAX_MISMATCH_POSES:
                    mismatches.append({
                        "x": wx, "y": wy, "z": wz,
                        "expected": [AIR_BLOCK_ID],
                        "actual": actual,
                    })
        if mismatches:
            return StructureValidationResult(
                False, blueprint_id, self.variant_id, facing, mismatches=mismatches
            )

        return StructureValidationResult(
            True,
            blueprint_id,
            self.variant_id,
            facing,
            functional_poses=functional_poses,
            member_poses=member_poses,
            actual_blocks=actual_blocks,
        )


class MultiblockBlueprint(object):
    """一座多方块机器的蓝图集合（按变体优先级从高到低依次匹配）。"""

    def __init__(self, blueprint_id, core_id, label, variants, min_controller_tier=4):
        self.blueprint_id = blueprint_id
        self.core_id = core_id
        self.label = label
        #: 按高阶 -> 低阶排列的 StructurePalette 元组
        self.variants = tuple(variants)
        self.min_controller_tier = int(min_controller_tier)

        # 合并包围盒（单个 DetectArea 覆盖该核心所有可能变体）
        self.min_x = min(v.min_x for v in self.variants)
        self.max_x = max(v.max_x for v in self.variants)
        self.min_y = min(v.min_y for v in self.variants)
        self.max_y = max(v.max_y for v in self.variants)
        self.min_z = min(v.min_z for v in self.variants)
        self.max_z = max(v.max_z for v in self.variants)

    def bounding_box(self, center_pos, facing="south"):
        # type: (tuple, str) -> tuple
        """返回给定核心世界坐标与朝向下的全变体合并世界包围盒 ((min_x,min_y,min_z), (max_x,max_y,max_z))。"""
        times = FACING_ROTATIONS.get(facing, 0)
        corners = [
            rotate_rel_cw(x, y, z, times)
            for x in (self.min_x, self.max_x)
            for y in (self.min_y, self.max_y)
            for z in (self.min_z, self.max_z)
        ]
        cx, cy, cz = center_pos
        return (
            (cx + min(c[0] for c in corners), cy + min(c[1] for c in corners), cz + min(c[2] for c in corners)),
            (cx + max(c[0] for c in corners), cy + max(c[1] for c in corners), cz + max(c[2] for c in corners)),
        )

    def all_monitored_block_ids(self):
        out = set()
        for v in self.variants:
            out.update(v.all_monitored_block_ids())
        return out

    def variant_by_id(self, variant_id):
        for v in self.variants:
            if v.variant_id == variant_id:
                return v
        return self.variants[0]

    def canonical_blocks(self, center_pos, variant_id=None, facing="south"):
        # type: (tuple, object, str) -> dict
        """返回指定变体（默认最高阶）与朝向下的标准方块布局。"""
        variant = self.variant_by_id(variant_id) if variant_id else self.variants[0]
        return variant.canonical_blocks(center_pos, facing=facing)

    def evaluate(self, center_pos, block_map, facing="south"):
        # type: (tuple, dict, str) -> StructureValidationResult
        """从高阶变体到低阶变体依次尝试匹配；若均未成型，返回「最接近完成」那个变体的诊断结果。"""
        best_fail = None
        best_score = None
        for v in self.variants:
            res = v.evaluate(self.blueprint_id, center_pos, block_map, facing)
            if res.formed:
                return res
            score = (len(res.mismatches), sum(res.lacked_blocks.values()))
            if best_fail is None or score < best_score:
                best_fail = res
                best_score = score
        return best_fail


# ---------------------------------------------------------------------------
# 7 座定型中心对称 T4 多方块蓝图构造（与 Web 3D 原型坐标 100% 一致）
# ---------------------------------------------------------------------------

F = "endernet:ender_alloy_frame"
G = "endernet:quantum_glass"
NP = "endernet:multiblock_network_port"
IO = "endernet:multiblock_io_port"


def _shift(voxels, core_pos):
    """将绝对原型坐标 (x, y, z) 转为以核心为 (0, 0, 0) 的相对坐标字典。"""
    ox, oy, oz = core_pos
    out = {}
    for (x, y, z), val in voxels.items():
        if (x, y, z) == core_pos:
            continue
        out[(x - ox, y - oy, z - oz)] = val
    return out


def _circle_ring(r):
    if r == 2:
        return [
            (-2, -1), (-2, 0), (-2, 1),
            (2, -1), (2, 0), (2, 1),
            (-1, -2), (0, -2), (1, -2),
            (-1, 2), (0, 2), (1, 2),
        ]
    return [
        (-3, -1), (-3, 0), (-3, 1),
        (3, -1), (3, 0), (3, 1),
        (-1, -3), (0, -3), (1, -3),
        (-1, 3), (0, 3), (1, 3),
        (-2, -2), (2, -2), (-2, 2), (2, 2),
    ]


def _make_backbone_blueprint():
    core = "endernet:backbone_matrix_core"
    cp = "endernet:baseband_coupling_port"
    acc = "endernet:routing_accelerator_core"

    # 1) 5x6x5 四柱星穹主骨干 (Master)
    # 常见科技模组可替换设计：底层与 y=1 外壳柱均可替换放入 NP / cp 端口，玻璃窗支持 (G, F) 互换
    v_m = {}
    shell_m = (F, NP, cp)
    for x in range(5):
        for z in range(5):
            if x in (0, 4) and z in (0, 4):
                continue
            v_m[(x, 0, z)] = shell_m if (x in (0, 4) or z in (0, 4)) else F
    v_m[(2, 0, 0)] = (cp, F, NP)
    v_m[(0, 0, 2)] = (NP, F, cp)
    for ox, oz in ((0, 2), (4, 2), (2, 0), (2, 4)):
        v_m[(ox, 1, oz)] = shell_m
    for cx, cz in ((1, 1), (3, 1), (1, 3), (3, 3)):
        for y in (1, 2, 3, 4):
            v_m[(cx, y, cz)] = F if y in (1, 4) else (G, F)
    for y in (1, 2, 3):
        v_m[(2, y, 2)] = (acc, F)
    v_m[(2, 4, 2)] = (G, F)
    v_m[(2, 5, 2)] = F
    for ox, oz in ((1, 2), (3, 2), (2, 1), (2, 3)):
        v_m[(ox, 5, oz)] = F
    master_pal = StructurePalette(
        "master_spire",
        core,
        _shift(v_m, (2, 0, 4)),
        require_counts={NP: 1, cp: 1},
        functional_ids=(NP, cp, acc),
    )

    # 2) 5x5x5 四翼星穹中继塔 (Relay)：八角稳固基座 + 束腰柱座 + 四向全连接 C 形抛物光翼 (F-G-F) + 敞口加速核
    v_r = {}
    for x in range(5):
        for z in range(5):
            if x in (0, 4) and z in (0, 4):
                continue
            v_r[(x, 0, z)] = (F, NP) if (x in (0, 4) or z in (0, 4)) else F
    v_r[(0, 0, 2)] = (NP, F)
    v_r[(2, 1, 2)] = F
    v_r[(2, 2, 2)] = (acc, F)
    for dx, dz in ((-1, 0), (1, 0), (0, -1), (0, 1)):
        v_r[(2 + dx, 1, 2 + dz)] = (F, NP)
        v_r[(2 + dx, 2, 2 + dz)] = (G, F)
        v_r[(2 + dx * 2, 2, 2 + dz * 2)] = F
        v_r[(2 + dx * 2, 3, 2 + dz * 2)] = (G, F)
        v_r[(2 + dx * 2, 4, 2 + dz * 2)] = F
    relay_pal = StructurePalette(
        "relay_tower",
        core,
        _shift(v_r, (2, 0, 4)),
        require_counts={NP: 1},
        functional_ids=(NP, acc),
    )

    return MultiblockBlueprint(
        "backbone", core, u"终界骨干中枢", (master_pal, relay_pal), min_controller_tier=4
    )


def _make_quantum_cluster_blueprint():
    core = "endernet:quantum_cluster_core"
    mem = "endernet:quantum_memory_unit"
    par = "endernet:quantum_parallel_unit"
    emem = "endernet:entangled_memory_unit"
    epar = "endernet:entangled_parallel_unit"
    cpl = "endernet:quantum_coupler"
    blades = (mem, par, cpl, emem, epar)
    compute_units = frozenset((mem, par, emem, epar))

    # 底层边缘与四角柱均可替换放置网络端口；内部刀片位支持任意刀片或用终界合金框架(F)留空占位渐进升级
    v = {}
    for x in range(5):
        for z in range(5):
            if x in (0, 4) and z in (0, 4):
                continue
            v[(x, 0, z)] = (F, NP) if (x in (0, 4) or z in (0, 4)) else F
    v[(0, 0, 2)] = (NP, F)
    for y in (1, 2, 3):
        v[(2, y, 2)] = (cpl, mem, par, emem, epar, F)
    for x in (0, 1, 3, 4):
        for z in (0, 1, 3, 4):
            for y in (1, 2, 3):
                if x in (0, 4) and z in (0, 4):
                    v[(x, y, z)] = (F, NP)
                elif (x + y + z) % 2 == 0:
                    v[(x, y, z)] = (cpl, mem, par, emem, epar, F)
                elif (x + z) % 2 == 0:
                    v[(x, y, z)] = (mem, emem, par, epar, cpl, F)
                else:
                    v[(x, y, z)] = (par, epar, mem, emem, cpl, F)
    for i in range(5):
        v[(i, 4, 2)] = (F, NP) if i in (0, 4) else (F if i == 2 else (G, F))
        v[(2, 4, i)] = (F, NP) if i in (0, 4) else (F if i == 2 else (G, F))
    for x in (1, 3):
        for z in (1, 3):
            v[(x, 4, z)] = F

    # 十字散热走廊 (y=1..3 中心两翼空气槽)
    air = set()
    for y in (1, 2, 3):
        for ox, oz in ((0, 2), (1, 2), (3, 2), (4, 2), (2, 0), (2, 1), (2, 3), (2, 4)):
            air.add((ox - 2, y, oz - 4))

    pal = StructurePalette(
        "qc_5x5",
        core,
        _shift(v, (2, 0, 4)),
        air_poses=air,
        require_counts={NP: 1},
        require_any_counts=((compute_units, 1, u"量子/纠缠算力单元"),),
        functional_ids=(NP,) + blades,
    )
    return MultiblockBlueprint(
        "quantum_cluster", core, u"量子算力集群", (pal,), min_controller_tier=4
    )


def _make_nano_matrix_blueprint():
    core = "endernet:nano_matrix_core"
    vault = "endernet:holographic_pattern_vault"
    sw = "endernet:nanite_swarm_core"
    hsw = "endernet:hyper_nanite_core"
    oc = "endernet:molecular_overclock_unit"
    swarm_set = frozenset((sw, hsw))

    def _build_pal(variant_id, hyper_ring=False):
        v = {}
        for x in range(5):
            for z in range(5):
                if x in (0, 4) and z in (0, 4):
                    continue
                v[(x, 0, z)] = (F, NP) if (x in (0, 4) or z in (0, 4)) else F
        v[(0, 0, 2)] = (NP, F)
        for ox, oz in ((1, 1), (3, 1), (1, 3), (3, 3)):
            v[(ox, 0, oz)] = (vault, F)
        v[(2, 0, 2)] = (hsw, sw, F) if hyper_ring else (sw, hsw, F)
        for ox, oz, ix, iz in ((0, 2, 1, 2), (4, 2, 3, 2), (2, 0, 2, 1), (2, 4, 2, 3)):
            v[(ox, 1, oz)] = (F, NP)
            v[(ox, 2, oz)] = (F, NP)
            v[(ix, 1, iz)] = (hsw, sw, F) if hyper_ring else (sw, hsw, F)
            v[(ix, 3, iz)] = F
        v[(2, 4, 2)] = F
        v[(2, 3, 2)] = (oc, F)
        if hyper_ring:
            for cx, cz in ((1, 1), (3, 1), (1, 3), (3, 3)):
                v[(cx, 2, cz)] = (hsw, sw)
        return StructurePalette(
            variant_id,
            core,
            _shift(v, (2, 0, 4)),
            require_counts={NP: 1, vault: 1},
            require_any_counts=((swarm_set, 1, u"纳米蜂群核心"),),
            functional_ids=(NP, vault, sw, hsw, oc),
        )

    return MultiblockBlueprint(
        "nano_matrix",
        core,
        u"纳米装配矩阵",
        (_build_pal("nm_5x5_hi", True), _build_pal("nm_5x5_std", False)),
        min_controller_tier=4,
    )


def _make_singularity_blueprint():
    core = "endernet:singularity_stabilizer_core"
    ring = "endernet:gravity_containment_ring"
    mp = "endernet:singularity_matter_port"
    mi = "endernet:mass_intake_port"

    def _build_tier(tier):
        v = {}
        if tier in (1, 2):
            c = 2
            arc = _circle_ring(2)
            for u, w in arc:
                if tier == 2 and (abs(u) == 2 or abs(w) == 2):
                    b = ring
                else:
                    # T1 经纬环允许提前升级为引力约束环，不误标红
                    b = (F, ring)
                v[(c + u, c + w, c)] = b
                v[(c, c + w, c + u)] = b
            if tier == 2:
                for u, w in arc:
                    v[(c + u, c, c + w)] = (ring, mp, F)
            else:
                for ox, oz in ((0, 2), (4, 2), (2, 0), (2, 4)):
                    v[(ox, c, oz)] = (ring, mp, F)
            # 底座端口位彻底解除单格死锁：NP / mp / mi / F 在底面可自由互换
            v[(c, 0, c)] = (F, NP, mp, mi)
            v[(1, 0, c)] = (NP, F, mp, mi)
            v[(3, 0, c)] = (mp, F, NP, mi)
            v[(c, 0, 1)] = (mi, F, NP, mp)
            if tier == 2:
                v[(0, c, c)] = (mp, ring, F)
                v[(4, c, c)] = (mp, ring, F)
            v[(c, 4, c)] = (G, F)
            # 中央黑洞悬空位必须为空气
            air = {(0, 2, -1)}
            core_pos = (c, 0, 3)
            return StructurePalette(
                "sg_t%d" % tier,
                core,
                _shift(v, core_pos),
                air_poses=air,
                require_counts={NP: 1, mp: 1, mi: 1},
                functional_ids=(NP, mp, mi, ring),
            )

        # Tier 3 / 4: 7x7x7 戴森球
        c = 3
        arc3 = _circle_ring(3)
        for u, w in arc3:
            is_diag = (abs(u) == 2 and abs(w) == 2)
            b_merid = ring if (tier == 4 or not is_diag) else (F, ring)
            v[(c + u, c + w, c)] = b_merid
            v[(c, c + w, c + u)] = b_merid
            v[(c + u, c, c + w)] = (ring, mp, F) if (tier == 4 or is_diag) else (F, ring, mp)
        if tier == 4:
            for u, w in _circle_ring(2):
                v[(c + u, 1, c + w)] = ring
                v[(c + u, 5, c + w)] = ring
            for dx in (-2, 2):
                for dy in (-2, 2):
                    for dz in (-2, 2):
                        v[(c + dx, c + dy, c + dz)] = (G, F)
        # 底座端口位自由互换（含对称另一侧 (4,0,c)）
        v[(c, 0, c)] = (F, NP, mp, mi)
        v[(2, 0, c)] = (NP, F, mp, mi)
        v[(4, 0, c)] = (F, NP, mp, mi)
        v[(c, 0, 2)] = (mi, F, NP, mp)
        ports = [(0, c, c), (6, c, c), (c, c, 0), (c, c, 6)]
        if tier == 4:
            ports += [(1, c, 1), (5, c, 1), (1, c, 5), (5, c, 5)]
        for p in ports:
            v[p] = (mp, ring, F)
        v[(c, 6, c)] = (G, F)
        core_pos = (c, 0, 4)
        # 中央 3x3x3 黑洞核心空腔必须为空气
        air = set()
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    air.add((c + dx - core_pos[0], c + dy - core_pos[1], c + dz - core_pos[2]))
        return StructurePalette(
            "sg_t%d" % tier,
            core,
            _shift(v, core_pos),
            air_poses=air,
            require_counts={NP: 1, mp: 1, mi: 1},
            functional_ids=(NP, mp, mi, ring),
        )

    return MultiblockBlueprint(
        "singularity",
        core,
        u"物质奇点稳定器",
        (_build_tier(4), _build_tier(3), _build_tier(2), _build_tier(1)),
        min_controller_tier=4,
    )


def _make_entropy_reactor_blueprint():
    core = "endernet:entropy_reactor_core"
    fuel = "endernet:resonance_fuel_core"
    ann = "endernet:entropy_annihilation_core"
    cap = "endernet:resonance_capacitor_block"
    core_family_a = (fuel, ann)
    core_family_b = (ann, fuel)
    core_set = frozenset((fuel, ann))

    def _build_mode(mode):
        v = {}
        shell = (F, NP, IO)
        for y in (0, 5):
            for x in range(5):
                for z in range(5):
                    if x in (0, 4) and z in (0, 4):
                        continue
                    v[(x, y, z)] = shell if (x in (0, 4) or z in (0, 4)) else F
        for cx, cz in ((1, 1), (3, 1), (1, 3), (3, 3)):
            v[(cx, 0, cz)] = (cap, F)
            v[(cx, 5, cz)] = (cap, F) if mode == "B" else (G, cap, F)
        v[(2, 5, 2)] = (G, F)
        v[(0, 0, 2)] = (NP, F, IO)
        v[(4, 0, 2)] = (IO, F, NP)
        for y in (1, 2, 3, 4):
            # 四根侧柱也允许替换为 NP / IO 端口，玻璃窗支持 (G, F) 互换
            for ox, oz in ((0, 2), (4, 2), (2, 0), (2, 4)):
                v[(ox, y, oz)] = shell
            for gx, gz in ((0, 1), (0, 3), (4, 1), (4, 3), (1, 0), (3, 0), (1, 4), (3, 4)):
                v[(gx, y, gz)] = (G, F)
            # 中央 4 格堆芯支持燃耗核与湮灭核混装渐进升级（至少 1 颗湮灭核即激活模式 B）
            v[(2, y, 2)] = core_family_b if mode == "B" else core_family_a
        for y in (2, 3):
            for cx, cz in ((1, 1), (3, 1), (1, 3), (3, 3)):
                v[(cx, y, cz)] = (cap, F) if mode == "B" else (F, cap)
        req_counts = {NP: 1, IO: 1, ann: 1} if mode == "B" else {NP: 1, IO: 1}
        req_any = () if mode == "B" else ((core_set, 1, u"谐振燃耗/熵能湮灭核"),)
        return StructurePalette(
            "er_%s" % mode.lower(),
            core,
            _shift(v, (2, 0, 4)),
            require_counts=req_counts,
            require_any_counts=req_any,
            functional_ids=(NP, IO, fuel, ann, cap),
        )

    return MultiblockBlueprint(
        "entropy_reactor",
        core,
        u"终界熵能反应堆",
        (_build_mode("B"), _build_mode("A")),
        min_controller_tier=3,
    )


def _make_industrial_matrix_blueprint():
    core = "endernet:industrial_matrix_core"
    inscriber = "endernet:proc_inscriber_core"
    charger = "endernet:proc_charger_core"
    infuser = "endernet:proc_infuser_core"
    hot_press = "endernet:proc_hot_press_core"
    fabricator = "endernet:proc_fabricator_core"
    procs = (inscriber, charger, infuser, hot_press, fabricator)

    def _pref(first):
        # 11 个内部加工位支持任意 5 种加工核心自由混搭，或用终界合金框架(F)留空占位渐进扩展
        return (first,) + tuple(p for p in procs if p != first) + (F,)

    v = {}
    shell = (F, NP, IO)
    for x in range(5):
        for z in range(5):
            if x in (0, 4) and z in (0, 4):
                continue
            v[(x, 0, z)] = shell if (x in (0, 4) or z in (0, 4)) else F
    v[(0, 0, 2)] = (NP, F, IO)
    v[(4, 0, 2)] = (IO, F, NP)
    for cx, cz in ((1, 1), (3, 1), (1, 3), (3, 3)):
        for y in (1, 2, 3):
            v[(cx, y, cz)] = shell
    v[(2, 1, 2)] = _pref(hot_press)
    v[(2, 2, 2)] = _pref(fabricator)
    v[(2, 3, 2)] = _pref(inscriber)
    wings = [
        ((1, 2), (0, 2), inscriber, charger),
        ((3, 2), (4, 2), charger, inscriber),
        ((2, 1), (2, 0), infuser, hot_press),
        ((2, 3), (2, 4), hot_press, infuser),
    ]
    for (ix, iz), (ox, oz), b1, b2 in wings:
        v[(ix, 1, iz)] = _pref(b1)
        v[(ix, 2, iz)] = _pref(b2)
        v[(ox, 1, oz)] = (G, F)
        v[(ox, 2, oz)] = (G, F)
        v[(ox, 3, oz)] = F
    for ox, oz in ((1, 2), (3, 2), (2, 1), (2, 3)):
        v[(ox, 4, oz)] = F
    v[(2, 4, 2)] = F

    pal = StructurePalette(
        "im_5x5",
        core,
        _shift(v, (2, 0, 4)),
        require_counts={NP: 1, IO: 1},
        require_any_counts=((frozenset(procs), 1, u"谐振工业加工核心"),),
        functional_ids=(NP, IO) + procs,
    )
    return MultiblockBlueprint(
        "industrial_matrix", core, u"谐振工业加工矩阵", (pal,), min_controller_tier=4
    )


def _make_chunk_anchor_blueprint():
    core = "endernet:chunk_anchor_core"
    coil = "endernet:anchor_coil_block"
    cap = "endernet:anchor_spire_cap"

    def _build_h(height):
        v = {}
        for x in range(3):
            for z in range(3):
                v[(x, 0, z)] = (F, NP, IO) if (x in (0, 2) or z in (0, 2)) else F
        v[(0, 0, 1)] = (NP, F, IO)
        v[(2, 0, 1)] = (IO, F, NP)
        for y in range(1, height - 1):
            v[(1, y, 1)] = coil
            if y % 2 == 1:
                for ox, oz in ((0, 1), (2, 1), (1, 0), (1, 2)):
                    v[(ox, y, oz)] = (G, F)
        v[(1, height - 1, 1)] = cap
        return StructurePalette(
            "ca_%d" % height,
            core,
            _shift(v, (1, 0, 2)),
            require_counts={NP: 1, IO: 1},
            functional_ids=(NP, IO, coil, cap),
        )

    return MultiblockBlueprint(
        "chunk_anchor",
        core,
        u"亚空间区块锚定塔",
        (_build_h(7), _build_h(5), _build_h(3)),
        min_controller_tier=4,
    )


MULTIBLOCK_BLUEPRINTS = (
    _make_backbone_blueprint(),
    _make_quantum_cluster_blueprint(),
    _make_nano_matrix_blueprint(),
    _make_singularity_blueprint(),
    _make_entropy_reactor_blueprint(),
    _make_industrial_matrix_blueprint(),
    _make_chunk_anchor_blueprint(),
)

BLUEPRINTS_BY_CORE = dict((bp.core_id, bp) for bp in MULTIBLOCK_BLUEPRINTS)
BLUEPRINTS_BY_ID = dict((bp.blueprint_id, bp) for bp in MULTIBLOCK_BLUEPRINTS)
CORE_BLOCK_IDS = frozenset(BLUEPRINTS_BY_CORE.keys())
ALL_MONITORED_BLOCK_IDS = frozenset(
    bid for bp in MULTIBLOCK_BLUEPRINTS for bid in bp.all_monitored_block_ids()
)
