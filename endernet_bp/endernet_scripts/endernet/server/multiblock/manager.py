# coding=utf-8
"""多方块系统总管理器（Python 2.7 兼容）。

负责把 `AreaDetector`、7 座多方块机器实例、持久化存储、玩家右键诊断以及
EnderNet 网络/能源/算力服务桥接成统一的纯 Python 服务入口。
"""

from ...common.identity import NodeKey
from ...common.multiblocks import MULTIBLOCK_BLOCKS
from ...common.multiblock_palette import (
    AIR_BLOCK_ID,
    ALL_MONITORED_BLOCK_IDS,
    BLUEPRINTS_BY_CORE,
    CORE_BLOCK_IDS,
)
from .detector import AreaDetector, AreaStatus
from .machines import (
    BackboneMatrixMachine,
    ChunkAnchorMachine,
    EntropyReactorMachine,
    IndustrialMatrixMachine,
    MACHINE_CLASSES,
    MachineState,
    NanoMatrixMachine,
    QuantumClusterMachine,
    SingularityStabilizerMachine,
)


class MultiblockManager(object):
    """管理所有已加载的多方块核心实例、事件分发、每 tick 推进与跨子系统聚合。"""

    def __init__(self, world_reader, keepalive=None, state_store=None):
        """
        Args:
            world_reader: 需提供 `read_box(dim, min_pos, max_pos)`、
                `is_chunk_loaded(dim, cx, cz)` 与 `get_facing(dim, pos)`。
            keepalive: 可选区块常驻加载适配器（`add_area(key, dim, cx, cz)` / `remove_area(key)`）。
            state_store: 可选持久化适配器（`load(node_key) -> dict | None` / `save(node_key, dict)`）。
        """
        self.world_reader = world_reader
        self.keepalive = keepalive
        self.state_store = state_store
        self.detector = AreaDetector(world_reader, on_status_changed=self._on_area_status_changed)
        #: {NodeKey: MultiblockMachine}
        self.machines = {}
        #: 多方块结构/成型态单调修订号（核心增删或任意检测区状态改变时递增）
        self.structure_revision = 0
        #: 用于把核心与结构方块 ID 映射到中文可读名称（供诊断提示）
        self.block_labels = dict((spec.id, spec.label) for spec in MULTIBLOCK_BLOCKS)

    def register_core(self, core_key, core_block_id, facing=None):
        # type: (NodeKey, str, str) -> object
        bp = BLUEPRINTS_BY_CORE.get(core_block_id)
        if bp is None:
            return None
        if facing is None:
            facing = self.world_reader.get_facing(core_key.dimension, core_key.as_tuple()) or "south"
        machine = self.machines.get(core_key)
        if machine is None or machine.blueprint is not bp:
            cls = MACHINE_CLASSES[bp.blueprint_id]
            if bp.blueprint_id == "chunk_anchor":
                machine = cls(core_key, bp, keepalive=self.keepalive)
            else:
                machine = cls(core_key, bp)
            if self.state_store is not None:
                saved = self.state_store.load(core_key)
                if saved:
                    machine.load_state(saved)
            self.machines[core_key] = machine
        self.detector.register(core_key, bp, facing=facing)
        self.structure_revision += 1
        return machine

    def unregister_core(self, core_key, persist=True):
        machine = self.machines.pop(core_key, None)
        if machine is not None:
            if persist and self.state_store is not None:
                self.state_store.save(core_key, machine.save_state())
            if isinstance(machine, ChunkAnchorMachine):
                machine.release_all_areas()
        self.detector.unregister(core_key)
        self.structure_revision += 1
        return machine

    def machine_at(self, core_key):
        return self.machines.get(core_key)

    def owner_of_port(self, dim, pos):
        owner_key = self.detector.ports.owner_of(dim, pos)
        if owner_key is None:
            return None
        return self.machines.get(owner_key)

    # -- 世界事件入口 ----------------------------------------------------

    def on_block_placed(self, dim, pos, block_id, facing=None):
        key = NodeKey.from_tuple(dim, pos)
        if block_id in CORE_BLOCK_IDS:
            self.register_core(key, block_id, facing=facing)
        self.detector.on_block_changed(dim, pos)

    def on_block_removed(self, dim, pos, block_id):
        key = NodeKey.from_tuple(dim, pos)
        if key in self.machines:
            # 核心被拆除：先持久化再注销（绝不因拆核心丢数据，若需彻底清档由上层显式处理）
            self.unregister_core(key, persist=True)
        self.detector.on_block_changed(dim, pos)

    def on_chunk_loaded(self, dim, cx, cz, block_entities=None):
        registered = 0
        for entry in (block_entities or ()):
            bname = entry.get("blockName") if isinstance(entry, dict) else None
            if bname not in CORE_BLOCK_IDS:
                continue
            pos = entry.get("pos")
            if pos is None:
                px = entry.get("posX")
                py = entry.get("posY")
                pz = entry.get("posZ")
                if px is None or py is None or pz is None:
                    continue
                pos = (int(px), int(py), int(pz))
            else:
                pos = (int(pos[0]), int(pos[1]), int(pos[2]))
            self.register_core(NodeKey.from_tuple(dim, pos), bname)
            registered += 1
        return self.detector.on_chunk_loaded(dim, cx, cz) + registered

    def on_chunk_unloaded(self, dim, cx, cz):
        return self.detector.on_chunk_unloaded(dim, cx, cz)

    def tick(self, network_context_fn=None):
        """每游戏 tick 调用一次：合批刷新脏检测区，更新网络上下文，推进各多方块机器。"""
        scanned = self.detector.flush_dirty()
        for key, machine in list(self.machines.items()):
            if network_context_fn is not None:
                ctx = network_context_fn(key, machine)
                if len(ctx) >= 10:
                    (
                        powered, tier, connected, channels_ok, avail_u,
                        comp_id, conflict, net_runnable, net_reasons, active_port,
                    ) = ctx[:10]
                    machine.set_network_context(
                        powered, tier,
                        connected=connected,
                        channels_ok=channels_ok,
                        available_u=avail_u,
                        component_id=comp_id,
                        controller_conflict=conflict,
                        network_runnable=net_runnable,
                        network_reasons=net_reasons,
                        active_port=active_port,
                    )
                elif len(ctx) >= 7:
                    powered, tier, connected, channels_ok, avail_u, comp_id, conflict = ctx[:7]
                    machine.set_network_context(
                        powered, tier,
                        connected=connected,
                        channels_ok=channels_ok,
                        available_u=avail_u,
                        component_id=comp_id,
                        controller_conflict=conflict,
                    )
                elif len(ctx) >= 6:
                    powered, tier, connected, channels_ok, avail_u, comp_id = ctx[:6]
                    machine.set_network_context(
                        powered, tier,
                        connected=connected,
                        channels_ok=channels_ok,
                        available_u=avail_u,
                        component_id=comp_id,
                    )
                else:
                    powered, tier = ctx[0], ctx[1]
                    machine.set_network_context(powered, tier)
            machine.tick()
        return {
            "scanned": scanned,
            "total": len(self.machines),
            "formed": len(self.formed_machines()),
        }

    def vfx_snapshot(self):
        """返回所有成型奇点稳定器与纳米装配矩阵的客户端特效锚点列表（只读视图）。"""
        entries = []
        for key in sorted(self.machines.keys(), key=lambda k: k.as_key()):
            m = self.machines[key]
            if not m.formed:
                continue
            bp_id = m.blueprint.blueprint_id
            if bp_id not in ("singularity", "nano_matrix"):
                continue
            anchor = m.vfx_anchor()
            if anchor is None:
                continue
            active = m.state in (MachineState.ONLINE, MachineState.BUFFERING)
            if bp_id == "singularity":
                tier = getattr(m, "horizon_tier", 1)
                radius = 1.65 if tier >= 3 else 1.05
                strength = 1.0 if m.state == MachineState.ONLINE else (
                    0.55 if m.state == MachineState.BUFFERING else 0.18
                )
            else:
                tier = 2 if m.variant_id == "nm_5x5_hi" else 1
                radius = 1.35
                strength = 1.0 if m.state == MachineState.ONLINE else 0.0
            entries.append({
                "id": "%d:%d,%d,%d" % (key.dimension, key.x, key.y, key.z),
                "dim": int(key.dimension),
                "kind": bp_id,
                "pos": [round(anchor[0], 3), round(anchor[1], 3), round(anchor[2], 3)],
                "state": m.state,
                "active": bool(active),
                "tier": int(tier),
                "radius": round(radius, 3),
                "strength": round(strength, 3),
            })
        return entries

    def diagnostics(self):
        by_state = {}
        machines_view = {}
        for key, m in self.machines.items():
            by_state[m.state] = by_state.get(m.state, 0) + 1
            machines_view[str(key)] = {
                "blueprint_id": m.blueprint.blueprint_id,
                "formed": m.formed,
                "variant_id": m.variant_id,
                "facing": m.facing,
                "state": m.state,
            }
        return {
            "total": len(self.machines),
            "formed": len(self.formed_machines()),
            "scans_performed": self.detector.scans_performed,
            "by_state": by_state,
            "machines": machines_view,
            "quantum_memory_bytes": self.total_quantum_memory_bytes(),
            "quantum_parallel_slots": self.total_quantum_parallel_slots(),
            "reactor_supply_en": self.total_reactor_supply_en(),
            "nano_unlocked": self.has_nano_assembly_unlocked(),
            "backbone_tier": self.highest_backbone_tier(),
        }

    def flush_all_persistence(self):
        if self.state_store is None:
            return 0
        count = 0
        for key, machine in self.machines.items():
            self.state_store.save(key, machine.save_state())
            count += 1
        return count

    def stop(self):
        self.flush_all_persistence()
        for machine in self.machines.values():
            if isinstance(machine, ChunkAnchorMachine):
                machine.release_all_areas()

    # -- 内部回调 --------------------------------------------------------

    def _on_area_status_changed(self, area, _prev_status):
        self.structure_revision += 1
        machine = self.machines.get(area.core_key)
        if machine is None:
            return
        machine.on_structure_updated(area)
        if self.state_store is not None:
            self.state_store.save(area.core_key, machine.save_state())

    # -- 跨子系统汇总查询（给能源 / 算力 / 纳米装配 / 骨干查询）----------

    def formed_machines(self, cls=None):
        out = []
        for m in self.machines.values():
            if not m.formed:
                continue
            if cls is None or isinstance(m, cls):
                out.append(m)
        return out

    def total_quantum_memory_bytes(self):
        return sum(m.contributed_memory_bytes() for m in self.formed_machines(QuantumClusterMachine))

    def total_quantum_parallel_slots(self):
        return sum(m.contributed_parallel_slots() for m in self.formed_machines(QuantumClusterMachine))

    def max_plan_nodes_per_tick(self):
        rates = [m.plan_nodes_per_tick for m in self.formed_machines(QuantumClusterMachine) if m.state == MachineState.ONLINE]
        return max(rates) if rates else 1

    def has_nano_assembly_unlocked(self):
        return any(m.unlocks_nano_assembly() for m in self.formed_machines(NanoMatrixMachine))

    def total_reactor_supply_en(self):
        return sum(m.power_supply_en() for m in self.formed_machines(EntropyReactorMachine))

    def draw_reactor_energy(self, amount):
        need = int(amount)
        got = 0
        for reactor in self.formed_machines(EntropyReactorMachine):
            if need <= 0:
                break
            taken = reactor.draw_energy(need)
            got += taken
            need -= taken
        return got

    def highest_backbone_tier(self):
        for m in self.formed_machines(BackboneMatrixMachine):
            if m.is_master_controller():
                return 4
        return 0

    # -- 右键核心诊断报告 ------------------------------------------------

    def _label(self, block_id):
        if block_id == AIR_BLOCK_ID:
            return u"空气"
        return self.block_labels.get(block_id, block_id.split(":", 1)[-1])

    def inspect_core(self, core_key, core_block_id=None, facing=None):
        """玩家右键核心时立即强制复检并返回清晰中文诊断行列表。"""
        machine = self.machines.get(core_key)
        if machine is None and core_block_id in CORE_BLOCK_IDS:
            machine = self.register_core(core_key, core_block_id, facing=facing)
        if machine is None:
            return []
        area = self.detector.area_of(core_key)
        if area is not None:
            self.detector.evaluate_now(area)
        lines = list(machine.status_lines())
        if area is None:
            return lines
        if area.status == AreaStatus.PORT_CONFLICT:
            coords = ", ".join("(%d,%d,%d)" % p for p in area.port_conflicts[:4])
            lines.append(u"§c端口冲突位置: %s" % coords)
        elif not area.is_formed() and area.last_result is not None:
            res = area.last_result
            if res.lacked_blocks:
                parts = [u"%s×%d" % (self._label(k), v) for k, v in sorted(res.lacked_blocks.items())]
                lines.append(u"§e缺少必需方块: %s" % u"、".join(parts))
            if res.mismatches:
                lines.append(u"§e结构不匹配（显示前 %d 处，共 %d 处）:" % (min(3, len(res.mismatches)), len(res.mismatches)))
                for m in res.mismatches[:3]:
                    exp_names = u"/".join(self._label(b) for b in m["expected"][:2])
                    lines.append(
                        u"  §7(%d, %d, %d) 期望 §f%s§7，当前 §c%s"
                        % (m["x"], m["y"], m["z"], exp_names, self._label(m["actual"]))
                    )
        return lines
