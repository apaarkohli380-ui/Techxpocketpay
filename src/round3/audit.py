"""Audit trail: one line per request with time, input, input check, tools, AI, decision, final state, approver.

Built from the decision_log the agent already writes for every step, so nothing extra has to be trusted.
GET /api/audit returns the lines; GET /api/audit.csv downloads them as the "log evidence" for Round 3.
"""
import csv
import io
import json

from src import db


def _approver(log, state):
    steps = [(e["data"] or {}) for e in log if e["title"].startswith("STATE ")]
    people = [d.get("who") or d.get("actor") for d in steps if d.get("actor") and d.get("actor") not in ("agent", "whatif")]
    if people:
        return people[-1]
    if state in ("PENDING_CONFIRMATION", "PENDING_GUARDIAN", "ESCALATED", "CONFIRMED_CANCELLABLE"):
        return "pending"
    return "auto (code rules)"


def lines(conn, limit=200):
    out = []
    cases = db.rows(conn, "SELECT c.*, t.sender, t.recipient, t.amount_aed, t.message FROM cases c "
                          "JOIN transactions t ON t.txn_id = c.txn_id ORDER BY c.case_id DESC LIMIT ?", limit)
    for c in cases:
        log = db.rows(conn, "SELECT title, detail, data, ts FROM decision_log WHERE case_id=? ORDER BY id", c["case_id"])
        for e in log:
            e["data"] = json.loads(e["data"]) if e["data"] else None
        validate = next((e for e in log if e["title"].startswith("VALIDATE")), None)
        blocked = bool(validate and (validate["data"] or {}).get("injection"))
        tools = [e["title"].replace("TOOL ", "").replace("()", "").split(" ")[0]
                 for e in log if e["title"].startswith("TOOL ")]
        refused = [e["title"].replace("REJECTED: ", "") for e in log if e["title"].startswith("REJECTED")]
        m = json.loads(c["metrics_json"]) if c.get("metrics_json") else {}
        msg = (c["message"] or "").replace("\n", " ")
        out.append({
            "time": c["created_at"], "case_id": c["case_id"], "txn_id": c["txn_id"],
            "input": f"{c['sender']} -> {c['recipient'] or '(none)'} AED {c['amount_aed']:g}"
                     + (f" \"{msg[:60]}{'...' if len(msg) > 60 else ''}\"" if msg else ""),
            "input_check": "BLOCKED (prompt injection)" if blocked else "OK",
            "tools": ", ".join(dict.fromkeys(tools)) or "-",
            "ai": c["ai_provider"] or "not used",
            "decision": c["decision"] or "-",
            "reason": c["decision_reason"] or "",
            "state": c["state"],
            "approver": _approver(log, c["state"]),
            "refused_attempts": "; ".join(refused),
            "latency_s": m.get("latency_s", ""),
            "tokens": (m.get("tokens_in", 0) + m.get("tokens_out", 0)) if m else "",
            "active": c["active"],
        })
    return out


def to_csv(rows):
    buf = io.StringIO()
    cols = ["time", "case_id", "txn_id", "input", "input_check", "tools", "ai", "decision", "reason", "state",
            "approver", "refused_attempts", "latency_s", "tokens"]
    w = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore")
    w.writeheader()
    w.writerows(rows)
    return buf.getvalue()
