# coding=utf-8
"""没有容器的网络设备的信息屏（11-18）：能量条与数据行。

与终端同一条打开路：服务端 `PushUIRequest` 推开（`common/definitions.py` 的 `INFO_SCREENS`），
参数带 `device_ref` 与维度。会话、保活、状态栏与 `device_info` 的接法全部沿用
`ProxyPanelBase`，这里只把「身份从哪来」换成推屏参数。控制器不套用设备状态栏
（blocks.md 第 5 条），网络状态写在第一行数据里。
"""

from .....tooldelta.ui import RegistToolDeltaScreen

from ....common.identity import DeviceRef
from .proxy_panel import ProxyPanelBase


class InfoPanelBase(ProxyPanelBase):
    """推开的信息屏。参数只认一次：认领过就清掉，会话没了不会拿旧身份重开。"""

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


@RegistToolDeltaScreen("endernet_dos_network_endpoint.main")
class DosNetworkEndpointPanel(InfoPanelBase):
    """DOS网络控制器。"""


@RegistToolDeltaScreen("endernet_tiny_network_endpoint.main")
class TinyNetworkEndpointPanel(InfoPanelBase):
    """小型网络控制器。"""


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
    """能源接入口。"""


#: `(方块 id, 屏类)`，与 `INFO_SCREENS` 对账。
INFO_PANELS = (
    ("endernet:dos_network_endpoint", DosNetworkEndpointPanel),
    ("endernet:tiny_network_endpoint", TinyNetworkEndpointPanel),
    ("endernet:parallel_processor", ParallelProcessorPanel),
    ("endernet:parallel_processor_connector", ParallelProcessorConnectorPanel),
    ("endernet:creative_energy_source", CreativeEnergySourcePanel),
    ("endernet:energy_input_interface", EnergyInputInterfacePanel),
)
