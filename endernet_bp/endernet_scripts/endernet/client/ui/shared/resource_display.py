# coding=utf-8
"""终端、订单预览与工厂共用的流体图标及容量标签。"""

from .fluid_texture import resolve_fluid_texture
from .item_count import format_fluid_count, format_item_count
from ....common.channels.fluid_catalog import BucketCatalog


_VANILLA_BUCKETS = BucketCatalog().by_item


def bucket_fluid(name):
    # type: (str) -> str | None
    """手势和悬停说明共用已登记的桶到流体映射。"""
    if name in _VANILLA_BUCKETS:
        return _VANILLA_BUCKETS[name]
    if not name or not name.endswith("_bucket"):
        return None
    from ...channels import get_catalog
    catalog = get_catalog()
    return catalog.bucket_fluid_ids.get(name) if catalog else None


def fluid_icon(name):
    # type: (str) -> tuple
    path, tint = resolve_fluid_texture(name)
    # BF_BindColor 需要完整的 RGBA 元组，解析贴图时一次补齐。
    return (path.encode("utf-8") if not isinstance(path, str) else path, tint + (1.0,))


def count_label(stored, reserved, has_pattern, is_fluid):
    # type: (int, int, bool, bool) -> str
    """有样板显示库存并标 +，否则显示可用量。只隐藏无样板的单件物品。"""
    if has_pattern and not stored:
        return "+"
    amount = stored if has_pattern else max(0, stored - reserved)
    text = format_fluid_count(amount) if is_fluid else format_item_count(amount, hide_one=not has_pattern)
    return text + "+" if has_pattern else text


def display_row(row):
    # type: (dict) -> dict
    """仅扩充客户端的流体行，不修改协议对象。"""
    if row.get("kind") != "fluid":
        return row
    from .stack_size import display_name
    return dict(row, fluid_icon=fluid_icon(row["name"]), fluid_name=display_name(row["name"]))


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
