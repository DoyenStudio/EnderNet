# coding=utf-8
"""容器类设备屏的基座（11-07）。

这些设备的界面**由引擎按方块组件自动打开**（`netease:block_container`），
脚本侧的屏幕是挂上去的**代理**（`@RegistToolDeltaScreen(..., is_proxy=True)`
→ `NSManagerIns.RegisterScreenProxy`）。因此本基类与终端那两个屏有三处
结构性差别，都不是风格问题：

1. **不能 `PushUI`。** 代理类没有 `_screen_cls`，`PushUI` / `CreateUI` 对它
   必抛（`tooldelta/ui/general_screen.py`）。屏由引擎开，脚本只管挂上去。
2. **拿不到参数。** 代理的 `__init__(screenName, screenNode)` 把
   `_initial_params` 置 `None`——它**不知道自己对应哪台方块**。身份只能由
   服务端推过来（`client/channels/device_identity.py`），屏在 `OnCreate` 试一次、
   之后每帧再试，拿到才开会话。**没拿到就什么都不做**：引擎自己会把容器
   格子画出来，屏绝不能因为还没认到身份就把界面搞空。
3. **没有引擎的 `OnDeactive`。** `_register_as_proxy` 只生成
   `OnCreate` / `OnDestroy` / `OnTick` 三个回调，`OnActive`/`OnDeactive`
   只能通过 `RemoveUI()` 走到。因此收尾**只能**放 `OnDestroy`。

## 为什么还要会话

状态栏要的是**持续更新**的设备总体状态，而它搭在终端已有的同步通道上
（11-08 的 `MSG_DEVICE_STATUS`，见 `server/sync/device_status.py`）。会话
也是「玩家走远、设备被换、关了界面」这几条注销路径的既有落点——另建一套
订阅表一定会漏掉某一条。

会话按空闲回收（`session_ttl_frames`，出厂 600 帧 ≈20 秒），而只读屏一条
命令都不发，因此必须发**保活**（`KEEPALIVE_FRAMES`）。见 `_keepalive`。
"""

from .....tooldelta.ui import SCREEN_BASE_PATH, ToolDeltaScreen

from ..windows.lifecycle import close_windows
from ...channels import latch as identity_latch
from ...network_client import NetworkClient
from ....common.protocol import MSG_DEVICE_INFO, MSG_ERROR, VIEW_DEVICE
from ..device_status import model as device_status
from ..device_status.bindings import DeviceStatusBindingsMixin
from ..shared.pattern_preview import NativeBackpackPatternPreviewMixin
from .info_gauges import DeviceInfoGauges

#: 保活间隔：每这么多帧发一条 `keepalive`。
#:
#: **这是帧数，不是秒**——界面的渲染帧率与脚本 tick 都不是一回事，写死频率
#: 换算会随负载漂（CLAUDE.md 记了这条，`BACKPACK_POLL_FRAMES` 同一条口径）。
#:
#: 取值看的是**它要躲开什么**：服务端的空闲上限是
#: `SessionPolicy.session_ttl_frames`（出厂 **600 个脚本 tick** ≈20 秒）。
#: 两个计数器**不同源**，因此真正要比的是
#: `KEEPALIVE_FRAMES / 客户端渲染帧率 < 600 / 脚本 tick 频率`，也就是
#: `KEEPALIVE_FRAMES < 600 × 渲染帧率 / 30`。**客户端的渲染帧率越慢，余量越小**
#: （这一条容易读反）。取 100：60fps 时约 1.7 秒一条（够密），
#: 低到 8fps 时 12.5 秒，仍在 20 秒以内。若将来实测发现设备屏在低帧率下
#: 仍然掉线，这里就是第一个要降的数。
#:
#: **0 不是合法的「关闭」写法。** 下面那句 `not KEEPALIVE_FRAMES` 只是不让
#: `%` 除零，不是留了一个开关——只读屏没有「不需要保活」的合法场景，
#: 关掉它等于让状态栏在 20 秒后悄悄失效（D-08 同一症状）。
KEEPALIVE_FRAMES = 100

#: 开会话之后的等待上限（帧）。超了还没建起来就按**失败**收摊。
#:
#: 没有它，一次被拒的 `session_open`（设备不在网上、没有主控）会把屏卡死：
#: `open_session` 已经发出、`self.client` 不再是 `None`，于是 `OnTicking`
#: 再也不走认领那一条支路；而被拒时服务端回的是**空会话号**的 `error`，
#: 客户端 `drop_session()` 之后 `has_session()` 一直是假——「还没建起来」
#: 与「建好了又没了」就再也分不开了。
#:
#: 上限取 60 帧：服务端下一个 tick（≈33 毫秒）就会回，正常情况远够；
#: 而低帧率下它也只是让「屏安静下来」晚一点，不会误杀一个正在建的会话——
#: 建起来了 `_session_lost` 立刻转成「已建立」，与这个上限无关。
SESSION_OPEN_GRACE_FRAMES = 60


class ProxyPanelBase(NativeBackpackPatternPreviewMixin, DeviceStatusBindingsMixin, ToolDeltaScreen):
    """容器类设备屏的公共半边：认领身份、开会话、保活、收尾。

    `client` 与 `status` 必须是**类属性**：绑定写在类体里、跟着界面走，
    比 `OnCreate` 早生效也活得更久，因此每条绑定回调都要容忍它们还是
    `None`（安全值见 `DeviceStatusBindingsMixin`）。
    """

    #: 会话的视图种类。纯状态面板只要设备状态与配置；要选网络物品的子类改成物品视图。
    VIEW_KIND = VIEW_DEVICE
    #: 界面上有哪些按 `device_info` 写的部件（见 `info_gauges`）：能量条（仅本机存电的设备开启）、
    #: 进度箭头、常显的一行状态、信息屏的数据行数。
    INFO_POWER = False
    INFO_PROGRESS = False
    INFO_SUMMARY = False
    INFO_ROWS = 0

    #: 本屏的同步客户端；没认到身份之前是 `None`。
    client = None
    #: 本屏的设备状态模型；没开会话之前是 `None`。
    status = None
    #: 本屏的**设备配置**模型（11-07）。同样是类属性：绑定比 `OnCreate`
    #: 早生效、比会话活得久，因此每一处消费它之前都要容忍它是 `None`。
    #: 只有能配置的设备（两台物品口）会把它建成真的 `PortConfigModel`。
    port_config = None

    def __init__(self, screen_name, screen_instance, params=None):
        # type: (str, object, object) -> None
        ToolDeltaScreen.__init__(self, screen_name, screen_instance, params)
        self._ticks = 0
        #: 曾经真的建起过会话（收到过 `session_ready`）。用来把「还没开好」
        #: 与「开好了又没了」分开——两者都是 `has_session()` 为假，但只有
        #: 后者要立刻收摊（见 `_session_lost`）。
        self._had_session = False
        #: 发出 `session_open` 的那一帧。给「还没建起来」一个等待窗口，
        #: 超时按失败收摊（理由见 `SESSION_OPEN_GRACE_FRAMES`）。
        self._opened_at = None
        #: 服务端拒绝开会话时给的原因（`_make_refusal_handler`）；收摊时交给状态模型。
        self._refusal = None
        #: 最近一条 `device_info` 与按它写的仪表（第一次收到时才取控件）。
        self._info = None
        self._gauges = None

    # -- 生命周期 ------------------------------------------------------

    def OnCreate(self):
        self._adopt()

    def OnTicking(self):
        self._ticks += 1
        self.tick_pattern_preview_backpack()
        self._tick_always()
        if self.client is None:
            # 身份还没到（或推送丢了）。**每帧只做一次字典查询**，很便宜；
            # 拿到之前屏完全不动，容器格子照常由引擎渲染。
            self._adopt()
            return
        if self._session_lost():
            return
        self._keepalive()
        self._render_info()
        # 会话正常时的额外推进（11-07）。**子类不覆盖 `OnTicking`**：
        # 覆盖基类同名方法是静默的，迟早有人只重写了半条链，而症状是
        # 「保活不发了」或「身份再也不认领」。因此留一个具名钩子在这里。
        self._tick_extra()

    def OnDestroy(self):
        self.reset_pattern_preview_shift()
        self._release()

    # -- 认领身份与会话 ------------------------------------------------

    def screen_key(self):
        # type: () -> str
        """本屏注册的界面键，也就是 `common/definitions.py` 的
        `CONTAINER_SCREENS` 里那一串。身份推送按它认领。"""
        return type(self)._screen_key

    def _adopt(self):
        # type: () -> bool
        """认领一条待处理的身份并开会话；没有则什么都不做。

        **取出即消费**：latch 里那条被摘掉，因此它只会被认领一次——留着
        复用会让下一次开屏认到一台可能已经被拆掉的设备。
        """
        entry = self._take_identity()
        if entry is None:
            return False
        device_ref, dimension = entry
        client = NetworkClient(view_kind=self.VIEW_KIND)
        # 先挂收包再开会话：`session_ready` 可能比这个函数返回还早，晚一步
        # 那一份就永远补不上了（与终端的 `OnCreate` 同一条理由）。
        client.port.listen(client.receive)
        # 状态模型同样要在 `open_session` 之前建好：会话一开，服务端下一帧
        # 就会推一份总体状态。
        self.status = device_status.DeviceStatusModel(device_ref)
        client.on_message(self._make_status_handler(client))
        client.on_message(self._make_refusal_handler())
        client.on_message(self._make_info_handler(client))
        # 子类的模型与收包回调（11-07）。**在 `open_session` 之前**：会话一开
        # 服务端下一帧就会推配置，晚一步那一份就永远补不上了（与上面那条
        # 「先挂收包再开会话」同一条理由）。
        self._attach_models(device_ref, client)
        self.client = client
        self._opened_at = self._ticks
        client.open_session(device_ref, dimension)
        return True

    def _take_identity(self):
        # type: () -> object
        """`(DeviceRef, 维度)` 或 None。引擎开的容器屏从身份推送里取（取出即消费）。"""
        return identity_latch().take(self.screen_key())

    def _make_info_handler(self, client):
        # type: (object) -> object
        """只收本会话的 `device_info`，存下最新一条，下一帧画。"""

        def on_info_message(envelope, message):
            # type: (object, object) -> None
            if message is None or message.kind != MSG_DEVICE_INFO or self.client is not client:
                return
            if not client.has_session() or envelope.session_id != client.session_id:
                return
            self._info = message

        return on_info_message

    def _ensure_gauges(self):
        # type: () -> DeviceInfoGauges
        if self._gauges is None:
            self._gauges = DeviceInfoGauges(
                self, str(SCREEN_BASE_PATH) + "/window/root_panel/bg",
                power=self.INFO_POWER, progress=self.INFO_PROGRESS,
                summary=self.INFO_SUMMARY, rows=self.INFO_ROWS)
        return self._gauges

    def _flush_screen(self, sync=True):
        # type: (bool) -> None
        screen_node = getattr(self, "_screen_node", None)
        if screen_node is not None:
            screen_node.UpdateScreen(bool(sync))

    def _render_info(self):
        # type: () -> None
        if self._info is None:
            return
        if not (self.INFO_POWER or self.INFO_PROGRESS or self.INFO_SUMMARY or self.INFO_ROWS):
            return
        if self._ensure_gauges().update(self._info):
            self._flush_screen(sync=False)

    def _render_offline_info(self, reasons):
        # type: (tuple) -> bool
        if not (self.INFO_POWER or self.INFO_PROGRESS or self.INFO_SUMMARY or self.INFO_ROWS):
            return False
        self._info = None
        if not hasattr(self, "GetElement"):
            return False
        if self._ensure_gauges().update(None):
            self._flush_screen(sync=False)
            return True
        return False

    def _session_lost(self):
        # type: () -> bool
        """会话这一侧出了问题就收摊，返回是否已经收摊。三种情况：

        - **建起来了又没了**（服务端判死、TTL 回收、网络关闭）→ 立刻收摊；
        - **一直没建起来** → 服务端回了拒绝（空会话号的 `error`，原因见
          `_make_refusal_handler`）就下一帧收摊；回包一直没到就等
          `SESSION_OPEN_GRACE_FRAMES` 帧再收摊；
        - **还在正常用** → 什么都不做。

        第二种是必需的：被拒时客户端 `drop_session()` 之后 `has_session()` 与
        「刚发出去还没回」一模一样。不收摊的话 `self.client` 永远不是 `None`，
        `OnTicking` 再也不去认领身份——屏就此卡死，连**下一次右键**推来的身份
        都没人接。

        **收摊只断连接，不清状态**（2026-11-09）：状态栏改为一直显示「离线」，
        详情弹窗照常开着、列出服务端给的原因（规格「离线时照样能打开查看原因」）。
        此前收摊连 `status` 一起清掉，离线设备的状态框点开后一秒左右就自己关了。
        之前的在线结论随之作废（`mark_offline`），不会残留绿色。

        **不自动重开**：那是一次新决定（可能立刻因距离/维度复核失败，次数
        也属未定的量），与 D-08 的「面板不自救」同一条口径。收摊之后
        `self.client` 归 `None`，`OnTicking` 回到「等身份」那一支；玩家关掉重开
        （或再右键一次）就会拿到一条新身份和一个新的状态模型。
        """
        if self.client is None:
            return True
        if self.client.has_session():
            self._had_session = True
            self._opened_at = None
            return False
        if (self._had_session or self._refusal is not None
                or (self._opened_at is not None
                    and self._ticks - self._opened_at > SESSION_OPEN_GRACE_FRAMES)):
            self._go_offline()
            return True
        return False

    def _make_refusal_handler(self):
        # type: () -> object
        """服务端拒绝开会话（空会话号的 `error`）时记下原因，供离线详情显示。"""
        status = self.status

        def on_refusal(envelope, message):
            # type: (object, object) -> None
            if message is None or message.kind != MSG_ERROR or envelope.session_id:
                return
            if self.status is status and not self._had_session:
                self._refusal = ({"code": message.code, "detail": message.detail},)

        return on_refusal

    def _go_offline(self):
        # type: () -> None
        """断开会话，状态模型留下并标成离线。"""
        status, reasons = self.status, self._refusal or ()
        self._drop_client()
        if status is not None:
            status.mark_offline(reasons)
            self.status = status
        if not self._render_offline_info(reasons):
            self._notify_status_changed()

    def _keepalive(self):
        # type: () -> None
        """按帧数发一条保活，见 `KEEPALIVE_FRAMES`。

        会话还没建起来（`session_ready` 未到）时**不发**：`keepalive()` 在
        没有会话时会抛 `ValueError`，而这里抛出去会从 `OnTicking` 一路回到
        引擎。它下一帧还会再来，跳过这一次代价为零。

        下面第一句的 `not KEEPALIVE_FRAMES` **只是不让 `%` 除零**，
        不是留了一个可用的开关（见该常量的 docstring）。
        """
        if not KEEPALIVE_FRAMES or self._ticks % KEEPALIVE_FRAMES:
            return
        if not self.client.has_session():
            return
        self.client.keepalive()

    def _release(self):
        # type: () -> None
        """关屏收尾：断开会话，并把状态也置回安全值。**幂等**。"""
        self._drop_client()
        self.status = None
        self._info = None
        self._gauges = None

    def _drop_client(self):
        # type: () -> None
        """注销端口、丢回调、关会话，`client` 置回 `None`（于是还能认领下一条身份）。

        **幂等**：`OnDestroy` 与 `_session_lost` 都可能走到这里。
        """
        close_windows(self)
        client = self.client
        self.client = None
        self._detach_models()
        self._had_session = False
        self._opened_at = None
        self._refusal = None
        if client is None:
            return
        client.port.unlisten()
        client.clear_handlers()
        client.close_session()

    def _attach_models(self, device_ref, client):
        # type: (object, object) -> None
        """认领到设备之后的模型装配钩子。**基类什么都不做。**

        子类在这里建自己的模型、挂自己的收包回调。参数里带着 `client` 是
        有意的：回调必须在 `open_session` 之前挂上，而那时 `self.client`
        还没有赋值（见 `_adopt`）。
        """
        return None

    def _detach_models(self):
        # type: () -> None
        """收尾时的对称钩子：把子类的模型置回安全值。**基类什么都不做。**

        与 `_attach_models` 成对：`_release` 幂等，因此这里也可能被调两次。
        """
        return None

    def _tick_always(self):
        # type: () -> None
        """每帧都推进、不论有没有会话的钩子（生产机器的机器快照）。**基类什么都不做。**"""
        return None

    def _tick_extra(self):
        # type: () -> None
        """会话正常时每帧的额外推进。**基类什么都不做。**

        见 `OnTicking`：子类不覆盖 `OnTicking`，只用这个钩子。
        """
        return None

    def diagnostics(self):
        # type: () -> dict
        client = self.client
        config = self.port_config
        return {
            "screen_key": type(self)._screen_key,
            "adopted": client is not None,
            "ticks": self._ticks,
            "session": client.diagnostics() if client is not None else None,
            "port_config": (
                config.diagnostics() if config is not None else None
            ),
        }
