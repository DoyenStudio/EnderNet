# coding=utf-8
"""没有容器的网络设备的信息屏（2026-11-18）：能量条与数据行。

与终端同一条打开路：服务端 `PushUIRequest` 推开（`common/definitions.py` 的 `INFO_SCREENS`），
参数带 `device_ref` 与维度。会话、保活、状态栏与 `device_info` 的接法全部沿用
`ProxyPanelBase`，这里只把「身份从哪来」换成推屏参数。控制器不套用设备状态栏
（blocks.md 第 5 条），网络状态写在第一行数据里。

推开的屏不归引擎关：✕ 绑 `#EnderNetInfo.close`、ESC 走按键监听，都由脚本 `RemoveUI()`，
与终端同一条路（`client/ui/shared/keys.py`）。
"""

from .....tooldelta.ui import Binder, RegistToolDeltaScreen

from ....common.identity import DeviceRef
from ..shared import keys
from .proxy_panel import ProxyPanelBase


class OfflineInfo(object):
    """会话开不了时画给信息屏的那一份：能量条空着，第一行写「离线」，原因放行区下方的说明里
    （原因是一整句，塞进行的数值会盖住名目和能量条）。"""

    energy = None
    progress = None

    def __init__(self, detail):
        self.rows = [["网络状态", "离线"]]
        self.detail = detail or "网络离线"


class InfoPanelBase(ProxyPanelBase):
    """推开的信息屏。参数只认一次：认领过就清掉，会话没了不会拿旧身份重开。"""

    HAS_BACKPACK_PREVIEW = False
    INFO_ROWS = 5

    def _take_identity(self):
        # type: () -> object
        params, self._init_params = self._init_params or {}, {}
        ref = params.get("device_ref")
        if ref is None:
            return None
        try:
            device_ref = DeviceRef.from_dict(ref) if isinstance(ref, dict) else ref
        except (KeyError, TypeError, ValueError):
            return None
        if not isinstance(device_ref, DeviceRef):
            return None
        return device_ref, params.get("dimension", 0)

    def _render_offline_info(self, reasons):
        """会话开不了（没接网、没有控制器、网络不能运行）：状态栏标离线，信息屏写「离线」和原因，
        不让它空着。"""
        self._info = OfflineInfo(reasons[0].get("detail") if reasons else "")
        self._render_info()

    @Binder.binding(Binder.BF_ButtonClickUp, "#EnderNetInfo.close")
    def on_close_click(self, params):
        self.RemoveUI()

    @keys.listen_key_event
    def on_escape_key(self, event):
        """ESC：详情弹窗开着先关弹窗，否则关屏。只认按下。"""
        if not self._activated or getattr(event, "isDown", 0) != 1:
            return
        if keys.ESCAPE_KEY is None or getattr(event, "key", None) != keys.ESCAPE_KEY:
            return
        if self.status is not None and self.status.popup_visible():
            self.status.close_popup()
            self._notify_status_changed()
        else:
            self.RemoveUI()


@RegistToolDeltaScreen("endernet_dos_network_controller.main")
class DosNetworkEndpointPanel(InfoPanelBase):
    """DOS网络控制器。"""


@RegistToolDeltaScreen("endernet_tiny_network_controller.main")
class TinyNetworkEndpointPanel(InfoPanelBase):
    """小型网络控制器。"""


@RegistToolDeltaScreen("endernet_ender_network_controller.main")
class EnderNetworkEndpointPanel(InfoPanelBase):
    """末影网络控制器。"""


@RegistToolDeltaScreen("endernet_parallel_processor.main")
class ParallelProcessorPanel(InfoPanelBase):
    """并行处理器。"""


@RegistToolDeltaScreen("endernet_parallel_processor_connector.main")
class ParallelProcessorConnectorPanel(InfoPanelBase):
    """并行处理器连接器。"""


@RegistToolDeltaScreen("endernet_creative_energy_source.main")
class CreativeEnergySourcePanel(InfoPanelBase):
    """创造能量源。"""


@RegistToolDeltaScreen("endernet_energy_input_interface.main")
class EnergyInputInterfacePanel(InfoPanelBase):
    """能源接入口（本机含 FE 缓存，保留能量条）。"""

    INFO_POWER = True


#: `(方块 id, 屏类)`，与 `INFO_SCREENS` 对账。
INFO_PANELS = (
    ("endernet:dos_network_controller", DosNetworkEndpointPanel),
    ("endernet:tiny_network_controller", TinyNetworkEndpointPanel),
    ("endernet:ender_network_controller", EnderNetworkEndpointPanel),
    ("endernet:parallel_processor", ParallelProcessorPanel),
    ("endernet:parallel_processor_connector", ParallelProcessorConnectorPanel),
    ("endernet:creative_energy_source", CreativeEnergySourcePanel),
    ("endernet:energy_input_interface", EnergyInputInterfacePanel),
)
