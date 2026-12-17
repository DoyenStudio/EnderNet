# coding=utf-8
"""Bridge radium's public fluid transactions to integer-mB container receipts.

Only this boundary discovers the engine component. No machine implementation or
radium script package is imported. A query proxy lives for one operation only.
"""

import math
import random

from ....common.definitions import (
    PASSIVE_FLUID_PORT_ID,
    PASSIVE_FLUID_PORT_SLOT_COUNT,
    PASSIVE_FLUID_SLOT_CAPACITY_MB,
    TEMPLATE_FLUID_RETURN_CAPACITY_MB,
    TEMPLATE_PORT_ID,
)
from ....common.identity import NodeKey, node_key_text
from ....common.protocol import ContainerCapabilities, Reason, TransferReceipt, TransferStatus
from ....common.resources.key import ResourceKey, _INT_TYPES, _TEXT_TYPES, _require_count
from ...persistence.repository import MemoryRepository, Record
from ..containers import ContainerAdapter, ContainerEntry


# Largest consecutive integer exactly representable by the public float API.
# Also bounds the supply hint for explicit creative infinite sources.
MAX_FLUID_COUNT = 2 ** 53 - 1
TEMPLATE_FLUID_RETURN_FIELD = "endernet_template_fluid_return"
_TANK_ID = "endernet_template_fluid_return_id"
_RECOVERY_KIND = "template_fluid_return"
PASSIVE_FLUID_IO_FIELD = "endernet_passive_fluid_tanks"
_PASSIVE_TANK_ID = "endernet_passive_fluid_tanks_id"
_PASSIVE_RECOVERY_KIND = "passive_fluid_io"
_VALID_FACES = frozenset((0, 1, 2, 3, 4, 5))


def get_transfer_api():
    # type: () -> object
    from mod.server.extraServerApi import GetComponent, GetLevelId
    return GetComponent(GetLevelId(), "radium", "transfer")


def compatible_api(api):
    # type: (object) -> bool
    version = tuple(getattr(api, "API_VERSION", ()))
    return bool(version and version[0] == 1 and version >= (1, 1, 0))


def resource_key_of(api, resource):
    # type: (object, object) -> ResourceKey
    return ResourceKey.fluid(api.get_fluid_id(resource),
                             user_data=api.get_fluid_properties(resource) or None)


def public_resource(api, key):
    # type: (object, ResourceKey) -> object
    if not key.is_fluid():
        return None
    resource = api.fluid_resource(key.name, key.raw_identity.get("user_data"))
    # radium canonicalizes {} to no properties. EnderNet distinguishes them;
    # reject any lossy identity conversion, including negative-zero properties.
    return resource if resource_key_of(api, resource) == key else None


class _FluidHandlerAdapter(ContainerAdapter):
    """Bridge a radium fluid handler to integer-mB ContainerAdapter receipts.

    Override the base delta check: creative sources and voiding receivers have
    legitimate transfers without a storage delta. radium's committed actual
    amount is authoritative. The EnderNet coordinator still owns transit stock,
    returns and uncertain receipts across network/external operations.
    """

    adapter_id = "radium_fluid"

    def __init__(self):
        # type: () -> None
        self.valid = True
        self.last_error = ""

    def _resolve(self):
        raise NotImplementedError

    def is_valid(self):
        try:
            return self._resolve()[1] is not None
        except Exception as exc:
            self.last_error = str(exc)
            return False

    def capabilities(self):
        return ContainerCapabilities(can_read=True, can_insert=True,
                                     can_simulate=True, supports_partial=True,
                                     is_atomic=True, notify_token=None,
                                     note="radium >= 1.1; integer mB; side-specific")

    def _operate(self, api, handler, resource, count, extracting, simulate=False, slot=None):
        """Abort fractional attempts before retrying a whole-mB amount once."""
        candidate = min(count, MAX_FLUID_COUNT)
        method = handler.extract if extracting else handler.insert
        committing = False
        try:
            for unused in range(2):
                if candidate <= 0:
                    return 0
                with api.open_transaction() as tx:
                    actual = method(resource, candidate, tx, slot=slot)
                    if (isinstance(actual, bool)
                            or not isinstance(actual, _INT_TYPES + (float,))
                            or math.isnan(actual) or math.isinf(actual)
                            or actual < 0 or actual > candidate):
                        raise ValueError("Invalid radium transfer amount: %r" % (actual,))
                    whole = int(actual)
                    if actual == whole:
                        if whole and not simulate:
                            committing = True
                            tx.commit()
                        return whole
                    # No commit: the fractional change is discarded on exit.
                    candidate = whole
            return 0
        except api.TransactionError as exc:
            # RecoveryError (radium >= 1.3) indicates unconfirmed native recovery;
            # halt scheduling on this endpoint instead of retrying as no-capacity.
            self.last_error = str(exc)
            recovery_error = getattr(api, "RecoveryError", None)
            if recovery_error is not None and isinstance(exc, recovery_error):
                return TransferStatus.UNCERTAIN
            return 0
        except Exception as exc:
            self.last_error = str(exc)
            # An unexpected failure after entering commit must not be replayed.
            return TransferStatus.UNCERTAIN if committing else 0

    def entries(self):
        # type: () -> list
        try:
            api, handler = self._resolve()
            if handler is None:
                return []
            entries = []
            for slot in handler.get_slots():
                resource = handler.get_resource(slot)
                if resource is None:
                    continue
                amount = handler.get_amount(slot)
                if amount <= 0 or math.isnan(amount):
                    continue
                count = int(min(amount, MAX_FLUID_COUNT))
                # Visible input-only tanks must not starve a later output tank.
                available = self._operate(api, handler, resource, count, True,
                                          simulate=True, slot=slot)
                if isinstance(available, _INT_TYPES) and available > 0:
                    entries.append((slot, ContainerEntry(resource_key_of(api, resource), available)))
            return entries
        except Exception as exc:
            self.last_error = str(exc)
            return []

    def _count_of(self, resource_key):
        return min(MAX_FLUID_COUNT, sum(entry.count for _, entry in self.entries()
                                       if entry.resource_key == resource_key))

    def can_accept(self, resource_key, count):
        _require_count(count, "fluid mB")
        try:
            api, handler = self._resolve()
            if handler is None:
                return 0
            resource = public_resource(api, resource_key)
            if resource is None:
                return 0
            accepted = self._operate(api, handler, resource, count, False, simulate=True)
            return accepted if isinstance(accepted, _INT_TYPES) else 0
        except Exception as exc:
            self.last_error = str(exc)
            return 0

    def _transfer(self, op_id, resource_key, count, extracting, slot=None):
        _require_count(count, "fluid mB")
        moved = 0
        reason = Reason.INSUFFICIENT_STOCK if extracting else Reason.CONTAINER_REFUSED
        try:
            api, handler = self._resolve()
            if handler is None:
                reason = Reason.NO_ADAPTER
            else:
                resource = public_resource(api, resource_key)
                if resource is not None:
                    moved = self._operate(api, handler, resource, count, extracting, slot=slot)
        except Exception as exc:
            self.last_error = str(exc)
        if moved == TransferStatus.UNCERTAIN:
            return TransferReceipt(op_id, count, 0, TransferStatus.UNCERTAIN,
                                   Reason.CONTAINER_UNCERTAIN, resource_key)
        if moved == count:
            status, reason = TransferStatus.COMPLETE, ""
        elif moved:
            status, reason = TransferStatus.PARTIAL, Reason.CONTAINER_PARTIAL
        else:
            status = TransferStatus.REFUSED
        return TransferReceipt(op_id, count, moved, status, reason, resource_key)

    def insert(self, op_id, resource_key, count):
        return self._transfer(op_id, resource_key, count, False)

    def extract(self, op_id, resource_key, count):
        return self._transfer(op_id, resource_key, count, True)


class RadiumFluidContainer(_FluidHandlerAdapter):
    """A side-specific public port. Each write is one root transaction."""

    adapter_id = "radium_fluid"

    def __init__(self, api_getter, node_key, face):
        # type: (object, object, int) -> None
        _FluidHandlerAdapter.__init__(self)
        self.api_getter = api_getter
        self.node_key = node_key
        self.face = face

    def _resolve(self):
        if not self.valid:
            return None, None
        api = self.api_getter()
        if not compatible_api(api):
            return None, None
        handler = api.query(api.FLUID, self.node_key.dimension,
                            self.node_key.as_tuple(), face=self.face)
        return api, handler


class RadiumFluidProvider(object):
    """Cache addresses, never public query proxies or a missing component."""

    def __init__(self, api_getter=None):
        self.api_getter = api_getter if api_getter is not None else get_transfer_api
        self._cache = {}
        self.stats = {"probes": 0, "misses": 0, "invalidations": 0}

    def container_at(self, node_key, face):
        key = (node_key.as_key(), face)
        self.stats["probes"] += 1
        adapter = self._cache.get(key)
        if adapter is None:
            adapter = RadiumFluidContainer(self.api_getter, node_key, face)
        if not adapter.is_valid():
            self.stats["misses"] += 1
            return None
        self._cache[key] = adapter
        return adapter

    def invalidate(self, node_key):
        found = False
        for key in list(self._cache):
            if key[0] == node_key.as_key():
                self._cache.pop(key).invalidate()
                self.stats["invalidations"] += 1
                found = True
        return found

    def invalidate_all(self):
        count = len(self._cache)
        for adapter in self._cache.values():
            adapter.invalidate()
        self._cache.clear()
        self.stats["invalidations"] += count
        return count

    def diagnostics(self):
        report = dict(self.stats, cached=len(self._cache))
        try:
            api = self.api_getter()
            report["available"] = compatible_api(api)
            report["api_version"] = list(getattr(api, "API_VERSION", ()))
        except Exception as exc:
            report["available"] = False
            report["error"] = str(exc)
        return report


class _WholeMillibucketFluidView(object):
    """Multi-slot integer-mB external view enforcing underlying fluid_view slot permissions."""

    def __init__(self, view):
        self.view = view

    def __getattr__(self, name):
        return getattr(self.view, name)

    def insert(self, fluid_id, amount, tx, slot=None):
        if isinstance(amount, bool) or not isinstance(amount, _INT_TYPES + (float,)):
            raise TypeError("fluid amount must be numeric")
        if amount < 0 or math.isinf(amount) or math.isnan(amount):
            raise ValueError("fluid amount must be finite and non-negative")
        targets = [slot] if slot is not None else list(self.view.get_slots())
        moved = 0.0
        for current in targets:
            remaining = amount - moved
            if remaining <= 0:
                break
            if not self.view.is_valid(current, fluid_id):
                continue
            stored = self.view.get_amount(current, tx)
            complement = math.ceil(stored) - stored
            room = max(0.0, self.view.get_capacity(current) - stored)
            limit = min(remaining, room)
            accepted = 0 if limit < complement else complement + math.floor(limit - complement)
            if accepted > limit:
                accepted -= 1
            if accepted <= 0:
                continue
            moved += self.view.insert(fluid_id, accepted, tx, slot=current)
        return moved

    def extract(self, fluid_id, amount, tx, slot=None):
        if isinstance(amount, bool) or not isinstance(amount, _INT_TYPES + (float,)):
            raise TypeError("fluid amount must be numeric")
        if amount < 0 or math.isinf(amount) or math.isnan(amount):
            raise ValueError("fluid amount must be finite and non-negative")
        whole = math.floor(amount)
        if whole <= 0:
            return 0
        return self.view.extract(fluid_id, whole, tx, slot=slot)


class PassiveFluidInterfaceTank(object):
    """Four 2000 mB fluid slots on endernet:bus_fluid_io.

    Unconfigured slots are external input-only; configured slots are external output-only.
    """

    def __init__(self, api, entity, node_key,
                 slot_count=PASSIVE_FLUID_PORT_SLOT_COUNT.value,
                 capacity=PASSIVE_FLUID_SLOT_CAPACITY_MB.value,
                 supply_slots=(), on_changed=None, saved=None):
        # type: (object, object, object, int, int, object, object, object) -> None
        self.api = api
        self.entity = entity
        self.node_key = node_key
        self.slot_count = int(slot_count)
        self.slots = tuple(range(self.slot_count))
        self.capacity = int(capacity)
        self.on_changed = on_changed
        self.alive = True
        self.unsaved = None
        self.supply_slots = frozenset(
            int(slot) for slot in (supply_slots or ()) if 0 <= int(slot) < self.slot_count
        )
        self.input_slots = tuple(slot for slot in self.slots if slot not in self.supply_slots)
        self.output_slots = tuple(slot for slot in self.slots if slot in self.supply_slots)
        capacities = dict((slot, self.capacity) for slot in self.slots)
        self.storage = api.create_fluid_storage(
            capacities,
            saved=entity[PASSIVE_FLUID_IO_FIELD] if saved is None else saved,
            persist=self.save,
            changed=self._on_changed,
            owner=self,
        )
        self.storage.valid = self.valid
        cells = getattr(self.storage, "cells", None)
        if isinstance(cells, dict):
            for cell in cells.values():
                cell.valid = self.valid
        elif cells is not None:
            for cell in cells:
                cell.valid = self.valid
        self.external_view = self._build_external_view()

    def _build_external_view(self):
        return _WholeMillibucketFluidView(
            self.api.fluid_view(
                self.storage,
                self.slots,
                input_slots=self.input_slots,
                output_slots=self.output_slots,
                valid=self.valid,
            )
        )

    def set_supply_slots(self, supply_slots):
        # type: (object) -> bool
        normalized = frozenset(
            int(slot) for slot in (supply_slots or ()) if 0 <= int(slot) < self.slot_count
        )
        if normalized == self.supply_slots:
            return False
        self.supply_slots = normalized
        self.input_slots = tuple(slot for slot in self.slots if slot not in self.supply_slots)
        self.output_slots = tuple(slot for slot in self.slots if slot in self.supply_slots)
        self.external_view = self._build_external_view()
        return True

    def valid(self):
        return self.alive

    def save(self):
        if not self.alive:
            return
        snapshot = self.api.save_fluid(self.storage)
        self.unsaved = snapshot
        self.entity[PASSIVE_FLUID_IO_FIELD] = snapshot
        if self.entity[PASSIVE_FLUID_IO_FIELD] != snapshot:
            raise IOError("could not persist passive fluid interface tanks")
        self.unsaved = None

    def _on_changed(self, changes):
        if not self.alive or self.on_changed is None:
            return
        for item in changes or ():
            if len(item) < 3:
                continue
            slot, before, after = item[0], item[1], item[2]
            old_amount = before[1] if isinstance(before, tuple) and len(before) >= 2 else 0.0
            new_amount = after[1] if isinstance(after, tuple) and len(after) >= 2 else 0.0
            if ((slot in self.input_slots and new_amount > old_amount)
                    or (slot in self.output_slots and new_amount < old_amount)):
                self.on_changed(self.node_key)
                return


class PassiveFluidTankAdapter(_FluidHandlerAdapter):
    """Internal per-slot integer-mB view over endernet:bus_fluid_io's 4 fluid slots."""

    adapter_id = "passive_fluid_io"

    def __init__(self, interfaces, node_key):
        # type: (object, object) -> None
        _FluidHandlerAdapter.__init__(self)
        self.interfaces = interfaces
        self.node_key = node_key

    def capabilities(self):
        return ContainerCapabilities(
            can_read=True,
            can_insert=True,
            can_simulate=True,
            supports_partial=True,
            is_atomic=True,
            notify_token=None,
            note="radium >= 1.1; 4x2000 mB passive fluid interface tanks",
        )

    def _resolve(self):
        if not self.valid:
            return None, None
        api = self.interfaces.api
        if not compatible_api(api):
            return None, None
        tank = self.interfaces.load(self.node_key)
        if tank is None or not tank.valid():
            return None, None
        return api, tank.storage

    def slot_count(self):
        # type: () -> int
        return self.interfaces.slot_count

    def slot_view(self, slot):
        # type: (int) -> dict
        slot = int(slot)
        empty = {
            "slot": slot,
            "key": None,
            "count": 0,
            "capacity": self.interfaces.capacity,
        }
        try:
            api, handler = self._resolve()
            if handler is None:
                return empty
            capacity = int(handler.get_capacity(slot))
            resource = handler.get_resource(slot)
            amount = handler.get_amount(slot)
            if resource is None or amount <= 0 or math.isnan(amount):
                return {"slot": slot, "key": None, "count": 0, "capacity": capacity}
            return {
                "slot": slot,
                "key": resource_key_of(api, resource),
                "count": int(min(amount, MAX_FLUID_COUNT)),
                "capacity": capacity,
            }
        except Exception as exc:
            self.last_error = str(exc)
            return empty

    def all_slot_views(self):
        # type: () -> list
        views = []
        for slot in range(self.interfaces.slot_count):
            view = self.slot_view(slot)
            key = view["key"]
            views.append({
                "slot": slot,
                "fluid_id": key.name if key is not None else "",
                "amount": int(view["count"]),
                "capacity": int(view["capacity"]),
            })
        return views

    def can_accept_slot(self, slot, resource_key, count):
        # type: (int, ResourceKey, int) -> int
        _require_count(count, "fluid mB")
        try:
            api, handler = self._resolve()
            if handler is None:
                return 0
            resource = public_resource(api, resource_key)
            if resource is None:
                return 0
            accepted = self._operate(
                api, handler, resource, count, False, simulate=True, slot=int(slot)
            )
            return accepted if isinstance(accepted, _INT_TYPES) else 0
        except Exception as exc:
            self.last_error = str(exc)
            return 0

    def can_extract_slot(self, slot, resource_key, count):
        # type: (int, ResourceKey, int) -> int
        _require_count(count, "fluid mB")
        try:
            api, handler = self._resolve()
            if handler is None:
                return 0
            resource = public_resource(api, resource_key)
            if resource is None:
                return 0
            available = self._operate(
                api, handler, resource, count, True, simulate=True, slot=int(slot)
            )
            return available if isinstance(available, _INT_TYPES) else 0
        except Exception as exc:
            self.last_error = str(exc)
            return 0

    def insert_slot(self, op_id, slot, resource_key, count):
        # type: (str, int, ResourceKey, int) -> TransferReceipt
        return self._transfer(op_id, resource_key, count, False, slot=int(slot))

    def extract_slot(self, op_id, slot, resource_key, count):
        # type: (str, int, ResourceKey, int) -> TransferReceipt
        return self._transfer(op_id, resource_key, count, True, slot=int(slot))


class PassiveFluidExternalAdapter(_FluidHandlerAdapter):
    """External permission-enforced view over endernet:bus_fluid_io for PortFluidPort."""

    adapter_id = "passive_fluid_io_external"

    def __init__(self, interfaces, node_key):
        # type: (object, object) -> None
        _FluidHandlerAdapter.__init__(self)
        self.interfaces = interfaces
        self.node_key = node_key

    def _resolve(self):
        if not self.valid:
            return None, None
        api = self.interfaces.api
        if not compatible_api(api):
            return None, None
        tank = self.interfaces.load(self.node_key)
        if tank is None or not tank.valid():
            return None, None
        return api, tank.external_view


class PassiveFluidInterfaces(object):
    """Manage 4x2000 mB radium fluid tanks for loaded endernet:bus_fluid_io blocks."""

    def __init__(self, world, api_getter=get_transfer_api,
                 slot_count=PASSIVE_FLUID_PORT_SLOT_COUNT.value,
                 capacity=PASSIVE_FLUID_SLOT_CAPACITY_MB.value,
                 on_changed=None, supply_slots_of=None, repository=None):
        # type: (object, object, int, int, object, object, object) -> None
        self.world = world
        self.api_getter = api_getter
        self.slot_count = int(slot_count)
        self.capacity = int(capacity)
        self.on_changed = on_changed
        self.supply_slots_of = supply_slots_of
        self.api = None
        self.tanks = {}
        self._adapters = {}
        self._external_adapters = {}
        self.provider = self._provide
        self.error = ""
        self.repository = repository if repository is not None else MemoryRepository()
        self.pending = {}

    def discover(self):
        # type: () -> bool
        if self.api is not None:
            self._retry_pending()
            return True
        try:
            api = self.api_getter()
            if not compatible_api(api):
                return False
            api.register_provider(api.FLUID, PASSIVE_FLUID_PORT_ID, self.provider)
            self.api = api
            self.error = ""
            return True
        except Exception as exc:
            self.error = str(exc)
            return False

    def _in_transaction(self):
        # type: () -> bool
        if self.api is None:
            return False
        manager = getattr(self.api, "manager", None)
        if manager is not None and getattr(manager, "current", None) is not None:
            return True
        return getattr(self.api, "current", None) is not None

    def _supply_slots_for(self, key):
        # type: (object) -> tuple
        if self.supply_slots_of is None:
            return ()
        try:
            slots = self.supply_slots_of(key)
        except Exception:
            return ()
        return tuple(slots or ())

    def load(self, key):
        # type: (object) -> object
        if self.api is None:
            return None
        tank = self.tanks.get(key)
        if tank is not None and tank.valid():
            return tank
        if self._in_transaction():
            return None
        entity = self.world.passive_fluid_block_entity(key)
        if entity is None:
            return None
        try:
            position = node_key_text(key)
            token = entity[_PASSIVE_TANK_ID]
            if token is None:
                token = "%032x" % random.getrandbits(128)
                entity[_PASSIVE_TANK_ID] = token
                if entity[_PASSIVE_TANK_ID] != token:
                    raise IOError("could not persist passive fluid tank identity")
            if not isinstance(token, _TEXT_TYPES) or len(token) != 32:
                raise ValueError("invalid passive fluid tank identity")
            self._commit_pending(position)
            record = self.repository.load(_PASSIVE_RECOVERY_KIND, position)
            if record is not None and record.read_only:
                raise ValueError("unsupported passive fluid recovery record")
            recovering = record is not None and record.owner_id == token
            saved = record.payload["snapshot"] if recovering else entity[PASSIVE_FLUID_IO_FIELD]
            if recovering and not isinstance(saved, dict):
                raise ValueError("invalid passive fluid recovery snapshot")
            tank = PassiveFluidInterfaceTank(
                self.api,
                entity,
                key,
                slot_count=self.slot_count,
                capacity=self.capacity,
                supply_slots=self._supply_slots_for(key),
                on_changed=self.on_changed,
                saved=saved,
            )
            tank.token = token
            if recovering:
                tank.save()
            if record is not None:
                self.pending[position] = None
                self._commit_pending(position)
        except Exception as exc:
            self.error = str(exc)
            return None
        self.tanks[key] = tank
        return tank

    def sync_supply_slots(self, key, supply_slots):
        # type: (object, object) -> bool
        tank = self.tanks.get(key)
        if tank is None or not tank.valid():
            return False
        if tank.set_supply_slots(supply_slots):
            if self.api is not None:
                self.api.invalidate()
            return True
        return False

    def _provide(self, dimension, pos, face):
        if face is not None and face not in _VALID_FACES:
            return None
        key = NodeKey.from_tuple(dimension, pos)
        tank = self.tanks.get(key)
        if tank is None:
            tank = self.load(key)
        return tank.external_view if tank is not None and tank.valid() else None

    def container_at(self, node_key):
        # type: (object) -> object
        if self.api is None:
            return None
        key = node_key.as_key()
        adapter = self._adapters.get(key)
        if adapter is None:
            adapter = PassiveFluidTankAdapter(self, node_key)
        if not adapter.is_valid():
            return None
        self._adapters[key] = adapter
        return adapter

    def external_at(self, node_key):
        # type: (object) -> object
        if self.api is None:
            return None
        key = node_key.as_key()
        adapter = self._external_adapters.get(key)
        if adapter is None:
            adapter = PassiveFluidExternalAdapter(self, node_key)
        if not adapter.is_valid():
            return None
        self._external_adapters[key] = adapter
        return adapter

    def slot_views(self, node_key):
        # type: (object) -> list
        adapter = self.container_at(node_key)
        if adapter is not None:
            return adapter.all_slot_views()
        return [
            {
                "slot": slot,
                "fluid_id": "",
                "amount": 0,
                "capacity": self.capacity,
            }
            for slot in range(self.slot_count)
        ]

    def flush(self):
        # type: () -> None
        if self.api is not None:
            self.api.flush()
        self._retry_pending()

    def _commit_pending(self, position):
        if position not in self.pending:
            return
        record = self.pending[position]
        if record is None:
            self.repository.delete(_PASSIVE_RECOVERY_KIND, position)
        else:
            self.repository.write(record)
        self.repository.commit()
        del self.pending[position]

    def _retry_pending(self):
        for position in list(self.pending):
            try:
                self._commit_pending(position)
            except Exception as exc:
                self.error = str(exc)

    def _detach(self, key, preserve):
        tank = self.tanks.pop(key)
        tank.alive = False
        if preserve and tank.unsaved is not None:
            position = node_key_text(key)
            self.pending[position] = Record(
                _PASSIVE_RECOVERY_KIND, position, {"snapshot": tank.unsaved}, owner_id=tank.token
            )

    def unload(self, key, flush=False):
        # type: (object, bool) -> None
        tank = self.tanks.get(key)
        if tank is not None:
            if flush:
                self.api.flush()
            self._detach(key, flush)
            self.api.invalidate()
            self._retry_pending()
        raw_key = key.as_key()
        adapter = self._adapters.pop(raw_key, None)
        if adapter is not None:
            adapter.invalidate()
        ext = self._external_adapters.pop(raw_key, None)
        if ext is not None:
            ext.invalidate()

    def unload_chunk(self, chunk_key):
        # type: (object) -> None
        matching = [key for key in list(self.tanks) if key.chunk_key() == chunk_key]
        if matching:
            self.api.flush()
            for key in matching:
                self._detach(key, True)
            self.api.invalidate()
            self._retry_pending()
        for store in (self._adapters, self._external_adapters):
            for raw_key in list(store):
                node_key = NodeKey(*raw_key)
                if node_key.chunk_key() == chunk_key:
                    store.pop(raw_key).invalidate()

    def close(self):
        # type: () -> None
        if self.api is not None:
            self.api.flush()
            for key in list(self.tanks):
                self._detach(key, True)
            self._retry_pending()
            if self.pending:
                raise IOError("pending passive fluid recovery snapshots: %s" % self.error)
            self.api.unregister_provider(self.api.FLUID, PASSIVE_FLUID_PORT_ID, self.provider)
            self.api = None
        for store in (self._adapters, self._external_adapters):
            for adapter in store.values():
                adapter.invalidate()
            store.clear()

    def diagnostics(self):
        # type: () -> dict
        return {
            "ready": self.api is not None,
            "loaded_tanks": len(self.tanks),
            "pending_recovery_writes": len(self.pending),
            "slot_count": self.slot_count,
            "capacity_mb": self.capacity,
            "last_error": self.error,
        }


class _WholeMillibucketInput(object):
    """Keep the public view's slot guards and storage identity for pipe transactions."""

    def __init__(self, view):
        self.view = view

    def __getattr__(self, name):
        return getattr(self.view, name)

    def insert(self, fluid_id, amount, tx, slot=None):
        if isinstance(amount, bool) or not isinstance(amount, _INT_TYPES + (float,)):
            raise TypeError("fluid amount must be numeric")
        if amount < 0 or math.isinf(amount) or math.isnan(amount):
            raise ValueError("fluid amount must be finite and non-negative")
        stored = self.view.get_amount(0, tx)
        # A pre-upgrade tank may hold a fraction. Accept its exact complement
        # first; subsequent writes in this same transaction see the new balance.
        complement = math.ceil(stored) - stored
        room = self.view.get_capacity(0) - stored
        limit = min(amount, room)
        accepted = 0 if limit < complement else complement + math.floor(limit - complement)
        if accepted > limit:
            accepted -= 1
        return self.view.insert(fluid_id, max(0, accepted), tx, slot=slot)


class TemplateFluidReturnTank(object):
    """Headless 8000 mB fluid return buffer on endernet:bus_template_io."""

    def __init__(self, api, entity, node_key,
                 capacity=TEMPLATE_FLUID_RETURN_CAPACITY_MB.value,
                 on_received=None, saved=None):
        # type: (object, object, object, int, object, object) -> None
        self.api = api
        self.entity = entity
        self.node_key = node_key
        self.capacity = int(capacity)
        self.on_received = on_received
        self.alive = True
        self.unsaved = None
        self.storage = api.create_fluid_storage(
            {0: self.capacity},
            saved=entity[TEMPLATE_FLUID_RETURN_FIELD] if saved is None else saved,
            persist=self.save,
            changed=self._on_changed,
            owner=self,
        )
        self.storage.valid = self.valid
        cells = getattr(self.storage, "cells", None)
        if isinstance(cells, dict):
            for cell in cells.values():
                cell.valid = self.valid
        elif cells is not None:
            for cell in cells:
                cell.valid = self.valid
        self.input = _WholeMillibucketInput(api.fluid_view(
            self.storage, (0,), output_slots=(), valid=self.valid
        ))

    def valid(self):
        return self.alive

    def save(self):
        if not self.alive:
            return
        snapshot = self.api.save_fluid(self.storage)
        self.unsaved = snapshot
        self.entity[TEMPLATE_FLUID_RETURN_FIELD] = snapshot
        if self.entity[TEMPLATE_FLUID_RETURN_FIELD] != snapshot:
            raise IOError("could not persist template fluid return tank")
        self.unsaved = None

    def _on_changed(self, changes):
        if not self.alive or self.on_received is None:
            return
        for item in changes or ():
            if len(item) < 3:
                continue
            before, after = item[1], item[2]
            old_amount = before[1] if isinstance(before, tuple) and len(before) >= 2 else 0.0
            new_amount = after[1] if isinstance(after, tuple) and len(after) >= 2 else 0.0
            if new_amount > old_amount:
                self.on_received(self.node_key)
                return


class TemplateFluidTankAdapter(_FluidHandlerAdapter):
    """Internal integer-mB view over a template bus's 8000 mB return tank."""

    adapter_id = "template_fluid_return"

    def __init__(self, returns, node_key):
        # type: (object, object) -> None
        _FluidHandlerAdapter.__init__(self)
        self.returns = returns
        self.node_key = node_key

    def capabilities(self):
        return ContainerCapabilities(can_read=True, can_insert=True,
                                     can_simulate=True, supports_partial=True,
                                     is_atomic=True, notify_token=None,
                                     note="radium >= 1.1; 8000 mB template fluid return tank")

    def _resolve(self):
        if not self.valid:
            return None, None
        api = self.returns.api
        if not compatible_api(api):
            return None, None
        tank = self.returns.load(self.node_key)
        if tank is None or not tank.valid():
            return None, None
        return api, tank.storage


class TemplateFluidReturns(object):
    """Manage 8000 mB radium fluid return tanks for loaded endernet:bus_template_io blocks."""

    def __init__(self, world, api_getter=get_transfer_api,
                 capacity=TEMPLATE_FLUID_RETURN_CAPACITY_MB.value,
                 on_received=None, repository=None):
        # type: (object, object, int, object, object) -> None
        self.world = world
        self.api_getter = api_getter
        self.capacity = int(capacity)
        self.on_received = on_received
        self.api = None
        self.tanks = {}
        self._adapters = {}
        self.provider = self._provide
        self.error = ""
        self.repository = repository if repository is not None else MemoryRepository()
        self.pending = {}

    def discover(self):
        # type: () -> bool
        if self.api is not None:
            self._retry_pending()
            return True
        try:
            api = self.api_getter()
            if not compatible_api(api):
                return False
            api.register_provider(api.FLUID, TEMPLATE_PORT_ID, self.provider)
            self.api = api
            self.error = ""
            return True
        except Exception as exc:
            self.error = str(exc)
            return False

    def _in_transaction(self):
        # type: () -> bool
        if self.api is None:
            return False
        manager = getattr(self.api, "manager", None)
        if manager is not None and getattr(manager, "current", None) is not None:
            return True
        return getattr(self.api, "current", None) is not None

    def load(self, key):
        # type: (object) -> object
        if self.api is None:
            return None
        tank = self.tanks.get(key)
        if tank is not None and tank.valid():
            return tank
        if self._in_transaction():
            return None
        entity = self.world.template_block_entity(key)
        if entity is None:
            return None
        try:
            position = node_key_text(key)
            token = entity[_TANK_ID]
            if token is None:
                token = "%032x" % random.getrandbits(128)
                entity[_TANK_ID] = token
                if entity[_TANK_ID] != token:
                    raise IOError("could not persist template fluid tank identity")
            if not isinstance(token, _TEXT_TYPES) or len(token) != 32:
                raise ValueError("invalid template fluid tank identity")
            self._commit_pending(position)
            record = self.repository.load(_RECOVERY_KIND, position)
            if record is not None and record.read_only:
                raise ValueError("unsupported template fluid recovery record")
            recovering = record is not None and record.owner_id == token
            saved = record.payload["snapshot"] if recovering else entity[TEMPLATE_FLUID_RETURN_FIELD]
            if recovering and not isinstance(saved, dict):
                raise ValueError("invalid template fluid recovery snapshot")
            tank = TemplateFluidReturnTank(
                self.api, entity, key,
                capacity=self.capacity,
                on_received=self.on_received,
                saved=saved,
            )
            tank.token = token
            if recovering:
                tank.save()
            if record is not None:
                self.pending[position] = None
                self._commit_pending(position)
        except Exception as exc:
            self.error = str(exc)
            return None
        self.tanks[key] = tank
        return tank

    def _provide(self, dimension, pos, face):
        if face is not None and face not in _VALID_FACES:
            return None
        key = NodeKey.from_tuple(dimension, pos)
        tank = self.tanks.get(key)
        if tank is None:
            tank = self.load(key)
        return tank.input if tank is not None and tank.valid() else None

    def container_at(self, node_key):
        # type: (object) -> object
        if self.api is None:
            return None
        key = node_key.as_key()
        adapter = self._adapters.get(key)
        if adapter is None:
            adapter = TemplateFluidTankAdapter(self, node_key)
        if not adapter.is_valid():
            return None
        self._adapters[key] = adapter
        return adapter

    def flush(self):
        # type: () -> None
        if self.api is not None:
            self.api.flush()
        self._retry_pending()

    def _commit_pending(self, position):
        if position not in self.pending:
            return
        record = self.pending[position]
        if record is None:
            self.repository.delete(_RECOVERY_KIND, position)
        else:
            self.repository.write(record)
        self.repository.commit()
        del self.pending[position]

    def _retry_pending(self):
        for position in list(self.pending):
            try:
                self._commit_pending(position)
            except Exception as exc:
                self.error = str(exc)

    def _detach(self, key, preserve):
        tank = self.tanks.pop(key)
        tank.alive = False
        if preserve and tank.unsaved is not None:
            position = node_key_text(key)
            self.pending[position] = Record(
                _RECOVERY_KIND, position, {"snapshot": tank.unsaved}, owner_id=tank.token)

    def unload(self, key, flush=False):
        # type: (object, bool) -> None
        tank = self.tanks.get(key)
        if tank is not None:
            if flush:
                self.api.flush()
            self._detach(key, flush)
            self.api.invalidate()
            self._retry_pending()
        adapter = self._adapters.pop(key.as_key(), None)
        if adapter is not None:
            adapter.invalidate()

    def unload_chunk(self, chunk_key):
        # type: (object) -> None
        matching = [key for key in list(self.tanks) if key.chunk_key() == chunk_key]
        if matching:
            self.api.flush()
            for key in matching:
                self._detach(key, True)
            self.api.invalidate()
            self._retry_pending()
        for raw_key in list(self._adapters):
            node_key = NodeKey(*raw_key)
            if node_key.chunk_key() == chunk_key:
                self._adapters.pop(raw_key).invalidate()

    def close(self):
        # type: () -> None
        if self.api is not None:
            self.api.flush()
            for key in list(self.tanks):
                self._detach(key, True)
            self._retry_pending()
            if self.pending:
                raise IOError("pending template fluid recovery snapshots: %s" % self.error)
            self.api.unregister_provider(self.api.FLUID, TEMPLATE_PORT_ID, self.provider)
            self.api = None
        for adapter in self._adapters.values():
            adapter.invalidate()
        self._adapters.clear()

    def diagnostics(self):
        # type: () -> dict
        return {
            "ready": self.api is not None,
            "loaded_tanks": len(self.tanks),
            "pending_recovery_writes": len(self.pending),
            "capacity_mb": self.capacity,
            "last_error": self.error,
        }
