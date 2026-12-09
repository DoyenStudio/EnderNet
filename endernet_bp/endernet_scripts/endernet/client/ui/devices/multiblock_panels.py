# coding=utf-8
"""T4 多方块机器客户端 GUI 屏（100% 复用原生设备状态栏/弹窗、DeviceInfoGauges 与标准原生容器，Python 2.7 兼容）。"""

from .....tooldelta.ui import Binder, RegistToolDeltaScreen, SCREEN_BASE_PATH, ToolDeltaScreen
from ....common.channels.multiblock_ui import (
    MULTIBLOCK_CONTAINER_CORE_SCREENS,
    MULTIBLOCK_PORT_UI_SCREENS,
    MULTIBLOCK_UI_SCREENS,
)
from ...channels.multiblock_ui import get_multiblock_ui_client
from ..device_status import model as device_status
from ..device_status.bindings import DeviceStatusBindingsMixin
from ..shared import keys
from ..shared.pattern_preview import NativeBackpackPatternPreviewMixin, NativePatternPreviewMixin
from .info_gauges import DeviceInfoGauges

try:
    _UNICODE = unicode  # noqa: F821
except NameError:
    _UNICODE = str


def _utf8(value):
    """NetEase ModSDK 的 BF_BindString 需要 UTF-8 str（Python 2 下 unicode 会被静默吞成空串）。"""
    if value is None:
        return ""
    if _UNICODE is not str and isinstance(value, _UNICODE):
        return value.encode("utf-8")
    return str(value)


def _truncate(text, limit):
    if not text:
        return u""
    if not isinstance(text, _UNICODE):
        try:
            text = text.decode("utf-8")
        except Exception:
            text = u""
    if len(text) <= limit:
        return text
    return text[:max(1, limit - 1)] + u"…"


def _format_num(value):
    try:
        n = int(value)
    except Exception:
        return str(value)
    if n >= 1000000:
        return "%.2fM" % (float(n) / 1000000.0)
    if n >= 10000:
        return "%.1fK" % (float(n) / 1000.0)
    return str(n)


class _StatusAdapterMsg(object):
    """把多方块快照里的 `device_status` 适配成 `DeviceStatusModel.apply` 可读的消息对象。"""

    ui_applicable = True

    def __init__(self, payload):
        self._payload = dict(payload or {})
        self.online = bool(self._payload.get("online"))
        self.state_text = self._payload.get("state_text") or (u"在线" if self.online else u"离线")
        self.master_instance_id = "mb" if self._payload.get("master_ok") else ""
        self.bandwidth_ok = self._payload.get("bandwidth_ok")
        self.power_ok = self._payload.get("power_ok")
        self.reasons = tuple(self._payload.get("reasons") or ())
        self.generation = None

    def to_dict(self):
        return dict(self._payload)


class _InfoMessage(object):
    """喂给 `DeviceInfoGauges.update` 的轻量数据包。"""

    progress = None

    def __init__(self, energy, rows, detail=""):
        self.energy = energy
        self.rows = list(rows or ())
        self.detail = detail or ""


class _MultiblockGaugeScreenMixin(object):
    """推屏与原生容器代理屏共用的仪表/状态渲染逻辑。"""

    INFO_POWER = False
    INFO_ROWS = 5

    def _build_rows(self, snap):
        return [], ""

    def _apply_snapshot(self, payload):
        prev_snap = getattr(self, "_snapshot", None) or {}
        self._snapshot = dict(payload)
        pos = payload.get("core_pos")
        if isinstance(pos, (list, tuple)) and len(pos) == 4:
            self._core_pos = [int(pos[0]), int(pos[1]), int(pos[2]), int(pos[3])]
        status_changed = False
        if self.status is not None:
            dev_status = payload.get("device_status")
            if isinstance(dev_status, dict):
                status_changed = bool(self.status.apply(_StatusAdapterMsg(dev_status)))
        gauges_changed = bool(self._render_gauges())
        ui_changed = (
            prev_snap.get("data") != payload.get("data")
            or prev_snap.get("notice") != payload.get("notice")
        )
        if status_changed or gauges_changed or ui_changed:
            self._refresh_screen(sync=False)

    def _render_gauges(self):
        if not self.INFO_POWER and not self.INFO_ROWS:
            return False
        if self._gauges is None:
            try:
                self._gauges = DeviceInfoGauges(
                    self,
                    str(SCREEN_BASE_PATH) + "/window/root_panel/bg",
                    power=self.INFO_POWER,
                    progress=False,
                    summary=False,
                    rows=self.INFO_ROWS,
                )
            except Exception:
                self._gauges = None
                return False
        rows, detail = self._build_rows(self._snapshot)
        energy = self._snapshot.get("energy")
        try:
            return bool(self._gauges.update(_InfoMessage(energy, rows, detail)))
        except Exception:
            return False

    def _refresh_screen(self, sync=False):
        node = getattr(self, "_screen_node", None)
        if node is not None:
            try:
                node.UpdateScreen(bool(sync))
            except Exception:
                pass

    def _send_action(self, action, **extra):
        client = get_multiblock_ui_client()
        if client is not None and self._core_pos is not None:
            client.send(self._core_pos, action, **extra)


class MultiblockPanelBase(_MultiblockGaugeScreenMixin, DeviceStatusBindingsMixin, ToolDeltaScreen):
    """非容器型多方块推屏基座（区块锚定塔与 3 座仪表盘）。"""

    BLUEPRINT_ID = ""
    status = None

    def __init__(self, screen_name, screen_instance, params=None):
        ToolDeltaScreen.__init__(self, screen_name, screen_instance, params)
        self._core_pos = None
        self._snapshot = {}
        self._activated = False
        self._listener = None
        self._gauges = None

    def OnCreate(self):
        self._activated = True
        self.status = device_status.DeviceStatusModel(None)
        params = getattr(self, "_init_params", None) or {}
        pos = params.get("core_pos")
        if isinstance(pos, (list, tuple)) and len(pos) == 4:
            self._core_pos = [int(pos[0]), int(pos[1]), int(pos[2]), int(pos[3])]
        client = get_multiblock_ui_client()
        if client is not None and self._core_pos is not None:
            self._listener = self._on_snapshot
            client.add_listener(self._listener)
            cached = client.snapshot(self._core_pos)
            if cached:
                self._apply_snapshot(cached)
            client.send(self._core_pos, "watch")
        self._render_gauges()
        self._refresh_screen()

    def OnDestroy(self):
        self._activated = False
        client = get_multiblock_ui_client()
        if client is not None:
            if self._listener is not None:
                client.remove_listener(self._listener)
            if self._core_pos is not None:
                client.send(self._core_pos, "close")
        self._listener = None
        self._gauges = None
        self.status = None

    def OnTicking(self):
        if self._gauges is None and self._snapshot:
            self._render_gauges()

    def _on_snapshot(self, key, payload):
        if self._core_pos is None:
            return
        if tuple(self._core_pos) == key:
            self._apply_snapshot(payload)

    @Binder.binding(Binder.BF_BindString, "#EnderNetMb.notice")
    def bind_notice(self):
        return _utf8(_truncate(self._snapshot.get("notice") or u"", 18))

    @Binder.binding(Binder.BF_ButtonClickUp, "#EnderNetMb.close")
    def on_close_click(self, params):
        self.RemoveUI()

    @keys.listen_key_event
    def on_escape_key(self, event):
        if not self._activated or getattr(event, "isDown", 0) != 1:
            return
        if keys.ESCAPE_KEY is None or getattr(event, "key", None) != keys.ESCAPE_KEY:
            return
        if self.status is not None and self.status.popup_visible():
            self.status.close_popup()
            self._notify_status_changed()
        else:
            self.RemoveUI()


class MultiblockContainerProxyBase(
    NativeBackpackPatternPreviewMixin,
    _MultiblockGaugeScreenMixin,
    DeviceStatusBindingsMixin,
    ToolDeltaScreen,
):
    """原生容器型多方块核心代理屏基座（由引擎打开标准容器界面，脚本挂接状态栏、仪表与分页）。"""

    SCREEN_KEY = ""
    status = None

    def __init__(self, screen_name, screen_instance, params=None):
        ToolDeltaScreen.__init__(self, screen_name, screen_instance, params)
        self._core_pos = None
        self._snapshot = {}
        self._activated = False
        self._listener = None
        self._gauges = None

    def OnCreate(self):
        self._activated = True
        self.status = device_status.DeviceStatusModel(None)
        client = get_multiblock_ui_client()
        if client is not None:
            self._listener = self._on_snapshot
            client.add_listener(self._listener)
            cached = client.port_snapshot(self.SCREEN_KEY)
            if cached:
                self._apply_snapshot(cached)
        self._render_gauges()
        self._refresh_screen()

    def OnDestroy(self):
        self._activated = False
        self.reset_pattern_preview_shift()
        client = get_multiblock_ui_client()
        if client is not None:
            if self._listener is not None:
                client.remove_listener(self._listener)
            if self._core_pos is not None:
                client.clear_port_snapshot(self.SCREEN_KEY, expected_pos=self._core_pos)
                client.send(self._core_pos, "close")
            else:
                client.clear_port_snapshot(self.SCREEN_KEY)
        self._listener = None
        self._gauges = None
        self.status = None

    def OnTicking(self):
        self.tick_pattern_preview_backpack()
        if self._gauges is None and self._snapshot:
            self._render_gauges()

    def _on_snapshot(self, key, payload):
        if not isinstance(payload, dict):
            return
        if payload.get("container_screen") == self.SCREEN_KEY:
            self._apply_snapshot(payload)
        elif self._core_pos is not None and tuple(self._core_pos) == key:
            self._apply_snapshot(payload)

    @keys.listen_key_event
    def on_escape_key(self, event):
        if not self._activated or getattr(event, "isDown", 0) != 1:
            return
        if keys.ESCAPE_KEY is None or getattr(event, "key", None) != keys.ESCAPE_KEY:
            return
        if self.status is not None and self.status.popup_visible():
            self.status.close_popup()
            self._notify_status_changed()


# ---------------------------------------------------------------------------
# 1. 纳米装配矩阵 GUI（原生 36 格标准容器 + 服务端分页切换）
# ---------------------------------------------------------------------------

@RegistToolDeltaScreen(MULTIBLOCK_CONTAINER_CORE_SCREENS["endernet:nano_matrix_core"], is_proxy=True)
class NanoMatrixPanel(NativePatternPreviewMixin, MultiblockContainerProxyBase):
    SCREEN_KEY = MULTIBLOCK_CONTAINER_CORE_SCREENS["endernet:nano_matrix_core"]
    INFO_POWER = False
    INFO_ROWS = 2

    def _pattern_preview_slots(self):
        return (self._snapshot.get("data") or {}).get("slot_outputs") or {}

    def OnDestroy(self):
        self.reset_pattern_preview_shift()
        MultiblockContainerProxyBase.OnDestroy(self)

    def _build_rows(self, snap):
        d = snap.get("data") or {}
        oc = u"64x" if int(d.get("overclock_count") or 0) > 0 else u"1x"
        return [
            (u"样板", u"%d / %d" % (int(d.get("pattern_count") or 0), int(d.get("pattern_slots") or 0))),
            (u"并发", u"%d 路 (%s)" % (int(d.get("concurrent_channels") or 0), oc)),
        ], ""

    @Binder.binding(Binder.BF_BindString, "#EnderNetMb.page_text")
    def bind_page_text(self):
        d = self._snapshot.get("data") or {}
        cur = int(d.get("current_page") or 0) + 1
        total = max(1, int(d.get("page_count") or 1))
        return _utf8(u"%d/%d" % (cur, total))

    @Binder.binding(Binder.BF_ButtonClickUp, "#EnderNetMb.prev_page")
    def on_prev_page(self, params):
        self._send_action("nano_prev_page")

    @Binder.binding(Binder.BF_ButtonClickUp, "#EnderNetMb.next_page")
    def on_next_page(self, params):
        self._send_action("nano_next_page")


# ---------------------------------------------------------------------------
# 2. 物质奇点稳定器 GUI（原生 2 格投料容器：质量槽 + 稳态结晶槽）
# ---------------------------------------------------------------------------

@RegistToolDeltaScreen(MULTIBLOCK_CONTAINER_CORE_SCREENS["endernet:singularity_stabilizer_core"], is_proxy=True)
class SingularityPanel(MultiblockContainerProxyBase):
    SCREEN_KEY = MULTIBLOCK_CONTAINER_CORE_SCREENS["endernet:singularity_stabilizer_core"]
    INFO_POWER = False
    INFO_ROWS = 5

    def _build_rows(self, snap):
        d = snap.get("data") or {}
        t_lim = d.get("type_limit")
        c_lim = d.get("cap_limit")
        perm = u"可读写" if d.get("can_insert") else (u"只读" if d.get("can_extract") else u"离线")
        return [
            (u"视界", u"%d阶 %s" % (int(d.get("horizon_tier") or 1), perm)),
            (u"种类", u"%d / %s" % (int(d.get("stored_types") or 0), u"∞" if t_lim is None else str(t_lim))),
            (u"总量", u"%s / %s" % (_format_num(d.get("stored_total") or 0), u"∞" if c_lim is None else _format_num(c_lim))),
            (u"质量", u"%s (%d/m)" % (_format_num(int(d.get("mass_buffer") or 0)), int(d.get("mass_per_min") or 0))),
            (u"结晶", u"%d 颗" % int(d.get("crystal_buffer") or 0)),
        ], ""


# ---------------------------------------------------------------------------
# 3. 终界熵能反应堆 GUI（原生 2 格投料容器：燃料槽 + 末影粉槽）
# ---------------------------------------------------------------------------

@RegistToolDeltaScreen(MULTIBLOCK_CONTAINER_CORE_SCREENS["endernet:entropy_reactor_core"], is_proxy=True)
class EntropyReactorPanel(MultiblockContainerProxyBase):
    SCREEN_KEY = MULTIBLOCK_CONTAINER_CORE_SCREENS["endernet:entropy_reactor_core"]
    INFO_POWER = True
    INFO_ROWS = 5

    def _build_rows(self, snap):
        d = snap.get("data") or {}
        stored = int(d.get("energy_stored") or 0)
        cap = max(1, int(d.get("energy_capacity") or 1))
        pct = min(100, int((stored * 100) // cap))
        mode = str(d.get("mode") or "A")
        burn = int(d.get("burn_ticks_left") or 0)
        cur_rate = int(d.get("current_rate") or 0)
        eff_supply = int(d.get("effective_supply") or 0)
        throttled = bool(d.get("throttled"))
        if cur_rate > 0:
            mode_tag = u"燃耗中"
            out_text = u"+%d EN/t" % cur_rate
            if eff_supply > cur_rate:
                out_text = u"+%d (峰值%d)" % (cur_rate, eff_supply)
        elif throttled:
            mode_tag = u"满电节流"
            out_text = u"电容 ≤%d/t" % eff_supply if eff_supply > 0 else u"待机"
        elif stored > 0:
            mode_tag = u"电容放电"
            out_text = u"电容 ≤%d/t" % eff_supply
        else:
            mode_tag = u"缺料待机"
            out_text = u"0 EN/t"
        fuel_total = int(d.get("fuel_total") or 0)
        if mode == "B":
            fuel_text = u"料%d · 粉%d" % (fuel_total, int(d.get("catalyst_dust") or 0))
        else:
            fuel_text = u"待燃 %d" % fuel_total
        return [
            (u"模式", u"%s (%s)" % (mode, mode_tag)),
            (u"供能", out_text),
            (u"储电", u"%s/%s (%d%%)" % (_format_num(stored), _format_num(cap), pct)),
            (u"燃耗", (u"%d t" % burn) if burn > 0 else (u"满电待机" if throttled else u"待机")),
            (u"燃料", fuel_text),
        ], ""


# ---------------------------------------------------------------------------
# 4. 亚空间区块锚定塔 GUI
# ---------------------------------------------------------------------------

@RegistToolDeltaScreen(MULTIBLOCK_UI_SCREENS["chunk_anchor"])
class ChunkAnchorPanel(MultiblockPanelBase):
    BLUEPRINT_ID = "chunk_anchor"
    INFO_POWER = False
    INFO_ROWS = 3

    def _own_chunk(self):
        d = self._snapshot.get("data") or {}
        own = d.get("own_chunk")
        if isinstance(own, (list, tuple)) and len(own) == 3:
            return int(own[0]), int(own[1]), int(own[2])
        return 0, 0, 0

    def _anchored_set(self):
        d = self._snapshot.get("data") or {}
        out = set()
        for item in (d.get("anchored_chunks") or ()):
            if isinstance(item, (list, tuple)) and len(item) == 3:
                out.add((int(item[0]), int(item[1]), int(item[2])))
        return out

    def _cell_chunk(self, index):
        idx = int(index)
        dx = (idx % 5) - 2
        dz = (idx // 5) - 2
        dim, cx, cz = self._own_chunk()
        return dim, cx + dx, cz + dz, dx, dz

    def _build_rows(self, snap):
        d = snap.get("data") or {}
        dim, cx, cz = self._own_chunk()
        anchored = self._anchored_set()
        remote_cnt = sum(
            1 for (ad, ax, az) in anchored
            if ad != dim or abs(ax - cx) > 2 or abs(az - cz) > 2
        )
        quota_str = u"%d / %d" % (len(anchored), int(d.get("chunk_quota") or 4))
        if remote_cnt > 0:
            quota_str = u"%s (+%d远)" % (quota_str, remote_cnt)
        return [
            (u"配额", quota_str),
            (u"中心", u"dim%d (%d,%d)" % (dim, cx, cz)),
            (u"结晶", u"%d 颗" % int(d.get("crystal_buffer") or 0)),
        ], ""

    @Binder.binding_collection(Binder.BF_BindString, "endernet_mb_chunks", "#EnderNetMb.chunk_label")
    def chunk_label(self, index):
        dim, cx, cz, dx, dz = self._cell_chunk(index)
        if dx == 0 and dz == 0:
            return _utf8(u"§b核")
        if (dim, cx, cz) in self._anchored_set():
            return _utf8(u"§a锚")
        return _utf8(u"§7·")

    @Binder.binding(Binder.BF_ButtonClickUp, "#EnderNetMb.chunk_click")
    def on_chunk_click(self, params):
        idx = int(params.get("#collection_index", -1))
        if 0 <= idx < 25:
            dim, cx, cz, _dx, _dz = self._cell_chunk(idx)
            self._send_action("anchor_toggle_chunk", dim=dim, cx=cx, cz=cz)

    @Binder.binding(Binder.BF_ButtonClickUp, "#EnderNetMb.add_player_chunk")
    def on_add_player_chunk(self, params):
        self._send_action("anchor_add_player_chunk")

    @Binder.binding(Binder.BF_ButtonClickUp, "#EnderNetMb.anchor_crystal")
    def on_anchor_crystal(self, params):
        self._send_action("anchor_feed_crystal")


# ---------------------------------------------------------------------------
# 5–7. 轻量状态仪表盘 GUI（完全复用 ender_network_controller 布局）
# ---------------------------------------------------------------------------

@RegistToolDeltaScreen(MULTIBLOCK_UI_SCREENS["backbone"])
class BackboneMatrixPanel(MultiblockPanelBase):
    BLUEPRINT_ID = "backbone"
    INFO_POWER = False
    INFO_ROWS = 5

    def _build_rows(self, snap):
        d = snap.get("data") or {}
        is_master = d.get("mode") == "master"
        mode_str = u"主骨干(4级)" if is_master else u"互联中继"
        sig_range = int(d.get("signal_range") or 0)
        code_val = d.get("network_code") or u"-"
        if not is_master and d.get("paired_master_code"):
            code_val = d.get("paired_master_code")
        code_label = u"网码" if is_master else (u"配对" if d.get("paired_master_code") else u"网码")
        return [
            (u"模式", mode_str),
            (u"频道", u"%d / %d u" % (int(d.get("pool_used_u") or 0), int(d.get("pool_capacity_u") or 0))),
            (u"损耗", u"%.1f%% (%d核)" % (float(d.get("loss_pct") or 0.0), int(d.get("accelerator_count") or 0))),
            (u"信号", u"%d 格" % sig_range),
            (code_label, _truncate(code_val, 24)),
        ], ""


@RegistToolDeltaScreen(MULTIBLOCK_UI_SCREENS["quantum_cluster"])
class QuantumClusterPanel(MultiblockPanelBase):
    BLUEPRINT_ID = "quantum_cluster"
    INFO_POWER = False
    INFO_ROWS = 5

    def _build_rows(self, snap):
        d = snap.get("data") or {}
        return [
            (u"内存", u"%.1f MB" % float(d.get("memory_mb") or 0.0)),
            (u"槽位", u"%d / %d" % (int(d.get("active_slots") or 0), int(d.get("parallel_slots") or 0))),
            (u"耦合", u"%d块 · %d面" % (int(d.get("coupler_count") or 0), int(d.get("synergy_links") or 0))),
            (u"规划", u"%d 节点/t" % int(d.get("plan_nodes_per_tick") or 8)),
            (u"耗能", u"%du · %d EN/t" % (int(d.get("bandwidth_u") or 8), int(d.get("power_en") or 0))),
        ], ""


@RegistToolDeltaScreen(MULTIBLOCK_CONTAINER_CORE_SCREENS["endernet:industrial_matrix_core"], is_proxy=True)
class IndustrialMatrixPanel(NativePatternPreviewMixin, MultiblockContainerProxyBase):
    SCREEN_KEY = MULTIBLOCK_CONTAINER_CORE_SCREENS["endernet:industrial_matrix_core"]
    INFO_POWER = False
    INFO_ROWS = 2

    def _pattern_preview_slots(self):
        return (self._snapshot.get("data") or {}).get("slot_outputs") or {}

    def OnDestroy(self):
        self.reset_pattern_preview_shift()
        MultiblockContainerProxyBase.OnDestroy(self)

    def _active_tab(self):
        d = self._snapshot.get("data") or {}
        return str(d.get("active_tab") or "endernet:resonance_inscriber")

    def _build_rows(self, snap):
        d = snap.get("data") or {}
        tab_pat = int(d.get("active_tab_patterns") or 0)
        tab_cap = int(d.get("active_tab_slots") or 0)
        tot_pat = int(d.get("total_patterns") or 0)
        tab_lanes = int(d.get("active_tab_lanes") or 0)
        tot_lanes = int(d.get("total_lanes") or 0)
        return [
            (u"样板", u"%d/%d (总%d)" % (tab_pat, tab_cap, tot_pat)),
            (u"产线", u"%d 路 (共%d)" % (tab_lanes, tot_lanes)),
        ], ""

    @Binder.binding(Binder.BF_BindString, "#EnderNetMb.ind_tab_badge")
    def bind_tab_badge(self):
        d = self._snapshot.get("data") or {}
        lbl = d.get("active_tab_label") or u"压印"
        lanes = int(d.get("active_tab_lanes") or 0)
        if lanes > 0:
            return _utf8(u"%s %d路" % (lbl, lanes))
        return _utf8(u"%s 未装" % lbl)

    @Binder.binding(Binder.BF_BindString, "#EnderNetMb.ind_page_text")
    def bind_ind_page_text(self):
        d = self._snapshot.get("data") or {}
        cur = int(d.get("current_page") or 0) + 1
        total = max(1, int(d.get("page_count") or 1))
        return _utf8(u"%d/%d" % (cur, total))

    @Binder.binding(Binder.BF_BindBool, "#EnderNetMb.ind_tab_inscriber_selected")
    def bind_tab_inscriber_selected(self):
        return self._active_tab() == "endernet:resonance_inscriber"

    @Binder.binding(Binder.BF_BindBool, "#EnderNetMb.ind_tab_charger_selected")
    def bind_tab_charger_selected(self):
        return self._active_tab() == "endernet:resonance_charger"

    @Binder.binding(Binder.BF_BindBool, "#EnderNetMb.ind_tab_infuser_selected")
    def bind_tab_infuser_selected(self):
        return self._active_tab() == "endernet:ender_infuser"

    @Binder.binding(Binder.BF_BindBool, "#EnderNetMb.ind_tab_hot_press_selected")
    def bind_tab_hot_press_selected(self):
        return self._active_tab() == "endernet:resonance_hot_press"

    @Binder.binding(Binder.BF_BindBool, "#EnderNetMb.ind_tab_fabricator_selected")
    def bind_tab_fabricator_selected(self):
        return self._active_tab() == "endernet:resonance_medium_fabricator"

    @Binder.binding(Binder.BF_ButtonClickUp, "#EnderNetMb.ind_tab_inscriber")
    def on_tab_inscriber(self, params):
        self._send_action("ind_select_tab", tab="endernet:resonance_inscriber")

    @Binder.binding(Binder.BF_ButtonClickUp, "#EnderNetMb.ind_tab_charger")
    def on_tab_charger(self, params):
        self._send_action("ind_select_tab", tab="endernet:resonance_charger")

    @Binder.binding(Binder.BF_ButtonClickUp, "#EnderNetMb.ind_tab_infuser")
    def on_tab_infuser(self, params):
        self._send_action("ind_select_tab", tab="endernet:ender_infuser")

    @Binder.binding(Binder.BF_ButtonClickUp, "#EnderNetMb.ind_tab_hot_press")
    def on_tab_hot_press(self, params):
        self._send_action("ind_select_tab", tab="endernet:resonance_hot_press")

    @Binder.binding(Binder.BF_ButtonClickUp, "#EnderNetMb.ind_tab_fabricator")
    def on_tab_fabricator(self, params):
        self._send_action("ind_select_tab", tab="endernet:resonance_medium_fabricator")

    @Binder.binding(Binder.BF_ButtonClickUp, "#EnderNetMb.ind_prev_page")
    def on_ind_prev_page(self, params):
        self._send_action("ind_prev_page")

    @Binder.binding(Binder.BF_ButtonClickUp, "#EnderNetMb.ind_next_page")
    def on_ind_next_page(self, params):
        self._send_action("ind_next_page")


# ---------------------------------------------------------------------------
# 8–9. 原生 9 格容器端口代理屏（质量投料口 / 多方块物流端口）
# ---------------------------------------------------------------------------

class MultiblockPortProxyBase(NativeBackpackPatternPreviewMixin, DeviceStatusBindingsMixin, ToolDeltaScreen):
    """挂载在原生 9 格容器端口上的代理屏：驱动 `device_stat_bar` 与状态诊断弹窗。"""

    SCREEN_KEY = ""
    status = None

    def __init__(self, screen_name, screen_instance, params=None):
        ToolDeltaScreen.__init__(self, screen_name, screen_instance, params)
        self._listener = None
        self._activated = False
        self._port_pos = None

    def OnCreate(self):
        self._activated = True
        self.status = device_status.DeviceStatusModel(None)
        client = get_multiblock_ui_client()
        if client is not None:
            self._listener = self._on_snapshot
            client.add_listener(self._listener)
            cached = client.port_snapshot(self.SCREEN_KEY)
            if cached:
                self._apply_port_snapshot(cached)

    def OnTicking(self):
        self.tick_pattern_preview_backpack()

    def OnDestroy(self):
        self._activated = False
        self.reset_pattern_preview_shift()
        client = get_multiblock_ui_client()
        if client is not None:
            if self._listener is not None:
                client.remove_listener(self._listener)
            client.clear_port_snapshot(self.SCREEN_KEY, expected_pos=self._port_pos)
            client.send(self._port_pos or [0, 0, 0, 0], "port_close", port_screen=self.SCREEN_KEY)
        self._listener = None
        self._port_pos = None
        self.status = None

    def _on_snapshot(self, key, payload):
        if isinstance(payload, dict) and payload.get("port_screen") == self.SCREEN_KEY:
            self._apply_port_snapshot(payload)

    def _apply_port_snapshot(self, payload):
        pos = payload.get("core_pos")
        if isinstance(pos, (list, tuple)) and len(pos) == 4:
            self._port_pos = [int(pos[0]), int(pos[1]), int(pos[2]), int(pos[3])]
        if self.status is not None:
            dev_status = payload.get("device_status")
            if isinstance(dev_status, dict):
                self.status.apply(_StatusAdapterMsg(dev_status))
        node = getattr(self, "_screen_node", None)
        if node is not None:
            try:
                node.UpdateScreen(True)
            except Exception:
                pass

    @keys.listen_key_event
    def on_escape_key(self, event):
        if not self._activated or getattr(event, "isDown", 0) != 1:
            return
        if keys.ESCAPE_KEY is None or getattr(event, "key", None) != keys.ESCAPE_KEY:
            return
        if self.status is not None and self.status.popup_visible():
            self.status.close_popup()
            self._notify_status_changed()


@RegistToolDeltaScreen(MULTIBLOCK_PORT_UI_SCREENS["endernet:mass_intake_port"], is_proxy=True)
class MassIntakePortPanel(MultiblockPortProxyBase):
    SCREEN_KEY = MULTIBLOCK_PORT_UI_SCREENS["endernet:mass_intake_port"]


@RegistToolDeltaScreen(MULTIBLOCK_PORT_UI_SCREENS["endernet:multiblock_io_port"], is_proxy=True)
class MultiblockIoPortPanel(MultiblockPortProxyBase):
    SCREEN_KEY = MULTIBLOCK_PORT_UI_SCREENS["endernet:multiblock_io_port"]


MULTIBLOCK_PANELS = (
    NanoMatrixPanel,
    SingularityPanel,
    EntropyReactorPanel,
    ChunkAnchorPanel,
    BackboneMatrixPanel,
    QuantumClusterPanel,
    IndustrialMatrixPanel,
    MassIntakePortPanel,
    MultiblockIoPortPanel,
)
