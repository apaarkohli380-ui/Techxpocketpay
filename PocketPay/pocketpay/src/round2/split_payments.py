"""HS-1.1 - Split-payment scam.

Scammers learned the hold limit, so they ask for the money in pieces: "send 45 now, 45 after".
Each piece looks small, but the total is not.

The rule (plain Python): keep a ROLLING TOTAL of everything one sender has sent to one recipient
in the last SPLIT_WINDOW_MINUTES (default 60), counting the payment being checked. Cancelled and
reversed payments do not count. When that total goes over SPLIT_TOTAL_LIMIT_AED (default 100),
guards.decide() puts the payment on HOLD_FOR_CONFIRMATION, even if this single amount is small.
Payments to OTHER recipients (like the canteen) have their own separate total, so they are not affected.
It only applies from the 2nd payment in the window (one big payment is the normal amount rule's job),
and not to verified campus vendors (several canteen snacks in an hour are normal).
"""
from datetime import datetime, timedelta, timezone

import config


def _parse(ts):
    try:
        t = datetime.fromisoformat(ts)
        return t if t.tzinfo else t.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def rolling_total(conn, sender, recipient, now=None, window_minutes=None):
    """Sum of this sender's payments to this recipient inside the window, the current one included.

    Returns {"total", "count", "window", "limit", "over"}. Read-only: it never changes anything.
    """
    window = window_minutes or config.rule("SPLIT_WINDOW_MINUTES")
    limit = config.rule("SPLIT_TOTAL_LIMIT_AED")
    if not sender or not recipient:
        return {"total": 0, "count": 0, "window": window, "limit": limit, "over": False}
    now = now or datetime.now(timezone.utc)
    since = now - timedelta(minutes=window)
    rows = conn.execute(
        """SELECT t.amount_aed, t.created_at, c.state FROM transactions t
           JOIN cases c ON c.txn_id = t.txn_id AND c.active = 1     -- only payments the agent actually processed
           WHERE t.sender = ? AND t.recipient = ?""", (sender, recipient)).fetchall()
    total, count = 0.0, 0
    for amount, created, state in rows:
        t = _parse(created)
        if t is None or t < since or t > now + timedelta(minutes=5):
            continue
        if state in ("CANCELLED", "REVERSED"):
            continue                                   # money that never left does not count
        total += amount or 0
        count += 1
    total = round(total, 2)
    return {"total": total, "count": count, "window": window, "limit": limit, "over": total > limit}
