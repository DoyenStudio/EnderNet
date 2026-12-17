# coding=utf-8
"""Compact terminal slot quantities; integer truncation avoids overstating stock."""


COUNT_UNITS = ("", "k", "M", "G", "T", "P", "E")
ITEM_COMPACT_THRESHOLD = 1000


def format_item_count(count, hide_one=True):
    # type: (int, bool) -> str
    """Show small counts verbatim; floor SI quantities to one decimal place."""
    if hide_one and count == 1:
        return ""
    if count < ITEM_COMPACT_THRESHOLD:
        return str(count)
    return _format_scaled_count(count)


def format_fluid_count(amount):
    # type: (int) -> str
    """流体格按千 mB 显示，不足一千省略 k，非零余量与空库存区分。"""
    if amount == 0:
        return "0"
    if amount < 100:
        return "<0.1"
    if amount < 1000:
        return "0.%d" % (amount // 100)
    return _format_scaled_count(amount)


def _format_scaled_count(count):
    # type: (int) -> str
    """Truncate to at most one decimal place and omit trailing zeros."""
    unit = 1
    scale = 1000
    while count >= scale * 1000 and unit < len(COUNT_UNITS) - 1:
        scale *= 1000
        unit += 1
    whole, fraction = divmod(count * 10 // scale, 10)
    if not fraction:
        return "%d%s" % (whole, COUNT_UNITS[unit])
    return "%d.%d%s" % (whole, fraction, COUNT_UNITS[unit])
