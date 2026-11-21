"""HS-1.2 - Lookalike vendor accounts.

A fake "@campus_canteen_" (extra underscore) collects money from students who think it is the real
canteen. Asking the student "do you know this seller?" does not help: they think they do.

The rule (plain Python):
  1. normalise() turns a handle into its "skeleton": lowercase, drop "@" and every symbol
     (_ . - spaces), and swap look-alike characters (0->o, 1->l, plus 3->e, 5->s, 4->a, 7->t, $->s).
  2. Compare the skeleton with the skeleton of every VERIFIED vendor in the database.
  3. Exact same handle as the vendor -> the real vendor, fine.
     Same skeleton, or only 1 small edit away, but NOT the same handle -> a lookalike: high risk.
guards.decide() sends a lookalike to ESCALATE (staff), because it is an impersonation, not a normal
unknown seller. Staff can still release it if it turns out to be harmless.
"""
import re

SWAPS = str.maketrans({"0": "o", "1": "l", "3": "e", "4": "a", "5": "s", "7": "t", "$": "s", "@": ""})


def normalise(handle):
    h = (handle or "").strip().lower().lstrip("@")
    h = h.translate(SWAPS)
    return re.sub(r"[^a-z0-9]", "", h)


def _edit_distance(a, b):
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def verified_vendors(conn):
    return [r[0] for r in conn.execute("SELECT handle FROM recipients WHERE kind='vendor' AND verified=1").fetchall()]


def check(conn, recipient):
    """Return {"lookalike_of": "@vendor", "skeleton": ...} if the handle imitates a verified vendor, else None."""
    if not recipient:
        return None
    raw = recipient.strip().lower()
    if not raw.startswith("@"):
        raw = "@" + raw
    skel = normalise(raw)
    if len(skel) < 4:
        return None
    for vendor in verified_vendors(conn):
        if raw == vendor:
            return None                            # it IS the real vendor
        vskel = normalise(vendor)
        # same skeleton, 1 letter off, or the whole vendor name inside a longer one ("@campus_canteen_official")
        if skel == vskel or (len(vskel) >= 6 and _edit_distance(skel, vskel) <= 1) or (len(vskel) >= 8 and vskel in skel):
            return {"lookalike_of": vendor, "skeleton": skel, "vendor_skeleton": vskel}
    return None
