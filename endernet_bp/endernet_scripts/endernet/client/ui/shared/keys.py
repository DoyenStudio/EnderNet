# coding=utf-8
"""脚本推开的屏（终端、设备信息屏）共用的按键监听：ESC 键码与「本屏在前台时才收」的监听装饰器。

推开的屏不归引擎管关闭：✕ 与 ESC 都得脚本自己 `RemoveUI()`（JSON 的 `button_mappings` 那条路
在真机上会触发脚本层的怪报错，见终端 `OnEscapeKey`）。
"""

from .....tooldelta.ui import ToolDeltaScreen

try:
    from .....tooldelta.events.client.control import OnKeyPressInGame
except ImportError:
    # 离线（没有引擎）时拿不到这个事件类：`tooldelta/events/client/control.py` 在模块级
    # import `mod.client.extraClientApi`。退化成「不注册这条监听」，界面代码照样能离线导入。
    OnKeyPressInGame = None


def escape_key():
    # type: () -> object
    """ESC 的键码。**从引擎枚举里取**，不写死数字。

    那个枚举的取值不是本仓库的事实来源，抄一份只会在换版本时静默接不到键。常见写法试一遍；
    一个都取不到时返回 `None`，监听器随之永不触发（最多少一个关屏快捷键，不会乱关别人的界面）。
    """
    board = getattr(OnKeyPressInGame, "KeyBoardType", None)
    if board is None:
        return None
    for name in ("Escape", "ESCAPE", "Esc", "KEY_ESCAPE"):
        value = getattr(board, name, None)
        if isinstance(value, int) and not isinstance(value, bool):
            return value
    return None


ESCAPE_KEY = escape_key()


def listen_key_event(func):
    # type: (object) -> object
    """把方法挂成「**本屏在前台时才收到**」的引擎按键监听。

    监听器由 `general_screen.py` 的 `_do_active` / `_do_deactive` 成对开关，注册期恰好就是本屏在
    前台的那一段，处理函数里不必再判 `screenName`。离线时原样返回，压根不注册。
    """
    if OnKeyPressInGame is None:
        return func
    return ToolDeltaScreen.Listen(OnKeyPressInGame, 0)(func)
