# coding=utf-8
"""四种主动货口共用的规则编辑窗。子窗确认时核对编辑前的列表。"""

from .....tooldelta.ui import Binder
from ....common.protocol import PROTOCOL_MAX_COUNT, STOCK_RULE_LIMIT
from ..shared import id_aux, window_control
from ..shared.resource_display import fluid_icon, icon_bindings
from ..windows.lifecycle import hide_window
from ..windows.list_bindings import NumberSetWindowBindingsMixin
from ..windows.names import (
    NUMBER_SET_WINDOW_ATTRIBUTE,
    STOCK_RULE_WINDOW_ATTRIBUTE,
)
from ..windows.number_set import INTEGER_TYPES, show_number_set_window
from ..windows.select_fluid import show_select_fluid_window
from ..windows.select_item import show_select_item_window
from .port_panel import _format_summary_text


PREFIX = "#EnderNetStockRules."
COLLECTION = "endernet_stock_rules"


class StockRuleWindow(object):
    def __init__(self, screen):
        # type: (object) -> None
        self.screen = screen
        self.model = screen.port_config
        self.root = window_control(screen, "endernet_stock_rule_window")
        self.notice = ""
        self.icons = {}
        self.names = {}
        self.model.notice = ""
        self.root.GetElement("close").asButton().SetCallback(self.close)
        self.root.GetElement("add_btn").asButton().SetCallback(self.add)
        screen._vars[STOCK_RULE_WINDOW_ATTRIBUTE] = self
        self.root.SetVisible(True)

    def close(self, params=None):
        if self.screen._vars.get(STOCK_RULE_WINDOW_ATTRIBUTE) is self:
            self.screen._vars.pop(STOCK_RULE_WINDOW_ATTRIBUTE)
            hide_window(self.screen, self.root)

    def ready(self):
        # type: () -> bool
        windows = self.screen._vars
        return (windows.get(STOCK_RULE_WINDOW_ATTRIBUTE) is self
                and self.screen.SELECT_WINDOW_ATTRIBUTE not in windows
                and NUMBER_SET_WINDOW_ATTRIBUTE not in windows
                and not self.model.busy("stock_rules"))

    def row(self, index):
        # type: (object) -> object
        rows = self.model.stock_rules()
        if (isinstance(index, INTEGER_TYPES) and not isinstance(index, bool)
                and 0 <= index < len(rows)):
            return rows[index]
        return None

    def add(self, params=None):
        if self.ready() and len(self.model.stock_rules()) < STOCK_RULE_LIMIT:
            self.pick(None)

    def act(self, action, params):
        index = (params or {}).get("#collection_index")
        row = self.row(index)
        if not self.ready() or row is None:
            return
        self.notice = ""
        if action == "delete":
            self.submit(index, None, None)
        elif action == "edit":
            self.number(index, row["id"], row["threshold"])
        else:
            self.pick(index)

    def unchanged(self, before):
        if not self.ready():
            return False
        if self.model.stock_rules() != before:
            self.notice = "规则已更新，请重新编辑"
            return False
        return True

    def pick(self, index):
        before = self.model.stock_rules()
        self.notice = ""

        def selected(name):
            if not self.unchanged(before):
                return
            if any(row["id"] == name and i != index for i, row in enumerate(before)):
                self.notice = "该资源已有规则"
                return
            if index is None:
                self.number(None, name, 1)
            elif name != before[index]["id"]:
                self.submit(index, name, before[index]["threshold"])

        picker = show_select_fluid_window if self.screen.RESOURCE_KIND == "fluid" else show_select_item_window
        picker(self.screen, self.screen._network_item_ids, selected)

    def number(self, index, name, value):
        before = self.model.stock_rules()

        def confirm(amount):
            if self.unchanged(before):
                self.submit(index, name, amount)

        unit = "mB" if self.screen.RESOURCE_KIND == "fluid" else "个"
        show_number_set_window(self.screen, value, confirm, min_number=0,
                               max_number=PROTOCOL_MAX_COUNT, title="库存阈值（%s）" % unit)

    def submit(self, index, name, amount):
        try:
            intent = self.model.intent_rule(index, name, amount)
        except (ValueError, TypeError):
            self.notice = "资源或数量无效"
            return
        self.notice = ""
        self.model.notice = ""
        if self.screen._submit(intent) is None:
            self.notice = "未能提交，请重试"


class StockRuleBindingsMixin(NumberSetWindowBindingsMixin):
    """按宿主静态注册，隐藏或尚未收到配置时不访问行。"""

    def _rule_window(self):
        return getattr(self, "_vars", {}).get(STOCK_RULE_WINDOW_ATTRIBUTE)

    def _rule_row(self, index):
        window = self._rule_window()
        return window.row(index) if window else None

    @Binder.binding(Binder.BF_ButtonClickUp, PREFIX + "open")
    def open_stock_rules(self, params=None):
        model = getattr(self, "port_config", None)
        if (model is not None and model.ready() and not self._rule_window()
                and self.LIST_WINDOW_ATTRIBUTE not in self._vars):
            StockRuleWindow(self)
            self._flush_port_screen()

    @Binder.binding(Binder.BF_BindString, PREFIX + "hint")
    def stock_rule_hint(self):
        window = self._rule_window()
        if not window:
            return ""
        if window.model.busy("stock_rules"):
            return "正在保存…"
        if window.notice or window.model.notice:
            return window.notice or "保存失败，请重试"
        if window.model.role == "output":
            return "可用库存低于阈值时停止取出"
        return "可用库存高于阈值时停止存入"

    @Binder.binding(Binder.BF_BindInt, PREFIX + "count")
    def stock_rule_count(self):
        window = self._rule_window()
        return len(window.model.stock_rules()) if window else 0

    @Binder.binding(Binder.BF_BindString, PREFIX + "summary")
    def stock_rule_summary(self):
        return "%d / %d" % (self.stock_rule_count(), STOCK_RULE_LIMIT)

    @Binder.binding(Binder.BF_BindBool, PREFIX + "can_add")
    def stock_rule_can_add(self):
        window = self._rule_window()
        return bool(window and window.ready() and self.stock_rule_count() < STOCK_RULE_LIMIT)

    @Binder.binding_collection(Binder.BF_BindString, COLLECTION, PREFIX + "name")
    def stock_rule_name(self, index):
        row = self._rule_row(index)
        if not row:
            return ""
        names = self._rule_window().names
        name = row["id"]
        if name not in names:
            names[name] = _format_summary_text(name, name, 22)
        return names[name]

    @Binder.binding_collection(Binder.BF_BindString, COLLECTION, PREFIX + "threshold")
    def stock_rule_threshold(self, index):
        row = self._rule_row(index)
        if not row:
            return ""
        sign = "<" if self.port_config.role == "output" else ">"
        unit = "mB" if self.RESOURCE_KIND == "fluid" else "个"
        return "%s %d %s" % (sign, row["threshold"], unit)

    @Binder.binding_collection(Binder.BF_BindInt, COLLECTION, PREFIX + "item_id_aux")
    def stock_rule_item(self, index):
        row = self._rule_row(index)
        return id_aux(row["id"]) if row and self.RESOURCE_KIND == "item" else 0

    def _stock_fluid_icon(self, index):
        row = self._rule_row(index)
        if self.RESOURCE_KIND != "fluid" or not row:
            return None
        icons = self._rule_window().icons
        name = row["id"]
        if name not in icons:
            icons[name] = fluid_icon(name)
        return icons[name]

    stock_rule_fluid, stock_rule_texture, stock_rule_color = icon_bindings(
        COLLECTION, PREFIX, _stock_fluid_icon
    )

    @Binder.binding(Binder.BF_ButtonClickUp, PREFIX + "replace")
    def stock_rule_replace(self, params=None):
        window = self._rule_window()
        if window:
            window.act("replace", params)

    @Binder.binding(Binder.BF_ButtonClickUp, PREFIX + "edit")
    def stock_rule_edit(self, params=None):
        window = self._rule_window()
        if window:
            window.act("edit", params)

    @Binder.binding(Binder.BF_ButtonClickUp, PREFIX + "delete")
    def stock_rule_delete(self, params=None):
        window = self._rule_window()
        if window:
            window.act("delete", params)
