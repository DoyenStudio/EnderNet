# coding=utf-8
"""事件驱动的多方块区域检测器与端口独占绑定表（Python 2.7 兼容）。

参考 SkyblueTech `server/machinery/basic/multi_block_structure.py` 的核心思想：
1. `DetectArea` 维护核心方块的包围盒与所跨区块集合；
2. `AreaIndex` 按 `(dim, chunk_xz)` 建倒排索引，方块放置/破坏或区块加载/卸载只触及
   包围盒覆盖到该位置的检测区，绝不每 tick 全图扫描；
3. 同 tick 内多次方块变动（如爆炸或脚本批量搭建）经 `mark_dirty()` 合并，在当帧
   `flush_dirty()` 里一次性通过 `world_reader.read_box()` 批量校验；
4. `PortBindingRegistry` 维护多方块端口的唯一归属：一个端口同时只能归属一座成型
   多方块，防止两座紧邻多方块互抢端口。
"""

from ...common.identity import NodeKey  # noqa: F401 (仅用于 # type: 注释)
from ...common.multiblock_palette import StructureValidationResult  # noqa: F401 (仅用于 # type: 注释)


def chunks_in_box(min_pos, max_pos):
    # type: (tuple, tuple) -> frozenset
    """返回世界包围盒跨过的所有 `(chunk_x, chunk_z)` 集合。"""
    cx0 = min_pos[0] >> 4
    cx1 = max_pos[0] >> 4
    cz0 = min_pos[2] >> 4
    cz1 = max_pos[2] >> 4
    out = set()
    for cx in range(cx0, cx1 + 1):
        for cz in range(cz0, cz1 + 1):
            out.add((cx, cz))
    return frozenset(out)


class AreaStatus(object):
    """检测区状态枚举。"""

    UNFORMED = "unformed"
    PAUSED_UNLOADED = "paused_unloaded"
    FORMED = "formed"
    PORT_CONFLICT = "port_conflict"


#: 需要独占归属的多方块端口类方块 ID
EXCLUSIVE_PORT_IDS = frozenset([
    "endernet:multiblock_network_port",
    "endernet:multiblock_io_port",
    "endernet:baseband_coupling_port",
    "endernet:singularity_matter_port",
    "endernet:mass_intake_port",
])


class PortBindingRegistry(object):
    """端口唯一归属表：防止两座相邻多方块共用同一个端口方块。"""

    def __init__(self):
        #: {(dim, x, y, z): owner_node_key}
        self._owners = {}
        #: {owner_node_key: set[(dim, x, y, z)]}
        self._by_owner = {}

    def owner_of(self, dim, pos):
        return self._owners.get((dim, pos[0], pos[1], pos[2]))

    def ports_of(self, owner_key):
        return frozenset(self._by_owner.get(owner_key, ()))

    def claim(self, owner_key, dim, positions):
        # type: (NodeKey, int, object) -> tuple
        """尝试为 `owner_key` 独占声明一组端口坐标。返回 `(ok, conflicted_poses)`。"""
        wanted = set((dim, p[0], p[1], p[2]) for p in positions)
        conflicts = []
        for cell in sorted(wanted):
            cur = self._owners.get(cell)
            if cur is not None and cur != owner_key:
                conflicts.append((cell[1], cell[2], cell[3]))
        if conflicts:
            return False, conflicts
        self.release(owner_key)
        for cell in wanted:
            self._owners[cell] = owner_key
        if wanted:
            self._by_owner[owner_key] = wanted
        return True, []

    def release(self, owner_key):
        old = self._by_owner.pop(owner_key, None)
        if not old:
            return
        for cell in old:
            if self._owners.get(cell) == owner_key:
                del self._owners[cell]


class DetectArea(object):
    """一座多方块核心对应的包围盒检测区域。"""

    __slots__ = (
        "core_key",
        "dim",
        "center",
        "facing",
        "blueprint",
        "min_pos",
        "max_pos",
        "chunks",
        "unloaded_chunks",
        "status",
        "last_result",
        "port_conflicts",
    )

    def __init__(self, core_key, blueprint, facing="south", unloaded_chunks=None):
        self.core_key = core_key
        self.dim = core_key.dimension
        self.center = core_key.as_tuple()
        self.facing = facing
        self.blueprint = blueprint
        self.min_pos, self.max_pos = blueprint.bounding_box(self.center, facing)
        self.chunks = chunks_in_box(self.min_pos, self.max_pos)
        self.unloaded_chunks = set(unloaded_chunks) if unloaded_chunks else set()
        self.status = AreaStatus.PAUSED_UNLOADED if self.unloaded_chunks else AreaStatus.UNFORMED
        self.last_result = None
        self.port_conflicts = []

    def contains(self, x, y, z):
        return (
            self.min_pos[0] <= x <= self.max_pos[0]
            and self.min_pos[1] <= y <= self.max_pos[1]
            and self.min_pos[2] <= z <= self.max_pos[2]
        )

    def is_formed(self):
        return self.status == AreaStatus.FORMED and self.last_result is not None and self.last_result.formed


class AreaDetector(object):
    """管理全部多方块 `DetectArea` 的倒排索引、脏标记合批与端口绑定。

    `world_reader` 鸭子接口只需要两个方法：
    - `read_box(dim, min_pos, max_pos) -> dict[(x, y, z), str]`
    - `is_chunk_loaded(dim, cx, cz) -> bool`
    """

    def __init__(self, world_reader, on_status_changed=None):
        self.world_reader = world_reader
        self.on_status_changed = on_status_changed
        #: {NodeKey: DetectArea}
        self._areas = {}
        #: {dim: {(cx, cz): set[DetectArea]}}
        self._by_chunk = {}
        #: 本 tick 内待合批重检的 DetectArea 集合
        self._dirty = []
        self._dirty_set = set()
        self.ports = PortBindingRegistry()
        self.scans_performed = 0

    def register(self, core_key, blueprint, facing="south"):
        # type: (NodeKey, object, str) -> DetectArea
        if core_key in self._areas:
            existing = self._areas[core_key]
            if existing.blueprint is blueprint and existing.facing == facing:
                self.mark_dirty(existing)
                return existing
            self.unregister(core_key)

        min_pos, max_pos = blueprint.bounding_box(core_key.as_tuple(), facing)
        unloaded = set()
        for cx, cz in chunks_in_box(min_pos, max_pos):
            if not self.world_reader.is_chunk_loaded(core_key.dimension, cx, cz):
                unloaded.add((cx, cz))

        area = DetectArea(core_key, blueprint, facing=facing, unloaded_chunks=unloaded)
        self._areas[core_key] = area
        dim_map = self._by_chunk.setdefault(area.dim, {})
        for xz in area.chunks:
            dim_map.setdefault(xz, set()).add(area)
        if not area.unloaded_chunks:
            self.mark_dirty(area)
        return area

    def unregister(self, core_key):
        area = self._areas.pop(core_key, None)
        if area is None:
            return None
        dim_map = self._by_chunk.get(area.dim)
        if dim_map is not None:
            for xz in area.chunks:
                bucket = dim_map.get(xz)
                if bucket is not None:
                    bucket.discard(area)
                    if not bucket:
                        del dim_map[xz]
            if not dim_map:
                del self._by_chunk[area.dim]
        self._dirty_set.discard(area)
        self.ports.release(core_key)
        return area

    def area_of(self, core_key):
        return self._areas.get(core_key)

    def all_areas(self):
        return list(self._areas.values())

    def mark_dirty(self, area):
        if area.core_key not in self._areas:
            return
        if area not in self._dirty_set:
            self._dirty_set.add(area)
            self._dirty.append(area)

    def on_block_changed(self, dim, pos):
        # type: (int, tuple) -> int
        """任意方块放置或拆除时调用：仅通知包围盒包含 `pos` 的检测区。"""
        x, y, z = pos
        dim_map = self._by_chunk.get(dim)
        if not dim_map:
            return 0
        bucket = dim_map.get((x >> 4, z >> 4))
        if not bucket:
            return 0
        marked = 0
        for area in list(bucket):
            if area.contains(x, y, z):
                self.mark_dirty(area)
                marked += 1
        return marked

    def on_chunk_loaded(self, dim, cx, cz):
        dim_map = self._by_chunk.get(dim)
        if not dim_map:
            return 0
        bucket = dim_map.get((cx, cz))
        if not bucket:
            return 0
        marked = 0
        for area in list(bucket):
            area.unloaded_chunks.discard((cx, cz))
            if not area.unloaded_chunks:
                self.mark_dirty(area)
                marked += 1
        return marked

    def on_chunk_unloaded(self, dim, cx, cz):
        dim_map = self._by_chunk.get(dim)
        if not dim_map:
            return 0
        bucket = dim_map.get((cx, cz))
        if not bucket:
            return 0
        affected = 0
        for area in list(bucket):
            area.unloaded_chunks.add((cx, cz))
            prev_status = area.status
            area.status = AreaStatus.PAUSED_UNLOADED
            self.ports.release(area.core_key)
            if prev_status != area.status and self.on_status_changed is not None:
                self.on_status_changed(area, prev_status)
            affected += 1
        return affected

    def flush_dirty(self):
        # type: () -> int
        """合批刷新本帧全部脏检测区；返回实际执行扫描的次数。"""
        if not self._dirty:
            return 0
        batch = self._dirty
        self._dirty = []
        self._dirty_set.clear()
        count = 0
        for area in batch:
            if area.core_key not in self._areas:
                continue
            self.evaluate_now(area)
            count += 1
        return count

    def evaluate_now(self, area):
        # type: (DetectArea) -> StructureValidationResult
        prev_status = area.status
        prev_variant = area.last_result.variant_id if area.last_result is not None else None
        prev_blocks = area.last_result.actual_blocks if area.last_result is not None else None

        if area.unloaded_chunks:
            area.status = AreaStatus.PAUSED_UNLOADED
            area.port_conflicts = []
            self.ports.release(area.core_key)
            if prev_status != area.status and self.on_status_changed is not None:
                self.on_status_changed(area, prev_status)
            return area.last_result

        self.scans_performed += 1
        block_map = self.world_reader.read_box(area.dim, area.min_pos, area.max_pos)
        if block_map is None:
            area.status = AreaStatus.PAUSED_UNLOADED
            self.ports.release(area.core_key)
            if prev_status != area.status and self.on_status_changed is not None:
                self.on_status_changed(area, prev_status)
            return area.last_result

        res = area.blueprint.evaluate(area.center, block_map, area.facing)
        area.last_result = res
        area.port_conflicts = []

        if res.formed:
            port_poses = []
            for pid in EXCLUSIVE_PORT_IDS:
                port_poses.extend(res.functional_poses.get(pid, ()))
            ok, conflicts = self.ports.claim(area.core_key, area.dim, port_poses)
            if ok:
                area.status = AreaStatus.FORMED
            else:
                area.status = AreaStatus.PORT_CONFLICT
                area.port_conflicts = conflicts
                self.ports.release(area.core_key)
        else:
            area.status = AreaStatus.UNFORMED
            self.ports.release(area.core_key)

        changed = (
            prev_status != area.status
            or (res.formed and prev_variant != res.variant_id)
            or (res.formed and prev_blocks != res.actual_blocks)
        )
        if changed and self.on_status_changed is not None:
            self.on_status_changed(area, prev_status)
        return res
