# coding=utf-8
"""设备注册表：位置、区块与实例代次索引。

对应任务 01-04。

四条必须成立的性质：

1. **注册幂等。** 放置一次、引擎重复发事件、启动恢复重复补查，
   都只能产生一个设备实例与一个代次。
2. **维度隔离。** 两个维度的相同坐标是两个不同的设备，互不覆盖。
3. **代次单调。** 同位置换上不同方块（或先拆后放）会分配新代次；
   旧代次回来的延迟任务、请求、订阅因此无法匹配而被丢弃。
4. **卸载不是拆除。** 区块卸载只把记录标记为未加载并卸下运行时能力，
   保留记录与存档；不得执行掉落或删除记录。

记录的 `config` 是设备自带的按格数据（2026-11-09 网络改版起，光缆的切断面与面板就
存在这里，拓扑经 `catalog.CableFaces` 读）。注册时由生命周期从世界读入，之后改它
一律走 `update_config`。
"""

from ...common.identity import (  # noqa: F401 (ChunkKey/NodeKey 仅用于 # type: 注释)
    ChunkKey,
    DeviceRef,
    GenerationAllocator,
    NodeKey,
    is_part_ref,
)

#: `update_config` 比较时「原来没有这个键」的哨兵（与任何值都不相等，包括 None）
_MISSING = object()


class DeviceRecord(object):
    """一个已注册设备实例的运行时记录。"""

    __slots__ = (
        "ref",
        "device_id",
        "facing",
        "config",
        "loaded",
        "spawned_tick",
        "notes",
    )

    def __init__(self, ref, device_id, facing=None, config=None, spawned_tick=0):
        # type: (DeviceRef, str, object, dict, int) -> None
        self.ref = ref
        self.device_id = device_id
        self.facing = facing
        self.config = dict(config or {})
        #: 区块是否已加载。未加载时设备仍存在于存档与索引中。
        self.loaded = True
        self.spawned_tick = spawned_tick
        self.notes = ""

    @property
    def node_key(self):
        return self.ref.node_key

    @property
    def generation(self):
        return self.ref.generation

    @property
    def dimension(self):
        return self.ref.node_key.dimension

    def to_dict(self):
        # type: () -> dict
        return {
            "ref": self.ref.to_dict(),
            "device_id": self.device_id,
            "facing": self.facing,
            "config": dict(self.config),
            "loaded": self.loaded,
            "spawned_tick": self.spawned_tick,
        }

    @classmethod
    def from_dict(cls, data):
        # type: (dict) -> DeviceRecord
        record = cls(
            DeviceRef.from_dict(data["ref"]),
            data["device_id"],
            facing=data.get("facing"),
            config=data.get("config"),
            spawned_tick=data.get("spawned_tick", 0),
        )
        record.loaded = bool(data.get("loaded", True))
        return record

    def __repr__(self):
        return "DeviceRecord(%s @ %r gen=%d%s)" % (
            self.device_id,
            self.node_key,
            self.generation,
            "" if self.loaded else ", unloaded",
        )


class RegisterKind(object):
    """一次注册到底发生了什么。

    必须区分这四种，否则下游无法判断该发布哪种生命周期变化——
    早先 `register()` 在重复注册时**静默**把记录标回已加载，
    随后的 `mark_loaded()` 就检测不到变化、不发 `LOADED`，
    于是区块重载恢复了注册表却没通知拓扑。
    """

    #: 该位置原本没有记录，新建实例与新代次
    CREATED = "created"
    #: 已存在同方块的记录，且本来就是已加载——纯重复通知，什么都不用做
    DUPLICATE = "duplicate"
    #: 已存在同方块的记录，但之前是未加载——区块重新加载，代次不变
    RELOADED = "reloaded"
    #: 同位置换成了别的方块——旧实例终结，新实例新代次
    REPLACED = "replaced"


class RegisterOutcome(object):
    """注册结果。"""

    __slots__ = ("record", "kind", "replaced")

    def __init__(self, record, kind, replaced=None):
        # type: (DeviceRecord, str, DeviceRecord) -> None
        self.record = record
        self.kind = kind
        #: 被同位置新方块顶替掉的旧记录（若有）
        self.replaced = replaced

    @property
    def created(self):
        """是否产生了**新的实例**。重复与重新加载都不是。"""
        return self.kind in (RegisterKind.CREATED, RegisterKind.REPLACED)

    def is_reload(self):
        # type: () -> bool
        return self.kind == RegisterKind.RELOADED

    def is_duplicate(self):
        # type: () -> bool
        return self.kind == RegisterKind.DUPLICATE

    def __bool__(self):
        return self.created

    __nonzero__ = __bool__

    def __repr__(self):
        return "RegisterOutcome(%r, %s)" % (self.record, self.kind)


class DeviceRegistry(object):
    """按位置、区块与代次索引设备记录。"""

    def __init__(self, definitions, allocator=None):
        # type: (object, GenerationAllocator) -> None
        self.definitions = definitions
        self.allocator = allocator if allocator is not None else GenerationAllocator()
        self._by_node = {}
        #: ChunkKey -> set(NodeKey)
        self._by_chunk = {}
        #: 未加载但仍保留在索引中的记录
        self._unloaded = set()
        self.duplicate_events = 0
        self.replacements = 0
        self.reloads = 0
        self.conversions = 0
        self.version = 0

    # -- 注册 / 注销 ---------------------------------------------------

    def register(self, node_key, device_id, facing=None, config=None, tick=0):
        # type: (NodeKey, str, object, dict, int) -> RegisterOutcome
        """注册一个设备实例。重复调用是安全的。"""
        self.definitions.get(device_id)  # 未注册的标识立刻报错，不静默接受

        existing = self._by_node.get(node_key)
        if existing is not None and existing.device_id == device_id:
            self.duplicate_events += 1
            if not existing.loaded:
                # 区块重新加载：把记录标回已加载，但不分配新代次——
                # 方块实例没变，旧任务仍然有效。
                # 必须与「纯重复」区分开：只返回一个 created=False 的话，
                # 下游会把重新加载当成重复吞掉，拓扑就收不到 LOADED。
                existing.loaded = True
                self._unloaded.discard(node_key)
                self.reloads += 1
                self.version += 1
                return RegisterOutcome(existing, RegisterKind.RELOADED)
            # 同一位置同一方块的重复通知（放置事件叠加复查等）。
            return RegisterOutcome(existing, RegisterKind.DUPLICATE)

        replaced = None
        kind = RegisterKind.CREATED
        if existing is not None:
            # 同位置换了别的方块：旧实例就此终结。
            replaced = self._drop(node_key)
            self.replacements += 1
            kind = RegisterKind.REPLACED

        generation = self.allocator.allocate(node_key)
        record = DeviceRecord(
            DeviceRef(node_key, generation),
            device_id,
            facing=facing,
            config=config,
            spawned_tick=tick,
        )
        self._by_node[node_key] = record
        self._by_chunk.setdefault(node_key.chunk_key(), set()).add(node_key)
        self.version += 1
        return RegisterOutcome(record, kind, replaced)

    def convert(self, node_key, device_id):
        # type: (NodeKey, str) -> DeviceRecord
        """同一格的面板宿主换方块（面板底座 ↔ 光缆，2026-11-10）：**同一个实例**，代次、
        config、加载状态都不变，只改型号。返回改过的记录；没有记录、或型号本来就是它返回 None。

        这是全局约束 5 里「同位置替换」的一种：挂着的面板没有离开（它们的引用是宿主位置 +
        宿主代次 + 面名），会话与终端库存都不能因为换了方块就作废。别的设备换方块仍走
        `register` 的 REPLACED（新代次）。随后引擎派发的旧方块移除事件按型号对不上忽略，
        新方块的放置事件按「同位置同方块」当重复（见 `unregister_matching` / `register`）。
        """
        self.definitions.get(device_id)  # 未注册的标识立刻报错，不静默接受
        record = self._by_node.get(node_key)
        if record is None or record.device_id == device_id:
            return None
        record.device_id = device_id
        self.conversions += 1
        self.version += 1
        return record

    def unregister(self, node_key):
        # type: (NodeKey) -> DeviceRecord
        """彻底移除该位置的设备（真实拆除）。"""
        record = self._by_node.get(node_key)
        if record is None:
            return None
        return self._drop(node_key)

    def unregister_matching(self, node_key, device_id):
        # type: (NodeKey, str) -> DeviceRecord
        """仅当该位置的方块种类与事件一致时才移除。

        引擎的移除事件只携带位置与方块名，不带实例代次。
        若该位置已经被另一种方块顶替，这次（迟到的）移除必须无效，
        否则会删掉刚放下的新设备。
        """
        record = self._by_node.get(node_key)
        if record is None or record.device_id != device_id:
            return None
        return self._drop(node_key)

    def unregister_if_generation(self, ref):
        # type: (DeviceRef) -> DeviceRecord
        """按实例代次移除。

        拆除事件可能是延迟到达的：若该位置已经被新方块占用，
        代次对不上，这次移除**必须无效**，否则会删掉刚放下的新设备。
        """
        record = self._by_node.get(ref.node_key)
        if record is None:
            return None
        if record.generation != ref.generation:
            return None
        return self._drop(ref.node_key)

    def _drop(self, node_key):
        # type: (NodeKey) -> DeviceRecord
        record = self._by_node.pop(node_key, None)
        if record is None:
            return None
        bucket = self._by_chunk.get(node_key.chunk_key())
        if bucket is not None:
            bucket.discard(node_key)
            if not bucket:
                del self._by_chunk[node_key.chunk_key()]
        self._unloaded.discard(node_key)
        self.version += 1
        return record

    # -- 记录的 config -------------------------------------------------

    def update_config(self, node_key, changes):
        # type: (NodeKey, dict) -> bool
        """改一条记录的 `config`：`changes` 里值为 None 的键删掉，其余覆盖。返回是否真的变了。

        光缆的切断面与面板（阶段 C）经这里写：拓扑只读 `config`，写的一方一律走这个口子，
        调用方再对该格 `topology.mark_dirty`。没有这条记录返回 False（什么都不改）。
        """
        record = self._by_node.get(node_key)
        if record is None:
            return False
        changed = False
        for key, value in changes.items():
            if value is None:
                if key in record.config:
                    del record.config[key]
                    changed = True
            elif record.config.get(key, _MISSING) != value:
                record.config[key] = value
                changed = True
        return changed

    # -- 加载 / 卸载 ---------------------------------------------------

    def mark_loaded(self, node_key):
        # type: (NodeKey) -> bool
        record = self._by_node.get(node_key)
        if record is None or record.loaded:
            return False
        record.loaded = True
        self._unloaded.discard(node_key)
        self.version += 1
        return True

    def mark_unloaded(self, node_key):
        # type: (NodeKey) -> bool
        """区块卸载：保留记录，只卸下运行时能力。

        **不得**执行拆除掉落，也不得删除记录——重新加载时要恢复同一个实例。
        """
        record = self._by_node.get(node_key)
        if record is None or not record.loaded:
            return False
        record.loaded = False
        self._unloaded.add(node_key)
        self.version += 1
        return True

    def unload_chunk(self, chunk_key):
        # type: (ChunkKey) -> list
        """卸载整个区块，返回受影响的位置列表。"""
        affected = []
        for node_key in sorted(
            self._by_chunk.get(chunk_key, set()), key=lambda k: k.as_key()
        ):
            if self.mark_unloaded(node_key):
                affected.append(node_key)
        return affected

    def is_loaded(self, node_key):
        # type: (NodeKey) -> bool
        record = self._by_node.get(node_key)
        return bool(record is not None and record.loaded)

    # -- 查询 ----------------------------------------------------------

    def get(self, node_key):
        # type: (NodeKey) -> DeviceRecord
        return self._by_node.get(node_key)

    def get_by_ref(self, ref):
        # type: (DeviceRef) -> DeviceRecord
        """按实例代次取记录。代次不符返回 None——这是延迟任务的失效检查。

        **面板引用一律返回 None**（阶段 D）：面板不是注册表成员，只活在宿主光缆的
        `config["parts"]` 里（13 §7）。不认识面板的路径拿到面板引用只会「查不到」，不会
        把它当成那格光缆；要宿主就 `get_by_ref(ref.host())`，要面板经
        `DeviceCatalog.resolve`。
        """
        if is_part_ref(ref):
            return None
        record = self._by_node.get(ref.node_key)
        if record is None or record.generation != ref.generation:
            return None
        return record

    def matches(self, ref):
        # type: (DeviceRef) -> bool
        return self.get_by_ref(ref) is not None

    def matches_key(self, node_key):
        # type: (NodeKey) -> bool
        """该位置是否有已注册的设备（不区分是否已加载）。"""
        return node_key in self._by_node

    def records_in_chunk(self, chunk_key):
        # type: (ChunkKey) -> list
        return [
            self._by_node[key]
            for key in sorted(self._by_chunk.get(chunk_key, set()), key=lambda k: k.as_key())
        ]

    def all_records(self):
        # type: () -> list
        return [self._by_node[key] for key in sorted(self._by_node.keys(), key=lambda k: k.as_key())]

    def device_ids(self):
        # type: () -> set
        return set(record.device_id for record in self._by_node.values())

    def count(self):
        # type: () -> int
        return len(self._by_node)

    def loaded_records(self):
        # type: () -> list
        return [record for record in self.all_records() if record.loaded]

    def controller_records(self):
        # type: () -> list
        """全部控制器实例，**含未加载的**。

        拓扑必须知道「有一个控制器但暂时不可访问」，
        不能因为区块没加载就把它当成已经拆掉（架构规划 6.1）。
        """
        return [
            record
            for record in self.all_records()
            if self.definitions.is_controller(record.device_id)
        ]

    def stats(self):
        # type: () -> dict
        return {
            "devices": len(self._by_node),
            "chunks": len(self._by_chunk),
            "unloaded": len(self._unloaded),
            "duplicate_events": self.duplicate_events,
            "replacements": self.replacements,
            "reloads": self.reloads,
            "conversions": self.conversions,
        }
