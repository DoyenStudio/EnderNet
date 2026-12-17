# coding=utf-8
"""只在终端桶操作中把物品槽视为一个不可拆分的 1000 mB 端点。"""

from ....common.channels.fluid_catalog import BUCKET_MB, EMPTY_BUCKET, BucketCatalog
from ....common.protocol import (
    BlockReason, CommandResult, ORIGIN_EXTERNAL, ORIGIN_INTERNAL, Reason,
    TransferReceipt, TransferRequest, TransferStatus,
)
from ....common.resources import ResourceKey, item_dict_from_key
from ...storage.transfer import NetworkEndpoint, TransferEndpoint, receipt_result
from .template import INTEGER_TYPES

_EMPTY = ResourceKey.item(EMPTY_BUCKET)
_VANILLA = BucketCatalog()


class _BucketNetwork(NetworkEndpoint):
    """只批准整桶。实际少收时先冲销，避免把部分提交算成外部回流。"""

    def __init__(self, network, borrow, draining):
        # type: (NetworkEndpoint, bool, bool) -> None
        NetworkEndpoint.__init__(self, network.storage, network.network_id)
        self.borrow = borrow
        self.draining = draining

    def probe_supply(self, key, count):
        # type: (ResourceKey, int) -> int
        if self.borrow:
            return count if self.storage.can_extract_pair(key, count, _EMPTY) else 0
        available = NetworkEndpoint.probe_supply(self, key, count)
        return count if available == count else 0

    def probe_space(self, key, count):
        space = NetworkEndpoint.probe_space(self, key, count)
        return BUCKET_MB if space == BUCKET_MB else 0

    def commit_insert(self, op_id, key, count, owner_id="", origin=None):
        receipt = NetworkEndpoint.commit_insert(self, op_id, key, count, owner_id, origin)
        if not self.draining or not 0 < receipt.moved < count or receipt.status == TransferStatus.UNCERTAIN:
            return receipt
        undo = self.commit_extract(op_id + ":reverse", key, receipt.moved, owner_id)
        if not undo.is_complete():
            return TransferReceipt(op_id, count, 0, TransferStatus.UNCERTAIN,
                                   Reason.CONTAINER_UNCERTAIN, key, self.holder_id())
        return TransferReceipt(op_id, count, 0, TransferStatus.REFUSED, Reason.NO_CAPACITY, key)


class _BucketEndpoint(TransferEndpoint):
    """预先固定来源和落点；写后读回确认，失败时逆序恢复已确认的改动。"""

    def __init__(self, owner, cursor, network):
        # type: (str, object, _BucketNetwork) -> None
        self.owner = owner
        self.cursor = cursor
        self.network = network
        self.changes = []

    def endpoint_id(self):
        return "bucket:%s" % self.owner

    def holder_id(self):
        return self.owner

    def can_read(self):
        return True

    def can_write(self):
        return True

    def probe_supply(self, key, count):
        return BUCKET_MB if count == BUCKET_MB else 0

    probe_space = probe_supply

    def replace(self, adapter, slot, before, after):
        self.changes.append((adapter, slot, before, after))

    def _write(self, adapter, slot, before, after):
        try:
            if not self.cursor.same_stack(adapter.read_slot(slot), before):
                return TransferStatus.REFUSED
            accepted = adapter.write_slot(slot, after)
            actual = adapter.read_slot(slot)
            if self.cursor.same_stack(actual, after):
                return TransferStatus.COMPLETE
            if accepted is False and self.cursor.same_stack(actual, before):
                return TransferStatus.REFUSED
        except Exception:
            pass
        return TransferStatus.UNCERTAIN

    def _apply(self, op_id, key, count, reverse=False):
        status = TransferStatus.REFUSED
        if count == BUCKET_MB:
            if self.network.borrow:
                taken = self.network.commit_extract(op_id + ":bucket", _EMPTY, 1, self.owner)
                if not taken.is_complete():
                    return TransferReceipt(op_id, count, 0, taken.status, taken.reason, key)
            done = []
            for adapter, slot, old, new in self.changes:
                before, after = (new, old) if reverse else (old, new)
                status = self._write(adapter, slot, before, after)
                if status != TransferStatus.COMPLETE:
                    break
                done.append((adapter, slot, after, before))
            if status == TransferStatus.REFUSED:
                for change in reversed(done):
                    if self._write(*change) != TransferStatus.COMPLETE:
                        status = TransferStatus.UNCERTAIN
                if self.network.borrow:
                    returned = self.network.commit_insert(op_id + ":return", _EMPTY, 1, self.owner)
                    if not returned.is_complete():
                        status = TransferStatus.UNCERTAIN
        moved = count if status == TransferStatus.COMPLETE else 0
        return TransferReceipt(op_id, count, moved, status,
                               "" if moved else Reason.CONTAINER_REFUSED, key, self.owner)

    def commit_extract(self, op_id, key, count, owner_id=""):
        return self._apply(op_id, key, count)

    def commit_insert(self, op_id, key, count, owner_id="", origin=None):
        # 倒液被网络拒绝时，协调器用反向写入恢复满桶。
        return self._apply(op_id, key, count, reverse=self.network.draining)


def transfer_bucket(storage, command, payload, bag):
    # type: (object, object, dict, object) -> CommandResult
    def reject(code, text):
        return CommandResult.rejected(command.request_id, [BlockReason(code, text)])

    owner = command.source.player_id
    cursor = storage.inventories.cursor_of(owner)
    if cursor is None:
        return reject(Reason.NO_ADAPTER, "无法读取持物")
    hand = cursor.snapshot(bag.adapter)
    if cursor.primitives.cursor_record(owner).get("pending"):
        return reject(Reason.CONTAINER_UNCERTAIN, "持物状态未确认")
    options = payload.get("config") or {}
    if not isinstance(options, dict):
        return reject(Reason.BAD_PARAMETER, "无效的桶操作")
    mode = options.get("gesture")
    area = payload.get("target")
    if mode not in ("fill", "drain") or area not in ("bag", "cursor", "quick"):
        return reject(Reason.BAD_PARAMETER, "无效的桶操作")
    if area == "bag":
        slot = payload.get("slot")
        if hand["key"] or isinstance(slot, bool) or not isinstance(slot, INTEGER_TYPES) or not 0 <= slot < 36:
            return reject(Reason.BAD_PARAMETER, "背包槽无效")
        view = bag.slot_view(slot)
        if view["version"] != payload.get("slot_version") or view["canonical"] != options.get("fingerprint"):
            return reject(Reason.SLOT_CHANGED, "背包槽已变化")
        adapter = bag.adapter
    else:
        if hand["revision"] != options.get("revision"):
            return reject(Reason.STALE_VERSION, "持物已变化")
        adapter, slot, view = cursor, 0, hand

    held = ResourceKey.from_dict(view["key"]) if view["key"] else None
    catalog = storage.bucket_catalog() if storage.bucket_catalog else _VANILLA
    draining = mode == "drain"
    if draining:
        name = catalog.by_item.get(held.name) if held else None
        if not name or held != ResourceKey.item(held.name):
            return reject(Reason.UNSUPPORTED, "该容器不能倒液")
        fluid, result = ResourceKey.fluid(name), _EMPTY
    else:
        fluid = ResourceKey.from_dict(payload["key"])
        filled = catalog.by_fluid.get(fluid.name)
        if not filled or fluid != ResourceKey.fluid(fluid.name) or held not in (None, _EMPTY):
            return reject(Reason.UNSUPPORTED, "此流体或容器不支持装桶")
        result = ResourceKey.item(filled)

    network = _BucketNetwork(storage.network_endpoint(), held is None, draining)
    endpoint = _BucketEndpoint(owner, cursor, network)
    before = item_dict_from_key(held, view["count"]) if held else None
    after = item_dict_from_key(result, 1)
    if view["count"] > 1 or (area == "quick" and held is None):
        dest = next((i for i in range(36) if not bag.slot_view(i)["count"]), None)
        if dest is None:
            return reject(Reason.NO_CAPACITY, "背包已满")
        if held:
            endpoint.replace(adapter, slot, before, item_dict_from_key(held, view["count"] - 1))
        endpoint.replace(bag.adapter, dest, None, after)
    else:
        endpoint.replace(adapter, slot, before, after)

    source, target = (endpoint, network) if draining else (network, endpoint)
    request = TransferRequest(command.scoped_request_id(), source.endpoint_id(), target.endpoint_id(),
                              fluid, BUCKET_MB, command.topology_version, owner_id=owner,
                              origin=ORIGIN_EXTERNAL if draining else ORIGIN_INTERNAL)
    receipt = storage.transfer().commit(request, source, target)
    if receipt.status == TransferStatus.REFUSED:
        if receipt.reason == Reason.INSUFFICIENT_STOCK:
            return reject(receipt.reason, "请检查空桶、可用流体和读取额度")
        if receipt.reason == Reason.NO_CAPACITY:
            return reject(receipt.reason, "网络容量或写入额度不足一桶")
    response = receipt_result(command.request_id, receipt, "bucket_transfer")
    if response.payload is not None:
        response.payload["cursor"] = cursor.snapshot()
    return response
