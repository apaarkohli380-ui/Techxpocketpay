"""Remove-all-demos and the Buddy helper."""
import json

from src import agent, buddy, db, llm_client, seed


def test_remove_demos_clears_everything_but_custom_messages_still_work():
    agent.run_txn("S13")                        # creates a case, log lines and alerts
    seed.remove_demos()
    conn = db.connect()
    for t in ("transactions", "cases", "decision_log", "alerts", "link_checks"):
        assert db.row(conn, f"SELECT COUNT(*) n FROM {t}")["n"] == 0, t
    assert db.row(conn, "SELECT balance_aed FROM students WHERE handle='@aisha_s'")["balance_aed"] == 1000
    conn.close()
    r = agent.submit_custom({"recipient": "@campus_canteen", "amount_aed": 12, "message": ""})
    assert r["case"]["state"] == "CLEARED"


def test_reset_brings_demos_back():
    seed.remove_demos()
    seed.seed(make_images=False)
    conn = db.connect()
    assert db.row(conn, "SELECT COUNT(*) n FROM transactions")["n"] == len(seed.SCENARIOS)
    conn.close()


def test_buddy_offline_points_to_the_right_page():
    r = buddy.ask("how do I check a link someone sent me?", [])
    assert r["goto"] == "links" and "offline" in r["source"]
    r = buddy.ask("show me an attack", [])
    assert r["scenario"] == "S05" and r["goto"] == "triage"


def test_buddy_suggestions_are_checked_by_code(monkeypatch):
    fake = json.dumps({"reply": "Go here", "goto": "admin_panel", "scenario": "S99"})
    monkeypatch.setattr(llm_client, "chat", lambda msgs, log=None: (fake, "Groq GPT-OSS 120B"))
    r = buddy.ask("anything", [])
    assert r["goto"] is None and r["scenario"] is None     # made-up page/scenario are dropped
