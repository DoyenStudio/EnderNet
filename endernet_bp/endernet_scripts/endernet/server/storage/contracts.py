# coding=utf-8
"""领域层统一容器契约。

定义 `ContainerEntry`、`UNCERTAIN` 与 `ContainerAdapter` 抽象基类，
使 `server/crafting/` 与 `server/storage/` 仅依赖领域契约，
而 `server/adapters/containers/` 单向依赖本模块提供真实引擎实现与测试替身。
"""

from ...common import settings
from ...common.protocol import (
    ContainerCapabilities,
    Reason,
    TransferReceipt,
    TransferStatus,
)
from ...common.resources.key import ResourceKey, _require_count


class ContainerEntry(object):
    """容器中的一个资源条目。数量不属于身份，因此分开存放。"""

    __slots__ = ("resource_key", "count")

    def __init__(self, resource_key, count):
        # type: (ResourceKey, int) -> None
        if settings.DEBUG:
            if not isinstance(resource_key, ResourceKey):
                raise TypeError("entries 需要 ResourceKey，得到 %r" % (type(resource_key),))
            _require_count(count, "container count")
        self.resource_key = resource_key
        self.count = count

    def to_dict(self):
        # type: () -> dict
        return {"resource_key": self.resource_key.to_dict(), "count": self.count}

    def __repr__(self):
        return "ContainerEntry(%s x%d)" % (self.resource_key.name, self.count)


#: 子类用它表达「已经动过，但无法确认结果」。
UNCERTAIN = TransferStatus.UNCERTAIN


class ContainerAdapter(object):
    """外部容器的统一契约。

    子类只实现 `_do_insert` / `_do_extract` / `_count_of` 三个原始操作，
    对外入口 `insert` / `extract` 由基类负责核对，避免「声称成功」流出去。
    """

    #: 诊断用的适配器标识
    adapter_id = "container"
    #: 该容器是否还有效（邻接方块被拆、维度变化等会失效）
    valid = True

    # -- 能力 ----------------------------------------------------------

    def capabilities(self):
        # type: () -> ContainerCapabilities
        """保守默认：能读能写，其余一律不支持。"""
        return ContainerCapabilities()

    def describe(self):
        # type: () -> dict
        return {"adapter_id": self.adapter_id, "valid": self.valid,
                "capabilities": self.capabilities().to_dict()}

    def notify_token(self):
        # type: () -> object
        """变化通知令牌。None 表示该容器没有通知，调用方需要退避轮询。"""
        return self.capabilities().notify_token

    def is_valid(self):
        # type: () -> bool
        return self.valid

    def invalidate(self):
        # type: () -> None
        """邻接变化、卸载或依赖关闭时调用（13-05）。"""
        self.valid = False

    # -- 只读 ----------------------------------------------------------

    def slots_count(self):
        # type: () -> object
        """槽位数。None 表示不可枚举（如流体罐）。"""
        return None

    def entries(self):
        # type: () -> list
        """全部非空条目 `[(slot, ContainerEntry)]`。只读容器也要实现它。"""
        raise NotImplementedError

    def _count_of(self, resource_key):
        # type: (ResourceKey) -> int
        """容器中某种资源的实际总数，用于核对。"""
        raise NotImplementedError

    def count_of(self, resource_key):
        # type: (ResourceKey) -> object
        """对外只读查询。没有读取能力时返回 None（未知，不是 0）。"""
        if not self.capabilities().can_read:
            return None
        return self._count_of(resource_key)

    # -- 模拟 ----------------------------------------------------------

    def can_accept(self, resource_key, count):
        # type: (ResourceKey, int) -> object
        """预判能接收多少。没有模拟能力时返回 None（未知），不得返回 0 冒充。"""
        caps = self.capabilities()
        if not caps.can_simulate:
            return None
        return self._do_simulate_insert(resource_key, count)

    def _do_simulate_insert(self, resource_key, count):
        # type: (ResourceKey, int) -> int
        raise NotImplementedError

    # -- 原始操作（子类实现，允许「说错话」）----------------------------

    def _do_insert(self, op_id, resource_key, count):
        # type: (str, ResourceKey, int) -> object
        """把 count 个资源放进容器。

        返回**声称**放入的数量（int），或返回 `UNCERTAIN` 表示结果不明。
        返回值会被基类核对，因此说谎只会导致调用方拿到实际值。
        """
        raise NotImplementedError

    def _do_extract(self, op_id, resource_key, count):
        # type: (str, ResourceKey, int) -> object
        """从容器取出 count 个资源。语义同 `_do_insert`。"""
        raise NotImplementedError

    # -- 对外入口：核对后返回 -------------------------------------------

    def insert(self, op_id, resource_key, count):
        # type: (str, ResourceKey, int) -> TransferReceipt
        """放入资源，返回**经过核对**的回执。"""
        if count < 0:
            raise ValueError("数量不能为负")
        caps = self.capabilities()
        if not caps.can_insert:
            return TransferReceipt(
                op_id, count, 0, TransferStatus.REFUSED, Reason.CONTAINER_REFUSED
            )

        before = self._count_of(resource_key) if caps.can_read else None
        claimed = self._do_insert(op_id, resource_key, count)

        if claimed is UNCERTAIN:
            return TransferReceipt(
                op_id, count, 0, TransferStatus.UNCERTAIN, Reason.CONTAINER_UNCERTAIN
            )

        if before is None:
            return TransferReceipt(
                op_id,
                count,
                0,
                TransferStatus.UNCERTAIN,
                Reason.CONTAINER_UNCERTAIN,
                resource_key,
            )

        after = self._count_of(resource_key)
        actual = after - before
        if actual < 0:
            raise AssertionError(
                "容器在插入后该资源反而减少: %+d；适配器或容器语义有误" % (actual,)
            )
        actual = min(actual, count)

        if actual == count:
            return TransferReceipt(
                op_id, count, actual, TransferStatus.COMPLETE, "", resource_key
            )
        if actual == 0:
            return TransferReceipt(
                op_id, count, 0, TransferStatus.REFUSED, Reason.CONTAINER_REFUSED, resource_key
            )
        return TransferReceipt(
            op_id, count, actual, TransferStatus.PARTIAL, Reason.CONTAINER_PARTIAL, resource_key
        )

    def extract(self, op_id, resource_key, count):
        # type: (str, ResourceKey, int) -> TransferReceipt
        """取出资源，返回**经过核对**的回执。"""
        if count < 0:
            raise ValueError("数量不能为负")
        caps = self.capabilities()
        if not caps.can_read:
            return TransferReceipt(
                op_id, count, 0, TransferStatus.UNCERTAIN, Reason.CONTAINER_UNCERTAIN
            )

        before = self._count_of(resource_key)
        claimed = self._do_extract(op_id, resource_key, count)

        if claimed is UNCERTAIN:
            return TransferReceipt(
                op_id, count, 0, TransferStatus.UNCERTAIN, Reason.CONTAINER_UNCERTAIN,
                resource_key,
            )

        after = self._count_of(resource_key)
        actual = before - after
        if actual < 0:
            raise AssertionError("容器在取出后该资源反而增加: %+d" % (actual,))
        actual = min(actual, count)

        if actual == count:
            return TransferReceipt(
                op_id, count, actual, TransferStatus.COMPLETE, "", resource_key
            )
        if actual == 0:
            return TransferReceipt(
                op_id, count, 0, TransferStatus.REFUSED, Reason.INSUFFICIENT_STOCK,
                resource_key,
            )
        return TransferReceipt(
            op_id, count, actual, TransferStatus.PARTIAL, Reason.CONTAINER_PARTIAL,
            resource_key,
        )


__all__ = ["ContainerAdapter", "ContainerEntry", "UNCERTAIN"]
