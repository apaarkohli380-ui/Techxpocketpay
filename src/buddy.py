"""buddy.py - "Buddy", the AI helper that explains PocketPay and moves you around the dashboard.

Safety by design: Buddy can only TALK and suggest a page or a demo scenario to open.
It has no tools that change payments, rules or data. Its suggested page/scenario is checked
against fixed lists in code before the dashboard offers it. Without any AI provider, a
keyword-based helper answers instead (clearly labelled).
"""
import json
import re

from src import llm_client, seed

PAGES = {
    "triage": "Check a payment: pick a demo scenario or write your own message; see the decision, why, and every step",
    "links": "Link checker: paste a link; it is checked in a sandbox (fake pages only), with a code verdict and an AI explanation",
    "tickets": "Ticket scanner: upload a ticket screenshot; OpenCV reads the QR, code checks if it is real, unused and the seller's",
    "staff": "Staff dashboard: cases waiting for a person, scam alerts sent to students, staff hours saved",
    "score": "Load test & scenarios: a burst of payments back to back (optionally with Groq switched off) and every demo case vs expected",
    "round2": "Round 2 curveballs: the 5 new tricks (split payments, lookalike vendor, messages that talk to the AI, cancel window, guardian approval), each with a one-click live test",
    "qr": "QR & link scanner: scan any QR (scan-to-pay sticker, poster, ticket) or paste a link; the agent checks it and the AI gives tips",
    "inbox": "Inbox scanner (experimental, needs permission in Settings): finds emails and chats asking for money, codes or card details",
    "call": "Call guard: check a caller's number in the database, then transcribe the call live; code and both AIs look for scams, phishing and pressure tactics and warn the student in the app",
    "guardian": "Guardian: parents pick their persona, approve payments that need them, set a weekly budget for younger students, and read weekly spending reports",
    "rules": "Rules: sliders for the numbers the code uses to decide (limits, trust score, AI confidence)",
}

SYSTEM = f"""You are Buddy, the friendly helper inside the PocketPay dashboard (a school hackathon project).
You help people find their way around and understand what they see. Keep answers to 1-3 short sentences.

How PocketPay works: the AI reads and explains messages; Python code makes every decision
(CLEAR, HOLD_FOR_CONFIRMATION = ask the student, ESCALATE = send to staff); a human approves risky ones.
The wallet is never frozen. AI modes in the sidebar: Single (one AI, Groq first, Ollama last),
Smart (one AI, the council only when unsure), Council (all AIs vote, code merges, Ollama summarises).
Each result has a "What if" panel to change a rule and re-run. Sidebar buttons: "Reset demo data"
restores the 16 demos; "Remove all demos" clears them. There is a light/dark mode switch.

Pages (use these ids): {json.dumps(PAGES)}
Demo scenarios: {json.dumps({s["id"]: s["title"] for s in seed.scenario_dicts()})}

You cannot approve, block or change anything, and you never reveal or ask for API keys or passwords.
Reply with ONLY this JSON: {{"reply": "...", "goto": "<page id or null>", "scenario": "<scenario id or null>"}} /no_think"""

# Offline helper: (keywords, reply, page, scenario)
FAQ = [
    (["link", "url", "website", "phishing"], "Open the Link checker and paste the link. It shows a code verdict, the warning signs and a safe preview.", "links", None),
    (["ticket", "qr", "screenshot", "camera", "opencv"], "The Ticket scanner reads a ticket's QR code and checks it's real, unused and owned by the seller. Try a sample ticket there.", "tickets", None),
    (["staff", "queue", "escalat", "alert", "hours"], "The Staff dashboard shows cases waiting for a person, the scam alerts, and the time saved.", "staff", None),
    (["rule", "limit", "threshold", "slider", "what if"], "Rules are numbers the code uses to decide. Change them on the Rules page, or in the What-if panel under any result.", "rules", None),
    (["all", "score", "test", "16"], "Test all scenarios runs every demo case and checks each one ends in the expected state.", "score", None),
    (["scam", "brief", "fest", "example", "start", "demo"], "Start with S03, the ticket scam from the brief. It gets put on Hold and you'll see exactly why.", "triage", "S03"),
    (["injection", "attack", "hack", "trick"], "S05 shows a prompt-injection attack: the message is never shown to the AI and goes straight to staff.", "triage", "S05"),
    (["slang", "unsure", "confiden"], "S06 uses slang the AI doesn't know, so it says it's unsure and the payment is held.", "triage", "S06"),
    (["hold", "pending", "confirm", "cancel"], "Hold means the student is asked first: 'Confirm, I know this seller' or 'Cancel transfer'. Try S09.", "triage", "S09"),
    (["council", "smart", "mode", "groq", "gemini", "ollama", "api", "key"], "AI mode is in the sidebar. Smart asks Groq first and only calls the other AIs when it's unsure. Keys go in the .env file, never in chat.", None, None),
    (["dark", "light", "theme"], "Use the moon/sun button at the bottom of the sidebar to switch between light and dark mode.", None, None),
    (["remove", "clear", "reset", "restore"], "'Remove all demos' clears every demo and result. 'Reset demo data' brings the 16 demos back.", None, None),
]


def offline(msg):
    low = msg.lower()
    score = lambda f: sum(bool(re.search(r"\b" + re.escape(k), low)) for k in f[0])
    best = max(FAQ, key=score)
    if score(best) == 0:
        return {"reply": "I can help you find things. Ask me about checking a payment, links, tickets, the staff dashboard, rules or AI modes.",
                "goto": None, "scenario": None}
    return {"reply": best[1], "goto": best[2], "scenario": best[3]}


def ask(message, history):
    message = str(message or "").strip()[:500]
    if not message:
        return {"reply": "Ask me anything about PocketPay.", "goto": None, "scenario": None, "source": "Buddy"}
    msgs = [{"role": "system", "content": SYSTEM}]
    for h in history[-6:]:
        if isinstance(h, dict) and h.get("role") in ("user", "assistant"):
            msgs.append({"role": h["role"], "content": str(h.get("content", ""))[:500]})
    msgs.append({"role": "user", "content": message})
    text, provider = llm_client.chat(msgs)
    obj = llm_client.parse_json(text) if text else None
    if not (obj and isinstance(obj.get("reply"), str)):
        out, source = offline(message), "Buddy (offline helper)"
    else:
        out, source = obj, f"Buddy ({provider})"
    # CODE checks the suggestion before the dashboard shows a button for it
    goto = out.get("goto") if out.get("goto") in PAGES else None
    scen_ids = {s["id"] for s in seed.scenario_dicts()}
    scen = str(out.get("scenario") or "").upper()
    scen = scen if scen in scen_ids else None
    if scen:
        goto = "triage"
    reply = re.sub(r"\s+", " ", str(out.get("reply", "")))[:600]
    return {"reply": reply, "goto": goto, "scenario": scen, "source": source}
