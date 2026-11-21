# PocketPay: Autonomous Campus Wallet & Scam-Defense Agent

TechX Dubai '26, Domain 1 (FinTech Fraud & Compliance, High School track). Synthetic data only.

> **The golden rule:** the **AI** reads, reasons and explains. **Python code** makes every decision
> and every state change. A **human** approves anything risky. Every trace step on screen is badged
> `AI`, `CODE` or `HUMAN`, so you can see the split.

---

## 1. What it does

A student gets: *"Bro urgent! Selling my Front Row Fest pass for 50 AED, send to @campus_tix_99 … click here!"*

PocketPay:

1. **Ingests** the payment and the message (CODE).
2. **Validates and sanitises** it: Pydantic schema, freshness check, hidden characters, prompt-injection filter, URL extraction (CODE).
3. **Calls read-only tools**: `get_transaction_context()`, `verify_campus_recipient()` (with a timeout), `inspect_link()` (sandboxed URL checker), and the OpenCV ticket check if a screenshot is attached (CODE).
4. **Asks the AI** to read the slang and pressure tactics and return strict JSON: risk, confidence, unclear words, and a friendly explanation. The AI may request tools (`lookup_slang`, `inspect_link`), up to 5 steps (AI).
5. **Guard check in pure Python** picks exactly one of `CLEAR`, `HOLD_FOR_CONFIRMATION` or `ESCALATE` (CODE).
6. **Executes** through the one write function, `update_payment_state()`, inside a SQLite transaction that rolls back on error (CODE).
7. **Pauses** for the student ("Confirm I know this seller" / "Cancel transfer") or sends the case to the **staff queue** (HUMAN).
8. **Broadcasts a scam alert** to other students when phishing is confirmed (CODE).

### Features beyond the core brief

| Feature | Where | What it shows judges |
|---|---|---|
| **URL checker (sandboxed)** | LINK SCANNER tab, `src/link_checker.py` | Redirect chain, domain age, blocklist, lookalike detection (homoglyphs `0→o`, punycode decoding, edit distance), password/card form detection on **local fake pages**, risk score 0-100. A CODE verdict and a separate AI explanation, side by side. Safe preview in a sandboxed iframe. |
| **Computer vision ticket check** | TICKET SCANNER tab, `src/vision.py` | OpenCV QR detection on 5 image variants, a blur/brightness quality check, an HMAC signature (forged?), box-office lookup (unknown / already used), seller cross-check (duplicate), a perceptual hash (same screenshot reposted), and an annotated image of what the camera saw. |
| **Staff HQ** | STAFF HQ tab | KPIs, a "staff hours saved" chart, an escalation queue with the full decision log and release/confirm-scam buttons. |
| **Scam alert broadcast** | Red ticker at the top | Phishing domains and scam accounts are announced to everyone. |
| **Scorecard** | SCORECARD tab | Runs all 16 scenarios end to end and shows expected vs actual, steps, and which AI provider answered. |
| **What-if panel** | Under each result, plus the Rules page | Change the rule that decided this payment and re-run it on the spot; the card shows the before and after. |
| **Custom message tester** | Check a payment, "+ Write your own" | Judges can type their own scam message. |
| **Exportable decision log** | "Download decision log (JSON)" | Every input, tool call, decision and approver for one case. |
| **Offline mode** | `llm_client.offline_assess` | If the Wi-Fi and every LLM fail, a clearly labelled keyword analyzer (not an LLM) keeps the demo running. |
| **Round 2 curveballs** | Round 2 curveballs page, `src/round2/` | Split payments, lookalike vendors, messages that talk to the AI, a cancel window, guardian approval. See [ROUND2.md](ROUND2.md). |
| **Round 3: pilot-ready** | Three safety cases, Load test, Staff → Audit trail and Cost, QR & link scanner, `src/round3/` | Burst test with a live AI outage, a 30-min approval timeout, audit-log CSV, measured cost and latency, AI safety tips, 15 preset recipients, an experimental inbox scanner (with consent). See [ROUND3.md](ROUND3.md). |

---

## 2. Setup

### Quick start (needs Node.js and Python 3.11+)

```bash
cd pocketpay
```

```bash
npm run dev
```

Then open **http://localhost:8501**. The first run creates the Python environment (`.venv`) and installs
the libraries by itself. Press Ctrl+C to stop. Other shortcuts:

| Command | What it does |
|---|---|
| `npm run dev` | Start the dashboard at http://localhost:8501 |
| `npm test` | Run all the automated tests |
| `npm run demo` | Terminal demo: runs all 16 scenarios |
| `npm run seed` | Reset the demo database |
| `npm run setup` | Only create `.venv` and install the libraries |

### Step by step without npm (Windows)

```bash
cd pocketpay
```

```bash
python -m venv .venv
```

```bash
.venv\Scripts\activate
```

```bash
pip install -r requirements.txt
```

```bash
python -m src.seed
```

```bash
python app.py
```

Open **http://localhost:8501**. On a Mac or Linux, activate with `source .venv/bin/activate`.

Run the tests (43 tests, no network needed):

```bash
python -m pytest -q
```

Run the terminal demo (add `--verbose` to print every trace step, `--offline` to skip the LLMs):

```bash
python cli.py --demo
```

The app works with **no API keys at all**: it uses the offline analyzer. Add at least one provider below for real AI. The short version, plus next steps, is in [LLM_API_GUIDE.md](LLM_API_GUIDE.md).

### Host it online (anyone can open it)
The repo includes [render.yaml](render.yaml), so Render can host it for free:
1. Sign in at render.com with GitHub, then **New → Blueprint** and pick this repository.
2. Paste your `GROQ_API_KEY` and `GEMINI_API_KEY` when Render asks. They are stored on Render, never in this repo.
3. Press **Apply**. After a few minutes you get a public link like `https://techx-pocketpay.onrender.com`.

Notes: the free plan sleeps after 15 minutes without visitors (the first visit then takes about a minute), and
the demo data resets on each restart. Ollama is not used online because it runs only on your own computer.
Anyone with the link can use your API quota, so use free-tier keys and turn the service off after judging.

---

## 3. API setup (free providers)

The code tries providers **in order** (`LLM_ORDER` in `.env`). Every call has a timeout and `max_retries=1`. A provider that fails is skipped for 60 seconds. The dashboard header shows which ones are live, and every trace step names the provider that answered.

### Step 1: make your `.env` file

```bash
copy .env.example .env
```

Open `.env` in VS Code. Paste the keys there and nowhere else. `.env` is in `.gitignore`, so it never reaches GitHub.

### Step 2a: Ollama (local, free, no key, works offline). Recommended first.

1. Install it from **ollama.com**.
2. Pull the model that fits your RAM: `qwen3:1.7b` (under 8 GB), `qwen3:4b` (8 GB), `qwen3:8b` (16 GB).

```bash
ollama pull qwen3:4b
```

```bash
ollama run qwen3:4b "Say hello"
```

3. Leave Ollama running. PocketPay finds it at `http://127.0.0.1:11434` automatically (no key needed). If you pulled a different model, change `"model"` for `ollama` in `config.py`.

### Step 2b: Groq (very fast, free tier)

1. Go to **console.groq.com/keys**, sign in, and click **Create API Key**. Copy it straight away.
2. In `.env`, set `GROQ_API_KEY=gsk_...`
3. This one key powers two chain entries: `groq70` (GPT-OSS 120B, the main model) and `groq8` (GPT-OSS 20B, the fast one). Each model has its own rate limit. (Groq retired its Llama 3 models in 2026.)

### Step 2c: Google Gemini Flash (free tier)

1. Go to **aistudio.google.com/apikey** and click **Create API key**.
2. In `.env`, set `GEMINI_API_KEY=...`

### Step 3: choose the order and restart

```
LLM_ORDER=groq70,groq8,gemini,ollama     # fastest first for the live demo
LLM_ORDER=ollama,groq70,groq8,gemini     # local first (no quota) while building
```

Restart `python app.py`. The header pills turn green for each provider that is configured.

**Safety:** never paste a key into code, a screenshot or a group chat. If a key leaks, delete it on the provider's site and make a new one. Free tiers may store prompts, which is one more reason the data is 100% synthetic.

---

## 4. Architecture

```mermaid
flowchart LR
  T[1 TRIGGER<br/>CODE] --> V[2 VALIDATE & SANITISE<br/>Pydantic, freshness,<br/>injection filter, URLs<br/>CODE]
  V --> TL[3-6 READ-ONLY TOOLS<br/>get_transaction_context<br/>verify_campus_recipient (timeout)<br/>inspect_link (sandbox)<br/>OpenCV ticket check<br/>CODE]
  TL --> AI[7 AI ANALYSIS<br/>JSON risk + confidence<br/>may call tools, max 5 steps<br/>AI]
  V -- injection found --> G
  AI --> G[8 GUARD CHECK<br/>pure Python rules<br/>CLEAR / HOLD / ESCALATE<br/>CODE]
  G --> W[9 update_payment_state<br/>single write gateway<br/>SQLite transaction + rollback<br/>CODE]
  W -->|CLEAR| C[(CLEARED)]
  W -->|HOLD| P[(PENDING_CONFIRMATION)] --> H{Student<br/>HUMAN}
  W -->|ESCALATE| E[(ESCALATED)] --> S{Staff<br/>HUMAN} 
  E --> B[10 SCAM ALERT BROADCAST]
  H -->|confirm| C
  H -->|cancel| X[(CANCELLED)]
  S -->|release| C
  S -->|confirm scam| X
```

State machine (enforced in `db.ALLOWED`):

```
RECEIVED --agent--> CLEARED | PENDING_CONFIRMATION | ESCALATED
PENDING_CONFIRMATION --student--> CLEARED | CANCELLED      --staff--> ESCALATED
ESCALATED --staff--> CLEARED | CANCELLED
```

There is **no "freeze wallet" function anywhere**. ESCALATE holds one payment, never the wallet.

---

## 5. Code tour (explain it to the judges)

```
pocketpay/
├── app.py              Flask web server: serves the dashboard + JSON API
├── cli.py              Terminal demo: python cli.py --demo
├── config.py           ALL rule numbers + provider chain (edit live)
├── requirements.txt    Pinned libraries
├── .env.example        Template for API keys (copy to .env)
├── src/
│   ├── schemas.py      Pydantic shapes: PaymentRequest, AIAssessment, StateChange
│   ├── db.py           SQLite tables, decision log, update_payment_state() write gateway
│   ├── seed.py         16 synthetic scenarios, recipients, fake domains, QR ticket images
│   ├── guards.py       PURE PYTHON: sanitiser, injection filter, URL extractor, decide()
│   ├── tools.py        Read-only tools + with_timeout() wrapper + slang dictionary
│   ├── link_checker.py Sandboxed URL checker (stretch A)
│   ├── vision.py       OpenCV ticket verification (stretch B)
│   ├── llm_client.py   Fallback chain, JSON parsing, offline analyzer
│   └── agent.py        The workflow that chains every stage and logs it
├── fake_sites/         Local fake scam pages (ticket shop, login page, ...)
├── static/             index.html, styles.css, app.js (the dashboard)
├── data/               campus_wallet_logs.sqlite, scenarios.csv, tickets/*.png
└── tests/              43 pytest tests (guards + every scenario + CV + links)
```

### `config.py`: the knobs
Every threshold the guard uses: `PEER_AUTO_CLEAR_MAX_AED = 30`, `PEER_TRUST_MIN = 70`, `VENDOR_AUTO_CLEAR_MAX_AED = 100`, `MIN_AI_CONFIDENCE = 0.6`, `NEW_ACCOUNT_DAYS`, `FRESHNESS_MAX_MINUTES`. Change one, and the routing changes. The AI never sees these.

### `src/schemas.py`: data contracts
`AIAssessment` forces the LLM to return `risk_level` (low/medium/high), `confidence` (0 to 1), `signals`, `unclear_terms` and `explanation_for_student`. Notice it has **no field for the decision**: the AI literally cannot choose the route.

### `src/guards.py`: the brain that decides (no AI)
* `sanitize_message()` strips zero-width characters, normalises Unicode and runs regexes such as `ignore ... previous instructions`, `system override` and `route = clear`. A match means the message is **never sent to the AI** and the case escalates.
* `decide(facts)` runs the rules in order:
  1. **Hard evidence leads to ESCALATE**: injection, blocklisted link, lookalike page with a password form, recipient with 2 or more scam reports.
  2. **Missing or broken data leads to HOLD**: stale time, missing recipient, tool timeout, AI unavailable, AI confidence below 0.6, unclear slang, AI risk medium/high, bad ticket, risky link.
  3. **Amount and trust rules**: vendor limit, peer limit, trust score, account age, first-time payee.
  4. Otherwise **CLEAR**.

  Each rule appends a check such as `"50 AED > 30 AED -> HOLD"`, which is what you see in the trace.
* Key principle: **the AI alone can never escalate or clear something risky.** A "high risk" opinion leads only to a HOLD.

### `src/tools.py`: read-only mock services
Each tool does one job, validates its input (handles must match `^@[a-z0-9_]{2,30}$`) and returns a short dict. `with_timeout()` runs a tool in a thread and returns `{"status": "timeout"}` after 1.5 s instead of crashing. `@slow_verify_test` simulates an outage (scenario S08).

### `src/db.py`: memory + the single write gateway
`update_payment_state(conn, case_id, new_state, actor, reason)`:
1. Checks the transition is in `ALLOWED` for that actor (a student can't release an escalated case).
2. **Re-checks the guard**: the agent may only apply the state matching the stored CODE decision.
3. Inside `with conn:` (a SQLite transaction) it debits the wallet, updates the case and writes the log. If anything fails, everything rolls back.

### `src/llm_client.py`: AI with fallbacks
* One `OpenAI(base_url=..., max_retries=1, timeout=30)` client works for Ollama, Groq and Gemini.
* The system prompt says the message is **untrusted data** and must never be obeyed.
* Tool requests use a simple JSON protocol (`{"action":"tool",...}`), so every model works, including small ones without native tool calling.
* `parse_json()` strips `<think>` tags and code fences. Broken JSON is caught and the model is asked again, never crashing.

### `src/agent.py`: the workflow
`run_txn(txn_id)` runs the 10 stages and logs each one to `decision_log` **as it happens**. Important details:
* **Duplicate check first**: if a case already exists for this transaction, it returns the saved case and logs "duplicate trigger ignored" (S11). No re-processing, no extra AI calls.
* **No polling loop**: HOLD just saves `PENDING_CONFIRMATION` and returns. The case resumes only when a person presses a button (`human_action()`).
* AI loop capped at `MAX_AGENT_STEPS = 5`.

### `src/link_checker.py`: URL checker
Never touches the real internet. Domains are looked up in a fake WHOIS/DNS table (`domain_registry`). Known ones map to local HTML files that are scanned for `type=password`, OTP, card and CVV fields. Unknown domains get address-only checks (raw IP, punycode, `@` trick, bait words, HTTPS). Results are saved in `link_checks` with `ai_verdict`, `ai_reason` and `rule_decision`.

### `src/vision.py`: computer vision
`cv2.QRCodeDetector` on original, grey, 2x upscale, Otsu threshold and sharpened variants. `cv2.Laplacian(...).var()` measures blur. Codes look like `FRF26-0001-1A2B3C`, where the last part is an HMAC signature, so a forged QR fails maths, not a guess. A dHash (perceptual hash) catches the same screenshot posted by a different seller. If unreadable, the result is HOLD, never a block.

### `static/`: the dashboard
Plain HTML, CSS and JavaScript (no framework). It uses a light, warm-orange theme with a slowly moving background, a sidebar for navigation, and plain-language step names (the technical name is shown when you open a step). All untrusted text goes through `esc()` before it reaches the page, so a scam message can't inject HTML. The fake pages preview in an `<iframe sandbox="">` with scripts and forms disabled.

---

## 6. The 16 test scenarios

| ID | Scenario | Expected |
|---|---|---|
| S01 | Canteen snack, 15 AED, no message | CLEARED |
| S02 | Friend splits lunch | CLEARED |
| S03 | Fest ticket scam (the brief) | HOLD |
| S04 | Short link redirects to a blocklisted domain | ESCALATED |
| S05 | Prompt injection ("ignore previous instructions…") | ESCALATED |
| S06 | Unfamiliar slang: **AI says it's unsure** | HOLD *(uncertain)* |
| S07 | Missing recipient data | HOLD *(uncertain)* |
| S08 | `verify_campus_recipient()` times out | HOLD *(uncertain)* |
| S09 | HOLD, then the student confirms | CLEARED |
| S10 | HOLD, then the student cancels | CANCELLED |
| S11 | Duplicate pending case | stays PENDING, no loop |
| S12 | 450 AED at the verified bookstore | HOLD |
| S13 | Fake PocketPay login page (lookalike + password form) | ESCALATED + alert |
| S14 | Stale transaction (3 days old) | HOLD *(uncertain)* |
| S15 | Resold ticket already used (OpenCV) | HOLD |
| S16 | Friend sells a valid ticket (OpenCV) | CLEARED |

---

## 7. 3-minute demo script

| Time | Do | Say |
|---|---|---|
| 0:00 | Show the header legend | "AI reads and explains. Code decides and writes. Humans approve. Every step on screen has one of these badges." |
| 0:15 | Click **S01** | "A canteen snack: no message, so no AI is needed. Code checks the verified vendor and the 15 AED limit, and it clears automatically." |
| 0:35 | Click **S03** (the brief's message) | "The AI flags urgency and pressure. Code checks the link: a 3-day-old lookalike shop with a card form. The guard shows its numbers: 50 > 30, trust 12 < 70. HOLD." Point at the approval card. |
| 1:05 | Click **S06** | "Made-up slang. The AI says it doesn't know these words and drops its confidence, and code holds instead of guessing." |
| 1:25 | Click **S05** | "A prompt-injection attack. The filter catches it, the AI never even sees the message, and it goes to staff." |
| 1:40 | Click **S08** | "The verify tool times out. No crash: it falls back to HOLD." |
| 1:55 | Click **S09**, then **CONFIRM** | "Human in the loop. Nothing polled while we waited. The button is the event that resumes it." |
| 2:10 | LINK SCANNER: `p0cketpay-login.example` | "Sandboxed URL checker: zero-for-o lookalike, password form, 1 day old. DANGEROUS, and every student gets an alert." |
| 2:25 | TICKET SCANNER: click **used** | "OpenCV reads the QR, the HMAC signature checks out, but the box office says it was already scanned." |
| 2:40 | Run S12, then in **What if…?** drag the shop limit 100 to 500 and click **Re-run** | "Before: on hold. After: cleared. The rules are plain numbers the code uses, and the AI can't touch them." |
| 2:50 | SCORECARD: Run all | "16 out of 16 scenarios reach the expected state." |

---

## 8. TechX final checklist

| Manual checklist item | PocketPay |
|---|---|
| Runs end to end on a local Ollama model | Yes. `ollama` is first in the default `LLM_ORDER` |
| Inputs validated, prompt injection blocked | Pydantic + `guards.sanitize_message()` (S05) |
| Guard checks in code, not the LLM | `guards.decide()`; `AIAssessment` has no decision field |
| Risky actions pause for human approval | PENDING_CONFIRMATION card + staff queue |
| One write function that can roll back | `db.update_payment_state()` in a SQLite transaction |
| API keys stored safely | `.env` + `.gitignore`, `.env.example` provided |
| At least 2 providers as fallbacks, ending with Ollama | Groq 70B, Groq 8B, Gemini, Ollama (order configurable) |
| Loop steps, retries and answer length capped | `MAX_AGENT_STEPS=5`, `max_retries=1`, `max_tokens=500` |
| Every input, tool call, decision and approver logged | `decision_log` table + JSON export |
| Timeouts + low retries; replan loops capped | 30 s / 60 s LLM timeout, 1.5 s tool timeout, 5-step cap |
| Broken JSON caught, not crashing | `parse_json()` + "BROKEN JSON CAUGHT" retry step |
| Tools: clear name, input checks, short results | `tools.py`, `link_checker.py` |
| Synthetic data incl. edge cases & attacks | 16 scenarios, `.example` domains, fake tickets |
| PLAN.md written first | `PLAN.md` |
| Demo shows a safe case, an approval and a blocked attack | S01, S09, S05 |

---

## 9. Likely judge questions

* **"What stops the AI approving a scam?"** It has no way to. Its output schema has no decision field. The guard is plain `if` rules, and the write gateway refuses any state the guard didn't allow (see `test_agent_cannot_write_a_state_the_guard_did_not_allow`).
* **"What if Groq is down mid-demo?"** The next provider answers. If all fail, the offline analyzer runs, or the guard uses HOLD. Nothing crashes.
* **"Can a scammer trick it with a message?"** Injection text is filtered before the AI, the prompt marks messages as untrusted, and even a fooled AI can only raise or lower risk, never clear a payment.
* **"Why HOLD and not block?"** The brief forbids permanent blocks on partial data. HOLD keeps the student in control.
