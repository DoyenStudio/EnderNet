# coding=utf-8
"""生产机器：原料留在原生容器里加工，提交写一份前后对照的流水账，中断后先写完再放行。

充能器、压印机从所在网络取能：开工时把「工作」报给网络（`on_state`），网络有电
（`power()` 为真）才推进进度。灌注器烧末影粉（写在配方原料里），不问网络。发电机自带 EN 缓存，
每刻最多向网络给 `GENERATOR_RATE`。
本模块不碰引擎，容器只用 `read(slot)` / `write(slot, item)`。
"""

from copy import deepcopy
import json

from ...common.resources import is_empty_item, normalize_engine_item, item_key_from_dict
from ...common.resources.key import _TEXT_TYPES
from ...common.materials import (
    CHARGER_ID, HOT_PRESS_ID, MEDIUM_FABRICATOR_ID, FUEL_TICKS, GENERATOR_FUELS, GENERATOR_ID,
    GENERATOR_RATE, INFUSER_ID, INSCRIBER_ID, MACHINE_MODES,
)

INFUSER = INFUSER_ID
CHARGER = CHARGER_ID
INSCRIBER = INSCRIBER_ID
DISK_ASSEMBLER = MEDIUM_FABRICATOR_ID
COMPRESSOR = HOT_PRESS_ID
GENERATOR = GENERATOR_ID
MACHINE_IDS = (INFUSER, CHARGER, INSCRIBER, DISK_ASSEMBLER, COMPRESSOR, GENERATOR)
#: 加工时从网络取能的机器
POWERED = (CHARGER, INSCRIBER, DISK_ASSEMBLER, COMPRESSOR)
STATE_FIELD = "endernet:production"
CAPACITY = 32000
#: 连续写失败这么多次就作废这一批（见 `abandon_journal`）。
WRITE_FAILURE_LIMIT = 20
SLOT_COUNTS = {INFUSER: 4, CHARGER: 2, INSCRIBER: 4, DISK_ASSEMBLER: 4, COMPRESSOR: 4, GENERATOR: 1}
EMPTY = {"newItemName": "minecraft:air", "newAuxValue": 0, "count": 0}


def item_name(item):
    return (item.get("newItemName") or item.get("itemName", "")) if item else ""


def item_count(item):
    return 0 if is_empty_item(item) else int(item.get("count", 0))


def same_item(first, second):
    if not item_count(first) or not item_count(second):
        return not item_count(first) and not item_count(second)
    # Native reads include incidental defaults (itemId, isDiggerItem, etc.).
    # Use the same canonical resource identity as storage, retaining userData.
    return (item_count(first) == item_count(second)
            and item_key_from_dict(normalize_engine_item(first))
            == item_key_from_dict(normalize_engine_item(second)))


def clamp(value, low, high):
    """存档里的整数夹进范围；读不出整数就取下限。"""
    try:
        number = int(value)
    except (TypeError, ValueError):
        return low
    return max(low, min(high, number))


def plain_item(name, count):
    return {"newItemName": name, "newAuxValue": 0, "count": count}


def fuel_item(item):
    name = item_name(item)
    aux = int(item.get("newAuxValue", item.get("auxValue", 0)) or 0) if item else 0
    return item_count(item) > 0 and (name, aux) in GENERATOR_FUELS


def _unknown_power():
    return None


def _ignore_state(working):
    return None


class ProductionMachine(object):
    def __init__(self, device_id, entity, inventory, recipes, power=_unknown_power, on_state=_ignore_state):
        if device_id not in MACHINE_IDS:
            raise ValueError("unknown production device")
        self.device_id = device_id
        self.entity = entity
        self.inventory = inventory
        self.recipes = tuple(r for r in recipes if r.machine == device_id)
        #: 所在网络有没有电（真 / 假 / 待确认 None），只有加工机问。
        self.power = power
        #: 加工机开工、停工时告诉网络，网络据此计需求。
        self.on_state = on_state
        self.working = False
        #: 进度、燃烧、缓存、配方变了但还没写盘。适配器按 `flush()` 合并写，流水账、换模式、作废照旧立即写。
        self.dirty = False
        self.alive = True
        self.writing = False
        self.status = "idle"
        #: 出问题时的原因，只进诊断，不给玩家看。
        self.detail = ""
        self.write_failures = 0
        # 存档宽容加载：读不懂的字段取默认、越界的夹进范围，坏流水账作废，绝不因存档抛异常
        # （抛了适配器每帧重建、每帧再抛）。
        saved = entity[STATE_FIELD]
        saved = saved if isinstance(saved, dict) else {}
        modes = MACHINE_MODES.get(device_id)
        default_mode = modes[0] if modes else (self.recipes[0].mode if self.recipes else "charge")
        if modes:
            self.mode = saved.get("mode", default_mode)
            if self.mode not in modes:
                self.mode = default_mode
        else:
            self.mode = default_mode
        self.recipe_id = saved.get("recipe", "")
        if not isinstance(self.recipe_id, _TEXT_TYPES) or (
                self.recipe_id and self.recipe_of(self.recipe_id) is None):
            self.recipe_id = ""
        self.progress = clamp(saved.get("progress", 0), 0, self.max_progress()) if self.recipe_id else 0
        self.burn = clamp(saved.get("burn", 0), 0, FUEL_TICKS)
        self.journal, problem = self._load_journal(saved.get("journal"))
        # 只有发电机存能量（EN）。加工机版本 2 以前存的是 radium 的 FE 缓存，改从网络取能后丢弃。
        self.stored = clamp(saved.get("energy", 0), 0, CAPACITY) if device_id == GENERATOR else 0
        #: 发电机本刻还能给网络的 EN，每刻开头补满到 `GENERATOR_RATE`。
        self.budget = 0
        if problem:
            self.abandon_journal(problem)
        else:
            self.save()

    def recipe_of(self, recipe_id):
        for recipe in self.recipes:
            if recipe.id == recipe_id:
                return recipe
        return None

    def max_progress(self):
        """进度上限：当前配方的时长；没有配方时取本机配方里最长的。"""
        recipe = self.recipe_of(self.recipe_id)
        if recipe is not None:
            return recipe.duration_ticks
        return max([r.duration_ticks for r in self.recipes] or [0])

    def _load_journal(self, journal):
        """`(流水账, 作废原因)`。旧版本存字典，版本 2 存 JSON 文本（原生方块数据会悄悄拒收
        混着 None 的列表）；旧存档里被标了 blocked 的流水账一律作废。"""
        if journal is None:
            return None, ""
        try:
            journal = json.loads(journal) if isinstance(journal, _TEXT_TYPES) else deepcopy(journal)
        except ValueError:
            return None, "流水账读不出来"
        size = SLOT_COUNTS[self.device_id]
        if (not isinstance(journal, dict) or not isinstance(journal.get("before"), list)
                or not isinstance(journal.get("after"), list) or not isinstance(journal.get("post"), dict)
                or len(journal["before"]) != size or len(journal["after"]) != size):
            return None, "流水账形状不对"
        if journal.get("blocked"):
            return None, "旧存档里被手动取出打断的流水账"
        return journal, ""

    def valid(self):
        return self.alive

    def flush(self):
        """把合并下来的改动写盘（适配器每隔几刻或状态码变化时调）。"""
        if self.dirty:
            self.save()

    def save(self):
        if not self.alive:
            return
        self.dirty = False
        journal = (json.dumps(self.journal, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
                   if self.journal is not None else None)
        value = {"version": 3, "mode": self.mode, "progress": self.progress,
                 "recipe": self.recipe_id, "burn": self.burn,
                 "energy": self.stored, "journal": journal}
        self.entity[STATE_FIELD] = value
        if self.entity[STATE_FIELD] != value:
            raise IOError("production state did not persist")

    def snapshot(self):
        """给界面的快照。只有状态码，没有文字：说明由客户端按码查表，异常原文只进诊断。"""
        capacity = CAPACITY if self.device_id == GENERATOR else 0
        return {"device_id": self.device_id, "energy": self.stored,
                "capacity": capacity, "progress": self.progress, "duration": self.max_progress(),
                "mode": self.mode, "status": self.status, "burn": self.burn,
                "burn_duration": FUEL_TICKS}

    def set_mode(self, mode):
        if mode not in MACHINE_MODES.get(self.device_id, ()):
            return False
        if self.progress or self.journal:
            return False
        self.mode = mode
        self.recipe_id = ""
        self.save()
        return True

    def accepts(self, slot, item):
        if self.journal:
            return False
        if self.device_id == GENERATOR:
            return slot == 0 and fuel_item(item)
        if slot < 0 or slot >= SLOT_COUNTS[self.device_id] - 1:
            return False
        if int((item or {}).get("newAuxValue", (item or {}).get("auxValue", 0)) or 0) != 0:
            return False
        return any(r.mode == self.mode and slot < len(r.inputs)
                   and r.inputs[slot][0] == item_name(item) for r in self.recipes)

    def removable(self, slot, automatic=False):
        if self.journal:
            return False
        if automatic:
            return self.device_id != GENERATOR and slot == SLOT_COUNTS[self.device_id] - 1
        return True

    def _items(self):
        return [deepcopy(self.inventory.read(slot)) for slot in range(SLOT_COUNTS[self.device_id])]

    def _recipe(self, items):
        for recipe in self.recipes:
            if recipe.mode != self.mode:
                continue
            matched = True
            for slot in range(len(items) - 1):
                item = items[slot]
                if slot >= len(recipe.inputs):
                    if item_count(item):
                        matched = False
                    continue
                name, count = recipe.inputs[slot]
                if item_name(item) != name or item_count(item) < count:
                    matched = False
                if int((item or {}).get("newAuxValue", (item or {}).get("auxValue", 0)) or 0):
                    matched = False
            if matched:
                return recipe
        return None

    def _has_room(self, recipe, output):
        if not item_count(output):
            return True
        # 硬盘装配机产出堆叠上限为 1 的存储介质，成品槽已有任意盘即判满，绝不叠放。
        max_stack = 1 if self.device_id == DISK_ASSEMBLER else 64
        key = item_key_from_dict(normalize_engine_item(output))
        expected = item_key_from_dict(normalize_engine_item(plain_item(recipe.output, 1)))
        return key == expected and item_count(output) + recipe.count <= max_stack

    def _commit_slots(self, before, after, post):
        self.journal = {"before": deepcopy(before), "after": deepcopy(after), "post": dict(post)}
        self.save()
        return self.recover()

    def abandon_journal(self, reason):
        """流水账的唯一作废出口：清掉流水账，进度与配方归零，立即写盘。

        `recover()` 按槽号从小到大写，成品格是最后一格，所以中断时最多是原料已扣、成品没给，
        作废最多少给一批成品，绝不会复制。原因只进诊断。
        """
        self.journal = None
        self.progress = 0
        self.recipe_id = ""
        self.write_failures = 0
        self.status = "recovery_abandoned"
        self.detail = reason
        self.save()

    def recover(self):
        """把流水账写完。返回 False 表示这一批还卡在写入上，调用方先别动容器。

        每一格都还等于提交前或提交后的样子才接着写；有一格对不上（容器在提交中途被改过）、
        或连续写失败 `WRITE_FAILURE_LIMIT` 次，就作废这一批，机器照常继续。
        """
        if not self.journal:
            return True
        journal = self.journal
        before, after = journal["before"], journal["after"]
        current = self._items()
        if any(not same_item(current[i], before[i]) and not same_item(current[i], after[i])
               for i in range(len(current))):
            self.abandon_journal("提交中途容器被改过")
            return True
        # A previous save may have failed before any slot was touched. Keep the
        # journal durable before every retry, including the in-memory retry path.
        self.save()
        self.writing = True
        try:
            # 先原料、最后成品（成品格是最后一格）：中断时只会少给，不会多给。
            for slot, target in enumerate(after):
                if same_item(current[slot], target):
                    continue
                if (not self.inventory.write(slot, target or EMPTY)
                        or not same_item(self.inventory.read(slot), target)):
                    self.write_failures += 1
                    if self.write_failures >= WRITE_FAILURE_LIMIT:
                        self.abandon_journal("连续 %d 次写容器失败" % self.write_failures)
                        return True
                    self.status = "write_failed"
                    return False
            post = journal["post"]
            self.progress = int(post.get("progress", self.progress))
            self.burn = int(post.get("burn", self.burn))
            self.recipe_id = post.get("recipe", self.recipe_id)
            self.journal = None
            self.write_failures = 0
            self.save()
            return True
        finally:
            self.writing = False

    def available(self):
        """发电机本刻还能给网络多少 EN。"""
        return min(self.stored, self.budget) if self.alive else 0

    def take(self, amount):
        """网络从发电机取 EN，返回实际取到的。"""
        amount = max(0, min(int(amount), self.available()))
        if amount:
            self.stored -= amount
            self.budget -= amount
            self.dirty = True
        return amount

    def refund(self, amount):
        """网络这一刻没凑齐、整笔作废时把取走的还回来。"""
        if amount > 0:
            self.stored = min(CAPACITY, self.stored + amount)
            self.budget += amount
            self.dirty = True

    def _set_working(self, working):
        if working != self.working:
            self.working = working
            self.on_state(working)

    def _wait(self, status):
        """等原料 / 等燃料。刚作废过一批时保留「已作废」，直到机器重新开工。"""
        if self.status != "recovery_abandoned":
            self.status = status

    def tick(self):
        if not self.alive or not self.recover():
            return
        if self.device_id == GENERATOR:
            self._generate()
        else:
            self._process()

    def _process(self):
        items = self._items()
        recipe = self._recipe(items)
        if recipe is None:
            # 取走原料就取消这一批，已经耗掉的能量不退。
            if self.progress or self.recipe_id:
                self.progress = 0
                self.recipe_id = ""
                self.dirty = True
            self._set_working(False)
            self._wait("waiting_input")
            return
        if self.recipe_id != recipe.id:
            self.progress = 0
            self.recipe_id = recipe.id
            self.dirty = True
        if not self._has_room(recipe, items[-1]):
            self._set_working(False)
            self.status = "output_full"
            return
        if self.progress < recipe.duration_ticks:
            # 先报开工，网络把这台的需求算进去之后才可能有电；没电这一刻不推进。
            self._set_working(True)
            if self.device_id in POWERED and self.power() is not True:
                self.status = "no_power"
                return
            self.progress += 1
            self.dirty = True
        self.status = "working"
        if self.progress < recipe.duration_ticks:
            return
        after = deepcopy(items)
        for slot, (_name, count) in enumerate(recipe.inputs):
            after[slot]["count"] -= count
            if not after[slot]["count"]:
                after[slot] = None
        after[-1] = plain_item(recipe.output, item_count(items[-1]) + recipe.count)
        if self._commit_slots(items, after, {"progress": 0, "recipe": ""}):
            self.status = "complete"

    def _generate(self):
        # 每刻补满给网络的额度，与网络有没有电无关：断网也能烧，缓存满了才停。
        self.budget = GENERATOR_RATE
        if self.stored + GENERATOR_RATE > CAPACITY:
            self.status = "buffer_full"
            return
        if not self.burn:
            items = self._items()
            if not fuel_item(items[0]):
                self._wait("waiting_fuel")
                return
            after = deepcopy(items)
            after[0]["count"] -= 1
            if not after[0]["count"]:
                after[0] = None
            if not self._commit_slots(items, after, {"burn": FUEL_TICKS}):
                return
        self.burn -= 1
        self.stored += GENERATOR_RATE
        self.dirty = True
        self.status = "generating"
