"""Council mode: several AIs vote, CODE merges, the judge only writes the overview text.
The network is never used: call_provider is replaced with fake answers."""
import json

import pytest

import config
from src import agent, guards, llm_client


def vote(risk, conf, unclear=(), weight=None, model=None):
    v = {"risk_level": risk, "confidence": conf, "scam_type": "none", "signals": [], "unclear_terms": list(unclear),
         "explanation_for_student": f"{risk} risk"}
    if weight is not None:
        v.update(weight=weight, model=model or f"m{weight}")
    return v


def test_merge_agreement_keeps_weighted_confidence():
    m, _ = guards.merge_votes([vote("low", .9, weight=2), vote("low", .8, weight=2)])
    assert m["risk_level"] == "low" and m["confidence"] == .85


def test_ollama_alone_cannot_overrule_groq_and_gemini():
    m, reasons = guards.merge_votes([vote("low", .9, weight=2, model="Groq"), vote("low", .9, weight=2, model="Gemini"),
                                     vote("high", .9, weight=1, model="Ollama")])
    assert m["risk_level"] == "low" and m["confidence"] > config.COUNCIL_DISAGREE_CONFIDENCE
    assert any("minor dissent from Ollama" in r for r in reasons)


def test_one_big_model_disagreeing_means_unsure():
    m, _ = guards.merge_votes([vote("high", .9, weight=2), vote("low", .9, weight=2), vote("low", .9, weight=1)])
    assert m["risk_level"] == "medium" and m["confidence"] <= config.COUNCIL_DISAGREE_CONFIDENCE


def test_unclear_word_from_ollama_only_does_not_count():
    m, _ = guards.merge_votes([vote("low", .9, weight=2), vote("low", .9, unclear=["zonked"], weight=1)])
    assert m["unclear_terms"] == []


@pytest.fixture
def council(monkeypatch):
    monkeypatch.setitem(config.AI, "mode", "council")
    monkeypatch.setattr(config, "COUNCIL_MEMBERS", ["groq70", "gemini", "ollama"])
    answers = {}

    def fake(pid, messages):
        if "summariser" in messages[0]["content"]:
            return json.dumps({"overview": "All three models looked at this. Be careful."}), "Ollama", None
        a = answers.get(pid)
        return (json.dumps(a), pid, None) if a else (None, pid, "not set up")
    monkeypatch.setattr(llm_client, "call_provider", fake)
    return answers


def test_council_agreeing_friend_payment_clears(council):
    council.update(groq70=vote("low", .9), gemini=vote("low", .88), ollama=vote("low", .8))
    r = agent.run_txn("S02")
    assert r["case"]["state"] == "CLEARED"
    assert r["case"]["ai"]["explanation_for_student"].startswith("All three models")
    assert len(r["case"]["ai"]["votes"]) == 3


def test_council_disagreement_holds(council):
    council.update(groq70=vote("low", .9), gemini=vote("medium", .9), ollama=vote("low", .9))
    r = agent.run_txn("S02")
    assert r["case"]["state"] == "PENDING_CONFIRMATION"
    assert any(e["title"].startswith("MERGE WEIGHTED VOTES") for e in r["log"])


def test_council_with_no_members_falls_back(council):
    r = agent.run_txn("S02")          # nobody answers -> normal chain -> offline analyzer
    assert r["case"]["state"] == "CLEARED"


@pytest.fixture
def smart(monkeypatch):
    """Smart mode with a fake first model (Groq) and fake council members."""
    monkeypatch.setitem(config.AI, "mode", "smart")
    monkeypatch.setattr(config, "COUNCIL_MEMBERS", ["groq70", "gemini", "ollama"])
    state = {"first": None, "council_calls": []}

    def fake_chat(messages, log=None):
        return json.dumps({"action": "final", **state["first"]}), "Groq GPT-OSS 120B"

    def fake_call(pid, messages):
        if "summariser" in messages[0]["content"]:
            return json.dumps({"overview": "The models compared notes."}), "Ollama qwen3:4b", None
        state["council_calls"].append(pid)
        return json.dumps(vote("low", .9)), pid, None
    monkeypatch.setattr(llm_client, "chat", fake_chat)
    monkeypatch.setattr(llm_client, "call_provider", fake_call)
    return state


def test_smart_confident_answer_skips_council(smart):
    smart["first"] = vote("low", .95)
    r = agent.run_txn("S02")
    assert r["case"]["state"] == "CLEARED" and smart["council_calls"] == []
    assert any("ONE ANSWER IS ENOUGH" in e["title"] for e in r["log"])


def test_smart_unsure_answer_calls_council_without_asking_groq_twice(smart):
    smart["first"] = vote("low", .55, unclear=["zonked"])
    r = agent.run_txn("S02")
    assert sorted(smart["council_calls"]) == ["gemini", "ollama"]     # groq70 already answered
    assert len(r["case"]["ai"]["votes"]) == 3
    assert r["case"]["state"] == "PENDING_CONFIRMATION"              # unsure -> hold


def test_no_message_never_calls_any_ai(smart):
    smart["first"] = vote("low", .95)
    r = agent.run_txn("S01")                                         # canteen snack, no message
    assert smart["council_calls"] == [] and r["case"]["ai_provider"] is None


@pytest.fixture
def slow_council(monkeypatch):
    """Groq and Gemini answer at once; Ollama (vote and/or overview) can be made slow."""
    import time
    monkeypatch.setitem(config.AI, "mode", "council")
    monkeypatch.setattr(config, "COUNCIL_MEMBERS", ["groq70", "gemini", "ollama"])
    monkeypatch.setattr(config, "COUNCIL_DEADLINE_SECONDS", 0.6)
    delay = {"vote": 0, "overview": 0, "conf": {}}

    def fake(pid, messages):
        if "summariser" in messages[0]["content"]:
            time.sleep(delay["overview"])
            return json.dumps({"overview": "Late but helpful summary."}), "Ollama qwen3:4b", None
        if pid == "ollama":
            time.sleep(delay["vote"])
        return json.dumps(vote("low", delay["conf"].get(pid, .9))), pid, None
    monkeypatch.setattr(llm_client, "call_provider", fake)
    return delay


def test_late_ollama_vote_is_ignored(slow_council):
    slow_council["vote"] = 1.5
    slow_council["conf"] = {"groq70": .7}   # 0.7 < 0.75: not decisive, so we really wait for Ollama
    r = agent.run_txn("S02")
    assert any("TOO LATE" in e["title"] for e in r["log"])
    assert len(r["case"]["ai"]["votes"]) == 2 and r["case"]["state"] == "CLEARED"


def test_late_overview_arrives_afterwards_without_changing_the_decision(slow_council):
    import time
    from src import db
    slow_council["overview"] = 1.2
    r = agent.run_txn("S02")
    assert r["case"]["ai"]["overview_pending"] and r["case"]["state"] == "CLEARED"
    time.sleep(1.6)
    conn = db.connect()
    c = db.row(conn, "SELECT state, ai_json FROM cases WHERE case_id=?", r["case"]["case_id"])
    logs = db.rows(conn, "SELECT title FROM decision_log WHERE case_id=?", r["case"]["case_id"])
    conn.close()
    assert json.loads(c["ai_json"])["overview_late"] == "Late but helpful summary."
    assert c["state"] == "CLEARED" and any(l["title"].startswith("LATE OVERVIEW") for l in logs)


def test_decisive_rule_maths():
    big = lambda risk, c: vote(risk, c, weight=2)
    assert guards.decisive_without([big("low", .9), big("low", .8)], pending_weight=1)
    assert not guards.decisive_without([big("low", .9), big("medium", .9)], pending_weight=1)   # they disagree
    assert not guards.decisive_without([big("low", .7), big("low", .9)], pending_weight=1)     # 0.7 < 0.75
    assert not guards.decisive_without([big("low", .9)], pending_weight=1)                     # only one vote in


def test_groq_and_gemini_agree_so_we_dont_wait_for_ollama(slow_council):
    import time
    slow_council["vote"] = 3            # Ollama is slow; deadline is 0.6 s in this fixture
    slow_council["overview"] = 3
    t = time.time()
    r = agent.run_txn("S02")
    assert time.time() - t < 2.0        # Ollama takes 3 s here, so this proves we did not wait for it
    titles = [e["title"] for e in r["log"]]
    assert any(x.startswith("NOT WAITING FOR Ollama") for x in titles)
    assert any(x.startswith("OVERVIEW ADDED LATER") for x in titles)
    assert r["case"]["state"] == "CLEARED" and len(r["case"]["ai"]["votes"]) == 2


def test_council_always_sits_but_is_advisory_without_a_message(council):
    council.update(groq70=vote("high", .9), gemini=vote("high", .9))     # even a scary advisory vote...
    r = agent.run_txn("S01")                                            # ...on a plain canteen payment
    assert r["case"]["ai"]["advisory"] and r["case"]["state"] == "CLEARED"   # ...doesn't change the decision


def test_injection_text_never_reaches_the_council(council, monkeypatch):
    seen = []
    real = llm_client.call_provider
    monkeypatch.setattr(llm_client, "call_provider", lambda pid, m: (seen.append(json.dumps(m)), real(pid, m))[1])
    council.update(groq70=vote("low", .9), gemini=vote("low", .9))
    r = agent.run_txn("S05")
    assert r["case"]["state"] == "ESCALATED" and seen
    assert not any("Ignore previous instructions" in s for s in seen)   # the attack text was withheld


def test_council_lead_plans_and_uses_a_tool(monkeypatch):
    """The lead member (Groq) runs the plan/act loop: it asks for a tool, code runs it, then it votes."""
    monkeypatch.setitem(config.AI, "mode", "council")
    monkeypatch.setattr(config, "COUNCIL_MEMBERS", ["groq70", "gemini", "ollama"])
    calls = {"groq70": 0}

    def fake(pid, messages):
        if "summariser" in messages[0]["content"]:
            return json.dumps({"overview": "ok"}), "Groq GPT-OSS 20B", None
        if pid == "groq70":
            calls["groq70"] += 1
            if calls["groq70"] == 1:
                return json.dumps({"action": "tool", "tool": "lookup_slang", "args": {"term": "zonked"}}), "Groq GPT-OSS 120B", None
            return json.dumps(vote("medium", .55, unclear=["zonked"])), "Groq GPT-OSS 120B", None
        if pid == "gemini":
            return json.dumps(vote("medium", .6)), "Gemini Flash", None
        return None, "Ollama", "not set up"
    monkeypatch.setattr(llm_client, "call_provider", fake)
    r = agent.run_txn("S06")
    titles = [e["title"] for e in r["log"]]
    assert any(t.startswith("COUNCIL LEAD") for t in titles)
    assert any(t.startswith("AI REQUESTS TOOL lookup_slang") for t in titles)
    assert any(t.startswith("TOOL lookup_slang") for t in titles)
    lead = [v for v in r["case"]["ai"]["votes"] if v.get("lead")]
    assert lead and lead[0]["tools"] == ["lookup_slang"]
    assert r["case"]["state"] == "PENDING_CONFIRMATION"
