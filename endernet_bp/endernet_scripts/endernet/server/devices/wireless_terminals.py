# coding=utf-8
"""便携无线终端领域服务（AE2 风格，严格绑定 4 级终界骨干主控并受信号覆盖范围约束）。

规则：
1. 支持三种带容器/网格交互的便携无线终端：
   - `endernet:wireless_terminal` → 通用终端（存取网络物品/流体、下单）
   - `endernet:wireless_crafting_terminal` → 合成终端（随身 3×3 合成网格 + 自动补料）
   - `endernet:wireless_template_terminal` → 样板终端（随身编码合成/加工样板）
2. **严格绑定门槛**：仅允许绑定到已成型的 **4 级终界骨干主控核心**
   （`endernet:backbone_matrix_core` 且 `BackboneMatrixMachine.is_master_controller()`）；
   任何 1/2/3 级单方块控制器、未成型核心或中继塔核心均拒绝绑定。
3. **信号覆盖范围**：
   - 同维度直连已绑定的在线主骨干：距离 `<= master.signal_range()`（基础 64 格 + 每颗加速核 32 格，满配 160 格）；
   - 同维度或跨维度经任意**已配对至同一主骨干且在线的星穹中继塔**：距离 `<= relay.signal_range()`（基础 128 格 + 每颗加速核 32 格，满配 160 格）。
4. **每玩家独立虚拟 `DeviceRef`**：在 `WIRELESS_GEN_BASE` 以上分配唯一代次，使多玩家同时使用
   便携合成/样板终端时各自的合成格与样板槽互不干扰，且 100% 复用既有终端同步协议与客户端 UI。
"""

import math

from ...common.definitions import (
    TERMINAL_SCREENS,
    WIRELESS_TERMINAL_IDS,
    WIRELESS_TERMINAL_KINDS,
)
from ...common.identity import DeviceRef, NodeKey
from ...common.protocol import Reason
from ..interaction import instance_tips
from ..multiblock.machines import BackboneMatrixMachine, MachineState

#: 物品 userData 键名
WIRELESS_DATA_KEY = "endernet_wireless_terminal"
#: 虚拟无线终端 DeviceRef 起始代次（与真实方块注册表代次 1..N 彻底隔离）
WIRELESS_GEN_BASE = 1000000000

WIRELESS_TITLE = u"§b便携无线终端§f"


class WirelessBinding(object):
    """一个活跃的便携无线终端虚拟引用记录。"""

    __slots__ = ("ref", "player_id", "item_id", "terminal_kind", "master_key", "network_code")

    def __init__(self, ref, player_id, item_id, terminal_kind, master_key, network_code=""):
        self.ref = ref
        self.player_id = str(player_id)
        self.item_id = str(item_id)
        self.terminal_kind = str(terminal_kind)
        self.master_key = master_key
        self.network_code = str(network_code or "")


class CoverageResult(object):
    """无线终端信号覆盖评估结论。"""

    __slots__ = ("ok", "reason", "detail", "anchor_pos", "max_range", "distance", "via_relay")

    def __init__(self, ok, reason=None, detail=u"", anchor_pos=None,
                 max_range=0.0, distance=None, via_relay=False):
        self.ok = bool(ok)
        self.reason = reason
        self.detail = detail
        self.anchor_pos = anchor_pos
        self.max_range = float(max_range)
        self.distance = distance
        self.via_relay = bool(via_relay)


def _dist_3d(pos_a, pos_b):
    dx = float(pos_a[0]) - (float(pos_b[0]) + 0.5)
    dy = float(pos_a[1]) - (float(pos_b[1]) + 0.5)
    dz = float(pos_a[2]) - (float(pos_b[2]) + 0.5)
    return math.sqrt(dx * dx + dy * dy + dz * dz)


def parse_binding_data(raw):
    # type: (object) -> object
    """解析物品 userData 里的绑定字典；兼容字符串键值与列表坐标，无效返回 None。"""
    if not isinstance(raw, dict):
        return None
    try:
        dim = int(raw.get("dim", 0))
        if "x" in raw and "y" in raw and "z" in raw:
            x, y, z = int(raw["x"]), int(raw["y"]), int(raw["z"])
        else:
            pos = raw.get("pos")
            if not isinstance(pos, (list, tuple)) or len(pos) != 3:
                return None
            x, y, z = int(pos[0]), int(pos[1]), int(pos[2])
    except (TypeError, ValueError):
        return None
    code = str(raw.get("code") or "")
    return NodeKey(dim, x, y, z), code


class WirelessTerminalService(object):
    """管理便携无线终端的绑定、信号覆盖检查与每玩家虚拟引用映射。"""

    def __init__(self, definitions, multiblocks, items=None):
        self.definitions = definitions
        self.multiblocks = multiblocks
        self.items = items
        #: {DeviceRef: WirelessBinding}
        self._by_ref = {}
        #: {(player_id, terminal_kind, master_key): WirelessBinding}
        self._by_slot = {}
        self._next_gen = WIRELESS_GEN_BASE + 1

    @staticmethod
    def is_wireless_item(item_id):
        return item_id in WIRELESS_TERMINAL_IDS

    def is_wireless_ref(self, device_ref):
        if device_ref is None:
            return False
        if device_ref in self._by_ref:
            return True
        return getattr(device_ref, "generation", 0) >= WIRELESS_GEN_BASE

    def get(self, device_ref):
        return self._by_ref.get(device_ref)

    def kind_of(self, device_ref):
        binding = self._by_ref.get(device_ref)
        return binding.terminal_kind if binding is not None else None

    def refs_of_player(self, player_id):
        return [b.ref for b in self._by_ref.values() if b.player_id == player_id]

    def forget_player(self, player_id):
        removed = []
        for ref, binding in list(self._by_ref.items()):
            if binding.player_id == player_id:
                self._by_ref.pop(ref, None)
                self._by_slot.pop((binding.player_id, binding.terminal_kind, binding.master_key), None)
                removed.append(ref)
        return removed

    def _allocate_ref(self, player_id, item_id, master_key, network_code):
        terminal_kind = WIRELESS_TERMINAL_KINDS[item_id]
        slot_key = (str(player_id), terminal_kind, master_key)
        existing = self._by_slot.get(slot_key)
        if existing is not None:
            existing.network_code = str(network_code or existing.network_code)
            return existing
        ref = DeviceRef(master_key, self._next_gen)
        self._next_gen += 1
        binding = WirelessBinding(ref, player_id, item_id, terminal_kind, master_key, network_code)
        self._by_ref[ref] = binding
        self._by_slot[slot_key] = binding
        return binding

    # -- 绑定 ------------------------------------------------------------

    def bind_to_core(self, player_id, item_id, dim, core_pos):
        # type: (str, str, int, tuple) -> tuple
        """将玩家手持便携无线终端绑定到指定 4 级终界骨干主控核心。返回 `(ok, message)`。"""
        if not self.is_wireless_item(item_id):
            return False, u"§c请手持便携无线终端"
        key = NodeKey.from_tuple(int(dim), core_pos)
        machine = self.multiblocks.machine_at(key) if self.multiblocks is not None else None
        if not isinstance(machine, BackboneMatrixMachine) or not machine.formed:
            return False, u"§c便携无线终端只能绑定到已成型的 4 级终界骨干主控核心"
        if not machine.is_master_controller():
            return False, u"§c只能绑定到主控态的 4 级终界骨干核心（中继塔不可直接绑定）"

        payload = {
            "dim": str(int(dim)),
            "x": str(int(core_pos[0])),
            "y": str(int(core_pos[1])),
            "z": str(int(core_pos[2])),
            "code": str(machine.network_code),
        }
        if self.items is not None:
            tool = self.definitions.get_tool(item_id) if self.definitions.has_tool(item_id) else None
            base_tip = ("§7" + tool.tip) if tool is not None else ""
            dim_name = {0: "主世界", 1: "下界", 2: "末地"}.get(int(dim), "维度%d" % int(dim))
            extra_tip = "§b已绑定主骨干: §f%s\n§7位置: %s (%d, %d, %d) | 信号半径: %d 格" % (
                str(machine.network_code),
                dim_name,
                int(core_pos[0]), int(core_pos[1]), int(core_pos[2]),
                machine.signal_range(),
            )
            tips = instance_tips(base_tip, extra_tip)
            if not self.items.set_held_data(player_id, item_id, WIRELESS_DATA_KEY, payload, tips):
                return False, u"§c写入绑定信息失败，请重试"
        return True, u"§a已绑定至 4 级主骨干 §f%s§a（信号覆盖半径 %d 格）" % (
            machine.network_code, machine.signal_range()
        )

    # -- 信号覆盖评估 ----------------------------------------------------

    def evaluate_coverage(self, master_key, player_dim, player_pos):
        # type: (NodeKey, object, object) -> CoverageResult
        """检查目标 4 级主骨干是否在线且信号覆盖玩家当前位置（含同维/跨维已配对中继塔）。"""
        if self.multiblocks is None:
            return CoverageResult(False, Reason.MASTER_UNLOADED, u"多方块管理器未就绪")
        master = self.multiblocks.machine_at(master_key)
        if not isinstance(master, BackboneMatrixMachine) or not master.formed:
            return CoverageResult(False, Reason.DEVICE_GONE, u"绑定的 4 级终界骨干已拆毁或未成型")
        if not master.is_master_controller():
            return CoverageResult(False, Reason.WRONG_NETWORK, u"绑定的骨干已不再是主控模式")
        if master.state != MachineState.ONLINE:
            return CoverageResult(False, Reason.WRONG_NETWORK, u"绑定的 4 级终界骨干当前离线，请检查基带与供电")
        if player_dim is None or player_pos is None:
            return CoverageResult(False, Reason.SESSION_INVALID, u"无法读取玩家位置，请重试")

        pdim = int(player_dim)
        best_ok = None
        nearest_fail = None

        # 1. 同维主骨干直连覆盖
        if pdim == master.core_key.dimension:
            m_range = float(master.signal_range())
            dist = _dist_3d(player_pos, master.core_key.as_tuple())
            if dist <= m_range:
                best_ok = CoverageResult(
                    True, anchor_pos=master.core_key.as_tuple(),
                    max_range=m_range, distance=dist, via_relay=False,
                )
            else:
                nearest_fail = (dist, m_range)

        # 2. 同维或跨维已配对在线中继塔覆盖
        for machine in self.multiblocks.machines.values():
            if not isinstance(machine, BackboneMatrixMachine):
                continue
            if not machine.formed or machine.mode != "relay" or machine.state != MachineState.ONLINE:
                continue
            if machine.paired_master_code != master.network_code:
                continue
            if machine.core_key.dimension != pdim:
                continue
            r_range = float(machine.signal_range())
            dist = _dist_3d(player_pos, machine.core_key.as_tuple())
            if dist <= r_range:
                if best_ok is None or dist < best_ok.distance:
                    best_ok = CoverageResult(
                        True, anchor_pos=machine.core_key.as_tuple(),
                        max_range=r_range, distance=dist, via_relay=True,
                    )
            elif nearest_fail is None or dist < nearest_fail[0]:
                nearest_fail = (dist, r_range)

        if best_ok is not None:
            return best_ok

        if nearest_fail is not None:
            dist, max_r = nearest_fail
            return CoverageResult(
                False,
                Reason.OUT_OF_RANGE,
                u"超出终界骨干信号覆盖范围（当前 %.0f 格 / 覆盖 %d 格）" % (dist, int(max_r)),
                max_range=max_r,
                distance=dist,
            )
        return CoverageResult(
            False,
            Reason.OUT_OF_RANGE,
            u"当前维度未部署已配对至 %s 的在线星穹中继塔" % master.network_code,
        )

    # -- 打开入口 --------------------------------------------------------

    def prepare_open(self, player_id, item_id, player_dim, player_pos, binding_raw=None):
        # type: (str, str, object, object, object) -> tuple
        """校验手持便携无线终端并生成推屏参数。返回 `(ok, ui_key, params, message)`。"""
        if not self.is_wireless_item(item_id):
            return False, None, None, u""
        if binding_raw is None and self.items is not None:
            binding_raw = self.items.held_data(player_id, item_id, WIRELESS_DATA_KEY)
        parsed = parse_binding_data(binding_raw)
        if parsed is None:
            return False, None, None, u"§e未绑定：请潜行右键已成型的 4 级终界骨干主控核心进行绑定"
        master_key, saved_code = parsed
        cov = self.evaluate_coverage(master_key, player_dim, player_pos)
        if not cov.ok:
            return False, None, None, u"§c%s" % cov.detail

        master = self.multiblocks.machine_at(master_key)
        code = master.network_code if master is not None else saved_code
        binding = self._allocate_ref(player_id, item_id, master_key, code)
        ui_key = TERMINAL_SCREENS.get(binding.terminal_kind)
        if not ui_key:
            return False, None, None, u"§c该终端界面暂不可用"
        params = {
            "device_ref": binding.ref.to_dict(),
            "dimension": int(player_dim),
        }
        return True, ui_key, params, u""
