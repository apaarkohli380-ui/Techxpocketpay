# PLAN.md: PocketPay

## Goal
An autonomous campus-wallet scam-defense agent: the AI reads messy student chat and explains risk, deterministic Python routes every payment to CLEAR / HOLD_FOR_CONFIRMATION / ESCALATE, and humans approve risky cases.

## Stack (deviation from the master prompt, by request)
* Python 3.12, SQLite, Pydantic v2, pytest
* **Flask + hand-written HTML/CSS/JS dashboard** instead of Streamlit (asked for a custom HTML/CSS UI). Sidebar layout, light/dark theme, parliament-style "AI council" view. The terminal demo (`python cli.py --demo`) meets the brief's "Streamlit, Gradio, or terminal" rule.
* LLM: one OpenAI-compatible client. Provider chain: Groq GPT-OSS 120B, Groq GPT-OSS 20B, Gemini Flash (Flash-Lite backup), Ollama qwen3.5:9b (local). An offline keyword analyzer is the very last resort (can be switched off with `USE_OFFLINE_ANALYZER=false`).
* AI council (default mode): Groq (2 votes) and Gemini (2 votes) vote in parallel; Python merges the votes; Groq GPT-OSS 20B writes the summary. Ollama is the offline backup only (too slow on a laptop CPU for the 30 s council limit).
* OpenCV (headless) for QR ticket verification.

## Decision rules (written down for the judges)
**Python decides every route. The AI only reports risk.** `guards.decide()` returns exactly one of:

| Route | When (all checked in Python) | Money |
|---|---|---|
| **CLEAR** | Verified campus vendor at or under 100 AED, **or** a trusted peer (trust 70+, paid before, account 14+ days) at or under 30 AED, **and** nothing else failed (fresh, recipient checked, AI confident and low risk, links and ticket fine) | Paid at once. Logged, and **staff can still reverse it** (refund, log kept) |
| **HOLD_FOR_CONFIRMATION** | Anything unsure or risky without hard proof: over a limit, new or untrusted account, first payment, AI unsure or rating risk medium/high, unknown slang, risky link, bad ticket, missing recipient, a tool timed out, stale transaction, no AI answer | **Nothing is paid.** The case is saved as `PENDING_CONFIRMATION` and the agent stops (no polling). The student presses **Confirm** (then paid) or **Cancel** (never paid) |
| **ESCALATE** | Only **hard, code-verified proof**: a prompt-injection attempt, a blocklisted link, a look-alike login page asking for a password, or a recipient with 2+ scam reports. The AI's opinion alone can never escalate | **Nothing is paid. The money stays held until staff decide.** Staff press **Release** (then paid) or **Confirm scam** (cancelled, never paid). The wallet is **never** frozen: only this one payment waits |

Safety rules that hold in every case:
* There is **no "freeze wallet" or "block forever" function** anywhere in the code.
* Missing data, low confidence, timeouts and AI failures lead to **HOLD**, never to a block.
* Only a human rejects a payment: the student (Cancel) or staff (Confirm scam). Code only clears, holds or escalates.
* Every change of state goes through **one** function, `db.update_payment_state()`, in a single SQLite transaction with rollback, after re-checking the rules. That includes reversals.
* Every input, tool call, AI vote, decision and approver is logged; nothing is ever deleted (a what-if re-run marks the old case `REVERSED` and keeps its log).

## Phases (all completed)
1. Setup, schemas, database, seed data (`config.py`, `src/schemas.py`, `src/db.py`, `src/seed.py`)
2. Tools, guards, unit tests (`src/tools.py`, `src/guards.py`, `tests/test_guards.py`)
3. LLM client with fallbacks, workflow, memory, terminal demo (`src/llm_client.py`, `src/agent.py`, `cli.py`)
4. Dashboard UI (`app.py`, `static/`)
5. Stretch A: URL checker (`src/link_checker.py`, `fake_sites/`)
6. Stretch B: CV ticket check (`src/vision.py`). C: staff dashboard. D: scam alert broadcast.
7. Extras: AI council with weighted votes, scorecard, what-if panel, Buddy helper, light/dark mode, JSON log export.

## Human checkpoints (do these yourself)
1. Put API keys in `.env` (never in chat or code). Check the sidebar dots turn green.
2. Run `python -m pytest -q`: all tests should pass.
3. Run `python cli.py --demo`: 16/16 should pass, with the real AI too.
4. Click through every scenario in the dashboard and practise the demo script in README.md.
5. Use the What-if panel and the Rules page if a judge asks "what if".

## Assumptions (confirm or change)
* Peer auto-clear limit 30 AED, trust score of at least 70, and the student must have paid this person before.
* Vendor auto-clear limit 100 AED.
* AI confidence below 0.6 means HOLD.
* ESCALATE only on code-verified evidence (injection, blocklist, lookalike + password form, 2+ scam reports). The AI's opinion alone never escalates.
* After ESCALATE the money stays held until staff decide; a held payment never expires into "paid".
* Staff review time is 4 minutes per flagged payment (for the hours-saved chart).
* Transactions older than 24 h are stale, so HOLD.
