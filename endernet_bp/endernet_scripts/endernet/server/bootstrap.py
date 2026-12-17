# coding=utf-8
"""服务端装配与启动/销毁。

对应任务 01-01、01-06 的入口与分帧补查部分，03 起接入主控与网络运行时。

**本批次的范围。** 装配 01 的设备层、02 的拓扑/负载层、03 的主控与运行时、
04 的调度核心与能源服务、05 的存储领域层、06 的转移与接口层、07 的样板层、
08 的合成规划与 09 的订单与执行。**四个网络服务槽位都是正式实现**，
替身已经撤干净了。默认装配档仍是 `AssemblyProfile.DEV`：它本来是为
替身服务留的，现在留着是因为**能源的替身口径**——库默认取保守的那一侧，
而 DEV 档允许显式换成能跑得起来的那一侧。

**「不是替身」不等于「能玩」。** 10 的回流分配已落地（`crafting/orders/returns.py`），
装配仓 07-06 已经经 06 将 9 槽产物回网，再调用 `ReturnsPort.accept_assembled`。
库默认装配**不给** `returns_sink`，理由是 09 的
`returns_absent` 计数与一整套用例都钉在「库默认不假装能用」上；
游戏内由 `start_server()` 显式装配 `ReturnsService`，那时订单才真的能走完。

**「已实现」不等于「已定案」。** 能源是正式实现，但它的两条策略字段仍是
未定规则的替身口径，而库默认取的是保守的那一侧；游戏内由 `start_server()`
显式选用替身口径，理由写在那个函数里。

`PRODUCTION` 档**不是靠启动失败来保护的**，而是靠主控准入链：它的第 10 条
（装配档位）在策略仍有未定规则时把业务命令一律拒掉并给出
`assembly_unresolved`，第 12 条（所需服务）再拒掉替身服务。带未定编号的
数值因此**一次都不会**流进库存或订单，读起来是「待确认」——这正是
`01-交付说明.md` §5.7-2 要的形态（那里明确要的是运行期的「待确认」，
而不是让正式档起不来）。更严格的装配期检查是
`ServiceRegistry.assert_profile_ok()`，它**只在被显式调用时**才报错，
留给任务 14 的发布验收用。

**可以脱离游戏构造。** 适配器把引擎调用放在方法体内部而不是模块顶层，
所以本模块导入时不需要 `mod.server.*`；离线测试传 `bind_engine=False`
并自己注入假 world 即可驱动整条链路。
"""

from ..common.crafting_recipe import SLOT_COUNT
from ..common.identity import DeviceRef, NodeKey, PartKey, is_part_ref, node_key_text
from ..common.definitions import (
    CATEGORY_ASSEMBLY,
    CATEGORY_BASEBAND,
    CATEGORY_CONTROLLER,
    CATEGORY_ENERGY_INPUT,
    CATEGORY_MEMORY,
    CATEGORY_PROCESSOR,
    CATEGORY_PROCESSOR_CONNECTOR,
    CATEGORY_PRODUCTION,
    CATEGORY_WIRELESS,
    FE_PER_EN,
    STORAGE_TRANSFER_ID,
    TRANSCRIBER_ID,
    PART_KIND_TERMINAL,
    PATTERN_MODE_CRAFTING,
    REMOTE_MODEM_IDS,
    DefinitionSet,
)
from ..common.protocol import (
    BlockReason,
    CommandResult,
    ORDER_SOURCE_FEED_DONE,
    ORDER_SOURCE_FEED_WAITING_INPUTS,
    ORDER_SOURCE_FEED_WAITING_OUTPUTS,
    ORDER_SOURCE_STAGE_DONE,
    ORDER_SOURCE_STAGE_RUNNING,
    ORDER_SOURCE_STAGE_WAITING,
    Reason,
)
from ..common.rate_limit import PlayerRateLimiter
from ..common.resources import ResourceKey
from .adapters.containers import (
    EngineContainerProvider,
    EngineInventoryProvider,
    EngineItemPrimitives,
    build_stack_limit,
)
from .adapters import ServerEventBinder
from .adapters.events import push_screen
from .adapters import engine_play_sound
from ..common.definitions import (
    ENERGY_INPUT_ID,
    PASSIVE_FLUID_PORT_ID,
    TEMPLATE_PORT_ID,
)
from ..common.materials import GENERATOR_ID, MACHINE_BLOCKS
from .adapters.compat import EnergyInputs
from .adapters.production import ProductionService, bind_production
from .adapters.compat import PassiveFluidInterfaces, RadiumFluidProvider, TemplateFluidReturns
from .adapters import AdapterSyncPort
from .sync import device_info
from .adapters import notify_order_completed
from .adapters.channels import CableIntentPort, publish_slot_display
from .adapters import resource_display_name as template_resource_name
from .adapters import EngineExtraDataBackend
from .adapters.multiblock import (
    BlockEntityStateStore,
    EngineChunkKeepalive,
    EngineMultiblockBlockReader,
    NullMultiblockBlockReader,
)
from .adapters import AssemblyRecipeSource, EngineRecipeSource
from .adapters import ToolDeltaWorldAdapter
from .application import ApplicationService
from .devices import CableIntentService, CableStateKeeper, DeviceCatalog, PanelService
from .devices import StatusLooks, TunnelService, WirelessService
from .devices.remote_modems import RemoteModemService
from .devices.wireless_terminals import (
    WIRELESS_DATA_KEY,
    WIRELESS_TITLE,
    WirelessTerminalService,
    parse_binding_data,
)
from .interaction import ItemExchange, PlaceFeedback
from .crafting.orders import OrderPolicy
from .crafting.orders import AbsentReturns, FactoryService
from .crafting.orders import StepStatus
from .crafting import PatternPolicy
from .crafting.patterns import has_pattern, read_pattern
from .crafting.planning import PlanPolicy, Planner, TargetSemantics
from .crafting.orders import ReturnPolicy, ReturnsService
from .crafting.planning import PreviewPolicy, PreviewService
from .crafting.providers import PatternStore
from .crafting.terminals import (
    CRAFT_PREVIEW_CELL,
    GROUP_OUTPUTS,
    GROUP_SOURCE,
    INPUT_SLOT,
    OUTPUT_CELL_COUNT,
    RESULT_SLOT,
    SOURCE_CELL_COUNT,
    TEMPLATE_SCHEMA_VERSION,
    TemplatePolicy,
    TemplateStore,
    detect_crafting_output,
)
from .crafting.terminals import WORKBENCH_SCHEMA_VERSION, CraftingPolicy, WorkbenchStore, preview_of
from .devices import (
    TEMPLATE as PORT_TEMPLATE_ROLE,
    PortGateway,
    PortPolicy,
    PortStore,
    config_view,
    port_blocker,
)
from .devices import DeviceRegistry
from .multiblock import MultiblockManager
from .devices import MemorySlotStore
from .devices.transcriber import TranscriberService
from .devices.storage_transfer import StorageTransferService
from .devices import SlotDisplayTracker
from .devices import (
    DriverPolicy,
    StorageDriverStore,
    is_storage_driver,
)
from .persistence import ExtraDataRepository, Record
from .persistence import TerminalInventoryArchive
from .persistence.repository import dumps_payload
from .persistence import (
    RecoveryGate,
    assert_consistent,
    consistency_report,
)
from .network import AdmissionService
from .network import DEVICE_IDLE, DEVICE_WORK, EnergyPolicy, EnergyService
from .network import RuntimeChange, RuntimeManager
from .network import (
    AssemblyProfile,
    ServiceFactory,
    ServiceId,
    ServiceRegistry,
)
from .network import SchedulerService
from .network import ControllerState, TopologyService
from .runtime import EventKind, EventQueue
from .runtime import ChangeKind, DeviceLifecycle
from .runtime import LogicalClock, SchedulerPolicy
from .storage import MediumPolicy
from .storage import NetworkItemProjection
from .storage.service import (
    NETWORK_RECORD_KIND,
    NETWORK_STATE_SCHEMA_VERSION,
    StorageService,
)
from .storage import TransferPolicy
from .sync import SessionContext, SessionPolicy, SessionRegistry
from .sync.sessions import within_reach
from .sync import SyncPolicy, TerminalSyncHub


def _scheduler_builder(policy):
    # type: (object) -> object
    """把调度策略绑进调度服务的构造器（供 `ServiceFactory` 使用）。

    写成显式工厂而不是 `lambda runtime: SchedulerService(runtime, policy=policy)`：
    默认参数之外的闭包捕获容易在循环或后续重构里指向错的对象，而这里绑的
    是**全进程唯一**的那份策略。
    """
    def build(runtime):
        # type: (object) -> SchedulerService
        return SchedulerService(runtime, policy=policy)

    return build


def _energy_builder(policy, inputs_of=None):
    # type: (object, object) -> object
    """把能源策略绑进能源服务的构造器（供 `ServiceFactory` 使用）。

    与 `_scheduler_builder` 同形，走显式工厂而不是闭包 lambda：这里绑的是
    **全进程唯一**的那份策略对象，而 `unresolved_report()` 报出来的必须就是
    真正生效的那份数值——各存一份的代价是诊断与实际行为对不上。
    """
    def build(runtime):
        # type: (object) -> EnergyService
        def read_inputs(ref, device_id):
            return inputs_of(runtime, ref, device_id)
        return EnergyService(runtime, policy=policy,
                             inputs_of=read_inputs if inputs_of is not None else None)

    return build


def _storage_builder(drivers, medium_policy, ports, transfer_policy, inventories,
                     returns=None, workbench=None, recipes=None,
                     crafting_policy=None, grid_stack_limit=None,
                     templates=None, template_policy=None, template_recipes=None,
                     bucket_catalog=None):
    # type: (object, object, object, object, object, object, object, object,
    #        object, object, object, object, object) -> object
    """把**驱动器状态集合**与**接口状态集合**绑进存储服务的构造器。

    服务槽位是逐运行时各造一份的，而驱动器、介质与接口是**跨网络共享**的
    （架构 §3：这些状态不能依赖某个网络实例存活）。因此注入的不是
    「每个网络一份的状态」，而是同一个集合——两个网络同时挂同一块盘时
    由服务侧的重复挂载检测拦住。

    转移策略与背包提供者也是全局各一份：策略里的未定案数值必须与实际
    生效的是同一份（否则 `unresolved_report()` 报的数字与真正用的对不上），
    而背包是玩家级资源，与网络归属无关。

    `returns`（任务 10）是**第二条接缝**：`TransferCoordinator` 只在
    `commit()` 成功之后才把「一份外部资源真的进来了」通知给 `reflow_sink`，
    通知里带的是**实际到达量**。`inbox_for(runtime)` 给出的是与 09 那边
    **同一个** `ReturnsPort`——两条线共用一份索引，才不会出现「订单在等什么」
    与「东西给了谁」对不上的形状。接不上时保持 `None`：那种情况下诊断里
    写的是「还没接，通知无处可去」，而不是「不用发」。
    """
    def build(runtime):
        # type: (object) -> StorageService
        return StorageService(
            runtime,
            drivers=drivers,
            policy=medium_policy,
            ports=ports,
            transfer_policy=transfer_policy,
            inventories=inventories,
            workbench=workbench,
            recipes=recipes,
            crafting_policy=crafting_policy,
            grid_stack_limit=grid_stack_limit,
            templates=templates,
            template_policy=template_policy,
            template_recipes=template_recipes,
            bucket_catalog=bucket_catalog,
            reflow_sink=_reflow_sink_for(returns, runtime),
        )

    return build


#: 合成终端的方块型号。与 `definitions.py` 的 `DEVICES` 是同一个字符串，
#: 这里再写一份是因为启动层要在不 import 定义表条目的前提下判型号；
#: `test_crafting_workbench` 有一条用例把它与定义表钉在一起。
CRAFTING_TERMINAL_DEVICE_ID = "endernet:crafting_terminal"

#: 样板终端的方块型号（11-05）。与 `definitions.py` 的 `DEVICES` 是同一个
#: 字符串，理由与上一行相同。
TEMPLATE_TERMINAL_DEVICE_ID = "endernet:template_terminal"


def _template_result_preview(entry):
    # type: (object) -> object
    """从样板产出口条目提取首要物品产物 `{"name", "aux"}`，供客户端样板预览使用。"""
    if entry is None:
        return None
    raw_id = getattr(entry[0], "raw_identity", None)
    user_data = raw_id.get("user_data") if isinstance(raw_id, dict) else None
    if not has_pattern(user_data):
        return None
    try:
        decoded = read_pattern(user_data)
    except Exception:
        return None
    outputs = getattr(getattr(decoded, "definition", None), "outputs", None)
    if outputs and outputs[0].key.is_item():
        return {
            "name": outputs[0].key.name,
            "aux": int(outputs[0].key.aux or 0),
        }
    return None


def _template_slot_row(index, entry, locked=False):
    # type: (int, object, bool) -> dict
    """样板状态里的一格：**在九宫格那一行的形状上多 `locked` 与 `kind`**。

    复用 `_craft_slot_row` 而不是另写一份，是因为那五个字段的写法
    （尤其「空位四条一起空」「非空位必须给名字」）是 11-04 用一次真机
    bug 换来的，抄第二遍迟早会漂移。`locked` 与 `kind` 只有样板状态有，
    因此由这里补上——客户端据此区分物品与流体，不从 `canonical` 反解。
    """
    row = _craft_slot_row(index, entry)
    row["locked"] = bool(locked)
    row["kind"] = "" if entry is None else entry[0].kind
    return row


def _recovery_blocked(command, detail):
    # type: (object, str) -> CommandResult
    """恢复未完成时对业务命令的统一回答（12-05）。

    **`blocked` 而不是 `rejected`**：这两者的区别是「等一下再来」与
    「这个请求本身不对」。恢复期拒绝属于前者——玩家再点一次就会通过，
    给出 `rejected` 会让界面把它当成一条永久失败。
    """
    return CommandResult.blocked(
        getattr(command, "request_id", ""),
        [BlockReason(Reason.SERVICE_NOT_READY, detail or "恢复尚未完成")],
    )


def _order_resource_of(key, fallback_label):
    # type: (object, str) -> tuple
    """一行订单/配方要画的资源身份 `(name, aux)`。

    **取不到活的键时退成 `fallback_label`，不退成空串。** 这是领域层自己的
    约定（`OrderStep.label` 的 docstring：「取不到名字时退化成 `canonical`，
    于是界面上显示的是身份文本——难看，但不是空」）——线上那一层
    （`protocol._order_rows`）要求名字非空，空串会让**整条消息**被判非法、
    于是一条读不到名字的订单把整张界面拖成不刷新。
    """
    if key is None:
        return (fallback_label or "", 0)
    return (key.name, key.aux)


def _order_row(order):
    # type: (object) -> dict
    """一条订单摘要转成线上形状（11-06）。

    `name` / `aux` 与 `canonical` 不是重复，理由同 `_craft_slot_row`：
    客户端画主产物图标只能靠 `#item_id_aux`，那是
    `Item(资源名).GetBasicInfo().id_aux`。

    `tasks_completed` **在这里现算**（各步 `completed` 之和），因为它才是
    `progress()` 的分子；`order.tasks_total` 是准入时定下的分母。
    """
    name, aux = _order_resource_of(
        getattr(order, "target", None), order.canonical)
    return {
        "order_id": order.order_id,
        "canonical": order.canonical,
        "kind": getattr(getattr(order, "target", None), "kind", "item"),
        "name": name,
        "aux": aux,
        "amount": order.amount,
        "status": order.status,
        "tasks_completed": sum(step.completed for step in order.steps),
        "tasks_total": order.tasks_total,
        "memory_bytes": order.memory_bytes,
    }


def _order_step_stack_of(step):
    # type: (object) -> int
    """一条配方**每批产出几件**该步的主产物。

    主产物就是这条步骤自己的 `canonical`（`OrderStep` 的 docstring：
    「一个配方节点」）。找不到产出声明时退成 **0**，不是 1：退成 1 会把
    「每批 1 件」这个**猜出来的**数量写进界面，而退成 0 的后果只是这一条
    没有数量进度（界面上不画比例），两者之间选那个**不会伪造数量**的。
    """
    for canonical, per_batch in step.output_specs:
        if canonical == step.canonical:
            return int(per_batch)
    return 0


def _order_step_stage(step):
    # type: (object) -> int
    """配方树的**制作阶段**三态（交接 §4：等待中／制作中／已完成）。

    「已完成」取的是**「这一步不会再动了」**：既包括真的跑完，也包括被取消
    ——三态词汇里没有「已取消」这一档，而把它显示成「制作中」会让一条
    正在收尾的取消订单看起来还在干活。这个合并是有损的，如实记在这里。
    """
    if step.is_terminal_step():
        return ORDER_SOURCE_STAGE_DONE
    if step.created > 0 or step.completed > 0:
        return ORDER_SOURCE_STAGE_RUNNING
    return ORDER_SOURCE_STAGE_WAITING


def _order_step_feed(step):
    # type: (object) -> int
    """配方树的**投料／产物状态**三态。

    与阶段分开：阶段说这一步整体走到哪，这一说说它此刻卡在哪一头。判据是
    `STEP_PHASE_ORDER` 那条链的前半（`waiting_inputs` / `staging` = 还在
    备料）与后半（`dispatched` / `waiting_outputs` = 料进了机器、等产物）。
    """
    if step.is_terminal_step():
        return ORDER_SOURCE_FEED_DONE
    status = step.summary_status()
    if status in (StepStatus.WAITING_INPUTS, StepStatus.STAGING):
        return ORDER_SOURCE_FEED_WAITING_INPUTS
    return ORDER_SOURCE_FEED_WAITING_OUTPUTS


def _order_source_rows(order):
    # type: (object) -> list
    """一个订单的**全量配方树**，扁平一张表（11-06）。

    `done` / `total` 是**物品数**（`每批产出 × 已/总批次数`），不是执行次数
    ——交接 §4 明写「不混用执行次数与产物数量」，而订单整体进度那一侧用的
    才是配方任务数。两条口径各有其名，见 `protocol.SOURCE_ROW_FIELDS`。

    **已完成的配方也发**（交接 §3：全配方树都要显示）。树形不在线上表达：
    客户端按 `canonical` 与依赖关系重建展示，服务端只发扁平行。
    """
    rows = []
    for step in order.steps:
        name, aux = _order_resource_of(
            (step.keys or {}).get(step.canonical), step.label)
        # 每步各算各的：同一条配方与别的配方**每批产出不同**，共用一个
        # 「每批几件」正是交接点名不许的那件事。
        stack = _order_step_stack_of(step)
        rows.append({
            "order_id": order.order_id,
            "canonical": step.canonical,
            "kind": getattr((step.keys or {}).get(step.canonical), "kind", "item"),
            "name": name,
            "aux": aux,
            "stage": _order_step_stage(step),
            "feed": _order_step_feed(step),
            "done": step.completed * stack,
            "total": step.batches * stack,
        })
    return rows


def _order_memory(factory):
    # type: (object) -> dict
    """网络剩余内存（11-06）。**单位是字节（B）**，任务文档定的口径。

    `available` 与 `capacity` 一并给：界面上那根条的分子与分母各要一个。
    `used` 给出来是为了让「分子+已用=总量」在诊断里可以自核。
    `slots` 是**插入的内存条根数**（2026-10-03 起；在那之前报的是内存槽的
    台数，而那时容量就是台数换算来的），与字节数不是一回事。线上字段名沿用
    `slots` 不改——改字段名要同时动协议、客户端与三份测试，而它本来就是
    「几个格子/几根」那个意义上的占位词。
    """
    ledger = getattr(factory, "memory", None)
    view = ledger.describe() if ledger is not None else {}
    return {
        "capacity": int(view.get("capacity") or 0),
        "used": int(view.get("used") or 0),
        "available": int(view.get("available") or 0),
        "slots": int(getattr(factory, "memory_sticks", 0) or 0),
    }


def _entry_of_preview(preview):
    # type: (object) -> object
    """预览（`{name, aux, count}`）转成一行槽位形状要的条目；没有就是 `None`。"""
    if not isinstance(preview, dict) or not preview.get("name"):
        return None
    return (ResourceKey.item(preview["name"], preview.get("aux") or 0),
            preview.get("count") or 1)


def _craft_slot_row(index, entry):
    # type: (int, object) -> dict
    """九宫格里的一格转成线上形状。

    **`name` / `aux` 不是冗余的 `canonical` 的另一种写法，是客户端画图标
    唯一能用的那两样。** 客户端渲染一个格要靠 `#item_id_aux`，而它是
    `Item(资源名).GetBasicInfo().id_aux`——`canonical()` 那个指纹里虽然
    也含着名字，但从指纹里反解名字是拿格式当接口，改一次编码就悄悄失效。
    `InventorySnapshot` 只用 `canonical` 是因为玩家背包客户端**本地就能读
    引擎**，它拿那个字段做槽锚而不是做渲染；九宫格是服务端权威、客户端
    本地读不到，因此必须把能画的字段一起带上。

    空位的写法与 `InventorySnapshot` 一致：`canonical: ""`、`count: 0`，
    另外 `name: ""`、`aux: 0`——**四条都在，不用缺字段表达空**。
    """
    if entry is None:
        return {"slot": index, "canonical": "", "count": 0, "name": "", "aux": 0}
    return {
        "slot": index,
        "canonical": entry[0].canonical(),
        "count": entry[1],
        "name": entry[0].name,
        "aux": entry[0].aux,
    }


def _reflow_sink_for(returns, runtime):
    # type: (object, object) -> object
    """把全局的回流接收侧落到某一个分量上。**鸭子类型**：

    - 真实现（`returns.ReturnsService`）有 `inbox_for`；
    - 测试里注入的具名假回流（`test_executor.FakeReturns`）没有，它本身
      就是个可调用对象，原样返回即可；
    - `None`（没接线）保持 `None`。

    **可调用性是这个入口的准入条件**：库的默认口径 `AbsentReturns` 没有
    `inbox_for`，但它也**不是**可调用的——原样交给存储服务只会在第一次
    回流时炸成 `'AbsentReturns' object is not callable`。它要的是「没接上」，
    而那正是 `None` 的含义，因此这里如实给 `None`（09 那一侧另走
    工厂服务，拿到的仍是 `AbsentReturns`，`available: False` 由它报）。

    写成函数而不是在构造器里 `getattr` 内联：两个构造器（存储与工厂）
    要的是**同一个**对象的两副面孔，把「怎么取」收在一处，
    两边的取法就不会分叉。
    """
    if returns is None:
        return None
    inbox_for = getattr(returns, "inbox_for", None)
    if callable(inbox_for):
        return inbox_for(runtime)
    return returns if callable(returns) else None


def _returns_port_for(returns, runtime):
    # type: (object, object) -> object
    """把全局的回流索引落到 09 需要的那副面孔上（见 `_reflow_sink_for`）。"""
    if returns is None:
        return None
    port_for = getattr(returns, "port_for", None)
    if callable(port_for):
        return port_for(runtime)
    return returns


def _factory_builder(policy, planner, patterns, ports, returns=None, on_slots_changed=None,
                     preview_policy=None, memory_store=None, on_order_completed=None,
                     multiblock_capacity=None, multiblock_executor=None):
    # type: (object, object, object, object, object, object, object, object) -> object
    """把规划器、样板索引与接口状态集合绑进工厂服务的构造器。

    这三样都是**全进程一份**的（它们本来就跨网络：样板装在方块里、
    规划器没有节点、接口缓冲不能因为网络断开而消失），而服务槽位是逐运行时
    各造一份的，因此注入的是同一批对象。**订单状态不在这里**——它在
    `FactoryService.attach()` 里按 `component_id` 新建，两张网络绝不共享。

    网关（`PortGateway`）**逐运行时新建**：它要绑的就是那一个运行时。
    设备发起的命令因此走的还是主控那条路（准入 + 去重账本），
    与 06 的接口轮询同一条。

    `port_blocker` 与 `TEMPLATE` 也从这里注入：`crafting/` 是领域层，
    不该 import 设备模块；而装配层两侧都看得见，正是接这根线的地方。

    `returns` 接上时交给 09 的是**本分量的端口**（`port_for(runtime)`），
    与 `_storage_builder` 给 06 的是同一个对象；没接上时仍是
    `AbsentReturns`——它明确回答「我没接上」，订单因此如实停在等待产物，
    而不是假装收到（09 的 `TestReturnsNotWired` 钉着这条）。
    """
    def build(runtime):
        # type: (object) -> FactoryService
        port = _returns_port_for(returns, runtime)
        def notify_slots():
            on_slots_changed(runtime)
        #: **预览每网络一份**，与订单同寿命（`FactoryService.attach` 里
        #: 按 `component_id` 建订单用的也是这一段）。它拿的是**只读**的
        #: 存储口（`lambda: runtime.services.get(STORAGE)` 的那个包装在
        #: `_previews_of` 里），因此不占预留、不碰内存与槽位。
        previews = PreviewService(
            runtime,
            planner=planner,
            patterns=patterns,
            storage_of=lambda: runtime.services.get(ServiceId.STORAGE),
            policy=preview_policy,
        )
        return FactoryService(
            runtime,
            policy=policy,
            planner=planner,
            patterns=patterns,
            ports=ports,
            gateway=PortGateway(runtime),
            returns=port if port is not None else AbsentReturns(),
            port_blocker=port_blocker,
            template_role=PORT_TEMPLATE_ROLE,
            on_slots_changed=notify_slots if on_slots_changed is not None else None,
            previews=previews,
            # 内存容量的来源（2026-10-03）：**全进程一份**，与样板索引同理
            # ——内存条装在方块容器里，不能因为网络断开、主控被移除而消失。
            memory_store=memory_store,
            on_order_completed=on_order_completed,
            multiblock_capacity=multiblock_capacity,
            multiblock_executor=multiblock_executor,
        )

    return build


class _PolicyBundle(object):
    """把几份未定案策略合成一份，交给 `assert_profile_ok` 一起检查。

    与 `BandwidthPolicy.unresolved_report()` 同形（列表元素是带 `field`/
    `rule`/`value` 的字典），因此不用改装配层的检查代码。
    少合一份的代价是正式验收时漏报一条未定规则——那正是全局约束 7 要防的。
    """

    __slots__ = ("_policies",)

    def __init__(self, policies):
        # type: (tuple) -> None
        self._policies = tuple(item for item in policies if item is not None)

    def unresolved_report(self):
        # type: () -> list
        out = []
        for policy in self._policies:
            report = getattr(policy, "unresolved_report", None)
            if report is None:
                continue
            out.extend(report())
        return out


class ServerBootstrap(object):
    """服务端运行时装配。

    `bind_engine=False` 时不注册任何引擎监听器，也不会调用引擎接口，
    用于离线验证；游戏内由 `start_server()` 以默认参数启动。
    """

    def __init__(
        self,
        definitions=None,
        world=None,
        drain_limit=256,
        backfill_chunks_per_tick=4,
        rebuild_steps_per_tick=64,
        change_sink=None,
        max_tick_errors=8,
        event_api=None,
        assembly_profile=AssemblyProfile.DEV,
        service_factories=None,
        dedup_policy=None,
        repository=None,
        runtime_budget=64,
        session_check=None,
        clock=None,
        scheduler_policy=None,
        driver_policy=None,
        medium_policy=None,
        energy_policy=None,
        port_policy=None,
        transfer_policy=None,
        pattern_policy=None,
        plan_policy=None,
        order_policy=None,
        preview_policy=None,
        return_policy=None,
        returns_sink=None,
        container_primitives=None,
        container_provider=None,
        inventory_provider=None,
        player_dimension=None,
        player_position=None,
        sync_policy=None,
        session_policy=None,
        sync_events=None,
        persistence_backend=None,
        persistence_batch=32,
        persistence_interval=30,
        on_order_completed=None,
        on_slot_display=None,
        fluid_provider=None,
        template_fluid_returns=None,
        passive_fluid_interfaces=None,
        multiblock_reader=None,
        multiblock_keepalive=None,
        multiblock_state_store=None,
    ):
        # type: (DefinitionSet, object, int, int, int, object, int, object, str, object, object, object, int, object, object, object, object, object, object, object, object, object, object, object, object, object, object, object, object, object, object, object, object, object, object, object, int, int, object, object, object, object) -> None
        self.definitions = definitions if definitions is not None else DefinitionSet()
        #: 逻辑时钟（04-01）。**它是业务时间的唯一依据**，由 `drive_once()`
        #: 每帧推进一步，经 `context["tick"]` 下传给各服务。注入自有实例即可
        #: 在离线测试里精确控制时间（`clock.advance(200); server.tick()`），
        #: 这就是「假时钟可精确重现低速累积、卡顿和恢复」的入口。
        self.clock = clock if clock is not None else LogicalClock()
        self.world = world if world is not None else ToolDeltaWorldAdapter()
        #: 生产机器（2026-11-18 起归组合根装配）：事件经 `event_binder` 转进来，有没有电、开工停工
        #: 与能源服务对话，距离与终端会话同一条口径。
        self.production = ProductionService(
            self.world, power_of=self._production_power, on_state=self._note_production_state,
            reach=self._within_reach, record_of=lambda key: self.registry.get(key))
        #: T4 多方块管理器（纯领域核心 + 可注入读写/常加载/持久适配）。
        #: 离线构造时默认使用 NullMultiblockBlockReader（不碰引擎）；游戏内由
        #: `start_server()` 注入 EngineMultiblockBlockReader / EngineChunkKeepalive / BlockEntityStateStore。
        self._multiblock_keepalive = multiblock_keepalive
        self.multiblocks = MultiblockManager(
            multiblock_reader if multiblock_reader is not None else NullMultiblockBlockReader(),
            keepalive=multiblock_keepalive,
            state_store=multiblock_state_store,
        )
        self.wireless_terminals = WirelessTerminalService(
            self.definitions, self.multiblocks
        )
        self._wireless_use_limiter = PlayerRateLimiter(0.25)
        self._wireless_return_seq = 0
        self._mb_coupler_masters = {}
        self._mb_port_demands = {}
        self._mb_energy_comps = set()
        self.energy_inputs = (EnergyInputs(self.world, generator_loader=self.production.generator_at)
                              if hasattr(self.world, "energy_block_entity") else None)
        self._energy_sim_tick = -1
        self._energy_nodes = set()
        self._fluid_wakes = set()
        self._template_fluid_sim_tick = -1
        self._template_fluid_nodes = set()
        self._passive_fluid_sim_tick = -1
        self._passive_fluid_nodes = set()
        self.drain_limit = int(drain_limit)
        self.backfill_chunks_per_tick = int(backfill_chunks_per_tick)
        #: 每帧允许展开多少个图节点。跨帧重建的预算（02-02）。
        self.rebuild_steps_per_tick = int(rebuild_steps_per_tick)
        #: **额外**的设备变化观察者。拓扑服务始终消费设备变化，
        #: 这个钩子只是让测试与后续服务也能看到同一批变化。
        self.change_sink = change_sink

        self.registry = DeviceRegistry(self.definitions)
        self.catalog = DeviceCatalog(self.definitions)
        self.queue = EventQueue()
        self.lifecycle = DeviceLifecycle(
            self.definitions, self.registry, self.catalog, world=self.world
        )
        self.topology = TopologyService(
            self.definitions, self.registry, self.catalog
        )
        #: 末影光缆的按面数据与方块状态（阶段 C，`.claude/13` §5）。注册时由生命周期经它
        #: 从方块实体读出切断面与面板；之后它收同一批设备变化（`_emit`），每帧在拓扑推进
        #: 之后重算到期格子的六面状态，只在变了时写。
        self.cables = CableStateKeeper(
            self.definitions,
            self.registry,
            self.catalog,
            self.topology,
            self.world,
            clock=self.clock,
        )
        #: 无线连接器（2026-11-13）：配对数据在方块实体里，注册时与光缆一样经生命周期的 config
        #: 读口读进记录；配对成立的两台是拓扑的一条远程连边。工具的两个动作在意图服务建好后登记。
        self.wireless = WirelessService(
            self.definitions, self.registry, self.topology, self.world, clock=self.clock
        )
        self.lifecycle.set_config_reader(self._read_device_config)
        self.topology.add_remote_links(self.wireless)
        self.admission = AdmissionService(self.definitions, self.registry, self.topology)
        #: 每帧给运行时的服务推进预算。与图重建预算分开计：两者消耗的
        #: 是同一帧的时间，但一个是节点展开、一个是业务工作，不能混在一起。
        self.runtime_budget = int(runtime_budget)
        self.assembly_profile = AssemblyProfile.validate(assembly_profile)
        #: 真实存档后端（12-03）。**注入式**，与 `event_api` / `sync_events`
        #: 同一约定：给了它才有真实存档，没给则整套持久化一行都不跑，
        #: 离线测试与既有用例的行为**零差异**。
        #:
        #: 它与 `repository` 不是二选一：`repository` 是**存档边界**（可以是
        #: 内存替身），`persistence_backend` 是**引擎口子**。只给后者时，
        #: 就地包一个 `ExtraDataRepository` 同时供应两者——运行时记录的
        #: 存档路径（`NetworkRuntime.save_node_data`）与驱动器/介质走同一份。
        self.persistence_backend = persistence_backend
        #: 每帧最多写几条记录。引擎的 `SaveExtraData()` 固定开销约 39.8 KB
        #: 且按**调用次数**付（`persistence_backend.md` §3.2），所以提交要合并；
        #: 而一次写太多会在单帧里堆出尖峰，所以写也限量。
        self.persistence_batch = int(persistence_batch)
        #: 两次提交之间至少隔几帧（30 帧约 1 秒）。每个窗口把脏介质、脏接口、
        #: 网络台账（预留 / 待核对转移 / 订单簿）与终端格子里的实物**同一次**
        #: 提交，崩服后读回的是同一时刻的一组记录；也把 `SaveExtraData()`
        #: 从「物流跑着就每帧一次」压到每个窗口最多一次。
        self.persistence_interval = max(1, int(persistence_interval))
        self._persist_tick = None
        #: 上次写进存档的网络台账 / 终端库存载荷：没变就不重写。
        self._persisted_networks = {}
        self._persisted_network_sigs = {}
        self._persisted_terminals = None
        self._persisted_terminal_sig = None
        if repository is None and persistence_backend is not None:
            repository = ExtraDataRepository(persistence_backend)
        self.repository = repository
        if template_fluid_returns is not None:
            self.template_fluids = template_fluid_returns
            if getattr(self.template_fluids, "on_received", None) is None:
                self.template_fluids.on_received = self._note_template_fluid_received
        elif hasattr(self.world, "template_block_entity"):
            self.template_fluids = TemplateFluidReturns(
                self.world, on_received=self._note_template_fluid_received, repository=repository
            )
        else:
            self.template_fluids = None
        if passive_fluid_interfaces is not None:
            self.passive_fluids = passive_fluid_interfaces
            if getattr(self.passive_fluids, "on_changed", None) is None:
                self.passive_fluids.on_changed = self._note_template_fluid_received
            if getattr(self.passive_fluids, "supply_slots_of", None) is None:
                self.passive_fluids.supply_slots_of = self._passive_fluid_supply_slots
        elif hasattr(self.world, "passive_fluid_block_entity"):
            self.passive_fluids = PassiveFluidInterfaces(
                self.world,
                on_changed=self._note_template_fluid_received,
                supply_slots_of=self._passive_fluid_supply_slots,
                repository=repository,
            )
        else:
            self.passive_fluids = None
        self.persistence_enabled = repository is not None
        #: 启动恢复失败时的原因。**失败不等于没有存档**——见 `restore_persistence`。
        self.persistence_restore_error = ""
        #: 分阶段恢复的闸门（12-05）。**未接后端时立即开放**（没有存档要恢复，
        #: 加一道闸只会给没有存档的装配平白加一帧延迟）；接了后端时，
        #: 从读记录到第一次完整推进之间业务一律关闭。
        self.recovery = RecoveryGate()
        if not self.persistence_enabled:
            # 没接后端 = 没有恢复这回事。**在构造期就开放**，而不是等
            # `start()`——离线用例大量地「构造 → 直接推进运行时而从不 start」，
            # 把开放绑在 start 上会让每一张这样的用例都多欠一帧。
            self.recovery.mark_ready(0)
        #: 从存档读回、还没应用到某个运行时的网络级台账。
        #: `主控位置文本 -> 载荷`。运行时的主控一旦出现在那个位置就应用一次
        #: （预留归档、待核对转移恢复成「待核对」），之后不再重复应用。
        self.archived_networks = {}
        self._network_state_applied = set()
        #: 最近一次一致性检查的报告（`consistency_diagnostics()` 的缓存）。
        self._consistency = None
        #: 调度策略（04-03 的轮转旋钮与 04-02 的退避数值）。
        #: **全进程只有这一份对象**：跨网轮转（`RuntimeManager`）与每个网络的
        #: `SchedulerService` 都读它。各存一份的代价是
        #: `SchedulerPolicy.unresolved_report()` 报出来的数字与真正生效的
        #: 不是同一个（全局约束 7 要防的正是「用替身值悄悄定案」）。
        self.scheduler_policy = (
            scheduler_policy if scheduler_policy is not None else SchedulerPolicy()
        )
        #: 驱动器策略（R10）与介质策略（R07/R08）。同样**全进程各一份**：
        #: `unresolved_report()` 报出来的必须就是真正生效的那份数值，
        #: 各存一份的代价是诊断与实际行为对不上（全局约束 7）。
        self.driver_policy = (
            driver_policy if driver_policy is not None else DriverPolicy()
        )
        self.medium_policy = (
            medium_policy if medium_policy is not None else MediumPolicy()
        )
        #: 接口策略（R05/R04）与转移策略（R04/R05/R12）。同样**全进程各一份**：
        #: `unresolved_report()` 报出来的必须就是真正生效的那份数值。
        #: R05 是 06、09、12 共同的上游（输出缓冲容量、取消与拆除处置），
        #: 因此它们进 `policy_bundle()`，正式验收时不会漏网。
        self.port_policy = port_policy if port_policy is not None else PortPolicy()
        self.transfer_policy = (
            transfer_policy if transfer_policy is not None else TransferPolicy()
        )
        #: 样板策略（R09）。同样**全进程一份**：`unresolved_report()` 报出来的
        #: 必须就是真正生效的那份数值。
        self.pattern_policy = (
            pattern_policy if pattern_policy is not None else PatternPolicy()
        )
        #: 规划策略（R11/R04/08-04）。同样**全进程一份**。
        #: **它与样板策略是两份**：样板策略回答「这份配方里哪些输入要备料」
        #: （R09），规划策略回答「要几个批次、缺什么、按哪个口径算目标量」
        #: （R11/R04）。规划器同时持有两者，但它们的未定项各自报各自的，
        #: 合在一起会让「哪条规则在拦我」查不出来。
        self.plan_policy = (
            plan_policy if plan_policy is not None else PlanPolicy()
        )
        #: 订单策略（R04/R09 的执行侧旋钮）。同样**全进程一份**：
        #: `unresolved_report()` 报出来的必须就是真正生效的那份数值。
        #: 它与规划策略是两份——规划回答「要几个批次、缺什么」，
        #: 订单回答「一个订单占几个槽位、几个订单一块推进、返还物算不算完成」。
        self.order_policy = (
            order_policy if order_policy is not None else OrderPolicy()
        )
        #: 回流策略（R06）。**全进程一份**，理由同上面各份。
        #: **它与订单策略是两份**：订单回答「一张订单占几个槽位、几张一块推进、
        #: 返还物算不算完成」，回流回答「同一份资源同时有多个等待者时先给谁」。
        #: 两者都涉及返还物，但一个问的是「算不算数」、另一个问的是「先给谁」。
        #:
        #: **库默认是那侧的替身口径**（登记先后），于是接上 `returns_sink`
        #: 之后 DEV 档能真的走完；正式档由 `assert_assembly_ok()` 报出
        #: `return.priority` / `return.starvation` 两条未定项。取向与
        #: `BandwidthPolicy` 相同，理由写在 `ReturnPolicy` 的 docstring 里。
        if return_policy is None and returns_sink is not None:
            # 注入的接收侧自带策略时**采纳它那一份**：`returns_sink` 是
            # 真正干活的实现，诊断报出来的必须就是它生效的那个口径。
            return_policy = getattr(returns_sink, "policy", None)
        self.return_policy = (
            return_policy if return_policy is not None else ReturnPolicy()
        )
        #: 产物回流的接收侧（任务 10）。**默认是明确报「没接上」的替身**：
        #: 订单因此会停在等待产物并给出 `ORDER_RETURNS_ABSENT`，而不是
        #: 假装收到。离线测试注入具名假回流来驱动状态机（09 文档允许）；
        #: 生产装配**不接受**一个什么都不做的假实现。
        #: 这里把替身**当成默认值真的造出来**，而不是留一个 `None`：
        #: `None` 在诊断里与「接了但对象是空的」看起来一样。
        #:
        #: **默认不接线是有意的**（与 R06 的替身默认是两件事）：09 的
        #: `returns_absent` 计数、`order_view()` 与一整套用例都钉在
        #: 「库默认不假装能用」上，改它属于动 09 的可见行为。游戏内要能玩，
        #: 由 `start_server()` 显式装配 `ReturnsService`——与
        #: `EnergyPolicy.dev_stand_in()` 只出现在那一个写了理由的地方同例。
        self.returns_sink = (
            returns_sink if returns_sink is not None else AbsentReturns()
        )
        #: 容器与背包的引擎原语。**构造是安全的、调用必须在游戏里**——
        #: `EngineItemPrimitives` 把引擎 import 放在方法体内，因此离线也能
        #: 构造整条链路，只是真的去读一个箱子时会失败（那正是它该失败的时候）。
        primitives = (
            container_primitives
            if container_primitives is not None
            else EngineItemPrimitives()
        )
        stack_limit = build_stack_limit(primitives)
        #: `位置 -> 容器` 与 `玩家 -> 背包` 两个提供者。注入替身即可离线驱动
        #: 存货口/取货口的完整路径，不必进游戏。
        self.containers = (
            container_provider
            if container_provider is not None
            else EngineContainerProvider(primitives, stack_limit)
        )
        self.fluids = fluid_provider if fluid_provider is not None else RadiumFluidProvider()
        self.inventories = (
            inventory_provider
            if inventory_provider is not None
            else EngineInventoryProvider(primitives, stack_limit)
        )
        #: 合成终端的工作台集合（11-04）。**只对合成终端开口**：
        #: `accepts` 按方块型号判，别的方块拿不到工作台，于是命令侧
        #: 「这台方块没有九宫格」是一条明确拒绝，而不是凭空造一台空的。
        #: 终端库存档。面板（阶段 D）也记在这里：按对应整方块终端的那张表记，键带上面名。
        self.terminal_archive = TerminalInventoryArchive(
            self.world, self.registry, device_of=self._terminal_kind_of)
        terminal_key = self.terminal_archive.key_for if self.persistence_enabled else None
        self.workbench = WorkbenchStore(accepts=self._is_crafting_terminal, key_of=terminal_key)
        #: 样板终端的真实槽与虚拟配置（11-05）。与 `workbench` 同一地位，
        #: 三个回调各有各的必要性：
        #:
        #: - `accepts` 按方块型号判，别的方块拿不到样板槽；
        #: - `limit_of` 回答「一块样板物品能叠几个」——那是定义表的数值
        #:   （工厂样板 64），领域层不许读引擎、也不该复制一份；
        #: - `drop` 是方块被拆时把实物掉出来。**这是引擎面**，因此是回调
        #:   而不是服务引用；没有它时状态原样进孤儿索引，一件不丢。
        self.templates = TemplateStore(
            accepts=self._is_template_terminal,
            drop=self._drop_template_items,
            limit_of=self._template_stack_limit,
            name_of=template_resource_name,
            key_of=terminal_key,
        )
        self.terminal_archive.add_store(
            CRAFTING_TERMINAL_DEVICE_ID, self.workbench, "grids", "grid", WORKBENCH_SCHEMA_VERSION)
        self.terminal_archive.add_store(
            TEMPLATE_TERMINAL_DEVICE_ID, self.templates, "states", "state", TEMPLATE_SCHEMA_VERSION)
        #: 样板终端的未定口径（`crafting/terminals/template.py` 的 `TemplatePolicy`）。
        #: **全进程一份**，理由与 `crafting_policy` 相同。
        self.template_policy = TemplatePolicy()
        #: 工作台配方来源。引擎调用写在方法体里，构造它是安全的。
        self.recipes = EngineRecipeSource()
        #: 样板终端合成模式的配方来源：引擎配方再加装配仓专用配方。工作台只认上面那份。
        self.template_recipes = AssemblyRecipeSource(self.recipes)
        #: 合成终端的未定口径（文档第 8 节）。**全进程一份**：策略里的
        #: 替身数值必须与实际生效的是同一份，否则诊断报的与真正用的对不上。
        self.crafting_policy = CraftingPolicy()
        #: 九宫格的叠加上限来源，与容器那边同一份 `stack_limit`。
        self._craft_stack_limit = stack_limit
        #: 能源策略（04 的供需判定口径）。同样**全进程一份**。
        #: **库默认是保守的那一侧**：任何算不出的需求都让判定停在
        #: 「待确认」，因此默认装配下真实网络永远是 `ENERGY_UNAVAILABLE`。
        #: 游戏内 DEV 档要的是「能看出没电、能跑起来」，由 `start_server()`
        #: 显式改用 `EnergyPolicy.dev_stand_in()`——替身口径只出现在那一个
        #: 写了理由的地方，而不是默认值里。
        self.energy_policy = (
            energy_policy if energy_policy is not None else EnergyPolicy()
        )
        #: 下单预览的未定口径（11 增量）。**全进程一份**：策略里的替身
        #: 数值必须与实际生效的是同一份，否则诊断报的与真正用的对不上
        #: （同 `crafting_policy` 的理由）。
        self.preview_policy = (
            preview_policy if preview_policy is not None else PreviewPolicy()
        )
        #: 驱动器状态集合与介质权威表。**由启动层持有并注入网络服务**
        #: （架构 §3）：驱动器与介质的权威状态不能只活在某个网络的存储服务里，
        #: 网络断开、主控移除、运行时重建都不等于设备和库存消失。
        #: 它在 `admission` 之后构造，因为槽位变化要能立刻通知负载重算。
        self.drivers = StorageDriverStore(
            self.definitions,
            self.registry,
            policy=self.driver_policy,
            medium_policy=self.medium_policy,
            on_load_changed=self._note_driver_load_changed,
            on_slots_changed=self._sync_driver_mounts,
            # 驱动器那 10 格方块容器是「哪个介质在哪个槽」的**唯一权威**
            # （2026-10-04）。没有这个提供方，驱动器读不到任何槽位——
            # 与内存槽同一条纪律：读不到就报「读不到」，不当成空槽。
            containers=self.containers,
        )
        #: 接口状态集合（06）。与 `drivers` 同一地位：接口缓冲里的东西不能
        #: 因为网络断开、主控被移除或运行时重建而消失（06 验收明写
        #: 「外部物流已送入缓冲的资源仍保留」）。
        #: 它同样在 `admission` 之后构造，但**不**通知负载重算——接口的带宽
        #: 与能耗是定义表里的固定值，不随缓冲内容变化。
        self.transcribers = TranscriberService(self.drivers)
        self.storage_transfers = StorageTransferService(self.drivers)
        self.ports = PortStore(
            self.definitions,
            self.registry,
            policy=self.port_policy,
            containers=self.containers,
            fluids=self.fluids,
            migrate_facing=getattr(self.world, "migrate_item_port_facing", None),
            template_fluids=self.template_fluids,
            passive_fluids=self.passive_fluids,
        )
        if isinstance(self.containers, EngineContainerProvider):
            self.containers.accepts_put = self.ports.accepts_container_put
        #: 样板提供者状态与产物索引（07）。与 `drivers` / `ports` 同一地位：
        #: 样板装在方块容器里，它不能因为网络断开、主控被移除或运行时重建
        #: 而消失。**索引是派生的**——它每次从容器重读，因此不存档、
        #: 也不需要迁移（12 的「派生样板索引在恢复后重建」）。
        self.patterns = PatternStore(
            self.definitions,
            self.registry,
            policy=self.pattern_policy,
            containers=self.containers,
            # 07-05 的投料入口要按位置找那一份工厂服务。**传绑定方法**，
            # 因为 `self.runtimes` 这时还没构造（见 `_factory_of`）。
            factory_of=self._factory_of,
            name_of=template_resource_name,
        )
        self.patterns.assembly.on_changed = self._note_assembly_energy_changed
        #: 内存槽状态集合（2026-10-03）。与上面三份同一地位：内存条是**方块
        #: 容器里的实物**，网络断开、主控移除、运行时重建都不等于它被拔了。
        #: 它替换掉了「内存容量 = 内存槽台数 × 1024 B」那个替身
        #: （`crafting/orders/capacity.py` 的旧口径），因此**它是内存容量的唯一来源**。
        #: 读数变化时把根数推给能源（`blocks.md` 的「内存条个数 × 8 EN/t」）。
        self.memory_slots = MemorySlotStore(
            self.definitions,
            self.registry,
            containers=self.containers,
            on_load_changed=self._note_memory_load_changed,
        )
        #: 槽位模块显示（2026-11-05）：驱动器里的硬盘、内存槽里的内存条按槽
        #: 显示成模型。只读两份读数、不写任何状态；`on_slot_display` 是发送口
        #: （生产实现全服广播，见 `start_server`），不给就只记账不发。
        self.slot_displays = SlotDisplayTracker(
            self.definitions,
            self.drivers,
            self.memory_slots,
            # 测试替身的世界不一定会答朝向；答不出就按 north 画。
            facing_of=getattr(self.world, "facing_at", None),
            publish=on_slot_display,
        )
        #: 合成规划（08）。**它不是一个网络服务槽位**：规划是只读计算，
        #: 没有节点、没有生命周期、也不需要主控签发的许可。真正的调用方是
        #: 任务的 09（订单与执行），它会拿到同一个对象；在那之前，
        #: `debug_query("plan")` 是它唯一的调用路径——**只读**，不写任何状态。
        self.planner = Planner(
            self.definitions,
            policy=self.plan_policy,
            pattern_policy=self.pattern_policy,
        )
        #: 网络服务装配表。`ServiceFactory` 为**每个运行时**各造一套实例，
        #: 因此两个网络绝不共享库存或订单状态（03 验收 #4）。
        if service_factories is not None:
            self.service_factories = service_factories
        else:
            # 默认装配表 + 把上面那两份策略绑进调度与存储槽位。只覆盖这两个，
            # 其余槽位仍是默认替身（`ServiceFactory` 从默认表起步）。
            self.service_factories = ServiceFactory(
                {
                    ServiceId.SCHEDULER: _scheduler_builder(self.scheduler_policy),
                    ServiceId.STORAGE: _storage_builder(
                        self.drivers,
                        self.medium_policy,
                        self.ports,
                        self.transfer_policy,
                        self.inventories,
                        self.returns_sink,
                        workbench=self.workbench,
                        recipes=self.recipes,
                        crafting_policy=self.crafting_policy,
                        grid_stack_limit=self._craft_stack_limit,
                        templates=self.templates,
                        template_policy=self.template_policy,
                        template_recipes=self.template_recipes,
                        bucket_catalog=lambda: self._catalog_service.buckets(),
                    ),
                    ServiceId.ENERGY: _energy_builder(
                        self.energy_policy, self._energy_inputs_of),
                    ServiceId.FACTORY: _factory_builder(
                        self.order_policy,
                        self.planner,
                        self.patterns,
                        self.ports,
                        self.returns_sink,
                        self._note_factory_energy_changed,
                        self.preview_policy,
                        self.memory_slots,
                        on_order_completed=on_order_completed,
                        multiblock_capacity=self._multiblock_factory_capacity,
                        multiblock_executor=self._multiblock_execute_check,
                    ),
                }
            )
        #: 终端同步中枢（任务 11）。**它必须早于 `RuntimeManager` 构造**：
        #: 主控的命令准入探针（`session_check`）就是它的 `accepts()`，而那个
        #: 参数在下面那次构造里就要用。反过来先建运行时再回填，主控手里拿到的
        #: 会是 `None`——命令于是**全部放行**，而那是「没有这道门禁」的形状，
        #: 不是「暂时没接上」。
        #:
        #: 两个存储/上下文口子现在指向还不存在的东西（`self.runtimes`），
        #: 但它们是**绑定方法**，真正被调到时运行时早就装配好了。
        self.sync_policy = sync_policy if sync_policy is not None else SyncPolicy()
        self.session_policy = (
            session_policy if session_policy is not None else SessionPolicy()
        )
        #: 同步通道的**引擎事件模块**。注入替身即可在无引擎环境下跑通
        #: `start(bind_engine=True)`——「真机才试得出来」这件事在 01 已经吃过
        #: 一次亏（注册与注销必须能离线验证）。不注入时由适配器取真模块。
        #:
        #: 与 `player_dimension` 同一地位：都是**给适配器用的引擎口子**，
        #: 存在的理由也一样——注册路径本身要在游戏外可测。
        self.sync_events = sync_events
        #: 每网络的**显示投影**缓存（`network_id -> NetworkItemProjection`）。
        #: 惰性建、建了不拆：它只缓存样板产物键与一个版本号，没有任何引擎
        #: 引用，运行时被退役重建时靠那两个回调自动跟到新的一份。
        #: 见 `_sync_storage_of` 与 `server/storage/projection.py`。
        self._projections = {}
        self.sync = TerminalSyncHub(
            policy=self.sync_policy,
            registry=SessionRegistry(self.session_policy),
            storage_of=self._sync_storage_of,
            return_cursor=self._return_player_cursor,
            on_session_closed=self._on_terminal_session_closed,
            context_of=self._sync_context_of,
            # 手动存取命令的出口（11-03）。`submit_command` 只是
            # `application.submit` 的转发，注释写明**永不抛异常**——
            # 与 `_on_command` 对执行方的要求正好吻合，因此不必另写一层。
            submit=self.submit_command,
            # 设备总体状态（11-08/11-13）。同样是**绑定方法**，指向此刻还
            # 不存在的 `self.runtimes`——与上面两个口子同一个道理。
            status_of=self._sync_status_of,
            # 合成终端的工作台（11-04）。同样指向此刻还不存在的
            # `self.workbench`——与上面三个口子同一个道理：绑定方法
            # 在调用时才查属性。
            craft_of=self._sync_craft_of,
            # 样板终端的真实槽与虚拟配置（11-05）。同样指向此刻还不存在的
            # `self.templates`——绑定方法在调用时才查属性。
            template_of=self._sync_template_of,
            # 工厂终端的订单视图（11-06）。**收网络标识**，不是设备引用：
            # 订单属于网络（见 `_sync_order_of`）。
            order_of=self._sync_order_of,
            # 下单预览（11 增量）。同样收网络标识：预览是每网络一份的，
            # 「哪条会话在看哪一份」由预览服务按 `session_id` 回答。
            preview_of=self._sync_preview_of,
            # 接口设备的配置视图（11-07）。**收设备引用**，与 `status_of`
            # 同一地位——配置是那台设备自己的，不是网络的。
            port_of=self._sync_port_of,
            # 设备界面上的数（2026-11-18）：网络供能、本机耗能、进度与数据行。收设备引用。
            info_of=self._sync_info_of,
        )
        if session_check is None:
            # 注入值优先：离线测试与 05/08 的既有用例会自己传探针，
            # 覆盖它属于改别人的可见行为。没传时接上会话表——这就是
            # 计划里「组合根注入 `lambda source: hub.accepts(source)`」那一步，
            # 写成绑定方法而不是 lambda：两者的可调用性相同，但绑定方法在
            # 诊断里认得出是谁。
            session_check = self.sync.accepts
        #: `publish_budget_keys` 这类同步预算**不另开一个构造参数**：
        #: `SyncPolicy` 已经带着它们，注入 `sync_policy` 就是唯一的旋钮。
        #: 同一个数字有两个入口时，`unresolved_report()` 报出来的与真正
        #: 生效的迟早不是同一个（全局约束 7 要防的正是这个）。
        self._epochs = {}
        self._next_epoch = 1

        # 运行时管理器**必须在 `AdmissionService` 之后构造**：两者都订阅
        # 拓扑发布，准入先订阅才能保证每次发布时带宽判定已按新版本刷新过，
        # 而运行时在同一帧内读到的就是刷新后的结论。
        self.runtimes = RuntimeManager(
            self.definitions,
            self.registry,
            self.catalog,
            self.topology,
            self.admission,
            profile=self.assembly_profile,
            factories=self.service_factories,
            ledger_policy=dedup_policy,
            session_check=session_check,
            repository=repository,
            scheduler_policy=self.scheduler_policy,
            recovery_gate=self.recovery,
            status_postprocess=self._refine_multiblock_port_status,
            wireless_resolver=self._resolve_wireless_ref,
        )
        self.application = ApplicationService(
            self.runtimes,
            self.topology,
            self.admission,
            registry=self.registry,
            profile=self.assembly_profile,
            # 接口状态与样板状态只用于 `debug_query("port"/"pattern")`
            # 这两条只读诊断路径（全局约束 9：设备离线时仍可查看诊断）。
            # 业务命令照样只能走主控——门面这一侧没有任何写入入口。
            ports=self.ports,
            patterns=self.patterns,
            # 规划只读入口（08）。**它连写入的能力都没有**：规划器没有改库存
            # 的接口，因此「调试入口变成旁路」这件事在这里是结构性的不可能。
            planner=self.planner,
        )
        #: 引擎事件 API。注入替身即可在无引擎环境跑通真实的 `bind()` 路径，
        #: 从而验证注册与注销，而不用进游戏试。
        #:
        #: `patterns` 作为容器变更的接收方传进去（鸭子类型，见适配器的说明）。
        #: **样板状态必须早于这里构造**：绑定期间就会注册容器监听器，
        #: 而它们一触发就要找得到接收方。
        from .adapters.channels.multiblock_ui import MultiblockUiService
        self.multiblock_ui = MultiblockUiService(self)
        self._mb_ui_bound = False
        self._engine_bound = False
        self._mb_port_slot_factory = None
        #: {core_key: (comp_id, medium_id, port_key)}
        self._mb_singularity_mounts = {}
        #: {core_key: port_key}
        self._mb_nano_providers = {}
        #: {core_key: port_key}
        self._mb_industrial_providers = {}
        #: 多方块桥接/端口选路/基带面/邻居缓存与脏容器集（零开销跳过无变化帧）
        self._mb_nano_bridge_sig = {}
        self._mb_industrial_bridge_sig = {}
        self._mb_port_select_key = None
        self._mb_port_select_cache = {}
        self._mb_baseband_faces_key = None
        self._mb_baseband_faces_cache = {}
        self._mb_link_cache_key = None
        self._mb_link_cache = {}
        self._mb_topology_sync_key = None
        self._dirty_mb_containers = set()
        self._mb_initial_drain_done = False
        self.event_binder = ServerEventBinder(
            self.queue,
            self.world,
            self.registry,
            self.definitions,
            clock=self.clock,
            event_api=event_api,
            energy_inputs=self.energy_inputs,
            template_fluids=self.template_fluids,
            passive_fluids=self.passive_fluids,
            production=self.production,
            multiblocks=self.multiblocks,
            open_multiblock_ui=self._open_multiblock_ui,
            open_multiblock_port_ui=self._open_multiblock_port_ui,
            open_multiblock_container_ui=self._open_multiblock_container_ui,
            on_multiblock_container_changed=self._on_multiblock_container_changed,
            on_wireless_terminal_use=self._handle_wireless_terminal_use,
            on_remote_modem_inspect=self._inspect_remote_modem,
            patterns=self.patterns,
            memory_slots=self.memory_slots,
            # 驱动器槽位的容器事件（2026-10-04）：玩家往驱动器里放/取介质物品时
            # 标脏，并拒收非介质物品。三条链路共用同一份鸭子契约。
            drivers=self.drivers,
            ports=self.ports,
            # 玩家维度解析同样可注入：自定义容器的玩家事件不带维度，
            # 而插槽拒收挂在那条路径上——不注入的话它只能进游戏试。
            # 同一个解析器也交给同步端口（见下面 `AdapterSyncPort` 那一段）。
            player_dimension=player_dimension,
        )
        # 同步端口在这里才建：它要拿 `event_binder` 去注册监听器（注册本身
        # 发生在 `start()`，这里只组装）。**构造端口不碰引擎**——引擎 import
        # 全在方法体内，因此离线装配照样能走到这一行。
        #:
        #: **维度解析与 `ServerEventBinder` 共用同一份**（同一个构造参数接两处）。
        #: 「这个玩家在哪个维度」只有一个答案，两处各接一个的话，注入替身时
        #: 只换其中一个，就会出现「容器事件认为他在 A、会话校验认为他在 B」——
        #: 而两个症状都长成「有时不好使」，没法查。位置只此一处用，因此它是
        #: 独立参数；不注入时取引擎实现。
        self.sync_port = AdapterSyncPort(
            self.event_binder,
            events=self.sync_events,
            player_dimension=player_dimension,
            player_position=player_position,
        )
        self.sync.attach(self.sync_port)
        #: 光缆的精确交互（阶段 C，13 §6）：客户端只提交意图，校验、求交与分派在
        #: `CableIntentService`。通道与同步通道共用同一个事件模块注入点与同一本注册账，
        #: 玩家维度与坐标也与它共用同一份解析（理由同上）。
        self.cable_intent_port = CableIntentPort(
            self.event_binder,
            events=self.sync_events,
            player_dimension=player_dimension,
            player_position=player_position,
        )
        #: 伪原版交互的服务端一半（`server/interaction/`）：扣 / 退 / 给物品与放置音效，扳手与
        #: 面板共用一份；服务端再拦一道原版物品使用的规则表挂在 `event_binder.use_guard`。
        #: 音效走引擎出口（`adapters.engine_play_sound`），测试替换 `place_feedback.play_sound`。
        self.item_exchange = ItemExchange(self.cable_intent_port, self.world)
        self.wireless_terminals.items = self.item_exchange
        self.place_feedback = PlaceFeedback(play_sound=engine_play_sound)
        self.cable_intents = CableIntentService(
            self.definitions,
            self.registry,
            self.catalog,
            self.cables,
            self.world,
            self.cable_intent_port,
            self.lifecycle,
            # 距离口径与终端会话同一条（`SessionPolicy.max_interaction_distance`）
            reach=self._within_reach,
            push_event=self.push,
            clock=self.clock,
            items=self.item_exchange,
            before_remove=self._before_wrench_remove,
        )
        #: 光缆面板（阶段 D，13 §7）：「挂面板」「底座换光缆」两个动作登记进同一张分派表；
        #: 打开面板登记进事件适配器的右键开界面入口（`event_binder.openers`，与整方块终端同一个
        #: 入口、同一个限速与推屏），拦截规则登记进 `event_binder.use_guard`；面板外观的读数交给
        #: 槽位模块显示那一条通道；按面数据一变就让外观与终端库存跟上。
        self.panels = PanelService(
            self.definitions,
            self.registry,
            self.catalog,
            self.cables,
            self.world,
            self.cable_intent_port,
            items=self.item_exchange,
            feedback=self.place_feedback,
        )
        self.panels.register(
            self.cable_intents,
            guard=self.event_binder.use_guard,
            openers=self.event_binder.openers,
        )
        self.slot_displays.panels = self.panels.display_values
        self.cables.on_faces_changed = self._on_cable_faces_changed
        self.remote_modems = RemoteModemService(
            self.definitions,
            self.registry,
            self.topology,
            self.multiblocks,
            world=self.world,
            persist_world=lambda: self._engine_bound or not isinstance(self.world, ToolDeltaWorldAdapter),
        )
        self.topology.add_remote_links(self.remote_modems)
        self.topology.set_modem_provider(self.remote_modems)
        #: P2P 网络隧道（2026-11-13）：频率索引是拓扑的另一份远程连边，准入按它把关隧道后面的
        #: 设备；配置卡的两个动作登记进同一张意图分派表。无线连接工具同一张表。
        self.tunnels = TunnelService(
            self.definitions,
            self.registry,
            self.catalog,
            self.topology,
            self.panels,
            items=self.item_exchange,
            multiblocks=self.multiblocks,
            remote_modems=self.remote_modems,
        )
        self.tunnels.register(self.cable_intents)
        self.topology.add_remote_links(self.tunnels)
        self.admission.set_tunnels(self.tunnels)
        self.wireless.items = self.item_exchange
        self.wireless.register(self.cable_intents)
        from .adapters.channels.multiblock_hologram import register_multiblock_hologram
        register_multiblock_hologram(self)
        from .network.view_graph import ViewGraph
        from .network.viewer import NetworkViewer
        from ..common.definitions import NETWORK_VISUALIZER_ID
        self.network_viewer = NetworkViewer(
            ViewGraph(self.definitions, self.registry, self.catalog, self.topology, self.admission,
                      self.tunnels, self.runtimes.device_status),
            self.cable_intents, self.cable_intent_port)
        # 网络开、关、换主控也改颜色与在线结论：与拓扑、带宽一样标脏。
        self.runtimes.add_listener(self.network_viewer.mark_dirty)
        # 手持网络查看器：物品使用与方块交互都取消（连原版箱子、门也不开），只做查看。
        self.event_binder.use_guard.forbid("network_view", items=[NETWORK_VISUALIZER_ID],
                                          unless_sneaking=False, block_use=True)
        # 手持物品右键生产机器：只开界面，不放方块、不用物品（下蹲照常）。
        self.event_binder.use_guard.forbid("production", blocks=[spec.id for spec in MACHINE_BLOCKS])
        # 手持物品右键多方块核心：触发诊断/快捷投喂，不把方块直接叠在核心上（下蹲照常）。
        from ..common.multiblock_palette import CORE_BLOCK_IDS
        self.event_binder.use_guard.forbid("multiblock_core", blocks=sorted(CORE_BLOCK_IDS))
        #: 设备的在线 / 离线外观（2026-11-13）：整方块设备写方块状态 `endernet:status`，面板换离线
        #: 屏幕（面板外观读数加偏移）。结论取设备状态，与设备界面同一个；拓扑、带宽、运行时一变就全部
        #: 重算，此外每帧轮转复查几台（够不够电没有通知）。
        self.status_looks = StatusLooks(
            self.definitions,
            self.registry,
            self.catalog,
            self.world,
            status_of=self.runtimes.device_status,
            conflict_of=self._controller_conflict,
            mark_panels=self.slot_displays.mark_panels,
            sweep=2,
        )
        self.panels.offline_of = self.status_looks.panel_offline
        self.topology.add_listener(self.status_looks.mark_all)
        self.admission.add_listener(self.status_looks.mark_all)
        self.runtimes.add_listener(self.status_looks.mark_all)
        # 运行时状态变化的消费者（任务 11）。挂在这里而不是让 sync 自己订阅：
        # `_emit` 的订阅者顺序按注册先后走，而这一步在**装配期**完成，
        # 与 04/05 那些消费者一样是固定的、可复现的顺序。
        self.runtimes.add_listener(self._on_runtime_change)
        self.admission.add_listener(self._on_driver_admission_changed)
        # 生命周期把变化发布到这里，这是**唯一**出口：
        # 事件处理与启动补查/手动重扫都走它，不会有一条路径绕过去。
        self.lifecycle.set_change_sink(self._emit)

        self.started = False
        self.tick_count = 0
        self.max_tick_errors = int(max_tick_errors)
        self.tick_errors = []
        self.tick_error_count = 0
        self._backfill_generator = None
        #: 一次性补查是否已跑完。区块发现主要靠 CHUNK_LOADED 事件，
        #: 补查只是兜底与手动重扫入口，因此跑完就不再重建。
        self._backfill_finished = False
        self._change_counts = {}
        self._change_overflow = 0
        if change_sink is None:
            self._recent_changes = []
        else:
            self._recent_changes = None

    # -- 生命周期 ------------------------------------------------------

    def start(self, bind_engine=True):
        # type: (bool) -> None
        """启动。

        `bind_engine=False` 时**完全不碰引擎**：不注册白名单、不注册监听器。
        离线环境下 `tooldelta.events` 无法导入（它依赖 mod.client.extraClientApi），
        因此这条路径必须在导入之前就分开。
        """
        if self.started:
            return
        # **恢复必须在区块发现之前。** 区块加载会带来本模组方块，
        # 每一个都走 `_emit` → `drivers.observe(ADDED)` → `ensure()`；
        # 等那些跑完再恢复，槽位就已经在空状态上建好了，介质得靠
        # 「权威槽位里没有它」那条路径被反复卸挂。先读记录，随后
        # 区块发现幂等接管，才不会造出第二份。
        # 12-05 的阶段一：读持久数据（`restore_persistence`）。
        # **只有接了后端才进恢复流程**：没有存档要恢复时闸门在构造期就开着，
        # 这里再 `begin()` 一次会把已经开放的业务重新关上一帧。
        if self.persistence_enabled:
            self.recovery.begin()
        self.restore_persistence()
        if bind_engine:
            if self._multiblock_keepalive is not None and hasattr(self._multiblock_keepalive, "cleanup_stale"):
                self._multiblock_keepalive.cleanup_stale()
            # 顺序是有意的：先把本模组方块加入移除事件白名单，再注册监听器，
            # 否则启动瞬间的拆除事件会被引擎直接丢掉。
            self.event_binder.register_remove_whitelist()
            self.event_binder.bind()
            self._bind_tick_driver()
            # 同步通道的两个监听器（任务 11）。**与上面同一批注册**：
            # 走 `event_binder` 的账本，`stop()` 才会把它们一并注销；
            # 另开一份账本的代价是热重载后同一个包被处理两次。
            self.sync_port.listen(self._on_sync_request)
            self.sync_port.on_player_leave(self._on_player_leave)
            # 光缆交互意图（阶段 C）：同一本注册账，`stop()` 一并注销。
            self.cable_intent_port.listen(self.cable_intents.handle)
            from .adapters.channels.network_view import bind_viewer
            bind_viewer(self.event_binder, self.network_viewer, self.sync_events)
            from .adapters.channels.multiblock_vfx import bind_multiblock_vfx
            bind_multiblock_vfx(self.event_binder, self, self.sync_events)
            from .adapters.channels.multiblock_hologram import bind_multiblock_hologram
            bind_multiblock_hologram(self.event_binder, self, self.sync_events)
            from .adapters.channels.multiblock_ui import bind_multiblock_ui
            bind_multiblock_ui(self.event_binder, self, self.sync_events)
            from .adapters.channels.item_catalog import bind_catalog
            self._catalog_service = bind_catalog(self.event_binder, self.sync_events)
            from .adapters.channels.slot_display import bind_slot_display
            self._slot_display_requests = bind_slot_display(
                self.event_binder, self.slot_displays, self.sync_events
            )
            self._mb_ui_bound = True
            self._engine_bound = True
            self.transcribers.idle_refresh_interval = 15
            if self.template_recipes is not None:
                self.patterns.assembly.verify_recipe = self._verify_crafting_pattern
            bind_production(self.event_binder, self.production, self.sync_events)
            if hasattr(self.sync_port, "on_player_join") and hasattr(self.inventories, "cursor_of"):
                self.sync_port.on_player_join(self._return_player_cursor)
            if hasattr(self.sync_port, "on_player_death") and hasattr(self.inventories, "cursor_of"):
                self.sync_port.on_player_death(self._on_cursor_death, self._return_player_cursor)
            if self.template_fluids is not None:
                self.template_fluids.discover()
            if self.passive_fluids is not None:
                self.passive_fluids.discover()
        self._backfill_generator = None
        self._backfill_finished = False
        # 启动时全量标脏：注册表里可能已有记录（重启、手动重扫），
        # 图必须由它们重新推导，而不是沿用上一轮的内存状态。
        self.topology.mark_all_dirty()
        self.started = True

    def _bind_tick_driver(self):
        """把 `OnScriptTickServer` 接到 `tick()` 上。

        **没有这一步整条链路是死的**：事件会一直入队，但没人消费。
        （真机验证时就是这么发现的——事件计数一直在涨，而 `ticks` 恒为 0。）

        任务 01 只负责「入队 → 消费 → 产生设备变化」这一段。
        把 tick 变成有预算、可轮转、可休眠的调度属于任务 04：
        届时由调度器调用 `tick()`，这里改成不注册即可，领域代码不受影响。

        注册走 `event_binder.register()`，因此 `stop()` 时会和其他监听器
        一起被注销。早先这个回调**完全没被注销**——同进程内 stop 再 start
        会让每帧推进两次。
        """
        api = self.event_binder.require_api()

        def _drive(_event):
            self.drive_once()

        self.event_binder.register(api.OnScriptTickServer, _drive)

    def drive_once(self):
        # type: () -> None
        """推进一帧：**先走时钟，再走业务**。异常只记录不抛出。

        **时钟只在这里前进一步。** 引擎每帧调用一次 `OnScriptTickServer`，
        因此 `LogicalClock` 的读数就是「引擎帧序」。放在这个回调里而不是
        「消费队列里的 `SCRIPT_TICK` 事件」，是因为后者受三件事影响而这三件
        都不可靠：`drain_limit`（一次区块加载的积压就能让时钟停走，而
        `tick_count` 照走，于是有了两套「帧」）、队列空时仍会推进别的步骤、
        以及同帧两个 `OnScriptTickServer` 监听器的注册顺序。放在这里，
        无论谁先谁后，每帧都恰好推进一次。

        `tick()` **自己不动时钟**：离线测试直接调 `tick()` 就是为了精确
        控制时间（04 验收要的「假时钟」入口）。

        异常只记录不抛出：引擎会以每秒数十次的频率调用它，任何一次抛出都会
        变成刷屏日志，而且会让后续帧全部失效。诊断里能看到 `tick_errors`。
        """
        import traceback

        self.clock.advance()
        try:
            self.tick()
        except Exception:
            self._record_tick_error(traceback.format_exc())

    def _record_tick_error(self, formatted):
        # type: (str) -> None
        self.tick_error_count += 1
        # 只保留前若干条完整堆栈，避免一次持续故障把内存吃光。
        if len(self.tick_errors) < self.max_tick_errors:
            self.tick_errors.append(formatted)

    def stop(self):
        # type: () -> None
        """显式销毁。要求 hot reload 与退出时不残留监听器与待办。"""
        if not self.started:
            return
        # 提交点放在这里，**在所有 `mark_all_unloaded` 之前**：那时内容还
        # 加载着、脏集合还没被清，正要落盘的就是刚刚算完的那一版。
        # 放在最后会丢掉停机前最后一帧的改动。
        self.flush_persistence()
        self.multiblocks.stop()
        self._mb_coupler_masters.clear()
        self._mb_port_demands.clear()
        self._mb_energy_comps.clear()
        self._mb_singularity_mounts.clear()
        self._mb_nano_providers.clear()
        self._mb_industrial_providers.clear()
        self._mb_ui_bound = False
        self._engine_bound = False
        if self.multiblock_ui is not None:
            self.multiblock_ui.watchers.clear()
            self.multiblock_ui._last_sent.clear()
        if self._multiblock_keepalive is not None and hasattr(self._multiblock_keepalive, "cleanup_stale"):
            self._multiblock_keepalive.cleanup_stale()
        self.production.close()
        if self.energy_inputs is not None:
            self.energy_inputs.close()
        self._energy_nodes.clear()
        if self.template_fluids is not None:
            self.template_fluids.close()
        self._template_fluid_nodes.clear()
        if self.passive_fluids is not None:
            self.passive_fluids.close()
        self._passive_fluid_nodes.clear()
        self._fluid_wakes.clear()
        self.event_binder.unbind()
        self._invalidate_fluid_ports()
        # 会话与订阅缓存一并丢掉。**监听器已经注销了，但订阅表还活着**——
        # 留着它的症状不是报错，而是下一次 `start()` 时发布窗口以为还有人在看，
        # 于是对着一批早已离线的玩家组包。
        self.sync.shutdown()
        self.network_viewer.shutdown()
        self.queue.clear()
        # 光缆排着要重算的格子同理：重启后区块重新加载会再排。
        self.cables.reset()
        # 停机时把未处理的唤醒信号也丢掉：它们是「这一帧该醒醒了」，
        # 留着会在下次启动的第一帧集中投递一批早已过期的信号。
        self.event_binder.clear_wakes()
        # 驱动器与介质只标为未加载：**不写仓库、不清内容**。介质的内容是
        # 玩家资产，停机不是「把它们丢了」的时机（写盘由任务 12 决定）。
        # 接口同理：缓冲里的东西是**外部物流送进来的**，停机更不能丢。
        self.drivers.mark_all_unloaded()
        self.ports.mark_all_unloaded()
        self.patterns.mark_all_unloaded()
        # 内存槽同理：**不清读数、不写任何一份存档**。内存条是容器里的实物，
        # 停机不是「把它们拔了」的时机。
        self.memory_slots.mark_all_unloaded()
        self._backfill_generator = None
        self._backfill_finished = False
        self.started = False

    # -- 推进 ----------------------------------------------------------

    def tick(self):
        # type: () -> dict
        """推进一次：先补查，再消费事件。

        补查与事件消费都在**单帧内限量**：一次世界加载可能带来上千个区块，
        不做限量会直接卡住服务端主线程。
        """
        if not self.started:
            raise RuntimeError("bootstrap 未启动")

        self.tick_count += 1
        # 恢复未读完时不得发现新设备：驱动器一经发现就会给空白盘发号并写回实体槽。
        # 保留事件，让读取故障排除后仍能按原顺序补查。
        if self.persistence_restore_error:
            backfilled, drained, changes = 0, 0, ()
        else:
            backfilled = self._advance_backfill()
            drained, changes = self._drain_events()
        # 12-05 的阶段二..七：设备已由上面的补查/事件消费对过账（区块发现
        # 带来的设备注册就在这一步），此后才可以开放业务。
        # **必须在 `topology.advance` 之前**：拓扑发布会立刻触发运行时同步
        # 与 `open_if_ready`，那时闸门若还关着，第一帧就白白被拒一次——
        # 而拓扑若确实还没重建完，`open_if_ready` 会照旧以「分量正在重建」
        # 把运行时关着，与本闸门无关。
        self._finish_recovery()
        # 事件消费完再刷新多方块脏区并把端口主控/动态带宽同步进注册表，再由拓扑统一重建，
        # 保证光缆连接臂、主控冲突、旧控制器红灯与普通设备在线态在同一帧全部收敛。
        mb_scanned = self.multiblocks.detector.flush_dirty()
        topo_ver_before = self.topology.version
        topo_sync_key = (
            topo_ver_before,
            self.multiblocks.structure_revision,
            len(self.registry._by_node),
        )
        if mb_scanned > 0 or topo_sync_key != self._mb_topology_sync_key:
            self._sync_multiblock_ports_to_topology()
            self._mb_topology_sync_key = topo_sync_key
        rebuild = self.topology.advance(self.rebuild_steps_per_tick)
        # 拓扑推进后立即按最新连通分量重选多方块主网络端口并同步动态带宽，消除同帧 0u 旁路与跨帧漂移。
        if getattr(rebuild, "published", False) or mb_scanned > 0 or self.topology.version != topo_ver_before:
            self._sync_multiblock_port_demands()
            self._mb_topology_sync_key = (
                self.topology.version,
                self.multiblocks.structure_revision,
                len(self.registry._by_node),
            )
        # 光缆的方块状态紧跟拓扑发布（13 §5「拓扑重建发布后」）：事实来源是拓扑，
        # 方块状态只是外观；按帧限量，只在变了时写。
        cable_cells = self.cables.advance(self.clock.current_tick())
        # 无线连接器的方块实体重读（区块刚加载时读不到的那几台），同光缆的节奏
        self.wireless.advance(self.clock.current_tick())
        # 唤醒投递必须夹在**重建之后、推进之前**：放前面会丢掉「本帧刚放下、
        # 运行时还没同步成员」的设备（它的 lane 还不存在）；放后面则本帧
        # 白等一帧。集合为空时 `take_wakes()` 是 O(1)，空闲帧几乎不花钱。
        wakes = self.event_binder.take_wakes()
        delivered = self.runtimes.deliver_wakes(wakes) if wakes else 0
        delivered += self._wake_template_fluid_ports()
        # 重建之后才推进运行时：发布 → 运行时同步（含主控绑定与服务挂载）
        # → 服务推进。顺序不能倒——先在旧图上推进服务，等于让它们按已经
        # 不成立的归属动手。
        # 恢复等待者必须早于接口回流和订单推进，避免首帧产物无人认领。
        network_states_applied = self._apply_archived_network_states()
        self.transcribers.prepare(self.clock.current_tick(), self._transcriber_energy)
        self.storage_transfers.prepare(self.clock.current_tick(), self._transcriber_energy)
        self._sync_template_fluids()
        self._sync_passive_fluids()
        if self._engine_bound:
            from .adapters.multiblock import drain_port_containers
            if not self._mb_initial_drain_done:
                self._mb_initial_drain_done = True
                drain_port_containers(self.multiblocks, slot_factory=self._mb_port_slot_factory)
                self._dirty_mb_containers.clear()
            else:
                dirty_mb = self._dirty_mb_containers
                self._dirty_mb_containers = set()
                drain_port_containers(
                    self.multiblocks,
                    slot_factory=self._mb_port_slot_factory,
                    dirty_cores=dirty_mb,
                    sweep_tick=self.tick_count,
                )
        elif self._mb_port_slot_factory is not None and (self.tick_count % 5 == 0):
            from .adapters.multiblock import drain_port_containers
            drain_port_containers(self.multiblocks, slot_factory=self._mb_port_slot_factory)
        self._multiblock_ctx_cache = self._settle_multiblock_networks(
            settle_inputs=self._settle_input_power
        )
        multiblock_tick = self.multiblocks.tick(
            network_context_fn=self._multiblock_network_context
        )
        self._sync_multiblock_bridges()
        self.remote_modems.sync_allocations(admission=self.admission)
        self._publish_multiblock_vfx()
        if self.multiblock_ui is not None:
            self.multiblock_ui.tick()
        service_steps = self.runtimes.tick(self.runtime_budget, self._tick_context())
        self._sync_quantum_active_slots()
        # 在线 / 离线外观紧跟运行时推进：本帧的网络状态算完了再写方块状态；面板外观的变化
        # 由帧尾的槽位模块显示发出去
        looks = self.status_looks.advance()
        # 发布窗口**紧跟运行时推进**（任务 11-02）：提交发生在 `runtimes.tick`
        # 内，取脏键放其后，窗口才看得见本帧提交。放前面会让本帧的提交等到
        # 下一帧才发布——那不是错，只是白慢一拍；放后面则更快。位置不能挪。
        #
        # 没有订阅者的网络连碰都不碰（`tick()` 只遍历有会话的网络），
        # 因此那句「无人订阅时 `take_dirty_keys()` 不会被调用」继续成立。
        self.transcribers.execute(self.clock.current_tick(), self._transcriber_online)
        self.storage_transfers.execute(self.clock.current_tick(), self._transcriber_online,
                                       self._storage_transfer_storage)
        published = self.sync.tick()
        self.network_viewer.advance()
        # 样板槽的重读放在最后：它读的是方块容器，与网络服务不相干。
        # **注意容器事件不走这里的队列**：它们是引擎监听器，由适配器在
        # 引擎派发时直接 `mark_dirty`，因此到达时刻与这一帧的推进无关。
        # `advance` 只负责「够了静默期就重读」，放在帧尾是为了让它成为
        # 本帧最后一个动作——语义上「本帧的账都算完了，再去看看容器」。
        pattern_reads = self.patterns.advance(self.clock.current_tick())
        # 内存槽的重读同为帧尾动作、同样读方块容器。**它必须在本帧的服务
        # 推进之后**：容量是下一帧 `refresh_capacity()` 的事，本帧的服务
        # 推进用的是本帧开头那份容量，这一点与样板索引一致（都晚一帧）。
        memory_reads = self.memory_slots.advance(self.clock.current_tick())
        # 驱动器槽位同为零存读数（2026-10-04）：方块容器是「哪个介质在哪个槽」
        # 的唯一权威，重读即恢复。**放在内存槽之后**：两者都读方块容器、
        # 都不依赖本帧的网络账；槽位变更在读数完成后同步到所属网络。
        driver_reads = self.drivers.advance(self.clock.current_tick())
        # 槽位模块显示紧跟两份读数：本帧读出的变化本帧就发出去。
        # 它只比各台设备的 `revision`，空闲帧的代价是遍历一遍两张状态表。
        slot_displays = self.slot_displays.advance()
        # 展示行（容量 Lore）写回排在读数之后：先知道槽里有什么、内容是什么，
        # 再决定要写什么。它自己有去抖与预算，空闲帧的代价是遍历一遍待办表。
        display_writes = self.drivers.advance_display()
        # 落盘是**本帧最后一个动作**，与上面几条同一理由：本帧服务的账、
        # 样板的账、内存的账都算完了，再决定哪些要写出去。
        persisted = self.advance_persistence()

        return {
            "tick": self.tick_count,
            "backfilled_chunks": backfilled,
            #: 本帧消费的事件条数——它才是受 `drain_limit` 约束的量
            "events_drained": drained,
            #: 事件翻译出的设备变化条数。一次放置通常不止一条变化
            #: （放下本身 + 邻接设备需要标脏），因此两者不相等。
            "changes": len(changes),
            #: 本帧展开的图节点数与重建完成的分量数，供预算观测
            "topology_steps": rebuild.steps,
            "components_rebuilt": rebuild.components_rebuilt,
            "topology_version": self.topology.version,
            #: 本帧重算了几格光缆的方块状态（阶段 C）。恒为 0 是正常的——只在放下、
            #: 区块加载、邻居变化与扳手操作之后才有。
            "cable_cells": cable_cells,
            #: 本帧算了几格设备外观（在线 / 离线，2026-11-13）
            "status_looks": looks,
            #: 本帧服务推进消耗的工作量（03）。受 `runtime_budget` 约束；
            #: 调度器落地后它不再恒为 0——有到期任务时才会有消耗。
            "service_steps": service_steps,
            #: 本帧送达的唤醒信号数（04-02）。未命中不报错，见 `deliver_wakes`。
            "wakes": delivered,
            #: 本帧同步窗口取走的脏物品键数（11-02）。恒为 0 是正常的——
            #: 没有终端订阅、或本帧没有任何物品提交时都是 0。**它不等于
            #: 「没发包」**：快照分片与暂存增量补发不经过窗口，走的是会话
            #: 自己的传输进度（见 `sync.diagnostics()`）。
            "sync_published": published,
            #: 本帧重读了几台样板提供者（07）。恒为 0 是正常的——
            #: 只有收到容器变更且过了静默期才会读。
            "pattern_reads": pattern_reads,
            #: 本帧重读了几台内存槽（2026-10-03）。口径同 `pattern_reads`。
            "memory_reads": memory_reads,
            #: 本帧重读了几台驱动器、写回了几件介质物品的展示行（2026-10-04）。
            #: 口径同上；`display_writes` 恒为 0 是正常的（显示不变就跳过）。
            "driver_reads": driver_reads,
            "display_writes": display_writes,
            #: 本帧广播了几台设备的槽位模块读数。恒为 0 是正常的——只在插拔时发。
            "slot_displays": slot_displays,
            "multiblocks_scanned": mb_scanned + multiblock_tick.get("scanned", 0),
            #: 本帧写进存档的记录数与提交次数（12-03）。恒为 0 是正常的——
            #: 没有脏记录时一次 `SaveExtraData()` 都不发。
            "persisted_records": persisted["records"],
            "persisted_commits": persisted["commits"],
            #: 本帧应用了几份网络级台账（12-04/12-05）。恒为 0 是正常的——
            #: 只在某张网络的主控第一次出现时应用一次。
            "network_states_applied": network_states_applied,
            "runtimes": len(self.runtimes.runtimes()),
            "queue": self.queue.stats(),
        }

    # -- 持久化（12-03）------------------------------------------------

    def restore_persistence(self):
        # type: () -> dict
        """启动时读回驱动器/介质、接口、网络级台账。**没接后端时是空操作。**

        失败时**拒绝继续、也不清任何内存状态**，并把原因留在诊断里。
        把读不出的存档当成空存档继续，是最坏的一种处置：随后每一次
        `save_to_repository` 都会把读不出的那部分覆盖掉——那正是
        「未知新版本被当作空库存」的整机版本。

        三份记录**一次读完**（12-05 的阶段一）：驱动器的槽位会决定接口缓冲
        挂在哪些位置上、网络台账里的预留又引用着哪些介质，分开读会让
        「读到一半」变成一个没有名字的中间态。
        """
        if not self.persistence_enabled:
            return {"enabled": False, "ok": True, "detail": ""}
        try:
            stats = {
                "drivers": self.drivers.restore_from_repository(self.repository),
                "ports": self.ports.restore_from_repository(self.repository),
                "networks": self._restore_network_records(),
                "terminal_inventories": self.terminal_archive.restore(self.repository),
            }
        except Exception as error:
            self.persistence_restore_error = "%s: %s" % (type(error).__name__, error)
            self.recovery.note_restored(False, self.persistence_restore_error)
            return {"enabled": True, "ok": False, "detail": self.persistence_restore_error}
        self.persistence_restore_error = ""
        # 恢复成功之后才切持久 ID 发号：水位要抬到存档里已有的最大序号之上。
        self.drivers.use_durable_ids()
        self.recovery.note_restored(
            True, "驱动器 %d、接口 %d、网络台账 %d"
            % (
                stats["drivers"].get("drivers", 0),
                stats["ports"].get("ports", 0),
                stats["networks"],
            )
        )
        return {"enabled": True, "ok": True, "detail": "", "stats": stats}

    def _restore_network_records(self):
        # type: () -> int
        """把网络级台账读进 `archived_networks`，**先不应用到任何运行时**。

        此时运行时还没建（它们是拓扑重建之后才出现的），因此这里只负责
        「读回来、放在手边」；真正应用发生在某张网络的主控出现的那一刻
        （见 `_apply_archived_network_states`）。
        """
        count = 0
        for record_id in self.repository.list_ids(NETWORK_RECORD_KIND):
            record = self.repository.load(NETWORK_RECORD_KIND, record_id)
            if record is None:
                raise ValueError("missing network record: %s" % record_id)
            archive = dict(record.payload)
            reason = ""
            if record.read_only:
                reason = "unsupported network record version: %s" % record.schema_version
            elif archive.get("schema_version") != NETWORK_STATE_SCHEMA_VERSION:
                reason = "unsupported network state version: %r" % archive.get("schema_version")
            archive["_read_only"] = bool(reason)
            self.archived_networks[record_id] = archive
            self.recovery.network_blockers[record_id] = reason or "等待恢复网络台账"
            count += 1
        return count

    def _apply_archived_network_states(self):
        # type: () -> int
        """把存档里的网络台账应用到刚出现的主控所在的那张网络上。

        **每张网络只应用一次**（按主控位置文本去重）。应用的内容按
        先恢复订单，再恢复有主的预留；无主预留归档，待核对转移不重放。
        """
        if self.persistence_restore_error:
            return 0
        applied = 0
        for runtime in self.runtimes.runtimes():
            master = runtime.master
            if master is None:
                continue
            record_id = node_key_text(master.ref.node_key)
            if record_id in self._network_state_applied:
                continue
            archive = self.archived_networks.get(record_id)
            # 无论有没有存档，都记下「这张网络已经对过账」——没有存档时
            # 重复检查只是白跑，有存档时更不能应用第二次。
            if archive is None:
                self._network_state_applied.add(record_id)
                continue
            if archive["_read_only"]:
                continue
            storage = runtime.services.get(ServiceId.STORAGE)
            if not isinstance(storage, StorageService):
                # 存储槽位是替身（离线装配）：没有地方应用这份台账。
                continue
            # 记录里是**装配层的一层信封** `{storage, orders}`：那是为了把
            # 网络级台账与订单簿放在**同一条边界**里进出（避免单独恢复一个
            # 计数）。存储服务要的是里面那一份，不是信封本身。
            storage_payload = archive.get("storage")
            factory = runtime.services.get(ServiceId.FACTORY)
            book = archive.get("orders")
            try:
                if isinstance(factory, FactoryService) and isinstance(book, dict):
                    factory.import_order_book(book)
                owners = (tuple(order.order_id for order in factory.orders.live())
                          if isinstance(factory, FactoryService) else ())
                if isinstance(storage_payload, dict):
                    # 分批发现区块时主控可能早于驱动器出现。此时先显示订单，
                    # 业务保持关闭，等原预留介质挂载后再把活预留并入库存索引。
                    missing = any(
                        part["medium_id"] not in storage.mounted
                        for row in storage_payload.get("reservations", ())
                        if row.get("owner_id") in owners
                        for part in row.get("parts", ())
                    )
                    if missing:
                        reason = "订单恢复等待原预留介质加载"
                        self.recovery.network_blockers[record_id] = reason
                        runtime.close(reason)
                        continue
                    storage.import_network_state(storage_payload, restored_owners=owners)
            except (KeyError, TypeError, ValueError, AttributeError, AssertionError) as error:
                archive["_read_only"] = True
                reason = "%s: %s" % (type(error).__name__, error)
                self.recovery.network_blockers[record_id] = reason
                runtime.close(reason)
                continue
            self.recovery.network_blockers.pop(record_id, None)
            self._network_state_applied.add(record_id)
            runtime.open_if_ready()
            runtime.stats["network_state_restored"] = 1
            applied += 1
        return applied

    def advance_persistence(self):
        # type: () -> dict
        """按时间窗把脏记录写进存档并提交。返回 `{"records": n, "commits": m}`。

        **没有脏记录时不调 `SaveExtraData()`**：那次调用的固定开销约
        39.8 KB，与载荷几乎无关（`persistence_backend.md` §3.2），
        空转帧不该付这笔钱。

        网络台账与终端库存只在介质与接口的积压**写完的那个窗口**一起写：
        同一次提交里的预留与介质内容、订单与接口批次才对得上。
        """
        if not self.persistence_enabled or self.persistence_restore_error:
            return {"records": 0, "commits": 0}
        if (self._persist_tick is not None
                and self.tick_count - self._persist_tick < self.persistence_interval):
            return {"records": 0, "commits": 0}
        self._persist_tick = self.tick_count
        # 预算是**两家分**（驱动器与接口各一半），不是先到先得：轮流让一家
        # 吃满的话，另一家在「那一类一直有脏记录」的网络里会永远排不上队，
        # 而症状是「有些设备的改动就是不落盘」，查起来毫无线索。
        half = max(1, self.persistence_batch // 2)
        records = self.drivers.save_to_repository(self.repository, budget=half)
        records += self.ports.save_to_repository(self.repository, budget=half)
        if not self.drivers.pending_archive_writes() and not self.ports.pending_archive_writes():
            records += self.write_network_states(changed_only=True)
            records += self._write_terminal_inventories(changed_only=True)
        committed = self.repository.commit()
        return {"records": records, "commits": 1 if committed else 0}

    def flush_persistence(self):
        # type: () -> int
        """把剩下的脏记录一次写完。**停机路径用，不限预算。**

        平时由 `advance_persistence` 按时间窗把网络台账与介质同批写出，
        崩服最多丢最后一个窗口；这里补写停机那一刻的完整状态。
        """
        if self.template_fluids is not None:
            self.template_fluids.flush()
        if self.passive_fluids is not None:
            self.passive_fluids.flush()
        if not self.persistence_enabled or self.persistence_restore_error:
            return 0
        records = self.drivers.save_to_repository(self.repository, budget=None)
        records += self.ports.save_to_repository(self.repository, budget=None)
        records += self.write_network_states()
        records += self._write_terminal_inventories()
        self.repository.commit()
        return records

    def _write_terminal_inventories(self, changed_only=False):
        # type: (bool) -> int
        """终端格子里的实物（合成格、样板终端的真实槽）。`changed_only` 时与上次写的相同就跳过。"""
        sig = (
            tuple(sorted((str(k), g.revision) for k, g in self.workbench._grids.items())),
            tuple(sorted((str(k), s.revision) for k, s in self.templates._states.items())),
        )
        if changed_only and self._persisted_terminal_sig is not None and sig == self._persisted_terminal_sig:
            return 0
        text = dumps_payload(self.terminal_archive.snapshot())
        if changed_only and text == self._persisted_terminals:
            self._persisted_terminal_sig = sig
            return 0
        written = self.terminal_archive.save(self.repository)
        self._persisted_terminals = text
        self._persisted_terminal_sig = sig
        return written

    def _network_state_fast_sig(self, storage, factory):
        # type: (object, object) -> tuple
        """构建网络台账的无损快速变更签名，避免无变化帧执行高耗时 export_order_book + JSON 序列化。"""
        s_sig = None
        if isinstance(storage, StorageService):
            transfer = getattr(storage, "_transfer", None)
            pending_n = len(getattr(transfer, "_pending", ())) if transfer is not None else 0
            s_sig = (
                storage._network_id(),
                storage._reservation_seq,
                tuple((r.reservation_id, r.count) for r in storage._ordered_reservations() if r.active),
                pending_n,
            )
        f_sig = None
        if isinstance(factory, FactoryService):
            orders = factory.orders
            o_sig = (
                orders._seq if orders is not None else 0,
                tuple(
                    (o.order_id, o.status, sum(st.completed for st in o.steps), sum(st.created for st in o.steps))
                    for o in (orders.orders() if orders is not None else ())
                ),
            )
            waiting = factory.waiting
            w_sig = (len(waiting._op_order), len(getattr(waiting, "_waiting", ())))
            returns = getattr(factory.returns, "service", None)
            r_sig = (len(returns._op_order),) if returns is not None else ()
            f_sig = (factory._master_instance_id(), o_sig, w_sig, r_sig)
        return (s_sig, f_sig)

    def write_network_states(self, changed_only=False):
        # type: (bool) -> int
        """把每张网络的台账写进存档。返回写了多少条。

        **一张网络一条记录**，主键是主控位置文本。冻结（信封读不懂）的那些
        不写回——与驱动器/介质同一条纪律。`changed_only` 时载荷与上次写的
        相同就不重写（定期落盘用）。
        """
        if not self.persistence_enabled or self.persistence_restore_error:
            return 0
        written = 0
        for runtime in self.runtimes.runtimes():
            master = runtime.master
            if master is None:
                continue
            record_id = node_key_text(master.ref.node_key)
            archive = self.archived_networks.get(record_id)
            if archive is not None and archive.get("_read_only"):
                continue
            if archive is not None and record_id not in self._network_state_applied:
                # 等待驱动器/介质期间的半恢复状态不可覆盖完整存档。
                continue
            storage = runtime.services.get(ServiceId.STORAGE)
            factory = runtime.services.get(ServiceId.FACTORY)
            fast_sig = self._network_state_fast_sig(storage, factory)
            if (changed_only
                    and record_id in self._persisted_networks
                    and self._persisted_network_sigs.get(record_id) == fast_sig):
                continue
            payload = {
                "schema_version": NETWORK_STATE_SCHEMA_VERSION,
                "kind": "network_state",
                "storage": (
                    storage.export_network_state()
                    if isinstance(storage, StorageService) else None
                ),
                "orders": (
                    factory.export_order_book()
                    if isinstance(factory, FactoryService) else None
                ),
            }
            # 比较编码后的文本：载荷里可能挂着活对象的引用，存字典会跟着变。
            text = dumps_payload(payload)
            if changed_only and self._persisted_networks.get(record_id) == text:
                self._persisted_network_sigs[record_id] = fast_sig
                continue
            self.repository.write(
                Record(NETWORK_RECORD_KIND, record_id, payload)
            )
            self._persisted_networks[record_id] = text
            self._persisted_network_sigs[record_id] = fast_sig
            written += 1
        return written

    @staticmethod
    def _carrier_capacity_u(device_id):
        # type: (str) -> int
        if device_id in (
            "endernet:network_baseband_32",
            "endernet:ender_dense_cable",
            "endernet:wireless_connector",
        ):
            return 32
        if device_id == "endernet:network_baseband_16":
            return 16
        return 8

    def _mb_linked_neighbors(self, node_key):
        # type: (object) -> tuple
        """按当前拓扑版本与注册表规模缓存多方块端口的已连邻居元组，避免每帧重复 _probe_neighbors。"""
        cache_key = (self.topology.version, len(self.registry._by_node))
        if self._mb_link_cache_key != cache_key:
            self._mb_link_cache_key = cache_key
            self._mb_link_cache = {}
        cached = self._mb_link_cache.get(node_key)
        if cached is None:
            cached = tuple(self.topology.link_state(node_key).linked)
            self._mb_link_cache[node_key] = cached
        return cached

    def _select_multiblock_network_port(self, machine, snap=None):
        # type: (object, object) -> object
        """为成型多方块确定唯一权威主网络端口（用于带宽记账、网络结算与存储/样板桥接）。

        优先级：
        1. 已注册、已连边、所在分量可运行且位于基带线路树上；
        2. 已注册、已连边且位于基带线路树上；
        3. 已注册且有真实拓扑连边；
        4. 已注册端口中的按坐标首项。
        """
        if not machine.formed:
            return None
        dim = machine.core_key.dimension
        net_ports = [
            NodeKey(dim, px, py, pz)
            for px, py, pz in sorted(machine.functional_poses.get("endernet:multiblock_network_port", ()))
        ]
        if not net_ports:
            return None
        if snap is None:
            snap = self.topology.snapshot()
        cache_key = (snap.version, self.multiblocks.structure_revision, len(self.registry._by_node))
        if self._mb_port_select_key != cache_key:
            self._mb_port_select_key = cache_key
            self._mb_port_select_cache = {}
        elif machine.core_key in self._mb_port_select_cache:
            return self._mb_port_select_cache[machine.core_key]
        best_score = None
        best_port = None
        for pkey in net_ports:
            if self.registry.get(pkey) is None:
                continue
            linked = bool(self._mb_linked_neighbors(pkey))
            comp_id = snap.component_id_of(pkey) if linked else None
            comp_info = snap.components.get(comp_id) if comp_id is not None else None
            runnable = bool(comp_info is not None and comp_info.is_runnable())
            tree = snap.line_trees.get(comp_id) if comp_id is not None else None
            on_line = bool(tree is not None and tree.line_of(pkey) is not None)
            score = (1 if (linked and runnable and on_line) else 0,
                     1 if (linked and on_line) else 0,
                     1 if linked else 0)
            if best_score is None or score > best_score:
                best_score = score
                best_port = pkey
        self._mb_port_select_cache[machine.core_key] = best_port
        return best_port

    def _sync_multiblock_port_demands(self):
        # type: () -> None
        """把需要频道的成型多方块的带宽需求写入唯一权威主网络端口，并清理其余端口上的旧需求。"""
        snap = self.topology.snapshot()
        desired_demands = {}
        for core_key in sorted(self.multiblocks.machines.keys(), key=lambda k: k.as_key()):
            machine = self.multiblocks.machines[core_key]
            if not machine.formed or int(machine.bandwidth_u) <= 0:
                continue
            chosen = self._select_multiblock_network_port(machine, snap=snap)
            if chosen is not None:
                desired_demands[chosen] = int(machine.bandwidth_u) * 4

        for pkey in sorted(set(self._mb_port_demands) | set(desired_demands), key=lambda k: k.as_key()):
            want = desired_demands.get(pkey, 0)
            rec = self.registry.get(pkey)
            if rec is None:
                self._mb_port_demands.pop(pkey, None)
                continue
            current = (rec.config or {}).get("multiblock_demand_quarters")
            if (0 if current is None else int(current)) != want:
                self.registry.update_config(pkey, {"multiblock_demand_quarters": want})
                self.admission.note_device_load_changed(pkey)
            if want == 0:
                self._mb_port_demands.pop(pkey, None)
            else:
                self._mb_port_demands[pkey] = want

    def _sync_multiblock_ports_to_topology(self):
        # type: () -> None
        """把成型多方块的骨干主控身份与动态带宽需求同步到已注册端口记录上。

        - 成型的主骨干将其 `endernet:baseband_coupling_port` 标记为 `backbone_master`，
          使 `TopologyService` 直接把它当作 4 级控制器计入主控计数与新旧控制器冲突；
        - 需要频道的多方块把 `bandwidth_u * 4` 写入其唯一权威 `endernet:multiblock_network_port`
          的 `multiblock_demand_quarters`，使 `AdmissionService` 与普通设备共用同一套线路账。
        """
        from .multiblock.machines import BackboneMatrixMachine

        desired_masters = {}
        for core_key in sorted(self.multiblocks.machines.keys(), key=lambda k: k.as_key()):
            machine = self.multiblocks.machines[core_key]
            if not machine.formed:
                continue
            dim = core_key.dimension
            if isinstance(machine, BackboneMatrixMachine) and machine.is_master_controller():
                for px, py, pz in machine.functional_poses.get("endernet:baseband_coupling_port", ()):
                    pkey = NodeKey(dim, px, py, pz)
                    if self.registry.get(pkey) is not None:
                        desired_masters[pkey] = core_key.as_key()

        for pkey in sorted(set(self._mb_coupler_masters) | set(desired_masters), key=lambda k: k.as_key()):
            want = desired_masters.get(pkey)
            rec = self.registry.get(pkey)
            if rec is None:
                self._mb_coupler_masters.pop(pkey, None)
                continue
            if (rec.config or {}).get("backbone_master") != want:
                self.registry.update_config(pkey, {"backbone_master": want})
                self.topology.mark_dirty(pkey)
            if want is None:
                self._mb_coupler_masters.pop(pkey, None)
            else:
                self._mb_coupler_masters[pkey] = want

        self._sync_multiblock_port_demands()

    def _coupled_baseband_faces(self, coupler_keys):
        # type: (list) -> tuple
        """从基带耦合端口紧贴的基带核心统计未占外露面 `(faces_8u, faces_16u, faces_32u)`。"""
        cache_key = (
            self.topology.version,
            self.multiblocks.structure_revision,
            len(self.registry._by_node),
        )
        ck_tuple = tuple(coupler_keys)
        if self._mb_baseband_faces_key != cache_key:
            self._mb_baseband_faces_key = cache_key
            self._mb_baseband_faces_cache = {}
        elif ck_tuple in self._mb_baseband_faces_cache:
            return self._mb_baseband_faces_cache[ck_tuple]
        seeds = []
        for pkey in coupler_keys:
            for nkey in self._mb_linked_neighbors(pkey):
                nrec = self.registry.get(nkey)
                if nrec is not None and self.definitions.category_of(nrec.device_id) == CATEGORY_BASEBAND:
                    seeds.append(nkey)
        if not seeds:
            self._mb_baseband_faces_cache[ck_tuple] = (0, 0, 0)
            return 0, 0, 0
        visited = set(seeds)
        queue = list(seeds)
        head = 0
        while head < len(queue):
            cur = queue[head]
            head += 1
            for nkey in self._mb_linked_neighbors(cur):
                if nkey in visited:
                    continue
                nrec = self.registry.get(nkey)
                if nrec is not None and self.definitions.category_of(nrec.device_id) == CATEGORY_BASEBAND:
                    visited.add(nkey)
                    queue.append(nkey)
        f8 = f16 = f32 = 0
        for bkey in visited:
            brec = self.registry.get(bkey)
            if brec is None:
                continue
            linked = set(self._mb_linked_neighbors(bkey))
            free_faces = 0
            for nkey in bkey.neighbors():
                if nkey not in linked:
                    free_faces += 1
            if brec.device_id == "endernet:network_baseband_32":
                f32 += free_faces
            elif brec.device_id == "endernet:network_baseband_16":
                f16 += free_faces
            elif brec.device_id == "endernet:network_baseband_8":
                f8 += free_faces
        res = (f8, f16, f32)
        self._mb_baseband_faces_cache[ck_tuple] = res
        return res

    def _multiblock_factory_capacity(self, component_id):
        # type: (str) -> tuple
        """汇总指定网络分量中在线量子算力集群贡献的并行处理槽、订单内存与模块计数。"""
        if not component_id or not self.multiblocks.machines:
            return 0, 0, 0
        from .multiblock.machines import MachineState, QuantumClusterMachine

        extra_slots = 0
        extra_mem = 0
        extra_units = 0
        for machine in self.multiblocks.machines.values():
            if (
                isinstance(machine, QuantumClusterMachine)
                and machine.formed
                and machine.state == MachineState.ONLINE
                and machine.connected_component_id == component_id
            ):
                extra_slots += int(machine.contributed_parallel_slots() or 0)
                extra_mem += int(machine.contributed_memory_bytes() or 0)
                extra_units += 1
        return extra_slots, extra_mem, extra_units

    def _sync_quantum_active_slots(self):
        # type: () -> None
        """把各网络当前活跃订单占用的并行槽位回填到同分量在线量子算力集群（供 UI 与动态能耗）。"""
        if not self.multiblocks.machines:
            return
        from .multiblock.machines import MachineState, QuantumClusterMachine

        by_comp = {}
        for machine in self.multiblocks.machines.values():
            if not isinstance(machine, QuantumClusterMachine):
                continue
            if not machine.formed or machine.state != MachineState.ONLINE or not machine.connected_component_id:
                machine.active_slots = 0
                continue
            by_comp.setdefault(machine.connected_component_id, []).append(machine)

        for comp_id, clusters in by_comp.items():
            rt = self.runtimes.runtime(comp_id)
            factory = rt.services.get(ServiceId.FACTORY) if rt is not None else None
            used = int(factory.slots.used()) if isinstance(factory, FactoryService) else 0
            # 先扣掉单方块并行处理器承担的槽位，剩余由量子算力集群按容量分摊
            reg_used = len(factory.working_processors()) if isinstance(factory, FactoryService) else 0
            rem = max(0, used - reg_used)
            for cluster in sorted(clusters, key=lambda m: m.core_key.as_key()):
                cap = int(cluster.contributed_parallel_slots() or 0)
                take = min(cap, rem)
                cluster.active_slots = take
                rem -= take

    def _verify_crafting_pattern(self, definition):
        # type: (object) -> object
        """按服务端配方源复核合成模式样板，防止伪造/过期样板凭空产出物品（S-03）。"""
        source = getattr(self, "template_recipes", None) or getattr(self, "recipes", None)
        if source is None or definition is None:
            return None
        from .crafting.terminals.template import detect_crafting_output

        cells = [None] * 9
        ordered = definition.is_ordered()
        cursor = 0
        for item in definition.inputs:
            if not item.key.is_item() or item.unlimited:
                return BlockReason(Reason.UNSUPPORTED, u"合成样板含非法输入")
            if ordered:
                slot = item.slot
                if slot is None or not (0 <= slot < 9) or cells[slot] is not None:
                    return BlockReason(Reason.PATTERN_INVALID, u"合成样板输入槽位不合法")
                cells[slot] = (item.key.name, int(item.key.aux or 0), int(item.count))
            else:
                left = int(item.count)
                while left > 0:
                    if cursor >= 9:
                        return BlockReason(Reason.PATTERN_INVALID, u"合成样板输入超出 9 格")
                    cells[cursor] = (item.key.name, int(item.key.aux or 0), 1)
                    cursor += 1
                    left -= 1
        try:
            preview = detect_crafting_output(tuple(cells), source)
        except Exception:
            return BlockReason(Reason.NO_ADAPTER, u"暂时读不到服务端配方，已暂停装配")
        if preview is None or not definition.outputs:
            return BlockReason(Reason.PATTERN_INVALID, u"合成样板与服务端配方不匹配，已拒绝执行")
        out = definition.outputs[0]
        if (
            len(definition.outputs) != 1
            or not out.key.is_item()
            or out.key.name != preview.get("name")
            or int(out.key.aux or 0) != int(preview.get("aux", 0) or 0)
            or int(out.count) != int(preview.get("count", 0) or 0)
        ):
            return BlockReason(Reason.PATTERN_INVALID, u"合成样板产物与服务端配方不一致，已拒绝执行")
        return None

    def _multiblock_execute_check(self, ref, device_id, entry):
        # type: (object, str, object) -> object
        """多方块虚拟执行前的领域校验：核对宿主多方块成型、在线且具备可用并发通道/加工核心。"""
        from .adapters.multiblock import match_machine_recipe
        from .multiblock.machines import (
            IndustrialMatrixMachine,
            MachineState,
            NanoMatrixMachine,
        )

        coord = ref.node_key.as_tuple()
        dim = ref.node_key.dimension
        owner = self.multiblocks.owner_of_port(dim, coord)
        if owner is None or not owner.formed:
            return BlockReason(Reason.DEVICE_GONE, u"多方块结构已拆毁或未成型")
        if owner.state != MachineState.ONLINE:
            return BlockReason(Reason.NO_BANDWIDTH_PATH, u"多方块当前离线，无法执行配方")
        if device_id == "endernet:nano_matrix_core":
            if not isinstance(owner, NanoMatrixMachine) or not owner.unlocks_nano_assembly():
                return BlockReason(Reason.UNSUPPORTED, u"纳米装配矩阵未就绪或缺少纳米蜂群核心")
            if self._engine_bound:
                recipe_blocker = self._verify_crafting_pattern(getattr(entry, "definition", None))
                if recipe_blocker is not None:
                    return recipe_blocker
            return None
        if device_id == "endernet:industrial_matrix_core":
            if not isinstance(owner, IndustrialMatrixMachine):
                return BlockReason(Reason.DEVICE_GONE, u"目标端口不归属谐振工业加工矩阵")
            defn = getattr(entry, "definition", None)
            matched_machine = None
            for mid in owner.MACHINE_TAB_IDS:
                if owner.parallel_lanes_for(mid) > 0 and match_machine_recipe(mid, defn) is not None:
                    matched_machine = mid
                    break
            if matched_machine is None:
                return BlockReason(Reason.UNSUPPORTED, u"加工矩阵未安装该配方对应的加工核心")
            return None
        return BlockReason(Reason.UNSUPPORTED, u"不支持的多方块虚拟执行设备: %s" % (device_id,))

    def _reactor_stored_en(self, component_id):
        # type: (str) -> int
        """汇总指定可运行网络分量中在线熵能反应堆的电容储能（EN）。"""
        if not component_id:
            return 0
        from .multiblock.machines import EntropyReactorMachine, MachineState

        total = 0
        for machine in self.multiblocks.machines.values():
            if (
                isinstance(machine, EntropyReactorMachine)
                and machine.formed
                and machine.connected_component_id == component_id
                and machine.state == MachineState.ONLINE
            ):
                total += max(0, int(machine.energy_stored or 0))
        return total

    def _settle_multiblock_networks(self, settle_inputs=None):
        # type: (object) -> dict
        """按真实拓扑、可运行性、带宽准入与主控冲突为所有成型多方块结算网络、频道与实时能源。

        规则：
        - 主骨干必须通过 `endernet:baseband_coupling_port` 物理紧贴有效网络基带核心，才算入网
          并作为 4 级主控参与拓扑；基带违规、区块未加载或同网冲突时一律离线且频道池归零；
        - 其余多方块必须通过唯一权威 `endernet:multiblock_network_port` 经真实拓扑边（尊重扳手
          切断面与面板占用）接入网络，并直接由 `AdmissionService` 按实际带宽需求核算余量，
          杜绝副端口 0u 旁路；
        - 非可运行分量（无主控、主控冲突、基带违规、主控未贴基带、存在未加载成员或重建中）
          绝不向多方块授予供电（即便分量里放了创造能量源或反应堆）；
        - 终界熵能反应堆在可运行 3/4 级主控网络中将供电先写入 `EnergyService`，再触发常规
          接入口/发电机结算（`settle_inputs`），最后仅从反应堆扣减差额，避免首帧闪断与双重扣能。
        """
        from .multiblock.machines import BackboneMatrixMachine, EntropyReactorMachine

        if not self.multiblocks.machines:
            for comp_id in list(self._mb_energy_comps):
                runtime = self.runtimes.runtime(comp_id)
                if runtime is not None:
                    energy = runtime.services.get(ServiceId.ENERGY)
                    if isinstance(energy, EnergyService):
                        energy.set_external_balance(0, 0)
            self._mb_energy_comps.clear()
            if settle_inputs is not None:
                settle_inputs()
            return {}

        snap = self.topology.snapshot()
        links = {}  # {core_key: (comp_id, ch_ok, avail_u, port_key)}
        comp_machines = {}  # {comp_id: [core_key, ...]}
        master_couplers = {}  # {core_key: [coupler_keys]}
        for core_key in sorted(self.multiblocks.machines.keys(), key=lambda k: k.as_key()):
            machine = self.multiblocks.machines[core_key]
            if not machine.formed:
                continue
            dim = core_key.dimension
            if isinstance(machine, BackboneMatrixMachine) and machine.is_master_controller():
                coupler_keys = [
                    NodeKey(dim, px, py, pz)
                    for px, py, pz in sorted(machine.functional_poses.get("endernet:baseband_coupling_port", ()))
                ]
                chosen = None
                for pkey in coupler_keys:
                    rec = self.registry.get(pkey)
                    if rec is None:
                        continue
                    linked = self._mb_linked_neighbors(pkey)
                    if any(
                        self.registry.get(nk) is not None
                        and self.definitions.category_of(self.registry.get(nk).device_id) == CATEGORY_BASEBAND
                        for nk in linked
                    ):
                        comp_id = snap.component_id_of(pkey)
                        if comp_id is not None:
                            chosen = (comp_id, True, 0, pkey)
                            break
                if chosen is not None:
                    master_couplers[core_key] = coupler_keys
                    links[core_key] = chosen
                    comp_machines.setdefault(chosen[0], []).append(core_key)
                else:
                    machine.update_pool_from_baseband(0, 0, 0)
                continue

            # 非主骨干：只认唯一权威 endernet:multiblock_network_port 且必须有真实拓扑连边
            pkey = self._select_multiblock_network_port(machine, snap=snap)
            if pkey is None:
                continue
            rec = self.registry.get(pkey)
            if rec is None or not self._mb_linked_neighbors(pkey):
                continue
            comp_id = snap.component_id_of(pkey)
            if comp_id is None:
                continue
            if int(machine.bandwidth_u) <= 0:
                ch_ok, avail_u = True, 0
            else:
                req_q = int(machine.bandwidth_u) * 4
                actual_q = int((rec.config or {}).get("multiblock_demand_quarters") or 0)
                if actual_q != req_q:
                    self.registry.update_config(pkey, {"multiblock_demand_quarters": req_q})
                    self.admission.note_device_load_changed(pkey)
                    self._mb_port_demands[pkey] = req_q
                adm = self.admission.status_of(rec.ref)
                ch_ok = (adm.ok is True)
                avail_u = int(machine.bandwidth_u) if ch_ok else 0
                if not ch_ok and adm.segment is not None:
                    avail_u = max(0, (adm.segment.capacity_quarters - adm.segment.used_quarters) // 4)
            links[core_key] = (comp_id, ch_ok, avail_u, pkey)
            comp_machines.setdefault(comp_id, []).append(core_key)

        # 2. 按分量判定真实可运行性、主控等级、冲突态，并先向 EnergyService 注入外部供需平衡
        runnable_master_codes = set()
        for ck in master_couplers:
            m = self.multiblocks.machines[ck]
            cid = links[ck][0]
            cinfo = snap.components.get(cid)
            if (cinfo is not None and cinfo.is_runnable()
                    and cinfo.controller_state != ControllerState.CONFLICT):
                runnable_master_codes.add(m.network_code)

        comp_state = {}
        active_energy_comps = set()
        for comp_id, core_keys in comp_machines.items():
            comp_info = snap.components.get(comp_id)
            conflict = bool(comp_info is not None and comp_info.controller_state == ControllerState.CONFLICT)
            runnable = bool(comp_info is not None and comp_info.is_runnable())
            comp_reasons = tuple(comp_info.reason_list()) if comp_info is not None else ()
            tier = 0
            infinite = False
            if comp_info is not None and runnable and not conflict:
                for mkey in comp_info.members:
                    rec = self.registry.get(mkey)
                    if rec is not None and rec.device_id == "endernet:creative_energy_source":
                        infinite = True
                        break
                if comp_info.master_candidate is not None:
                    mrec = self.registry.get_by_ref(comp_info.master_candidate)
                    if mrec is not None:
                        tier = self.catalog.controller_tier_of(mrec.device_id)

            reactors = []
            reactor_supply = 0
            mb_demand = 0
            for ck in core_keys:
                m = self.multiblocks.machines[ck]
                if ck in master_couplers:
                    if runnable and not conflict:
                        f8, f16, f32 = self._coupled_baseband_faces(master_couplers[ck])
                        m.update_pool_from_baseband(faces_8u=f8, faces_16u=f16, faces_32u=f32)
                    else:
                        m.update_pool_from_baseband(0, 0, 0)
                if not runnable or conflict:
                    continue
                _cid, ch_ok, _au, _pk = links[ck]
                if isinstance(m, EntropyReactorMachine):
                    if m.formed and tier >= m.blueprint.min_controller_tier:
                        m.produce_for_settle()
                        reactors.append(m)
                        cap_avail = (
                            min(m.energy_stored, m.max_discharge_rate())
                            if m.energy_stored > 0 else 0
                        )
                        rate = max(m.current_rate, cap_avail)
                        reactor_supply += rate
                else:
                    relay_paired = (
                        isinstance(m, BackboneMatrixMachine)
                        and m.mode == "relay"
                        and m.paired_master_code in runnable_master_codes
                    )
                    tier_ok = (
                        (isinstance(m, BackboneMatrixMachine) and m.mode == "master" and tier >= 4)
                        or relay_paired
                        or (tier >= m.blueprint.min_controller_tier)
                    )
                    if tier_ok and ch_ok:
                        mb_demand += int(m.power_demand_en())

            runtime = self.runtimes.runtime(comp_id)
            energy = runtime.services.get(ServiceId.ENERGY) if runtime is not None else None
            if isinstance(energy, EnergyService):
                if runnable and not conflict:
                    energy.set_external_balance(reactor_supply, mb_demand)
                    active_energy_comps.add(comp_id)
                else:
                    energy.set_external_balance(0, 0)

            comp_state[comp_id] = (
                runnable, conflict, comp_reasons, tier, infinite,
                reactors, reactor_supply, mb_demand, energy,
            )

        # 清理已不再挂载活跃多方块的旧分量的外部能源注入
        for stale_comp in list(self._mb_energy_comps - active_energy_comps):
            runtime = self.runtimes.runtime(stale_comp)
            if runtime is not None:
                energy = runtime.services.get(ServiceId.ENERGY)
                if isinstance(energy, EnergyService):
                    energy.set_external_balance(0, 0)
        self._mb_energy_comps = active_energy_comps

        # 外部供需写入 EnergyService 后再结算常规能源接入口/发电机，避免首帧缺口与双重扣能
        if settle_inputs is not None:
            settle_inputs()

        # 3. 结算各分量供电结论并扣减反应堆差额
        comp_powered = {}
        for comp_id, state in comp_state.items():
            (
                runnable, conflict, _reasons, _tier, infinite,
                reactors, reactor_supply, mb_demand, energy,
            ) = state
            if conflict or not runnable:
                powered = False
            elif infinite:
                powered = True
            else:
                total_supply = reactor_supply
                total_demand = mb_demand
                energy_ok = None
                if isinstance(energy, EnergyService):
                    totals = energy.totals()
                    total_supply = max(reactor_supply, int(totals.get("supply_total", 0) or 0))
                    total_demand = max(mb_demand, int(totals.get("demand_total", 0) or 0))
                    energy_ok = energy._ok
                if energy_ok is False:
                    powered = False
                elif total_supply > 0 and total_supply >= total_demand:
                    non_reactor_supply = max(0, total_supply - reactor_supply)
                    to_draw = max(0, total_demand - non_reactor_supply)
                    for reactor in reactors:
                        if to_draw <= 0:
                            break
                        to_draw -= reactor.draw_energy(to_draw)
                    powered = True
                else:
                    powered = False
            comp_powered[comp_id] = powered

        # 4. 生成每台核心的 10 元组上下文（已配对至在线 4 级主骨干的远程/跨维中继塔可共享主控等级）
        online_master_codes = set()
        for ck in master_couplers:
            m = self.multiblocks.machines[ck]
            cid = links[ck][0]
            c_runnable, c_conflict = comp_state[cid][0], comp_state[cid][1]
            if c_runnable and not c_conflict and comp_powered.get(cid, False):
                online_master_codes.add(m.network_code)

        ctx_map = {}
        for core_key, m in self.multiblocks.machines.items():
            if core_key not in links:
                ctx_map[core_key] = (False, 0, False, False, 0, None, False, False, (), None)
                continue
            comp_id, ch_ok, avail_u, pkey = links[core_key]
            runnable, conflict, comp_reasons, tier, _inf, _rs, _rsup, _md, _en = comp_state[comp_id]
            powered = comp_powered.get(comp_id, False)
            eff_tier = tier
            if (isinstance(m, BackboneMatrixMachine) and m.formed and m.mode == "relay"
                    and m.paired_master_code in online_master_codes
                    and runnable and not conflict and powered):
                eff_tier = max(eff_tier, 4)
            ctx_map[core_key] = (
                powered,
                eff_tier,
                True,
                ch_ok,
                avail_u,
                comp_id,
                conflict,
                runnable,
                comp_reasons,
                pkey,
            )
        return ctx_map

    def _multiblock_network_context(self, core_key, _machine):
        # type: (object, object) -> tuple
        """返回本帧已结算的多方块 10 元组网络上下文。"""
        cache = getattr(self, "_multiblock_ctx_cache", None)
        if cache is not None and core_key in cache:
            return cache[core_key]
        return (False, 0, False, False, 0, None, False, False, (), None)

    def _refine_multiblock_port_status(self, ref, base_status):
        # type: (object, object) -> object
        """同步 `multiblock_network_port` / `baseband_coupling_port` 的通用设备状态，避免与多方块脱节。

        仅覆盖多方块网络端口；未成型、端口冲突、主控等级不足、副口误接他网或宿主多方块离线时
        一律报告离线并附带真实原因（供网络查看器、设备状态查询等统一读取）。
        """
        if ref is None or base_status is None or is_part_ref(ref):
            return base_status
        device_id = getattr(base_status, "device_id", None)
        if device_id in REMOTE_MODEM_IDS:
            from .network.controller import DeviceNetworkStatus

            st = self.remote_modems.status_of(ref.node_key)
            if st is None or not st.online:
                detail = (
                    st.reason_detail if st is not None and st.reason_detail
                    else u"未绑定 4 级主骨干"
                )
                extra = [BlockReason(Reason.NO_BANDWIDTH_PATH, detail)]
                return DeviceNetworkStatus(
                    base_status.node_key,
                    base_status.generation,
                    base_status.device_id,
                    False,
                    "ok",
                    None,
                    base_status.run_state,
                    False,
                    False,
                    base_status.bandwidth_domain_id,
                    base_status.domain_ids,
                    ui_applicable=base_status.ui_applicable,
                    version=base_status.version,
                    reasons=list(base_status.reasons) + extra,
                    notes=base_status.notes,
                )
            return base_status
        if device_id not in ("endernet:multiblock_network_port", "endernet:baseband_coupling_port"):
            return base_status
        from .multiblock.detector import AreaStatus
        from .multiblock.machines import BackboneMatrixMachine, MachineState
        from .network.controller import DeviceNetworkStatus

        node_key = ref.node_key
        coord = node_key.as_tuple()
        dim = node_key.dimension
        owner = self.multiblocks.owner_of_port(dim, coord)
        if owner is None or not owner.formed:
            detail = "未归属已成型的多方块结构"
            for area in self.multiblocks.detector.all_areas():
                if area.dim != dim or not area.contains(coord[0], coord[1], coord[2]):
                    continue
                if area.status == AreaStatus.PORT_CONFLICT:
                    detail = "端口冲突（与其他多方块共用端口）"
                    break
                if area.status == AreaStatus.PAUSED_UNLOADED:
                    detail = "多方块跨区块未加载"
                    break
            extra = [BlockReason(Reason.NO_BANDWIDTH_PATH, detail)]
            return DeviceNetworkStatus(
                base_status.node_key,
                base_status.generation,
                base_status.device_id,
                False,
                "ok",
                None,
                base_status.run_state,
                False,
                False,
                base_status.bandwidth_domain_id,
                base_status.domain_ids,
                ui_applicable=base_status.ui_applicable,
                version=base_status.version,
                reasons=list(base_status.reasons) + extra,
                notes=base_status.notes,
            )

        if device_id == "endernet:baseband_coupling_port":
            if isinstance(owner, BackboneMatrixMachine) and owner.is_master_controller():
                online = owner.state == MachineState.ONLINE
                if online == base_status.is_online:
                    return base_status
                return DeviceNetworkStatus(
                    base_status.node_key,
                    base_status.generation,
                    base_status.device_id,
                    online,
                    "ok",
                    base_status.master_instance_id if online else None,
                    base_status.run_state,
                    base_status.bandwidth_ok,
                    bool(owner.network_powered) if owner.network_runnable else False,
                    base_status.bandwidth_domain_id,
                    base_status.domain_ids,
                    ui_applicable=base_status.ui_applicable,
                    version=base_status.version,
                    reasons=base_status.reasons,
                    notes=base_status.notes,
                )
            return DeviceNetworkStatus(
                base_status.node_key,
                base_status.generation,
                base_status.device_id,
                False,
                "ok",
                None,
                base_status.run_state,
                False,
                False,
                base_status.bandwidth_domain_id,
                base_status.domain_ids,
                ui_applicable=base_status.ui_applicable,
                version=base_status.version,
                reasons=[BlockReason(Reason.NO_BANDWIDTH_PATH, "当前骨干中枢不处于主控模式")],
                notes=base_status.notes,
            )

        # endernet:multiblock_network_port
        snap = self.topology.snapshot()
        port_comp = snap.component_id_of(node_key)
        if (
            owner.active_network_port is not None
            and owner.active_network_port != node_key
            and port_comp != owner.connected_component_id
        ):
            return DeviceNetworkStatus(
                base_status.node_key,
                base_status.generation,
                base_status.device_id,
                False,
                "ok",
                None,
                base_status.run_state,
                False,
                False,
                base_status.bandwidth_domain_id,
                base_status.domain_ids,
                ui_applicable=base_status.ui_applicable,
                version=base_status.version,
                reasons=[BlockReason(Reason.NO_BANDWIDTH_PATH, "该多方块已通过其他网络端口接入网络")],
                notes=base_status.notes,
            )

        if owner.state == MachineState.ONLINE:
            return base_status

        extra = []
        if owner.state == MachineState.OFFLINE_NO_CONTROLLER:
            extra.append(
                BlockReason(
                    Reason.CONTROLLER_DOES_NOT_SERVE,
                    "需要 %d 级及以上主控制器" % owner.blueprint.min_controller_tier,
                )
            )
        elif owner.state == MachineState.OFFLINE_NO_CHANNELS:
            extra.append(
                BlockReason(
                    Reason.BANDWIDTH_DENIED,
                    "多方块频道不足（需 %du）" % owner.bandwidth_u,
                )
            )
        elif owner.state == MachineState.OFFLINE_NO_POWER:
            extra.append(BlockReason(Reason.BROWNOUT, "多方块能源不足"))
        elif owner.state == MachineState.OFFLINE_NO_NETWORK:
            extra.append(BlockReason(Reason.NO_BANDWIDTH_PATH, "多方块未接入有效网络"))
        elif owner.state in (MachineState.BUFFERING, MachineState.STASIS_READONLY):
            extra.append(BlockReason(Reason.NO_BANDWIDTH_PATH, "多方块处于缓冲/静滞只读态"))
        return DeviceNetworkStatus(
            base_status.node_key,
            base_status.generation,
            base_status.device_id,
            False,
            "ok",
            base_status.master_instance_id if owner.controller_tier_ok else None,
            base_status.run_state,
            bool(owner.channels_ok) if owner.network_connected else False,
            bool(owner.network_powered) if owner.network_runnable else False,
            base_status.bandwidth_domain_id,
            base_status.domain_ids,
            ui_applicable=base_status.ui_applicable,
            version=base_status.version,
            reasons=list(base_status.reasons) + extra,
            notes=base_status.notes,
        )

    def _open_multiblock_ui(self, player_id, core_key):
        if self.multiblock_ui is None:
            return False
        if not self._mb_ui_bound and self.multiblock_ui.push_ui is None:
            return False
        return self.multiblock_ui.open_for_player(player_id, core_key)

    def _open_multiblock_port_ui(self, player_id, port_key, block_name):
        if self.multiblock_ui is None:
            return False
        if not self._mb_ui_bound and self.multiblock_ui.push_ui is None:
            return False
        return self.multiblock_ui.open_port_for_player(player_id, port_key, block_name)

    def _open_multiblock_container_ui(self, player_id, core_key, block_name):
        if self.multiblock_ui is None:
            return False
        if not self._mb_ui_bound and self.multiblock_ui.push_ui is None:
            return False
        return self.multiblock_ui.open_container_core_for_player(player_id, core_key, block_name)

    def _on_multiblock_container_changed(self, node_key):
        self._dirty_mb_containers.add(node_key)
        owner = self.multiblocks.owner_of_port(node_key.dimension, node_key.as_tuple())
        if owner is not None:
            self._dirty_mb_containers.add(owner)
        if self.multiblock_ui is None:
            return False
        return self.multiblock_ui.on_container_changed(node_key)

    def _sync_multiblock_bridges(self):
        """将已成型的奇点稳定器挂载进网络存储、将纳米装配矩阵与工业加工矩阵样板同步进自动合成样板池。"""
        from .multiblock.bridges import (
            SingularityStorageMedium,
            decode_industrial_matrix_entries,
            decode_nano_matrix_entries,
        )
        from .multiblock.machines import (
            IndustrialMatrixMachine,
            MachineState,
            NanoMatrixMachine,
            SingularityStabilizerMachine,
        )

        snap = self.topology.snapshot()
        # 1. 奇点稳定器 -> StorageService 虚拟存储介质
        wanted_sg = {}
        for core_key, machine in self.multiblocks.machines.items():
            if not isinstance(machine, SingularityStabilizerMachine) or not machine.formed:
                continue
            if not machine.can_extract():
                continue
            comp_id = machine.connected_component_id
            if not comp_id:
                continue
            rt = self.runtimes.runtime(comp_id)
            storage = rt.services.get(ServiceId.STORAGE) if rt is not None else None
            if not isinstance(storage, StorageService):
                continue
            # 使用该奇点在网络结算阶段选定的唯一权威网络端口
            port_rec = None
            active_pk = getattr(machine, "active_network_port", None)
            if active_pk is not None and snap.component_id_of(active_pk) == comp_id:
                port_rec = self.registry.get(active_pk)
            if port_rec is None:
                for px, py, pz in sorted(machine.functional_poses.get("endernet:multiblock_network_port", ())):
                    pkey = NodeKey(core_key.dimension, px, py, pz)
                    if snap.component_id_of(pkey) == comp_id:
                        rec = self.registry.get(pkey)
                        if rec is not None:
                            port_rec = rec
                            break
            if port_rec is None:
                continue
            mid = "singularity:%d:%d,%d,%d" % (core_key.dimension, core_key.x, core_key.y, core_key.z)
            wanted_sg[core_key] = (comp_id, mid, port_rec, machine, storage)

        for old_ck in list(self._mb_singularity_mounts.keys()):
            old_comp, old_mid, _old_pk = self._mb_singularity_mounts[old_ck]
            cur = wanted_sg.get(old_ck)
            if cur is None or cur[0] != old_comp or cur[1] != old_mid:
                old_rt = self.runtimes.runtime(old_comp)
                old_storage = old_rt.services.get(ServiceId.STORAGE) if old_rt is not None else None
                if isinstance(old_storage, StorageService):
                    old_storage.unmount_medium(old_mid, reason=u"奇点离线或变更网络")
                self.drivers.unregister_virtual_medium(old_mid)
                del self._mb_singularity_mounts[old_ck]

        def _on_sg_mutated(sg_machine):
            if self.multiblocks.state_store is not None:
                self.multiblocks.state_store.save(sg_machine.core_key, sg_machine.save_state())

        for ck, (comp_id, mid, port_rec, machine, storage) in wanted_sg.items():
            if (self._mb_singularity_mounts.get(ck) == (comp_id, mid, port_rec.node_key)
                    and mid in storage.mounted
                    and self.drivers.medium(mid) is not None):
                continue
            if self.drivers.medium(mid) is None:
                vmed = SingularityStorageMedium(mid, machine, on_mutated=_on_sg_mutated)
                self.drivers.register_virtual_medium(mid, vmed)
            ok, _r, _d = storage.mount_medium(
                mid, port_rec.node_key, -1, device_ref=port_rec.ref,
                tick=self.clock.current_tick(),
            )
            if ok:
                self._mb_singularity_mounts[ck] = (comp_id, mid, port_rec.node_key)

        # 2. 纳米装配矩阵 -> PatternStore 虚拟样板提供者
        wanted_nm = {}
        for core_key, machine in self.multiblocks.machines.items():
            if not isinstance(machine, NanoMatrixMachine) or not machine.formed:
                continue
            comp_id = machine.connected_component_id
            if not comp_id:
                continue
            port_rec = None
            active_pk = getattr(machine, "active_network_port", None)
            if active_pk is not None and snap.component_id_of(active_pk) == comp_id:
                port_rec = self.registry.get(active_pk)
            if port_rec is None:
                for px, py, pz in sorted(machine.functional_poses.get("endernet:multiblock_network_port", ())):
                    pkey = NodeKey(core_key.dimension, px, py, pz)
                    if snap.component_id_of(pkey) == comp_id:
                        rec = self.registry.get(pkey)
                        if rec is not None:
                            port_rec = rec
                            break
            if port_rec is None:
                continue
            wanted_nm[core_key] = (port_rec, machine)

        for old_ck in list(self._mb_nano_providers.keys()):
            old_pk = self._mb_nano_providers[old_ck]
            cur = wanted_nm.get(old_ck)
            if cur is None or cur[0].node_key != old_pk:
                self.patterns.drop_virtual_provider(old_pk)
                del self._mb_nano_providers[old_ck]
                self._mb_nano_bridge_sig.pop(old_ck, None)

        for ck, (port_rec, machine) in wanted_nm.items():
            slot_cap = max(24, machine.pattern_slots)
            is_online = (machine.state == MachineState.ONLINE)
            sig = (port_rec.ref, getattr(machine, "pattern_revision", 0), slot_cap, is_online)
            if self._mb_nano_bridge_sig.get(ck) == sig and self._mb_nano_providers.get(ck) == port_rec.node_key:
                continue
            entries = decode_nano_matrix_entries(machine)
            self.patterns.sync_virtual_provider(
                port_rec.ref,
                "endernet:nano_matrix_core",
                entries,
                slot_count=slot_cap,
                loaded=is_online,
            )
            self._mb_nano_providers[ck] = port_rec.node_key
            self._mb_nano_bridge_sig[ck] = sig

        # 3. 谐振工业加工矩阵 -> PatternStore 虚拟样板提供者
        wanted_im = {}
        for core_key, machine in self.multiblocks.machines.items():
            if not isinstance(machine, IndustrialMatrixMachine) or not machine.formed:
                continue
            comp_id = machine.connected_component_id
            if not comp_id:
                continue
            port_rec = None
            active_pk = getattr(machine, "active_network_port", None)
            if active_pk is not None and snap.component_id_of(active_pk) == comp_id:
                port_rec = self.registry.get(active_pk)
            if port_rec is None:
                for px, py, pz in sorted(machine.functional_poses.get("endernet:multiblock_network_port", ())):
                    pkey = NodeKey(core_key.dimension, px, py, pz)
                    if snap.component_id_of(pkey) == comp_id:
                        rec = self.registry.get(pkey)
                        if rec is not None:
                            port_rec = rec
                            break
            if port_rec is None:
                continue
            wanted_im[core_key] = (port_rec, machine)

        for old_ck in list(self._mb_industrial_providers.keys()):
            old_pk = self._mb_industrial_providers[old_ck]
            cur = wanted_im.get(old_ck)
            if cur is None or cur[0].node_key != old_pk:
                self.patterns.drop_virtual_provider(old_pk)
                del self._mb_industrial_providers[old_ck]
                self._mb_industrial_bridge_sig.pop(old_ck, None)

        for ck, (port_rec, machine) in wanted_im.items():
            total_slots = max(24, sum(machine.tab_slots_cap(m) for m in machine.MACHINE_TAB_IDS))
            is_online = (machine.state == MachineState.ONLINE)
            sig = (port_rec.ref, getattr(machine, "pattern_revision", 0), total_slots, is_online)
            if self._mb_industrial_bridge_sig.get(ck) == sig and self._mb_industrial_providers.get(ck) == port_rec.node_key:
                continue
            entries = decode_industrial_matrix_entries(machine)
            self.patterns.sync_virtual_provider(
                port_rec.ref,
                "endernet:industrial_matrix_core",
                entries,
                slot_count=total_slots,
                loaded=is_online,
            )
            self._mb_industrial_providers[ck] = port_rec.node_key
            self._mb_industrial_bridge_sig[ck] = sig

    def _publish_multiblock_vfx(self):
        """当奇点/纳米矩阵特效快照变化时，推送给在线客户端。"""
        publisher = getattr(self, "_multiblock_vfx_publisher", None)
        if publisher is None:
            return
        snapshot = self.multiblocks.vfx_snapshot()
        if snapshot != getattr(self, "_last_multiblock_vfx", None):
            self._last_multiblock_vfx = snapshot
            publisher(snapshot)

    def _finish_recovery(self):
        # type: () -> None
        """第一次完整推进之后开放业务（12-05 的阶段七）。幂等。"""
        if self.recovery.is_open():
            return
        if not self.started:
            return
        if self.persistence_restore_error:
            return
        self.recovery.mark_ready(self.tick_count)

    def consistency_diagnostics(self):
        # type: () -> dict
        """跨层一致性检查（12-08）。**只读、不改**，结果缓存一份。"""
        report = consistency_report(self)
        self._consistency = report
        return report

    def assert_consistent(self):
        # type: () -> dict
        """一致性问题非空时抛错。**只应在验收时显式调用。**"""
        report = assert_consistent(self)
        self._consistency = report
        return report

    def persistence_diagnostics(self):
        # type: () -> dict
        report = {"enabled": self.persistence_enabled}
        if not self.persistence_enabled:
            report["note"] = (
                "未接存档后端（`persistence_backend`）：驱动器槽位与介质内容"
                "只在内存里，退出世界即丢失。"
            )
            return report
        report["batch"] = self.persistence_batch
        report["interval"] = self.persistence_interval
        report["backend"] = (
            type(self.persistence_backend).__name__
            if self.persistence_backend is not None
            else "injected_repository"
        )
        report["drivers"] = {
            "durable_medium_ids": self.drivers.diagnostics()["durable_medium_ids"],
            "pending_archive_writes": self.drivers.pending_archive_writes(),
            "archive": dict(self.drivers.archive_stats),
        }
        report["ports"] = {
            "pending_archive_writes": self.ports.pending_archive_writes(),
            "pending_states": self.ports.diagnostics()["pending_states"],
            "frozen_ports": self.ports.diagnostics()["frozen_ports"],
            "archive": dict(self.ports.archive_stats),
        }
        #: 分阶段恢复的当前阶段（12-05）。**`ready` 之前业务一律被拒。**
        report["recovery"] = self.recovery.diagnostics()
        report["terminal_inventories"] = {
            "bound": len(self.terminal_archive.bindings),
            "awaiting_discovery": len(self.terminal_archive.pending),
            "last_identity_error": self.terminal_archive.identity_error,
        }
        report["networks"] = {
            "archived": sorted(self.archived_networks),
            "applied": sorted(self._network_state_applied),
        }
        report["repository"] = self.repository.diagnostics()
        if self.persistence_restore_error:
            report["restore_error"] = self.persistence_restore_error
        return report

    def _storage_transfer_storage(self, ref):
        runtime = self.runtimes.runtime_for(ref)
        return runtime.services.get(ServiceId.STORAGE) if runtime is not None else None

    def _transcriber_energy(self, ref):
        runtime = self.runtimes.runtime_of(ref.node_key)
        return runtime.services.get(ServiceId.ENERGY) if runtime is not None else None

    def _transcriber_online(self, ref):
        return self.recovery.is_open() and self.runtimes.device_status(ref).is_online

    def _note_template_fluid_received(self, node_key):
        # type: (object) -> None
        if node_key is not None:
            self._fluid_wakes.add(node_key)

    def _take_fluid_wakes(self):
        # type: () -> set
        if not self._fluid_wakes:
            return set()
        wakes = set(self._fluid_wakes)
        self._fluid_wakes.clear()
        return wakes

    def _wake_template_fluid_ports(self):
        # type: () -> int
        """流体回流槽收到外部写入后，立刻把该样板接口的轮询提前到本帧。"""
        wakes = self._take_fluid_wakes()
        if not wakes:
            return 0
        woken = 0
        for node_key in wakes:
            record = self.registry.get(node_key)
            if record is None:
                continue
            runtime = self.runtimes.runtime_of(node_key)
            if runtime is None:
                continue
            scheduler = runtime.services.get(ServiceId.SCHEDULER)
            if scheduler is not None and scheduler.wake(record.ref):
                woken += 1
        return woken

    def _passive_fluid_supply_slots(self, node_key):
        # type: (object) -> tuple
        ports = getattr(self, "ports", None)
        if ports is None:
            return ()
        state = ports.get(node_key)
        if state is None or state.device_id != PASSIVE_FLUID_PORT_ID:
            return ()
        return tuple(state.config.supply_slots)

    def _sync_passive_fluids(self):
        # type: () -> None
        if self.passive_fluids is None:
            return
        pulse = self.event_binder.counts.get(EventKind.SIM_TICK, 0)
        if pulse == self._passive_fluid_sim_tick:
            return
        previous = self._passive_fluid_sim_tick
        self._passive_fluid_sim_tick = pulse
        if previous < 0 or pulse // 20 != previous // 20:
            self.passive_fluids.discover()
        if self.passive_fluids.api is None:
            return
        for key in list(self._passive_fluid_nodes):
            self.passive_fluids.load(key)

    def _sync_template_fluids(self):
        # type: () -> None
        if self.template_fluids is None:
            return
        pulse = self.event_binder.counts.get(EventKind.SIM_TICK, 0)
        if pulse == self._template_fluid_sim_tick:
            return
        previous = self._template_fluid_sim_tick
        self._template_fluid_sim_tick = pulse
        if previous < 0 or pulse // 20 != previous // 20:
            self.template_fluids.discover()
        if self.template_fluids.api is None:
            return
        for key in list(self._template_fluid_nodes):
            self.template_fluids.load(key)

    def _settle_input_power(self):
        if self.energy_inputs is None:
            return
        pulse = self.event_binder.counts.get(EventKind.SIM_TICK, 0)
        if pulse == self._energy_sim_tick:
            return
        previous = self._energy_sim_tick
        self._energy_sim_tick = pulse
        if previous < 0 or pulse // 20 != previous // 20:
            self.energy_inputs.discover()
        if not self.recovery.is_open():
            return
        networks = {}
        for key in self._energy_nodes:
            record = self.registry.get(key)
            # 发电机是本模组自己的缓存，没有 radium 也照样加载；接入口要 radium 收 FE。
            if record is not None and (self.energy_inputs.api is not None or record.device_id == GENERATOR_ID):
                self.energy_inputs.load(key, record.device_id)
            runtime = self.runtimes.runtime_of(key)
            if runtime is not None and runtime.is_open():
                networks.setdefault(runtime, []).append(key)
        for runtime, keys in networks.items():
            energy = runtime.services.get(ServiceId.ENERGY)
            if isinstance(energy, EnergyService):
                energy.settle_inputs(keys, self.energy_inputs.spend)

    def _tick_context(self):
        # type: () -> dict
        """下传给服务的每帧上下文。只放两个**权威读数**，不放别的。

        - `tick`：逻辑时钟的帧序。服务不得自己数帧——那会在关网、跨帧重建、
          热重载时与它漂移（调度器曾经有一个 `_local_tick` 回退计数器，
          两者混用会让时间倒流，见交付说明）。
        - `frame`：引擎帧号。给「一帧只该发生一次」的东西去重用：
          公平轮转的余量轮会让同一个运行时在一帧里被访问两次，主控时钟
          与 `stats["ticks"]` 靠它按帧而不是按调用次数走。
        """
        return {
            "tick": self.clock.current_tick(),
            "frame": self.tick_count,
        }

    def _drain_events(self):
        # type: () -> tuple
        batch = self.queue.drain(limit=self.drain_limit)
        changes = []
        for event in batch:
            self._invalidate_fluid_ports(event)
            # `handle()` 内部已经经统一出口发布，这里不能再发一次。
            changes.extend(self.lifecycle.handle(event))
        return len(batch), changes

    def _invalidate_fluid_ports(self, event=None):
        # type: (object) -> None
        """边界变化撤销旧地址包装器；下一业务轮重新查询公共端口。"""
        if event is None or event.kind in (
                EventKind.CHUNK_LOADED, EventKind.CHUNK_UNLOADED, EventKind.SHUTDOWN):
            invalidate_all = getattr(self.fluids, "invalidate_all", None)
            if invalidate_all is not None:
                invalidate_all()
        elif event.kind in (EventKind.PLACE, EventKind.REMOVE, EventKind.NEIGHBOR_CHANGED):
            invalidate = getattr(self.fluids, "invalidate", None)
            if invalidate is not None:
                for field in ("node_key", "neighbor_key"):
                    node_key = event.data.get(field)
                    if node_key is not None:
                        invalidate(node_key)

    def _advance_backfill(self):
        # type: () -> int
        """分帧补查已加载区块。

        **区块发现的主要路径是 `CHUNK_LOADED` 事件，不是这里。**
        世界在脚本初始化时尚未加载，之后每个区块加载都会触发事件并附带
        该区块的方块实体列表，因此不会漏。本方法只是兜底与手动重扫入口，
        跑完一次即停止，不每帧重建生成器——否则已知区块越多，
        每帧空转的代价越大。
        """
        if self._backfill_finished:
            return 0
        if self._backfill_generator is None:
            self._backfill_generator = self.lifecycle.plan_startup_backfill()
        done = 0
        while done < self.backfill_chunks_per_tick:
            try:
                next(self._backfill_generator)
            except StopIteration:
                self._backfill_generator = None
                self._backfill_finished = True
                break
            done += 1
        return done

    def reset_backfill(self):
        # type: () -> None
        """重新扫描全部已知区块。用于世界重载或手动重扫。

        两处状态都要清：本对象的分帧游标，以及生命周期里「该区块已补查过」
        的标记。只清前者不会真的重扫——后者会让生成器把每个区块都跳过，
        看起来像成功了其实什么都没做。
        重复扫描是安全的：注册表幂等，不会重复建实例。
        """
        self._invalidate_fluid_ports()
        self._backfill_generator = None
        self._backfill_finished = False
        self.lifecycle.forget_backfill()

    def _sync_driver_mounts(self, ref):
        # type: (object) -> None
        """容器插拔不会触发拓扑重建，槽位变化时单独同步这台驱动器。"""
        runtime = self.runtimes.runtime_for(ref)
        if runtime is None:
            return
        node = runtime.member(ref.node_key)
        storage = runtime.services.get(ServiceId.STORAGE)
        if node is not None and node.ref.matches(ref) and isinstance(storage, StorageService):
            storage.add_node(node)

    def _on_driver_admission_changed(self, changes):
        # type: (list) -> None
        """同域其他设备的负载也会改变本驱动器的准入。"""
        for change in changes:
            before, after = change.before, change.after
            if bool(before and before.ok) == bool(after and after.ok):
                continue
            result = after or before
            # 准入发布早于运行时成员同步。已拆除的旧节点不能再经 add_node 建一台驱动器。
            if self.drivers.get_by_ref(result.ref) is not None:
                self._sync_driver_mounts(result.ref)

    def _note_driver_load_changed(self, node_key):
        # type: (object) -> int
        """插拔介质后立刻重算负载名额，并回填能源需求（04/05）。

        **必须早于后续交易**：否则刚插上的一块盘还按旧准入放行，
        而旧准入不知道这台设备的需求变了。
        """
        changed = self.admission.note_device_load_changed(node_key)
        runtimes = getattr(self, "runtimes", None)
        runtime = runtimes.runtime_of(node_key) if runtimes is not None else None
        state = self.drivers.get(node_key)
        if runtime is not None and state is not None:
            energy = runtime.services.get(ServiceId.ENERGY)
            if isinstance(energy, EnergyService):
                # 取 `disk_count_of`：**从没读到过容器**时送 `None` 过去，
                # 与内存槽同形——判定停在待确认，而不是伪造一个「一块盘都没有」。
                # （`set_device_state` 的既有语义是「`None` 表示不改变」，
                # 因此由读得到变成读不到时，上一次的个数会被保留到重挂为止。）
                energy.set_device_state(
                    state.ref, unit_count=self.drivers.disk_count_of(state.ref))
        return changed

    def _note_memory_load_changed(self, node_key):
        # type: (object) -> None
        """内存条插拔后把根数回填给能源（blocks.md：`内存条个数 × 8 EN/t`）。

        镜像 `_note_driver_load_changed`，但有**两处刻意的不同**：

        - **不调 `admission.note_device_load_changed`**：内存槽的带宽是定义表
          里的固定 2u，不随根数变化。跟着调一次只会白白重算一遍线路准入。
        - 值取 `MemorySlotStore.unit_count_of`，因此「从没读到过容器」会送
          `None` 过去而不是 0——判定停在「待确认」，而不是伪造一个
          「这台设备一根内存条都没有、所以不耗电」的结论。
          **注意 `set_device_state` 的既有语义是「`None` 表示不改变」**，
          因此容器由读得到变成读不到时，上一次的根数会被保留到重挂为止
          （由 `_energy_inputs_of` 重读，与驱动器同形）。
        """
        runtimes = getattr(self, "runtimes", None)
        runtime = runtimes.runtime_of(node_key) if runtimes is not None else None
        state = self.memory_slots.get(node_key)
        if runtime is None or state is None:
            return
        energy = runtime.services.get(ServiceId.ENERGY)
        if isinstance(energy, EnergyService):
            energy.set_device_state(
                state.ref, unit_count=self.memory_slots.unit_count_of(state.ref)
            )

    def _energy_inputs_of(self, runtime, ref, device_id):
        # type: (object, object, str) -> dict
        """只读权威设备状态，不用可被配置命令改写的数量投影。"""
        if device_id == "endernet:transcriber":
            view = self.transcribers.view(ref)
            return {"dynamic_demand": view["demand"] if view is not None else None}
        if device_id == "endernet:storage_transfer":
            view = self.storage_transfers.view(ref)
            return {"dynamic_demand": view["demand"] if view is not None else 0}
        if is_storage_driver(device_id, self.definitions):
            # 硬盘个数来自容器读数（2026-10-04）。**没读到过就是 `None`（待确认）**，
            # 与内存槽同形——读不到不等于一块盘都没有。
            return {"unit_count": self.drivers.disk_count_of(ref)}
        category = self.definitions.get(device_id).category
        if category == CATEGORY_MEMORY:
            # 内存槽的根数来自它自己的容器（2026-10-03）。**没读到过就是
            # `None`（待确认）**，与驱动器「空盘已知零、读不到才未知」同形。
            return {"unit_count": self.memory_slots.unit_count_of(ref)}
        if category == CATEGORY_ASSEMBLY:
            return {"state": DEVICE_WORK if self.patterns.assembly.is_working(ref) else DEVICE_IDLE}
        if category == CATEGORY_WIRELESS:
            # 按配对距离的耗能单位（2026-11-13）：没配对为 0，方块实体还没读到为 None（待确认）
            return {"unit_count": self.wireless.distance_units(ref)}
        if category == CATEGORY_PRODUCTION:
            working = self.production.is_working(ref.node_key)
            return {"state": DEVICE_WORK if working else DEVICE_IDLE}
        if category == CATEGORY_PROCESSOR:
            factory = runtime.services.get(ServiceId.FACTORY)
            if not isinstance(factory, FactoryService):
                return {"state": None}
            working = ref.node_key in factory.working_processors()
            return {"state": DEVICE_WORK if working else DEVICE_IDLE}
        return {}

    def _note_factory_energy_changed(self, runtime):
        # type: (object) -> None
        """租约先记账，再更新能源；同帧下一次主控准入可见新需求。"""
        energy = runtime.services.get(ServiceId.ENERGY)
        if not isinstance(energy, EnergyService):
            return
        for node in runtime.members():
            if node.category == CATEGORY_PROCESSOR:
                inputs = self._energy_inputs_of(runtime, node.ref, node.device_id)
                energy.set_device_state(node.ref, state=inputs["state"])

    def _note_production_state(self, key, working):
        # type: (object, bool) -> None
        """充能器、压印机开工停工：改它在能源服务里的状态，下一次结算按新需求算。"""
        record = self.registry.get(key)
        runtime = self.runtimes.runtime_of(key)
        if record is None or runtime is None:
            return
        energy = runtime.services.get(ServiceId.ENERGY)
        if isinstance(energy, EnergyService):
            energy.set_device_state(record.ref, state=DEVICE_WORK if working else DEVICE_IDLE)

    def _production_power(self, key):
        # type: (object) -> object
        """加工机所在网络有没有电：运行时开着、控制器档位够得上、线路频道获准且能源判定为真才算有。"""
        runtime = self.runtimes.runtime_of(key)
        if runtime is None or not runtime.is_open():
            return False
        record = self.registry.get(key)
        if (record is not None and runtime.master is not None
                and not self.catalog.controller_serves(runtime.master.device_id, record.device_id).allowed):
            return False
        if record is not None and self.admission.status_of(record.ref).ok is not True:
            return False
        energy = runtime.services.get(ServiceId.ENERGY)
        return energy.power_ok(key) if isinstance(energy, EnergyService) else None

    def _note_assembly_energy_changed(self, holder):
        # type: (str) -> None
        """全局实体槽使用权只通知同代设备当前所属网络。"""
        for runtime in self.runtimes.runtimes():
            for node in runtime.members():
                if node.category != CATEGORY_ASSEMBLY or "%s" % (node.ref.as_key(),) != holder:
                    continue
                energy = runtime.services.get(ServiceId.ENERGY)
                if isinstance(energy, EnergyService):
                    inputs = self._energy_inputs_of(runtime, node.ref, node.device_id)
                    energy.set_device_state(node.ref, state=inputs["state"])

    # -- 终端同步的接线（任务 11） --------------------------------------

    def _within_reach(self, anchor, position):
        # type: (tuple, tuple) -> bool
        """光缆交互的距离校验：与终端会话同一条口径（`SessionPolicy`，查不到坐标按拒绝）。"""
        return within_reach(anchor, position, self.session_policy)

    def _on_sync_request(self, event):
        # type: (object) -> object
        """C2S 请求的引擎入口：取身份 → hub 收发 → 把回包发回给同一个玩家。

        **身份只从事件上取**（`__id__`），不从消息体里读——协议层连那个
        字段都没定义，因此这里没有取错的机会。

        **解析与编码都在 hub 里**，这里只做两件适配器做不了的事：从事件
        上取玩家，以及把回包发回给**同一个**玩家。编码不在适配器里做，
        是因为它要用该会话的资源描述表，而那张表按会话逐份发。
        """
        player_id = self.sync_port.source_player_id(event)
        # `payload_of` 摘掉引擎附的身份字段：协议解析器对未知字段拒收整条，
        # 不摘的话每一条请求都会在解析处变成坏包（见该方法的说明）。
        payload = self.sync.receive(player_id, self.sync_port.payload_of(event))
        if payload is None:
            return None
        # 发送失败的计数在 `AdapterSyncPort.listen` 的 `dispatch` 里
        # （`handler_errors`）：这里是引擎回调，异常抛出去由它接住。
        # 在这一层再包一层 try 只会让「引擎坏了」与「这条包坏了」变成
        # 同一个样子，而两者的查法完全不同。
        self.sync_port.send(player_id, payload)
        return payload

    def _on_cursor_death(self, player_id):
        self.network_viewer.close(player_id)
        cursor = self.inventories.cursor_of(player_id)
        if cursor is not None:
            if not cursor.primitives.keep_inventory():
                cursor.drop_remaining()
            self.sync.close_for_player(player_id, "player_died")

    def _return_player_cursor(self, player_id):
        cursor_of = getattr(self.inventories, "cursor_of", None)
        cursor = cursor_of(player_id) if cursor_of else None
        if cursor is not None:
            return cursor.return_to_player(self.inventories.inventory_of(player_id))

    def _on_player_leave(self, player_id):
        # type: (str) -> int
        """玩家离线：关掉他的全部会话与通道观察者，返回关掉的终端会话数量。

        **不注册它的后果不是报错，是会话泄漏**：人走了，订阅表里还留着
        那个会话，发布窗口从此每帧都以为有人在看，而包发给一个已经不在的
        玩家——那正是 11-02 要防的「无人订阅时的空转」。
        """
        closed = len(self.sync.close_for_player(player_id, "player_left"))
        wt = getattr(self, "wireless_terminals", None)
        if wt is not None:
            for wref in wt.refs_of_player(player_id):
                self._return_wireless_items(player_id, wref)
            wt.forget_player(player_id)
        viewer = getattr(self, "network_viewer", None)
        if viewer is not None:
            if hasattr(viewer, "forget_player"):
                viewer.forget_player(player_id)
            else:
                viewer.close(player_id)
        prod = getattr(self, "production", None)
        if prod is not None and hasattr(prod, "on_player_leave"):
            prod.on_player_leave(player_id)
        mb_ui = getattr(self, "multiblock_ui", None)
        if mb_ui is not None and hasattr(mb_ui, "on_player_leave"):
            mb_ui.on_player_leave(player_id)
        ci = getattr(self, "cable_intents", None)
        if ci is not None and hasattr(ci, "_handled_tick"):
            ci._handled_tick.pop(player_id, None)
        vfx_cd = getattr(self, "_multiblock_vfx_cooldowns", None)
        if isinstance(vfx_cd, dict):
            vfx_cd.pop(player_id, None)
        holo_tracker = getattr(self, "_hologram_tracker", None)
        if holo_tracker is not None and hasattr(holo_tracker, "clear_player"):
            holo_tracker.clear_player(player_id)
        cat_srv = getattr(self, "_catalog_service", None)
        if cat_srv is not None and hasattr(cat_srv, "on_player_leave"):
            cat_srv.on_player_leave(player_id)
        slot_req = getattr(self, "_slot_display_requests", None)
        if slot_req is not None and hasattr(slot_req, "on_player_leave"):
            slot_req.on_player_leave(player_id)
        forget = getattr(self.inventories, "forget", None)
        if callable(forget):
            forget(player_id)
        return closed

    def _sync_runtime(self, network_id):
        # type: (str) -> object
        """按**线上网络标识**找运行时，找不到返回 None。

        `RuntimeManager` 只提供「按分量编号取」，而这里要的是反方向。线性
        扫一遍，而不是把编号从字符串解析回来：解析要假定 `network_id_of`
        的写法可逆，而它正是项目里唯一做这个转换的地方——反过来依赖它，
        等于把「转换可逆」变成一条没人维护的隐含约定。网络数量是个位数，
        这一层的代价可以忽略（同形的只读查找先例见 `application.py`）。
        """
        for runtime in self.runtimes.runtimes():
            if TerminalSyncHub.network_id_of(runtime.component_id) == network_id:
                return runtime
        return None

    def _factory_of(self, node_key):
        # type: (object) -> object
        """某台设备所在网络的工厂服务（09），没有就返回 None。

        给 07-05 的契约入口 `PatternProviderPort.push_inputs` 用：它要把料
        备到那台设备的口上，而「哪台设备属于哪张网络、那张网络的工厂服务
        是哪一份」是装配层才知道的事实。

        **必须是绑定方法、不能在这里当场求值**：`self.patterns` 在
        `self.runtimes` **之前**构造（`docstring` 里那句「样板装在方块容器里，
        不能因为运行时重建而消失」正说明了这个顺序），构造那一刻
        `self.runtimes` 还不存在。绑定方法把求值推迟到真正被调到时，
        而那时装配早就完成了——与 `_sync_storage_of` 同一个道理。

        按位置**现取**还有第二个理由：设备会被拆下来装到别的网络上，
        而提供者状态是跟着方块容器走的。存一个服务引用就会拿着旧网络的
        那一份去备料。

        **这条门面不绕过准入**：`stage_inputs` 内部走的仍是
        `OrderExecutor._port_stage` → 注入的 `PortGateway` → 主控的
        去重账本与准入链。这里只是把「哪份服务」查出来。
        """
        runtime = self.runtimes.runtime_of(node_key)
        if runtime is None:
            return None
        return runtime.services.get(ServiceId.FACTORY)

    def _storage_service_of(self, network_id):
        # type: (str) -> object
        """某个网络的**真实**存储服务，没有就返回 None。

        **只读路径：不订阅服务、不碰 `ServiceId.ALL`**（先例见
        `application.py` 的 `debug_query`）。`ServiceRegistry.get` 在缺失时
        返回 `None`，正好是调用方要的「这个网络现在读不到库存」；真正的结论
        （`RESYNC_NO_STORAGE`）由 hub 下，这里不替它判。

        **规划与准入一律走这一个口子**（预览、下单都读真实库存与预留）。
        终端列表那另一半走 `_sync_storage_of` 的显示投影——两者**必须分开**：
        投影带着「有样板」这一列与自己的版本号，拿它去规划会把显示来源
        当成库存来源。
        """
        runtime = self._sync_runtime(network_id)
        if runtime is None:
            return None
        return runtime.services.get(ServiceId.STORAGE)

    def _member_keys_of(self, network_id):
        # type: (str) -> tuple
        """某个网络当前的成员位置。取不到运行时就是空元组。

        给显示投影算「本网络的样板产物」用。**现取不缓存**：设备会被拆下来
        装到别的网络上，存一份快照会让 `+` 标记留在已经不属于它的那张网里。
        """
        runtime = self._sync_runtime(network_id)
        if runtime is None:
            return ()
        return tuple(runtime.member_keys())

    def _pattern_products_for(self, members):
        # type: (object) -> tuple
        """给一批成员位置，返回它们的样板产物键。**显示用途，不是交易资格。**

        用 `candidates(include_unavailable=True)` 而不是默认口径：契约第 1 节
        明写「离线提供者的候选可用性与注册存续分开」，`+` 只说「有人能做」，
        不说「现在做得了」。`_ensure_index` 内部已经排除不可派发的过时样板，
        因此与规划器看到的那一份一致。

        **不能拿 `output_keys()` 当准入凭据**（交接表专门警告过它的诊断口径），
        这里只用它当**枚举源**：能派发的产物键有哪些，逐个问谁的提供者在本网络。
        """
        store = self.patterns
        if store is None or not members:
            return ()
        out = []
        for key in store.output_keys():
            for candidate in store.candidates(key, include_unavailable=True):
                if candidate["provider"].node_key.as_key() in members:
                    out.append(key)
                    break
        return tuple(out)

    def _sync_storage_of(self, network_id):
        # type: (str) -> object
        """某个网络的**显示投影**（11 的物品视图发布口），没有存储服务时 None。

        返回的不是 `StorageService` 本身，而是 `NetworkItemProjection`——
        它同样满足 `_STORAGE_READ_PORT`，但行里多一列 `has_pattern`，
        版本也是自己的显示版本。**只有 hub 走这里**；规划与预览读
        `_storage_service_of`。

        投影因此**成为 `StorageService.take_dirty_keys()` 的唯一消费者**，
        于是那个方法的 `publish_version` 从此只是它自己的排空计数，
        不再等于终端看到的物品视图版本。要读终端版本就读
        `projection.publish_version`。
        """
        storage = self._storage_service_of(network_id)
        if storage is None:
            return None
        projection = self._projections.get(network_id)
        if projection is None:
            projection = NetworkItemProjection(
                network_id,
                storage_of=lambda: self._storage_service_of(network_id),
                members_of=lambda: self._member_keys_of(network_id),
                products_of=self._pattern_products_for,
                # 取不到样板索引时给 `None`：投影退化成「每轮重算产物集合」，
                # 代价是多扫几次，方向是多算而不是漏算。
                products_revision=getattr(self.patterns, "product_revision", None),
            )
            self._projections[network_id] = projection
        return projection

    def _is_crafting_terminal(self, device_ref):
        # type: (object) -> bool
        """这台设备是不是合成终端。

        判据是**注册表里的方块型号**，不是「能不能拿到工作台」——反过来的
        话，任何一次误调用都会给一个不存在的设备造出一台空工作台，
        而「这台方块没有九宫格」与「它的九宫格是空的」在界面上是两回事。

        查不到记录时返回假（**拒绝**，不是放行）：代次对不上、方块已被拆、
        区块未加载都会走到这里，那时候放行等于让一条陈旧请求动到
        某个来路不明的工作台。
        """
        if device_ref is None:
            return False
        return self._terminal_kind_of(device_ref) == CRAFTING_TERMINAL_DEVICE_ID

    def _terminal_kind_of(self, device_ref):
        # type: (object) -> object
        """这台设备（或这块光缆面板 / 便携无线终端）按哪种**整方块**设备算；对不上返回 None。

        面板与对应的整方块终端行为完全相同（全局约束 9）：工作台、样板槽、终端库存表都按
        这个判。对不上 = 代次不对、方块已被拆、那一面已经没有面板（`catalog.resolve`）。
        """
        if device_ref is None:
            return None
        wt_kind = self.wireless_terminals.kind_of(device_ref)
        if wt_kind is not None:
            return wt_kind
        record, device_id = self.catalog.resolve(self.registry, device_ref)
        if record is None:
            return None
        return self.catalog.whole_block_of(device_id)

    def _sync_craft_of(self, device_ref):
        # type: (object) -> object
        """合成终端的九宫格状态（11-04），非合成终端返回 `None`。

        **返回 `None` 与「返回一个空格子」是两回事**：前者是「这台设备没有
        工作台」，后者是「你的原料没了」。同步层据此决定发不发。

        预览（`preview`）在这里算：它要查引擎配方表，而 `sync/terminal.py`
        不许 import 引擎。判定照旧是**格子里实际有什么**，不是保留的配方
        备忘——玩家可能把格子动过。
        """
        if not self._is_crafting_terminal(device_ref):
            return None
        grid = self.workbench.get(device_ref)
        if grid is None:
            return None
        return {
            "revision": grid.revision,
            "slots": [_craft_slot_row(index, grid.entry(index))
                      for index in range(SLOT_COUNT)],
            "recipe": grid.recipe or "",
            "preview": self._craft_preview(grid),
        }

    def _craft_preview(self, grid):
        # type: (object) -> object
        """当前摆位能做出什么。**不做合成**，只回答界面「点了会怎样」。"""
        if self.recipes is None:
            return None
        return preview_of(grid, self.recipes)

    # -- 样板终端（11-05）----------------------------------------------

    def _is_template_terminal(self, device_ref):
        # type: (object) -> bool
        """这台设备是不是样板终端。判据与 `_is_crafting_terminal` 逐字同形：
        查注册表里的方块型号，查不到时返回假（**拒绝**，不是放行）——
        代次对不上、方块已被拆、区块未加载都会走到这里，那时候放行等于让
        一条陈旧请求动到某个来路不明的样板槽。"""
        if device_ref is None:
            return False
        return self._terminal_kind_of(device_ref) == TEMPLATE_TERMINAL_DEVICE_ID

    def _template_stack_limit(self, resource_key):
        # type: (object) -> int
        """一块样板物品能叠几个。**取自定义表**（工厂样板 64）。

        领域层不许 import 引擎、也不该把那个数复制一份，因此这条是**注入的
        回调**。不是样板物品的键退回 1——那是保守那侧：叠少了玩家再放一次，
        叠多了会占掉一格里本该装别的东西的位置。
        """
        if resource_key is None:
            return 1
        try:
            return self.definitions.get_template(resource_key.name).max_stack_size
        except KeyError:
            return 1

    def _drop_template_items(self, node_key, items):
        # type: (tuple, list) -> int
        """方块被拆时，把两个真实槽里的实物掉在原地（User 2026-10-02）。

        **只需要一个维度与一个坐标**，因此离线、无主控、没有玩家在旁边时
        照样成立——这正是「掉落」这一侧比「还给拆方块的玩家」更好的地方
        （`BlockRemoveServerEvent` **不带 `playerId`**，那条路根本走不通）。
        真的掉出来几件由世界适配器回答，不是「我调过了」。
        """
        return self.world.drop_items_at(node_key, items)

    def _template_preview(self, state):
        # type: (object) -> object
        """合成模式当前摆位能做出什么。工厂模式不看它（产物由玩家配）。

        **不做合成**，只回答界面「点了会怎样」。引擎那边炸了就让异常穿出去：
        `_publish_template_state` 那里有兜底，会变成「这一帧不发」而不是
        「预览为空」——后者会被读成「摆的东西没有配方」，而真相是查询坏了。
        """
        if state.config.mode != PATTERN_MODE_CRAFTING or self.template_recipes is None:
            return None
        if state.config.has_fluid(GROUP_SOURCE):
            return None
        return detect_crafting_output(
            state.config.cells(GROUP_SOURCE), self.template_recipes)

    def _template_output_rows(self, config, preview):
        # type: (object, object) -> list
        """虚拟输出格的三行。

        合成模式**不是读配置**：那三格在配置里恒为空（编辑被锁），界面看到
        的是服务端算出来的——中间那格是检测到的产物，上下两格**空着且锁定**
        （界面按 `mode` 把它们整个藏掉，User 2026-10-02 定）。

        **三格的「没有东西」一律发空行，不发占位图标**（User 2026-10-02 改；
        中间那格原先在没有检测到配方时发 `minecraft:barrier`）。空行由
        `id_aux` 回 0 表达，与下半屏背包槽是同一套做法。

        两条路在界面层长得像，**别混**：本消息走的是集合绑定，回 0 就清掉了
        图标；而 `SetUiItem(Item("minecraft:air"))` 那条（搬运动画在用）
        清不掉，会留着上一件渲染的物品。上下两格在合成模式下根本不画
        （`TemplateView.visible` 只放中间那格过），发什么都会在切到工厂模式、
        它们变可见的那一刻露出来——所以这里同样是空行。

        `locked` 仍然由服务端给：客户端不按模式自己推，两份判断迟早分叉，
        而症状是「点了没反应」。
        """
        if config.mode != PATTERN_MODE_CRAFTING:
            return [_template_slot_row(index, config.cell(GROUP_OUTPUTS, index))
                    for index in range(OUTPUT_CELL_COUNT)]
        rows = []
        for index in range(OUTPUT_CELL_COUNT):
            # 上下两格恒空（界面不画它们）；中间那格是检测到的产物，
            # **没检测到就同为空行**——不再发 barrier 占位。
            if index != CRAFT_PREVIEW_CELL:
                entry = None
            else:
                entry = _entry_of_preview(preview)
            rows.append(_template_slot_row(index, entry, locked=True))
        return rows

    def _sync_template_of(self, device_ref):
        # type: (object) -> object
        """样板终端的真实槽与虚拟配置（11-05），非样板终端返回 `None`。

        **返回 `None` 与「返回一份空配置」是两回事**：前者是「这台设备不是
        样板终端」，后者是「你配的东西没了」。

        `input` / `result` 两条各只有一行，因此行里的 `slot` 恒为 0——
        它表示的是**在各自那一组里的位置**，不是设备槽号；设备槽号由组名
        给（`input` / `result`），两者不会混。
        """
        if not self._is_template_terminal(device_ref):
            return None
        # **用 `state_for` 而不是 `get`**：一台刚放下的样板终端也要画得出来。
        # 与合成终端那边不同——那台的九宫格空着就等于「还没导入」，
        # 发不发都一样；这台不行：模式、三个输出格（合成模式下中间那格是
        # 自动检测出来的预览）都是**服务端算出来的**，不发就整块界面空着。
        # `state_for` 被 `_is_template_terminal` 挡在前面，因此这里不会给
        # 一台不是样板终端的方块造出状态。
        state = self.templates.state_for(device_ref)
        if state is None:
            return None
        config = state.config
        policy = self.template_policy
        result_entry = state.slots.entry(RESULT_SLOT)
        return {
            "revision": state.revision,
            "mode": config.mode,
            "source": [
                _template_slot_row(index, config.cell(GROUP_SOURCE, index))
                for index in range(SOURCE_CELL_COUNT)
            ],
            "outputs": self._template_output_rows(
                config, self._template_preview(state)),
            "input": [_template_slot_row(0, state.slots.entry(INPUT_SLOT))],
            "result": [_template_slot_row(0, result_entry)],
            "result_preview": _template_result_preview(result_entry),
            "limits": {
                "max_count": policy.max_config_count,
                "default_count": policy.encode_count_per_cell,
            },
        }

    # -- 工厂终端（11-06）----------------------------------------------

    def _sync_order_of(self, network_id):
        # type: (str) -> object
        """一条网络的活跃订单、剩余内存与配方树（11-06）；读不到返回 `None`。

        **按网络取，不按设备取。** 订单属于网络（`FactoryService.attach()`
        按 `component_id` 新建，两张网络绝不共享），两台工厂终端看的是
        同一份；因此形参是线上网络标识，与 `_sync_storage_of` 同形。

        **`None` 的三种含义只报一种**：没有运行时、工厂服务没挂上、服务
        还没 `attach`（`orders` 为 None）。三者对界面都是「现在读不到订单」，
        hub 据此**一条都不发**——发一份空列表会被读成「一单都没有」，
        而那是另一个结论（同 `_sync_template_of` 的纪律）。

        **只读路径**：不订阅服务、不预留、不推进订单，同 `_sync_storage_of`。

        **视图种类不是权限**：任何一条能开起来的会话都能按 `VIEW_ORDER`
        读本网络的订单——开关会话的人本来就得站在本网络的一台设备前、
        距离与维度都复核过（`sessions._check_target`），而订单信息不比对
        他公开的库存更多。这里因此不按方块型号设卡。
        """
        runtime = self._sync_runtime(network_id)
        if runtime is None:
            return None
        factory = runtime.services.get(ServiceId.FACTORY)
        if factory is None:
            return None
        store = getattr(factory, "orders", None)
        if store is None:
            return None
        orders = []
        sources = []
        for order in store.live():
            orders.append(_order_row(order))
            sources.extend(_order_source_rows(order))
        return {
            "memory": _order_memory(factory),
            "orders": orders,
            "sources": sources,
        }

    def _sync_preview_of(self, network_id):
        # type: (str) -> object
        """一条网络的下单预览服务（11 增量）；读不到返回 `None`。

        **只读路径**：不订阅服务、不推进预览、不碰 `ServiceId.ALL`
        （同 `_sync_storage_of`）。`None` 的含义是「这条网络现在没有预览
        服务」，hub 据此**一条都不发**——发一份空结果会被读成「没有缺料」，
        而那正是会让玩家点下「下单」的那一个结论。
        """
        runtime = self._sync_runtime(network_id)
        if runtime is None:
            return None
        factory = runtime.services.get(ServiceId.FACTORY)
        if factory is None:
            return None
        return getattr(factory, "previews", None)

    def _sync_status_of(self, device_ref):
        # type: (object) -> object
        """一台设备的总体在线/离线（11-08/11-13），没有运行时也照样回答。

        **只读路径**：`RuntimeManager.device_status` 在没有运行时、没有
        主控、断电、超载、分量不存在时都给结论（`compose_device_status`
        合成），不订阅服务、不预留、不写任何东西——这正是 11-08 那句
        「状态查询不触发业务写入」所依赖的性质。缺代次/位置的复核在
        `sync/device_status.read_status` 里做，这里只负责把设备身份换成
        结论。
        """
        if self.wireless_terminals.is_wireless_ref(device_ref):
            resolved = self._resolve_wireless_ref(device_ref)
            if resolved is not None:
                from .network.controller import DeviceNetworkStatus

                proxy_ref, terminal_kind = resolved
                base = self.runtimes.device_status(proxy_ref)
                return DeviceNetworkStatus(
                    device_ref.node_key,
                    device_ref.generation,
                    terminal_kind,
                    bool(base.is_online),
                    base.validity,
                    base.master_instance_id,
                    base.run_state,
                    True,
                    base.power_ok,
                    base.bandwidth_domain_id,
                    base.domain_ids,
                    ui_applicable=True,
                    version=base.version,
                    reasons=base.reasons,
                    notes=base.notes,
                )
        return self.runtimes.device_status(device_ref)

    def _sync_info_of(self, device_ref):
        # type: (object) -> object
        """一台设备界面上的数（2026-11-18），只读。设备不在注册表或代次对不上返回 None。

        能量取所在网络能源服务的合计：需求、本刻实供、本机耗能，加上网络里接入口与
        发电机存着的 EN。数据行按设备类别写，写法在 `sync/device_info.py`。
        """
        if self.wireless_terminals.is_wireless_ref(device_ref):
            return self._wireless_sync_info_of(device_ref)
        record = self.registry.get(device_ref.node_key)
        if record is None or record.ref.generation != device_ref.generation:
            return None
        device_id = record.device_id
        definition = self.definitions.get(device_id)
        category = definition.category if definition is not None else None
        runtime = self.runtimes.runtime_for(device_ref)
        energy_service = runtime.services.get(ServiceId.ENERGY) if runtime is not None else None
        if not isinstance(energy_service, EnergyService):
            energy_service = None
        member = energy_service.member_of(device_ref.node_key) if energy_service is not None else None
        energy = None
        if energy_service is not None and member is not None:
            stored = None
            if self.energy_inputs is not None:
                stored = self.energy_inputs.stored_en(
                    [key for key in self._energy_nodes if runtime.contains_node(key)])
            reactor_stored = self._reactor_stored_en(runtime.component_id)
            if reactor_stored > 0:
                stored = (stored or 0) + reactor_stored
            energy = device_info.energy_part(
                energy_service.totals(), member.demand,
                energy_service.power_ok(device_ref.node_key), stored)
        state_text = self.runtimes.device_status(device_ref).to_dict()["run_state_text"]
        rows, progress = [], None
        if category == CATEGORY_CONTROLLER:
            totals = energy_service.totals() if energy_service is not None else {}
            rows = device_info.controller_rows(
                state_text, len(runtime.member_keys()) if runtime is not None else 0,
                totals.get("suppliers", 0), energy)
        elif category == CATEGORY_PROCESSOR:
            working = member is not None and member.state == DEVICE_WORK
            rows = device_info.processor_rows(state_text, working, member.demand if member else None)
            progress = 1.0 if working else 0.0
        elif category == CATEGORY_PROCESSOR_CONNECTOR:
            processors = working = 0
            if energy_service is not None:
                for key in runtime.member_keys():
                    other = energy_service.member_of(key)
                    if other is not None and self.catalog.category_of(other.device_id) == CATEGORY_PROCESSOR:
                        processors += 1
                        working += other.state == DEVICE_WORK
            rows = device_info.connector_rows(state_text, processors, working)
        elif category == CATEGORY_ENERGY_INPUT:
            supply = member.supply if member is not None else None
            if device_id == ENERGY_INPUT_ID:
                fe = self.energy_inputs.buffered_fe(device_ref.node_key) if self.energy_inputs else None
                rows = device_info.input_rows(fe, FE_PER_EN, supply)
            else:
                rows = device_info.source_rows(supply, energy)
        elif device_id == TRANSCRIBER_ID:
            rows = self.transcribers.rows(device_ref)
            progress = 1.0 if self.transcribers.working(device_ref) else 0.0
        elif device_id == STORAGE_TRANSFER_ID:
            rows = self.storage_transfers.rows(device_ref)
            progress = 1.0 if self.storage_transfers.working(device_ref) else 0.0
        elif category == CATEGORY_ASSEMBLY:
            progress = 1.0 if self.patterns.assembly.is_working(device_ref) else 0.0
        view = {
            "device_id": device_id,
            "generation": device_ref.generation,
            "energy": energy,
            "rows": rows,
            "progress": progress,
        }
        if device_id in ("endernet:bus_template_io", "endernet:assembly_chamber"):
            pat_state = self.patterns._states.get(device_ref.node_key.as_key())
            slot_out = {}
            if pat_state is not None:
                for slot_idx, entry in (pat_state.entries or {}).items():
                    outputs = getattr(getattr(entry, "definition", None), "outputs", None)
                    if outputs and outputs[0].key.is_item():
                        slot_out[str(int(slot_idx))] = [
                            str(outputs[0].key.name),
                            int(outputs[0].key.aux or 0),
                        ]
            view["pattern_outputs"] = slot_out
        return view

    def _sync_port_of(self, device_ref):
        # type: (object) -> object
        """一台**接口设备**的配置视图（11-07）；不是接口就返回 `None`。

        **只读路径**：`get_by_ref` 只查表（它的键就是 `(位置, 代次)`，因此
        查得到即身份已经对上），`config_view` 只读配置与缓冲摘要，不订阅
        服务、不唤醒设备、不写任何东西——与 `_sync_status_of` 同一条纪律。

        **「这是不是一台接口」由 store 回答，不按方块名猜**：`PortStore`
        在设备生命周期事件里 `ensure` 的正是那几台接口方块（见
        `adapters` 与 `io.is_port_device`），因此查不到就是「不是接口」，
        而这正是 `sync/device_config.read_config` 要的那一声 `None`。
        """
        if device_ref is None:
            return None
        state = self.ports.get_by_ref(device_ref)
        if state is None:
            return None
        return config_view(state, self.ports.policy, self.ports)

    def _sync_context_of(self, player_id, device_ref):
        # type: (str, object) -> object
        """把一个会话请求需要的外部事实解析成 `SessionContext`。

        **全部事实都由服务端自己查**：设备还在不在（注册表）、属于哪个网络
        与哪一任主控（运行时）、玩家在哪个维度、离得多远（端口）。客户端
        申报的只有「我想开哪台设备的界面」，那是请求，不是依据。

        任何一项查不到都不在这里拒绝，而是如实填 `None`——拒绝的判据集中在
        `SessionRegistry.check()` 一处（各条理由还分先后）。分两处判迟早会
        出现「这里放行、那里拒绝」的形状。
        """
        if device_ref is None:
            return None
        if self.wireless_terminals.is_wireless_ref(device_ref):
            return self._wireless_sync_context_of(player_id, device_ref)
        blocker = self._part_blocker(device_ref)
        runtime = self.runtimes.runtime_of(device_ref.node_key)
        if runtime is None and blocker is None:
            return None
        record_ref = self._current_ref(device_ref)
        dimension = None
        position = None
        if self.sync_port is not None:
            # 查不到是常态（玩家刚离线、实体刚卸载），端口把这类归为 None，
            # 会话校验按 `require_position` 处理——默认是拒绝。
            dimension = self.sync_port.dimension_of(player_id)
            position = self.sync_port.position_of(player_id)
        if runtime is None:
            # 挂在面板底座上的面板：没有运行时也要把「为什么」说清楚
            return SessionContext(
                player_id, record_ref, None, None, None, network_workable=False,
                player_dimension=dimension, player_position=position, blocker=blocker,
            )
        master = runtime.master
        if blocker is None and (master is None or not runtime.is_open()):
            component = self.topology.snapshot().components.get(runtime.component_id)
            if component is not None:
                comp_reasons = component.reason_list()
                if comp_reasons:
                    blocker = (comp_reasons[0].code, comp_reasons[0].detail)
        return SessionContext(
            player_id,
            # **传 `record.ref` 而不是 `record`**：`record_ref` 的类型是
            # `DeviceRef`（`check()` 要拿它与请求里的那个 `matches`），而
            # `DeviceRecord` 只是持有 `ref` 的一个记录，不是 `DeviceRef` 的
            # 子类。传错的表现不是报错——`matches` 对非 `DeviceRef` 一律返回
            # False，于是**每一个** `session_open` 都被判成 `STALE_INSTANCE`，
            # 症状是「终端一台都打不开」。
            record_ref,
            TerminalSyncHub.network_id_of(runtime.component_id),
            self._epoch_of(runtime.component_id),
            master.instance_id if master is not None else None,
            network_workable=runtime.is_open(),
            player_dimension=dimension,
            player_position=position,
            blocker=blocker,
        )

    # -- 便携无线终端（绑定 4 级主骨干 + 信号覆盖范围）-------------------------

    def _resolve_wireless_ref(self, device_ref):
        # type: (object) -> object
        """将便携无线终端虚拟引用解析为 `(主骨干耦合口 DeviceRef, 等效终端方块 ID)`。"""
        binding = self.wireless_terminals.get(device_ref)
        if binding is None:
            return None
        master = self.multiblocks.machine_at(binding.master_key)
        if master is None or not master.formed or not master.is_master_controller():
            return None
        comp_id = master.connected_component_id
        if not comp_id:
            return None
        runtime = self.runtimes.runtime(comp_id)
        if runtime is None or runtime.master is None:
            return None
        return (runtime.master.ref, binding.terminal_kind)

    def _wireless_sync_context_of(self, player_id, device_ref):
        # type: (str, object) -> object
        """构建便携无线终端的 `SessionContext`：实时校验主骨干在线与信号覆盖范围。"""
        binding = self.wireless_terminals.get(device_ref)
        if binding is None or binding.player_id != str(player_id):
            return None
        dimension = None
        position = None
        if self.sync_port is not None:
            dimension = self.sync_port.dimension_of(player_id)
            position = self.sync_port.position_of(player_id)
        cov = self.wireless_terminals.evaluate_coverage(
            binding.master_key, dimension, position
        )
        master = self.multiblocks.machine_at(binding.master_key)
        runtime = (
            self.runtimes.runtime(master.connected_component_id)
            if (master is not None and master.connected_component_id)
            else None
        )
        if not cov.ok:
            return SessionContext(
                player_id,
                binding.ref,
                TerminalSyncHub.network_id_of(runtime.component_id) if runtime is not None else None,
                self._epoch_of(runtime.component_id) if runtime is not None else None,
                runtime.master.instance_id if (runtime is not None and runtime.master is not None) else None,
                network_workable=False,
                player_dimension=dimension,
                player_position=position,
                blocker=(cov.reason or Reason.OUT_OF_RANGE, cov.detail or u"超出信号覆盖范围"),
                max_distance=cov.max_range if cov.max_range > 0 else None,
                anchor_position=cov.anchor_pos,
                allow_cross_dimension=cov.via_relay,
            )
        if runtime is None:
            return SessionContext(
                player_id,
                binding.ref,
                None,
                None,
                None,
                network_workable=False,
                player_dimension=dimension,
                player_position=position,
                blocker=(Reason.MASTER_ABSENT, u"绑定的 4 级终界骨干未接入网络"),
                max_distance=cov.max_range,
                anchor_position=cov.anchor_pos,
                allow_cross_dimension=cov.via_relay,
            )
        master_ctrl = runtime.master
        blocker = None
        if master_ctrl is None or not runtime.is_open():
            component = self.topology.snapshot().components.get(runtime.component_id)
            if component is not None:
                comp_reasons = component.reason_list()
                if comp_reasons:
                    blocker = (comp_reasons[0].code, comp_reasons[0].detail)
        return SessionContext(
            player_id,
            binding.ref,
            TerminalSyncHub.network_id_of(runtime.component_id),
            self._epoch_of(runtime.component_id),
            master_ctrl.instance_id if master_ctrl is not None else None,
            network_workable=runtime.is_open(),
            player_dimension=dimension,
            player_position=position,
            blocker=blocker,
            max_distance=cov.max_range,
            anchor_position=cov.anchor_pos,
            allow_cross_dimension=cov.via_relay,
        )

    def _wireless_sync_info_of(self, device_ref):
        # type: (object) -> object
        binding = self.wireless_terminals.get(device_ref)
        if binding is None:
            return None
        resolved = self._resolve_wireless_ref(device_ref)
        energy = None
        if resolved is not None:
            proxy_ref = resolved[0]
            runtime = self.runtimes.runtime_for(proxy_ref)
            energy_service = runtime.services.get(ServiceId.ENERGY) if runtime is not None else None
            if isinstance(energy_service, EnergyService):
                stored = None
                if self.energy_inputs is not None:
                    stored = self.energy_inputs.stored_en(
                        [key for key in self._energy_nodes if runtime.contains_node(key)]
                    )
                reactor_stored = self._reactor_stored_en(runtime.component_id)
                if reactor_stored > 0:
                    stored = (stored or 0) + reactor_stored
                energy = device_info.energy_part(
                    energy_service.totals(),
                    0,
                    energy_service.power_ok(proxy_ref.node_key),
                    stored,
                )
        return {
            "device_id": binding.terminal_kind,
            "generation": device_ref.generation,
            "energy": energy,
            "rows": [],
            "progress": None,
        }

    def _on_terminal_session_closed(self, session):
        # type: (object) -> None
        if self.wireless_terminals.is_wireless_ref(session.device_ref):
            self._return_wireless_items(session.player_id, session.device_ref)

    def _return_wireless_items(self, player_id, ref):
        # type: (str, object) -> int
        """回收便携合成/样板终端真实槽位里的物品，先还背包、溢出掉脚下，避免零散丢物。"""
        items = []
        grid = self.workbench.get(ref)
        if grid is not None:
            grid_items = []
            for index in range(SLOT_COUNT):
                entry = grid.entry(index)
                if entry is not None:
                    grid_items.append(entry)
            if grid_items:
                grid.clear()
                items.extend(grid_items)
        state = self.templates.get(ref)
        if state is not None:
            for slot in (INPUT_SLOT, RESULT_SLOT):
                entry = state.slots.entry(slot)
                if entry is not None:
                    taken = state.slots.take_at(slot, entry[1])
                    if taken > 0:
                        items.append((entry[0], taken))
        if not items:
            return 0
        remainders = []
        returned = 0
        endpoint = None
        bag = None
        if self.inventories is not None:
            ep_fn = getattr(self.inventories, "endpoint_of", None)
            if callable(ep_fn):
                endpoint = ep_fn(player_id)
            if endpoint is None:
                inv_fn = getattr(self.inventories, "inventory_of", None)
                if callable(inv_fn):
                    bag = inv_fn(player_id)
        for key, count in items:
            moved = 0
            if endpoint is not None or bag is not None:
                self._wireless_return_seq += 1
                op_id = "wt_ret:%d" % self._wireless_return_seq
                try:
                    if endpoint is not None:
                        receipt = endpoint.commit_insert(op_id, key, count)
                    else:
                        receipt = bag.insert(op_id, key, count)
                    moved = int(getattr(receipt, "moved", 0) or 0)
                except Exception:
                    moved = 0
            returned += moved
            if count > moved:
                remainders.append((key, count - moved))
        if remainders:
            dim = self.sync_port.dimension_of(player_id) if self.sync_port is not None else None
            pos = self.sync_port.position_of(player_id) if self.sync_port is not None else None
            if dim is not None and pos is not None:
                drop_key = NodeKey(int(dim), int(pos[0]), int(pos[1]), int(pos[2]))
            else:
                drop_key = ref.node_key
            try:
                returned += int(self.world.drop_items_at(drop_key, remainders) or 0)
            except Exception:
                pass
        return returned

    def _inspect_remote_modem(self, player_id, node_key):
        text = self.remote_modems.inspect_text(node_key)
        if text:
            self._send_wireless_tip(player_id, text)

    def _send_wireless_tip(self, player_id, message):
        # type: (str, object) -> None
        if not player_id or not message:
            return
        try:
            self.cable_intent_port.notify(player_id, message, WIRELESS_TITLE)
        except Exception:
            pass

    def _handle_wireless_terminal_use(
        self,
        player_id,
        item_id,
        sneaking=False,
        target_dim=None,
        target_pos=None,
        target_block=None,
    ):
        # type: (str, str, bool, object, object, object) -> bool
        """处理便携无线终端的绑定与远程打开交互。"""
        if not player_id or not self.wireless_terminals.is_wireless_item(item_id):
            return False
        if not self._wireless_use_limiter.allow(player_id):
            return False

        from ..common.multiblock_palette import CORE_BLOCK_IDS

        if target_block == "endernet:backbone_matrix_core" and target_pos is not None:
            raw = self.item_exchange.held_data(player_id, item_id, WIRELESS_DATA_KEY)
            if sneaking or parse_binding_data(raw) is None:
                ok, msg = self.wireless_terminals.bind_to_core(
                    player_id, item_id, target_dim if target_dim is not None else 0, target_pos
                )
                self._send_wireless_tip(player_id, msg)
                return ok

        if sneaking:
            if target_block and (
                self.definitions.category_of(target_block) == CATEGORY_CONTROLLER
                or target_block in CORE_BLOCK_IDS
            ):
                self._send_wireless_tip(
                    player_id,
                    u"§c便携无线终端只能绑定到已成型的 4 级终界骨干主控核心",
                )
            return False

        pdim = self.sync_port.dimension_of(player_id) if self.sync_port is not None else None
        ppos = self.sync_port.position_of(player_id) if self.sync_port is not None else None
        if pdim is None:
            pdim = target_dim
        if ppos is None:
            ppos = target_pos
        ok, ui_key, params, msg = self.wireless_terminals.prepare_open(
            player_id, item_id, pdim, ppos
        )
        if not ok:
            self._send_wireless_tip(player_id, msg)
            return False
        push_screen(player_id, ui_key, params)
        return True

    def _part_blocker(self, device_ref):
        # type: (object) -> object
        """面板挂在面板底座上（2026-11-10）：会话直接按「面板没有接在光缆上」拒绝，状态栏
        显示的就是这一句（与 `compose_device_status` 同一口径）；别的情况为 None。"""
        if not is_part_ref(device_ref):
            return None
        record = self.registry.get(device_ref.node_key)
        if record is None or not self.definitions.is_part_holder(record.device_id):
            return None
        return (Reason.PART_NOT_ON_CABLE, "面板没有接在光缆上")

    def _current_ref(self, device_ref):
        # type: (object) -> object
        """这台设备（或这块面板）的位置上**现在**的那个实例；什么都没有为 None。

        整方块设备：这一格现在的记录（代次可能已经变了——那是「被替换」，由会话校验判）。
        光缆面板（阶段 D）：宿主这一格现在的记录 + 同一面现在挂着面板 → 面板引用（宿主的
        代次）；那一面已经没有面板 → None（会话校验报「已被拆除」）。距离与维度都按宿主那一格。
        """
        record = self.registry.get(device_ref.node_key)
        if record is None:
            return None
        if not is_part_ref(device_ref):
            return record.ref
        return self.panels.ref_at(record, device_ref.slot)

    def _epoch_of(self, component_id):
        # type: (object) -> str
        """某个运行时实例的代次。**同一实例恒定，退役后作废。**

        代次进会话表，也进 `ResourceDescriptions`。两者必须是同一个值，
        否则每一条 S2C 都会因资源序号对不上而解码失败——因此它必须**在实例
        存活期间恒定**，不能是个每帧变的计数。

        **编号回收不构成复用风险**：分量退役时 `_on_runtime_change` 会丢掉
        这个条目的映射，而计数器只增不减，于是同一编号上重建出来的新实例
        拿到的是**新的**代次。少丢那一次正是最坏的一种——旧会话在新的网络
        实例上被当成有效。
        """
        epoch = self._epochs.get(component_id)
        if epoch is None:
            epoch = "%s#%d" % (component_id, self._next_epoch)
            self._next_epoch += 1
            self._epochs[component_id] = epoch
        return epoch

    def _on_runtime_change(self, changes):
        # type: (tuple) -> None
        """`RuntimeManager` 的变化广播 → 注销失效会话。

        **异常在这里接住。** 这条回调挂在拓扑发布路径上
        （`topology.advance()` → `on_publication` → `_emit`），抛出去打挂的是
        本帧后续的全部工作，远比少关一个会话严重。记进 `tick_errors` 而不是
        静默：静默的代价是「界面为什么自己关了」在实机上无从查起。
        """
        import traceback

        for change in changes:
            try:
                self.sync.on_runtime_change(change)
            except Exception:
                self._record_tick_error(traceback.format_exc())
            if change.kind == RuntimeChange.RETIRED:
                # 分量没了，它那一代的代次随之作废。**放在 try 外面**：
                # 上面那条回调失败也不该让一个已经退役的编号继续占着旧代次。
                self._epochs.pop(change.component_id, None)

    def _emit(self, changes):
        # type: (list) -> None
        for change in changes:
            self._change_counts[change.kind] = self._change_counts.get(change.kind, 0) + 1
            # 拓扑是设备变化的固定消费者：它只标脏，真正的重建在 `tick()` 里
            # 有限步完成，因此这里不会拖慢事件消费。
            self.topology.on_lifecycle_change(change)
            # 光缆的方块状态维护也从**同一批变化**推导（阶段 C）：放下、区块加载、
            # 邻居变化、面板离开各自决定哪格什么时候重算。
            self.cables.observe(change)
            # P2P 隧道的频率索引与无线连接器的方块实体重读也从同一批变化推导（2026-11-13）
            self.tunnels.observe(change)
            self.wireless.observe(change)
            self.remote_modems.observe(change)
            # 在线 / 离线外观跟踪哪几格也从同一批变化推导
            self.status_looks.observe(change)
            self.network_viewer.observe(change)
            # 驱动器状态与接口状态也从**同一批变化**推导，不另开观察者通道——
            # 两条路径分叉就会出「拓扑知道设备没了、驱动器/接口还以为在」。
            self.drivers.observe(change)
            self.ports.observe(change)
            if self.energy_inputs is not None and change.device_id in (ENERGY_INPUT_ID, GENERATOR_ID):
                key = change.ref.node_key
                if change.kind in (ChangeKind.ADDED, ChangeKind.LOADED):
                    self._energy_nodes.add(key)
                elif change.kind in (ChangeKind.REMOVED, ChangeKind.UNLOADED):
                    self._energy_nodes.discard(key)
                    self.energy_inputs.unload(key)
            if self.template_fluids is not None and change.device_id == TEMPLATE_PORT_ID:
                key = change.ref.node_key
                if change.kind in (ChangeKind.ADDED, ChangeKind.LOADED):
                    self._template_fluid_nodes.add(key)
                    if self.template_fluids.api is not None:
                        self.template_fluids.load(key)
                elif change.kind == ChangeKind.UNLOADED:
                    self._template_fluid_nodes.discard(key)
                    self.template_fluids.unload(key, flush=True)
                elif change.kind == ChangeKind.REMOVED:
                    self._template_fluid_nodes.discard(key)
                    self.template_fluids.unload(key, flush=False)
            if self.passive_fluids is not None and change.device_id == PASSIVE_FLUID_PORT_ID:
                key = change.ref.node_key
                if change.kind in (ChangeKind.ADDED, ChangeKind.LOADED):
                    self._passive_fluid_nodes.add(key)
                    if self.passive_fluids.api is not None:
                        self.passive_fluids.load(key)
                elif change.kind == ChangeKind.UNLOADED:
                    self._passive_fluid_nodes.discard(key)
                    self.passive_fluids.unload(key, flush=True)
                elif change.kind == ChangeKind.REMOVED:
                    self._passive_fluid_nodes.discard(key)
                    self.passive_fluids.unload(key, flush=False)
            if self.production is not None and change.kind == ChangeKind.REMOVED:
                key = change.node_key
                self.production.on_removed(key.dimension, key.x, key.y, key.z)
            # 样板提供者状态也从**同一批变化**推导（07）。它按能力判定
            # 谁是提供者，因此非提供者的变化在这里是空操作。
            self.patterns.observe(change)
            # 内存槽状态同理（2026-10-03）：它按分类判定，非内存槽的变化
            # 在这里是空操作，因此两处并存不会互相干扰。
            self.memory_slots.observe(change)
            # 样板终端的真实槽也按**同一批变化**处置（11-05）：被拆掉时先把
            # 实物掉在原地，掉不掉的进孤儿索引。放在这里而不是自己的观察者
            # 通道，理由与上面三条相同——两条路径分叉就会出「拓扑知道设备
            # 没了、样板槽还以为在」。
            if self.persistence_enabled:
                if change.kind in (ChangeKind.ADDED, ChangeKind.LOADED):
                    self.terminal_archive.discovered(change.device_id, change.ref)
                    # 光缆上的面板（阶段 D）与整方块终端一样在发现时核对库存身份
                    self._discover_panels(self.registry.get_by_ref(change.ref))
                elif change.kind == ChangeKind.UNLOADED:
                    # 宿主光缆卸载时，挂在它上面的面板由存档一并挪进待发现表
                    self.terminal_archive.unloaded(change.device_id, change.ref)
                elif change.kind == ChangeKind.REMOVED:
                    self.terminal_archive.removed(change.device_id, change.ref)
            elif change.kind == ChangeKind.REMOVED:
                if change.device_id == CRAFTING_TERMINAL_DEVICE_ID:
                    self.workbench.forget(change.ref)
                elif change.device_id == TEMPLATE_TERMINAL_DEVICE_ID:
                    self.templates.forget(change.ref)
            # 光缆面板离开（扳手拆下、整格被挖）：关会话、处置库存、挖掉的掉物品（阶段 D）
            if change.kind == ChangeKind.PART_DETACHED:
                self._on_part_detached(change)
            elif change.kind == ChangeKind.PART_FRONT_CHANGED:
                # 面板正面那一格换了方块：按面板种类交给它自己（面板骨架，2026-11-10）
                self.panels.front_changed(change)
            elif change.kind == ChangeKind.HOST_CONVERTED:
                # 面板宿主原地换方块（底座 ↔ 光缆）：面板、会话、库存都不动，外观重比一次
                self.slot_displays.mark_panels(change.node_key)
            elif change.kind == ChangeKind.REMOVED and self.definitions.has_face_data(
                change.device_id
            ):
                # 光缆或面板底座没了：面板外观的发送记账跟着忘掉
                self.slot_displays.mark_panels(change.node_key)
        if self.change_sink is not None:
            for change in changes:
                self.change_sink(change)
        elif self._recent_changes is not None:
            # 没有额外观察者时只保留最近一批，避免无限堆积。
            self._recent_changes = changes

    # -- 光缆面板（阶段 D，13 §7）---------------------------------------

    def _before_wrench_remove(self, node_key, device_id):
        # type: (NodeKey, str) -> None
        """扳手拆生产机器前先收尾流水账，防止加工中的原料或产物卡在账里。"""
        if self.production is not None:
            self.production.on_try_destroy(
                node_key.dimension, node_key.x, node_key.y, node_key.z, device_id)

    def _on_part_detached(self, change):
        # type: (object) -> None
        """一块面板离开宿主（`ChangeKind.PART_DETACHED`）：与整方块终端被拆时同一处置。

        1. 关掉指着这一块的会话，并告诉客户端（同格别的面板不受影响）；
        2. 终端面板的库存照整方块终端被拆：接了存档走存档的 `removed`，没接就直接 `forget`
           （合成终端的九宫格进孤儿索引，样板终端的实物先掉在原地）；别的种类（面板骨架，
           2026-11-10）没有终端库存，这一步跳过；
        3. 宿主已经没了（挖掉、炸掉）→ 面板物品掉在原地；扳手拆的物品已经给了玩家。

        **异常在这里接住**：这条挂在生命周期的发布路径上，抛出去会打断同一批变化。
        """
        import traceback

        try:
            ref = DeviceRef(PartKey(change.node_key, change.detail), change.ref.generation)
            self.sync.close_for_part(ref.part_key)
            if self.definitions.part_kind_of(change.device_id) == PART_KIND_TERMINAL:
                kind = self.catalog.whole_block_of(change.device_id)
                if self.persistence_enabled:
                    self.terminal_archive.removed(kind, ref)
                elif kind == CRAFTING_TERMINAL_DEVICE_ID:
                    self.workbench.forget(ref)
                elif kind == TEMPLATE_TERMINAL_DEVICE_ID:
                    self.templates.forget(ref)
            self.panels.drop_if_orphaned(change)
            self.slot_displays.mark_panels(change.node_key)
        except Exception:
            self._record_tick_error(traceback.format_exc())

    def _on_cable_faces_changed(self, node_key):
        # type: (object) -> None
        """光缆的按面数据刚被改过（`CableStateKeeper.on_faces_changed`）：外观下一帧比一次，
        新出现的面板核对终端库存身份（接了存档时）。"""
        self.slot_displays.mark_panels(node_key)
        self.tunnels.refresh_host(node_key)
        self.status_looks.refresh_host(node_key)
        if self.persistence_enabled:
            self._discover_panels(self.registry.get(node_key))

    def _controller_conflict(self, node_key):
        # type: (object) -> bool
        """这一格所在的网络是不是控制器冲突（不止一台控制器），控制器的冲突外观用。"""
        component = self.topology.snapshot().component_of(node_key)
        return component is not None and component.controller_state == ControllerState.CONFLICT

    def _read_device_config(self, node_key, device_id):
        # type: (object, str) -> object
        """生命周期注册时读 config 的口子：光缆与面板底座读按面数据，无线连接器读配对数据，
        别的设备没有（None）。"""
        if self.definitions.has_face_data(device_id):
            return self.cables.read_config(node_key, device_id)
        if device_id in REMOTE_MODEM_IDS:
            return self.remote_modems.read_config(node_key, device_id)
        return self.wireless.read_config(node_key, device_id)

    def _discover_panels(self, record):
        # type: (object) -> None
        """一格光缆（或面板底座）上的终端面板逐块交给终端库存档核对身份（同整方块终端的
        「发现」）。"""
        if record is None or not self.definitions.has_face_data(record.device_id):
            return
        for ref, part_id in self.panels.panels_of(record):
            if self.definitions.part_kind_of(part_id) != PART_KIND_TERMINAL:
                continue
            self.terminal_archive.discovered(self.catalog.whole_block_of(part_id), ref)

    # -- 测试与诊断 ----------------------------------------------------

    def push(self, event):
        # type: (object) -> bool
        return self.queue.push(event)

    def recent_changes(self):
        # type: () -> list
        """最近一批设备变化。仅在未注入 change_sink 时可用。"""
        if self._recent_changes is None:
            raise RuntimeError("已注入 change_sink，变化不再在此保留")
        return list(self._recent_changes)

    def force_backfill(self, chunk_keys):
        # type: (list) -> int
        """立即补查指定区块（测试用，不走分帧）。"""
        return sum(1 for _ in self.lifecycle.plan_startup_backfill(chunk_keys=chunk_keys))

    def diagnostics(self):
        # type: () -> dict
        return {
            "started": self.started,
            "ticks": self.tick_count,
            "tick_errors": {
                "count": self.tick_error_count,
                "samples": list(self.tick_errors),
            },
            "definitions": {
                "devices": len(self.definitions.devices),
                "mediums": len(self.definitions.mediums),
                "controllers": sorted(self.definitions.controller_ids),
            },
            "registry": self.registry.stats(),
            "lifecycle": self.lifecycle.diagnostics(),
            "production": self.production.diagnostics(),
            "multiblocks": self.multiblocks.diagnostics(),
            "events": self.event_binder.diagnostics(),
            "queue": self.queue.stats(),
            "changes": dict(self._change_counts),
            "topology": self.topology.diagnostics(),
            "admission": self.admission.diagnostics(),
            "network_viewer": self.network_viewer.diagnostics(),
            "assembly": self.assembly_diagnostics(),
            "runtimes": self.runtimes.diagnostics(),
            "application": self.application.diagnostics(),
            "scheduler": self.scheduler_diagnostics(),
            "storage": self.storage_diagnostics(),
            "io": self.io_diagnostics(),
            "pattern": self.pattern_diagnostics(),
            #: 内存槽（2026-10-03）：**内存容量的权威在这里**。它给的是合计与
            #: 读数状态，「网络里能用的内存」在 `order` 那一节（那是租约台账）。
            "memory_slots": self.memory_slots.diagnostics(),
            #: 驱动器槽位（2026-10-04）：**槽位占用的权威是方块容器的读数**。
            #: 这里能看到谁读不到、谁从没读到过、槽里哪些东西挂不上、
            #: 以及旧存档留下的驱动器记录（只报不物化）。
            "drivers": self.drivers.diagnostics(),
            "slot_displays": self.slot_displays.diagnostics(),
            #: 光缆（阶段 C）：方块状态维护的计数（写了几格、读不到几次）与交互意图的
            #: 处理结果（按原因计）、通道收发。
            "cables": self.cables.diagnostics(),
            "cable_intents": dict(
                self.cable_intents.diagnostics(), port=self.cable_intent_port.diagnostics()
            ),
            #: 光缆面板（阶段 D）：挂上、打开、退还、挖掉时掉出的件数
            "panels": self.panels.diagnostics(),
            #: P2P 隧道的频率组与无线连接器的方块实体读写（2026-11-13）
            "tunnels": self.tunnels.diagnostics(),
            "wireless": self.wireless.diagnostics(),
            #: 在线 / 离线外观（2026-11-13）：跟踪几格、写了几次、面板变了几次
            "status_looks": self.status_looks.diagnostics(),
            "plan": self.plan_diagnostics(),
            "order": self.order_diagnostics(),
            "energy": self.energy_diagnostics(),
            "sync": self.sync_diagnostics(),
            "persistence": self.persistence_diagnostics(),
            #: 分阶段恢复的阶段与可复现记录（12-05），以及跨层一致性检查
            #: （12-08）。两者都只读。
            "recovery": self.recovery.diagnostics(),
            "consistency": (
                self._consistency if self._consistency is not None
                else consistency_report(self)
            ),
            "world": self.world.diagnostics(),
            "scope_note": (
                "已装配任务 01 的设备层、任务 02 的拓扑/负载层、任务 03 的主控/运行时、"
                "任务 04 的调度核心（逻辑时钟、到期队列、跨网轮转与唤醒）与能源服务"
                "（固定耗能结算、供能判定）、"
                "任务 05 的存储领域层（介质、驱动器挂卸、汇总索引、预留、受控读写），"
                "任务 06 的转移与接口层（端点预检与受控提交、有界中转缓冲、"
                "四类接口设备、真实的容器/背包引擎适配），"
                "任务 07 的样板层（配方结构与编解码、9 格读写、"
                "产物到提供者的索引、样板槽拒收），"
                "以及任务 08 的合成规划（批次与余量、库存优先、多级依赖与共享"
                "子需求、环检测与有界失败、可分帧推进与提交前复核凭据）、"
                "任务 09 的订单与执行（状态机、提交时复核与独占预留、"
                "槽位与内存租约、分帧备料与派发、暂停取消与重验）、"
                "任务 10 的产物回流与分配（资源键索引、按真实到达量分配、"
                "归属与计数同步、回执去重、迟到产物走普通库存）；"
                "装配档位 %s。**接口接触真实引擎的那一段（箱子、背包、其他模组的"
                "物流）没有逐项游戏验收**；流体：主动流体口与样板流体投料走公共流体接口，"
                "被动流体口的本地储罐尚未接入（13-03）。"
                "**四个服务槽位都已是正式实现**（工厂的替身已随任务 09 撤掉），"
                "但「不是替身」不等于「能玩」："
                "本装配若没显式注入 `returns_sink`，产物回流入口仍是任务 10 的"
                "具名替身（`AbsentReturns`），订单会一路推进到「等待产物」然后"
                "**如实阻塞**并给出 order_returns_absent——那不是缺料、"
                "也不是机器坏了，是**这条装配没有把 10 接上**"
                "（游戏内由 `start_server()` 接上）；"
                "装配仓执行（07-06）由工厂服务逐帧推进，产物经回流入口登记。"
                "存档后端**已接入驱动器/介质、接口与网络级台账**（12-03/12-04，"
                "世界 ExtraData）：接了 `persistence_backend` 时，驱动器槽位、"
                "介质内容、接口配置/缓冲归属/批次/待核对标记都会随存档走，"
                "重进世界**按位置重挂**；分阶段恢复（12-05）在读完记录到第一次"
                "完整推进之间**不接受新存取**。"
                "网络台账（预留、待核对转移、订单簿）与介质、接口、终端格子按"
                "时间窗（`persistence_interval` 帧）**同一次提交**，崩服最多丢"
                "最后一个窗口。**订单支持恢复**：完整计划与逐次执行账按主控位置恢复，"
                "沿用订单/执行 ID，重建租约、等待回流与有主预留；无主预留只归档，"
                "旧测试订单不迁移。**待核对的外部投料恢复成待核对但不重放**"
                "（12-07）。拆除时接口记录删掉、余料另存一条处置留痕（12-06）。"
                "没接后端时 `persistence` 那一节会如实报 `enabled: False`。"
                "终端界面（通用 / 合成 / 样板 / 工厂）与设备面板已经接上同步层"
                "（会话、快照与增量、长列表）；样板由样板终端编码，装进样板接口"
                "或装配仓后参与下单。"
                "网络能不能开工，取决于当地那台网络的能源判定与带宽判定："
                "判定为「待确认」时业务命令被拒并给出"
                "energy_unavailable / bandwidth_unknown——**那是「算不出来」，"
                "不是「没电」**，详情见 energy 那一节。"
                "这是尚未实现的诚实结果，不是故障。" % (self.assembly_profile,)
            ),
        }

    def storage_diagnostics(self):
        # type: () -> dict
        """存储领域层的诊断（05）。

        分两块：驱动器与介质（启动层持有）与未定规则。两者都放在这里，
        是因为 `debug_query("assembly")` 与状态栏需要的正是这两个问题的答案：
        「设备上现在是什么状况」与「哪些规则还没定案」。
        """
        report = self.drivers.diagnostics()
        report["unresolved"] = (
            self.driver_policy.unresolved_report() + self.medium_policy.unresolved_report()
        )
        report["scope_note"] = (
            "介质挂载、汇总索引、预留与受控读写已实现并通过离线断言；"
            "驱动器/介质（12-03）与接口/网络台账（12-04）已接真实存档后端，"
            "界面同步（11）已接入；接口接触真实引擎那一段仍只有部分游戏内证据。"
            "**介质装卸自 2026-10-04 起以驱动器那 10 格方块容器为权威**："
            "玩家把介质物品放进去，驱动器重读容器就能认出它（载体写在物品上，"
            "内容按介质 ID 存 ExtraData）；槽位不再进存档。"
            "`mount` / `unmount` 命令改成操作容器，**卸介质必须指定去向**"
            "（本命令目前只支持交给玩家背包）。"
            "**真机上一次都没验过**（`player_swap` / 破坏驱动器时容器物品的去向"
            "都还没有读数），因此这一段只能当离线结论读。"
            "接口侧的状态见 diagnostics()[\"io\"]，驱动器的读数见本节的 "
            "`never_read` / `unreadable` / `invalid_slots` / `pending_carriers`。"
        )
        return report

    def io_diagnostics(self):
        # type: () -> dict
        """接口层诊断（06）。

        分三块：接口状态与其策略（启动层持有）、容器与背包提供者，
        以及各网络接口驱动的合计（逐接口明细在 `debug_query("port")` 里，
        这里不再抄一份——抄一份的代价是两处迟早对不上）。
        """
        report = self.ports.diagnostics()
        report["containers"] = self.containers.diagnostics()
        report["fluids"] = self.fluids.diagnostics()
        if self.template_fluids is not None:
            report["template_fluids"] = self.template_fluids.diagnostics()
        if self.passive_fluids is not None:
            report["passive_fluids"] = self.passive_fluids.diagnostics()
        report["inventories"] = self.inventories.diagnostics()
        report["transfer_policy"] = self.transfer_policy.describe()
        report["transfer_unresolved"] = self.transfer_policy.unresolved_report()
        # **不伸手读服务私有字段。** 与 `debug_query` 那条只读入口同一条纪律：
        # 戳一个实现的内部名字，会让任何自定义存储服务（离线替身、将来把
        # 接口驱动拆出去的服务）把整块诊断打崩——而诊断正是「网络坏掉时
        # 最该能答」的那条路径（全局约束 9）。
        # 因此走公开访问器，并把「没建起来」与「没有接口」分开报。
        runners = []
        for runtime in self.runtimes.runtimes():
            service = runtime.services.get(ServiceId.STORAGE)
            if service is None:
                continue
            accessor = getattr(service, "ports_runner_view", None)
            if accessor is None:
                continue
            view = accessor()
            view["component_id"] = runtime.component_id
            runners.append(view)
        report["runners"] = runners
        report["scope_note"] = (
            "端点的预检与受控提交、有界中转缓冲、四类接口设备与待核对语义"
            "已实现并通过离线断言；真实引擎的完整流程仍需逐项游戏验收。"
            "主动流体口与样板流体投料已接入 radium 公共流体接口；"
            "已验证 SkyBlueTech 创造储罐抽取，有限机器持续调度与存档尚未验收。"
            "被动流体接口的本地储罐尚未接入，会明确回 no_adapter。"
            "样板口的成批投料入口（`port_stage`）由工厂（09）的备料调用，"
            "这条路已通；而**回流那一侧**（`TransferCoordinator.sink`）"
            "要装配层显式注入 `returns_sink` 才发得出去，默认装配下它还是"
            "「还没接」——`diagnostics()` 里看得见 `sink_wired` 与 "
            "`sink_missing`。"
        )
        return report

    def pattern_diagnostics(self):
        # type: () -> dict
        """样板层诊断（07）。

        逐台明细在 `debug_query("pattern")` 里，这里只给合计与策略——
        抄一份逐台明细的代价是两处迟早对不上。
        """
        view = self.patterns.diagnostics()
        view["container_events"] = {
            key: self.event_binder.counts.get(key, 0)
            for key in (
                "container_changed",
                "custom_container_put",
                "custom_container_remove",
                "custom_container_push_in",
                "custom_container_pull_out",
                # 三个拒收计数器**分开报**（2026-10-03 / 2026-10-04）：合成一个
                # 数之后，「哪条规则在真机上真的生效了」就再也答不出来。
                "pattern_slot_rejected",
                "memory_slot_rejected",
                "driver_slot_rejected",
            )
        }
        return view

    def template_diagnostics(self):
        # type: () -> dict
        """样板终端诊断（11-05）。含策略与仍未定案的条目。

        `orphan_items` 是**没掉成功、还压在孤儿索引里的实物件数**——它只涨
        不落说明有设备的样板一直没被处理，因此和策略一起报出来。
        """
        return self.templates.diagnostics()

    def plan_diagnostics(self):
        # type: () -> dict
        """规划层诊断（08）。

        只有策略与合计：**逐次计划的内容属于订单**（09），不该在启动层留一份
        缓存——那会变成第二份真相。想看一次真实的规划走
        `debug_query("plan", target=..., amount=...)`。
        """
        report = self.planner.diagnostics()
        report["pattern_policy"] = self.pattern_policy.describe()
        return report

    def order_diagnostics(self):
        # type: () -> dict
        """订单层诊断（09）与回流层诊断（10）。

        **只给策略、替身口径与各网络的合计**：逐张订单的内容属于那台网络的
        工厂服务（订单是每网络一份的状态），不该在启动层再存一份。
        想看某张订单走 `debug_query("order", component_id=..., order_id=...)`，
        想看逐条等待记录走 `debug_query("returns", component_id=..., key=...)`。

        这里最要紧的一条是 `returns_sink`：无论接没接上，它都把答案摆在
        启动层的诊断里，而不是只藏在某个网络的服务里——否则「订单为什么
        不动」在最外层看起来像什么都没发生：接上之前是 `available: False`
        （那一半还没写），接上之后是 `available: True` 而 `waiting_*` 为 0
        （没人等产物，那是正常的）。
        """
        return {
            "policy": self.order_policy.describe(),
            "unresolved": self.order_policy.unresolved_report(),
            "return_policy": self.return_policy.describe(),
            "returns_sink": self.returns_sink.describe(),
            "runtimes": self.runtimes.order_view(),
        }

    def energy_diagnostics(self):
        # type: () -> dict
        """能源诊断（04-04）。

        分两块：各网络的判定（运行时侧）与策略（启动层持有）。判定的**逐设备
        明细**在 `diagnostics()["runtimes"][分量]["services"]` 里，这里不再抄
        一份——抄一份的代价是两处迟早对不上。
        """
        view = self.runtimes.energy_view()
        if self.energy_inputs is not None:
            view["transferlib"] = {"ready": self.energy_inputs.api is not None,
                                   "loaded_inputs": len(self.energy_inputs.buffers),
                                   "last_error": self.energy_inputs.error}
        view["policy"] = self.energy_policy.describe()
        view["unresolved"] = self.energy_policy.unresolved_report()
        view["scope_note"] = (
            "已接入 FE 缓冲、2:1 换算与模拟 tick 耗能结算。断电暂停"
            "（04-06）与设备级能源状态通知（04-08）未实现。驱动器数量、内存条根数、"
            "处理器与装配仓工作态已接入；基带等设备的耗能在 blocks.md 里未列（R10），因此库默认"
            "口径下真实网络一律报「待确认」；DEV 档用替身口径把算不出的需求"
            "忽略掉（见 ignored_demand），那是「能跑起来」而不是「已定案」。"
        )
        return view

    def sync_diagnostics(self):
        # type: () -> dict
        """终端同步诊断（11-01/11-02）。

        **只有会话表、订阅表与计数，没有任何库存内容**：库存的真相在存储
        服务里，在启动层再抄一份就是第二份真相。想看某个会话发了什么走
        `hub.diagnostics()["networks"]`，逐条包不在这里留。

        `scope_note` 要说清现在到哪一步了：**通道与底座在，界面不在**。
        读的人该去查的是「UI 有没有交接」，不是「同步层是不是坏了」。
        """
        report = self.sync.diagnostics()
        report["port"] = self.sync_port.diagnostics()
        report["unresolved"] = (
            self.sync_policy.unresolved_report()
            + self.session_policy.unresolved_report()
        )
        report["scope_note"] = (
            "同步通道已接线：会话与消息协议（11-01）、快照/分批/版本增量/"
            "断档重取/订阅清理（11-02）、长列表模型（11-09），终端界面与设备面板"
            "都经它订阅；`networks` 只列当前有人订阅的网络，没人开界面时为空。"
            "11.md 页尾的请求大小、会话过期与分页上限"
            "仍未测量（11-14），相关字段见 `unresolved`。"
        )
        return report

    def scheduler_diagnostics(self):
        # type: () -> dict
        """调度诊断（04-01/04-07）：时钟读数、脉冲计数、跨网轮转、唤醒与各网合计。

        `clock` 只有帧序（`tick`/`advances`）；**三种引擎脉冲的计数在
        `pulses` 里**，它们来自事件适配器那唯一一份 `counts`，
        供真机实测算比值——**代码里不出现任何频率换算**：
        `OnScriptTickServer`（实测约 30 Hz）与 `OnSimTickServerEvent`
        （实测约 17.3 Hz）是两个不同的时钟。
        """
        return {
            "clock": self.clock.describe(),
            "pulses": self.event_binder.pulse_counts(),
            "rotation": self.runtimes.rotation_view(),
            "wakes": self.event_binder.wakes.stats(),
            "totals": self.runtimes.scheduler_view(),
            "scope_note": (
                "调度核心已落地。能源判定不在本节，看 diagnostics()[\"energy\"]："
                "能源已是正式实现，因此设备状态里的能源判定是**真结论**"
                "（有电/没电/待确认），不再是「服务尚未实现」。"
            ),
        }

    def assembly_diagnostics(self):
        # type: () -> dict
        """装配档位、替身清单与未定规则报告。

        未定规则单独列出来，而不是折进「警告」里：R13 这类规则
        一旦定案，下游（尤其 05 的容量与 09 的槽位）要按新值重算，
        因此它们需要能被一条命令查出来。
        """
        pending = self.service_factories.pending_tasks()
        return {
            "profile": self.assembly_profile,
            "slots": list(self.service_factories.ids()),
            "stand_ins": [
                "替身服务 %s（待任务 %s 实现）" % (service_id, pending[service_id])
                for service_id in sorted(pending)
            ],
            # 全部策略一起报：只报带宽那一份会让 R04/R05/R07/R08/R09/R10/R11
            # 在正式验收时漏网。
            "unresolved": self.policy_bundle().unresolved_report(),
            "storage_unresolved": (
                self.driver_policy.unresolved_report()
                + self.medium_policy.unresolved_report()
            ),
        }

    def policy_bundle(self):
        # type: () -> _PolicyBundle
        """全部未定案策略的合成视图（供诊断与正式验收一起检查）。

        **`scheduler_policy` 刻意不在里面**：`ServiceRegistry.assert_profile_ok`
        的签名只接一个策略对象，而调度策略的未定项是 04 交付说明明确交接给
        任务 14 的一件事（要么额外传，要么把签名扩成 `policies=(...)`）。
        本增量没有偷改那个签名，也没有把调度策略混进来冒充「已经检查过」。

        **06 的两份策略在里面**：`port_policy` 与 `transfer_policy` 带的是
        R05（输出缓冲容量、取消与拆除处置）与 R12（光标持有物）。
        少放一份的代价是正式验收时那两条规则漏网，而它们正是全局约束 7
        最怕的形态。
        """
        return _PolicyBundle(
            [
                self.admission.policy,
                self.driver_policy,
                self.medium_policy,
                self.energy_policy,
                self.port_policy,
                self.transfer_policy,
                # 09 的订单策略带的是 R04（槽位/内存计费）与 R09 的执行侧
                # （返还物算不算完成）。**它与样板策略是两份**：样板策略回答
                # 「这份配方里哪些输入要备料」，订单策略回答「一个订单占几个
                # 槽位、计多少内存、返还物到齐才算完成」。
                self.order_policy,
                # 10 的回流策略带的是 R06（分配优先级与防饥饿）。
                # **它与订单策略是两份**：订单回答「一张订单占几个槽位、
                # 返还物算不算完成」，回流回答「同一份资源同时有多个等待者时
                # 先给谁」。两者都碰返还物，但问的不是同一件事。
                #
                # 注意**这条只在这里生效**：主控准入链第 10 条读的是
                # `runtime.py` / `application.py` 传下去的那一份
                # `admission.policy`（`BandwidthPolicy`），`_PolicyBundle`
                # **从不进入主控**。所以 R06 的正式档拦截走的是
                # `assert_assembly_ok()`，与 R04/R09/R11 现状一致。
                self.return_policy,
                # 07 的样板策略带的是 R09（两类样板适用范围）。「无限燃料」
                # 与「返还物显式声明」两侧已于 2026-09-30 定案、因此都不再进
                # 报告；少放一份的代价是正式验收时剩下那一条漏网，而它正是
                # 全局约束 7 最怕的形态。
                self.pattern_policy,
                # 08 的规划策略带的是 R11（目标量是生产量还是保有量）、
                # R04（内存估算口径）与 08-04（配方优先级、替代配方范围、
                # 四个搜索上限）。**它与样板策略是两份，都要在**：
                # 前者说的是「这份配方要备哪些料」，后者说的是「要几个批次」。
                self.plan_policy,
                # 11 的两份策略：`sync_policy` 带的是传输与缓存边界，
                # `session_policy` 带的是会话的时效与交互距离。11.md 页尾
                # 明写这些「由目标环境测量后确定」，因此它们现在全是
                # **待定值**——不进这份清单就等于正式验收时整块漏网。
                self.sync_policy,
                self.session_policy,
            ]
        )

    def assert_assembly_ok(self):
        # type: () -> list
        """正式验收用的装配期检查。**不会被自动调用**（与 03 同一条理由：
        抛错会让正式档整个起不来，而运行期拦截给出的「待确认」更有用）。

        把全部策略一起交出去，否则 `PRODUCTION` 档会放行带未定案数值的存储
        或能源，而「漏报」正是全局约束 7 最怕的形态。**替身服务**这一项同理：
        能源虽然是正式实现，但它仍是替身口径（`dev_stand_in()`）时会被策略
        那一路拦下，而不是靠「不是替身所以放行」。

        替身清单取自**实际装配**：有网络时用它的注册表，还没有网络时退回到
        一份裸注册表（它构造的就是默认装配表，与工厂的默认部分同源）。
        """
        policy = self.policy_bundle()
        registries = [runtime.services for runtime in self.runtimes.runtimes()]
        if not registries:
            registries = [ServiceRegistry()]
        problems = []
        for registry in registries:
            for item in registry.assert_profile_ok(self.assembly_profile, policy):
                if item not in problems:
                    problems.append(item)
        return problems

    def submit_command(self, command):
        # type: (object) -> object
        """业务命令入口。**永不抛异常**——这是引擎事件路径要调的那一个。

        领域层按纪律不吞异常（缺陷要在自己的层次炸出来），但这一层接着的
        是每帧数十次的引擎回调，抛回去会刷屏并让后续帧全废。因此异常在
        `ApplicationService.submit` 里被转成 `rejected INTERNAL`。

        **恢复未完成时在这里直接拒掉**（12-05）。设备发起的命令走的是
        主控那条路，由主控的 `master_recovering` 挡（见 `NetworkRuntime`
        的 `recovery_gate`）；这一道是**玩家/终端**那条路的对应闸门，
        两条路都要挡，否则界面绕开主机状态就能在恢复期改库存。
        """
        if self.started and not self.recovery.is_open():
            return _recovery_blocked(command, self.recovery.blocker())
        return self.application.submit(command)


#: 进程内的服务端单例
_SERVER = None


def get_server():
    # type: () -> ServerBootstrap
    return _SERVER


def start_server():
    # type: () -> ServerBootstrap
    """由 `modMain.OnServerInited` 调用。

    **三件事都在这里显式写出来，理由也写在这里。**

    1. **DEV 档。** PRODUCTION 档不会让未完成的实现开始工作，只会让每一条
       业务命令都被拒（`assembly_unresolved`），并且把诊断里的「哪些数值
       还没定案」当成正常结论报出来。游戏内现在只能用 DEV 档。

    2. **能源取替身口径（`EnergyPolicy.dev_stand_in()`）。** 库默认口径下，
       基带的耗能（blocks.md 未列，R10）与 `per_unit` 的装置数量都算不出来，
       于是**任何**真实网络的能源判定都会停在「待确认」——放了创造能量源也
       一样。游戏内要的是「放上电源就能开工、拆掉就显示没电」，因此这里显式
       选择替身口径：有供能设备就算有电，一台都没有就报没电。

       **这不是「悄悄定案」。** 被忽略的需求逐个列在
       `diagnostics()["energy"]["ignored_demand"]` 里，三个策略字段照旧进
       `unresolved_report()`，`assert_assembly_ok()` 与 PRODUCTION 档照旧拒绝。
       等 R10 补齐、05/08/09 把装置数量与工作态接过来之后，这里改回默认口径
       即可——那时判定会自己变准，不需要动能源服务的代码。

    3. **回流接上真实现（任务 10 的 `ReturnsService`）。** 库默认给的是
       `AbsentReturns`（明确报「没接上」），因此默认装配下订单**永远到不了
       completed**——那是 09 交付时刻意的形状，用来把「这一半还没写」摆在
       诊断里。10 落地之后游戏内要的是能玩：产物真的回流进来，订单真的结单。

       **R06 仍是替身口径**（登记先后）。与第 2 条同理：替身取值只出现在
       这一个写了理由的地方，策略字段照旧进 `unresolved_report()`，
       `assert_assembly_ok()` 照旧拒绝。

    写成显式参数而不是依赖默认值：默认值将来若被改动，这里不会跟着悄悄
    改变游戏内的行为。
    """
    global _SERVER
    if _SERVER is not None:
        _SERVER.stop()
    # 两份引用同一个策略对象：`unresolved_report()` 报出来的必须就是
    # 服务真正按它分配的那一份（装配层也会从 `returns_sink.policy` 采纳它）。
    return_policy = ReturnPolicy()
    returns = ReturnsService(policy=return_policy)
    _SERVER = ServerBootstrap(
        assembly_profile=AssemblyProfile.DEV,
        energy_policy=EnergyPolicy.dev_stand_in(),
        # 下单数量是新增制作数量；已有成品不抵扣预览或正式订单的根需求。
        plan_policy=PlanPolicy(target_semantics=TargetSemantics.PRODUCE),
        return_policy=return_policy,
        returns_sink=returns,
        # 第 4 件显式选择（12-03）：**接上真实存档后端**。不传它时驱动器
        # 与介质只在内存里，退出世界就没了——那是「没接上」，不是默认行为。
        # 后端只在这里构造一次；它自己不碰引擎，引擎调用发生在方法体内，
        # 因此这个 import 在离线环境里也不会炸。
        persistence_backend=EngineExtraDataBackend(),
        on_order_completed=notify_order_completed,
        # 第 5 件（2026-11-05）：槽位模块显示的发送口。不传时读数照算、只是不发。
        on_slot_display=publish_slot_display,
        # 第 6 件（T4 多方块引擎适配）：批量调色板读取、区块常加载锚定与核心方块实体持久化。
        multiblock_reader=EngineMultiblockBlockReader(),
        multiblock_keepalive=EngineChunkKeepalive(),
        multiblock_state_store=BlockEntityStateStore(),
    )
    _SERVER.multiblocks.world_reader._world = _SERVER.world
    _SERVER.start()
    return _SERVER


def stop_server():
    # type: () -> None
    """显式销毁。热重载或退出时调用。"""
    global _SERVER
    if _SERVER is not None:
        _SERVER.stop()
        _SERVER = None
