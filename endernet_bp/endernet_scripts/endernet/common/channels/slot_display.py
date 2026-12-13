# coding=utf-8
"""槽位模块显示：驱动器里的硬盘、内存槽里的内存条（2026-11-05）。**不 import 引擎**。

## 做法

框体是方块自己的几何体（`endernet_rp/models/blocks/`）。插在槽里的模块由
**自定义方块实体外观**画（资源包 `blocks.json` 的 `client_entity`）：
实体几何里「每个槽 × 每种模块」各有一根骨骼，渲染控制器按 molang 变量
`variable.s<槽号>` 决定这个槽显示哪一根。变量由客户端用
`SetBlockEntityMolangValue` 写，值由服务端按容器读数算好下发。

实体几何、渲染控制器、动画与图集由 `scripts/gen_slot_models.py` 生成，
**本文件是它与运行时共用的那份规则**：设备表、变量名、取值、朝向角。

## 变量取值

| 值 | 含义 | 显示 |
| --- | --- | --- |
| `0` | 空槽 | 什么都不画 |
| `1` | 有东西但认不出型号（例如载体记录缺失的孤儿介质） | 默认模块 |
| `2 + i` | 该类物品表里第 `i` 个型号 | 有专属模型就画专属的，否则画默认模块 |

「该类物品表」是 `DefinitionSet.item_mediums`（硬盘）或 `item_memories`（内存条），
顺序即定义表顺序。生成器与运行时读的是同一份，因此**加型号不用改这里**；
定义表改了顺序而没重跑生成器，`test_slot_models` 会红。

**只显示「设备认得的」那些。** 驱动器里叠放、重复、载体读不出的盘，
内存槽里不是内存条的东西，都不进读数，因而显示为空槽——显示与网络
实际在用的内容一致，而不是与容器里的实物一致。

## 下发通道

- C2S `endernet:slot_display_request`：客户端的方块实体外观加载好了
  （`ModBlockEntityLoadedClientEvent`），要这台设备的当前读数。
- S2C `endernet:slot_display`：一台设备的读数。服务端在读数变化时**广播**，
  回答请求时**单发**。客户端只对自己已加载的位置生效。

无会话、无身份：读数本来就是任何看得见这台方块的人都看得见的东西。

## 光缆面板（阶段 D，`.claude/13` §7、12 §3.3）

能挂面板的两种光缆（玻璃、普通）走**同一条通道、同一套取值**，种类是 `PANEL`：

- 方块实体外观是 `cable_shapes.PANEL_ENTITY_ID`，「槽」是六个面，顺序 = `FACING_NAMES`；
- 变量是 `variable.p<面序号>`（`variable_of`），不是 `variable.s<槽号>`；没有朝向角
  （面板贴的是世界方位，`has_facing` 为假，客户端不写 `facing_yaw`）；
- 取值照上表：`0` 这一面没有面板，`2 + i` = `cable_shapes.PANEL_SCREENS` 第 `i` 种（四种终端在前、
  P2P 网络隧道在后；`model_items` 给的就是 `PANEL_PART_IDS`，与 `gen_cable_models.py` 的骨骼同源）；
- 面板离线（2026-11-13，设备状态不在线）时取值再加 `OFFLINE_OFFSET`，画那一种的离线屏幕
  （颜色照作者终端的离线图：彩色换成同亮度的灰）。

读数来自宿主光缆记录的 `config["parts"]`（经 `DeviceCatalog.parts_of`），服务端在
面板增减、方块实体重读时广播，回答请求时单发；一面都没挂的光缆不回答（外观初值就是 0）。
"""

from ..cable_shapes import PANEL_ENTITY_ID, PANEL_PART_IDS
from ..definitions import CABLES, MEMORY_SLOT_COUNT, PART_HOLDERS, STORAGE_DRIVER_SLOT_COUNT
from ..identity import FACING_NAMES, NodeKey
from ..protocol import _require_fields

#: 模块种类
DISK = "disk"
MEMORY = "memory"
#: 光缆面板（阶段 D）：六个面各一块
PANEL = "panel"

#: 设备 -> (模块种类, 方块实体外观的实体标识)。生成器与 `gen_blocks.py` 也读这张表。
DISPLAY_DEVICES = {
    "endernet:storage_driver": (DISK, "endernet:storage_driver_modules"),
    "endernet:memory_slot": (MEMORY, "endernet:memory_slot_modules"),
}

#: 显示面板的方块（能挂面板的光缆与面板底座）-> (PANEL, 方块实体外观)。**与 `DISPLAY_DEVICES`
#: 分开**：那张表是 `gen_slot_models.py` 的输入（槽位模块的几何体、动画），面板外观由
#: `gen_cable_models.py` 生成。面板底座的外观全靠这个实体（2026-11-10）。
PANEL_DEVICES = dict(
    (definition.id, (PANEL, PANEL_ENTITY_ID))
    for definition in CABLES + PART_HOLDERS
    if definition.accepts_parts
)

#: 变量取值，见模块 docstring
EMPTY = 0
UNKNOWN = 1
FIRST_MODEL = 2
#: 面板离线时取值加的数：`UNKNOWN + OFFLINE_OFFSET` 是离线的默认面板，`FIRST_MODEL + i +
#: OFFLINE_OFFSET` 是第 i 种的离线屏幕。比任何在线取值都大，种类再多也不重叠。
OFFLINE_OFFSET = 16

#: 驱动器盘片指示灯异常状态（参考 AE2 CellState）：
#: 0 正常（天蓝）、1 将满（黄：种类上限已满或不足 1 单位物）、2 已满（红：容量耗尽或不可交易）。
DISK_STATE_NORMAL = 0
DISK_STATE_WARN = 1
DISK_STATE_FULL = 2
DISK_STATES = (DISK_STATE_NORMAL, DISK_STATE_WARN, DISK_STATE_FULL)
DISK_STATE_SUFFIXES = {
    DISK_STATE_NORMAL: "",
    DISK_STATE_WARN: "_warn",
    DISK_STATE_FULL: "_full",
}
#: 每个盘片状态占用的 Molang 取值区间宽度。
#: 必须满足 `FIRST_MODEL + len(item_mediums) <= DISK_STATE_STRIDE`（当前 2 + 17 = 19 <= 64）。
DISK_STATE_STRIDE = 64

#: 朝向角变量。实体整体按它绕 Y 轴转（动画 `animation.endernet.slot_modules.facing`）。
FACING_VARIABLE = "variable.facing_yaw"

#: 朝向 -> 角度。方块用 `minecraft:transformation` 绕 Y 轴旋转，实体用动画骨骼
#: `rotation: [0, variable.facing_yaw, 0]` 旋转；2026-12-13 真机实测确认两者的
#: Y 轴正负号相反（`west` 方块为 +90° 而实体骨骼须为 -90°，否则盘片会被转到背面
#: 机身内被背板挡住），因此 `east` / `west` 与 `scripts/gen_blocks.py` 的
#: `FACING_ROTATIONS` 互为相反数，`north` / `south` 保持同值。
FACING_YAW = {
    "north": 0,
    "south": 180,
    "east": 90,
    "west": -90,
}

SLOT_DISPLAY_REQUEST = "endernet:slot_display_request"
SLOT_DISPLAY_UPDATE = "endernet:slot_display"

REQUEST_FIELDS = ("pos", "dimension")
BATCH_REQUEST_FIELDS = ("requests",)
UPDATE_FIELDS = ("pos", "dimension", "facing", "slots")
BATCH_UPDATE_FIELDS = ("updates",)
#: 单次批量外观请求允许携带的坐标上限（防恶意超大包，客户端调度池也会按此分批）。
MAX_BATCH_REQUEST_SIZE = 128


def slot_variable(slot):
    # type: (int) -> str
    """第 `slot` 个槽的 molang 变量名。"""
    return "variable.s%d" % (slot,)


def kind_of(device_id):
    # type: (str) -> str
    """设备的模块种类；不显示槽位模块（也不显示面板）的设备返回 None。"""
    spec = DISPLAY_DEVICES.get(device_id) or PANEL_DEVICES.get(device_id)
    return spec[0] if spec is not None else None


def slot_count(kind):
    # type: (str) -> int
    """这一种设备显示几个槽。与方块容器格数读同一条定义值；面板是六个面。"""
    if kind == PANEL:
        return len(FACING_NAMES)
    value = STORAGE_DRIVER_SLOT_COUNT.value if kind == DISK else MEMORY_SLOT_COUNT.value
    return int(value)


def variable_of(kind, slot):
    # type: (str, int) -> str
    """第 `slot` 个槽的 molang 变量名：面板是 `variable.p<面序号>`，其余是 `slot_variable`。"""
    if kind == PANEL:
        return "variable.p%d" % (slot,)
    return slot_variable(slot)


def has_facing(kind):
    # type: (str) -> bool
    """这一种外观要不要写朝向角。面板贴的是世界方位，不转。"""
    return kind != PANEL


def model_items(definitions, kind):
    # type: (object, str) -> tuple
    """这一种模块对应的物品表（顺序即取值顺序）。面板是 `cable_shapes.PANEL_PART_IDS`。"""
    if kind == PANEL:
        return PANEL_PART_IDS
    if kind == DISK:
        return tuple(definitions.item_mediums)
    return tuple(definitions.item_memories)


def model_value(items, item_id):
    # type: (tuple, str) -> int
    """一个槽的变量值。`item_id` 为空 = 空槽；不在表里 = 认不出型号。"""
    if not item_id:
        return EMPTY
    if item_id in items:
        return FIRST_MODEL + items.index(item_id)
    return UNKNOWN


def disk_slot_value(items, item_id, state=DISK_STATE_NORMAL, allow_unknown=False):
    # type: (tuple, str, int, bool) -> int
    """把盘片型号与指示灯异常状态编进单个槽位变量值。

    `item_id` 为空且 `allow_unknown` 为假时返回 `EMPTY`（空槽）；
    `allow_unknown` 为真且 `item_id` 为空时按 `UNKNOWN` 处理（载体记录缺失的孤儿盘）。
    `state == DISK_STATE_NORMAL` 时返回值与 `model_value` 完全一致。
    """
    if state not in DISK_STATE_SUFFIXES:
        raise ValueError("未知盘片状态: %r" % (state,))
    if not item_id:
        if not allow_unknown:
            return EMPTY
        base = UNKNOWN
    else:
        base = model_value(items, item_id)
    return base + state * DISK_STATE_STRIDE


def decode_disk_slot_value(value):
    # type: (int) -> tuple
    """解码驱动器槽位取值 -> `(基础型号值, 盘片状态码)`。空槽返回 `(EMPTY, DISK_STATE_NORMAL)`。"""
    value = int(value)
    if value <= EMPTY:
        return EMPTY, DISK_STATE_NORMAL
    state = value // DISK_STATE_STRIDE
    base = value % DISK_STATE_STRIDE
    return base, state


def facing_yaw(facing):
    # type: (str) -> int
    """朝向角。认不出的朝向按 north（0°）处理——宁可转错，不可不画。"""
    return FACING_YAW.get(facing, 0)


# -- 载荷 ------------------------------------------------------------------


def request_payload(node_key):
    # type: (NodeKey) -> dict
    return {"pos": list(node_key.as_tuple()), "dimension": node_key.dimension}


def batch_request_payload(node_keys):
    # type: (object) -> dict
    """编成批量请求载荷；空列表直接拒绝。"""
    items = [request_payload(node_key) for node_key in node_keys]
    if not items:
        raise ValueError("slot_display_request batch 不能为空")
    return {"requests": items}


def parse_request(data):
    # type: (dict) -> NodeKey
    """解出请求的位置。形状不对就抛（与 `parse_identity` 同一纪律）。"""
    _require_fields(data, REQUEST_FIELDS, "slot_display_request")
    return _node_key(data)


def parse_requests(data, max_batch=MAX_BATCH_REQUEST_SIZE):
    # type: (dict, int) -> tuple
    """解出单条或批量请求的坐标元组。形状不对或超出上限一律抛异常。"""
    if isinstance(data, dict) and "requests" in data:
        _require_fields(data, BATCH_REQUEST_FIELDS, "slot_display_request")
        items = data["requests"]
        if not isinstance(items, (list, tuple)):
            raise TypeError("requests 必须是列表，得到 %r" % (type(items),))
        if not items or len(items) > int(max_batch):
            raise ValueError(
                "requests 长度必须在 1..%d 之间，得到 %d" % (int(max_batch), len(items))
            )
        return tuple(parse_request(item) for item in items)
    return (parse_request(data),)


def update_payload(node_key, facing, slots):
    # type: (NodeKey, str, tuple) -> dict
    """服务端侧：编成线上字典。**唯一的编码点**。"""
    return {
        "pos": list(node_key.as_tuple()),
        "dimension": node_key.dimension,
        "facing": facing or "",
        "slots": [int(value) for value in slots],
    }


def batch_update_payload(updates):
    # type: (object) -> dict
    """服务端侧：把多条单点读数打包成一条批量下发载荷。"""
    items = list(updates)
    if not items:
        raise ValueError("slot_display batch 不能为空")
    return {"updates": items}


def parse_update(data):
    # type: (dict) -> tuple
    """客户端侧：解出 `(NodeKey, facing, slots)`。形状不对就抛。"""
    _require_fields(data, UPDATE_FIELDS, "slot_display")
    node_key = _node_key(data)
    facing = data["facing"]
    if not isinstance(facing, ("".__class__, u"".__class__)):
        raise TypeError("facing 必须是文本，得到 %r" % (facing,))
    slots = data["slots"]
    if not isinstance(slots, (list, tuple)):
        raise TypeError("slots 必须是列表，得到 %r" % (type(slots),))
    values = []
    for value in slots:
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
            raise ValueError("slots 里有非法取值 %r" % (value,))
        values.append(int(value))
    return node_key, facing, tuple(values)


def parse_updates(data):
    # type: (dict) -> tuple
    """客户端侧：解出单条或批量读数 `((NodeKey, facing, slots), ...)`。形状不对就抛。"""
    if isinstance(data, dict) and "updates" in data:
        _require_fields(data, BATCH_UPDATE_FIELDS, "slot_display")
        items = data["updates"]
        if not isinstance(items, (list, tuple)):
            raise TypeError("updates 必须是列表，得到 %r" % (type(items),))
        if not items:
            raise ValueError("updates 不能为空")
        return tuple(parse_update(item) for item in items)
    return (parse_update(data),)


def _node_key(data):
    # type: (dict) -> NodeKey
    pos = data["pos"]
    if not isinstance(pos, (list, tuple)) or len(pos) != 3:
        raise ValueError("pos 必须是三个整数，得到 %r" % (pos,))
    # 整数校验交给 NodeKey（它对 bool 与非整数一律拒绝）。
    return NodeKey(data["dimension"], pos[0], pos[1], pos[2])


# -- 事件类 ----------------------------------------------------------------


def build_event_classes(events):
    # type: (object) -> tuple
    """以 `events` 模块为基类来源，构造 `(请求, 下发)` 两个事件类。

    **一个进程里每侧只能建一份**，理由见 `common/channels/device_identity.py` 的同名函数；
    两侧适配器各自用 `shared_event_classes()` 缓存。原始字典原样带着，
    解析在收件方（那里才有坏包计数的上下文）。
    """

    class SlotDisplayRequest(events.CustomC2SEvent):
        """客户端 → 服务端：「这台设备的方块实体外观刚加载，给我它的读数」。"""

        name = SLOT_DISPLAY_REQUEST

        def __init__(self, payload=None, player_id=None):
            self.payload = payload if isinstance(payload, dict) else {}
            #: 引擎附的发送者（`__id__`）。**只认它**，不认消息体里自称的身份。
            self.player_id = player_id

        def marshal(self):
            # type: () -> dict
            return dict(self.payload)

        @classmethod
        def unmarshal(cls, data):
            payload = dict(data) if isinstance(data, dict) else {}
            player_id = payload.pop("__id__", None)
            return cls(payload, player_id)

    class SlotDisplayUpdate(events.CustomS2CEvent):
        """服务端 → 客户端：一台设备的槽位模块读数。"""

        name = SLOT_DISPLAY_UPDATE

        def __init__(self, payload=None):
            self.payload = payload if isinstance(payload, dict) else {}

        def marshal(self):
            # type: () -> dict
            return self.payload

        @classmethod
        def unmarshal(cls, data):
            return cls(data)

    return SlotDisplayRequest, SlotDisplayUpdate
