# coding=utf-8
"""多方块系统与 EnderNet 存储服务 / 自动合成样板池的纯 Python 桥接层。

1. `SingularityStorageMedium`：把 `SingularityStabilizerMachine` 包装为 `StorageService`
   可挂载的虚拟存储介质——终界终端、物品/流体总线与自动合成可直接透明存取奇点仓库，
   并在奇点进入 `STASIS_READONLY` 时只拦截写入、始终放行取出。
2. `decode_nano_matrix_entries`：把 `NanoMatrixMachine.patterns` 解码成 `PatternEntry`
   列表，供 `PatternStore.sync_virtual_provider` 索引给工厂终端与规划器。
"""

import json

from ...common.protocol import Reason, TransferReceipt, TransferStatus
from ...common.resources import unbox_engine_value
from ...common.resources.key import MICRO_UNITS_PER_UNIT, ResourceKey
from ..crafting import patterns as pattern_codec
from ..crafting.providers.store import PatternEntry
from ..storage.medium import (
    DIRECTION_READ,
    DIRECTION_WRITE,
    MediumPlan,
    MediumRecovery,
)

#: 视界 IV（无上限）对外部接口汇报的巨大安全整型上界
UNLIMITED_TYPES = 10 ** 6
UNLIMITED_UNITS = 10 ** 12


def resource_key_to_storage_id(key):
    # type: (ResourceKey) -> str
    raw = key.raw_identity
    has_extra = bool(raw) and (any(raw.values()) if isinstance(raw, dict) else True)
    if key.is_item() and not key.aux and not has_extra:
        return str(key.name)
    return "rk:" + json.dumps(key.to_dict(), sort_keys=True, separators=(",", ":"))


def storage_id_to_resource_key(raw_key):
    # type: (str) -> ResourceKey
    text = str(raw_key)
    if text.startswith("rk:"):
        try:
            return ResourceKey.from_dict(json.loads(text[3:]))
        except Exception:
            pass
    return ResourceKey.item(text, 0)


class _SingularitySpecView(object):
    __slots__ = ("label", "max_types", "capacity_units")

    def __init__(self, label, max_types, capacity_units):
        self.label = label
        self.max_types = max_types
        self.capacity_units = capacity_units


class SingularityStorageMedium(object):
    """将 `SingularityStabilizerMachine` 适配为 `StorageService` 兼容介质。"""

    model_id = "endernet:singularity_stabilizer_core"
    recovery = MediumRecovery.OK
    orphaned = False

    def __init__(self, medium_id, machine, on_mutated=None):
        self.medium_id = str(medium_id)
        self.machine = machine
        self._on_mutated = on_mutated
        self.revision = 0

    @property
    def spec(self):
        t_lim, c_lim, _m, _c, _e = self.machine._spec()
        return _SingularitySpecView(
            u"物质奇点稳定器(视界%d)" % self.machine.horizon_tier,
            UNLIMITED_TYPES if t_lim is None else int(t_lim),
            UNLIMITED_UNITS if c_lim is None else int(c_lim),
        )

    def is_tradeable(self):
        return self.machine.can_extract()

    def recovery_reason(self):
        return ""

    def recovery_detail(self):
        return ""

    def max_types(self):
        return self.spec.max_types

    def used_types(self):
        return len(self.machine.storage)

    def remaining_types(self):
        return max(0, self.max_types() - self.used_types())

    def capacity_micro(self):
        return self.spec.capacity_units * MICRO_UNITS_PER_UNIT

    @property
    def used_micro(self):
        total = 0
        for raw_key, cnt in self.machine.storage.items():
            rk = storage_id_to_resource_key(raw_key)
            total += rk.micro_units(int(cnt))
        return total

    def free_micro(self):
        return max(0, self.capacity_micro() - self.used_micro)

    def remaining_capacity_micro(self):
        return self.free_micro()

    def remaining_capacity_units(self):
        return self.remaining_capacity_micro() // MICRO_UNITS_PER_UNIT

    def capacity_lines(self):
        t_lim, c_lim, _m, _c, _e = self.machine._spec()
        return (
            u"剩余种类数：%s" % (u"无上限" if t_lim is None else str(self.remaining_types())),
            u"剩余总数量：%s" % (u"无上限" if c_lim is None else (u"%d 单位物" % self.remaining_capacity_units())),
        )

    def capacity_view(self):
        return {
            "max_types": self.max_types(),
            "used_types": self.used_types(),
            "remaining_types": self.remaining_types(),
            "capacity_micro": self.capacity_micro(),
            "used_micro": self.used_micro,
            "remaining_micro": self.remaining_capacity_micro(),
            "remaining_units": self.remaining_capacity_units(),
            "lines": list(self.capacity_lines()),
        }

    def count_of(self, key):
        raw_key = resource_key_to_storage_id(key)
        return int(self.machine.storage.get(raw_key, 0))

    def stored_view(self):
        out = {}
        for raw_key, cnt in self.machine.storage.items():
            val = int(cnt)
            if val > 0:
                rk = storage_id_to_resource_key(raw_key)
                out[rk] = out.get(rk, 0) + val
        return out

    def keys(self):
        return tuple(sorted(self.stored_view().keys(), key=lambda k: k.canonical()))

    def mount_view(self):
        return {
            "medium_id": self.medium_id,
            "model_id": self.model_id,
            "label": self.spec.label,
            "capacity_micro": self.capacity_micro(),
            "used_micro": self.used_micro,
            "free_micro": self.free_micro(),
            "types": self.used_types(),
            "max_types": self.max_types(),
            "entries": len(self.machine.storage),
            "capacity": self.capacity_view(),
            "revision": self.revision,
            "recovery": self.recovery,
            "tradeable": self.is_tradeable(),
            "orphaned": False,
        }

    def refresh_budget(self, now_tick):
        pass

    def plan(self, key, count, direction, now_tick):
        count = int(count)
        if count <= 0:
            return MediumPlan(False, Reason.INVALID_COUNT, key, direction, count, 0, 0)
        unit = key.micro_units(1)
        limit_per_op = max(64, int(self.machine.throughput_per_second()))

        if direction == DIRECTION_WRITE:
            if not self.machine.can_insert():
                return MediumPlan(
                    False, Reason.NO_CAPACITY, key, DIRECTION_WRITE, count, 0, 0,
                    detail=u"奇点处于静滞只读态，仅允许取出",
                )
            raw_key = resource_key_to_storage_id(key)
            t_lim, c_lim, _m, _c, _e = self.machine._spec()
            if raw_key not in self.machine.storage and t_lim is not None and len(self.machine.storage) >= t_lim:
                return MediumPlan(False, Reason.TYPE_LIMIT_REACHED, key, DIRECTION_WRITE, count, 0, 0)
            accepted = min(count, limit_per_op)
            if c_lim is not None:
                room = max(0, int(c_lim) - sum(self.machine.storage.values()))
                if room <= 0:
                    return MediumPlan(False, Reason.NO_CAPACITY, key, DIRECTION_WRITE, count, 0, 0)
                accepted = min(accepted, room)
            return MediumPlan(True, "", key, DIRECTION_WRITE, count, accepted, accepted * unit)

        if direction == DIRECTION_READ:
            if not self.machine.can_extract():
                return MediumPlan(False, Reason.MEDIUM_NOT_MOUNTED, key, DIRECTION_READ, count, 0, 0)
            have = self.count_of(key)
            if have <= 0:
                return MediumPlan(False, Reason.INSUFFICIENT_STOCK, key, DIRECTION_READ, count, 0, 0)
            accepted = min(count, have, limit_per_op)
            return MediumPlan(True, "", key, DIRECTION_READ, count, accepted, accepted * unit)

        raise ValueError("未知转移方向: %r" % (direction,))

    def commit(self, plan, now_tick):
        if not plan.ok or plan.accepted <= 0:
            return 0
        raw_key = resource_key_to_storage_id(plan.key)
        if plan.direction == DIRECTION_WRITE:
            moved = self.machine.insert_item(raw_key, plan.accepted)
        elif plan.direction == DIRECTION_READ:
            moved = self.machine.extract_item(raw_key, plan.accepted)
        else:
            return 0
        if moved > 0:
            self.revision += 1
            if self._on_mutated is not None:
                self._on_mutated(self.machine)
        return moved

    # -- StorageProvider 鸭子契约（供 StorageService._provider_for 直接调度）--

    def plan_transfer(self, medium_id, key, count, direction, now_tick):
        if medium_id != self.medium_id:
            return None
        return self.plan(key, count, direction, now_tick)

    def write(self, medium_id, key, count, budget):
        now_tick = getattr(budget, "now_tick", 0)
        op_id = getattr(budget, "op_id", "")
        plan = self.plan(key, count, DIRECTION_WRITE, now_tick)
        if not plan.ok or plan.accepted <= 0:
            return TransferReceipt(op_id, count, 0, TransferStatus.REFUSED, plan.reason or Reason.NO_CAPACITY, key)
        moved = self.commit(plan, now_tick)
        status = TransferStatus.COMPLETE if moved >= count else (TransferStatus.PARTIAL if moved > 0 else TransferStatus.REFUSED)
        return TransferReceipt(op_id, count, moved, status, "" if moved > 0 else Reason.NO_CAPACITY, key)

    def read(self, medium_id, key, count, budget):
        now_tick = getattr(budget, "now_tick", 0)
        op_id = getattr(budget, "op_id", "")
        plan = self.plan(key, count, DIRECTION_READ, now_tick)
        if not plan.ok or plan.accepted <= 0:
            return TransferReceipt(op_id, count, 0, TransferStatus.REFUSED, plan.reason or Reason.INSUFFICIENT_STOCK, key)
        moved = self.commit(plan, now_tick)
        status = TransferStatus.COMPLETE if moved >= count else (TransferStatus.PARTIAL if moved > 0 else TransferStatus.REFUSED)
        return TransferReceipt(op_id, count, moved, status, "" if moved > 0 else Reason.INSUFFICIENT_STOCK, key)


def decode_nano_matrix_entries(machine):
    """把 `NanoMatrixMachine.patterns` 解码成 `{slot_index: PatternEntry}` 字典。"""
    entries = {}
    for idx, raw in enumerate(machine.patterns):
        if not isinstance(raw, dict):
            continue
        item_dict = raw.get("item")
        if not isinstance(item_dict, dict):
            continue
        try:
            decoded = pattern_codec.read_pattern(unbox_engine_value(item_dict.get("userData")))
        except Exception:
            continue
        name = str(item_dict.get("newItemName") or "endernet:encoded_template")
        aux = int(item_dict.get("newAuxValue") or 0)
        entries[idx] = PatternEntry(idx, decoded, ResourceKey.item(name, aux))
    return entries


def decode_industrial_matrix_entries(machine):
    """把 `IndustrialMatrixMachine.patterns`（仅含已安装对应加工核心的页签）解码成 `{slot_index: PatternEntry}`。"""
    entries = {}
    idx = 0
    for raw in machine.patterns:
        if not isinstance(raw, dict):
            continue
        mid = raw.get("machine_id")
        if mid and machine.cores_by_machine.get(mid, 0) <= 0:
            continue
        item_dict = raw.get("item")
        if not isinstance(item_dict, dict):
            continue
        try:
            decoded = pattern_codec.read_pattern(unbox_engine_value(item_dict.get("userData")))
        except Exception:
            continue
        name = str(item_dict.get("newItemName") or "endernet:encoded_template")
        aux = int(item_dict.get("newAuxValue") or 0)
        entries[idx] = PatternEntry(idx, decoded, ResourceKey.item(name, aux))
        idx += 1
    return entries
