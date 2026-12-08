# coding=utf-8
"""远程信道接入器（标准 32u / 致密 64u 终界光猫）服务端业务模块（Python 2.7 兼容）。

职责：
1. 配置卡绑定与解绑：右键将已记录 4 级主骨干网码的配置卡写入光猫（持久化到方块实体 +
   `DeviceRecord.config["modem_master_code"]`），潜行右键解除绑定；
2. 拓扑远程连边 (`links_of`)：当光猫绑定到在线 4 级主骨干且满足同维直连或跨维星穹中继塔
   信号覆盖条件时，与主骨干基带耦合端口建立对称远程连边，使远端光缆/设备子网并入主骨干网络；
3. 宏域频道池动态分配 (`sync_allocations`)：
   - 根据主骨干宏域频道池余量与调制损耗（经中继 0%、主控有加速核 5%、无加速核 12.5%）
     计算本光猫可提供的动态线路树根容量（标准上限 32u / 致密上限 64u）；
   - 将光猫线路树实际下游消费频道回写给 `BackboneMatrixMachine.allocate_remote(...)`，
     实时驱动主骨干 UI 的宏域频道池读数、远端接入列表与动态能耗；
4. 状态诊断 (`status_of` / `inspect_text`)：供空手右键提示与设备状态后处理统一读取。
"""

import math

from ...common.definitions import (
    DENSE_CHANNEL_MODEM_ID,
    REMOTE_MODEM_IDS,
    REMOTE_MODEM_MAX_U,
)
from ...common.identity import NodeKey
from ..runtime import ChangeKind

#: `DeviceRecord.config` 中的主骨干网码键
CONFIG_MODEM_CODE = "modem_master_code"


def modem_root_id(node_key):
    # type: (NodeKey) -> str
    """光猫在 `LineTree` 中的确定性线路根编号。"""
    return "modem:%d:%d,%d,%d" % (
        node_key.dimension,
        node_key.x,
        node_key.y,
        node_key.z,
    )


def _client_id(node_key):
    return "modem:%d:%d,%d,%d" % (
        node_key.dimension,
        node_key.x,
        node_key.y,
        node_key.z,
    )


def _dist_sq(pos_a, pos_b):
    dx = float(pos_a[0]) - float(pos_b[0])
    dy = float(pos_a[1]) - float(pos_b[1])
    dz = float(pos_a[2]) - float(pos_b[2])
    return dx * dx + dy * dy + dz * dz


def _affordable_u(free_pool_u, overhead, max_u):
    # type: (int, float, int) -> int
    """在剩余宏域池 `free_pool_u` 与调制损耗 `overhead` 下，光猫最多能申领的整数频道数。"""
    if free_pool_u <= 0 or max_u <= 0:
        return 0
    cap = min(int(max_u), int(math.floor(float(free_pool_u) / (1.0 + float(overhead)))))
    while cap > 0 and int(math.ceil(float(cap) * (1.0 + float(overhead)))) > free_pool_u:
        cap -= 1
    return max(0, cap)


class ModemState(object):
    """单台远程信道接入器的实时解析结论。"""

    __slots__ = (
        "node_key",
        "device_id",
        "master_code",
        "online",
        "coupler_key",
        "master_core_key",
        "via_relay",
        "max_u",
        "capacity_u",
        "used_u",
        "deducted_u",
        "loss_pct",
        "reason_code",
        "reason_detail",
    )

    def __init__(
        self,
        node_key,
        device_id,
        master_code="",
        online=False,
        coupler_key=None,
        master_core_key=None,
        via_relay=False,
        max_u=32,
        capacity_u=0,
        used_u=0,
        deducted_u=0,
        loss_pct=0.0,
        reason_code="",
        reason_detail=u"",
    ):
        self.node_key = node_key
        self.device_id = device_id
        self.master_code = master_code or ""
        self.online = bool(online)
        self.coupler_key = coupler_key
        self.master_core_key = master_core_key
        self.via_relay = bool(via_relay)
        self.max_u = int(max_u)
        self.capacity_u = int(capacity_u)
        self.used_u = int(used_u)
        self.deducted_u = int(deducted_u)
        self.loss_pct = float(loss_pct)
        self.reason_code = reason_code or ""
        self.reason_detail = reason_detail or u""


class RemoteModemService(object):
    """管理全部 `remote_channel_modem` / `dense_channel_modem` 的绑定、远程连边与频道池分配。"""

    def __init__(self, definitions, registry, topology, multiblocks, world=None, persist_world=None):
        self.definitions = definitions
        self.registry = registry
        self.topology = topology
        self.multiblocks = multiblocks
        self.world = world
        self._persist_world = persist_world
        #: {NodeKey: ModemState}
        self._states = {}
        #: {modem_key: coupler_key} 当前生效的远程连边
        self._modem_to_coupler = {}
        #: {coupler_key: set[modem_key]} 反向索引，使 links_of O(1) 对称返回
        self._coupler_to_modems = {}
        #: {modem_key: master_core_key} 记录曾在哪台主骨干上占过频道，便于离线/解绑时释放
        self._allocated_on = {}
        #: {modem_key: cap_quarters} 上一次写入拓扑的线路根容量
        self._last_root_cap_q = {}
        #: set[NodeKey] 已知已加载的光猫节点，用于 O(1) 空闲快路径
        self._modem_keys = set()
        #: 上一次同步时的 DeviceRegistry.version
        self._last_registry_version = None

    # -- 配置持久化 ----------------------------------------------------------

    def _should_persist_world(self):
        if self.world is None:
            return False
        if self._persist_world is not None:
            return bool(self._persist_world())
        return True

    def read_config(self, node_key, device_id):
        # type: (NodeKey, str) -> dict
        """供生命周期 `config_readers` 在方块加载/注册时读回方块实体中持久化的主骨干网码。"""
        if device_id not in REMOTE_MODEM_IDS:
            return {}
        if not self._should_persist_world() or not hasattr(self.world, "modem_master_code"):
            return {}
        try:
            code = self.world.modem_master_code(node_key)
        except Exception:
            return {}
        if code:
            return {CONFIG_MODEM_CODE: str(code)}
        return {}

    def bind_modem(self, node_key, master_code):
        # type: (NodeKey, str) -> tuple
        """将光猫绑定到指定 4 级主骨干网码（写入方块实体 + 注册表配置并标脏拓扑）。"""
        rec = self.registry.get(node_key)
        if rec is None or rec.device_id not in REMOTE_MODEM_IDS:
            return False, u"该方块不是远程信道接入器"
        raw = master_code if master_code is not None else ""
        if not isinstance(raw, (str, type(u""))):
            return False, u"配置卡未记录有效的 4 级主骨干网码"
        code_text = raw.strip()
        if (
            not code_text
            or len(code_text) > 64
            or not all(32 < ord(c) < 127 for c in code_text)
        ):
            return False, u"配置卡未记录有效的 4 级主骨干网码"
        code = str(code_text)
        if self._should_persist_world() and hasattr(self.world, "write_modem_master_code"):
            try:
                if not self.world.write_modem_master_code(node_key, code):
                    return False, u"写入接入器数据失败，请重试"
            except Exception:
                return False, u"写入接入器数据失败，请重试"
        self.registry.update_config(node_key, {CONFIG_MODEM_CODE: code})
        self._mark_pair_dirty(node_key)
        self.sync_allocations(force=True)
        st = self._states.get(node_key)
        max_u = REMOTE_MODEM_MAX_U.get(rec.device_id, 32)
        if st is not None and st.online:
            route = u"经中继 0% 损耗" if st.via_relay else (u"同维直连 %.1f%% 损耗" % st.loss_pct)
            return True, u"已绑定主骨干 %s（可用 %d/%du，%s）" % (code, st.capacity_u, max_u, route)
        detail = st.reason_detail if st is not None and st.reason_detail else u"等待主骨干上线"
        return True, u"已绑定主骨干 %s（上限 %du，当前：%s）" % (code, max_u, detail)

    def unbind_modem(self, node_key):
        # type: (NodeKey) -> tuple
        """解除光猫的主骨干绑定并立刻释放宏域频道池与远程连边。"""
        rec = self.registry.get(node_key)
        if rec is None or rec.device_id not in REMOTE_MODEM_IDS:
            return False, u"该方块不是远程信道接入器"
        old_code = (rec.config or {}).get(CONFIG_MODEM_CODE) or ""
        if not old_code:
            return False, u"该接入器尚未绑定主骨干"
        if self._should_persist_world() and hasattr(self.world, "write_modem_master_code"):
            try:
                self.world.write_modem_master_code(node_key, "")
            except Exception:
                pass
        self.registry.update_config(node_key, {CONFIG_MODEM_CODE: ""})
        self._release_modem(node_key)
        self._mark_pair_dirty(node_key)
        self.sync_allocations(force=True)
        return True, u"已解绑主骨干 %s" % old_code

    # -- 生命周期观察 --------------------------------------------------------

    def observe(self, change):
        nk = change.node_key
        if nk is None:
            return
        if change.kind in (ChangeKind.ADDED, ChangeKind.LOADED):
            device_id = getattr(change, "device_id", None)
            if device_id is None:
                rec = self.registry.get(nk)
                device_id = rec.device_id if rec is not None else None
            if device_id in REMOTE_MODEM_IDS:
                self._modem_keys.add(nk)
            return
        if change.kind in (ChangeKind.REMOVED, ChangeKind.UNLOADED):
            if nk in self._modem_keys or nk in self._states or nk in self._modem_to_coupler:
                self._release_modem(nk)
                self._mark_pair_dirty(nk)
                self._states.pop(nk, None)
                self._last_root_cap_q.pop(nk, None)
                self._modem_keys.discard(nk)
                coupler = self._modem_to_coupler.pop(nk, None)
                if coupler is not None:
                    bucket = self._coupler_to_modems.get(coupler)
                    if bucket is not None:
                        bucket.discard(nk)
                        if not bucket:
                            self._coupler_to_modems.pop(coupler, None)
            if nk in self._coupler_to_modems:
                attached = self._coupler_to_modems.pop(nk, set())
                for mk in attached:
                    self._modem_to_coupler.pop(mk, None)
                    self._release_modem(mk)
                    self._states.pop(mk, None)
                    self._last_root_cap_q.pop(mk, None)
                    if self.registry.get(mk) is not None:
                        self.topology.mark_dirty(mk)

    # -- 拓扑远程连边与线路根容量提供者 --------------------------------------

    def links_of(self, node_key):
        # type: (NodeKey) -> list
        """`TopologyService.add_remote_links` 回调：对称给出 `(光猫 <-> 主骨干耦合口)` 远程边。"""
        out = []
        coupler = self._modem_to_coupler.get(node_key)
        if coupler is not None:
            out.append((coupler, None))
        modems = self._coupler_to_modems.get(node_key)
        if modems:
            for mk in sorted(modems, key=lambda k: k.as_key()):
                out.append((mk, None))
        return out

    def root_capacity_quarters(self, node_key):
        # type: (NodeKey) -> int
        """供 `TopologyService` 建线路树时查询光猫当前获准的动态频道容量（四分之一 u）。"""
        st = self._states.get(node_key)
        if st is None or not st.online or st.capacity_u <= 0:
            return 0
        return int(st.capacity_u) * 4

    def status_of(self, node_key):
        # type: (NodeKey) -> object
        return self._states.get(node_key)

    def inspect_text(self, node_key):
        # type: (NodeKey) -> object
        """空手右键光猫时生成的玩家可读中文诊断提示。"""
        rec = self.registry.get(node_key)
        if rec is None or rec.device_id not in REMOTE_MODEM_IDS:
            return None
        label = u"致密远程信道接入器" if rec.device_id == DENSE_CHANNEL_MODEM_ID else u"远程信道接入器"
        st = self._states.get(node_key)
        if st is None:
            self.sync_allocations()
            st = self._states.get(node_key)
        if st is None or not st.master_code:
            return u"§e[%s] §7未绑定主骨干（用配置卡绑定主骨干网码）" % label
        if st.online:
            route = u"中继0%损耗" if st.via_relay else (u"直连%.1f%%损耗" % st.loss_pct)
            return (
                u"§a[%s] §f已连 %s | 频道 %d/%du (上限%du) | 扣池 %du (%s)"
                % (label, st.master_code, st.used_u, st.capacity_u, st.max_u, st.deducted_u, route)
            )
        return u"§c[%s] §f主骨干 %s | 离线: %s" % (label, st.master_code, st.reason_detail or u"未知原因")

    # -- 每帧同步与动态频道池核算 --------------------------------------------

    def sync_allocations(self, admission=None, force=False):
        # type: (object, bool) -> int
        """同步所有已加载光猫的主骨干连接态、动态频道池配额与对称远程连边。返回触发拓扑标脏次数。"""
        # 拓扑跨帧重建期间主骨干会短暂进入 rebuilding 过渡态；此时保持既有连边与配额不拆线，
        # 待拓扑发布稳定后再统一核对，彻底避免大型远端网 (>16 节点) 触发重建-拆线振荡死循环。
        if not force and not self.topology.is_idle():
            return 0

        reg_ver = getattr(self.registry, "version", None)
        if reg_ver is not None:
            if reg_ver != self._last_registry_version:
                modems = []
                modem_keys = set()
                for rec in self.registry.all_records():
                    if rec.device_id in REMOTE_MODEM_IDS and rec.loaded:
                        modems.append(rec)
                        modem_keys.add(rec.node_key)
                self._modem_keys = modem_keys
                self._last_registry_version = reg_ver
            else:
                if (
                    not self._modem_keys
                    and not self._states
                    and not self._modem_to_coupler
                    and not self._coupler_to_modems
                ):
                    return 0
                modems = []
                for mk in list(self._modem_keys):
                    rec = self.registry.get(mk)
                    if rec is not None and rec.device_id in REMOTE_MODEM_IDS and rec.loaded:
                        modems.append(rec)
            if (
                not modems
                and not self._states
                and not self._modem_to_coupler
                and not self._coupler_to_modems
            ):
                return 0
        else:
            modems = []
            for rec in self.registry.all_records():
                if rec.device_id in REMOTE_MODEM_IDS and rec.loaded:
                    modems.append(rec)

        from ..multiblock.machines import BackboneMatrixMachine, MachineState

        # 1. 索引所有在线的 4 级主骨干与已配对在线星穹中继塔
        masters_by_code = {}
        relays_by_master = {}
        if self.multiblocks is not None:
            for ck, m in self.multiblocks.machines.items():
                if not isinstance(m, BackboneMatrixMachine) or not m.formed:
                    continue
                if m.is_master_controller():
                    masters_by_code[m.network_code] = m
                elif m.mode == "relay" and m.state == MachineState.ONLINE and m.paired_master_code:
                    relays_by_master.setdefault(m.paired_master_code, []).append(m)

        # 2. 按坐标确定性排序（防抢池顺序抖动）
        modems.sort(key=lambda r: r.node_key.as_key())
        active_keys = set(r.node_key for r in modems)

        dirty_count = 0
        # 清理已拆除/卸载光猫的残留占用与连边
        for old_mk in list(self._states.keys()):
            if old_mk not in active_keys:
                self._release_modem(old_mk)
                self._mark_pair_dirty(old_mk)
                self._states.pop(old_mk, None)
                self._last_root_cap_q.pop(old_mk, None)
                dirty_count += 1

        new_states = {}
        new_m2c = {}
        new_c2m = {}

        for rec in modems:
            mk = rec.node_key
            max_u = REMOTE_MODEM_MAX_U.get(rec.device_id, 32)
            code = str((rec.config or {}).get(CONFIG_MODEM_CODE) or "")
            if not code:
                self._release_modem(mk)
                new_states[mk] = ModemState(
                    mk, rec.device_id, "", False, max_u=max_u,
                    reason_code="unbound",
                    reason_detail=u"未绑定主骨干（请用配置卡绑定）",
                )
                continue

            master = masters_by_code.get(code)
            if master is None:
                self._release_modem(mk)
                new_states[mk] = ModemState(
                    mk, rec.device_id, code, False, max_u=max_u,
                    reason_code="master_missing",
                    reason_detail=u"找不到主骨干 %s" % code,
                )
                continue

            if master.state != MachineState.ONLINE:
                self._release_modem(mk)
                new_states[mk] = ModemState(
                    mk, rec.device_id, code, False, max_u=max_u,
                    master_core_key=master.core_key,
                    reason_code="master_offline",
                    reason_detail=u"主骨干 %s 当前离线" % code,
                )
                continue

            coupler_key = getattr(master, "active_network_port", None)
            if coupler_key is None or self.registry.get(coupler_key) is None:
                # 回退找任一已注册耦合端口
                for px, py, pz in sorted(master.functional_poses.get("endernet:baseband_coupling_port", ())):
                    cand = NodeKey(master.core_key.dimension, px, py, pz)
                    if self.registry.get(cand) is not None:
                        coupler_key = cand
                        break
            if coupler_key is None:
                self._release_modem(mk)
                new_states[mk] = ModemState(
                    mk, rec.device_id, code, False, max_u=max_u,
                    master_core_key=master.core_key,
                    reason_code="master_no_coupler",
                    reason_detail=u"主骨干 %s 缺少基带耦合口" % code,
                )
                continue

            # 判断同维直连 / 经中继覆盖 / 跨维缺中继
            mpos = mk.as_tuple()
            same_dim = (int(mk.dimension) == int(master.core_key.dimension))
            via_relay = False
            nearest_relay_gap = None
            for relay in relays_by_master.get(code, ()):
                if int(relay.core_key.dimension) != int(mk.dimension):
                    continue
                rr = relay.signal_range()
                if rr <= 0:
                    continue
                d2 = _dist_sq(mpos, relay.core_key.as_tuple())
                if d2 <= float(rr * rr):
                    via_relay = True
                    break
                dist = math.sqrt(d2)
                if nearest_relay_gap is None or dist < nearest_relay_gap[0]:
                    nearest_relay_gap = (dist, rr)

            if not same_dim and not via_relay:
                self._release_modem(mk)
                if nearest_relay_gap is not None:
                    detail = u"跨维超出星穹中继塔信号范围（最近 %.0f/%d 格）" % nearest_relay_gap
                else:
                    detail = u"跨维需在当前维度部署已配对在线中继塔"
                new_states[mk] = ModemState(
                    mk, rec.device_id, code, False, max_u=max_u,
                    master_core_key=master.core_key,
                    reason_code="cross_dim_no_relay",
                    reason_detail=detail,
                )
                continue

            # 计算宏域频道池可用额度（扣除除本光猫外其他远端已占额度）
            cid = _client_id(mk)
            prev_master_ck = self._allocated_on.get(mk)
            if prev_master_ck is not None and prev_master_ck != master.core_key:
                self._release_modem(mk)

            other_used = 0
            for other_cid, (_d, du, vr) in master.remote_allocations.items():
                if other_cid == cid:
                    continue
                ov_other = master.modulation_overhead(via_relay=vr)
                other_used += int(math.ceil(float(du) * (1.0 + ov_other)))
            free_pool = max(0, int(master.pool_capacity_u) - other_used)
            overhead = master.modulation_overhead(via_relay=via_relay)
            cap_u = _affordable_u(free_pool, overhead, max_u)
            loss_pct = int(round(overhead * 1000)) / 10.0

            if cap_u <= 0:
                master.release_remote(cid)
                self._allocated_on.pop(mk, None)
                new_states[mk] = ModemState(
                    mk, rec.device_id, code, False, max_u=max_u,
                    master_core_key=master.core_key,
                    via_relay=via_relay,
                    loss_pct=loss_pct,
                    reason_code="pool_exhausted",
                    reason_detail=u"主骨干 %s 宏域频道池不足（池容量 %du，剩余 %du）" % (
                        code, int(master.pool_capacity_u), free_pool
                    ),
                )
                continue

            # 读取本光猫线路树当前的实际下游占用频道数，动态扣减宏域频道池
            used_q = 0
            if admission is not None and hasattr(admission, "root_used_quarters"):
                used_q = int(admission.root_used_quarters(modem_root_id(mk)) or 0)
            used_u = min(cap_u, int(math.ceil(used_q / 4.0))) if used_q > 0 else 0
            ok, deducted, _reason = master.allocate_remote(
                cid, mk.dimension, used_u, via_relay=via_relay
            )
            if not ok:
                # 极端并发兜底：按剩余池压回
                used_u = 0
                ok, deducted, _reason = master.allocate_remote(
                    cid, mk.dimension, 0, via_relay=via_relay
                )
            self._allocated_on[mk] = master.core_key

            new_states[mk] = ModemState(
                mk, rec.device_id, code, True,
                coupler_key=coupler_key,
                master_core_key=master.core_key,
                via_relay=via_relay,
                max_u=max_u,
                capacity_u=cap_u,
                used_u=used_u,
                deducted_u=deducted,
                loss_pct=loss_pct,
            )
            new_m2c[mk] = coupler_key
            new_c2m.setdefault(coupler_key, set()).add(mk)

        # 3. 仅当远程连边或光猫根容量真实发生变化时才标脏拓扑（零稳态开销！）
        changed_nodes = set()
        for mk in set(self._modem_to_coupler.keys()) | set(new_m2c.keys()):
            old_c = self._modem_to_coupler.get(mk)
            new_c = new_m2c.get(mk)
            if old_c != new_c:
                changed_nodes.add(mk)
                if old_c is not None:
                    changed_nodes.add(old_c)
                if new_c is not None:
                    changed_nodes.add(new_c)
        for mk, st in new_states.items():
            cap_q = int(st.capacity_u) * 4 if st.online else 0
            if self._last_root_cap_q.get(mk) != cap_q:
                self._last_root_cap_q[mk] = cap_q
                changed_nodes.add(mk)

        self._states = new_states
        self._modem_to_coupler = new_m2c
        self._coupler_to_modems = new_c2m

        for nk in sorted(changed_nodes, key=lambda k: k.as_key()):
            if self.registry.get(nk) is not None:
                self.topology.mark_dirty(nk)
                dirty_count += 1
        return dirty_count

    def _release_modem(self, node_key):
        old_master_ck = self._allocated_on.pop(node_key, None)
        if old_master_ck is not None and self.multiblocks is not None:
            m = self.multiblocks.machine_at(old_master_ck)
            if m is not None and hasattr(m, "release_remote"):
                m.release_remote(_client_id(node_key))

    def _mark_pair_dirty(self, node_key):
        old_c = self._modem_to_coupler.get(node_key)
        if self.registry.get(node_key) is not None:
            self.topology.mark_dirty(node_key)
        if old_c is not None and self.registry.get(old_c) is not None:
            self.topology.mark_dirty(old_c)
