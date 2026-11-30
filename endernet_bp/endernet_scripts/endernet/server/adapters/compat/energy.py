# coding=utf-8
"""网络供能的整笔结算：先取发电机的 EN（本模组自己的缓存），不够再取能源接入口经 radium
收进来的 FE（2 FE = 1 EN）。凑不齐整笔就一分不取，发电机取走的原样还回去。"""

from ....common.definitions import ENERGY_INPUT_ID, FE_PER_EN, ENERGY_INPUT_CAPACITY_FE
from ....common.identity import NodeKey
from ....common.materials import GENERATOR_ID
from ....common.resources.key import _INT_TYPES
from ...devices import EnergyPort
from .fluids import get_transfer_api


BALANCE_FIELD = "endernet_energy_fe"


def _no_generator(key):
    return None


class InputBuffer(EnergyPort):
    def __init__(self, api, entity):
        # type: (object, object) -> None
        self.entity = entity
        self.alive = True
        amount = entity[BALANCE_FIELD]
        if amount is None:
            amount = 0
        if isinstance(amount, bool) or not isinstance(amount, _INT_TYPES) or not 0 <= amount <= ENERGY_INPUT_CAPACITY_FE:
            raise ValueError("invalid saved FE balance")
        self.storage = api.create_energy_storage(
            ENERGY_INPUT_CAPACITY_FE, amount=amount, persist=self.save, owner=self)
        self.input = api.energy_view(self.storage, can_extract=False, valid=self.valid)

    def valid(self):
        return self.alive

    def save(self):
        if not self.alive:
            return
        amount = int(self.storage.get_amount())
        self.entity[BALANCE_FIELD] = amount
        if self.entity[BALANCE_FIELD] != amount:
            raise IOError("could not persist energy input balance")

    def balance(self):
        """Available EN and retained FE, from the same committed Cell."""
        return divmod(self.storage.get_amount(), FE_PER_EN)


class EnergyInputs(object):
    def __init__(self, world, api_getter=get_transfer_api, generator_loader=_no_generator):
        self.world = world
        self.api_getter = api_getter
        self.api = None
        self.buffers = {}
        self.generators = {}
        self.generator_loader = generator_loader
        self.provider = self._provide
        self.error = ""

    def discover(self):
        if self.api is not None:
            return
        try:
            api = self.api_getter()
            if getattr(api, "API_VERSION", ())[:1] != (1,):
                return
            api.register_provider(api.ENERGY, ENERGY_INPUT_ID, self.provider)
            self.api = api
            self.error = ""
        except Exception as exc:
            self.error = str(exc)

    def load(self, key, device_id=ENERGY_INPUT_ID):
        if device_id != GENERATOR_ID and self.api is None:
            return None
        if device_id == GENERATOR_ID:
            machine = self.generator_loader(key)
            if machine is not None and machine.device_id == GENERATOR_ID and machine.valid():
                self.generators[key] = machine
                return machine
            self.generators.pop(key, None)
            return None
        buffer = self.buffers.get(key)
        if buffer is None:
            entity = self.world.energy_block_entity(key)
            if entity is not None:
                try:
                    buffer = InputBuffer(self.api, entity)
                except ValueError as exc:
                    self.error = str(exc)
                    return None
                self.buffers[key] = buffer
        return buffer

    def _provide(self, dimension, pos, face):
        key = NodeKey.from_tuple(dimension, pos)
        buffer = self.load(key)
        return buffer.input if buffer is not None else None

    def unload(self, key):
        # ProductionService owns generator lifetime and saved fuel/progress.
        self.generators.pop(key, None)
        buffer = self.buffers.pop(key, None)
        if buffer is not None:
            buffer.alive = False
            if self.api is not None:
                self.api.invalidate()

    def unload_chunk(self, chunk_key):
        for key in set(self.buffers) | set(self.generators):
            if key.chunk_key() == chunk_key:
                self.unload(key)

    def close(self):
        if self.api is not None:
            self.api.flush()
            self.api.unregister_provider(self.api.ENERGY, ENERGY_INPUT_ID, self.provider)
            for buffer in self.buffers.values():
                buffer.alive = False
            self.buffers.clear()
            self.generators.clear()
            self.api = None

    def stored_en(self, keys):
        """这些接入口与发电机里存着的 EN 合计（只读）。"""
        total = 0
        for key in keys:
            generator = self.generators.get(key)
            if generator is not None:
                total += generator.stored
                continue
            buffer = self.buffers.get(key)
            if buffer is not None:
                total += buffer.balance()[0]
        return total

    def buffered_fe(self, key):
        """一台接入口缓存的 FE；没加载或没有外部能源接口时为 None。"""
        buffer = self.buffers.get(key)
        return int(buffer.storage.get_amount()) if buffer is not None else None

    def spend(self, keys, demand):
        """整笔结算这一刻的缺口，返回 `{位置: EN}`；凑不齐返回 `{}`、什么都不取。"""
        if not demand:
            return {}
        paid = {}
        remaining = demand
        for key in keys:
            generator = self.generators.get(key)
            if generator is None or not generator.valid() or not remaining:
                continue
            amount = generator.take(remaining)
            if amount:
                paid[key] = amount
                remaining -= amount
        if remaining and self.api is not None:
            remaining = self._spend_buffers(keys, remaining, paid)
        if remaining:
            for key, amount in list(paid.items()):
                generator = self.generators.get(key)
                if generator is not None:
                    generator.refund(amount)
            return {}
        return paid

    def _spend_buffers(self, keys, remaining, paid):
        """从接入口的 FE 缓存里取，一个 radium 事务里取齐才提交。返回还差多少。"""
        taken = {}
        try:
            with self.api.open_transaction() as tx:
                left = remaining
                for key in keys:
                    buffer = self.buffers.get(key)
                    if buffer is None or not left:
                        continue
                    amount = min(left, buffer.storage.get_amount(tx) // FE_PER_EN)
                    if amount:
                        if buffer.storage.extract(amount * FE_PER_EN, tx) != amount * FE_PER_EN:
                            return remaining
                        taken[key] = amount
                        left -= amount
                if left:
                    return remaining
                tx.commit()
        except self.api.TransactionError as exc:
            self.error = str(exc)
            return remaining
        paid.update(taken)
        return 0
