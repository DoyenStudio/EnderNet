# coding=utf-8
"""7 座 T4 多方块机器的领域逻辑与状态机（Python 2.7 兼容，零引擎直接依赖）。

安全铁律：
- 结构破坏、区块卸载或断电断料绝不清空持久化数据（奇点库存、样板库、储能、锚定列表）；
- 全部状态支持 `save_state()` / `load_state()` 无损持久化与恢复；
- 每座机器提供 `status_summary()` 供右键核心诊断与 UI 展示。
"""

import math

from ...common.materials import (
    CHARGER_ID,
    HOT_PRESS_ID,
    INFUSER_ID,
    INSCRIBER_ID,
    MEDIUM_FABRICATOR_ID,
)
from ...common.protocol import Reason, reason_code

# ---------------------------------------------------------------------------
# 通用基类
# ---------------------------------------------------------------------------

class MachineState(object):
    UNFORMED = "unformed"
    PAUSED_UNLOADED = "paused_unloaded"
    PORT_CONFLICT = "port_conflict"
    OFFLINE_NO_NETWORK = "offline_no_network"
    OFFLINE_NETWORK_INVALID = "offline_network_invalid"
    OFFLINE_CONTROLLER_CONFLICT = "offline_controller_conflict"
    OFFLINE_NO_CONTROLLER = "offline_no_controller"
    OFFLINE_NO_CHANNELS = "offline_no_channels"
    OFFLINE_NO_POWER = "offline_no_power"
    ONLINE = "online"
    BUFFERING = "buffering"
    STASIS_READONLY = "stasis_readonly"


def _reason_detail(reason):
    if isinstance(reason, dict):
        return reason.get("detail") or ""
    return getattr(reason, "detail", "") or ""


def _network_invalid_code_only_no_controller(reasons):
    codes = [reason_code(r) for r in (reasons or ())]
    return bool(codes) and all(c == Reason.NO_CONTROLLER for c in codes)


class MultiblockMachine(object):
    """全部 7 座多方块机器的共同基类。"""

    blueprint_id = ""
    bandwidth_u = 8

    def __init__(self, core_key, blueprint):
        self.core_key = core_key
        self.blueprint = blueprint
        self.formed = False
        self.variant_id = None
        self.facing = "south"
        self.functional_poses = {}
        self.actual_blocks = {}
        self.state = MachineState.UNFORMED
        self.network_connected = False
        self.channels_ok = False
        self.available_channels_u = 0
        self.connected_component_id = None
        self.active_network_port = None
        self.network_powered = False
        self.controller_tier_ok = False
        self.controller_conflict = False
        self.network_runnable = False
        self.network_reasons = ()
        self.last_validation = None

    def _clear_network_context(self):
        self.network_connected = False
        self.channels_ok = False
        self.available_channels_u = 0
        self.connected_component_id = None
        self.active_network_port = None
        self.network_powered = False
        self.controller_tier_ok = False
        self.controller_conflict = False
        self.network_runnable = False
        self.network_reasons = ()

    def on_structure_updated(self, area):
        self.facing = area.facing
        self.last_validation = area.last_result
        if area.is_formed():
            self.formed = True
            self.variant_id = area.last_result.variant_id
            self.functional_poses = dict(area.last_result.functional_poses)
            self.actual_blocks = dict(area.last_result.actual_blocks)
            self._recompute_structure_metrics()
            self._refresh_state()
        else:
            self.formed = False
            self.variant_id = None
            self.functional_poses = {}
            self.actual_blocks = {}
            self._clear_network_context()
            if area.status == "paused_unloaded":
                self.state = MachineState.PAUSED_UNLOADED
            elif area.status == "port_conflict":
                self.state = MachineState.PORT_CONFLICT
            else:
                self.state = MachineState.UNFORMED
            self._on_unformed()

    def _recompute_structure_metrics(self):
        pass

    def _on_unformed(self):
        pass

    def requires_network_connection(self):
        return True

    def set_network_context(self, powered, controller_tier, connected=True,
                            channels_ok=True, available_u=None, component_id=None,
                            controller_conflict=False, network_runnable=True,
                            network_reasons=(), active_port=None):
        self.network_connected = bool(connected)
        self.channels_ok = bool(channels_ok) if self.bandwidth_u > 0 else bool(connected)
        if available_u is not None:
            self.available_channels_u = int(available_u)
        self.connected_component_id = component_id
        self.active_network_port = active_port
        self.network_powered = bool(powered) if self.network_connected else False
        self.controller_conflict = bool(controller_conflict)
        self.network_runnable = bool(network_runnable) if self.network_connected else False
        self.network_reasons = tuple(network_reasons or ())
        self.controller_tier_ok = (
            (not self.controller_conflict)
            and self.network_connected
            and self.network_runnable
            and (int(controller_tier) >= self.blueprint.min_controller_tier)
        )
        self._refresh_state()

    def _refresh_state(self):
        if not self.formed:
            return
        if self.controller_conflict:
            self.state = MachineState.OFFLINE_CONTROLLER_CONFLICT
        elif self.requires_network_connection() and not self.network_connected:
            self.state = MachineState.OFFLINE_NO_NETWORK
        elif not self.network_runnable:
            if _network_invalid_code_only_no_controller(self.network_reasons):
                self.state = MachineState.OFFLINE_NO_CONTROLLER
            else:
                self.state = MachineState.OFFLINE_NETWORK_INVALID
        elif not self.controller_tier_ok:
            self.state = MachineState.OFFLINE_NO_CONTROLLER
        elif self.bandwidth_u > 0 and not self.channels_ok:
            self.state = MachineState.OFFLINE_NO_CHANNELS
        elif not self.network_powered:
            self.state = MachineState.OFFLINE_NO_POWER
        else:
            self.state = MachineState.ONLINE

    def vfx_anchor(self):
        """返回多方块内部空腔中心的世界浮点坐标 `(x, y, z)`，供客户端特效锚定。"""
        if not self.formed:
            return None
        variant = self.blueprint.variant_by_id(self.variant_id)
        pal = variant.rotated(self.facing)
        cx, cy, cz = self.core_key.as_tuple()
        return (
            cx + (pal.min_x + pal.max_x) * 0.5 + 0.5,
            cy + (pal.min_y + pal.max_y) * 0.5 + 0.5,
            cz + (pal.min_z + pal.max_z) * 0.5 + 0.5,
        )

    def power_demand_en(self):
        return 0

    def power_supply_en(self):
        return 0

    def tick(self):
        pass

    def save_state(self):
        return {"blueprint_id": self.blueprint_id}

    def load_state(self, data):
        pass

    def status_lines(self):
        lines = [
            u"§b[%s] §r状态: %s" % (self.blueprint.label, self._state_label()),
        ]
        if self.variant_id:
            lines.append(u"§7形态: %s | 朝向: %s" % (self.variant_id, self.facing))
        return lines

    def _state_label(self):
        if self.state == MachineState.OFFLINE_NETWORK_INVALID:
            details = [d for d in (_reason_detail(r) for r in self.network_reasons) if d]
            if details:
                first = details[0]
                if not isinstance(first, type(u"")):
                    try:
                        first = first.decode("utf-8")
                    except Exception:
                        pass
                return u"§c网络不可用（%s）" % first
            return u"§c网络不可用（基带或拓扑未就绪）"
        return {
            MachineState.UNFORMED: u"§c未成型",
            MachineState.PAUSED_UNLOADED: u"§e跨区块未加载（已安全冻结）",
            MachineState.PORT_CONFLICT: u"§c端口冲突（与其他多方块共用端口）",
            MachineState.OFFLINE_NO_NETWORK: u"§c未接入网络（请用光缆/基带连接多方块网络端口）",
            MachineState.OFFLINE_CONTROLLER_CONFLICT: u"§c控制器冲突（同一网络只允许一台主控）",
            MachineState.OFFLINE_NO_CONTROLLER: u"§e控制器等级不足（需要 %d 级主控）" % self.blueprint.min_controller_tier,
            MachineState.OFFLINE_NO_CHANNELS: u"§c频道不足（需 %du，当前可用 %du）" % (self.bandwidth_u, self.available_channels_u),
            MachineState.OFFLINE_NO_POWER: u"§c能源不足（需 %d EN/t）" % self.power_demand_en(),
            MachineState.ONLINE: u"§a在线运行",
            MachineState.BUFFERING: u"§c60 秒警报缓冲中",
            MachineState.STASIS_READONLY: u"§5视界静滞只读（禁入可取，绝不删档）",
        }.get(self.state, self.state)


# ---------------------------------------------------------------------------
# 1. 终界骨干中枢（Master 5x6x5 / Relay 5x5x5）
# ---------------------------------------------------------------------------

class BackboneMatrixMachine(MultiblockMachine):
    blueprint_id = "backbone"
    bandwidth_u = 0
    #: 主骨干基础无线信号半径（格）；每颗路由加速核 +32 格（满配 3 核 = 160 格）
    BASE_MASTER_SIGNAL_RANGE = 64
    #: 互联中继塔基础无线信号半径（格）；每颗路由加速核 +32 格（满配 1 核 = 160 格）
    BASE_RELAY_SIGNAL_RANGE = 128
    ACC_SIGNAL_BONUS = 32

    def __init__(self, core_key, blueprint):
        super(BackboneMatrixMachine, self).__init__(core_key, blueprint)
        self.mode = "standby"  # "master" | "relay" | "standby"
        self.accelerator_count = 0
        self.network_code = "EN-%s" % core_key.as_tuple().__repr__().replace(" ", "")
        self.paired_master_code = None
        self.pool_capacity_u = 0
        self.pool_used_u = 0
        self.remote_allocations = {}  # {client_id: (dim, demand_u, via_relay)}

    def _recompute_structure_metrics(self):
        self.accelerator_count = len(
            self.functional_poses.get("endernet:routing_accelerator_core", ())
        )
        if self.variant_id == "master_spire" and not self.paired_master_code:
            self.mode = "master"
        else:
            self.mode = "relay"

    def _on_unformed(self):
        self.mode = "standby"
        self.pool_used_u = 0

    def requires_network_connection(self):
        # 主骨干必须通过基带耦合端口紧贴网络基带；中继骨干需要接入网络
        return True

    def set_network_context(self, powered, controller_tier, connected=True,
                            channels_ok=True, available_u=None, component_id=None,
                            controller_conflict=False, network_runnable=True,
                            network_reasons=(), active_port=None):
        # 主骨干通过基带耦合端口紧贴有效基带即作为 4 级主控；未贴基带、基带违规或同网有冲突均离线
        self.network_connected = bool(connected)
        self.channels_ok = bool(connected)
        if available_u is not None:
            self.available_channels_u = int(available_u)
        self.connected_component_id = component_id
        self.active_network_port = active_port
        self.network_powered = bool(powered) if self.network_connected else False
        self.controller_conflict = bool(controller_conflict)
        self.network_runnable = bool(network_runnable) if self.network_connected else False
        self.network_reasons = tuple(network_reasons or ())
        if self.controller_conflict or not self.network_connected or not self.network_runnable:
            self.controller_tier_ok = False
        else:
            self.controller_tier_ok = True if self.mode == "master" else (int(controller_tier) >= 4)
        self._refresh_state()

    def _state_label(self):
        if self.state == MachineState.OFFLINE_NO_NETWORK and self.mode == "master":
            return u"§c未紧贴网络基带（请将基带耦合端口紧贴网络基带）"
        return super(BackboneMatrixMachine, self)._state_label()

    def is_master_controller(self):
        return self.formed and self.mode == "master"

    def controller_tier(self):
        return 4 if self.is_master_controller() else 0

    def bind_to_master(self, master_code):
        """用配置卡将本座骨干绑定到上级主骨干，切换为互联中继模式（不占 R01 主控名额）。"""
        self.paired_master_code = master_code
        if self.formed:
            self.mode = "relay" if master_code else (
                "master" if self.variant_id == "master_spire" else "relay"
            )

    def modulation_overhead(self, via_relay=False):
        if via_relay:
            return 0.0
        return 0.05 if self.accelerator_count > 0 else 0.125

    def update_pool_from_baseband(self, faces_8u=0, faces_16u=0, faces_32u=0):
        """从紧贴的基带核心未占外露面汇总宏域频道池总量。"""
        if not self.is_master_controller():
            self.pool_capacity_u = 0
            return 0
        self.pool_capacity_u = int(faces_8u) * 8 + int(faces_16u) * 16 + int(faces_32u) * 32
        return self.pool_capacity_u

    def allocate_remote(self, client_id, client_dim, demand_u, via_relay=False):
        """远端光猫（32u/64u）或接入面板（16u）向主骨干申领频道。返回 `(ok, deducted_u, reason)`。"""
        if not self.is_master_controller() or self.state != MachineState.ONLINE:
            return False, 0, "backbone_offline"
        if not via_relay and int(client_dim) != int(self.core_key.dimension):
            return False, 0, "cross_dimension_requires_relay"
        overhead = self.modulation_overhead(via_relay=via_relay)
        deducted = int(math.ceil(float(demand_u) * (1.0 + overhead)))
        other_used = 0
        for cid, (_d, du, vr) in self.remote_allocations.items():
            if cid == client_id:
                continue
            ov = self.modulation_overhead(via_relay=vr)
            other_used += int(math.ceil(float(du) * (1.0 + ov)))
        if other_used + deducted > self.pool_capacity_u:
            return False, 0, "pool_exhausted"
        self.remote_allocations[client_id] = (int(client_dim), int(demand_u), bool(via_relay))
        self.pool_used_u = other_used + deducted
        return True, deducted, "ok"

    def release_remote(self, client_id):
        if client_id in self.remote_allocations:
            del self.remote_allocations[client_id]
            total = 0
            for _d, du, vr in self.remote_allocations.values():
                total += int(math.ceil(float(du) * (1.0 + self.modulation_overhead(via_relay=vr))))
            self.pool_used_u = total

    def signal_range(self):
        # type: () -> int
        """无线信号覆盖半径（格），用于便携无线终端与中继塔覆盖判定。"""
        if not self.formed:
            return 0
        base = (
            self.BASE_MASTER_SIGNAL_RANGE
            if self.mode == "master"
            else self.BASE_RELAY_SIGNAL_RANGE
        )
        return int(base + self.ACC_SIGNAL_BONUS * int(self.accelerator_count))

    def power_demand_en(self):
        if not self.formed:
            return 0
        if self.mode == "relay":
            return 128
        base = 48 if self.accelerator_count >= 3 else 32
        return base + int(round(self.pool_used_u * 0.75))

    def save_state(self):
        return {
            "blueprint_id": self.blueprint_id,
            "network_code": self.network_code,
            "paired_master_code": self.paired_master_code,
        }

    def load_state(self, data):
        if not isinstance(data, dict):
            return
        if data.get("network_code"):
            self.network_code = data["network_code"]
        self.paired_master_code = data.get("paired_master_code")

    def ui_data(self):
        loss_pct = int(round(self.modulation_overhead(via_relay=(self.mode == "relay")) * 1000)) / 10.0
        remotes = []
        for cid, (dim, du, vr) in sorted(self.remote_allocations.items()):
            remotes.append({
                "id": str(cid),
                "dim": int(dim),
                "demand_u": int(du),
                "via_relay": bool(vr),
            })
        return {
            "mode": self.mode,
            "accelerator_count": self.accelerator_count,
            "loss_pct": loss_pct,
            "pool_used_u": self.pool_used_u,
            "pool_capacity_u": self.pool_capacity_u,
            "power_en": self.power_demand_en(),
            "signal_range": self.signal_range(),
            "network_code": self.network_code,
            "paired_master_code": self.paired_master_code or "",
            "remotes": remotes,
        }

    def status_lines(self):
        lines = super(BackboneMatrixMachine, self).status_lines()
        if self.formed:
            loss_pct = int(round(self.modulation_overhead(via_relay=(self.mode == "relay")) * 1000)) / 10.0
            lines.append(
                u"§f模式: %s | 加速核: %d | 调制损耗: %.1f%%"
                % (u"主骨干(4级主控)" if self.mode == "master" else u"互联中继(0%损耗)", self.accelerator_count, loss_pct)
            )
            lines.append(
                u"§f网码: %s | 频道池: %d/%du | 信号: %d格 | 耗能: %d EN/t"
                % (self.network_code, self.pool_used_u, self.pool_capacity_u, self.signal_range(), self.power_demand_en())
            )
            if self.mode == "relay" and self.paired_master_code:
                lines.append(u"§a已配对主骨干: §f%s" % self.paired_master_code)
        return lines


# ---------------------------------------------------------------------------
# 2. 量子算力集群（5x5x5 四塔刀片超算）
# ---------------------------------------------------------------------------

class QuantumClusterMachine(MultiblockMachine):
    blueprint_id = "quantum_cluster"
    bandwidth_u = 8

    MEM_MB = 1024 * 1024

    def __init__(self, core_key, blueprint):
        super(QuantumClusterMachine, self).__init__(core_key, blueprint)
        self.memory_bytes = 0
        self.parallel_slots = 0
        self.coupler_count = 0
        self.synergy_links = 0
        self.plan_nodes_per_tick = 8
        self.active_slots = 0

    def _recompute_structure_metrics(self):
        grid = self.actual_blocks
        mem_mb = 0.0
        par = 0.0
        couplers = 0
        links = 0
        coupler_id = "endernet:quantum_coupler"

        for pos, bid in grid.items():
            if bid == coupler_id:
                couplers += 1
                continue
            if bid not in (
                "endernet:quantum_memory_unit",
                "endernet:entangled_memory_unit",
                "endernet:quantum_parallel_unit",
                "endernet:entangled_parallel_unit",
            ):
                continue
            x, y, z = pos
            adj = 0
            for dx, dy, dz in ((1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)):
                if grid.get((x + dx, y + dy, z + dz)) == coupler_id:
                    adj += 1
            links += adj
            mult = 1.0 + 0.25 * adj
            if bid == "endernet:quantum_memory_unit":
                mem_mb += 4.0 * mult
            elif bid == "endernet:entangled_memory_unit":
                mem_mb += 32.0 * mult
            elif bid == "endernet:quantum_parallel_unit":
                par += 16.0 * mult
            elif bid == "endernet:entangled_parallel_unit":
                par += 64.0 * mult

        self.coupler_count = couplers
        self.synergy_links = links
        self.memory_bytes = int(round(mem_mb * self.MEM_MB))
        self.parallel_slots = int(round(par))
        self.plan_nodes_per_tick = min(32, max(8, 8 + self.parallel_slots // 16))

    def _on_unformed(self):
        self.memory_bytes = 0
        self.parallel_slots = 0
        self.coupler_count = 0
        self.synergy_links = 0
        self.active_slots = 0

    def contributed_memory_bytes(self):
        return self.memory_bytes if self.state == MachineState.ONLINE else 0

    def contributed_parallel_slots(self):
        return self.parallel_slots if self.state == MachineState.ONLINE else 0

    def power_demand_en(self):
        if not self.formed:
            return 0
        return 16 + self.active_slots * 8

    def ui_data(self):
        return {
            "memory_mb": round(self.memory_bytes / float(self.MEM_MB), 1),
            "memory_bytes": self.memory_bytes,
            "parallel_slots": self.parallel_slots,
            "coupler_count": self.coupler_count,
            "synergy_links": self.synergy_links,
            "plan_nodes_per_tick": self.plan_nodes_per_tick,
            "active_slots": self.active_slots,
            "power_en": self.power_demand_en(),
            "bandwidth_u": self.bandwidth_u,
        }

    def status_lines(self):
        lines = super(QuantumClusterMachine, self).status_lines()
        if self.formed:
            lines.append(
                u"§f内存: %.1f MB | 并行槽: %d | 耦合协同: %d 面"
                % (self.memory_bytes / float(self.MEM_MB), self.parallel_slots, self.synergy_links)
            )
            lines.append(
                u"§f规划速率: %d 节点/tick | 带宽: 8u | 耗能: %d EN/t"
                % (self.plan_nodes_per_tick, self.power_demand_en())
            )
        return lines


# ---------------------------------------------------------------------------
# 3. 纳米装配矩阵（5x5x5 四臂十字龙门舱）
# ---------------------------------------------------------------------------

class NanoMatrixMachine(MultiblockMachine):
    blueprint_id = "nano_matrix"
    bandwidth_u = 8
    PAGE_SIZE = 24
    VAULT_SLOTS = 36

    def __init__(self, core_key, blueprint):
        super(NanoMatrixMachine, self).__init__(core_key, blueprint)
        self.pattern_slots = 0
        self.concurrent_channels = 0
        self.overclock_count = 0
        self.active_channels = 0
        #: 原生 24 格（8×3）分页容器状态：current_page 为当前挂载进方块容器的页号，
        #: page_items = {page_idx: {slot_idx(0..23): pattern_entry}}，拆外壳不丢失。
        self.current_page = 0
        self.page_items = {}
        #: 翻页/回填写容器期间的重入锁，防止同步派发的 ContainerItemChangedServerEvent 清空源页。
        self._container_mutating = False
        #: 持久化扁平样板表（由 page_items 派生，供 PatternStore 索引）
        self.patterns = []
        #: 样板内容单调修订号（仅在样板表真实变更时递增，供桥接层跳过无变化帧的重复解码）
        self.pattern_revision = 0

    def _recompute_structure_metrics(self):
        vaults = len(self.functional_poses.get("endernet:holographic_pattern_vault", ()))
        sw = len(self.functional_poses.get("endernet:nanite_swarm_core", ()))
        hsw = len(self.functional_poses.get("endernet:hyper_nanite_core", ()))
        oc = len(self.functional_poses.get("endernet:molecular_overclock_unit", ()))
        self.pattern_slots = vaults * self.VAULT_SLOTS
        self.concurrent_channels = sw * 8 + hsw * 16
        self.overclock_count = oc
        # 严禁在此静默修改 current_page（会与方块容器当前显示页错位，导致下次同步覆盖第 0 页）

    def _on_unformed(self):
        self.pattern_slots = 0
        self.concurrent_channels = 0
        self.overclock_count = 0
        self.active_channels = 0

    def page_count(self):
        slots = max(self.PAGE_SIZE, int(self.pattern_slots or 0))
        structural = max(1, (slots + self.PAGE_SIZE - 1) // self.PAGE_SIZE)
        populated = (max(self.page_items.keys()) + 1) if self.page_items else 1
        return max(structural, populated, int(self.current_page) + 1)

    def _rebuild_patterns(self):
        flat = []
        for page_idx in sorted(self.page_items.keys()):
            slots = self.page_items.get(page_idx) or {}
            for slot_idx in sorted(slots.keys()):
                flat.append(slots[slot_idx])
        self.patterns = flat
        self.pattern_revision += 1

    def get_page_slots(self, page_idx):
        return dict(self.page_items.get(int(page_idx), {}))

    def set_page_slots(self, page_idx, slot_map):
        p = int(page_idx)
        normalized = {}
        for k, v in (slot_map or {}).items():
            s = int(k)
            if 0 <= s < self.PAGE_SIZE and v is not None:
                normalized[s] = v
        prev = self.page_items.get(p, {})
        if prev == normalized:
            return False
        if normalized:
            self.page_items[p] = normalized
        else:
            self.page_items.pop(p, None)
        self._rebuild_patterns()
        return True

    def overflow_items_for_drop(self):
        """核心被破坏时，非当前页的已存样板物品字典（当前页由引擎原生容器自动掉落）。"""
        drops = []
        for page_idx in sorted(self.page_items.keys()):
            if page_idx == self.current_page:
                continue
            slots = self.page_items.get(page_idx) or {}
            for slot_idx in sorted(slots.keys()):
                entry = slots[slot_idx]
                if isinstance(entry, dict) and isinstance(entry.get("item"), dict):
                    drops.append(dict(entry["item"]))
        return drops

    def clear_all_patterns(self):
        """核心破坏完成溢出掉落后清空页表，防止重复掉落。"""
        self.page_items = {}
        self.patterns = []
        self.pattern_revision += 1

    def unlocks_nano_assembly(self):
        return self.state == MachineState.ONLINE and self.concurrent_channels > 0

    def max_atomic_batch(self):
        if self.state != MachineState.ONLINE:
            return 0
        return 64 if self.overclock_count > 0 else 1

    def add_pattern(self, pattern_entry):
        if len(self.patterns) >= self.pattern_slots:
            return False
        for p in range(self.page_count()):
            slots = self.page_items.setdefault(p, {})
            for s in range(self.PAGE_SIZE):
                if s not in slots:
                    slots[s] = pattern_entry
                    self._rebuild_patterns()
                    return True
        return False

    def remove_pattern(self, index):
        idx = int(index)
        if idx < 0 or idx >= len(self.patterns):
            return None
        cur = 0
        for p in sorted(self.page_items.keys()):
            slots = self.page_items.get(p) or {}
            for s in sorted(slots.keys()):
                if cur == idx:
                    removed = slots.pop(s)
                    if not slots:
                        self.page_items.pop(p, None)
                    self._rebuild_patterns()
                    return removed
                cur += 1
        return None

    def ui_data(self):
        cur_slots = self.get_page_slots(self.current_page)
        slot_outputs = {}
        for s_idx, entry in cur_slots.items():
            if isinstance(entry, dict) and entry.get("output_id"):
                slot_outputs[str(int(s_idx))] = [
                    str(entry["output_id"]),
                    int(entry.get("output_aux") or 0),
                ]
        return {
            "pattern_count": len(self.patterns),
            "pattern_slots": self.pattern_slots,
            "current_page": self.current_page,
            "page_count": self.page_count(),
            "concurrent_channels": self.concurrent_channels,
            "overclock_count": self.overclock_count,
            "nano_unlocked": self.unlocks_nano_assembly(),
            "power_en": self.power_demand_en(),
            "slot_outputs": slot_outputs,
        }

    def execute_atomic_batch(self, requested_runs, available_parallel_slots):
        """在 1 tick 内执行同配方原子批处理，返回实际提交的配方次数（严格按单次任务计账）。"""
        if self.state != MachineState.ONLINE or self.concurrent_channels <= 0:
            return 0
        limit = min(int(requested_runs), int(available_parallel_slots), self.max_atomic_batch())
        return max(0, limit)

    def power_demand_en(self):
        if not self.formed:
            return 0
        return 16 + self.active_channels * 4

    def save_state(self):
        encoded_pages = {}
        for p, slots in self.page_items.items():
            encoded_pages[str(int(p))] = dict((str(int(s)), entry) for s, entry in slots.items())
        return {
            "blueprint_id": self.blueprint_id,
            "current_page": int(self.current_page),
            "page_items": encoded_pages,
            "patterns": list(self.patterns),
        }

    def load_state(self, data):
        if not isinstance(data, dict):
            return
        self.current_page = max(0, int(data.get("current_page", 0)))
        raw_pages = data.get("page_items")
        if isinstance(raw_pages, dict):
            pages = {}
            overflow = []
            for p_str in sorted(raw_pages.keys(), key=lambda x: int(x)):
                slots = raw_pages.get(p_str)
                if not isinstance(slots, dict):
                    continue
                p_idx = int(p_str)
                s_map = {}
                for s_str in sorted(slots.keys(), key=lambda x: int(x)):
                    entry = slots.get(s_str)
                    if entry is None:
                        continue
                    s_idx = int(s_str)
                    if 0 <= s_idx < self.PAGE_SIZE:
                        s_map[s_idx] = entry
                    else:
                        overflow.append(entry)
                if s_map:
                    pages[p_idx] = s_map
            if overflow:
                next_p = (max(pages.keys()) + 1) if pages else 0
                for idx, entry in enumerate(overflow):
                    pages.setdefault(next_p + idx // self.PAGE_SIZE, {})[idx % self.PAGE_SIZE] = entry
            self.page_items = pages
            self._rebuild_patterns()
        elif isinstance(data.get("patterns"), list):
            pages = {}
            for idx, entry in enumerate(data["patterns"]):
                p = idx // self.PAGE_SIZE
                s = idx % self.PAGE_SIZE
                pages.setdefault(p, {})[s] = entry
            self.page_items = pages
            self._rebuild_patterns()

    def status_lines(self):
        lines = super(NanoMatrixMachine, self).status_lines()
        if self.formed:
            lines.append(
                u"§f全息样板槽: %d/%d | 并发通道: %d 路 | 64x批处理: %s"
                % (
                    len(self.patterns),
                    self.pattern_slots,
                    self.concurrent_channels,
                    u"§a已激活" if self.overclock_count > 0 else u"§7未装超频",
                )
            )
            lines.append(u"§f纳米精密装配锁: %s | 耗能: %d EN/t" % (
                u"§a已解锁" if self.unlocks_nano_assembly() else u"§7离线",
                self.power_demand_en(),
            ))
        return lines


# ---------------------------------------------------------------------------
# 4. 物质奇点稳定器（戴森球镂空引力笼，G7 终局中央存储）
# ---------------------------------------------------------------------------

class SingularityStabilizerMachine(MultiblockMachine):
    blueprint_id = "singularity"
    bandwidth_u = 8

    #: 视界 I~IV 规格：(类型上限, 容量上限, 质量点/分, 稳态结晶周期分钟[0=无需], 基础电耗 EN/t)
    HORIZON_SPECS = {
        1: (1024, 10 ** 8, 16, 0, 128),
        2: (2048, 10 ** 9, 64, 15, 256),
        3: (4096, 10 ** 10, 256, 10, 512),
        4: (None, None, 1024, 5, 1024),
    }
    BUFFER_TICKS_MAX = 1200      # 60 秒应急缓冲
    RECOVER_TICKS_NEEDED = 100   # 5 秒恢复吸积盘
    TICKS_PER_MINUTE = 1200

    MASS_VALUES = {
        "endernet:dense_mass_cube": 80,
        "endernet:hyper_mass_core": 800,
    }

    def __init__(self, core_key, blueprint):
        super(SingularityStabilizerMachine, self).__init__(core_key, blueprint)
        self.horizon_tier = 1
        self.matter_ports = 0
        self.mass_buffer = 0.0
        self.crystal_buffer = 0
        self.crystal_tick_accum = 0
        self.alert_ticks_left = self.BUFFER_TICKS_MAX
        self.recover_ticks = 0
        #: 持久化黑洞仓库：{item_key: int_count} — 绝不因断电/断料/拆壳清空！
        self.storage = {}

    def _recompute_structure_metrics(self):
        tier = 1
        if self.variant_id and self.variant_id.startswith("sg_t"):
            try:
                tier = int(self.variant_id[4:])
            except ValueError:
                tier = 1
        self.horizon_tier = max(1, min(4, tier))
        self.matter_ports = len(
            self.functional_poses.get("endernet:singularity_matter_port", ())
        )

    def _spec(self):
        return self.HORIZON_SPECS[self.horizon_tier]

    def throughput_per_second(self):
        return self.matter_ports * 1024

    def power_demand_en(self):
        if not self.formed:
            return 0
        return self._spec()[4]

    def feed_mass(self, item_id, count=1):
        """喂养废品或压缩质量块对抗霍金辐射，返回增加的质量点数。"""
        if count <= 0:
            return 0
        if item_id == "endernet:resonance_stabilizer_crystal":
            self.crystal_buffer += int(count)
            return 0
        per = self.MASS_VALUES.get(item_id, 1)
        gained = per * int(count)
        self.mass_buffer += gained
        return gained

    def feed_fluid_mb(self, millibuckets):
        if millibuckets <= 0:
            return 0.0
        gained = float(millibuckets) / 1000.0
        self.mass_buffer += gained
        return gained

    def _maintenance_satisfied(self):
        if (
            not self.formed
            or self.controller_conflict
            or not self.network_connected
            or not self.network_runnable
            or not self.controller_tier_ok
            or not self.channels_ok
            or not self.network_powered
        ):
            return False
        _t, _c, mass_per_min, crystal_min, _en = self._spec()
        if self.mass_buffer < (mass_per_min / float(self.TICKS_PER_MINUTE)):
            return False
        if crystal_min > 0 and self.crystal_buffer <= 0 and self.crystal_tick_accum >= crystal_min * self.TICKS_PER_MINUTE:
            return False
        return True

    def missing_maintenance_details(self):
        missing = []
        if not self.network_powered:
            missing.append(u"能源不足（需 %d EN/t）" % self.power_demand_en())
        _t, _c, mass_per_min, crystal_min, _en = self._spec()
        if self.mass_buffer < (mass_per_min / float(self.TICKS_PER_MINUTE)):
            missing.append(u"质量缓冲不足")
        if crystal_min > 0 and self.crystal_buffer <= 0 and self.crystal_tick_accum >= crystal_min * self.TICKS_PER_MINUTE:
            missing.append(u"缺少稳态结晶")
        return missing

    def _refresh_state(self):
        if not self.formed:
            return
        if self.controller_conflict:
            self.state = MachineState.OFFLINE_CONTROLLER_CONFLICT
            return
        if not self.network_connected:
            self.state = MachineState.OFFLINE_NO_NETWORK
            return
        if not self.network_runnable:
            if _network_invalid_code_only_no_controller(self.network_reasons):
                self.state = MachineState.OFFLINE_NO_CONTROLLER
            else:
                self.state = MachineState.OFFLINE_NETWORK_INVALID
            return
        if not self.controller_tier_ok:
            self.state = MachineState.OFFLINE_NO_CONTROLLER
            return
        if not self.channels_ok:
            self.state = MachineState.OFFLINE_NO_CHANNELS
            return
        if self.state not in (MachineState.ONLINE, MachineState.BUFFERING, MachineState.STASIS_READONLY):
            self.state = MachineState.ONLINE if self._maintenance_satisfied() else MachineState.BUFFERING

    def tick(self):
        if not self.formed:
            return
        # 若当前无网络/基带异常/主控不足/频道不足/主控冲突，保持明确离线诊断态，不误报 60s 缓冲
        if self.state in (
            MachineState.OFFLINE_NO_NETWORK,
            MachineState.OFFLINE_NETWORK_INVALID,
            MachineState.OFFLINE_CONTROLLER_CONFLICT,
            MachineState.OFFLINE_NO_CONTROLLER,
            MachineState.OFFLINE_NO_CHANNELS,
        ):
            return
        _t, _c, mass_per_min, crystal_min, _en = self._spec()
        mass_per_tick = mass_per_min / float(self.TICKS_PER_MINUTE)
        crystal_period = crystal_min * self.TICKS_PER_MINUTE

        has_net_and_power = (
            (not self.controller_conflict)
            and self.network_connected
            and self.network_runnable
            and self.controller_tier_ok
            and self.channels_ok
            and self.network_powered
        )
        has_mass = self.mass_buffer >= mass_per_tick
        need_crystal_now = crystal_period > 0 and self.crystal_tick_accum >= crystal_period
        has_crystal = (not need_crystal_now) or self.crystal_buffer > 0

        if has_net_and_power and has_mass and has_crystal:
            self.mass_buffer = max(0.0, self.mass_buffer - mass_per_tick)
            if crystal_period > 0:
                self.crystal_tick_accum += 1
                if self.crystal_tick_accum >= crystal_period:
                    self.crystal_tick_accum -= crystal_period
                    self.crystal_buffer = max(0, self.crystal_buffer - 1)
            if self.state == MachineState.STASIS_READONLY:
                self.recover_ticks += 1
                if self.recover_ticks >= self.RECOVER_TICKS_NEEDED:
                    self.state = MachineState.ONLINE
                    self.alert_ticks_left = self.BUFFER_TICKS_MAX
                    self.recover_ticks = 0
            else:
                self.state = MachineState.ONLINE
                self.alert_ticks_left = self.BUFFER_TICKS_MAX
                self.recover_ticks = 0
        else:
            self.recover_ticks = 0
            if self.alert_ticks_left > 0:
                self.alert_ticks_left -= 1
                self.state = MachineState.BUFFERING
            else:
                self.state = MachineState.STASIS_READONLY

    def can_insert(self):
        return self.formed and self.state in (MachineState.ONLINE, MachineState.BUFFERING)

    def can_extract(self):
        # 安全铁律：即使进入静滞只读态也始终允许取出，彻底防死锁！
        return self.formed and self.state in (
            MachineState.ONLINE,
            MachineState.BUFFERING,
            MachineState.STASIS_READONLY,
        )

    def insert_item(self, item_key, count):
        """向奇点存入物品，返回实际存入数量。静滞只读态下返回 0。"""
        if count <= 0 or not self.can_insert():
            return 0
        type_limit, cap_limit, _m, _c, _e = self._spec()
        if item_key not in self.storage and type_limit is not None and len(self.storage) >= type_limit:
            return 0
        if cap_limit is not None:
            total = sum(self.storage.values())
            room = max(0, cap_limit - total)
            accepted = min(int(count), room)
        else:
            accepted = int(count)
        if accepted <= 0:
            return 0
        self.storage[item_key] = self.storage.get(item_key, 0) + accepted
        return accepted

    def extract_item(self, item_key, count):
        """从奇点取出物品（静滞只读态同样放行），返回实际取出数量。"""
        if count <= 0 or not self.can_extract():
            return 0
        have = self.storage.get(item_key, 0)
        taken = min(have, int(count))
        if taken <= 0:
            return 0
        left = have - taken
        if left <= 0:
            del self.storage[item_key]
        else:
            self.storage[item_key] = left
        return taken

    def save_state(self):
        return {
            "blueprint_id": self.blueprint_id,
            "mass_buffer": self.mass_buffer,
            "crystal_buffer": self.crystal_buffer,
            "crystal_tick_accum": self.crystal_tick_accum,
            "alert_ticks_left": self.alert_ticks_left,
            "storage": dict(self.storage),
        }

    def load_state(self, data):
        if not isinstance(data, dict):
            return
        self.mass_buffer = float(data.get("mass_buffer", 0.0))
        self.crystal_buffer = int(data.get("crystal_buffer", 0))
        self.crystal_tick_accum = int(data.get("crystal_tick_accum", 0))
        self.alert_ticks_left = int(data.get("alert_ticks_left", self.BUFFER_TICKS_MAX))
        raw = data.get("storage")
        if isinstance(raw, dict):
            self.storage = dict((str(k), int(v)) for k, v in raw.items() if int(v) > 0)

    def ui_data(self):
        t_lim, c_lim, m_min, cr_min, en = self._spec()
        return {
            "horizon_tier": self.horizon_tier,
            "matter_ports": self.matter_ports,
            "throughput": self.throughput_per_second(),
            "mass_buffer": round(self.mass_buffer, 1),
            "mass_per_min": m_min,
            "crystal_buffer": self.crystal_buffer,
            "crystal_min": cr_min,
            "stored_types": len(self.storage),
            "type_limit": t_lim,
            "stored_total": sum(self.storage.values()),
            "cap_limit": c_lim,
            "alert_ticks_left": self.alert_ticks_left,
            "power_en": en,
            "can_insert": self.can_insert(),
            "can_extract": self.can_extract(),
        }

    def status_lines(self):
        lines = super(SingularityStabilizerMachine, self).status_lines()
        if self.formed:
            t_lim, c_lim, m_min, cr_min, en = self._spec()
            total_items = sum(self.storage.values())
            lines.append(
                u"§f视界 %d | 种类: %d/%s | 总量: %d/%s"
                % (
                    self.horizon_tier,
                    len(self.storage),
                    u"无上限" if t_lim is None else str(t_lim),
                    total_items,
                    u"无上限" if c_lim is None else str(c_lim),
                )
            )
            lines.append(
                u"§f吞吐: %d/s (%d口) | 质量缓冲: %.1f | 稳态结晶: %d | 电耗: %d EN/t"
                % (self.throughput_per_second(), self.matter_ports, self.mass_buffer, self.crystal_buffer, en)
            )
        return lines


# ---------------------------------------------------------------------------
# 5. 终界熵能反应堆（5x6x5 上下对齐玻璃包环堆）
# ---------------------------------------------------------------------------

class EntropyReactorMachine(MultiblockMachine):
    blueprint_id = "entropy_reactor"
    bandwidth_u = 0

    #: 燃料表：(允许模式, 发电速率 EN/t, 持续 tick, 所需末影粉催化剂)
    FUELS = {
        "minecraft:blaze_powder": ("A", 512, 200, 0),
        "minecraft:popped_chorus_fruit": ("A", 512, 200, 0),
        "minecraft:ender_pearl": ("A", 1024, 300, 0),
        "endernet:resonance_stabilizer_crystal": ("A", 2048, 600, 0),
        "endernet:dense_mass_cube": ("B", 8192, 400, 1),
        "endernet:hyper_mass_core": ("B", 16384, 800, 2),
    }
    CAPACITOR_EN = 5000000

    def __init__(self, core_key, blueprint):
        super(EntropyReactorMachine, self).__init__(core_key, blueprint)
        self.mode = "A"
        self.fuel_core_count = 0
        self.annihilation_core_count = 0
        self.capacitor_count = 0
        self.energy_capacity = self.CAPACITOR_EN
        self.energy_stored = 0
        self.burn_ticks_left = 0
        self.current_rate = 0
        self.fuel_queue = {}  # {item_id: count}
        self.catalyst_dust = 0
        self._generated_this_frame = False

    def _recompute_structure_metrics(self):
        self.fuel_core_count = len(
            self.functional_poses.get("endernet:resonance_fuel_core", ())
        )
        self.annihilation_core_count = len(
            self.functional_poses.get("endernet:entropy_annihilation_core", ())
        )
        self.mode = (
            "B"
            if (self.variant_id == "er_b" or self.annihilation_core_count > 0)
            else "A"
        )
        self.capacitor_count = len(
            self.functional_poses.get("endernet:resonance_capacitor_block", ())
        )
        self.energy_capacity = max(1, self.capacitor_count) * self.CAPACITOR_EN
        if self.energy_stored > self.energy_capacity:
            self.energy_stored = self.energy_capacity

    def max_discharge_rate(self):
        # type: () -> int
        """电容瞬时最大放电速率（EN/t）：模式 A 2048，模式 B 按湮灭核数 4096~16384。"""
        if self.mode == "B":
            cores = self.annihilation_core_count if self.annihilation_core_count > 0 else 4
            return max(4096, min(4, cores) * 4096)
        return 2048

    def requires_network_connection(self):
        return True

    def set_network_context(self, powered, controller_tier, connected=True,
                            channels_ok=True, available_u=None, component_id=None,
                            controller_conflict=False, network_runnable=True,
                            network_reasons=(), active_port=None):
        # 反应堆是发电侧：在有效 3/4 级主控网络中即使网络暂未供电也可上线并冷启动发电，
        # 但 network_powered 必须如实记录当前网络供电状态，绝不在未入网或断网时伪造有电！
        self.network_connected = bool(connected)
        self.channels_ok = bool(connected)
        if available_u is not None:
            self.available_channels_u = int(available_u)
        self.connected_component_id = component_id
        self.active_network_port = active_port
        self.network_powered = bool(powered) if self.network_connected else False
        self.controller_conflict = bool(controller_conflict)
        self.network_runnable = bool(network_runnable) if self.network_connected else False
        self.network_reasons = tuple(network_reasons or ())
        self.controller_tier_ok = (
            (not self.controller_conflict)
            and self.network_connected
            and self.network_runnable
            and (int(controller_tier) >= self.blueprint.min_controller_tier)
        )
        self._refresh_state()

    def _refresh_state(self):
        if not self.formed:
            return
        if self.controller_conflict:
            self.state = MachineState.OFFLINE_CONTROLLER_CONFLICT
        elif not self.network_connected:
            self.state = MachineState.OFFLINE_NO_NETWORK
        elif not self.network_runnable:
            if _network_invalid_code_only_no_controller(self.network_reasons):
                self.state = MachineState.OFFLINE_NO_CONTROLLER
            else:
                self.state = MachineState.OFFLINE_NETWORK_INVALID
        elif not self.controller_tier_ok:
            self.state = MachineState.OFFLINE_NO_CONTROLLER
        else:
            self.state = MachineState.ONLINE

    def accepts_item(self, item_id):
        # type: (str) -> bool
        """判定当前模式是否接受该燃料/催化剂（模式 A 不误吞末影粉；模式 B 向下兼容模式 A 燃料）。"""
        if item_id == "endernet:ender_dust":
            return self.mode == "B"
        spec = self.FUELS.get(item_id)
        if spec is None:
            return False
        return self.mode == "B" or spec[0] == "A"

    def feed_fuel(self, item_id, count=1):
        if count <= 0:
            return False
        if item_id == "endernet:ender_dust":
            if self.mode != "B":
                return False
            self.catalyst_dust += int(count)
            return True
        spec = self.FUELS.get(item_id)
        if spec is None:
            return False
        if self.mode != "B" and spec[0] != "A":
            return False
        self.fuel_queue[item_id] = self.fuel_queue.get(item_id, 0) + int(count)
        return True

    def _try_ignite(self):
        # 95% 满电自动节流，绝不白烧燃料
        if self.energy_stored >= int(self.energy_capacity * 0.95):
            return False
        # 优先烧高能匹配燃料；模式 B 向下兼容模式 A 燃料作为备用燃料
        candidates = sorted(
            self.FUELS.items(), key=lambda kv: -kv[1][1]
        )
        for fid, (req_mode, rate, ticks, need_dust) in candidates:
            if req_mode == "B" and self.mode != "B":
                continue
            if self.fuel_queue.get(fid, 0) <= 0:
                continue
            if self.catalyst_dust < need_dust:
                continue
            self.fuel_queue[fid] -= 1
            if self.fuel_queue[fid] <= 0:
                del self.fuel_queue[fid]
            self.catalyst_dust -= need_dust
            self.burn_ticks_left = ticks
            self.current_rate = rate
            return True
        return False

    def _step_burn(self):
        if not self.formed:
            return
        if self.burn_ticks_left <= 0:
            self.current_rate = 0
            self._try_ignite()
        if self.burn_ticks_left > 0:
            self.burn_ticks_left -= 1
            self.energy_stored = min(self.energy_capacity, self.energy_stored + self.current_rate)
            if self.burn_ticks_left == 0:
                # 燃尽当帧立即尝试无缝续燃，消除燃料切换间隙的 1 tick 闪断
                if not self._try_ignite():
                    self.current_rate = 0

    def produce_for_settle(self):
        """在网络能源结算前执行本帧产电（与 tick() 互斥防重），消除冷启动与切燃料闪断。"""
        if not self.formed or self._generated_this_frame:
            return
        self._step_burn()
        self._generated_this_frame = True

    def tick(self):
        if self._generated_this_frame:
            self._generated_this_frame = False
            return
        self._step_burn()

    def power_supply_en(self):
        if not self.formed or self.state != MachineState.ONLINE:
            return 0
        cap_avail = min(self.energy_stored, self.max_discharge_rate()) if self.energy_stored > 0 else 0
        return max(self.current_rate, cap_avail)

    def draw_energy(self, amount):
        if not self.formed or amount <= 0:
            return 0
        taken = min(self.energy_stored, int(amount))
        self.energy_stored -= taken
        return taken

    def save_state(self):
        return {
            "blueprint_id": self.blueprint_id,
            "energy_stored": self.energy_stored,
            "burn_ticks_left": self.burn_ticks_left,
            "current_rate": self.current_rate,
            "fuel_queue": dict(self.fuel_queue),
            "catalyst_dust": self.catalyst_dust,
        }

    def load_state(self, data):
        if not isinstance(data, dict):
            return
        self.energy_stored = int(data.get("energy_stored", 0))
        self.burn_ticks_left = int(data.get("burn_ticks_left", 0))
        self.current_rate = int(data.get("current_rate", 0))
        self.catalyst_dust = int(data.get("catalyst_dust", 0))
        fq = data.get("fuel_queue")
        if isinstance(fq, dict):
            self.fuel_queue = dict((str(k), int(v)) for k, v in fq.items() if int(v) > 0)

    def ui_data(self):
        return {
            "mode": self.mode,
            "fuel_core_count": self.fuel_core_count,
            "annihilation_core_count": self.annihilation_core_count,
            "current_rate": self.current_rate,
            "discharge_rate": self.max_discharge_rate(),
            "effective_supply": self.power_supply_en(),
            "energy_stored": self.energy_stored,
            "energy_capacity": self.energy_capacity,
            "capacitor_count": self.capacitor_count,
            "burn_ticks_left": self.burn_ticks_left,
            "catalyst_dust": self.catalyst_dust,
            "fuel_queue": dict(self.fuel_queue),
            "fuel_total": sum(self.fuel_queue.values()),
            "throttled": self.energy_stored >= int(self.energy_capacity * 0.95),
        }

    def status_lines(self):
        lines = super(EntropyReactorMachine, self).status_lines()
        if self.formed:
            lines.append(
                u"§f模式 %s | 燃耗产出: +%d EN/t | 供电上限: %d EN/t | 缓存: %d / %d EN"
                % (self.mode, self.current_rate, self.power_supply_en(), self.energy_stored, self.energy_capacity)
            )
            lines.append(
                u"§f电容块: %d | 剩余燃耗: %d tick | 末影粉催化: %d"
                % (self.capacitor_count, self.burn_ticks_left, self.catalyst_dust)
            )
        return lines


# ---------------------------------------------------------------------------
# 6. 谐振工业加工矩阵（5x5x5 十字精密加工转塔）
# ---------------------------------------------------------------------------

class IndustrialMatrixMachine(MultiblockMachine):
    blueprint_id = "industrial_matrix"
    bandwidth_u = 8
    PAGE_SIZE = 24
    SLOTS_PER_CORE = 24

    CORE_TO_MACHINE = {
        "endernet:proc_inscriber_core": (INSCRIBER_ID, 16, 32),
        "endernet:proc_charger_core": (CHARGER_ID, 16, 32),
        "endernet:proc_infuser_core": (INFUSER_ID, 16, 0),
        "endernet:proc_hot_press_core": (HOT_PRESS_ID, 16, 64),
        "endernet:proc_fabricator_core": (MEDIUM_FABRICATOR_ID, 8, 64),
    }

    #: 按 UI 图标分页顺序排列的 5 类加工机型：(machine_id, 短标签, 对应核心方块 ID)
    MACHINE_TABS = (
        (INSCRIBER_ID, u"压印", "endernet:proc_inscriber_core"),
        (CHARGER_ID, u"充能", "endernet:proc_charger_core"),
        (INFUSER_ID, u"灌注", "endernet:proc_infuser_core"),
        (HOT_PRESS_ID, u"热压", "endernet:proc_hot_press_core"),
        (MEDIUM_FABRICATOR_ID, u"封装", "endernet:proc_fabricator_core"),
    )
    MACHINE_TAB_IDS = tuple(t[0] for t in MACHINE_TABS)
    MACHINE_TAB_LABELS = dict((t[0], t[1]) for t in MACHINE_TABS)

    def __init__(self, core_key, blueprint):
        super(IndustrialMatrixMachine, self).__init__(core_key, blueprint)
        self.cores_by_machine = {}
        self.lanes_by_machine = {}
        self.total_cores = 0
        self.active_power = 0
        #: 当前激活的配方分类页签（5 种加工机型之一）
        self.active_tab = INSCRIBER_ID
        #: 每个机型页签当前的子页码：{machine_id: page_idx}
        self.current_page_by_tab = {}
        #: 分机型分子页存储的样板：{machine_id: {page_idx: {slot_idx(0..23): pattern_entry}}}
        self.tab_pages = {}
        #: 翻页/切页签/回填写容器期间的重入锁，防止同步派发的 ContainerItemChangedServerEvent 清空源页。
        self._container_mutating = False
        #: 持久化扁平样板表（由 tab_pages 派生，供 PatternStore 索引）
        self.patterns = []
        #: 样板内容单调修订号（仅在样板表真实变更时递增，供桥接层跳过无变化帧的重复解码）
        self.pattern_revision = 0

    def _recompute_structure_metrics(self):
        cores = {}
        lanes = {}
        total = 0
        for core_id, (machine_id, per_core_lanes, _en) in self.CORE_TO_MACHINE.items():
            cnt = len(self.functional_poses.get(core_id, ()))
            if cnt > 0:
                cores[machine_id] = cnt
                lanes[machine_id] = cnt * per_core_lanes
                total += cnt
        self.cores_by_machine = cores
        self.lanes_by_machine = lanes
        self.total_cores = total
        # 严禁在此静默修改 current_page_by_tab（防止物理容器与页号脱节导致覆盖第 0 页）

    def _on_unformed(self):
        self.cores_by_machine = {}
        self.lanes_by_machine = {}
        self.total_cores = 0
        self.active_power = 0

    def tab_slots_cap(self, machine_id):
        return int(self.cores_by_machine.get(machine_id, 0)) * self.SLOTS_PER_CORE

    def tab_page_count(self, machine_id):
        slots = max(self.PAGE_SIZE, self.tab_slots_cap(machine_id))
        structural = max(1, (slots + self.PAGE_SIZE - 1) // self.PAGE_SIZE)
        pages = self.tab_pages.get(machine_id) or {}
        populated = (max(pages.keys()) + 1) if pages else 1
        cur = max(0, int(self.current_page_by_tab.get(machine_id, 0)))
        return max(structural, populated, cur + 1)

    def current_page_for(self, machine_id=None):
        mid = machine_id or self.active_tab
        return max(0, int(self.current_page_by_tab.get(mid, 0)))

    def tab_pattern_count(self, machine_id):
        pages = self.tab_pages.get(machine_id) or {}
        return sum(len(slots) for slots in pages.values())

    def _rebuild_patterns(self):
        flat = []
        for mid in self.MACHINE_TAB_IDS:
            pages = self.tab_pages.get(mid) or {}
            for p_idx in sorted(pages.keys()):
                slots = pages.get(p_idx) or {}
                for s_idx in sorted(slots.keys()):
                    entry = slots[s_idx]
                    if isinstance(entry, dict):
                        tagged = dict(entry)
                        tagged["machine_id"] = mid
                        flat.append(tagged)
        self.patterns = flat
        self.pattern_revision += 1

    def get_tab_page_slots(self, machine_id, page_idx):
        pages = self.tab_pages.get(machine_id) or {}
        return dict(pages.get(int(page_idx), {}))

    def set_tab_page_slots(self, machine_id, page_idx, slot_map):
        if machine_id not in self.MACHINE_TAB_IDS:
            return False
        p = int(page_idx)
        normalized = {}
        for k, v in (slot_map or {}).items():
            s = int(k)
            if 0 <= s < self.PAGE_SIZE and v is not None:
                entry = dict(v)
                entry["machine_id"] = machine_id
                normalized[s] = entry
        pages = self.tab_pages.setdefault(machine_id, {})
        prev = pages.get(p, {})
        if prev == normalized:
            return False
        if normalized:
            pages[p] = normalized
        else:
            pages.pop(p, None)
            if not pages:
                self.tab_pages.pop(machine_id, None)
        self._rebuild_patterns()
        return True

    def overflow_items_for_drop(self):
        """核心方块被破坏时，非当前激活页签/子页的已存样板物品字典（当前页由引擎原生容器自动掉落）。"""
        drops = []
        cur_tab = self.active_tab
        cur_page = self.current_page_for(cur_tab)
        for mid in self.MACHINE_TAB_IDS:
            pages = self.tab_pages.get(mid) or {}
            for p_idx in sorted(pages.keys()):
                if mid == cur_tab and p_idx == cur_page:
                    continue
                slots = pages.get(p_idx) or {}
                for s_idx in sorted(slots.keys()):
                    entry = slots[s_idx]
                    if isinstance(entry, dict) and isinstance(entry.get("item"), dict):
                        drops.append(dict(entry["item"]))
        return drops

    def clear_all_patterns(self):
        """核心破坏完成溢出掉落后清空页表，防止重复掉落。"""
        self.tab_pages = {}
        self.patterns = []
        self.pattern_revision += 1

    def parallel_lanes_for(self, machine_id):
        if self.state != MachineState.ONLINE:
            return 0
        return self.lanes_by_machine.get(machine_id, 0)

    def power_demand_en(self):
        if not self.formed:
            return 0
        return 16 + self.active_power

    def save_state(self):
        encoded_tabs = {}
        for mid, pages in self.tab_pages.items():
            enc_pages = {}
            for p, slots in pages.items():
                enc_pages[str(int(p))] = dict((str(int(s)), entry) for s, entry in slots.items())
            if enc_pages:
                encoded_tabs[str(mid)] = enc_pages
        return {
            "blueprint_id": self.blueprint_id,
            "active_tab": str(self.active_tab),
            "current_page_by_tab": dict((str(k), int(v)) for k, v in self.current_page_by_tab.items()),
            "tab_pages": encoded_tabs,
        }

    def load_state(self, data):
        if not isinstance(data, dict):
            return
        tab = str(data.get("active_tab") or INSCRIBER_ID)
        self.active_tab = tab if tab in self.MACHINE_TAB_IDS else INSCRIBER_ID
        raw_cur = data.get("current_page_by_tab")
        if isinstance(raw_cur, dict):
            self.current_page_by_tab = dict(
                (str(k), max(0, int(v)))
                for k, v in raw_cur.items()
                if str(k) in self.MACHINE_TAB_IDS
            )
        raw_tabs = data.get("tab_pages")
        if isinstance(raw_tabs, dict):
            tabs = {}
            for mid, raw_pages in raw_tabs.items():
                mid_s = str(mid)
                if mid_s not in self.MACHINE_TAB_IDS or not isinstance(raw_pages, dict):
                    continue
                pages = {}
                for p_str, slots in raw_pages.items():
                    if not isinstance(slots, dict):
                        continue
                    p_idx = int(p_str)
                    s_map = {}
                    for s_str, entry in slots.items():
                        s_idx = int(s_str)
                        if 0 <= s_idx < self.PAGE_SIZE and entry is not None:
                            s_map[s_idx] = entry
                    if s_map:
                        pages[p_idx] = s_map
                if pages:
                    tabs[mid_s] = pages
            self.tab_pages = tabs
            self._rebuild_patterns()

    def ui_data(self):
        tab = self.active_tab
        tab_counts = dict((mid, self.tab_pattern_count(mid)) for mid in self.MACHINE_TAB_IDS)
        tab_caps = dict((mid, self.tab_slots_cap(mid)) for mid in self.MACHINE_TAB_IDS)
        cur_slots = self.get_tab_page_slots(tab, self.current_page_for(tab))
        slot_outputs = {}
        for s_idx, entry in cur_slots.items():
            if isinstance(entry, dict) and entry.get("output_id"):
                slot_outputs[str(int(s_idx))] = [
                    str(entry["output_id"]),
                    int(entry.get("output_aux") or 0),
                ]
        return {
            "total_cores": self.total_cores,
            "cores_by_machine": dict(self.cores_by_machine),
            "lanes_by_machine": dict(self.lanes_by_machine),
            "total_lanes": sum(self.lanes_by_machine.values()),
            "active_tab": tab,
            "active_tab_label": self.MACHINE_TAB_LABELS.get(tab, u"压印"),
            "active_tab_cores": int(self.cores_by_machine.get(tab, 0)),
            "active_tab_lanes": int(self.lanes_by_machine.get(tab, 0)),
            "active_tab_patterns": tab_counts.get(tab, 0),
            "active_tab_slots": tab_caps.get(tab, 0),
            "current_page": self.current_page_for(tab),
            "page_count": self.tab_page_count(tab),
            "tab_pattern_counts": tab_counts,
            "tab_slot_caps": tab_caps,
            "total_patterns": len(self.patterns),
            "total_pattern_slots": sum(tab_caps.values()),
            "power_en": self.power_demand_en(),
            "bandwidth_u": self.bandwidth_u,
            "slot_outputs": slot_outputs,
        }

    def status_lines(self):
        lines = super(IndustrialMatrixMachine, self).status_lines()
        if self.formed:
            total_lanes = sum(self.lanes_by_machine.values())
            lines.append(
                u"§f加工核心: %d 颗 | 等效并发产线: %d 路 | 已存样板: %d"
                % (self.total_cores, total_lanes, len(self.patterns))
            )
        return lines


# ---------------------------------------------------------------------------
# 7. 亚空间区块锚定塔（3x3x3 / 3x5x3 / 3x7x3）
# ---------------------------------------------------------------------------

class ChunkAnchorMachine(MultiblockMachine):
    blueprint_id = "chunk_anchor"
    bandwidth_u = 4

    TIER_SPECS = {
        "ca_3": (4, 64, 30),
        "ca_5": (9, 128, 20),
        "ca_7": (16, 256, 10),
    }

    def __init__(self, core_key, blueprint, keepalive=None):
        super(ChunkAnchorMachine, self).__init__(core_key, blueprint)
        self.keepalive = keepalive
        self.chunk_quota = 4
        self.power_en = 64
        self.crystal_period_min = 30
        self.crystal_buffer = 0
        self.anchored_chunks = []  # [(dim, cx, cz)]
        self._active_area_keys = set()

    def _recompute_structure_metrics(self):
        quota, en, period = self.TIER_SPECS.get(self.variant_id, (4, 64, 30))
        self.chunk_quota = quota
        self.power_en = en
        self.crystal_period_min = period
        # 自动把自身所在区块放进锚定名单首位
        own = (self.core_key.dimension, self.core_key.x >> 4, self.core_key.z >> 4)
        if own not in self.anchored_chunks:
            self.anchored_chunks.insert(0, own)
        if len(self.anchored_chunks) > self.chunk_quota:
            self.anchored_chunks = self.anchored_chunks[:self.chunk_quota]

    def _on_unformed(self):
        self.release_all_areas()

    def _refresh_state(self):
        super(ChunkAnchorMachine, self)._refresh_state()
        if self.state == MachineState.ONLINE:
            self.sync_keepalive_areas()
        else:
            self.release_all_areas()

    def add_chunk(self, dim, cx, cz):
        target = (int(dim), int(cx), int(cz))
        if target in self.anchored_chunks:
            return True
        if len(self.anchored_chunks) >= self.chunk_quota:
            return False
        self.anchored_chunks.append(target)
        if self.state == MachineState.ONLINE:
            self.sync_keepalive_areas()
        return True

    def remove_chunk(self, dim, cx, cz):
        target = (int(dim), int(cx), int(cz))
        own = (self.core_key.dimension, self.core_key.x >> 4, self.core_key.z >> 4)
        if target == own:
            return False
        if target not in self.anchored_chunks:
            return False
        self.anchored_chunks.remove(target)
        if self.state == MachineState.ONLINE:
            self.sync_keepalive_areas()
        return True

    def feed_crystal(self, count=1):
        if count <= 0:
            return False
        self.crystal_buffer += int(count)
        return True

    def ui_data(self):
        own = [self.core_key.dimension, self.core_key.x >> 4, self.core_key.z >> 4]
        return {
            "chunk_quota": self.chunk_quota,
            "power_en": self.power_en,
            "crystal_buffer": self.crystal_buffer,
            "crystal_period_min": self.crystal_period_min,
            "own_chunk": own,
            "anchored_chunks": [list(c) for c in self.anchored_chunks],
        }

    def sync_keepalive_areas(self):
        if self.keepalive is None:
            return
        wanted = set()
        for dim, cx, cz in self.anchored_chunks[:self.chunk_quota]:
            akey = "endernet_anchor_%d_%d_%d_%d_%d_%d_%d" % (
                self.core_key.dimension, self.core_key.x, self.core_key.y, self.core_key.z,
                dim, cx, cz,
            )
            wanted.add((akey, dim, cx, cz))
        wanted_keys = set(w[0] for w in wanted)
        for old_key in list(self._active_area_keys - wanted_keys):
            self.keepalive.remove_area(old_key)
            self._active_area_keys.discard(old_key)
        for akey, dim, cx, cz in wanted:
            if akey not in self._active_area_keys:
                if self.keepalive.add_area(akey, dim, cx, cz):
                    self._active_area_keys.add(akey)

    def release_all_areas(self):
        if self.keepalive is None:
            self._active_area_keys.clear()
            return
        for akey in list(self._active_area_keys):
            self.keepalive.remove_area(akey)
        self._active_area_keys.clear()

    def power_demand_en(self):
        return self.power_en if self.formed else 0

    def save_state(self):
        return {
            "blueprint_id": self.blueprint_id,
            "crystal_buffer": self.crystal_buffer,
            "anchored_chunks": [list(c) for c in self.anchored_chunks],
        }

    def load_state(self, data):
        if not isinstance(data, dict):
            return
        self.crystal_buffer = int(data.get("crystal_buffer", 0))
        raw = data.get("anchored_chunks")
        if isinstance(raw, list):
            self.anchored_chunks = [tuple(int(v) for v in c) for c in raw if len(c) == 3]

    def status_lines(self):
        lines = super(ChunkAnchorMachine, self).status_lines()
        if self.formed:
            lines.append(
                u"§f常驻区块: %d / %d | 耗能: %d EN/t | 稳态结晶: %d"
                % (len(self.anchored_chunks), self.chunk_quota, self.power_en, self.crystal_buffer)
            )
        return lines


MACHINE_CLASSES = {
    "backbone": BackboneMatrixMachine,
    "quantum_cluster": QuantumClusterMachine,
    "nano_matrix": NanoMatrixMachine,
    "singularity": SingularityStabilizerMachine,
    "entropy_reactor": EntropyReactorMachine,
    "industrial_matrix": IndustrialMatrixMachine,
    "chunk_anchor": ChunkAnchorMachine,
}
