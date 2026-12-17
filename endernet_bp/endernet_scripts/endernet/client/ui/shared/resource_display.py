# coding=utf-8
"""终端、订单预览与工厂共用的流体图标及容量标签。"""

from .fluid_texture import resolve_fluid_texture


def fluid_icon(name):
    # type: (str) -> tuple
    path, tint = resolve_fluid_texture(name)
    # BF_BindColor 需要完整的 RGBA 元组，解析贴图时一次补齐。
    return (path.encode("utf-8") if not isinstance(path, str) else path, tint + (1.0,))


def icon_bindings(collection, prefix, lookup):
    # type: (str, str, object) -> tuple
    """同一套集合绑定用于库存、预览和订单。回调只读已解析的贴图。"""
    from .....tooldelta.ui import Binder
    bind = Binder.binding_collection

    @bind(Binder.BF_BindBool, collection, prefix + "fluid_visible")
    def visible(screen, index):
        return bool(lookup(screen, index))

    @bind(Binder.BF_BindString, collection, prefix + "fluid_texture")
    def texture(screen, index):
        icon = lookup(screen, index)
        return icon[0] if icon else ""

    def color(screen, index):
        icon = lookup(screen, index)
        return icon[1] if icon else (1.0, 1.0, 1.0, 1.0)

    flag = getattr(Binder, "BF_BindColor", None)
    if flag is not None:
        color = bind(flag, collection, prefix + "fluid_color")(color)
    return visible, texture, color
