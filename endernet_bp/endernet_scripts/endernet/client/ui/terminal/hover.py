# coding=utf-8
"""PC item tooltips, using the same native renderer and text API as MEI.

The slot button's hover state shows `common.hover_text` (see `item_can_be_selected`);
its collection binding asks `TerminalHover.text` for the hovered cell only.
On touch the same text goes to the bottom bubble (`ItemDetails`), as vanilla Pocket does.
"""
from ..shared import slot_layout, stack_size
from ..shared.item_count import ITEM_COMPACT_THRESHOLD
from ..shared.resource_display import bucket_fluid
from ....common.channels.fluid_catalog import BUCKET_MB
from ....common.resources import KIND_FLUID, ResourceKey

_MOD_NAMES = {"minecraft": u"Minecraft", "skybluetech": u"蔚蓝科技", "endernet": u"EnderNet"}

#: 提示文本按物品身份缓存，最多这么多种。
CACHE_LIMIT = 256

#: 底部说明气泡（原版 `selected_item_details`），挂在铺满屏幕的根面板上。
DETAILS_PATH = "/item_details"
DETAILS_IMAGE_PATH = DETAILS_PATH + "/item_panel_image"
DETAILS_LABEL_PATH = DETAILS_IMAGE_PATH + "/item_text_label"
#: 出现后多久淡出完（秒），照原版 `anim_item_details_alpha`：2 秒 in_quint。
DETAILS_FADE_SECONDS = 2.0


def native_text(value):
    # type: (object) -> str
    return value.encode("utf-8") if not isinstance(value, bytes) else value


def _bucket_amount(stored):
    # type: (int) -> str
    """整数换算保留每一 mB。"""
    whole, remainder = divmod(stored, BUCKET_MB)
    amount = format(whole, ",d")
    if remainder:
        amount += (".%03d" % remainder).rstrip("0")
    return amount + " B"


def formatted_hover(key):
    # type: (ResourceKey) -> str
    try:
        import mod.client.extraClientApi as client_api
    except ImportError:
        return native_text(stack_size.display_name(key.name))
    comp = client_api.GetEngineCompFactory().CreateItem(client_api.GetLevelId())
    text = comp.GetItemFormattedHoverText(
        native_text(key.name), key.aux or 0, False, key.raw_identity.get("user_data"))
    return native_text(text or stack_size.display_name(key.name))


def _hovered_cell(screen, target):
    # type: (object, object) -> tuple
    """Return `(key, craftable, fluid_volume)` for the targeted terminal slot."""
    if target is None:
        return None, False, None
    area, index = target
    view = screen.list_view
    if area == "network":
        if view.has_item(index):
            row = view.rows[index]
            return row.key, row.has_pattern, None
        return None, False, None
    if area == "bag":
        entry = screen.backpack.entry(index)
        return (entry.key, False, None) if entry else (None, False, None)
    if area in ("grid", "output"):
        model = getattr(screen, "craft", None)
        row = (model.preview if area == "output" else model.cell(index)) if model else None
    else:
        model = getattr(screen, "template", None)
        row = model.cell(area, index) if model else None
    # Device cell messages carry explicit name/aux/kind; never parse fingerprints.
    if row and row.get("name"):
        if row.get("kind") == KIND_FLUID:
            return ResourceKey.fluid(row["name"]), False, row.get("count")
        return ResourceKey.item(row["name"], row.get("aux") or 0), False, None
    return None, False, None


def hovered_stack(screen, target):
    # type: (object, object) -> tuple
    """Return the item/fluid key and whether this network row has a crafting pattern."""
    key, craftable, _volume = _hovered_cell(screen, target)
    return key, craftable


def slot_durability(screen, target):
    # type: (object, tuple) -> tuple
    """格子里那件物品的耐久条 `(显示, 总量, 当前)`。"""
    if target[0] == "network" and screen.list_view is None:
        return False, 0, 0
    return stack_size.durability(hovered_stack(screen, target)[0])


class TerminalHover(object):
    def __init__(self, screen, router):
        self.screen = screen
        self.router = router
        self.cache = {}
        self._network_state = None
        self._network_text = b""

    def base_text(self, key):
        # type: (ResourceKey) -> bytes
        text = self.cache.get(key)
        if text is None:
            text = formatted_hover(key)
            tips = key.raw_identity.get("custom_tips")
            if tips and native_text(tips) not in text:
                text += b"\n" + native_text(tips)
            if len(self.cache) >= CACHE_LIMIT:
                self.cache.clear()
            self.cache[key] = text
        return text

    def _network_details(self, key, name, stored, craftable):
        # type: (ResourceKey, object, int, bool) -> bytes
        """按 AE2 的顺序在资源自身提示后显示完整库存及合成状态。"""
        if key.is_fluid():
            namespace = key.name.partition(":")[0]
            mod = _MOD_NAMES.get(namespace, namespace)
            text = native_text(u"%s\n§9§o%s" % (name, mod))
            amount = _bucket_amount(stored)
        else:
            text = self.base_text(key)
            # AE2 的三位数字槽从千位起缩写；耐久条也可能遮住小数量。
            show_amount = stored >= ITEM_COMPACT_THRESHOLD or stack_size.durability(key)[0]
            amount = format(stored, ",d") if show_amount else None
        lines = []
        if amount is not None:
            lines.append(u"已存储：%s" % amount)
        if craftable and stored > 0:
            lines.append(u"可合成")
        if lines:
            text += native_text(u"\n§r§8" + u"\n§8".join(lines))
        return text

    def text(self, target):
        # type: (tuple) -> bytes
        """键鼠悬停提示。手持满桶时，网络格改为提示两种存入方式。"""
        router = self.router
        if (not router.desktop or router.drag or router.settling_drag
                or self.screen.list_view is None or self.screen.top_modal()):
            return b""
        if target[0] == "network" and router.cursor_key is not None:
            held = router.cursor_key
            fluid = bucket_fluid(held.name)
            if not fluid:
                return b""
            state = (held, fluid)
            if state != self._network_state:
                bucket_name = self.base_text(held).split(b"\n", 1)[0]
                # 原生提示会给普通物品名加白色前缀，存入动作的两个名称统一用灰色。
                white = native_text(u"§f")
                if bucket_name.startswith(white):
                    bucket_name = bucket_name[len(white):]
                self._network_text = (native_text(u"§8左键点击：存入 §7") + bucket_name
                                      + native_text(u"\n§r§8右键点击：存入 §7")
                                      + native_text(stack_size.display_name(fluid)))
                self._network_state = state
            return self._network_text
        return self.describe(target)

    def describe(self, target):
        # type: (tuple) -> bytes
        """这一格物品/流体的提示文本；空格返回空串。"""
        if target[0] == "network" and self.screen.list_view is None:
            return b""
        key, craftable, fluid_volume = _hovered_cell(self.screen, target)
        if key is None:
            return b""
        if target[0] == "network":
            row = self.screen.list_view.rows[target[1]]
            state = (key, row.name, row.stored, craftable)
            if state != self._network_state:
                self._network_text = self._network_details(*state)
                self._network_state = state
            return self._network_text
        text = self.base_text(key)
        if fluid_volume:
            text += native_text(u"\n§7%d mB" % fluid_volume)
        return text


class ItemDetails(object):
    """底部说明气泡：触屏选中物品时显示它的提示，回执失败时（两种输入）显示原因。

    照原版每次出现都从不透明开始，2 秒内按 in_quint 淡出后收起。
    """

    def __init__(self, screen, hover):
        self.screen = screen
        self.hover = hover
        self.selection = None
        self.shown_at = None
        self.controls = None

    def _controls(self):
        # type: () -> object
        if self.controls is None:
            found = [slot_layout.screen_control(self.screen, path)
                     for path in (DETAILS_PATH, DETAILS_IMAGE_PATH, DETAILS_LABEL_PATH)]
            if None not in found:
                self.controls = found
        return self.controls

    def show(self, text):
        # type: (object) -> None
        controls = self._controls()
        if not text or controls is None:
            self.hide()
            return
        panel, image, label = controls
        label.asLabel().SetText(native_text(text))
        image.SetAlpha(1.0)
        label.SetAlpha(1.0)
        panel.SetVisible(True)
        self.shown_at = self.screen._clock()

    def hide(self):
        # type: () -> None
        if self.shown_at is not None and self.controls is not None:
            self.controls[0].SetVisible(False)
        self.shown_at = None

    def reset(self):
        # type: () -> None
        self.hide()
        self.selection = None

    def notice(self, result):
        # type: (dict) -> None
        reasons = result.get("reasons") or ()
        if reasons and reasons[0].get("detail"):
            self.show(reasons[0]["detail"])

    def tick(self, target, token):
        # type: (object, object) -> None
        """`target` 是触屏当前选中的格子、`token` 标识这次选中（键鼠两个都传 None）。
        选中换了就换成新物品的提示并重新淡出；取消选中不收起，让它照常淡完。"""
        if self.screen.top_modal():
            self.hide()
            return
        if token != self.selection:
            self.selection = token
            if target is not None:
                self.show(self.hover.describe(target))
        if self.shown_at is None:
            return
        progress = float(self.screen._clock() - self.shown_at) / DETAILS_FADE_SECONDS
        if progress >= 1.0:
            self.hide()
            return
        alpha = 1.0 - progress ** 5
        self.controls[1].SetAlpha(alpha)
        self.controls[2].SetAlpha(alpha)
