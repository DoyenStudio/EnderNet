# coding=utf-8
"""设备界面数据的上行编码（2026-11-18）：网络供能、本机耗能、进度与数据行。

与 `device_status.py`、`device_config.py` 同一套三件套：`build_info_message()` 把视图编成
线上消息，`read_info()` 守卫式读取（读不到、代次对不上、读的过程中出错一律 `None`，
绝不从 tick 路径抛出），去重复用 `DeviceStatusSubscriptions`。本模块不 import 引擎，
也不 import `server/network/`：视图由注入的 `info_of` 拿（`ServerBootstrap._sync_info_of`）。

下面几个 `*_rows` 是各类设备数据行的唯一写法，只收算好的数，不读服务。
"""

from ...common.protocol import DeviceInfoMessage

#: 本机耗能算不出（定义表留空或待定）时数据行里写的字。
UNKNOWN_TEXT = "待定"


def build_info_message(view):
    # type: (dict) -> DeviceInfoMessage
    return DeviceInfoMessage(
        view["device_id"],
        view["generation"],
        energy=view.get("energy"),
        rows=view.get("rows", ()),
        progress=view.get("progress"),
        pattern_outputs=view.get("pattern_outputs"),
    )


def read_info(device_ref, info_of):
    # type: (object, object) -> object
    """守卫式读取。读不到就是 `None`，这一帧不发包，客户端保留上一份。"""
    try:
        view = info_of(device_ref)
    except Exception:
        return None
    if not isinstance(view, dict) or not view.get("device_id"):
        return None
    if view.get("generation") != device_ref.generation:
        return None
    return view


def energy_part(totals, own, power_ok, stored):
    # type: (dict, object, object, object) -> dict
    """能源服务的合计（`EnergyService.totals()`）加本机耗能与网络储能，编成线上的 `energy`。

    `supplied` 是本刻实际供上的：接入口与发电机缺多少补多少，所以正常时它等于需求，
    供不上时小于需求。界面拿它除以需求画供能满足度。
    """
    return {
        "demand": _count(totals.get("demand_total")),
        "supplied": _count(totals.get("supply_total")),
        "own": _count(own),
        "stored": _count(stored),
        "power_ok": power_ok if power_ok in (True, False) else None,
    }


def _count(value):
    # type: (object) -> object
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def rate_text(value):
    # type: (object) -> str
    return "%d EN/t" % value if _count(value) is not None else UNKNOWN_TEXT


def energy_text(energy):
    # type: (object) -> str
    """「需求 / 实供 EN/t」。不在网络里或算不出时写待定。"""
    if not energy or energy["demand"] is None or energy["supplied"] is None:
        return UNKNOWN_TEXT
    return "%d / %d EN/t" % (energy["demand"], energy["supplied"])


def controller_rows(state_text, devices, suppliers, energy):
    # type: (str, int, int, object) -> list
    return [
        ["网络状态", state_text or UNKNOWN_TEXT],
        ["设备", "%d 台" % devices],
        ["供能设备", "%d 台" % suppliers],
        ["需求 / 实供", energy_text(energy)],
    ]


def processor_rows(state_text, working, own):
    # type: (str, bool, object) -> list
    return [
        ["网络状态", state_text or UNKNOWN_TEXT],
        ["运行", "工作中" if working else "空闲"],
        ["本机耗能", rate_text(own)],
    ]


def connector_rows(state_text, processors, working):
    # type: (str, int, int) -> list
    return [
        ["网络状态", state_text or UNKNOWN_TEXT],
        ["网络中的处理器", "%d 台" % processors],
        ["工作中", "%d 台" % working],
    ]


def source_rows(supply, energy):
    # type: (object, object) -> list
    return [
        ["供能", rate_text(supply)],
        ["网络需求", rate_text(energy["demand"]) if energy else UNKNOWN_TEXT],
    ]


def input_rows(fe, fe_per_en, supplied):
    # type: (object, int, object) -> list
    if _count(fe) is None:
        return [["缓存", "未接入外部能源"], ["换算", "%d FE = 1 EN" % fe_per_en]]
    return [
        ["缓存", "%d FE" % fe],
        ["折合", "%d EN" % (fe // fe_per_en)],
        ["换算", "%d FE = 1 EN" % fe_per_en],
        ["本刻供给", rate_text(supplied)],
    ]
