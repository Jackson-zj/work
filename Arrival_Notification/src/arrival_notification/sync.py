from datetime import date, datetime, time, timedelta


class SyncError(RuntimeError): pass


_VALID_ORDER_STATUSES = set(range(-1, 6))


def _order_status(row: dict) -> int:
    try:
        status = int(str(row["orderStatus"]).strip())
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("invalid OrderStatus") from exc
    if status not in _VALID_ORDER_STATUSES:
        raise ValueError("invalid OrderStatus")
    return status


def sync_complete_days(
    repo, source, today: date, timezone, initial_date: date, allowed_operators: set[str]
) -> int:
    cursor = repo.get_or_create_next_sync_date(initial_date)
    if cursor >= today:
        return 0
    start = datetime.combine(cursor, time.min, timezone)
    last_date = today - timedelta(days=1)
    end = datetime.combine(last_date, time(23, 59, 59), timezone)
    try:
        rows = source.list_updated(start, end)
        normal_orders, excluded_codes, voided_codes = [], [], []
        for row in rows:
            status = _order_status(row)
            if status == 0:
                if row.get("serviceAdminName") in allowed_operators:
                    normal_orders.append(row)
                else:
                    excluded_codes.append(str(row["orderCode"]))
            elif status == 2:
                voided_codes.append(str(row["orderCode"]))
        return repo.commit_discovered_range(
            normal_orders, excluded_codes, voided_codes, today, datetime.now(timezone)
        )
    except Exception as exc:
        raise SyncError(f"failed to sync {cursor}..{last_date}: {exc}") from exc
