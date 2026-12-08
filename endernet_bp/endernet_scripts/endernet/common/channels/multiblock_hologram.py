# coding=utf-8
"""多方块全息投影与错块高亮同步通道（纯逻辑，零引擎依赖，Python 2.7 兼容）。

交互约定：
- 玩家手持网络扳手（非潜行）点击任意 7 座多方块核心时，触发 `ACTION_HOLOGRAM` 意图；
- 服务端按等级递增顺序循环切换投影：`关闭 -> 最低等级 -> ... -> 最高等级 -> 关闭`；
- 切换到不同核心时，直接从该核心的最低等级开始展示；
- 客户端收到 `MultiblockHologramUpdate` 后，依据共享的 `BLUEPRINTS_BY_ID` 计算：
  1. 尚未放置（空气）的槽位 → 半透明方块虚影（`BlockPalette` + `AddActorBlockGeometry`）；
  2. 放置了错误方块或侵入必空空腔的位置 → 脉冲红色透视线框高亮；
  3. 玩家远离超过 `HOLOGRAM_MAX_DISTANCE` 格、切换维度或核心被拆除时自动隐藏。
"""

from ..multiblock_palette import AIR_BLOCK_ID, BLUEPRINTS_BY_ID

#: S2C 事件名：服务端下发当前全息投影目标（开启 / 切档 / 关闭）
HOLOGRAM_UPDATE = "endernet:mb_hologram_upd"
#: C2S 事件名：客户端自动隐藏/完成投影时通知服务端归零切档状态
HOLOGRAM_DISMISS = "endernet:mb_hologram_dismiss"

#: 玩家离核心超过该距离（格）时客户端自动隐藏虚影与高亮
HOLOGRAM_MAX_DISTANCE = 24.0
#: 微缩虚影方块边长比例（居中悬浮在每格中心，避免全尺寸贴面叠成一团难以辨认）
HOLOGRAM_MINI_SCALE = 0.52
#: 微缩虚影方块透明度（留出格间空隙后提高清晰度，既保持全息质感又能一眼分辨材质）
HOLOGRAM_GHOST_OPACITY = 0.72
#: 单次同时显示的错块高亮盒上限（防止把核心埋在实心石块里时创建过多模型）
MAX_ERROR_HIGHLIGHTS = 48

#: 各变体中文等级名（用于客户端提示与 UI）
VARIANT_LABELS = {
    "relay_tower": u"四翼星穹中继塔 (5×5×5)",
    "master_spire": u"四柱星穹主骨干 (5×6×5)",
    "qc_5x5": u"四塔刀片超算 (5×5×5)",
    "nm_5x5_std": u"标准四臂龙门 (5×5×5)",
    "nm_5x5_hi": u"高阶双环龙门 (5×5×5)",
    "sg_t1": u"视界 I · 镂空经纬笼 (5×5×5)",
    "sg_t2": u"视界 II · 三轴浑天仪 (5×5×5)",
    "sg_t3": u"视界 III · 巨型戴森球 (7×7×7)",
    "sg_t4": u"视界 IV · 双轨满配戴森球 (7×7×7)",
    "er_a": u"模式 A · 谐振燃料堆 (5×6×5)",
    "er_b": u"模式 B · 熵能湮灭堆 (5×6×5)",
    "im_5x5": u"十字精密加工转塔 (5×5×5)",
    "ca_3": u"低塔 · 4 区块 (3×3×3)",
    "ca_5": u"中塔 · 9 区块 (3×5×3)",
    "ca_7": u"高塔 · 16 区块 (3×7×3)",
}


def ordered_variants(blueprint):
    # type: (object) -> tuple
    """返回按等级从低到高排列的变体列表（`blueprint.variants` 默认按高阶优先匹配）。"""
    return tuple(reversed(blueprint.variants))


def variant_label(variant_id):
    # type: (str) -> object
    return VARIANT_LABELS.get(variant_id, variant_id or u"")


class HologramCycleTracker(object):
    """每名玩家的扳手投影切换状态机（无 -> 等级 1 -> ... -> 最高等级 -> 无）。"""

    def __init__(self):
        #: {player_id: (dim, (x, y, z), tier_index)}
        self._state = {}

    def cycle(self, player_id, dim, core_pos, blueprint):
        # type: (str, int, tuple, object) -> dict
        """推进一次点击状态，返回可直接下发给客户端的载荷字典。"""
        variants = ordered_variants(blueprint)
        total = len(variants)
        pos = (int(core_pos[0]), int(core_pos[1]), int(core_pos[2]))
        dim = int(dim)
        prev = self._state.get(player_id)
        if prev is not None and prev[0] == dim and prev[1] == pos:
            next_idx = prev[2] + 1
        else:
            next_idx = 0

        if total <= 0 or next_idx >= total:
            self._state.pop(player_id, None)
            return {
                "active": False,
                "dim": dim,
                "core_pos": list(pos),
                "blueprint_id": blueprint.blueprint_id,
                "variant_id": "",
                "tier_index": 0,
                "tier_count": total,
            }

        self._state[player_id] = (dim, pos, next_idx)
        chosen = variants[next_idx]
        return {
            "active": True,
            "dim": dim,
            "core_pos": list(pos),
            "blueprint_id": blueprint.blueprint_id,
            "variant_id": chosen.variant_id,
            "tier_index": next_idx + 1,
            "tier_count": total,
        }

    def clear_player(self, player_id):
        self._state.pop(player_id, None)

    def clear_core(self, dim, core_pos):
        pos = (int(core_pos[0]), int(core_pos[1]), int(core_pos[2]))
        dim = int(dim)
        for pid, entry in list(self._state.items()):
            if entry[0] == dim and entry[1] == pos:
                self._state.pop(pid, None)


def diff_hologram_blocks(blueprint_id, variant_id, core_pos, facing, read_block_fn):
    # type: (str, str, tuple, str, object) -> tuple
    """对照当前世界方块，拆分出「待补放的虚影方块」与「不正确的错块坐标」。

    返回 `(missing_blocks, wrong_positions)`：
    - `missing_blocks`: `{(wx, wy, wz): canonical_block_id}`，仅含当前为空气的目标槽位；
    - `wrong_positions`: `[(wx, wy, wz), ...]`（已排序），含槽位放错方块或必空空腔被异物占据的位置；
      只要实际方块属于该槽位 `allowed` 候选集中的任意一种，均视为合法，绝不标红。
    """
    bp = BLUEPRINTS_BY_ID.get(blueprint_id)
    if bp is None:
        return {}, []
    pal = bp.variant_by_id(variant_id).rotated(facing)
    cx, cy, cz = int(core_pos[0]), int(core_pos[1]), int(core_pos[2])

    missing = {}
    wrong = []

    for (rx, ry, rz), allowed in pal.slots.items():
        pos = (cx + rx, cy + ry, cz + rz)
        actual = read_block_fn(pos) or AIR_BLOCK_ID
        if actual == AIR_BLOCK_ID:
            missing[pos] = allowed[0]
        elif actual not in allowed:
            wrong.append(pos)

    for (rx, ry, rz) in pal.air_poses:
        pos = (cx + rx, cy + ry, cz + rz)
        actual = read_block_fn(pos) or AIR_BLOCK_ID
        if actual != AIR_BLOCK_ID:
            wrong.append(pos)

    wrong.sort()
    return missing, wrong


def hologram_lacked_requirements(blueprint_id, variant_id, core_pos, facing, read_block_fn):
    # type: (str, str, tuple, str, object) -> dict
    """核对当前已放置方块是否满足蓝图必需端口/核心数量约束（含单品与组内合计）。

    返回 `{block_id_or_group_label: lacked_count}`；为空 dict 表示全部数量约束均已满足。
    """
    bp = BLUEPRINTS_BY_ID.get(blueprint_id)
    if bp is None:
        return {}
    pal = bp.variant_by_id(variant_id).rotated(facing)
    cx, cy, cz = int(core_pos[0]), int(core_pos[1]), int(core_pos[2])
    found_counts = {}
    for (rx, ry, rz), allowed in pal.slots.items():
        pos = (cx + rx, cy + ry, cz + rz)
        actual = read_block_fn(pos) or AIR_BLOCK_ID
        if actual in allowed:
            found_counts[actual] = found_counts.get(actual, 0) + 1
    lacked = {}
    for bid, req in pal.require_counts.items():
        have = found_counts.get(bid, 0)
        if have < req:
            lacked[bid] = req - have
    for bids, req, lbl in getattr(pal, "require_any_counts", ()):
        have = sum(found_counts.get(bid, 0) for bid in bids)
        if have < req:
            lacked[lbl] = req - have
    return lacked


def build_palette_dict(missing_blocks):
    # type: (dict) -> tuple
    """将待补放方块映射编成 ModSDK `DeserializeBlockPalette` 所需字典（遵循 SkyblueTech 实测坐标序）。

    返回 `(low, size, palette_dict)`；若 `missing_blocks` 为空返回 `(None, None, None)`。
    """
    if not missing_blocks:
        return None, None, None
    xs = [p[0] for p in missing_blocks]
    ys = [p[1] for p in missing_blocks]
    zs = [p[2] for p in missing_blocks]
    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)
    min_z, max_z = min(zs), max(zs)
    size_x = max_x - min_x + 1
    size_y = max_y - min_y + 1
    size_z = max_z - min_z + 1

    common = {}
    states = {}
    for (wx, wy, wz), bid in sorted(missing_blocks.items()):
        dx = wx - min_x
        dy = wy - min_y
        dz = wz - min_z
        # 网易 BlockPalette 索引约定：volume=(size_z, size_x, size_y)，y 最外层、z 最内层
        idx = (dy * size_x + dx) * size_z + dz
        key = (str(bid), 0)
        common.setdefault(key, []).append(idx)
        states.setdefault(key, {})

    palette_dict = {
        "volume": (size_z, size_x, size_y),
        "common": common,
        "states": states,
        "extra": {},
        "actor": {},
        "void": False,
        "eliminateAir": True,
    }
    return (min_x, min_y, min_z), (size_x, size_y, size_z), palette_dict


def build_event_classes(events):
    class MultiblockHologramUpdate(events.CustomS2CEvent):
        name = HOLOGRAM_UPDATE

        def __init__(self, payload=None):
            self.payload = payload if isinstance(payload, dict) else {}

        def marshal(self):
            return self.payload

        @classmethod
        def unmarshal(cls, data):
            return cls(data if isinstance(data, dict) else {})

    class MultiblockHologramDismiss(events.CustomC2SEvent):
        name = HOLOGRAM_DISMISS

        def __init__(self, payload=None, player_id=None):
            self.payload = payload if isinstance(payload, dict) else {}
            self.player_id = player_id

        def marshal(self):
            return self.payload

        @classmethod
        def unmarshal(cls, data):
            payload = dict(data) if isinstance(data, dict) else {}
            return cls(payload, payload.pop("__id__", None))

    return MultiblockHologramUpdate, MultiblockHologramDismiss
