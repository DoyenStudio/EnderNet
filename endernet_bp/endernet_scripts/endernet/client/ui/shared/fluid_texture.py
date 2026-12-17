# coding=utf-8
"""通过方块贴图信息解析流体 UI 贴图路径与着色。

使用网易客户端 `GetBlockTextures(fluid_id)` 获取流体方块材质路径，
替代旧版 `inventory_item_renderer` 渲染草方块/方块图标的做法。
"""

#: 优先读取的方块面顺序（流体顶面通常为静止贴图）。
FACE_PRIORITY = ("Up", "North", "South", "East", "West", "Down")

#: 原版水贴图在基岩版资源包中为灰度图，需要叠加蓝色着色。
FLUID_TINTS = {
    "minecraft:water": (0.24, 0.46, 0.90),
    "minecraft:flowing_water": (0.24, 0.46, 0.90),
}
DEFAULT_TINT = (1.0, 1.0, 1.0)

_VANILLA_TEXTURES = {
    "minecraft:water": "textures/blocks/water_still_grey",
    "minecraft:flowing_water": "textures/blocks/water_still_grey",
    "minecraft:lava": "textures/blocks/lava_still",
    "minecraft:flowing_lava": "textures/blocks/lava_still",
}

#: 当引擎与已知资源包均取不到贴图时的兜底纯色贴图。
FALLBACK_TEXTURE = "textures/ui/white_background"
FALLBACK_TINT = (0.35, 0.62, 0.88)

_CACHE = {}


def _get_block_textures(block_name):
    # type: (str) -> object
    from .....tooldelta.api.client.block import GetBlockTextures

    # ResourceKey.name 在 Python 2 下是 unicode，原生接口接收 UTF-8 str。
    return GetBlockTextures(block_name if isinstance(block_name, bytes) else block_name.encode("utf-8"))


def _extract_texture_path(texture_info):
    # type: (object) -> str
    """从 `GetBlockTextures` 返回字典中提取第一个可用贴图路径。"""
    if not isinstance(texture_info, dict):
        return ""
    checked = set()
    for face in FACE_PRIORITY:
        checked.add(face)
        entry = texture_info.get(face)
        path = _first_path(entry)
        if path:
            return path
    for face, entry in texture_info.items():
        if face in checked:
            continue
        path = _first_path(entry)
        if path:
            return path
    return ""


def _first_path(entry):
    # type: (object) -> str
    if not isinstance(entry, dict):
        return ""
    paths = entry.get("paths")
    if isinstance(paths, (list, tuple)):
        for item in paths:
            if item:
                path = item if isinstance(item, str) else item.encode("utf-8")
                path = path.replace("\\", "/")
                return path[:-4] if path.endswith(".png") else path
    return ""


def _fallback_path(fluid_id):
    # type: (str) -> str
    # 蔚蓝科技的源流体以命名空间和方块名组织烘焙贴图，贴图自身带颜色。
    if fluid_id.startswith("skybluetech:"):
        name = fluid_id.split(":", 1)[1]
        if name.startswith("flowing_"):
            name = name[8:]
        if name.replace("_", "").isalnum():
            return "textures/fluid/baked/skybluetech.%s/static" % str(name)
    return _VANILLA_TEXTURES.get(fluid_id, "")


def fluid_tint(fluid_id):
    # type: (str) -> tuple
    return FLUID_TINTS.get(fluid_id, DEFAULT_TINT)


def resolve_fluid_texture(fluid_id, lookup=None):
    # type: (str, object) -> tuple
    """返回 `(texture_path, rgb_tint)`。

    `lookup` 可注入替身（离线测试用）；默认调用客户端 `GetBlockTextures`。
    """
    if not fluid_id:
        return ("", DEFAULT_TINT)
    if lookup is None and fluid_id in _CACHE:
        return _CACHE[fluid_id]
    getter = lookup if lookup is not None else _get_block_textures
    path = ""
    try:
        info = getter(fluid_id)
        path = _extract_texture_path(info)
    except Exception:
        path = ""
    if path:
        result = (path, fluid_tint(fluid_id))
        if lookup is None:
            _CACHE[fluid_id] = result
        return result
    # 暂时拿不到引擎结果时不缓存兜底值，允许下次重新读资源包覆盖。
    path = _fallback_path(fluid_id)
    if path:
        return (path, fluid_tint(fluid_id))
    return (FALLBACK_TEXTURE, FALLBACK_TINT)


def clear_cache():
    # type: () -> None
    _CACHE.clear()
