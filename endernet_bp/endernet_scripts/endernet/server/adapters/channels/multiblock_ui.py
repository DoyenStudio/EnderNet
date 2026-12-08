# coding=utf-8
"""T4 多方块 GUI 服务端交互服务与通道桥接（Python 2.7 兼容）。

职责：
1. 维护正在打开多方块界面的玩家观察表（`watchers`），定时增量推送最新快照；
2. 处理全部真实背包物品交互（纳米装配矩阵存取样板、奇点稳定器投料、熵能反应堆加燃料、
   亚空间区块锚定塔补结晶与切换常加载区块），所有扣物/发物一律由服务端裁决并立即落盘。
"""

import copy

from ....common.channels.multiblock_ui import (
    MULTIBLOCK_CONTAINER_CORE_SCREENS,
    MULTIBLOCK_PORT_UI_SCREENS,
    MULTIBLOCK_UI_SCREENS,
    build_event_classes,
    core_pos_list,
)
from ....common.identity import NodeKey
from ....common.resources import is_empty_item, normalize_engine_item, unbox_engine_value
from ....common.resources.item_codec import with_engine_empty_values
from ...crafting import patterns as pattern_codec
from ...multiblock.machines import (
    ChunkAnchorMachine,
    IndustrialMatrixMachine,
    NanoMatrixMachine,
)
from ..engine_text import engine_item_data, engine_text
from ..multiblock import (
    hydrate_industrial_matrix_container,
    hydrate_nano_matrix_container,
    switch_industrial_matrix_page,
    switch_industrial_matrix_tab,
    switch_nano_matrix_page,
    sync_industrial_matrix_container,
    sync_nano_matrix_container,
)

_EVENT_CLASSES = {}
#: 推送刷新间隔（逻辑帧）
PUSH_EVERY_TICKS = 10


def shared_event_classes(events):
    if events not in _EVENT_CLASSES:
        _EVENT_CLASSES[events] = build_event_classes(events)
    return _EVENT_CLASSES[events]


class EnginePlayerInventoryOps(object):
    """服务端真实玩家背包读写适配器（离线测试可替换为假背包）。"""

    def read_slot(self, player_id, engine_slot):
        from mod.server.extraServerApi import GetEngineCompFactory

        comp = GetEngineCompFactory().CreateItem(engine_text(player_id))
        raw = comp.GetPlayerItem(0, int(engine_slot), True)
        data = normalize_engine_item(raw)
        return None if is_empty_item(data) else data

    def all_slots(self, player_id):
        from mod.server.extraServerApi import GetEngineCompFactory

        comp = GetEngineCompFactory().CreateItem(engine_text(player_id))
        raw_list = comp.GetPlayerAllItems(0, True) or []
        out = {}
        for idx, raw in enumerate(raw_list):
            data = normalize_engine_item(raw)
            if not is_empty_item(data) and int(data.get("count", 0)) > 0:
                out[idx] = data
        return out

    def consume_slot(self, player_id, engine_slot, count):
        from mod.server.extraServerApi import GetEngineCompFactory

        cur = self.read_slot(player_id, engine_slot)
        if cur is None:
            return 0, None
        have = int(cur.get("count", 0))
        take = min(have, int(count))
        if take <= 0:
            return 0, None
        comp = GetEngineCompFactory().CreateItem(engine_text(player_id))
        if not comp.SetInvItemNum(int(engine_slot), have - take):
            return 0, None
        return take, cur

    def give_item_dict(self, player_id, item_dict):
        from mod.server.extraServerApi import GetEngineCompFactory, GetLevelId

        comp = GetEngineCompFactory().CreateItem(GetLevelId())
        payload = engine_item_data(with_engine_empty_values(copy.deepcopy(item_dict)))
        return bool(comp.SpawnItemToPlayerInv(payload, engine_text(player_id)))

    def player_chunk(self, player_id):
        from mod.server.extraServerApi import GetEngineCompFactory

        cf = GetEngineCompFactory()
        pid = engine_text(player_id)
        dim = int(cf.CreateDimension(pid).GetEntityDimensionId())
        pos = cf.CreatePos(pid).GetPos() or (0, 64, 0)
        return dim, int(pos[0]) >> 4, int(pos[2]) >> 4


def _decode_pattern_entry(item_dict):
    """把玩家背包里的已编码样板物品解码成 NanoMatrixMachine 持久化条目；无效返回 `(None, reason)`。"""
    name = str(item_dict.get("newItemName") or "")
    if name not in ("endernet:encoded_template", "endernet:crafting_template"):
        return None, u"该物品不是已编码样板（请先在样板终端完成编码）"
    try:
        decoded = pattern_codec.read_pattern(unbox_engine_value(item_dict.get("userData")))
    except pattern_codec.PatternValidationError as exc:
        return None, u"样板解码失败: %s" % getattr(exc, "detail", str(exc))
    except Exception:
        return None, u"样板数据格式无效"
    outputs = decoded.definition.outputs
    if not outputs:
        return None, u"样板缺少有效产物"
    primary = outputs[0]
    stored_item = copy.deepcopy(item_dict)
    stored_item["count"] = 1
    out_short = str(primary.key.name).split(":", 1)[-1]
    return {
        "item": stored_item,
        "output_id": str(primary.key.name),
        "output_aux": int(primary.key.aux or 0),
        "output_count": int(primary.count),
        "summary": u"%s ×%d" % (out_short, int(primary.count)),
        "digest": decoded.digest(),
    }, ""


def _to_unicode(value):
    if value is None:
        return u""
    if isinstance(value, type(u"")):
        return value
    try:
        return str(value).decode("utf-8")
    except Exception:
        return u""


def _network_energy_snapshot(machine, server):
    """读取多方块所属可运行网络分量的真实 EnergyService 供需与储能；不可用返回 None。"""
    if server is None or not machine.formed or not machine.network_connected or not machine.network_runnable:
        return None
    comp_id = getattr(machine, "connected_component_id", None)
    if not comp_id:
        return None
    runtimes = getattr(server, "runtimes", None)
    runtime = runtimes.runtime(comp_id) if runtimes is not None else None
    if runtime is None:
        return None
    from ...network import EnergyService, ServiceId

    energy_service = runtime.services.get(ServiceId.ENERGY)
    if not isinstance(energy_service, EnergyService):
        return None
    totals = energy_service.totals()
    stored = None
    energy_inputs = getattr(server, "energy_inputs", None)
    energy_nodes = getattr(server, "_energy_nodes", ())
    if energy_inputs is not None:
        stored = energy_inputs.stored_en([k for k in energy_nodes if runtime.contains_node(k)])
    reactor_stored_fn = getattr(server, "_reactor_stored_en", None)
    if callable(reactor_stored_fn):
        r_stored = int(reactor_stored_fn(comp_id) or 0)
        if r_stored > 0:
            stored = (stored or 0) + r_stored
    return {
        "demand": int(totals.get("demand_total", 0) or 0),
        "supplied": int(totals.get("supply_total", 0) or 0),
        "stored": stored,
        "ok": energy_service._ok,
    }


def _build_device_status_payload(machine, server=None):
    """构造与 `DeviceStatusModel` 兼容的标准化网络/主控/能源诊断载荷，复用原生状态栏与详情弹窗。

    核心不变量：
    - 未成型、未接入网络、控制器冲突或网络不可用（缺基带/基带违规/未加载成员）时，
      `power_ok` / `master_ok` / `bandwidth_ok` 一律不得伪报为 True，`energy_info` 为 None（显示「未入网」）；
    - 已接入可运行网络时，能源条与能源状态优先取所属网络 `EnergyService` 的真实供需与储能。
    """
    from ....common.protocol import Reason, reason_code
    from ...multiblock.machines import (
        BackboneMatrixMachine,
        EntropyReactorMachine,
        MachineState,
        SingularityStabilizerMachine,
    )

    online = machine.state == MachineState.ONLINE
    reasons = []
    is_master_bb = isinstance(machine, BackboneMatrixMachine) and machine.mode == "master"

    # 1. 未成型 / 跨区块未加载 / 端口冲突
    if not machine.formed:
        if machine.state == MachineState.PORT_CONFLICT:
            detail = u"端口冲突（与其他多方块共用端口）"
        elif machine.state == MachineState.PAUSED_UNLOADED:
            detail = u"跨区块未加载（已安全冻结）"
        else:
            detail = u"多方块结构未成型"
        reasons.append({"code": Reason.NO_CONTROLLER, "detail": detail})
        reasons.append({"code": Reason.NO_BANDWIDTH_PATH, "detail": u"未接入终界网络"})
        reasons.append({"code": Reason.ENERGY_UNCONFIGURED, "detail": u"多方块未成型"})
        return {
            "online": False,
            "state_text": u"离线",
            "master_ok": False,
            "bandwidth_ok": False,
            "power_ok": False,
            "reasons": reasons,
        }, None

    # 2. 控制器冲突
    if machine.controller_conflict or machine.state == MachineState.OFFLINE_CONTROLLER_CONFLICT:
        reasons.append({"code": Reason.CONTROLLER_CONFLICT, "detail": u"同一网络存在多台主控制器"})
        reasons.append({"code": Reason.NO_BANDWIDTH_PATH, "detail": u"网络不可用（控制器冲突）"})
        reasons.append({"code": Reason.ENERGY_UNCONFIGURED, "detail": u"网络不可用"})
        return {
            "online": False,
            "state_text": u"离线",
            "master_ok": False,
            "bandwidth_ok": False,
            "power_ok": False,
            "reasons": reasons,
        }, None

    # 3. 未接入网络（包括未连光缆的多方块与未紧贴基带的主骨干）
    if not machine.network_connected or machine.state == MachineState.OFFLINE_NO_NETWORK:
        net_detail = (
            u"未紧贴网络基带（请将基带耦合端口紧贴网络基带）"
            if is_master_bb
            else u"未接入终界网络（请用光缆连接多方块网络端口）"
        )
        reasons.append({"code": Reason.NO_BANDWIDTH_PATH, "detail": net_detail})
        reasons.append({"code": Reason.ENERGY_UNCONFIGURED, "detail": u"未接入网络"})
        return {
            "online": False,
            "state_text": u"离线",
            "master_ok": False,
            "bandwidth_ok": False,
            "power_ok": False,
            "reasons": reasons,
        }, None

    # 4. 所在分量不可运行（无主控 / 缺基带 / 基带违规 / 主控未贴基带 / 有未加载成员 / 重建中）
    if not machine.network_runnable or machine.state == MachineState.OFFLINE_NETWORK_INVALID:
        net_reasons = getattr(machine, "network_reasons", ()) or ()
        if net_reasons:
            for r in net_reasons:
                code = reason_code(r) or Reason.NO_BANDWIDTH_PATH
                detail = _to_unicode(r.get("detail") if isinstance(r, dict) else getattr(r, "detail", ""))
                if code == Reason.NO_CONTROLLER and not detail:
                    detail = u"缺少控制器（需要 %d 级及以上主控制器）" % machine.blueprint.min_controller_tier
                if detail:
                    reasons.append({"code": code, "detail": detail})
        if not reasons:
            if machine.state == MachineState.OFFLINE_NO_CONTROLLER:
                reasons.append({
                    "code": Reason.NO_CONTROLLER,
                    "detail": u"缺少控制器（需要 %d 级及以上主控制器）" % machine.blueprint.min_controller_tier,
                })
            else:
                reasons.append({"code": Reason.NO_BANDWIDTH_PATH, "detail": u"网络未就绪（基带或拓扑异常）"})
        reasons.append({"code": Reason.ENERGY_UNCONFIGURED, "detail": u"网络不可用"})
        return {
            "online": False,
            "state_text": u"离线",
            "master_ok": False,
            "bandwidth_ok": False,
            "power_ok": False,
            "reasons": reasons,
        }, None

    # 5. 已接入可运行网络分量：按真实主控等级、带宽准入与 EnergyService 汇总结论
    net_energy = _network_energy_snapshot(machine, server)
    own = int(machine.power_demand_en() or 0)

    if isinstance(machine, EntropyReactorMachine):
        if net_energy is not None:
            demand = net_energy["demand"]
            supplied = net_energy["supplied"]
            stored = net_energy["stored"]
            if stored is None and machine.energy_stored > 0:
                stored = int(machine.energy_stored)
            if net_energy["ok"] is True:
                pwr_ok = True
            elif net_energy["ok"] is False:
                pwr_ok = False
            else:
                pwr_ok = bool(
                    machine.current_rate > 0
                    or machine.energy_stored > 0
                    or (supplied > 0 and supplied >= demand)
                )
        else:
            demand = 0
            supplied = int(machine.current_rate or 0)
            stored = int(machine.energy_stored or 0)
            pwr_ok = bool(
                machine.current_rate > 0
                or machine.energy_stored > 0
                or machine.network_powered
            )
        energy_info = {
            "power_ok": pwr_ok,
            "demand": demand,
            "supplied": supplied,
            "own": 0,
            "stored": stored,
            "capacity": int(machine.energy_capacity or 0),
        }
        if not pwr_ok:
            reasons.append({"code": Reason.BROWNOUT, "detail": u"反应堆未供能（请补充燃料）"})
    else:
        pwr_ok = bool(machine.network_powered)
        if net_energy is not None:
            demand = max(own, net_energy["demand"]) if own > 0 else net_energy["demand"]
            supplied = net_energy["supplied"]
            stored = net_energy["stored"]
        else:
            demand = own
            supplied = own if pwr_ok else 0
            stored = None
        energy_info = {
            "power_ok": pwr_ok,
            "demand": demand,
            "supplied": supplied,
            "own": own,
            "stored": stored,
        }

    if machine.state == MachineState.OFFLINE_NO_CONTROLLER:
        reasons.append({
            "code": Reason.NO_CONTROLLER,
            "detail": u"需要 %d 级及以上主控制器" % machine.blueprint.min_controller_tier,
        })
    elif machine.state == MachineState.OFFLINE_NO_CHANNELS:
        reasons.append({
            "code": Reason.BANDWIDTH_DENIED,
            "detail": u"网络频道不足（需 %du，当前可用 %du）" % (machine.bandwidth_u, machine.available_channels_u),
        })
    elif machine.state == MachineState.OFFLINE_NO_POWER:
        reasons.append({
            "code": Reason.BROWNOUT,
            "detail": u"网络供能不足（需 %d EN/t）" % own,
        })
    elif machine.state == MachineState.BUFFERING:
        missing = machine.missing_maintenance_details() if isinstance(machine, SingularityStabilizerMachine) else []
        if not machine.network_powered:
            reasons.append({"code": Reason.BROWNOUT, "detail": u"网络供能不足（需 %d EN/t）" % own})
        extra_msg = u"、".join(missing) if missing else u"维护不足"
        reasons.append({
            "code": Reason.NO_BANDWIDTH_PATH,
            "detail": u"%s，应急缓冲中（%ds）" % (extra_msg, getattr(machine, "alert_ticks_left", 0) // 20),
        })
    elif machine.state == MachineState.STASIS_READONLY:
        missing = machine.missing_maintenance_details() if isinstance(machine, SingularityStabilizerMachine) else []
        if not machine.network_powered:
            energy_info["power_ok"] = False
            reasons.append({"code": Reason.BROWNOUT, "detail": u"网络供能不足（需 %d EN/t）" % own})
        extra_msg = u"、".join(missing) if missing else u"请补充质量与稳态结晶"
        reasons.append({
            "code": Reason.NO_BANDWIDTH_PATH,
            "detail": u"奇点静滞只读（%s，仓库仍可取出）" % extra_msg,
        })

    if not isinstance(machine, EntropyReactorMachine):
        if machine.state not in (MachineState.OFFLINE_NO_POWER, MachineState.BUFFERING, MachineState.STASIS_READONLY):
            if not energy_info["power_ok"]:
                reasons.append({
                    "code": Reason.BROWNOUT,
                    "detail": u"网络供能不足（需 %d EN/t）" % own,
                })
        if machine.state == MachineState.OFFLINE_NO_CONTROLLER and machine.bandwidth_u > 0 and not machine.channels_ok:
            reasons.append({
                "code": Reason.BANDWIDTH_DENIED,
                "detail": u"网络频道不足（需 %du，当前可用 %du）" % (machine.bandwidth_u, machine.available_channels_u),
            })

    return {
        "online": online,
        "state_text": u"在线" if online else u"离线",
        "master_ok": bool(machine.controller_tier_ok and not machine.controller_conflict),
        "bandwidth_ok": bool(machine.network_connected and machine.channels_ok),
        "power_ok": bool(energy_info["power_ok"]),
        "reasons": reasons,
    }, energy_info


def build_multiblock_snapshot(machine, notice="", server=None):
    bp = machine.blueprint
    dev_status, energy_info = _build_device_status_payload(machine, server=server)
    container_screen = MULTIBLOCK_CONTAINER_CORE_SCREENS.get(getattr(bp, "core_id", ""), "")
    return {
        "core_pos": core_pos_list(machine.core_key),
        "blueprint_id": bp.blueprint_id,
        "container_screen": container_screen,
        "title": bp.label,
        "formed": bool(machine.formed),
        "variant_id": machine.variant_id or "",
        "state": machine.state,
        "state_label": machine._state_label(),
        "device_status": dev_status,
        "energy": energy_info,
        "status_lines": list(machine.status_lines()),
        "data": machine.ui_data() if hasattr(machine, "ui_data") else {},
        "notice": notice or "",
    }


def build_port_snapshot(port_key, screen_key, machine, server=None, unbound_reason=None):
    """生成多方块原生 9 格容器端口的设备状态快照（复用原生 device_stat_bar 与弹窗）。"""
    from ....common.protocol import Reason

    if machine is not None and machine.formed:
        dev_status, energy_info = _build_device_status_payload(machine, server=server)
    else:
        reason_text = _to_unicode(unbound_reason) or u"未归属已成型的多方块结构"
        dev_status = {
            "online": False,
            "state_text": u"离线",
            "master_ok": False,
            "bandwidth_ok": False,
            "power_ok": False,
            "reasons": [
                {"code": Reason.NO_CONTROLLER, "detail": reason_text},
                {"code": Reason.NO_BANDWIDTH_PATH, "detail": u"未接入终界网络"},
                {"code": Reason.ENERGY_UNCONFIGURED, "detail": u"未接入网络"},
            ],
        }
        energy_info = None
    return {
        "core_pos": core_pos_list(port_key),
        "port_screen": str(screen_key),
        "device_status": dev_status,
        "energy": energy_info,
    }


class MultiblockUiService(object):
    """服务端多方块 GUI 动作调度与实时快照推送服务（可完全离线单测）。"""

    def __init__(self, server, inv_ops=None, publish=None, push_ui=None, slot_factory=None,
                 reach=None, player_dim=None, player_pos=None, clock=None):
        self.server = server
        self.inv = inv_ops if inv_ops is not None else EnginePlayerInventoryOps()
        self.publish = publish
        self.push_ui = push_ui
        self.slot_factory = slot_factory
        self.reach = reach
        self.player_dim = player_dim
        self.player_pos = player_pos
        self._clock = clock
        #: {player_id: NodeKey}
        self.watchers = {}
        #: {player_id: (NodeKey, screen_key)}
        self.port_watchers = {}
        self._last_sent = {}
        self._last_port_sent = {}
        self._last_action_at = {}
        self._tick_counter = 0

    def on_player_leave(self, player_id):
        """玩家离线时清理多方块观察者与限流状态，防止泄漏。"""
        if not player_id:
            return
        self.watchers.pop(player_id, None)
        self.port_watchers.pop(player_id, None)
        self._last_sent.pop(player_id, None)
        self._last_port_sent.pop(player_id, None)
        self._last_action_at.pop(player_id, None)

    def _near(self, player_id, key):
        if self.reach is None:
            return True
        try:
            dim_fn = self.player_dim
            pos_fn = self.player_pos
            if dim_fn is None or pos_fn is None:
                from ..events import engine_player_dimension
                from ..messages import engine_player_position
                dim_fn = dim_fn or engine_player_dimension
                pos_fn = pos_fn or engine_player_position
            if int(dim_fn(player_id)) != int(key.dimension):
                return False
            pos = pos_fn(player_id)
            if pos is None:
                return False
            center = (key.x + 0.5, key.y + 0.5, key.z + 0.5)
            return bool(self.reach(center, pos))
        except Exception:
            return False

    def _other_watchers(self, player_id, core_key):
        others = []
        for pid, watched in list(self.watchers.items()):
            if pid == player_id or watched != core_key:
                continue
            if not self._near(pid, core_key):
                self.watchers.pop(pid, None)
                self._last_sent.pop(pid, None)
                continue
            others.append(pid)
        return others

    def _allow_action(self, player_id, min_interval=0.05):
        if self._clock is None:
            return True
        now = float(self._clock())
        prev = self._last_action_at.get(player_id)
        if prev is not None and (now - prev) < min_interval:
            return False
        self._last_action_at[player_id] = now
        return True

    def open_container_core_for_player(self, player_id, core_key, block_name):
        """成型后的原生容器型多方块核心被右键时：由引擎打开容器屏，此处挂接状态与分页同步。"""
        machine = self.server.multiblocks.machine_at(core_key)
        if machine is None or not machine.formed:
            return False
        if block_name not in MULTIBLOCK_CONTAINER_CORE_SCREENS:
            return False
        if isinstance(machine, NanoMatrixMachine):
            hydrate_nano_matrix_container(machine, slot_factory=self.slot_factory)
            if sync_nano_matrix_container(machine, slot_factory=self.slot_factory):
                self._persist(machine)
                if hasattr(self.server, "_sync_multiblock_bridges"):
                    self.server._sync_multiblock_bridges()
        elif isinstance(machine, IndustrialMatrixMachine):
            hydrate_industrial_matrix_container(machine, slot_factory=self.slot_factory)
            if sync_industrial_matrix_container(machine, slot_factory=self.slot_factory):
                self._persist(machine)
                if hasattr(self.server, "_sync_multiblock_bridges"):
                    self.server._sync_multiblock_bridges()
        self.watchers[player_id] = core_key
        self._send_snapshot(player_id, machine, notice="", force=True)
        return True

    def on_container_changed(self, node_key):
        """原生容器核心内容变动时立即同步样板库与状态快照。"""
        machine = self.server.multiblocks.machine_at(node_key)
        if machine is None or not machine.formed:
            return False
        changed = False
        if isinstance(machine, NanoMatrixMachine):
            changed = sync_nano_matrix_container(machine, slot_factory=self.slot_factory)
            if changed:
                self._persist(machine)
                if hasattr(self.server, "_sync_multiblock_bridges"):
                    self.server._sync_multiblock_bridges()
        elif isinstance(machine, IndustrialMatrixMachine):
            changed = sync_industrial_matrix_container(machine, slot_factory=self.slot_factory)
            if changed:
                self._persist(machine)
                if hasattr(self.server, "_sync_multiblock_bridges"):
                    self.server._sync_multiblock_bridges()
        for pid, watched in list(self.watchers.items()):
            if watched == node_key:
                self._send_snapshot(pid, machine, notice="", force=True)
        return changed

    def _owner_machine(self, port_key):
        coord = port_key.as_tuple()
        dim = port_key.dimension
        # 优先使用 PortBindingRegistry 的 O(1) 唯一权威归属表
        owner = self.server.multiblocks.owner_of_port(dim, coord)
        if owner is not None and owner.formed:
            return owner
        for machine in self.server.multiblocks.formed_machines():
            if machine.core_key.dimension != dim:
                continue
            for poses in getattr(machine, "functional_poses", {}).values():
                if coord in poses:
                    return machine
        return None

    def _port_unbound_reason(self, port_key):
        from ...multiblock.detector import AreaStatus

        coord = port_key.as_tuple()
        dim = port_key.dimension
        for area in self.server.multiblocks.detector.all_areas():
            if area.dim != dim or not area.contains(coord[0], coord[1], coord[2]):
                continue
            if area.status == AreaStatus.PORT_CONFLICT:
                return u"端口冲突（与其他多方块共用端口）"
            if area.status == AreaStatus.PAUSED_UNLOADED:
                return u"多方块跨区块未加载（已安全冻结）"
            if area.status == AreaStatus.UNFORMED:
                return u"所属多方块结构未成型"
        return u"未归属已成型的多方块结构"

    def open_port_for_player(self, player_id, port_key, block_name):
        screen = MULTIBLOCK_PORT_UI_SCREENS.get(block_name)
        if not player_id or not screen:
            return False
        # 若刚完成搭建同一帧内立即右键端口，先刷新脏区确保归属状态最新
        self.server.multiblocks.detector.flush_dirty()
        self.port_watchers[player_id] = (port_key, screen)
        self._send_port_snapshot(player_id, port_key, screen, force=True)
        return True

    def _send_port_snapshot(self, player_id, port_key, screen_key, force=False):
        if self.publish is None:
            return
        machine = self._owner_machine(port_key)
        unbound_reason = None if machine is not None else self._port_unbound_reason(port_key)
        snap = build_port_snapshot(
            port_key, screen_key, machine,
            server=self.server,
            unbound_reason=unbound_reason,
        )
        if not force and self._last_port_sent.get(player_id) == snap:
            return
        self._last_port_sent[player_id] = snap
        self.publish(player_id, snap)

    def open_for_player(self, player_id, core_key):
        machine = self.server.multiblocks.machine_at(core_key)
        if machine is None or not machine.formed:
            return False
        bp_id = machine.blueprint.blueprint_id
        screen = MULTIBLOCK_UI_SCREENS.get(bp_id)
        if not screen:
            return False
        self.watchers[player_id] = core_key
        params = {
            "core_pos": core_pos_list(core_key),
            "blueprint_id": bp_id,
        }
        if self.push_ui is not None:
            self.push_ui(player_id, screen, params)
        else:
            from .....tooldelta.events.server.ui import PushUIRequest

            PushUIRequest(ui_key=screen, params=params).send(player_id)
        self._send_snapshot(player_id, machine, notice="", force=True)
        return True

    def tick(self):
        if not self.watchers and not self.port_watchers:
            return
        self._tick_counter += 1
        if self._tick_counter % PUSH_EVERY_TICKS != 0:
            return
        for player_id, core_key in list(self.watchers.items()):
            machine = self.server.multiblocks.machine_at(core_key)
            if machine is None or not self._near(player_id, core_key):
                self.watchers.pop(player_id, None)
                self._last_sent.pop(player_id, None)
                continue
            self._send_snapshot(player_id, machine, notice="", force=False)
        for player_id, (port_key, screen_key) in list(self.port_watchers.items()):
            if not self._near(player_id, port_key):
                self.port_watchers.pop(player_id, None)
                self._last_port_sent.pop(player_id, None)
                continue
            self._send_port_snapshot(player_id, port_key, screen_key, force=False)

    def _persist(self, machine):
        store = self.server.multiblocks.state_store
        if store is not None:
            store.save(machine.core_key, machine.save_state())

    def _send_snapshot(self, player_id, machine, notice="", force=False):
        if self.publish is None:
            return
        snap = build_multiblock_snapshot(machine, notice=notice, server=self.server)
        if not force and self._last_sent.get(player_id) == snap:
            return
        self._last_sent[player_id] = snap
        self.publish(player_id, snap)

    def _parse_int(self, value, default=None):
        if isinstance(value, (bool, float)):
            return default
        try:
            return int(value)
        except (TypeError, ValueError):
            return default

    def _resolve_key(self, payload):
        raw = payload.get("core_pos")
        if isinstance(raw, (list, tuple)) and len(raw) == 4:
            vals = [self._parse_int(v) for v in raw]
            if any(v is None for v in vals):
                return None
            return NodeKey(vals[0], vals[1], vals[2], vals[3])
        return None

    def handle_action(self, player_id, payload):
        if not player_id or not isinstance(payload, dict):
            return False
        action = str(payload.get("action") or "")
        if action == "close":
            closing_key = self._resolve_key(payload)
            current = self.watchers.get(player_id)
            if closing_key is None or current is None or current == closing_key:
                self.watchers.pop(player_id, None)
                self._last_sent.pop(player_id, None)
            return True
        if action == "port_close":
            closing_key = self._resolve_key(payload)
            current = self.port_watchers.get(player_id)
            has_pos = closing_key is not None and any(
                v != 0 for v in (closing_key.dimension, closing_key.x, closing_key.y, closing_key.z)
            )
            if current is None or not has_pos or current[0] == closing_key:
                self.port_watchers.pop(player_id, None)
                self._last_port_sent.pop(player_id, None)
            return True

        core_key = self._resolve_key(payload)
        if core_key is None:
            return False
        if not self._near(player_id, core_key):
            self.watchers.pop(player_id, None)
            self._last_sent.pop(player_id, None)
            return False
        machine = self.server.multiblocks.machine_at(core_key)
        if machine is None:
            return False

        if action == "watch":
            self.watchers[player_id] = core_key
            self._send_snapshot(player_id, machine, notice="", force=True)
            return True

        if not self._allow_action(player_id):
            return False
        if not machine.formed:
            self._send_snapshot(player_id, machine, notice=u"§c多方块结构未成型", force=True)
            return False

        notice = u""
        changed = False

        if isinstance(machine, NanoMatrixMachine):
            notice, changed = self._handle_nano(player_id, machine, action, payload)
        elif isinstance(machine, IndustrialMatrixMachine):
            notice, changed = self._handle_industrial(player_id, machine, action, payload)
        elif isinstance(machine, ChunkAnchorMachine):
            notice, changed = self._handle_anchor(player_id, machine, action, payload)

        if changed:
            self._persist(machine)
            if isinstance(machine, (NanoMatrixMachine, IndustrialMatrixMachine)) and hasattr(
                self.server, "_sync_multiblock_bridges"
            ):
                self.server._sync_multiblock_bridges()
            for pid, watched in list(self.watchers.items()):
                if watched == core_key and pid != player_id:
                    self._send_snapshot(pid, machine, notice=u"", force=True)
        self._send_snapshot(player_id, machine, notice=notice, force=True)
        return True

    def _handle_nano(self, player_id, machine, action, payload):
        if action in ("nano_prev_page", "nano_next_page"):
            if self._other_watchers(player_id, machine.core_key):
                return u"§e其他玩家正在操作该矩阵，请稍后再翻页", False
            errs = []
            delta = -1 if action == "nano_prev_page" else 1
            changed = switch_nano_matrix_page(
                machine, machine.current_page + delta,
                slot_factory=self.slot_factory, error_out=errs,
            )
            return (errs[0] if errs else u""), changed
        if action == "nano_sync":
            changed = sync_nano_matrix_container(machine, slot_factory=self.slot_factory)
            return u"", changed
        return u"", False

    def _handle_industrial(self, player_id, machine, action, payload):
        if action in ("ind_select_tab", "ind_prev_page", "ind_next_page"):
            if self._other_watchers(player_id, machine.core_key):
                return u"§e其他玩家正在操作该矩阵，请稍后再切换", False
            errs = []
            if action == "ind_select_tab":
                target_tab = str(payload.get("tab") or "")
                changed = switch_industrial_matrix_tab(
                    machine, target_tab,
                    slot_factory=self.slot_factory, error_out=errs,
                )
            else:
                cur = machine.current_page_for(machine.active_tab)
                delta = -1 if action == "ind_prev_page" else 1
                changed = switch_industrial_matrix_page(
                    machine, cur + delta,
                    slot_factory=self.slot_factory, error_out=errs,
                )
            return (errs[0] if errs else u""), changed
        if action == "ind_sync":
            changed = sync_industrial_matrix_container(machine, slot_factory=self.slot_factory)
            return u"", changed
        return u"", False

    def _handle_anchor(self, player_id, machine, action, payload):
        if action == "anchor_toggle_chunk":
            dim = self._parse_int(payload.get("dim", machine.core_key.dimension))
            cx = self._parse_int(payload.get("cx"))
            cz = self._parse_int(payload.get("cz"))
            if dim is None or cx is None or cz is None:
                return u"§c无效区块坐标", False
            target = (dim, cx, cz)
            own = (machine.core_key.dimension, machine.core_key.x >> 4, machine.core_key.z >> 4)
            if target == own:
                return u"§7锚定塔自身所在区块不可取消", False
            if target in machine.anchored_chunks:
                if machine.remove_chunk(dim, cx, cz):
                    return u"§e已移除常加载区块 (%d, %d)" % (cx, cz), True
                return u"§c移除区块失败", False
            if dim != own[0] or abs(cx - own[1]) > 2 or abs(cz - own[2]) > 2:
                return u"§c仅可点击网格内 5×5 区块（远程区块请亲至后添加）", False
            if machine.add_chunk(dim, cx, cz):
                return u"§a已锚定区块 (%d, %d)（%d/%d）" % (
                    cx, cz, len(machine.anchored_chunks), machine.chunk_quota
                ), True
            return u"§c已达常加载区块上限（%d/%d）" % (len(machine.anchored_chunks), machine.chunk_quota), False

        if action == "anchor_add_player_chunk":
            try:
                dim, cx, cz = self.inv.player_chunk(player_id)
            except Exception:
                return u"§c无法读取玩家当前所在区块", False
            if machine.add_chunk(dim, cx, cz):
                return u"§a已锚定当前区块 dim%d (%d, %d)" % (dim, cx, cz), True
            return u"§c已达常加载区块上限（%d/%d）" % (len(machine.anchored_chunks), machine.chunk_quota), False

        if action == "anchor_feed_crystal":
            for eslot, item in sorted(self.inv.all_slots(player_id).items()):
                if item.get("newItemName") != "endernet:resonance_stabilizer_crystal":
                    continue
                raw_aux = item.get("newAuxValue")
                if raw_aux is None:
                    raw_aux = item.get("auxValue", 0)
                if isinstance(raw_aux, bool) or self._parse_int(raw_aux) != 0:
                    continue
                taken, _ = self.inv.consume_slot(player_id, eslot, 1)
                if taken > 0:
                    machine.feed_crystal(taken)
                    return u"§a已补充稳态结晶 +1（当前 %d）" % machine.crystal_buffer, True
            return u"§e背包中没有谐振稳态结晶", False

        return u"", False


def bind_multiblock_ui(binder, server, events=None):
    import time

    if events is None:
        from .....tooldelta import events
    act_cls, snap_cls = shared_event_classes(events)

    def publish(player_id, payload):
        snap_cls(payload).send(player_id)

    service = MultiblockUiService(
        server,
        publish=publish,
        reach=getattr(server, "_within_reach", None),
        clock=time.time,
    )
    server.multiblock_ui = service

    def on_action(event):
        try:
            service.handle_action(event.player_id, event.payload)
        except Exception:
            pass

    binder.register(act_cls, on_action)
    return service
