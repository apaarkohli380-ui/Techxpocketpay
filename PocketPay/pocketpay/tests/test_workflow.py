"""End-to-end tests: every seeded scenario reaches its expected final state."""
import pytest

from src import agent, db, link_checker, seed, vision


@pytest.mark.parametrize("s", seed.scenario_dicts(), ids=lambda s: s["id"])
def test_scenario_reaches_expected_state(s):
    r = agent.run_txn(s["id"])
    if s["human_action"]:
        r = agent.human_action(r["case"]["case_id"], s["human_action"])
    assert r["case"]["state"] == s["expected_state"], r["case"]["decision_reason"]


def test_trace_chains_at_least_three_steps_with_ai_and_code():
    r = agent.run_txn("S03")
    kinds = {e["kind"] for e in r["log"]}
    assert len(r["log"]) >= 3 and {"AI", "CODE"} <= kinds


def test_duplicate_trigger_does_not_reprocess():
    first = agent.run_txn("S02")
    n_logs = len(first["log"])
    again = agent.run_txn("S02")
    assert again["duplicate"] and again["case"]["case_id"] == first["case"]["case_id"]
    assert len(again["log"]) == n_logs + 1          # only the "duplicate ignored" line was added


def test_agent_cannot_write_a_state_the_guard_did_not_allow():
    r = agent.run_txn("S03")                         # HOLD
    conn = db.connect()
    with pytest.raises(db.StateChangeRefused):
        db.update_payment_state(conn, r["case"]["case_id"], "CLEARED", "agent", "sneaky")
    conn.close()


def test_student_cannot_release_an_escalated_case():
    r = agent.run_txn("S04")
    out = agent.human_action(r["case"]["case_id"], "confirm")
    assert "error" in out and out["case"]["state"] == "ESCALATED"


def test_escalation_broadcasts_alert():
    agent.run_txn("S13")
    conn = db.connect()
    assert db.rows(conn, "SELECT * FROM alerts")
    conn.close()


def test_wallet_is_debited_only_when_cleared():
    conn = db.connect()
    before = db.row(conn, "SELECT balance_aed FROM students WHERE handle='@aisha_s'")["balance_aed"]
    agent.run_txn("S03")   # HOLD: no money moves
    mid = db.row(conn, "SELECT balance_aed FROM students WHERE handle='@aisha_s'")["balance_aed"]
    agent.run_txn("S01")   # CLEAR 15 AED
    after = db.row(conn, "SELECT balance_aed FROM students WHERE handle='@aisha_s'")["balance_aed"]
    conn.close()
    assert before == mid and after == before - 15


def test_link_checker_flags():
    assert link_checker.inspect_link("http://bit-short.example/vip")["blocklist_hit"]
    f = link_checker.inspect_link("https://p0cketpay-login.example/verify")
    assert f["lookalike_of"] == "pocketpay.example" and f["has_password_form"]
    assert link_checker.inspect_link("http://slow-link.example")["timeout"]


@pytest.mark.parametrize("img,status", [("ticket_valid.png", "valid"), ("ticket_used.png", "already_used"),
                                        ("ticket_forged.png", "forged"), ("ticket_unknown.png", "unknown"),
                                        ("ticket_blurry.png", "unreadable"), ("ticket_duplicate.png", "duplicate")])
def test_cv_ticket_statuses(img, status):
    seller = "@omar_k" if img == "ticket_valid.png" else "@campus_tix_99"
    assert vision.verify_ticket_file(img, seller=seller)["status"] == status


def test_not_an_image_is_unreadable():
    assert vision.verify_ticket_image(b"hello")["status"] == "unreadable"


def test_what_if_rerun_uses_new_rules_and_refunds():
    import config
    first = agent.run_txn("S12")                      # 450 AED at the bookstore -> HOLD
    assert first["case"]["state"] == "PENDING_CONFIRMATION"
    config.RULES["VENDOR_AUTO_CLEAR_MAX_AED"] = 500
    before, after = agent.rerun_txn("S12")
    assert before == "PENDING_CONFIRMATION" and after["case"]["state"] == "CLEARED"
    config.RULES["VENDOR_AUTO_CLEAR_MAX_AED"] = 100
    conn = db.connect()
    bal = db.row(conn, "SELECT balance_aed FROM students WHERE handle='@aisha_s'")["balance_aed"]
    before2, again = agent.rerun_txn("S12")           # back to HOLD, and the 450 AED is refunded
    conn2 = db.connect()
    bal2 = db.row(conn2, "SELECT balance_aed FROM students WHERE handle='@aisha_s'")["balance_aed"]
    conn.close(); conn2.close()
    assert before2 == "CLEARED" and again["case"]["state"] == "PENDING_CONFIRMATION" and bal2 == bal + 450


def test_what_if_rerun_keeps_the_old_case_and_its_log():
    first = agent.run_txn("S12")
    old_id, old_log = first["case"]["case_id"], len(first["log"])
    agent.rerun_txn("S12")
    conn = db.connect()
    old = db.row(conn, "SELECT state, active FROM cases WHERE case_id=?", old_id)
    kept = db.row(conn, "SELECT COUNT(*) n FROM decision_log WHERE case_id=?", old_id)["n"]
    active = db.rows(conn, "SELECT case_id FROM cases WHERE txn_id='S12' AND active=1")
    conn.close()
    assert old == {"state": "REVERSED", "active": 0}          # reversed through the gateway, not deleted
    assert kept == old_log + 1                                 # whole log kept + the reversal line
    assert len(active) == 1 and active[0]["case_id"] != old_id  # exactly one live case per payment


def test_only_the_whatif_actor_can_reverse():
    r = agent.run_txn("S03")
    conn = db.connect()
    with pytest.raises(db.StateChangeRefused):
        db.update_payment_state(conn, r["case"]["case_id"], "REVERSED", "student", "sneaky")
    conn.close()


def test_staff_can_reverse_an_auto_cleared_payment():
    conn = db.connect()
    bal = lambda: db.row(conn, "SELECT balance_aed FROM students WHERE handle='@aisha_s'")["balance_aed"]
    before = bal()
    r = agent.run_txn("S01")                                    # auto-cleared, 15 AED paid
    assert r["case"]["state"] == "CLEARED" and bal() == before - 15
    out = agent.human_action(r["case"]["case_id"], "staff_reverse")
    assert out["case"]["state"] == "REVERSED" and out["case"]["active"] == 1   # still visible
    assert bal() == before                                      # money refunded
    assert any("REVERSED" in e["title"] for e in out["log"])    # and logged
    again = agent.run_txn("S01")                                # re-sending it doesn't re-pay
    assert again["duplicate"] and bal() == before
    conn.close()


def test_student_cannot_reverse_a_payment():
    r = agent.run_txn("S01")
    out = agent.human_action(r["case"]["case_id"], "cancel")
    assert "error" in out and out["case"]["state"] == "CLEARED"
