# coding=utf-8
"""T4 多方块系统的引擎边界适配器。

本模块是 `server/adapters/` 的一部分：全部 `mod.*` / `tooldelta.*` 导入均留在
方法体内，保证离线测试与 `ServerBootstrap(bind_engine=False)` 零引擎依赖。

核心职责：
1. `EngineMultiblockBlockReader`：利用 ModSDK `GetBlockPaletteBetweenPos` 批量读取
   检测包围盒方块，结合 `CheckChunkState` 做跨区块未加载安全保护。
2. `EngineChunkKeepalive`：封装 `CreateChunkSource(levelId).SetAddArea / DeleteArea`，
   供亚空间区块锚定塔按配额挂载与回收常加载区域，并在停服/启动时清理遗留区域。
3. `BlockEntityStateStore`：把多方块核心持久状态（网络码、奇点库存、样板列表、
   燃料余额等）以 JSON 存入核心方块实体的 `endernet:multiblock_state` 字段。
4. `handle_core_right_click`：玩家右键多方块核心时输出结构状态 / 缺失坐标诊断，
   并支持快捷投喂燃料与质量块。
5. `place_multiblock_in_world`：在真实世界中按蓝图与朝向完整摆放一台多方块并立即
   触发结构检测（供测试存档验收与调试使用）。
"""

import json

from ...common.identity import NodeKey
from ...common.multiblock_palette import (
    ALL_MONITORED_BLOCK_IDS,
    BLUEPRINTS_BY_ID,
    CORE_BLOCK_IDS,
    FACING_ROTATIONS,
)
from .engine_text import engine_text

FACING_SOUTH = "south"
VALID_FACINGS = tuple(FACING_ROTATIONS.keys())

#: 核心方块实体里存多方块持久状态的字段名
MULTIBLOCK_STATE_FIELD = "endernet:multiblock_state"

#: 亚空间区块锚定塔常加载区域键名前缀（与 ChunkAnchorMachine 一致）
ANCHOR_AREA_PREFIX = "endernet_anchor_"

#: ModSDK `SetAddArea` 冷区块外扩边距（实测 0/16/32 格无法达到 Full 加载，>=48 格可达，取 64 格留安全余量）
ANCHOR_AREA_MARGIN = 64

#: 右键直接向熵能反应堆投喂的快捷物品（与 EntropyReactorMachine.FUELS + 末影粉催化剂一致）
REACTOR_HAND_ITEMS = frozenset((
    "minecraft:blaze_powder",
    "minecraft:popped_chorus_fruit",
    "minecraft:ender_pearl",
    "endernet:resonance_stabilizer_crystal",
    "endernet:dense_mass_cube",
    "endernet:hyper_mass_core",
    "endernet:ender_dust",
))

#: 右键直接向奇点稳定器投喂的质量与结晶物品
SINGULARITY_HAND_ITEMS = frozenset((
    "endernet:dense_mass_cube",
    "endernet:hyper_mass_core",
    "endernet:resonance_stabilizer_crystal",
    "minecraft:cobblestone",
    "minecraft:stone",
    "minecraft:deepslate",
    "minecraft:netherrack",
))


class NullMultiblockBlockReader(object):
    """离线装配用的空方块读取器（不碰引擎，全空返回）。"""

    def is_chunk_loaded(self, dim, cx, cz):
        return False

    def read_box(self, dim, min_pos, max_pos):
        return {}

    def get_facing(self, dim, pos):
        return FACING_SOUTH


def _chunk_in_loaded(loaded, chunk_key):
    if isinstance(loaded, (set, frozenset, list, tuple, dict)):
        return chunk_key in loaded
    return False


class EngineMultiblockBlockReader(object):
    """基于 ModSDK `GetBlockPaletteBetweenPos` 的高速批量方块读取器。"""

    def __init__(self, world=None):
        self._world = world
        self.box_reads = 0
        self.fallback_cell_reads = 0

    def is_chunk_loaded(self, dim, cx, cz):
        # type: (int, int, int) -> bool
        if self._world is not None:
            loaded = getattr(self._world, "_loaded_chunks", None)
            if _chunk_in_loaded(loaded, (dim, cx, cz)):
                return True
        from mod.server.extraServerApi import GetEngineCompFactory, GetLevelId

        comp = GetEngineCompFactory().CreateChunkSource(GetLevelId())
        # 取区块中心采样，避免边界格产生假阴性
        return bool(comp.CheckChunkState(int(dim), (int(cx) * 16 + 8, 64, int(cz) * 16 + 8)))

    def get_facing(self, dim, pos):
        # type: (int, tuple) -> str
        from ....tooldelta.api.server.block import GetBlockStates

        try:
            states = GetBlockStates(int(dim), (int(pos[0]), int(pos[1]), int(pos[2]))) or {}
            facing = states.get("minecraft:cardinal_direction")
            if facing in VALID_FACINGS:
                return str(facing)
        except Exception:
            pass
        return FACING_SOUTH

    def read_box(self, dim, min_pos, max_pos):
        # type: (int, tuple, tuple) -> dict
        """批量读取 `[min_pos, max_pos]` 闭区间内所有格子的方块标识。

        优先走 `GetBlockPaletteBetweenPos` 一次性取出空气与全部被监控 EnderNet 方块，
        仅对极少数既非空气又非 EnderNet 组件的异物格做 `GetBlockNew` 兜底。
        """
        from mod.server.extraServerApi import GetEngineCompFactory, GetLevelId

        self.box_reads += 1
        dim = int(dim)
        x0, y0, z0 = int(min_pos[0]), int(min_pos[1]), int(min_pos[2])
        x1, y1, z1 = int(max_pos[0]), int(max_pos[1]), int(max_pos[2])
        cf = GetEngineCompFactory()
        level_id = GetLevelId()
        block_info = cf.CreateBlockInfo(level_id)

        palette = None
        try:
            block_comp = cf.CreateBlock(level_id)
            palette = block_comp.GetBlockPaletteBetweenPos(
                dim, (x0, y0, z0), (x1, y1, z1), False
            )
        except Exception:
            palette = None

        blocks = {}
        total_cells = (x1 - x0 + 1) * (y1 - y0 + 1) * (z1 - z0 + 1)
        if palette is not None:
            air_local = palette.GetLocalPosListOfBlocks(engine_text("minecraft:air")) or ()
            for lx, ly, lz in air_local:
                blocks[(x0 + int(lx), y0 + int(ly), z0 + int(lz))] = "minecraft:air"
            for bid in ALL_MONITORED_BLOCK_IDS:
                local_list = palette.GetLocalPosListOfBlocks(engine_text(bid))
                if not local_list:
                    continue
                for lx, ly, lz in local_list:
                    blocks[(x0 + int(lx), y0 + int(ly), z0 + int(lz))] = bid
            if len(blocks) >= total_cells:
                return blocks

        # 对少量非空气异物（或 palette 不可用时）逐格补查
        for wx in range(x0, x1 + 1):
            for wy in range(y0, y1 + 1):
                for wz in range(z0, z1 + 1):
                    coord = (wx, wy, wz)
                    if coord in blocks:
                        continue
                    self.fallback_cell_reads += 1
                    info = block_info.GetBlockNew(coord, dim)
                    if info and info.get("name"):
                        blocks[coord] = str(info["name"])
                    else:
                        blocks[coord] = "minecraft:air"
        return blocks


class EngineChunkKeepalive(object):
    """封装网易常加载区域 API，供亚空间区块锚定塔使用。"""

    def __init__(self):
        self._active_keys = set()

    def add_area(self, key, dim, cx, cz):
        # type: (str, int, int, int) -> bool
        from mod.server.extraServerApi import GetEngineCompFactory, GetLevelId

        comp = GetEngineCompFactory().CreateChunkSource(GetLevelId())
        text_key = engine_text(key)
        margin = ANCHOR_AREA_MARGIN
        min_pos = (int(cx) * 16 - margin, -64, int(cz) * 16 - margin)
        max_pos = (int(cx) * 16 + 15 + margin, 319, int(cz) * 16 + 15 + margin)
        ok = bool(comp.SetAddArea(text_key, int(dim), min_pos, max_pos))
        if ok:
            self._active_keys.add(key)
            # 若目标区块尚未完全加载，顺带触发一次异步加载回调，加速冷区块就绪
            try:
                center = (int(cx) * 16 + 8, 64, int(cz) * 16 + 8)
                if not comp.CheckChunkState(int(dim), center):
                    comp.DoTaskOnChunkAsync(int(dim), min_pos, max_pos, lambda _data: None)
            except Exception:
                pass
        return ok

    def remove_area(self, key):
        # type: (str) -> bool
        from mod.server.extraServerApi import GetEngineCompFactory, GetLevelId

        comp = GetEngineCompFactory().CreateChunkSource(GetLevelId())
        self._active_keys.discard(key)
        try:
            return bool(comp.DeleteArea(engine_text(key)))
        except Exception:
            return False

    def cleanup_stale(self, prefix=ANCHOR_AREA_PREFIX):
        # type: (str) -> int
        """启动或停机时清理同前缀遗留的常加载区，防止崩服后永久泄漏。"""
        from mod.server.extraServerApi import GetEngineCompFactory, GetLevelId

        comp = GetEngineCompFactory().CreateChunkSource(GetLevelId())
        removed = 0
        try:
            keys = comp.GetAllAreaKeys() or ()
        except Exception:
            keys = ()
        for key in list(keys):
            if str(key).startswith(prefix):
                try:
                    if comp.DeleteArea(key):
                        removed += 1
                except Exception:
                    pass
        self._active_keys.clear()
        return removed


class BlockEntityStateStore(object):
    """把多方块核心持久状态序列化存入核心方块实体数据。"""

    def load(self, core_key):
        # type: (NodeKey) -> object
        from ....tooldelta.api.server.block import GetBlockEntityData

        try:
            entity = GetBlockEntityData(int(core_key.dimension), core_key.as_tuple())
            if entity is None:
                return None
            raw = entity[MULTIBLOCK_STATE_FIELD]
            if not raw:
                return None
            if isinstance(raw, dict):
                return raw
            return json.loads(raw)
        except Exception:
            return None

    def save(self, core_key, state):
        # type: (NodeKey, dict) -> bool
        from ....tooldelta.api.server.block import GetBlockEntityData

        try:
            entity = GetBlockEntityData(int(core_key.dimension), core_key.as_tuple())
            if entity is None:
                return False
            encoded = json.dumps(state, ensure_ascii=False)
            entity[MULTIBLOCK_STATE_FIELD] = engine_text(encoded)
            return True
        except Exception:
            return False


def send_player_message(player_id, text):
    # type: (str, object) -> bool
    """向单个玩家发送聊天栏提示信息。"""
    if not player_id or not text:
        return False
    try:
        from mod.server.extraServerApi import GetEngineCompFactory, GetLevelId
    except ImportError:
        return False

    try:
        comp = GetEngineCompFactory().CreateMsg(engine_text(player_id))
        comp.NotifyOneMessage(engine_text(player_id), engine_text(text))
        return True
    except Exception:
        try:
            comp = GetEngineCompFactory().CreateGame(GetLevelId())
            comp.SetOneTipMessage(engine_text(player_id), engine_text(text))
            return True
        except Exception:
            return False


EMPTY_SLOT_ITEM = {"newItemName": "minecraft:air", "newAuxValue": 0, "count": 0, "showInHand": True}


def match_machine_recipe(machine_id, definition):
    """校验一条 `PatternDefinition` 是否严格匹配指定加工机型的某条 `MACHINE_RECIPES`（支持整数倍批处理）。"""
    from ...common.materials import MACHINE_RECIPES

    if not machine_id or definition is None:
        return None
    outputs = getattr(definition, "outputs", None) or ()
    inputs = getattr(definition, "inputs", None) or ()
    if len(outputs) != 1 or not inputs:
        return None
    out_stack = outputs[0]
    if not out_stack.key.is_item():
        return None
    out_id = str(out_stack.key.name)
    out_cnt = int(out_stack.count)
    if out_cnt <= 0:
        return None

    pat_in = {}
    for st in inputs:
        if not st.key.is_item():
            return None
        name = str(st.key.name)
        pat_in[name] = pat_in.get(name, 0) + int(st.count)

    for recipe in MACHINE_RECIPES:
        if recipe.machine != machine_id:
            continue
        if recipe.output != out_id:
            continue
        if recipe.count <= 0 or (out_cnt % int(recipe.count)) != 0:
            continue
        mult = out_cnt // int(recipe.count)
        if mult <= 0:
            continue
        rec_in = {}
        for in_id, in_cnt in recipe.inputs:
            rec_in[in_id] = rec_in.get(in_id, 0) + int(in_cnt) * mult
        if rec_in == pat_in:
            return recipe
    return None


def decode_pattern_item(item_dict, require_machine_id=None, require_mode=None):
    """校验并解析一枚已编码样板物品，返回 `(entry_dict, err_msg)`。"""
    import copy
    from ...common.resources import normalize_engine_item, unbox_engine_value
    from ..crafting import patterns as pattern_codec

    if not isinstance(item_dict, dict):
        return None, u"空物品"
    data = normalize_engine_item(item_dict)
    name = str(data.get("newItemName") or "")
    if name not in ("endernet:encoded_template", "endernet:crafting_template"):
        return None, u"仅接受已编码样板"
    user_data = unbox_engine_value(data.get("userData"))
    try:
        decoded = pattern_codec.read_pattern(user_data)
    except Exception:
        return None, u"样板数据无效或损坏"
    if decoded is None or decoded.definition is None:
        return None, u"样板数据无效或损坏"
    defn = decoded.definition
    if not defn.outputs:
        return None, u"样板缺少有效产物"
    if require_mode is not None and getattr(defn, "mode", None) != require_mode:
        return None, u"样板模式与当前机器不匹配"
    if require_machine_id is not None:
        if match_machine_recipe(require_machine_id, defn) is None:
            return None, u"样板配方不属于当前加工机型"
    out = defn.outputs[0]
    summary = defn.summary()
    if isinstance(summary, dict):
        summary = u"%s ×%d" % (out.key.name.split(":", 1)[-1], int(out.count))
    return {
        "item": copy.deepcopy(data),
        "output_id": out.key.name,
        "output_aux": int(out.key.aux),
        "output_count": int(out.count),
        "summary": summary or (u"%s ×%d" % (out.key.name.split(":", 1)[-1], int(out.count))),
    }, ""


def accepts_multiblock_container_put(manager, node_key, slot_index, item_dict):
    """原生容器核心槽位准入校验：返回 `None` 表示非多方块核心，`True/False` 表示放行/拒收。"""
    if manager is None or node_key is None:
        return None
    machine = manager.machine_at(node_key)
    if machine is None:
        return None
    from ...common.resources import is_empty_item, normalize_engine_item
    from ..multiblock.machines import (
        EntropyReactorMachine,
        IndustrialMatrixMachine,
        NanoMatrixMachine,
        SingularityStabilizerMachine,
    )

    if not isinstance(
        machine,
        (NanoMatrixMachine, IndustrialMatrixMachine, SingularityStabilizerMachine, EntropyReactorMachine),
    ):
        return None
    if not machine.formed:
        return False
    data = normalize_engine_item(item_dict)
    if not data or is_empty_item(data):
        return True
    item_id = str(data.get("newItemName") or "")

    if isinstance(machine, NanoMatrixMachine):
        from ..crafting.patterns import MODE_CRAFTING

        entry, _err = decode_pattern_item(data, require_mode=MODE_CRAFTING)
        return entry is not None

    if isinstance(machine, IndustrialMatrixMachine):
        tab = machine.active_tab
        if machine.cores_by_machine.get(tab, 0) <= 0:
            return False
        entry, _err = decode_pattern_item(data, require_machine_id=tab)
        return entry is not None

    if isinstance(machine, SingularityStabilizerMachine):
        if slot_index is not None and int(slot_index) == 1:
            return item_id == "endernet:resonance_stabilizer_crystal"
        return True

    if isinstance(machine, EntropyReactorMachine):
        if slot_index is not None and int(slot_index) == 1:
            return item_id == "endernet:ender_dust"
        if slot_index is not None and int(slot_index) == 0:
            return (
                item_id in EntropyReactorMachine.FUELS
                and EntropyReactorMachine.FUELS[item_id][0] == machine.mode
            )
        return (item_id == "endernet:ender_dust") or (
            item_id in EntropyReactorMachine.FUELS
            and EntropyReactorMachine.FUELS[item_id][0] == machine.mode
        )
    return None


def _default_slot_factory(node_key):
    from .production import NativeSlots
    return NativeSlots(node_key)


def _container_readable(slots, expected_size):
    """确认容器实体已就绪且槽位数足够；避免区块未加载或容器未初始化时把整页清空。"""
    size_fn = getattr(slots, "size", None)
    if callable(size_fn):
        try:
            if int(size_fn() or 0) < int(expected_size):
                return False
        except Exception:
            return False
    return True


def _read_paged_container(slots, page_size, require_mode=None, require_machine_id=None):
    """原子读取当前物理容器页，返回 `(ok, slot_map, raw_snapshot, invalid_slots)`。

    - 若容器不可读或任一槽位读取异常，`ok` 为 `False`，绝不覆盖已有页表；
    - `invalid_slots` 记录无法通过样板解码的非空槽位列表，供翻页前拦阻防吞物品。
    """
    from ...common.resources import is_empty_item

    if not _container_readable(slots, page_size):
        return False, {}, {}, []
    slot_map = {}
    raw_snapshot = {}
    invalid_slots = []
    for idx in range(page_size):
        try:
            item = slots.read(idx)
        except Exception:
            return False, {}, {}, []
        if not item or is_empty_item(item):
            continue
        raw_snapshot[idx] = dict(item)
        entry, _err = decode_pattern_item(
            item,
            require_machine_id=require_machine_id,
            require_mode=require_mode,
        )
        if entry is not None:
            slot_map[idx] = entry
        else:
            invalid_slots.append(idx)
    return True, slot_map, raw_snapshot, invalid_slots


def _write_and_verify_page(slots, page_size, target_entries, fallback_raw):
    """将目标页原子写入物理容器并逐槽读回核对；任一槽写入失败立刻回滚到 `fallback_raw`。"""
    from ...common.resources import is_empty_item

    written = []
    failed = False
    for idx in range(page_size):
        entry = target_entries.get(idx)
        want_item = dict(entry["item"]) if (isinstance(entry, dict) and isinstance(entry.get("item"), dict)) else None
        payload = want_item if want_item is not None else dict(EMPTY_SLOT_ITEM)
        try:
            ok = bool(slots.write(idx, payload))
        except Exception:
            ok = False
        if ok:
            try:
                after = slots.read(idx)
            except Exception:
                ok = False
            else:
                if want_item is None:
                    ok = (not after) or is_empty_item(after)
                else:
                    ok = bool(after) and not is_empty_item(after)
        if not ok:
            failed = True
            break
        written.append(idx)

    if failed:
        for idx in written:
            prev = fallback_raw.get(idx)
            try:
                slots.write(idx, dict(prev) if prev is not None else dict(EMPTY_SLOT_ITEM))
            except Exception:
                pass
        return False
    return True


def sync_nano_matrix_container(machine, slot_factory=None):
    """将纳米装配矩阵核心当前页的 24 格原生容器同步到 `machine.page_items`。返回是否有变更。"""
    if getattr(machine, "_container_mutating", False):
        return False
    from ..crafting.patterns import MODE_CRAFTING

    factory = slot_factory if slot_factory is not None else _default_slot_factory
    try:
        slots = factory(machine.core_key)
    except Exception:
        return False
    ok, slot_map, _raw, _invalid = _read_paged_container(
        slots, machine.PAGE_SIZE, require_mode=MODE_CRAFTING
    )
    if not ok:
        return False
    return machine.set_page_slots(machine.current_page, slot_map)


def hydrate_nano_matrix_container(machine, slot_factory=None):
    """若当前页原生容器全空但存档页有样板（例如旧存档迁移），将样板回填到 24 格原生容器。"""
    if getattr(machine, "_container_mutating", False):
        return False
    from ...common.resources import is_empty_item

    saved = machine.get_page_slots(machine.current_page)
    if not saved:
        return False
    factory = slot_factory if slot_factory is not None else _default_slot_factory
    try:
        slots = factory(machine.core_key)
    except Exception:
        return False
    if not _container_readable(slots, machine.PAGE_SIZE):
        return False
    for idx in range(machine.PAGE_SIZE):
        try:
            item = slots.read(idx)
        except Exception:
            return False
        if item and not is_empty_item(item):
            return False
    wrote = False
    machine._container_mutating = True
    try:
        for idx, entry in saved.items():
            if isinstance(entry, dict) and isinstance(entry.get("item"), dict):
                if slots.write(idx, dict(entry["item"])):
                    wrote = True
    finally:
        machine._container_mutating = False
    return wrote


def switch_nano_matrix_page(machine, new_page, slot_factory=None, error_out=None):
    """原子切换纳米装配矩阵原生 24 格容器所显示的页号（防重入、拒删异常物、写失败回滚）。"""
    if getattr(machine, "_container_mutating", False):
        return False
    from ..crafting.patterns import MODE_CRAFTING

    page_cnt = machine.page_count()
    target = max(0, min(page_cnt - 1, int(new_page)))
    factory = slot_factory if slot_factory is not None else _default_slot_factory
    try:
        slots = factory(machine.core_key)
    except Exception:
        if error_out is not None:
            error_out.append(u"§c容器暂不可读写，已取消翻页")
        return False

    machine._container_mutating = True
    try:
        ok, slot_map, raw_snapshot, invalid_slots = _read_paged_container(
            slots, machine.PAGE_SIZE, require_mode=MODE_CRAFTING
        )
        if not ok:
            if error_out is not None:
                error_out.append(u"§c容器读取失败，已保护当前页样板")
            return False
        machine.set_page_slots(machine.current_page, slot_map)
        if target == machine.current_page:
            return False
        if invalid_slots:
            if error_out is not None:
                error_out.append(u"§c第 %d 格存在无效物品，请先取出再翻页" % (invalid_slots[0] + 1))
            return False
        next_slots = machine.get_page_slots(target)
        if not _write_and_verify_page(slots, machine.PAGE_SIZE, next_slots, raw_snapshot):
            if error_out is not None:
                error_out.append(u"§c翻页写入校验失败，已回滚原页")
            return False
        machine.current_page = target
        return True
    finally:
        machine._container_mutating = False


def _drop_item_dict_to_level(item_dict, dim, pos, drop_fn=None):
    """将单件标准化/引擎物品字典以真实世界掉落物生成（使用 `CreateEngineItemEntity`）。"""
    from ...common.resources import (
        item_dict_for_drop,
        item_key_from_dict,
        normalize_engine_item,
    )
    from ...common.resources.item_codec import with_engine_empty_values
    from .engine_text import engine_item_data

    payload = None
    try:
        norm = normalize_engine_item(dict(item_dict))
        key = item_key_from_dict(norm)
        count = int(norm.get("count", 1) or 1)
        if key is not None and count > 0:
            payload = engine_item_data(item_dict_for_drop(key, count))
    except Exception:
        payload = None

    if payload is None:
        raw = with_engine_empty_values(dict(item_dict))
        name = raw.get("itemName") or raw.get("newItemName") or ""
        if not name or name == "minecraft:air":
            return False
        payload = engine_item_data({
            "itemName": name,
            "auxValue": int(raw.get("auxValue", raw.get("newAuxValue", 0)) or 0),
            "count": max(1, int(raw.get("count", 1) or 1)),
            "enchantData": raw.get("enchantData"),
            "modEnchantData": raw.get("modEnchantData"),
            "customTips": raw.get("customTips", ""),
            "extraId": raw.get("extraId", ""),
            "userData": raw.get("userData"),
            "durability": int(raw.get("durability", 0) or 0),
        })

    if drop_fn is not None:
        return bool(drop_fn(payload, int(dim), tuple(pos)))
    try:
        from ....tooldelta.internal import GetServer
    except ImportError:
        return False
    try:
        entity_id = GetServer().CreateEngineItemEntity(payload, int(dim), tuple(pos))
        return entity_id is not None and entity_id is not False
    except Exception:
        return False


def drop_nano_matrix_overflow_items(machine, drop_fn=None):
    """核心方块被破坏时，把非当前页的已存样板以掉落物形式吐出（当前页由引擎自动掉落），并清空页表防重复掉落。"""
    items = machine.overflow_items_for_drop()
    if hasattr(machine, "clear_all_patterns"):
        machine.clear_all_patterns()
    if not items:
        return 0
    pos = (machine.core_key.x + 0.5, machine.core_key.y + 0.5, machine.core_key.z + 0.5)
    dim = int(machine.core_key.dimension)
    dropped = 0
    for item_dict in items:
        if _drop_item_dict_to_level(item_dict, dim, pos, drop_fn=drop_fn):
            dropped += 1
    return dropped


def sync_industrial_matrix_container(machine, slot_factory=None):
    """将工业加工矩阵核心当前激活页签/子页的 24 格原生容器同步到 `machine.tab_pages`。"""
    if getattr(machine, "_container_mutating", False):
        return False
    tab = machine.active_tab
    page = machine.current_page_for(tab)
    factory = slot_factory if slot_factory is not None else _default_slot_factory
    try:
        slots = factory(machine.core_key)
    except Exception:
        return False
    ok, slot_map, _raw, _invalid = _read_paged_container(
        slots, machine.PAGE_SIZE, require_machine_id=tab
    )
    if not ok:
        return False
    return machine.set_tab_page_slots(tab, page, slot_map)


def hydrate_industrial_matrix_container(machine, slot_factory=None):
    """若当前激活页签/子页原生容器全空但存档页有样板，将样板回填到 24 格原生容器。"""
    if getattr(machine, "_container_mutating", False):
        return False
    from ...common.resources import is_empty_item

    tab = machine.active_tab
    page = machine.current_page_for(tab)
    saved = machine.get_tab_page_slots(tab, page)
    if not saved:
        return False
    factory = slot_factory if slot_factory is not None else _default_slot_factory
    try:
        slots = factory(machine.core_key)
    except Exception:
        return False
    if not _container_readable(slots, machine.PAGE_SIZE):
        return False
    for idx in range(machine.PAGE_SIZE):
        try:
            item = slots.read(idx)
        except Exception:
            return False
        if item and not is_empty_item(item):
            return False
    wrote = False
    machine._container_mutating = True
    try:
        for idx, entry in saved.items():
            if isinstance(entry, dict) and isinstance(entry.get("item"), dict):
                if slots.write(idx, dict(entry["item"])):
                    wrote = True
    finally:
        machine._container_mutating = False
    return wrote


def _swap_industrial_matrix_view(machine, target_tab, target_page, slot_factory=None, error_out=None):
    if getattr(machine, "_container_mutating", False):
        return False
    if target_tab not in machine.MACHINE_TAB_IDS:
        return False
    page_cnt = machine.tab_page_count(target_tab)
    clamped_page = max(0, min(page_cnt - 1, int(target_page)))
    factory = slot_factory if slot_factory is not None else _default_slot_factory
    try:
        slots = factory(machine.core_key)
    except Exception:
        if error_out is not None:
            error_out.append(u"§c容器暂不可读写，已取消切换")
        return False

    cur_tab = machine.active_tab
    cur_page = machine.current_page_for(cur_tab)
    machine._container_mutating = True
    try:
        ok, slot_map, raw_snapshot, invalid_slots = _read_paged_container(
            slots, machine.PAGE_SIZE, require_machine_id=cur_tab
        )
        if not ok:
            if error_out is not None:
                error_out.append(u"§c容器读取失败，已保护当前页样板")
            return False
        machine.set_tab_page_slots(cur_tab, cur_page, slot_map)
        if target_tab == cur_tab and clamped_page == cur_page:
            return False
        if invalid_slots:
            if error_out is not None:
                error_out.append(u"§c第 %d 格存在无效物品，请先取出再切换" % (invalid_slots[0] + 1))
            return False
        next_slots = machine.get_tab_page_slots(target_tab, clamped_page)
        if not _write_and_verify_page(slots, machine.PAGE_SIZE, next_slots, raw_snapshot):
            if error_out is not None:
                error_out.append(u"§c切页写入校验失败，已回滚原页")
            return False
        machine.active_tab = target_tab
        machine.current_page_by_tab[target_tab] = clamped_page
        return True
    finally:
        machine._container_mutating = False


def switch_industrial_matrix_tab(machine, target_tab, slot_factory=None, error_out=None):
    """原子切换工业加工矩阵的配方分类页签（先落盘当前页，再写入目标分类页）。"""
    if target_tab not in machine.MACHINE_TAB_IDS:
        return False
    return _swap_industrial_matrix_view(
        machine, target_tab, machine.current_page_for(target_tab),
        slot_factory=slot_factory, error_out=error_out,
    )


def switch_industrial_matrix_page(machine, new_page, slot_factory=None, error_out=None):
    """原子切换工业加工矩阵当前分类页签的子页码。"""
    return _swap_industrial_matrix_view(
        machine, machine.active_tab, new_page,
        slot_factory=slot_factory, error_out=error_out,
    )


def drop_industrial_matrix_overflow_items(machine, drop_fn=None):
    """核心方块被破坏时，把非当前激活页签/子页的已存样板以掉落物形式吐出。"""
    return drop_nano_matrix_overflow_items(machine, drop_fn=drop_fn)


def drain_port_containers(manager, slot_factory=None, dirty_cores=None, sweep_tick=None):
    # type: (object, object, object, object) -> int
    """从已成型多方块的原生容器端口及交互型核心自动同步/吸入合法物品。

    - 奇点稳定器：`mass_intake_port` / `multiblock_io_port`（9 格）+ 核心自身（2 格）
    - 终界熵能反应堆：`multiblock_io_port`（9 格）+ 核心自身（2 格）
    - 纳米装配矩阵 / 工业加工矩阵：核心自身 24 格样板容器实时同步到持久化页表
    当传入 `dirty_cores` 与 `sweep_tick` 时：
    - 样板矩阵（24 格）仅在脏标或每 40 帧错峰兜底巡检时扫描，消除空闲 5 帧尖峰；
    - 奇点/反应堆/锚定塔端口在脏标时立即吸入，未标脏时按机器序号 5 帧错峰轮询。
    返回本次实际消耗或同步变动的计数。
    """
    if manager is None:
        return 0
    from ...common.resources import is_empty_item
    from ..multiblock.machines import (
        ChunkAnchorMachine,
        EntropyReactorMachine,
        IndustrialMatrixMachine,
        NanoMatrixMachine,
        SingularityStabilizerMachine,
    )

    factory = slot_factory if slot_factory is not None else _default_slot_factory
    consumed_total = 0
    formed = manager.formed_machines()
    for m_idx, machine in enumerate(formed):
        bp_id = machine.blueprint.blueprint_id
        ck = machine.core_key
        is_dirty = (dirty_cores is None) or (ck in dirty_cores)
        if bp_id == "nano_matrix" and isinstance(machine, NanoMatrixMachine):
            if not is_dirty and (sweep_tick is None or ((m_idx + sweep_tick) % 40) != 0):
                continue
            if sync_nano_matrix_container(machine, slot_factory=factory):
                if manager.state_store is not None:
                    manager.state_store.save(ck, machine.save_state())
                consumed_total += 1
            continue
        if bp_id == "industrial_matrix" and isinstance(machine, IndustrialMatrixMachine):
            if not is_dirty and (sweep_tick is None or ((m_idx + sweep_tick) % 40) != 0):
                continue
            if sync_industrial_matrix_container(machine, slot_factory=factory):
                if manager.state_store is not None:
                    manager.state_store.save(ck, machine.save_state())
                consumed_total += 1
            continue

        if bp_id == "singularity" and isinstance(machine, SingularityStabilizerMachine):
            targets = [(ck, 2)]
            for coord in machine.functional_poses.get("endernet:mass_intake_port", ()):
                targets.append((NodeKey.from_tuple(ck.dimension, coord), 9))
            for coord in machine.functional_poses.get("endernet:multiblock_io_port", ()):
                targets.append((NodeKey.from_tuple(ck.dimension, coord), 9))
        elif bp_id == "entropy_reactor" and isinstance(machine, EntropyReactorMachine):
            targets = [(ck, 2)]
            for coord in machine.functional_poses.get("endernet:multiblock_io_port", ()):
                targets.append((NodeKey.from_tuple(ck.dimension, coord), 9))
        elif bp_id == "chunk_anchor" and isinstance(machine, ChunkAnchorMachine):
            targets = []
            for coord in machine.functional_poses.get("endernet:multiblock_io_port", ()):
                targets.append((NodeKey.from_tuple(ck.dimension, coord), 9))
        else:
            continue

        if dirty_cores is not None and not is_dirty:
            port_dirty = any(pkey in dirty_cores for pkey, _ in targets)
            if not port_dirty and (sweep_tick is None or ((m_idx + sweep_tick) % 20) != 0):
                continue

        machine_changed = False
        for pkey, slot_count in targets:
            try:
                slots = factory(pkey)
            except Exception:
                continue
            for idx in range(slot_count):
                try:
                    item = slots.read(idx)
                except Exception:
                    continue
                if not item or is_empty_item(item):
                    continue
                item_id = str(item.get("newItemName") or "")
                count = int(item.get("count", 0))
                if not item_id or count <= 0:
                    continue

                if bp_id == "singularity":
                    if slots.write(idx, EMPTY_SLOT_ITEM):
                        machine.feed_mass(item_id, count)
                        consumed_total += count
                        machine_changed = True
                elif bp_id == "entropy_reactor":
                    valid = (item_id == "endernet:ender_dust") or (
                        item_id in EntropyReactorMachine.FUELS
                        and EntropyReactorMachine.FUELS[item_id][0] == machine.mode
                    )
                    if valid and slots.write(idx, EMPTY_SLOT_ITEM):
                        machine.feed_fuel(item_id, count)
                        consumed_total += count
                        machine_changed = True
                elif bp_id == "chunk_anchor":
                    if item_id == "endernet:resonance_stabilizer_crystal" and slots.write(idx, EMPTY_SLOT_ITEM):
                        machine.feed_crystal(count)
                        consumed_total += count
                        machine_changed = True
        if machine_changed and manager.state_store is not None:
            manager.state_store.save(machine.core_key, machine.save_state())
    return consumed_total


def handle_core_right_click(manager, player_id, dim, pos, item_id=None, open_ui=None):
    # type: (object, str, int, tuple, object, object) -> bool
    """处理玩家右键多方块核心方块：未成型时输出缺失坐标诊断；已成型时打开对应 GUI。"""
    if manager is None:
        return False
    coord = (int(pos[0]), int(pos[1]), int(pos[2]))
    key = NodeKey.from_tuple(int(dim), coord)
    block_id = None
    machine = manager.machine_at(key)
    if machine is None:
        from ....tooldelta.api.server.block import GetBlockName

        block_id = GetBlockName(int(dim), coord)
        if block_id not in CORE_BLOCK_IDS:
            return False
        manager.on_block_placed(int(dim), coord, block_id)
        manager.detector.flush_dirty()
        machine = manager.machine_at(key)
        if machine is None:
            return False

    # 未成型核心：按玩家交互朝向同步核心方向，方便任意朝向搭建与复检
    if not machine.formed:
        try:
            from ....tooldelta.api.server import GetPos
            from .channels.multiblock_hologram import (
                _apply_core_facing,
                facing_from_interaction,
            )

            ppos = GetPos(player_id)
            if ppos is not None:
                cur_facing = manager.world_reader.get_facing(int(dim), coord) or "south"
                desired = facing_from_interaction("", coord, ppos, fallback=cur_facing)
                if desired != cur_facing:
                    _apply_core_facing(int(dim), coord, desired)
                    manager.register_core(key, machine.blueprint.core_id, facing=desired)
        except Exception:
            pass

    # 强制立即复检一次结构，确保成型状态最新
    lines = manager.inspect_core(key, core_block_id=block_id)
    if machine.formed and open_ui is not None:
        if open_ui(player_id, key):
            return True

    if not lines:
        return False
    send_player_message(player_id, u"\n".join(lines))
    return True


def place_multiblock_in_world(dim, blueprint_id, core_pos, variant_id=None,
                              facing=FACING_SOUTH, manager=None, clear_air=True):
    # type: (int, str, tuple, object, str, object, bool) -> dict
    """在真实世界中完整建造一台多方块机器（含清空内部空气腔与写入核心朝向）。

    若传入 `manager`，会立即注册核心、清空脏队列并返回即时检测结果。
    """
    from ....tooldelta.api.server.block import SetBlock, UpdateBlockStates

    blueprint = BLUEPRINTS_BY_ID[blueprint_id]
    dim = int(dim)
    cx, cy, cz = int(core_pos[0]), int(core_pos[1]), int(core_pos[2])
    core = (cx, cy, cz)
    if facing not in VALID_FACINGS:
        facing = FACING_SOUTH

    if clear_air:
        min_pos, max_pos = blueprint.bounding_box(core, facing)
        for wx in range(min_pos[0], max_pos[0] + 1):
            for wy in range(min_pos[1], max_pos[1] + 1):
                for wz in range(min_pos[2], max_pos[2] + 1):
                    SetBlock(dim, (wx, wy, wz), engine_text("minecraft:air"), 0, 0)

    blocks = blueprint.canonical_blocks(core, variant_id=variant_id, facing=facing)
    placed = 0
    for pos, block_id in blocks.items():
        if SetBlock(dim, pos, engine_text(block_id), 0, 0):
            placed += 1
    try:
        UpdateBlockStates(dim, core, {"minecraft:cardinal_direction": engine_text(facing)})
    except Exception:
        pass

    result = {
        "blueprint_id": blueprint_id,
        "core_pos": core,
        "facing": facing,
        "blocks_placed": placed,
        "expected_blocks": len(blocks),
    }
    if manager is not None:
        key = NodeKey.from_tuple(dim, core)
        manager.on_block_placed(dim, core, blueprint.core_id, facing=facing)
        manager.detector.flush_dirty()
        machine = manager.machine_at(key)
        if machine is not None:
            result["formed"] = machine.formed
            result["variant_id"] = machine.variant_id
            result["state"] = machine.state
            result["status_lines"] = machine.status_lines()
    return result
