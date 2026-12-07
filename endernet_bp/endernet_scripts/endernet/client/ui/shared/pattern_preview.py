# coding=utf-8
"""样板目标产物预览共享模块（纯客户端视图层，零 NBT 修改，Python 2.7 兼容）。

设计原则：
1. 不使用服务端 `SetItemLayer`，避免无法渲染 3D 方块及动态写 NBT 破坏物品指纹；
2. 统一由客户端 `#item_id_aux` 渲染目标产物真实图标（支持原版/本模组/外模任意 3D 方块与 2D 物品），
   并在角标叠一枚微型样板图标以便与真实物品区分；
3. 双端统一触发：`active = locked ^ shift_held`：
   - 移动端（或键鼠点击左侧预览按钮）：单击按钮锁定/解锁常驻预览，跨界面记忆偏好；
   - PC 端：按住 Shift 瞬时翻转预览态（未锁定时按住预览，锁定时按住临时看原始样板），
     离开界面时自动清空 `shift_held` 防止卡键。
"""

from .....tooldelta.ui import Binder
from ....common.resources import unbox_engine_value
from . import keys, stack_size

#: 全局按钮/状态绑定名（终端与原生容器代理屏共用同一套）
TOGGLE_BINDING = "#EnderNetPatternPreview.toggle"
ACTIVE_BINDING = "#EnderNetPatternPreview.active"
SLOT_VISIBLE_BINDING = "#EnderNetPatternPreview.slot_visible"
SLOT_ID_AUX_BINDING = "#EnderNetPatternPreview.slot_id_aux"
INV_VISIBLE_BINDING = "#EnderNetPatternPreview.inv_visible"
INV_ID_AUX_BINDING = "#EnderNetPatternPreview.inv_id_aux"
HOTBAR_VISIBLE_BINDING = "#EnderNetPatternPreview.hotbar_visible"
HOTBAR_ID_AUX_BINDING = "#EnderNetPatternPreview.hotbar_id_aux"

#: 原生容器代理屏轮询本地玩家背包的节流帧数（仅在预览激活时采样）
BACKPACK_REFRESH_FRAMES = 6

#: 样板物品标识集合
PATTERN_ITEM_IDS = frozenset((
    "endernet:encoded_template",
    "endernet:crafting_template",
))

#: 样板 userData 顶层键名（与 `server/crafting/patterns.py` 一致）
PATTERN_DATA_KEY = "endernet:pattern"

#: 解析缓存上限（按 ResourceKey 缓存，防止长时间挂机无界增长）
_CACHE_LIMIT = 512
_OUTPUT_CACHE = {}


def _shift_key_codes():
    board = getattr(keys.OnKeyPressInGame, "KeyBoardType", None)
    codes = set((16, "16"))
    if board is not None:
        for attr in ("KEY_LSHIFT", "KEY_RSHIFT", "KEY_SHIFT", "Shift", "SHIFT"):
            val = getattr(board, attr, None)
            if isinstance(val, int) and not isinstance(val, bool):
                codes.add(val)
                codes.add(str(val))
    return frozenset(codes)


SHIFT_KEY_CODES = _shift_key_codes()


def is_shift_key(key):
    return key in SHIFT_KEY_CODES


class PatternPreviewState(object):
    """客户端会话级样板预览偏好状态（跨界面共享锁定开关）。"""

    def __init__(self):
        self.locked = False

    def toggle_lock(self):
        self.locked = not self.locked
        return self.locked

    def set_locked(self, value):
        self.locked = bool(value)

    def is_active(self, shift_held=False):
        return bool(self.locked) ^ bool(shift_held)

    def reset(self):
        self.locked = False


_STATE = PatternPreviewState()


def get_pattern_preview_state():
    return _STATE


def _unbox_int(value, default=0):
    raw = unbox_engine_value(value)
    if isinstance(raw, bool):
        return default
    try:
        return int(raw)
    except Exception:
        return default


def extract_pattern_output(user_data):
    """从样板 `userData` 提取首要产物 `(item_id, aux)`；非样板或非物品产物返回 `None`。"""
    data = unbox_engine_value(user_data)
    if not isinstance(data, dict):
        return None
    raw_pat = unbox_engine_value(data.get(PATTERN_DATA_KEY))
    if not isinstance(raw_pat, dict):
        return None
    outputs = unbox_engine_value(raw_pat.get("outputs"))
    if not isinstance(outputs, (list, tuple)) or not outputs:
        return None
    first = unbox_engine_value(outputs[0])
    if not isinstance(first, dict):
        return None
    # 兼容新格式 {"resource": {...}} 与旧扁平格式
    res = unbox_engine_value(first.get("resource"))
    if not isinstance(res, dict):
        res = unbox_engine_value(first.get("key"))
    if not isinstance(res, dict):
        return None
    kind = unbox_engine_value(res.get("kind"))
    if kind not in (None, "", "item"):
        return None
    name = unbox_engine_value(res.get("name"))
    if not name:
        return None
    aux = _unbox_int(res.get("aux"), 0)
    return str(name), aux


def pattern_output_of_key(key):
    """读取 `ResourceKey` 对应的样板产物 `(item_id, aux)`，带 O(1) 缓存。"""
    if key is None or getattr(key, "name", None) not in PATTERN_ITEM_IDS:
        return None
    if key in _OUTPUT_CACHE:
        return _OUTPUT_CACHE[key]
    raw_id = getattr(key, "raw_identity", None)
    user_data = raw_id.get("user_data") if isinstance(raw_id, dict) else None
    result = extract_pattern_output(user_data)
    if len(_OUTPUT_CACHE) >= _CACHE_LIMIT:
        _OUTPUT_CACHE.clear()
    _OUTPUT_CACHE[key] = result
    return result


def resolve_key_preview_id_aux(key, preview_active):
    """为自定义容器槽位返回 `(id_aux, is_previewed)`。"""
    if key is None:
        return 0, False
    if preview_active:
        out = pattern_output_of_key(key)
        if out is not None:
            resolved = stack_size.id_aux(out[0], out[1])
            if resolved:
                return int(resolved), True
    return int(stack_size.id_aux(key.name, key.aux) or 0), False


def is_key_previewed(key, preview_active):
    """快速判断一格是否处于样板产物预览态（驱动角标显隐）。"""
    if not preview_active or key is None:
        return False
    out = pattern_output_of_key(key)
    if out is None:
        return False
    return bool(stack_size.id_aux(out[0], out[1]))


def clear_preview_cache():
    _OUTPUT_CACHE.clear()


def normalize_slot_outputs(raw_map):
    """把服务端下发的 `{slot_idx: [item_id, aux]}` 归一化为 `{int: (str, int)}`。"""
    if not isinstance(raw_map, dict):
        return {}
    out = {}
    for k, v in raw_map.items():
        try:
            idx = int(k)
        except Exception:
            continue
        if isinstance(v, (list, tuple)) and len(v) >= 1 and v[0]:
            aux = _unbox_int(v[1], 0) if len(v) >= 2 else 0
            out[idx] = (str(v[0]), aux)
    return out


def read_local_player_inventory():
    """读取客户端本地玩家 36 格背包原始物品列表（0..8 快捷栏，9..35 背包）；离线环境返回 None。"""
    try:
        import mod.client.extraClientApi as client_api
        pid = client_api.GetLocalPlayerId()
        if not pid:
            return None
        comp = client_api.GetEngineCompFactory().CreateItem(pid)
        return comp.GetPlayerAllItems(0, True)
    except Exception:
        return None


def scan_player_pattern_outputs(items):
    """把客户端 36 格物品列表解析为 `{engine_slot: preview_id_aux}` 映射。"""
    if not items:
        return {}
    result = {}
    for slot_idx, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        name = unbox_engine_value(item.get("newItemName") or item.get("itemName"))
        if name not in PATTERN_ITEM_IDS:
            continue
        out = extract_pattern_output(item.get("userData"))
        if out is None:
            continue
        resolved = stack_size.id_aux(out[0], out[1])
        if resolved:
            result[int(slot_idx)] = int(resolved)
    return result


class NativeBackpackPatternPreviewMixin(object):
    """原生 `netease:block_container` 代理屏的玩家背包/快捷栏样板预览混入。

    覆盖玩家下方的 `inventory_items`（引擎槽 9..35）与 `hotbar_items`（引擎槽 0..8），
    直接从客户端本地玩家背包读取样板 `userData`，零服务端同步开销；
    预览未激活时不轮询背包，几乎零性能消耗。
    """

    HAS_BACKPACK_PREVIEW = True
    _pattern_shift_held = False
    _pattern_bag_cache = None
    _pattern_bag_tick = 0

    def _pattern_preview_screen_active(self):
        return bool(getattr(self, "_activated", True))

    def _read_player_inventory(self):
        return read_local_player_inventory()

    def _refresh_pattern_preview_screen(self):
        node = getattr(self, "_screen_node", None)
        if node is not None:
            try:
                node.UpdateScreen(True)
            except Exception:
                pass

    def reset_pattern_preview_shift(self):
        self._pattern_shift_held = False
        self._pattern_bag_cache = None
        self._pattern_bag_tick = 0

    def pattern_preview_active(self):
        return get_pattern_preview_state().is_active(bool(getattr(self, "_pattern_shift_held", False)))

    def refresh_pattern_preview_backpack(self):
        """立即重扫本地玩家背包；若预览结果变化则返回 True。"""
        if not self.HAS_BACKPACK_PREVIEW:
            return False
        items = self._read_player_inventory()
        scanned = scan_player_pattern_outputs(items)
        prev = self._pattern_bag_cache
        self._pattern_bag_cache = scanned
        return prev is not None and prev != scanned

    def tick_pattern_preview_backpack(self):
        """每帧轻量节流检测背包样板变动（仅预览激活时扫描）。"""
        if not self.HAS_BACKPACK_PREVIEW or not self.pattern_preview_active():
            return
        self._pattern_bag_tick = int(getattr(self, "_pattern_bag_tick", 0)) + 1
        if self._pattern_bag_cache is None or (self._pattern_bag_tick % BACKPACK_REFRESH_FRAMES == 0):
            if self.refresh_pattern_preview_backpack():
                self._refresh_pattern_preview_screen()

    def _pattern_backpack_id_aux(self, engine_slot):
        if not self.HAS_BACKPACK_PREVIEW or not self.pattern_preview_active():
            return 0
        if self._pattern_bag_cache is None:
            self.refresh_pattern_preview_backpack()
        return int((self._pattern_bag_cache or {}).get(int(engine_slot), 0))

    @keys.listen_key_event
    def on_pattern_preview_shift_key(self, event):
        if not self._pattern_preview_screen_active():
            return
        if not is_shift_key(getattr(event, "key", None)):
            return
        down = int(getattr(event, "isDown", 0) or 0) == 1
        if bool(getattr(self, "_pattern_shift_held", False)) != down:
            self._pattern_shift_held = down
            if self.pattern_preview_active():
                self.refresh_pattern_preview_backpack()
            self._refresh_pattern_preview_screen()

    @Binder.binding_collection(Binder.BF_BindBool, "inventory_items", INV_VISIBLE_BINDING)
    def bind_pattern_preview_inv_visible(self, index):
        try:
            idx = int(index)
        except Exception:
            return False
        return bool(self._pattern_backpack_id_aux(idx + 9))

    @Binder.binding_collection(Binder.BF_BindInt, "inventory_items", INV_ID_AUX_BINDING)
    def bind_pattern_preview_inv_id_aux(self, index):
        try:
            idx = int(index)
        except Exception:
            return 0
        return self._pattern_backpack_id_aux(idx + 9)

    @Binder.binding_collection(Binder.BF_BindBool, "hotbar_items", HOTBAR_VISIBLE_BINDING)
    def bind_pattern_preview_hotbar_visible(self, index):
        try:
            idx = int(index)
        except Exception:
            return False
        return bool(self._pattern_backpack_id_aux(idx))

    @Binder.binding_collection(Binder.BF_BindInt, "hotbar_items", HOTBAR_ID_AUX_BINDING)
    def bind_pattern_preview_hotbar_id_aux(self, index):
        try:
            idx = int(index)
        except Exception:
            return 0
        return self._pattern_backpack_id_aux(idx)


class NativePatternPreviewMixin(NativeBackpackPatternPreviewMixin):
    """原生 `netease:block_container` 样板容器代理屏复用的样板产物覆盖层混入。

    在 `NativeBackpackPatternPreviewMixin`（玩家背包/快捷栏 + Shift）基础上增加：
    - 移动端左侧切换按钮点击绑定与高亮状态绑定；
    - `netease_container` 集合内各样板槽位的 3D/2D 目标产物图标覆盖渲染。
    """

    def _pattern_preview_slots(self):
        return {}

    def _pattern_slot_id_aux(self, index):
        if not self.pattern_preview_active():
            return 0
        try:
            idx = int(index)
        except Exception:
            return 0
        slots = self._pattern_preview_slots()
        if not slots:
            return 0
        pair = slots.get(idx)
        if pair is None:
            pair = slots.get(str(idx))
        if not isinstance(pair, (list, tuple)) or not pair or not pair[0]:
            return 0
        aux = _unbox_int(pair[1], 0) if len(pair) >= 2 else 0
        return int(stack_size.id_aux(str(pair[0]), aux) or 0)

    @Binder.binding(Binder.BF_ButtonClickUp, TOGGLE_BINDING)
    def on_pattern_preview_toggle(self, params):
        get_pattern_preview_state().toggle_lock()
        if self.pattern_preview_active():
            self.refresh_pattern_preview_backpack()
        self._refresh_pattern_preview_screen()

    @Binder.binding(Binder.BF_BindBool, ACTIVE_BINDING)
    def bind_pattern_preview_active(self):
        return self.pattern_preview_active()

    @Binder.binding_collection(Binder.BF_BindBool, "netease_container", SLOT_VISIBLE_BINDING)
    def bind_pattern_preview_slot_visible(self, index):
        return bool(self._pattern_slot_id_aux(index))

    @Binder.binding_collection(Binder.BF_BindInt, "netease_container", SLOT_ID_AUX_BINDING)
    def bind_pattern_preview_slot_id_aux(self, index):
        return self._pattern_slot_id_aux(index)
