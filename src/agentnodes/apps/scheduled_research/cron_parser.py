"""Cron parser — 5-field cron expression parser.

Supports: min(0-59) hour(0-23) dom(1-31) month(1-12) dow(0-7)
Operators: * (any), */n (every n), bare numbers
DOM/Month/DOW are AND semantics.

**dow 口径 = 标准 cron**（0=周日 … 6=周六，7 是周日的别名）。
2026-12-12（D-07）：此前 dow 与 ``datetime.weekday()``（0=周一）直接比对，
于是 0 实际匹配周一 —— 与标准 cron 相反。迁移换算见 CHANGELOG.md。
"""

from __future__ import annotations

import time
from datetime import datetime, timedelta
from typing import NamedTuple


class CronFields(NamedTuple):
    """Parsed cron fields."""
    minutes: set[int]
    hours: set[int]
    days_of_month: set[int]
    months: set[int]
    days_of_week: set[int]


def parse_cron(expr: str) -> CronFields:
    """Parse a 5-field cron expression.

    Args:
        expr: Cron string like "0 2 * * *" or "*/15 9-17 * * 1-5"

    Returns:
        CronFields with sets of valid values for each field.

    Raises:
        ValueError: If expression is invalid.
    """
    parts = expr.strip().split()
    if len(parts) != 5:
        raise ValueError(f"Cron expression must have 5 fields, got {len(parts)}: {expr}")

    return CronFields(
        minutes=_parse_field(parts[0], 0, 59),
        hours=_parse_field(parts[1], 0, 23),
        days_of_month=_parse_field(parts[2], 1, 31),
        months=_parse_field(parts[3], 1, 12),
        days_of_week=_parse_dow(parts[4]),
    )


def _parse_dow(field_str: str) -> set[int]:
    """解析 dow 字段为**标准 cron 口径**的星期集合（0=周日 … 6=周六）。

    2026-12-12（D-07）：此前 dow 直接用 ``_parse_field(..., 0, 6)`` 解析，再与
    ``datetime.weekday()``（0=周一）直接比对 —— 于是 dow 的 0 实际匹配**周一**，
    与标准 cron（0=周日）正好相反。改为标准口径；``7`` 作为周日的别名归一到 0。

    **迁移**：旧口径下已配置的 dow 数字需整体换算 —— 旧 d → 新 (d + 1) % 7
    （旧 0=周一 → 新 1=周一；旧 6=周日 → 新 0=周日）。详见 CHANGELOG.md。
    """
    values = _parse_field(field_str, 0, 7)
    return {0 if v == 7 else v for v in values}


def _parse_field(field_str: str, min_val: int, max_val: int) -> set[int]:
    """Parse a single cron field into a set of valid values."""
    values: set[int] = set()

    for part in field_str.split(","):
        part = part.strip()
        if part == "*":
            values.update(range(min_val, max_val + 1))
        elif "*/ " in part or part.startswith("*/"):
            # */n format
            step_str = part.split("/")[1]
            step = int(step_str)
            if step <= 0:
                raise ValueError(f"Step must be positive: {part}")
            values.update(range(min_val, max_val + 1, step))
        elif "-" in part:
            # Range: a-b
            start_str, end_str = part.split("-", 1)
            start = int(start_str)
            end = int(end_str)
            if start < min_val or end > max_val or start > end:
                raise ValueError(f"Range {part} out of bounds [{min_val}-{max_val}]")
            values.update(range(start, end + 1))
        else:
            # Single number
            val = int(part)
            if val < min_val or val > max_val:
                raise ValueError(f"Value {val} out of bounds [{min_val}-{max_val}]")
            values.add(val)

    return values


def next_cron_trigger(expr: str, after: float | None = None) -> float:
    """Calculate the next trigger time for a cron expression.

    Args:
        expr: 5-field cron expression.
        after: Timestamp to calculate after (default: now).

    Returns:
        Epoch timestamp of next trigger.
    """
    fields = parse_cron(expr)
    t = datetime.fromtimestamp(after if after is not None else time.time())
    # Start from next minute
    t = t.replace(second=0, microsecond=0) + timedelta(minutes=1)

    # Search forward (max 366 days to handle yearly patterns)
    for _ in range(366 * 24 * 60):
        # datetime.weekday(): 0=周一 … 6=周日；标准 cron dow: 0=周日 … 6=周六
        cron_dow = (t.weekday() + 1) % 7
        if (
            t.minute in fields.minutes
            and t.hour in fields.hours
            and t.day in fields.days_of_month
            and t.month in fields.months
            and cron_dow in fields.days_of_week
        ):
            return t.timestamp()
        t += timedelta(minutes=1)

    raise ValueError(f"No valid trigger found within 366 days for cron: {expr}")


def validate_cron(expr: str) -> bool:
    """Validate a cron expression without computing next trigger."""
    try:
        parse_cron(expr)
        return True
    except (ValueError, IndexError):
        return False
