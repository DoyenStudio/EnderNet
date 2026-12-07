# coding=utf-8
"""生产机器的服务端适配：加载与 tick、容器拦截、给机器界面的快照与模式切换。

由 `ServerBootstrap` 装配（`self.production`）：引擎事件经 `ServerEventBinder` 转进来（`on_*`），
界面请求经同一本注册账（`bind_production`），停机时由 bootstrap 写盘收尾。右键开界面与设备
身份走容器屏那条路（`CONTAINER_SCREENS`），本模块不听方块使用事件。

充能器、压印机是网络设备：有没有电问注入的 `power_of(key)`，开工停工告诉 `on_state(key, working)`；
发电机给网络的 EN 由 `EnergyInputs` 经 `generator_at(key)` 取。
"""

from ...common.channels.production import build_event_classes
from ...common.identity import DeviceRef, NodeKey
from ...common.materials import MACHINE_RECIPES
from ..production.machine import GENERATOR, MACHINE_IDS, ProductionMachine
from .containers.engine import EngineItemPrimitives
from .engine_text import engine_item_data
from .events import engine_player_dimension
from .messages import engine_player_position

_EVENT_CLASSES = {}
#: 每这么多个方块实体 tick 给开着界面的玩家推一次快照。
PUSH_EVERY_TICKS = 5
#: 进度、燃烧、缓存的改动合并写盘的间隔（状态码一变也立即写）。崩服最多丢这么多刻的进度。
FLUSH_EVERY_TICKS = 20
#: 缓存命中时不读方块名；每这么多刻抽查一次，防止方块被换掉而没收到拆除事件。
CHECK_EVERY_TICKS = 100


class NativeSlots(object):
    def __init__(self, key, primitives=None):
        self.key = key
        self.primitives = primitives if primitives is not None else EngineItemPrimitives()

    def size(self):
        return int(self.primitives.container_size(self.key.dimension, self.key.as_tuple()) or 0)

    def read(self, slot):
        return self.primitives.container_item(self.key.dimension, self.key.as_tuple(), slot)

    def write(self, slot, item):
        # 机器自己记了流水账的写入，不能当成外部漏斗塞进成品格再广播一遍。
        comp = self.primitives._container_comp()
        from ...common.resources.item_codec import with_engine_empty_values
        payload = with_engine_empty_values(item)
        if payload.get("enchantData") is None:
            payload["enchantData"] = []
        if payload.get("modEnchantData") is None:
            payload["modEnchantData"] = []
        payload.setdefault("showInHand", True)
        return bool(comp.SpawnItemToContainer(
            engine_item_data(payload), slot,
            self.key.as_tuple(), self.key.dimension))


def block_entity(key):
    from ....tooldelta.api.server.block import GetBlockEntityData
    return GetBlockEntityData(key.dimension, key.as_tuple())


def event_item(event):
    value = getattr(event, "item", None)
    if isinstance(value, dict):
        return value
    return value.marshal() if value is not None else {}


def shared_event_classes(events):
    if events not in _EVENT_CLASSES:
        _EVENT_CLASSES[events] = build_event_classes(events)
    return _EVENT_CLASSES[events]


def bind_production(binder, service, events=None):
    """界面通道接进 `ServerEventBinder` 的注册账：停机时随其余监听器一并注销。"""
    import time

    if events is None:
        from ....tooldelta import events
    request, update = shared_event_classes(events)
    service.publish = lambda player, payload: update(payload).send(player)
    if getattr(service, "_clock", None) is None:
        service._clock = time.time

    def on_request(event):
        try:
            service.receive(getattr(event, "player_id", ""), getattr(event, "payload", None))
        except Exception:
            pass

    binder.register(request, on_request)


def _unknown_power(key):
    return None


def _ignore_state(key, working):
    return None


def _never_near(anchor, position):
    return False


def _no_record(key):
    return None


class ProductionService(object):
    def __init__(self, world, power_of=_unknown_power, on_state=_ignore_state, reach=_never_near,
                 record_of=_no_record, entity_of=block_entity, slots_of=NativeSlots):
        self.world = world
        self.power_of = power_of
        self.on_state = on_state
        #: `(方块中心, 玩家坐标) -> bool`，与终端会话同一条距离口径。
        self.reach = reach
        #: 位置 -> 注册表里那台设备的记录（`device_id`、`ref`）：容器事件按它认机器，
        #: 界面请求的身份按它核对。
        self.record_of = record_of
        self.entity_of = entity_of
        self.slots_of = slots_of
        self.machines = {}
        self.errors = {}
        #: 加载失败的机器：位置 -> 原因。同位置不再每 tick 重建，拆除、区块卸载、换方块时清掉。
        self.broken = {}
        self.ticks = {}
        #: 玩家 -> 他开着界面的那台机器的位置。关界面、走远、拆机时清掉。
        self.watchers = {}
        self.publish = None
        self._clock = None
        self._last_request_at = {}

    def on_player_leave(self, player_id):
        if player_id:
            self.watchers.pop(player_id, None)
            self._last_request_at.pop(player_id, None)

    # -- 加载 ----------------------------------------------------------

    def load(self, dimension, pos, expected=None):
        """取这一格的机器。`expected` 是调用方已知的方块 id（事件里的方块名或注册表记录）：
        缓存里的机器正是它就直接返回，不读方块名。"""
        key = NodeKey.from_tuple(dimension, pos)
        machine = self.machines.get(key)
        if machine is not None and expected is not None and machine.device_id == expected:
            return machine
        name = expected if expected is not None else self.world.block_name_at(key)
        if name not in MACHINE_IDS:
            self.unload(key)
            return None
        if machine is not None and machine.device_id == name:
            return machine
        if key in self.broken:
            return None
        entity = self.entity_of(key)
        if entity is None:
            return None
        try:
            machine = ProductionMachine(
                name, entity, self.slots_of(key), MACHINE_RECIPES,
                power=lambda: self.power_of(key),
                on_state=lambda working: self.on_state(key, working))
        except Exception as exc:
            self.broken[key] = "%s: %s" % (type(exc).__name__, exc)
            print("[EnderNet production] %s 加载失败：%s" % (key, self.broken[key]))
            return None
        self.machines[key] = machine
        return machine

    def unload(self, key, flush=False):
        """丢掉这一格的机器。区块卸载时先写盘（方块实体还在），拆除时不写（已经没了）。"""
        machine = self.machines.pop(key, None)
        if machine is not None:
            if flush:
                self._flush(key, machine)
            machine.alive = False
        self.ticks.pop(key, None)
        self.errors.pop(key, None)
        self.broken.pop(key, None)
        for player, watched in list(self.watchers.items()):
            if watched == key:
                del self.watchers[player]

    def generator_at(self, key):
        """`EnergyInputs` 取发电机用；不是发电机返回 None。"""
        record = self.record_of(key)
        machine = self.load(key.dimension, key.as_tuple(), record.device_id if record is not None else None)
        return machine if machine is not None and machine.device_id == GENERATOR else None

    def is_working(self, key):
        machine = self.machines.get(key)
        return bool(machine is not None and machine.working)

    # -- 引擎事件（`ServerEventBinder` 转进来）---------------------------

    def on_block_entity_tick(self, dimension, x, y, z, block_name):
        if block_name not in MACHINE_IDS:
            return
        key = NodeKey(dimension, x, y, z)
        ticks = self.ticks.get(key, 0)
        machine = self.load(dimension, (x, y, z), None if ticks % CHECK_EVERY_TICKS == 0 else block_name)
        if machine is None:
            return
        previous = machine.status
        try:
            machine.tick()
        except Exception as exc:
            # 原文只进诊断与日志，同一个错只打一次；玩家看到的是状态码查出来的「机器异常」。
            error = "%s: %s" % (type(exc).__name__, exc)
            if self.errors.get(key) != error:
                print("[EnderNet production] %s: %s" % (key, error))
            self.errors[key] = error
            machine.status = "error"
            machine.detail = error
        else:
            self.errors.pop(key, None)
        self.ticks[key] = ticks + 1
        if self.ticks[key] % FLUSH_EVERY_TICKS == 0 or machine.status != previous:
            self._flush(key, machine)
        if self.ticks[key] % PUSH_EVERY_TICKS:
            return
        for player, watched in list(self.watchers.items()):
            if watched != key:
                continue
            if not self._near(player, key):
                del self.watchers[player]
                continue
            self._push(player, key)

    def on_container(self, event, dimension, inserting, automatic):
        """放入、取出、漏斗进出：流水账没写完时先写完，再按机器规则拦。"""
        pos = (event.x, event.y, event.z)
        key = NodeKey.from_tuple(dimension, pos)
        record = self.record_of(key)
        if record is None or record.device_id not in MACHINE_IDS:
            return
        machine = self.load(dimension, pos, record.device_id)
        if machine is None:
            # 加载失败的机器：不收东西、不自动进出，但玩家能把东西拿出来。
            if key in self.broken and (inserting or automatic):
                event.cancel()
            return
        if machine.writing:
            return
        if not machine.recover():
            if inserting or automatic:
                event.cancel()
            else:
                # 取出事件取消不了：玩家手里可能已经拿着这一批的东西，作废流水账，不再重放。
                machine.abandon_journal("手动取出打断了未完成的提交")
            return
        slot = event.collectionIndex
        allowed = machine.accepts(slot, event_item(event)) if inserting else machine.removable(slot, automatic)
        if not allowed:
            event.cancel()

    def on_removed(self, dimension, x, y, z):
        self.unload(NodeKey(dimension, x, y, z))

    def on_try_destroy(self, dimension, x, y, z, block_name):
        """不拦挖掘：尽力把流水账写完一次，写不完也放行。流水账随方块实体一起消失，
        容器里的现物照常掉落，不会重放。"""
        if block_name not in MACHINE_IDS:
            return
        machine = self.load(dimension, (x, y, z), block_name)
        if machine is not None:
            try:
                machine.recover()
            except Exception:
                pass

    def on_chunk_unloaded(self, dimension, chunk_x, chunk_z):
        for key in list(self.machines):
            if key.dimension == dimension and key.x // 16 == chunk_x and key.z // 16 == chunk_z:
                self.unload(key, flush=True)

    # -- 界面请求 --------------------------------------------------------

    def receive(self, player, payload):
        """C2S：`{"action": "watch" | "mode" | "close", "device_ref": {...}, "mode": ...}`。

        身份必须是注册表里那台设备的当前代次，玩家必须在交互距离内；对不上就不回。
        `watch` 是界面打开时登记，之后每 `PUSH_EVERY_TICKS` 推一次；按一次模式按钮就切一次。
        """
        if not player or not isinstance(payload, dict):
            return
        action = payload.get("action")
        if action == "close":
            self.watchers.pop(player, None)
            return
        if action not in ("watch", "mode"):
            return
        if self._clock is not None:
            now = float(self._clock())
            prev = self._last_request_at.get(player)
            if prev is not None and (now - prev) < 0.05:
                return
            self._last_request_at[player] = now
        try:
            ref = DeviceRef.from_dict(payload.get("device_ref"))
        except (KeyError, TypeError, ValueError, AttributeError):
            return
        record = self.record_of(ref.node_key)
        if record is None or not record.ref.matches(ref) or not self._near(player, ref.node_key):
            self.watchers.pop(player, None)
            return
        machine = self.load(ref.node_key.dimension, ref.node_key.as_tuple(), record.device_id)
        if machine is None:
            return
        status = ""
        if action == "mode" and not machine.set_mode(payload.get("mode")):
            status = "mode_locked"
        self.watchers[player] = ref.node_key
        self._push(player, ref.node_key, status)

    def _near(self, player, key):
        try:
            if engine_player_dimension(player) != key.dimension:
                return False
            pos = engine_player_position(player)
            if pos is None:
                return False
            center = tuple(value + 0.5 for value in key.as_tuple())
            return bool(self.reach(center, pos))
        except Exception:
            return False

    def _push(self, player, key, status=""):
        machine = self.machines.get(key)
        if machine is None or self.publish is None:
            return
        data = machine.snapshot()
        data.update({"dimension": key.dimension, "pos": list(key.as_tuple())})
        if status:
            data["status"] = status
        self.publish(player, data)

    # -- 收尾与诊断 ------------------------------------------------------

    def _flush(self, key, machine):
        try:
            machine.flush()
        except Exception as exc:
            self.errors[key] = "%s: %s" % (type(exc).__name__, exc)

    def flush(self):
        for key, machine in list(self.machines.items()):
            self._flush(key, machine)

    def close(self):
        self.flush()
        for key in list(self.machines):
            self.unload(key)
        self.watchers.clear()

    def diagnostics(self):
        return {
            "machines": len(self.machines),
            "working": sum(1 for machine in self.machines.values() if machine.working),
            "watchers": len(self.watchers),
            "errors": dict(("%s" % (key,), error) for key, error in self.errors.items()),
            "broken": dict(("%s" % (key,), error) for key, error in self.broken.items()),
            "details": dict(("%s" % (key,), machine.detail) for key, machine in self.machines.items()
                            if machine.detail),
        }
