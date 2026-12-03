# coding=utf-8
"""样板提示的资源显示名查询。"""

from ...common.resources import KIND_FLUID, KIND_ITEM


def resource_display_name(key, item_factory=None):
    # type: (object, object) -> str
    if key.kind not in (KIND_ITEM, KIND_FLUID):
        return key.name
    if item_factory is None:
        try:
            from ....tooldelta.define.item import Item
        except ImportError:
            # 离线领域测试以 endernet 为顶层包，不加载 ToolDelta/引擎。
            return key.name
        item_factory = Item
    try:
        info = item_factory(key.name, key.aux).GetBasicInfo()
        name = getattr(info, "itemName", None)
    except Exception:
        return key.name
    return name or key.name
