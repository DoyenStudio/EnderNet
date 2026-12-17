# coding=utf-8
"""引擎事件到归一化事件的绑定。本模块是**引擎边界**。

对应任务 01-05。这里负责翻译与入队；新物品口放置时先修正引擎的垂直朝向，
让生命周期读到的朝向与玩家看见的正面一致，不在这里执行搬运业务。

**事件的语义注记（都是实测后才能确认的点）：**

- `BlockRemoveServerEvent` 必须先经 `AddBlocksToBlockRemoveListener` 白名单，
  否则引擎不会派发。启动时由 `register_remove_whitelist` 统一登记。
- `ServerPlayerTryDestroyBlockEvent` 是**破坏前**事件，可取消；
  `DestroyBlockEvent` 是**破坏后**事件。前者绝不能当作「已拆除」。
- `ServerPlaceBlockEntityEvent` 与 `EntityPlaceBlockAfterServerEvent`
  对同一次放置可能都触发。队列按位置合并，注册表再加一道幂等，
  两道都过不去才会重复建实例。
- `ChunkAcquireDiscardedServerEvent` 的文档明确说触发时实体已无法查询，
  只能用于资源回收，因此这里**只**用来做区块卸载标记。
"""

from ...common.definitions import (
    CONFIG_CARD_ID,
    CONTAINER_SCREENS,
    ENERGY_INPUT_ID,
    INFO_SCREENS,
    PASSIVE_FLUID_PORT_ID,
    REMOTE_MODEM_IDS,
    SIX_WAY_ITEM_PORTS,
    TEMPLATE_PORT_ID,
    TERMINAL_OPEN_LIMIT_SECONDS,
    TERMINAL_SCREENS,
    WIRELESS_TERMINAL_IDS,
    WRENCH_ID,
)
from ...common.channels import identity_payload
from ...common.channels.multiblock_ui import (
    MULTIBLOCK_CONTAINER_CORE_SCREENS,
    MULTIBLOCK_PORT_UI_SCREENS,
)
from ...common.rate_limit import PlayerRateLimiter
from ...common.identity import ChunkKey, NodeKey
from ...common.multiblock_palette import ALL_MONITORED_BLOCK_IDS, CORE_BLOCK_IDS
from ...common.resources import normalize_engine_item
from .channels import send_device_identity
from .multiblock import (
    accepts_multiblock_container_put,
    drop_industrial_matrix_overflow_items,
    drop_nano_matrix_overflow_items,
    handle_core_right_click,
)
from ..interaction import BlockUse, Openers, OpenTarget, UseGuard
from ..runtime import EventKind, NormalizedEvent, WakeSet

#: 服务端再拦一道原版物品使用的规则名（`UseGuard`）：手持物品右键会开界面的东西
GUARD_OPEN = "open"
#: 右键开界面的入口名（`Openers`）：整方块终端
OPENER_TERMINAL = "terminal"


def engine_player_dimension(player_id):
    # type: (str) -> int
    """玩家维度的**引擎实现**。

    导入留在函数体内：`tooldelta.api.server` 在模块级依赖
    `mod.server.extraServerApi`，顶层导入会让整条离线链路失效。

    **它可以被注入替换**（`ServerEventBinder(player_dimension=...)`），
    理由与 `event_api` 完全一样：自定义容器的两条玩家事件不带维度，
    而「插槽拒收」这条业务规则正挂在那条路径上——不注入的话，
    这条规则**在离线测试里根本走不到**，只能进游戏试。
    """
    from ....tooldelta.api.server import GetPlayerDimensionId

    return int(GetPlayerDimensionId(player_id))


def _item_name(item):
    # type: (object) -> str
    """容器事件里那件物品的标识；读不出返回空串。

    实际配方模式由样板领域层读取物品编码判定。
    """
    if isinstance(item, dict):
        return item.get("newItemName") or item.get("itemName", "")
    name = getattr(item, "newItemName", None)
    return name if name else ""


def _item_data(item):
    # type: (object) -> object
    """保留 ToolDelta Item 的完整编码，供样板槽校验模式。"""
    if isinstance(item, dict):
        return item
    marshal = getattr(item, "marshal", None)
    if callable(marshal):
        return marshal()
    return {"userData": getattr(item, "userData", None)}


class ToolDeltaEventApi(object):
    """tooldelta 事件 API 的薄封装。

    **引擎边界**：只有这里 import `tooldelta.events`。

    新版 tooldelta 改用 `EventBus` 实例管理事件：模块级的 `serverapi`
    已经没有 `ListenEvent` / `RemoveEventListener` 这两个属性，
    注册与注销变成总线实例上的方法。

    **本模组统一使用 `GetMCServerEventBus()`，原版事件与自定义事件都走它。**

    原因是注册时用的是
    `event.GetNamespace() or self.namespace` 与
    `event.GetSystemName() or self.system_name`——**事件类自带的命名空间优先**，
    总线自身的只在事件没有时作回退。自定义事件（`CustomC2SEvent` 之类）
    的 `GetNamespace()` / `GetSystemName()` 返回本模组的名字，
    所以挂在 MC 总线上同样注册到正确的位置。
    结论：`GetModServerEventBus()` 那一支对本项目是多余的，新代码不要用它——
    单一总线少一个「这个事件该挂哪条」的判断，也就少一处会挂错的地方。

    抽成对象是为了让 `ServerEventBinder` 可以注入替身——
    注册与注销必须能脱离引擎验证，否则「stop 之后回调还在不在」
    就只能靠进游戏试，而这正是出过问题的地方。
    """

    # 这里**不再单列一份类名清单**：下面 `__init__` 里的显式赋值就是
    # 唯一事实来源，离线测试直接从这段代码里读（见
    # `endernet_tests/testsupport.py` 的 `declared_event_class_names`）。
    # 单列一份清单会多一处需要同步的地方，而它在运行时毫无用处。
    #
    # 声明了就必须在 `bind()` 里真的注册——反向检查
    # （`test_import_boundaries.py` 的 `test_declared_classes_are_all_used`）
    # 会立刻发现「声明了没用」，不必等到真机。

    def __init__(self):
        from ....tooldelta import events as events_module
        from ....tooldelta.events.event_bus import GetMCServerEventBus

        #: 引擎事件总线。它内部依赖 `tooldelta.internal.GetServer()`，
        #: 因此必须在服务端系统初始化之后取——`bind()` 只在
        #: `OnServerInited` 之后被调用，这里是安全的。
        self._bus = GetMCServerEventBus()

        self.EntityPlaceBlockAfterServerEvent = (
            events_module.EntityPlaceBlockAfterServerEvent
        )
        self.ServerPlaceBlockEntityEvent = events_module.ServerPlaceBlockEntityEvent
        self.BlockRemoveServerEvent = events_module.BlockRemoveServerEvent
        self.ServerPlayerTryDestroyBlockEvent = (
            events_module.ServerPlayerTryDestroyBlockEvent
        )
        self.BlockNeighborChangedServerEvent = (
            events_module.BlockNeighborChangedServerEvent
        )
        self.ChunkLoadedServerEvent = events_module.ChunkLoadedServerEvent
        self.ChunkAcquireDiscardedServerEvent = (
            events_module.ChunkAcquireDiscardedServerEvent
        )
        self.OnScriptTickServer = events_module.OnScriptTickServer
        self.OnSimTickServerEvent = events_module.OnSimTickServerEvent
        self.DestroyBlockEvent = events_module.DestroyBlockEvent
        # 设备级 tick（任务 04-02 的唤醒信号）。**它在游戏里本来就会触发**：
        # `scripts/gen_blocks.py` 的 TICKING 让两类控制器、装配仓、并行处理器
        # 与能源接入口声明了 `netease:block_entity.tick = true`，
        # `test_assets.py` 正断言这一点。
        self.ServerBlockEntityTickEvent = events_module.ServerBlockEntityTickEvent
        # 玩家右键方块（11-03 的终端打开入口；2026-11-10 起整方块终端与面板共用，
        # `server/interaction/opening.py`）。其余方块的交互都要么没有、要么有专门的
        # 容器事件（07 那四条）。
        self.ServerBlockUseEvent = events_module.ServerBlockUseEvent
        # 手持物品对方块使用（11-09）。右键开界面时取消它，否则手里的方块会
        # 被放下、物品会被用掉（做法同蔚蓝科技的 `BaseClicker`）；伪原版交互的
        # 其余拦截也在这里（`use_guard`）。
        self.ServerItemUseOnEvent = events_module.ServerItemUseOnEvent
        # 手持便携无线终端右键空气打开终端
        self.ServerItemTryUseEvent = events_module.ServerItemTryUseEvent

        # --- 容器变更（任务 07 的样板槽发现）---------------------------
        #
        # 本模组的方块容器是 `netease:block_container`（`base_block` 为
        # `netease_container`）。**玩家往里面放东西没有任何事件队列能告诉我们
        # 「放了什么」的顺序**，因此下面这几条只当**脏标记**用，实际状态由
        # `PatternStore` 重读那 9 格得出。
        #
        # 覆盖范围是**查出来的，不是猜的**：同框架（tooldelta）的另一份可用
        # 实现 `skybluetech/server/machinery/basic/register.py` 对自定义容器
        # 同时用了 `ContainerItemChangedServerEvent`（带 `@Delay(0)` 推到下一帧）
        # 与 `PlayerTryPut/RemoveCustomContainerItem*`、`ItemPush/PullOutCustom
        # Container*` —— 说明这四条对 `netease_container` 都会派发。
        # 本项目的做法比 `@Delay(0)` 更保守：标脏后由 `PatternStore.advance()`
        # 静默若干帧再读，因此不需要引入 `Delay`。
        #
        # 四条各自的覆盖范围不同，缺一条就会有「某些改法不生效」：
        # 玩家放入 / 玩家取出 / 漏斗漏入 / 漏斗漏出。
        self.PlayerTryPutCustomContainerItemServerEvent = (
            events_module.PlayerTryPutCustomContainerItemServerEvent
        )
        self.PlayerTryRemoveCustomContainerItemServerEvent = (
            events_module.PlayerTryRemoveCustomContainerItemServerEvent
        )
        self.ContainerItemChangedServerEvent = (
            events_module.ContainerItemChangedServerEvent
        )
        self.ItemPushInCustomContainerServerEvent = (
            events_module.ItemPushInCustomContainerServerEvent
        )
        self.ItemPullOutCustomContainerServerEvent = (
            events_module.ItemPullOutCustomContainerServerEvent
        )

    # 下面两个方法刻意**不写 `# type:` 注释**：它们的返回值是引擎的装饰器，
    # 而 `tooldelta` 的类型信息在本仓库无法解析。写成 `-> object` 会让
    # `@binder.listen(...)` 被判成「object 不可调用」，整片报错；
    # 交给推断反而干净。
    def listen(self, event_cls, priority=0):
        """返回注册装饰器。

        与 `ServerEvent.Listen(priority)` 等价（同样 `static=True`），
        区别只是保留总线句柄以便注销。注意 `EventBus.ListenEvent` 的
        `priority` 是**必填位置参数**，没有默认值。
        """
        if event_cls in (self.PlayerTryPutCustomContainerItemServerEvent,
                         self.ItemPushInCustomContainerServerEvent):
            from mod.server.extraServerApi import GetEngineCompFactory, GetLevelId

            GetEngineCompFactory().CreateItem(GetLevelId()).GetUserDataInEvent(event_cls.name)
        return self._bus.ListenEvent(event_cls, priority, static=True)

    def remove(self, event_cls, func, priority=0):
        self._bus.RemoveEventListener(event_cls, func, priority)
        return True


class ServerEventBinder(object):
    """把引擎监听器接到 `EventQueue` 与 `world` 适配器上。

    监听器在 `bind()` 里注册，句柄全部记下来；`unbind()` 逐一注销
    （01-01 要求模组有明确的销毁流程，不能只靠热重载）。

    **注销必须真的调用引擎的 RemoveEventListener。** 只翻一个布尔值
    不会让回调消失：监听器注册在进程级表里，同进程内 stop 再 start
    会留下旧回调，而重新 bind 创建的是新闭包，靠函数对象去重也拦不住。
    """

    def __init__(
        self,
        queue,
        world,
        registry,
        definitions,
        clock=None,
        event_api=None,
        patterns=None,
        memory_slots=None,
        drivers=None,
        player_dimension=None,
        ports=None,
        energy_inputs=None,
        template_fluids=None,
        passive_fluids=None,
        production=None,
        multiblocks=None,
        open_multiblock_ui=None,
        open_multiblock_port_ui=None,
        open_multiblock_container_ui=None,
        on_multiblock_container_changed=None,
        on_wireless_terminal_use=None,
        on_remote_modem_inspect=None,
    ):
        self.queue = queue
        self.world = world
        self.registry = registry
        self.definitions = definitions
        self.clock = clock
        #: 容器变更的接收方（样板层）。**鸭子类型，只要求两个方法**：
        #:
        #: - `mark_dirty(node_key)` —— 这个位置的容器变了，稍后重读；
        #: - `accepts_put(device_id, item_name)` —— 这件东西该不该放进去。
        #:
        #: 做成鸭子类型而不是直接依赖 `PatternStore`：适配器是引擎边界，
        #: 它不该知道什么是样板。判定规则留在领域层，这里只负责把
        #: 引擎给的位置与物品名翻译过去。**可以为 None**（不接样板层的装配）。
        self.patterns = patterns
        #: 容器变更的另一个接收方（内存槽，2026-10-03）。**与 `patterns`
        #: 同一份鸭子契约**（`mark_dirty` / `accepts_put`），因此这里不需要
        #: 再写一遍翻译逻辑——两个 store 各自对不属于自己的位置返回 False /
        #: 对自己不认识的设备一律放行，谁都不会越界。
        #:
        #: **为什么不是一个接收方列表**：这两种设备是并列的两类，而不是
        #: 「同一个东西的两个实现」；写成列表的话，将来第三个消费者出现时
        #: 没人说得清列表里谁负责哪一段。
        self.memory_slots = memory_slots
        #: 容器变更的第三个接收方（存储驱动器，2026-10-04）。**同一份鸭子契约**。
        #: 驱动器那 10 格是介质物品的**唯一权威**，给它标脏就是「这个位置的
        #: 槽位读数过期了」；`accepts_put` 则保证非介质物品进不去。
        self.drivers = drivers
        self.ports = ports
        self.energy_inputs = energy_inputs
        self.template_fluids = template_fluids
        self.passive_fluids = passive_fluids
        #: 生产机器（`adapters/production.ProductionService`）。方块实体 tick、容器四事件、拆除、
        #: 尝试拆除、区块卸载各转一行给它；为 None 时什么都不转。
        self.production = production
        #: T4 多方块管理器（`server/multiblock/manager.MultiblockManager`）。放置、拆除、
        #: 区块加载/卸载与右键核心方块转发至此；为 None 时什么都不转。
        self.multiblocks = multiblocks
        self.open_multiblock_ui = open_multiblock_ui
        self.open_multiblock_port_ui = open_multiblock_port_ui
        self.open_multiblock_container_ui = open_multiblock_container_ui
        self.on_multiblock_container_changed = on_multiblock_container_changed
        self.on_wireless_terminal_use = on_wireless_terminal_use
        self.on_remote_modem_inspect = on_remote_modem_inspect
        #: 玩家维度解析。默认是引擎实现；注入替身即可在离线测试里走通
        #: 「自定义容器事件没有维度」那条路径——而插槽拒收正挂在它上面。
        self.player_dimension = (
            player_dimension
            if player_dimension is not None
            else engine_player_dimension
        )
        #: 引擎事件 API。None 表示首次 bind 时惰性构造真实实现。
        self.event_api = event_api
        self._bound = False
        #: 方块实体 tick 的唤醒信号。**不进 `EventQueue`**，理由见 `WakeSet`。
        self.wakes = WakeSet()
        #: `[(event_cls, func, priority)]`，unbind 时逐一注销
        self._registrations = []
        self.unregistered = 0
        #: 注销失败的条目（名字 + 异常文本）。非空说明有监听器没摘干净。
        self.unregister_failures = []
        #: 右键开界面的限速器（`_on_block_use`）。**按玩家记**，窗口见
        #: `TERMINAL_OPEN_LIMIT_SECONDS`。放在这里而不是模块级：一个进程装了
        #: 几套适配器就各限各的，且 `stop()` 之后不留跨会话的残留计数。
        self._open_limiter = PlayerRateLimiter(TERMINAL_OPEN_LIMIT_SECONDS)
        #: 右键开界面的入口表（`server/interaction/opening.py`）。整方块终端在这里登记；
        #: 面板由装配层经 `PanelService.register` 登记。
        self.openers = Openers()
        self.openers.add(OPENER_TERMINAL, self._terminal_claim)
        #: 服务端再拦一道原版物品使用（伪原版交互，`server/interaction/guard.py`）。「点中会开
        #: 界面的东西」这一条在这里登记，问的就是上面那张入口表；面板的两条由装配层经
        #: `PanelService.register` 登记。
        self.use_guard = UseGuard()
        self.use_guard.forbid(
            GUARD_OPEN, when=lambda use: self.openers.claim(use) is not None, unless_sneaking=True)
        self.counts = {}

    # -- 注册 ----------------------------------------------------------

    def require_api(self):
        # type: () -> ToolDeltaEventApi
        if self.event_api is None:
            self.event_api = ToolDeltaEventApi()
        return self.event_api

    # 这三个方法刻意**不写 `# type:` 注释**。它们的参数与返回值都是
    # 「引擎事件类」与「回调函数」，而 tooldelta 的类型在本仓库解析不出来；
    # 一旦写成 `-> object`，`@binder.listen(api.X)` 会被判成
    # 「object 不可调用」，IDE 里整片报错。交给推断反而干净。
    def _remember(self, event_cls, func, priority):
        """实际注册并记下句柄，供 `listen` 与 `register` 共用。"""
        self.require_api().listen(event_cls, priority)(func)
        self._registrations.append((event_cls, func, priority))
        return func

    def listen(self, event_cls, priority=0):
        """返回注册装饰器：`@binder.listen(api.XxxEvent)`。

        **与 `register` 分开是有意的。** 合成一个「给了 func 就注册、
        没给就返回装饰器」的函数，静态分析只能推成一个宽泛的返回类型，
        装饰器位置就会报错。拆开后两边的签名各自清楚。
        """
        return lambda func: self._remember(event_cls, func, priority)

    def register(self, event_cls, func, priority=0):
        """直接注册一个监听器（不走装饰器语法时用）。"""
        return self._remember(event_cls, func, priority)

    def registered_count(self):
        # type: () -> int
        return len(self._registrations)

    # -- 计数（诊断用：能看出哪类事件真的在触发）------------------------

    def _count(self, kind):
        self.counts[kind] = self.counts.get(kind, 0) + 1

    def _tick(self):
        # 权威时钟由调度器掌握；这里只记录入队时刻，不做频率假设。
        if self.clock is None:
            return 0
        return self.clock.current_tick()

    # -- 绑定 ----------------------------------------------------------

    def register_remove_whitelist(self):
        """把全部本模组方块（整方块设备、三种光缆与面板底座）加入移除事件白名单。启动时必须
        调用一次。

        光缆与面板底座不在 `devices` 那张表里（`definitions.cables` / `part_holders`），漏了
        它们拆光缆就无感——邻格的连接臂会一直指着空气，挖掉底座面板也不会掉。
        """
        self.world.register_block_remove_listener(
            set(self.definitions.devices.keys())
            | set(self.definitions.cables.keys())
            | set(self.definitions.part_holders.keys())
            | set(self.definitions.multiblock_ports.keys())
            | set(ALL_MONITORED_BLOCK_IDS)
        )

    def bind(self):
        # type: () -> None
        if self._bound:
            return
        api = self.require_api()

        @self.listen(api.EntityPlaceBlockAfterServerEvent)
        def on_place_after(event):
            if event.fullName in SIX_WAY_ITEM_PORTS:
                self.world.face_placed_item_port(
                    NodeKey(event.dimensionId, event.x, event.y, event.z), event.entityId)
            self._on_place(event.dimensionId, event.x, event.y, event.z, event.fullName,
                           "entity_place_after")

        @self.listen(api.ServerPlaceBlockEntityEvent)
        def on_place_block_entity(event):
            self._on_place(event.dimension, event.posX, event.posY, event.posZ,
                           event.blockName, "block_entity_placed")

        @self.listen(api.BlockRemoveServerEvent)
        def on_remove(event):
            self._on_remove(event.dimension, event.x, event.y, event.z, event.fullName)

        @self.listen(api.ServerPlayerTryDestroyBlockEvent)
        def on_try_destroy(event):
            self._on_try_destroy(event.dimensionId, event.x, event.y, event.z,
                                 event.fullName)

        @self.listen(api.BlockNeighborChangedServerEvent)
        def on_neighbor(event):
            self._on_neighbor(event.dimensionId, event.posX, event.posY, event.posZ,
                              event.neighborPosX, event.neighborPosY,
                              event.neighborPosZ, event.toBlockName,
                              getattr(event, "fromBlockName", None))

        @self.listen(api.ChunkLoadedServerEvent)
        def on_chunk_loaded(event):
            self._on_chunk_loaded(event.dimension, event.chunkPosX, event.chunkPosZ,
                                  event.blockEntities)

        @self.listen(api.ChunkAcquireDiscardedServerEvent)
        def on_chunk_discarded(event):
            self._on_chunk_unloaded(event.dimension, event.chunkPosX, event.chunkPosZ)

        @self.listen(api.OnScriptTickServer)
        def on_script_tick(_):
            self._on_tick(EventKind.SCRIPT_TICK)

        @self.listen(api.OnSimTickServerEvent)
        def on_sim_tick(_):
            self._on_tick(EventKind.SIM_TICK)

        @self.listen(api.DestroyBlockEvent)
        def on_destroyed(_):
            # 破坏后事件：仅用于诊断。实际注销走 BlockRemoveServerEvent，
            # 避免两条路径各注销一次。
            self._count("destroy_after")

        @self.listen(api.ServerBlockEntityTickEvent)
        def on_block_entity_tick(event):
            self._on_block_entity_tick(event.dimension, event.posX, event.posY,
                                       event.posZ, event.blockName)

        # --- 右键开界面（11-03）与伪原版交互的服务端拦截 ---------------------

        @self.listen(api.ServerBlockUseEvent)
        def on_block_use(event):
            self._on_block_use(event)

        @self.listen(api.ServerItemUseOnEvent)
        def on_item_use_on(event):
            self._on_item_use_on(event)

        @self.listen(api.ServerItemTryUseEvent)
        def on_item_try_use(event):
            self._on_item_try_use(event)

        # --- 容器变更（07）--------------------------------------------
        # 四条都只做一件事：**把位置标脏**。顺序不定、一条动作可能派发多条，
        # 因此这里一条都不拿来推断状态（见 `ToolDeltaEventApi.__init__` 的说明）。

        @self.listen(api.ContainerItemChangedServerEvent)
        def on_container_changed(event):
            self._count("container_changed")
            self._mark_container_dirty(event.dimensionId, event.pos)

        @self.listen(api.PlayerTryPutCustomContainerItemServerEvent)
        def on_custom_put(event):
            self._count("custom_container_put")
            if self.production is not None:
                self.production.on_container(event, self._player_dimension(event.playerId), True, False)
            self._on_custom_put(event)

        @self.listen(api.PlayerTryRemoveCustomContainerItemServerEvent)
        def on_custom_remove(event):
            # **取出永远不拦。** 拒收只针对「不该进来的东西」；
            # 连拿都拿不出来会让玩家对着一块卡住的方块无计可施。
            self._count("custom_container_remove")
            if self.production is not None:
                self.production.on_container(event, self._player_dimension(event.playerId), False, False)
            self._flush_transcriber_display(self._player_dimension(event.playerId), event.x, event.y, event.z)
            self._mark_container_dirty(
                self._player_dimension(event.playerId),
                (event.x, event.y, event.z),
            )

        @self.listen(api.ItemPushInCustomContainerServerEvent)
        def on_hopper_in(event):
            # **漏斗是第二条放入路径，拒收规则必须同样生效。**
            # 少了这一条，一台对着样板接口的漏斗能把任意物品塞进那 9 格
            # ——`blocks.md` 明写它们「专用于存放工厂样板」，而
            # 14 的验收表要求「样板槽拒收普通原料」。
            # 被动接口不受影响：`accepts_put` 对非提供者一律放行，
            # 而那正是 06「外部物流往本地缓冲里塞东西」的通道。
            self._count("custom_container_push_in")
            if self.production is not None:
                self.production.on_container(event, event.dimension, True, True)
            if self.multiblocks is not None:
                mb_key = NodeKey(event.dimension, event.x, event.y, event.z)
                mb = self.multiblocks.machine_at(mb_key)
                if mb is not None and getattr(mb, "blueprint_id", "") in ("nano_matrix", "industrial_matrix"):
                    # 分页样板矩阵核心禁止漏斗自动写入，防止翻页竞态或非预期覆写。
                    event.cancel()
                    self._count("multiblock_hopper_rejected")
                    return
            if not self._container_stores() and self.ports is None and self.multiblocks is None:
                return
            # `getattr` 而不是直接取：引擎回调里抛异常会一路回到引擎，
            # 而这里离 bootstrap 的兜底很远。字段缺失时按「读不出物品名」
            # 处理（`_item_name` 返回空串，于是只标脏、不拦）。
            self._veto_or_mark(
                NodeKey(event.dimension, event.x, event.y, event.z),
                getattr(event, "item", None),
                event,
            )

        @self.listen(api.ItemPullOutCustomContainerServerEvent)
        def on_hopper_out(event):
            # 漏出同样是「取出」，但分页多方块样板核心须拦住漏斗偷抽当前页样板。
            self._count("custom_container_pull_out")
            if self.production is not None:
                self.production.on_container(event, event.dimension, False, True)
            if self.multiblocks is not None:
                mb_key = NodeKey(event.dimension, event.x, event.y, event.z)
                mb = self.multiblocks.machine_at(mb_key)
                if mb is not None and getattr(mb, "blueprint_id", "") in ("nano_matrix", "industrial_matrix"):
                    event.cancel()
                    self._count("multiblock_hopper_rejected")
                    return
            self._flush_transcriber_display(event.dimension, event.x, event.y, event.z)
            self._mark_container_dirty(
                event.dimension, (event.x, event.y, event.z),
                getattr(event, "collectionIndex", None),
            )

        self._bound = True

    def unbind(self):
        # type: () -> int
        """显式销毁：逐一注销已注册的监听器，返回成功注销的数量。

        这样同进程内 stop 再 start 才不会留下旧回调。

        单个注销失败**不中断其余**：引擎可能已经自行清理过该监听器，
        或者它压根没注册成功。但失败会被记进 `unregister_failures`，
        **不是静默吞掉**——「注销没生效」的表现是热重载后回调翻倍，
        那种症状极难定位，必须留下痕迹。
        """
        api = self.event_api
        removed = 0
        failures = []
        if api is not None:
            for event_cls, func, priority in self._registrations:
                try:
                    if api.remove(event_cls, func, priority):
                        removed += 1
                except Exception as exc:  # noqa: BLE001
                    # 引擎可能抛什么类型无从预判（tooldelta 的
                    # `_dyn_unlisten` 在监听器不在表里时会 `list.remove` 抛
                    # ValueError）。这里按名字逐条记录，便于对照。
                    failures.append(
                        "%s: %s" % (getattr(event_cls, "name", event_cls), exc)
                    )
        self._registrations = []
        self._bound = False
        self.unregistered += removed
        self.unregister_failures.extend(failures)
        return removed

    def is_bound(self):
        return self._bound

    # -- 翻译 ----------------------------------------------------------

    def _is_ours(self, block_name):
        return bool(block_name) and self.definitions.has(block_name)

    def _on_place(self, dimension, x, y, z, block_name, source):
        self._count("place")
        if self.multiblocks is not None:
            self.multiblocks.on_block_placed(dimension, (x, y, z), block_name)
        if not self._is_ours(block_name):
            return
        # 朝向不在这里读：补查路径（区块加载）也需要同一个朝向，
        # 两处各读一次迟早会漏掉一边。统一由生命周期解析。
        self.queue.push(
            NormalizedEvent.place(NodeKey(dimension, x, y, z), block_name,
                                  tick=self._tick(), source=source)
        )

    def _on_remove(self, dimension, x, y, z, block_name):
        self._count("remove")
        if self.multiblocks is not None:
            if block_name in ("endernet:nano_matrix_core", "endernet:industrial_matrix_core"):
                mb = self.multiblocks.machine_at(NodeKey(dimension, x, y, z))
                if mb is not None and hasattr(mb, "overflow_items_for_drop"):
                    if block_name == "endernet:industrial_matrix_core":
                        drop_industrial_matrix_overflow_items(mb)
                    else:
                        drop_nano_matrix_overflow_items(mb)
            self.multiblocks.on_block_removed(dimension, (x, y, z), block_name)
        if block_name == ENERGY_INPUT_ID and self.energy_inputs is not None:
            self.energy_inputs.unload(NodeKey(dimension, x, y, z))
        if block_name == TEMPLATE_PORT_ID and self.template_fluids is not None:
            self.template_fluids.unload(NodeKey(dimension, x, y, z))
        if block_name == PASSIVE_FLUID_PORT_ID and self.passive_fluids is not None:
            self.passive_fluids.unload(NodeKey(dimension, x, y, z))
        if self.production is not None:
            self.production.on_removed(dimension, x, y, z)
        if not self._is_ours(block_name):
            return
        self.queue.push(
            NormalizedEvent.remove(NodeKey(dimension, x, y, z), block_name,
                                   tick=self._tick(), source="block_remove")
        )

    def _flush_transcriber_display(self, dimension, x, y, z):
        if dimension is None or self.drivers is None:
            return
        key = NodeKey(dimension, x, y, z)
        record = self.registry.get(key)
        if record is not None and record.device_id in ("endernet:transcriber", "endernet:storage_transfer"):
            self.drivers.advance_display(budget=8, node_key=key, force=True)

    def _on_try_destroy(self, dimension, x, y, z, block_name):
        self._flush_transcriber_display(dimension, x, y, z)
        self._count("try_destroy")
        if self.production is not None:
            self.production.on_try_destroy(dimension, x, y, z, block_name)
        if not self._is_ours(block_name):
            return
        # 只是「尝试」，方块还在：交给生命周期发一条待裁决的变化。
        self.queue.push(
            NormalizedEvent(
                EventKind.TRY_DESTROY,
                tick=self._tick(),
                data={"node_key": NodeKey(dimension, x, y, z), "device_id": block_name},
            )
        )

    def _on_neighbor(self, dimension, x, y, z, nx, ny, nz, to_block_name, from_block_name=None):
        self._count("neighbor")
        if from_block_name is not None and from_block_name == to_block_name:
            # 邻格还是那个方块、只改了状态（光缆写 `endernet:side_<面>` 本身就会触发邻居
            # 事件，照蔚蓝过滤）。连接只看方块是谁，状态变化不改拓扑；放行的话每写一格
            # 光缆都会把六个邻居标脏重建一遍。
            self._count("neighbor_same_block")
            return
        node_key = NodeKey(dimension, x, y, z)
        neighbor_key = NodeKey(dimension, nx, ny, nz)
        if not (self.registry.matches_key(node_key) or self.registry.matches_key(neighbor_key)):
            return
        self.queue.push(
            NormalizedEvent.neighbor_changed(node_key, neighbor_key,
                                             to_device_id=to_block_name,
                                             tick=self._tick())
        )

    def _on_chunk_loaded(self, dimension, chunk_x, chunk_z, block_entities):
        self._count("chunk_loaded")
        if self.multiblocks is not None:
            self.multiblocks.on_chunk_loaded(dimension, chunk_x, chunk_z, block_entities)
        chunk_key = ChunkKey(dimension, chunk_x, chunk_z)
        entries = [
            entry for entry in (block_entities or ())
            if self._is_ours(entry.get("blockName"))
        ]
        self.world.note_chunk_loaded(chunk_key, entries)
        self.queue.push(
            NormalizedEvent.chunk_loaded(chunk_key, entries, tick=self._tick())
        )

    def _on_chunk_unloaded(self, dimension, chunk_x, chunk_z):
        self._count("chunk_unloaded")
        if self.multiblocks is not None:
            self.multiblocks.on_chunk_unloaded(dimension, chunk_x, chunk_z)
        chunk_key = ChunkKey(dimension, chunk_x, chunk_z)
        if self.energy_inputs is not None:
            self.energy_inputs.unload_chunk(chunk_key)
        if self.template_fluids is not None:
            self.template_fluids.unload_chunk(chunk_key)
        if self.passive_fluids is not None:
            self.passive_fluids.unload_chunk(chunk_key)
        if self.production is not None:
            self.production.on_chunk_unloaded(dimension, chunk_x, chunk_z)
        self.world.note_chunk_unloaded(chunk_key)
        self.queue.push(NormalizedEvent.chunk_unloaded(chunk_key, tick=self._tick()))

    def _on_tick(self, kind):
        # 计数只走 `counts` 一份（见 `pulse_counts`）。时钟只由 `drive_once()`
        # 推进，与这里无关。
        self._count(kind)
        self.queue.push(NormalizedEvent(kind, tick=self._tick()))

    # -- 容器变更（07）------------------------------------------------
    #
    # 这一组只做两件事：**把位置标脏**，以及**把不该在这里的东西挡回去**。
    # 一条都不拿来推断状态——ModAPI 明说容器内移动、合堆、分堆会「分多次
    # 事件触发并且顺序不定」，且放入事件只在**目标槽位为空**时触发。
    # 真正发生了什么，由 `PatternStore` 重读那 9 格回答。

    def _player_dimension(self, player_id):
        # type: (str) -> object
        """玩家所在的维度。**自定义容器的两条玩家事件不带维度**，只能这么推。

        可靠的理由：方块容器只能在同一个维度里交互到，因此「玩家刚才在哪个
        维度」就是他刚才操作的那台容器所在的维度。拿不到（玩家已离线、
        接口异常）返回 `None`，调用方据此**放弃这一次标脏**——
        不猜一个维度：猜错会去读另一个维度同坐标的方块，而那可能是别人的设备。

        导入留在方法体内：`tooldelta.api.server` 在模块级依赖
        `mod.server.extraServerApi`，顶层导入会让整条离线链路失效。
        """
        if not player_id:
            return None
        try:
            return int(self.player_dimension(player_id))
        except Exception:
            # 引擎接口在离线替身里通常不存在。**不记 tick_error**：
            # 这是「这条信息这次拿不到」，不是缺陷。拿不到就放弃这一次
            # 标脏/拒收，**不猜一个维度**。
            return None

    def _mark_container_dirty(self, dimension, position, slot=None):
        # type: (object, object) -> bool
        """把一个容器位置标脏。维度或坐标拿不到就什么都不做。

        **逐个接收方分发**：每个 store 对不属于自己的位置返回 False，
        因此这里不需要先判断「这是谁的容器」——那判断要在领域层再做一遍，
        而两处判断迟早会分叉。
        """
        if dimension is None or position is None:
            return False
        try:
            x, y, z = position
        except (TypeError, ValueError):
            return False
        node_key = NodeKey(dimension, x, y, z)
        marked = False
        if getattr(self, "on_multiblock_container_changed", None) is not None:
            if self.on_multiblock_container_changed(node_key):
                marked = True
        stores = self._container_stores()
        for store in stores:
            if self._mark_store(store, node_key, slot):
                marked = True
        return marked

    def _mark_store(self, store, node_key, slot):
        # type: (object, NodeKey, object) -> bool
        """样板 store 按槽号过滤（原料/产物格的变化不让样板失效），其余整台标脏。"""
        if store is self.patterns:
            return store.mark_dirty(node_key, slot=slot)
        return store.mark_dirty(node_key)

    def _container_stores(self):
        # type: () -> tuple
        """接收容器变更的领域 store 们。**逐个分发**。

        每个 store 对不属于自己的位置返回 False、对自己不认识的设备一律放行，
        因此这里不需要先判断「这是谁的容器」——那判断要在领域层再做一遍，
        而两处判断迟早会分叉。
        """
        return tuple(
            store
            for store in (self.patterns, self.memory_slots, self.drivers)
            if store is not None
        )

    def _on_custom_put(self, event):
        # type: (object) -> None
        """玩家往自定义容器里放东西。

        自定义容器的两条玩家事件**都不带维度**，只能从交互的玩家推出来；
        推不出来就放弃这一次（不猜一个维度，见 `_player_dimension`）。
        """
        if not self._container_stores() and self.ports is None and self.multiblocks is None:
            return
        dimension = self._player_dimension(event.playerId)
        if dimension is None:
            return
        self._veto_or_mark(
            NodeKey(dimension, event.x, event.y, event.z),
            getattr(event, "item", None),
            event,
        )

    def _veto_or_mark(self, node_key, item, event):
        # type: (object, object, object) -> bool
        """按领域规则决定「拒收」还是「放行并标脏」。返回是否拒收。

        **两条放入路径（玩家拖入、漏斗漏入）共用这一份。** 分开写的代价是
        加一条新规则（比如将来 R09 定案后放宽适用范围）时只改了其中一处，
        而另一处照旧放行——症状是「手动放不进去、用漏斗能放进去」，
        玩家会以为那是漏洞，而它确实是。

        判定在领域层（样板口按 `pattern_provider` 能力，内存槽按
        `CATEGORY_MEMORY` 分类，驱动器按 `CATEGORY_STORAGE` 分类），这里只做
        翻译：拒收走 `event.cancel()`，放行则标脏等重读。
        **每个 store 都要问**：各自对不属于自己的设备一律放行，因此
        「谁拒了」这件事不需要在这里再判一次设备类型。
        """
        if getattr(self, "multiblocks", None) is not None:
            mb_ok = accepts_multiblock_container_put(
                self.multiblocks,
                node_key,
                getattr(event, "collectionIndex", None),
                _item_data(item),
            )
            if mb_ok is False:
                event.cancel()
                self._count("multiblock_slot_rejected")
                return True
            if mb_ok is True:
                # 放入事件在引擎真正写入槽位之前派发，不能在此同步读容器（会读到旧空槽）；
                # 真正提交后由 ContainerItemChangedServerEvent 与 drain_port_containers 同步。
                return False
        record = self.registry.get(node_key)
        if record is None:
            return False
        if self.ports is not None and not self.ports.accepts_container_put(
                node_key, getattr(event, "collectionIndex", None)):
            event.cancel()
            self._count("port_slot_rejected")
            return True
        item_name = _item_name(item)
        # **读不出物品名时仍然标脏。** 事件本身已经说明「这个容器变了」，
        # 而那与能否读出物品名无关；判不了该不该拦只是不拦而已。
        # 漏掉这一支的后果是「某些改法不进索引」，而它只在物品字典
        # 形状意外时才出现——最难复现的那一类。
        stores = (
            (self.patterns, "pattern_slot_rejected"),
            (self.memory_slots, "memory_slot_rejected"),
            (self.drivers, "driver_slot_rejected"),
        )
        for store, counter in stores:
            if store is None:
                continue
            if store is self.drivers:
                accepts = store.accepts_put(record.device_id, item_name,
                                            normalize_engine_item(_item_data(item)))
            elif store is self.patterns:
                accepts = store.accepts_put(record.device_id, item_name,
                                            getattr(event, "collectionIndex", None),
                                            _item_data(item))
            else:
                accepts = store.accepts_put(record.device_id, item_name)
            if not accepts and (item_name or record.device_id == "endernet:storage_transfer"):
                event.cancel()
                self._count(counter)
                return True
        for store, _ in stores:
            if store is not None:
                self._mark_store(store, node_key, getattr(event, "collectionIndex", None))
        return False

    def _on_block_entity_tick(self, dimension, x, y, z, block_name):
        """方块实体 tick → 唤醒信号，**不入 `EventQueue`**（理由见 `WakeSet`）。

        只翻译与记录，不做任何业务判断：真正决定「醒来之后干什么」的是
        调度服务，而它按位置路由（实测坐标与放置事件同一坐标系）。

        **它不是时钟。** 这是逐方块实体派发的，引擎不保证同一时间窗口内
        各方块实体的 tick 次数一致，也不保证与全局 game tick 一一对应。
        所以它只被当作「该醒醒了」的提示，**不参与任何计时或判定**——
        到期与退避走的是逻辑帧（见 `EventKind.BLOCK_ENTITY_TICK`）。

        另一个实测限制：它只在**模拟距离内**的区块里派发。玩家走远时这里
        一条都不会来，因此唤醒不能是唯一的发现手段——低频退避轮询是必需的
        兜底（`SchedulerService` 的 `PollBackoff`）。
        """
        self._count("block_entity_tick")
        if self.production is not None:
            self.production.on_block_entity_tick(dimension, x, y, z, block_name)
        if not self._is_ours(block_name):
            return
        self.wakes.add(EventKind.BLOCK_ENTITY_TICK, NodeKey(dimension, x, y, z))

    #: 04-01 要在真机上算比值的那三种引擎脉冲。
    #:
    #: **计数只有一份**：`counts` 里本来就有它们（`_count` 对每种事件都调）。
    #: 曾经时钟那边另存过一份 `pulses`，而这里只更新自己的，于是
    #: `pulses["block_entity_tick"]` 永远是 0——真机量出来的比值会是 0，
    #: 看起来像「引擎根本没派发这个事件」。
    PULSE_KINDS = (
        EventKind.SCRIPT_TICK,
        EventKind.SIM_TICK,
        EventKind.BLOCK_ENTITY_TICK,
    )

    def pulse_counts(self):
        # type: () -> dict
        """三种引擎脉冲各自发生了多少次。`0` 是真实的 0，不是「没记」。"""
        return dict(
            (kind, self.counts.get(kind, 0)) for kind in self.PULSE_KINDS
        )

    def take_wakes(self):
        # type: () -> tuple
        """取走本帧累计的唤醒信号。调用方负责按位置路由。"""
        return self.wakes.take()

    def clear_wakes(self):
        # type: () -> int
        """丢弃未处理的唤醒信号（停机时用）。"""
        return self.wakes.clear()

    def diagnostics(self):
        # type: () -> dict
        return {
            "bound": self._bound,
            "event_counts": dict(self.counts),
            "wakes": self.wakes.stats(),
        }

    # -- 右键开界面（11-03；2026-11-10 整方块终端与面板收成一个入口）-------------

    def _on_block_use(self, event):
        """玩家右键方块（空手或手持任何物品）→ 点中的是会开界面的东西就推一条「打开这个界面」。

        容器类设备另走 `_on_container_block_use`（屏幕由引擎开，这里只推身份）。其余的问
        `openers`（`server/interaction/opening.py`）：整方块终端由 `_terminal_claim` 认，面板由
        装配层登记的 `PanelService.claim_open` 按射线求交认。认领了：

        - 潜行：交给原版（贴着它放方块），与蔚蓝科技的机器一致；
        - 否则取消这次方块交互（手持物品那一半由 `use_guard` 的 `open` 规则在 `_on_item_use_on`
          取消，问的是同一个 `openers`），按玩家限速，推屏。

        **设备的权威身份只能从注册表取**（见 `_terminal_claim`）。认领了却打不开（设备还没被
        发现）：照样取消，什么都不推——编一个代次为 0 的 ref 发过去，客户端
        会开出一个立刻被服务端关掉的会话，玩家看到的是「界面一闪」。见 `plans/tasks/11-03` 的
        打开入口决策（D5）。
        """
        self._count("block_use")
        block_name = getattr(event, "blockName", "")
        if not block_name:
            return
        use = self._use_of(event, getattr(event, "playerId", ""))
        rule = self.use_guard.check_block_use(use, lambda: self._is_sneaking(use.player_id))
        if rule is not None:
            self._count("block_use_" + rule)
            event.cancel()
            return
        container_key = CONTAINER_SCREENS.get(block_name)
        if container_key is not None:
            self._on_container_block_use(event, container_key)
            return
        if (self.open_multiblock_port_ui is not None
                and block_name in MULTIBLOCK_PORT_UI_SCREENS
                and not self._is_sneaking(use.player_id)):
            self.open_multiblock_port_ui(
                use.player_id,
                NodeKey(use.dimension, use.pos[0], use.pos[1], use.pos[2]),
                block_name,
            )
            return
        if (self.on_remote_modem_inspect is not None
                and block_name in REMOTE_MODEM_IDS
                and not self._is_sneaking(use.player_id)):
            held_item = self._held_item_id(use.player_id, use.item_id)
            if held_item not in (CONFIG_CARD_ID, WRENCH_ID) and held_item not in WIRELESS_TERMINAL_IDS:
                event.cancel()
                if self._open_limiter.allow(use.player_id):
                    self.on_remote_modem_inspect(
                        use.player_id,
                        NodeKey(use.dimension, use.pos[0], use.pos[1], use.pos[2]),
                    )
                return
        if self.multiblocks is not None and block_name in CORE_BLOCK_IDS:
            held_item = self._held_item_id(use.player_id, use.item_id)
            if held_item in WIRELESS_TERMINAL_IDS and self.on_wireless_terminal_use is not None:
                event.cancel()
                self._count("wireless_terminal_block_use")
                self.on_wireless_terminal_use(
                    use.player_id,
                    held_item,
                    sneaking=self._is_sneaking(use.player_id),
                    target_dim=use.dimension,
                    target_pos=use.pos,
                    target_block=block_name,
                )
                return
            if held_item == CONFIG_CARD_ID:
                event.cancel()
                return
            if self._is_sneaking(use.player_id):
                self._count("block_use_sneaking")
                return
            if held_item == WRENCH_ID:
                event.cancel()
                return
            if block_name in MULTIBLOCK_CONTAINER_CORE_SCREENS:
                key = NodeKey(use.dimension, use.pos[0], use.pos[1], use.pos[2])
                machine = self.multiblocks.machine_at(key)
                if machine is None:
                    self.multiblocks.on_block_placed(use.dimension, use.pos, block_name)
                    self.multiblocks.detector.flush_dirty()
                    machine = self.multiblocks.machine_at(key)
                if machine is not None:
                    self.multiblocks.inspect_core(key, core_block_id=block_name)
                if machine is not None and machine.formed:
                    if self.open_multiblock_container_ui is not None:
                        self.open_multiblock_container_ui(use.player_id, key, block_name)
                    self._count("multiblock_core_inspected")
                    return
                event.cancel()
                handle_core_right_click(
                    self.multiblocks,
                    use.player_id,
                    use.dimension,
                    use.pos,
                    item_id=use.item_id,
                    open_ui=None,
                )
                return
            event.cancel()
            if not self._open_limiter.allow(use.player_id):
                self._count("block_use_limited")
                return
            if handle_core_right_click(
                self.multiblocks,
                use.player_id,
                use.dimension,
                use.pos,
                item_id=use.item_id,
                open_ui=self.open_multiblock_ui,
            ):
                self._count("multiblock_core_inspected")
            return
        target = self.openers.claim(use)
        if target is None:
            # 本模组的其它方块或原版方块被右键：正常现象，不计入诊断，
            # 否则 `block_use` 的计数会被无关右键淹没。
            return
        if self._is_sneaking(use.player_id):
            self._count("block_use_sneaking")
            return
        event.cancel()
        if not target.opens:
            self._count("block_use_unknown")
            return
        # **限速在推之前。** 引擎的方块使用回调不节流，连点几下就是几条
        # `PushUIRequest`，客户端会把同一次打开做几遍（真的开出好几个界面）。
        # 窗口见 `TERMINAL_OPEN_LIMIT_SECONDS`（0.2 秒），按玩家记，整方块终端与面板共用。
        #
        # 位置在**认领出能开的界面之后**：打不开的那条路本来就什么都不做，
        # 拿它去消耗窗口只会让「方块刚加载、玩家连点两下」的第二下被吞。
        # 被限速的那一击单独计数，否则诊断里只看得到 `block_use` 涨、
        # `block_use_opened` 不涨，分不清是限速还是别的原因。
        if not self._open_limiter.allow(use.player_id):
            self._count("block_use_limited")
            return
        self._count("block_use_opened")
        self._notify_ui(use.player_id, target.ui_key, target.params)

    def _terminal_claim(self, use):
        # type: (BlockUse) -> object
        """`openers` 的整方块终端一项：被点的是终端方块就认领。

        事件给的是方块名与坐标，而客户端开会话时要带一个 `DeviceRef`（位置 + 实例代次）。
        代次不能由客户端编——它得是注册表里那台**当前**设备的代次，否则 `SessionRegistry`
        每一帧的 `_check_target` 都会判它过期。按坐标查注册表，查到的 `record.ref` 就是唯一
        答案；查不到（区块刚加载、还没被发现）就是「认领了、这次打不开」。

        另三个终端方块（合成/样板/工厂）的界面键都在 `TERMINAL_SCREENS` 里，没有就不认领——
        退回通用终端就是替它们悄悄定案。没有容器的网络设备（控制器、处理器、能源）的信息屏
        （`INFO_SCREENS`）走同一条路，参数同形。
        """
        ui_key = TERMINAL_SCREENS.get(use.block) or INFO_SCREENS.get(use.block)
        if ui_key is None:
            return None
        record = self.registry.get(use.node_key())
        if record is None:
            return OpenTarget()
        return OpenTarget(ui_key, {"device_ref": record.ref.to_dict(), "dimension": use.dimension})

    def _on_item_use_on(self, event):
        """手持物品右键方块：命中 `use_guard` 的规则就取消物品的使用（放方块、用物品）。

        - 点中会开界面的东西（`GUARD_OPEN`：整方块终端、面板）：只开界面。`ServerBlockUseEvent`
          的取消只拦方块交互，物品那一半要在这里拦（做法同蔚蓝科技
          `server/machinery/listeners/event_listener.py`）；
        - 手持光缆点面板底座（`panels.GUARD_ADD_CABLE`）：客户端已接管成「底座换光缆」，这里以
          服务端为准再拦一道，原版不会贴着底座再放一格光缆（2026-11-10 真机反馈）；
        - 手持终端面板（`panels.GUARD_PANEL_ITEM`）：面板的物品形态是展示方块，放不下。

        下蹲时前两条不拦，与 `_on_block_use`、客户端 `action_for` 的口径一致；潜行只在某条规则
        其余条件都对上时才读。
        """
        use = self._use_of(event, getattr(event, "entityId", ""))
        held_item = use.item_id or self._held_item_id(use.player_id)
        if held_item in WIRELESS_TERMINAL_IDS and self.on_wireless_terminal_use is not None:
            sneaking = self._is_sneaking(use.player_id)
            if sneaking and (use.block in CORE_BLOCK_IDS or use.block in INFO_SCREENS):
                self._count("wireless_terminal_item_use_on")
                event.cancel()
                self.on_wireless_terminal_use(
                    use.player_id,
                    held_item,
                    sneaking=True,
                    target_dim=use.dimension,
                    target_pos=use.pos,
                    target_block=use.block,
                )
                return
            if (not sneaking
                    and use.block not in CORE_BLOCK_IDS
                    and use.block not in CONTAINER_SCREENS
                    and use.block not in MULTIBLOCK_PORT_UI_SCREENS
                    and self.openers.claim(use) is None):
                self._count("wireless_terminal_item_use_on")
                event.cancel()
                self.on_wireless_terminal_use(
                    use.player_id,
                    held_item,
                    sneaking=False,
                    target_dim=use.dimension,
                    target_pos=use.pos,
                    target_block=use.block,
                )
                return
        rule = self.use_guard.check(use, lambda: self._is_sneaking(use.player_id))
        if rule is None:
            return
        self._count("item_use_on_" + rule)
        event.cancel()

    def _on_item_try_use(self, event):
        if self.on_wireless_terminal_use is None:
            return
        player_id = getattr(event, "playerId", "")
        item_id = _item_name(getattr(event, "item", None)) or self._held_item_id(player_id)
        if item_id not in WIRELESS_TERMINAL_IDS:
            return
        self._count("wireless_terminal_try_use")
        event.cancel()
        self.on_wireless_terminal_use(
            player_id,
            item_id,
            sneaking=self._is_sneaking(player_id),
        )

    def _use_of(self, event, player_id):
        # type: (object, str) -> BlockUse
        """两条原版事件 → 同一个 `BlockUse`。两条事件的坐标、方块、物品（`item`）与命中点
        字段同名，玩家字段不同（`playerId` / `entityId`），由调用方取好传进来。"""
        click = tuple(getattr(event, name, None) for name in ("clickX", "clickY", "clickZ"))
        return BlockUse(
            player_id,
            getattr(event, "dimensionId", 0),
            (event.x, event.y, event.z),
            getattr(event, "blockName", ""),
            item_id=_item_name(getattr(event, "item", None)),
            click=None if None in click else click,
            eye=self._player_eye,
        )

    @staticmethod
    def _is_sneaking(player_id):
        # type: (str) -> bool
        from ....tooldelta.api.server.player import IsSneaking
        return bool(IsSneaking(player_id))

    @staticmethod
    def _held_item_id(player_id, fallback=""):
        # type: (str, str) -> str
        if fallback:
            return fallback
        try:
            from mod.server.extraServerApi import GetEngineCompFactory
            item = GetEngineCompFactory().CreateItem(player_id).GetPlayerItem(2, 0)
            if isinstance(item, dict) and item.get("newItemName"):
                return str(item["newItemName"])
        except Exception:
            pass
        return ""

    @staticmethod
    def _player_eye(player_id):
        # type: (str) -> tuple
        """玩家眼睛的世界坐标：引擎 `GetPos` 对玩家给的就是眼睛高度（行走、站立、潜行等状态
        比脚底高 1.62）。右键开界面求交时当射线起点（`opening.BlockUse.ray`）。"""
        from ....tooldelta.api.server import GetPos
        return tuple(GetPos(player_id))

    def _on_container_block_use(self, event, ui_key):
        """玩家右键一台**容器类**设备 → 推一条「这个界面是哪台设备」。

        与终端那一条的分工只有一个区别：容器类的屏幕由**引擎**按方块组件
        （`netease:block_container`）自动打开，脚本侧只是挂在它上面的代理，
        因此这里**不 `PushUI`**——代理类没有可推的屏（`_screen_cls` 为
        `None`，`PushUI` 必抛），只把权威身份推过去让屏幕自己认领。

        身份仍然**只从注册表取**，理由与终端那一条完全相同：代次不能由
        客户端编，否则每一帧的 `_check_target` 都会判它过期。

        **不限速。** 这条推送是幂等的（客户端 latch 后写覆盖先写），不像
        `PushUIRequest` 会真的多开一个界面，因此不该消耗 `_open_limiter`
        的窗口——否则「先点终端、0.2 秒内再点取货口」会白丢一次身份。
        代价是自己一组计数桶，实机上分开看。
        """
        self._count("block_use_container")
        dimension = getattr(event, "dimensionId", 0)
        node_key = NodeKey(dimension, event.x, event.y, event.z)
        record = self.registry.get(node_key)
        if record is None:
            self._count("block_use_container_unknown")
            return
        player_id = getattr(event, "playerId", "")
        if not player_id:
            return
        payload = identity_payload(ui_key, record.ref, dimension)
        if send_device_identity(player_id, payload):
            self._count("container_identity_pushed")

    def _notify_ui(self, player_id, ui_key, params):
        # type: (str, str, dict) -> None
        """把「打开某个界面」推给一个玩家。

        引擎调用写在**方法体内**，与 `engine_player_dimension` 同一手法：
        适配器模块本身必须能离线导入，否则整条链路在没有 `mod.server.*`
        的环境里连构造都构造不了。

        客户端侧链路是现成的：`tooldelta/ui/event_handler.py` 已在监听
        `PushUIRequest`，收到后 `GetScreen(ui_key).PushUI(params=...)`。
        因此 `ui_key` 必须与 `@RegistToolDeltaScreen` 注册的键逐字相同，
        对不上时那边会抛异常（见 `common/definitions.py` 的 `TERMINAL_SCREENS`）。
        """
        push_screen(player_id, ui_key, params)


def push_screen(player_id, ui_key, params):
    # type: (str, str, dict) -> None
    """把「打开某个界面」推给一个玩家（`ServerEventBinder._notify_ui` 的实现）。

    光缆面板（阶段 D）也走这一条：`_on_block_use` 认领出的面板（`devices/panels.py::claim_open`）
    同样从这里推，`params` 与整方块终端同形（`device_ref` 是面板引用，多一个 `slot`）。
    """
    if not player_id:
        return
    from ....tooldelta.events.server.ui import PushUIRequest

    PushUIRequest(ui_key=ui_key, params=params).send(player_id)
