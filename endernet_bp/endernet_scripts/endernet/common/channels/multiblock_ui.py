# coding=utf-8
"""T4 多方块机器 GUI 双向通道协议（纯数据，不碰引擎，Python 2.7 兼容）。"""

ACTION = "endernet:mb_ui_action"
SNAPSHOT = "endernet:mb_ui_snapshot"

#: 蓝图 ID -> 对应推屏 UI 标识（与 `endernet_rp/ui/endernet/multiblock/*.json` 命名空间一一对应）
MULTIBLOCK_UI_SCREENS = {
    "backbone": "endernet_mb_backbone.main",
    "quantum_cluster": "endernet_mb_quantum_cluster.main",
    "nano_matrix": "endernet_mb_nano_matrix.main",
    "singularity": "endernet_mb_singularity.main",
    "entropy_reactor": "endernet_mb_entropy_reactor.main",
    "industrial_matrix": "endernet_mb_industrial_matrix.main",
    "chunk_anchor": "endernet_mb_chunk_anchor.main",
}

#: 原生 9 格容器端口方块 -> 引擎容器代理屏标识（复用原生 device_stat_bar 状态栏）
MULTIBLOCK_PORT_UI_SCREENS = {
    "endernet:mass_intake_port": "endernet_mass_intake_port.main",
    "endernet:multiblock_io_port": "endernet_multiblock_io_port.main",
}

#: 原生容器型多方块核心方块 -> 引擎容器代理屏标识（成型后由引擎直接打开标准容器屏）
MULTIBLOCK_CONTAINER_CORE_SCREENS = {
    "endernet:nano_matrix_core": "endernet_mb_nano_matrix.main",
    "endernet:industrial_matrix_core": "endernet_mb_industrial_matrix.main",
    "endernet:singularity_stabilizer_core": "endernet_mb_singularity.main",
    "endernet:entropy_reactor_core": "endernet_mb_entropy_reactor.main",
}


def core_pos_list(core_key):
    return [int(core_key.dimension), int(core_key.x), int(core_key.y), int(core_key.z)]


def build_event_classes(events):
    class MultiblockUiAction(events.CustomC2SEvent):
        name = ACTION

        def __init__(self, payload=None, player_id=None):
            self.payload = payload if isinstance(payload, dict) else {}
            self.player_id = player_id

        def marshal(self):
            return self.payload

        @classmethod
        def unmarshal(cls, data):
            payload = dict(data) if isinstance(data, dict) else {}
            return cls(payload, payload.pop("__id__", None))

    class MultiblockUiSnapshot(events.CustomS2CEvent):
        name = SNAPSHOT

        def __init__(self, payload=None):
            self.payload = payload if isinstance(payload, dict) else {}

        def marshal(self):
            return self.payload

        @classmethod
        def unmarshal(cls, data):
            return cls(data)

    return MultiblockUiAction, MultiblockUiSnapshot
