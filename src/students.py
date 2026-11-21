"""Add synthetic student accounts from the dashboard.

Everything a user types is checked here (CODE), because it ends up in the database and on screen:
* handle: "@" + 2-30 lowercase letters, digits or "_" (same format as the rest of the app)
* name:   up to 40 characters; defaults to the handle
* age:    10-25, a whole number (needed for the HS-1.5 guardian rule)
* balance: 0-100,000 AED
A handle that already exists (student or recipient) is refused, so nobody can take over an account.
"""
import re

from src import db

HANDLE_RE = re.compile(r"^@[a-z0-9_]{2,30}$")


def add_student(payload, conn=None):
    """Returns {"student": {...}} or {"error": "..."}. Never raises on bad input."""
    payload = payload or {}
    handle = str(payload.get("handle") or "").strip().lower()
    if handle and not handle.startswith("@"):
        handle = "@" + handle
    if not HANDLE_RE.match(handle):
        return {"error": "Handle must be @ followed by 2-30 lowercase letters, numbers or _ (e.g. @sam_t)"}
    name = re.sub(r"\s+", " ", str(payload.get("name") or "").strip())[:40] or handle
    try:
        age = int(str(payload.get("age", "")).strip())
    except ValueError:
        return {"error": "Age must be a whole number"}
    if not 10 <= age <= 25:
        return {"error": "Age must be between 10 and 25"}
    try:
        balance = round(float(payload.get("balance_aed", 500)), 2)
    except (TypeError, ValueError):
        return {"error": "Starting balance must be a number"}
    if not 0 <= balance <= 100000:
        return {"error": "Starting balance must be between 0 and 100,000 AED"}

    own = conn is None
    conn = conn or db.connect()
    try:
        taken = db.row(conn, "SELECT handle FROM students WHERE handle=? UNION SELECT handle FROM recipients WHERE handle=?",
                       handle, handle)
        if taken:
            return {"error": f"{handle} already exists. Pick another handle."}
        with conn:
            conn.execute("INSERT INTO students (handle, name, balance_aed, age) VALUES (?,?,?,?)",
                         (handle, name, balance, age))
        return {"student": {"handle": handle, "name": name, "age": age, "balance_aed": balance}}
    finally:
        if own:
            conn.close()
