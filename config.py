"""
config.py - every rule value the CODE guard uses lives here.

Change a number, restart the app (or use the RULES tab in the dashboard to change
it live), and the routing changes. The LLM never reads or changes these values.
"""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DB_PATH = DATA_DIR / "campus_wallet_logs.sqlite"
FAKE_SITES_DIR = BASE_DIR / "fake_sites"
TICKETS_DIR = DATA_DIR / "tickets"

# ---------------------------------------------------------------------------
# RULES (the dashboard RULES tab can override these at runtime; see RULE_LIMITS)
# ---------------------------------------------------------------------------
DEFAULT_RULES = {
    # Peer-to-peer transfers at or below this amount CAN auto-clear, but only when
    # the recipient is a trusted peer the student has paid before.
    "PEER_AUTO_CLEAR_MAX_AED": 30,
    # A peer needs at least this trust score (0-100) to auto-clear.
    "PEER_TRUST_MIN": 70,
    # Verified campus vendors (canteen, bookstore) auto-clear up to this amount.
    "VENDOR_AUTO_CLEAR_MAX_AED": 100,
    # If the AI's confidence is below this, code HOLDs (the AI is "unsure").
    "MIN_AI_CONFIDENCE": 0.60,
    # Accounts younger than this many days count as "new".
    "NEW_ACCOUNT_DAYS": 14,
    # Transactions older than this many minutes are "stale" and get HOLD.
    "FRESHNESS_MAX_MINUTES": 24 * 60,
    # Minutes a human spends reviewing one flagged payment by hand.
    # Used for the "staff hours saved" chart.
    "MANUAL_REVIEW_MINUTES": 4,
    # Smart mode: if the first AI's confidence is below this (or it rates risk medium/high,
    # or it lists words it didn't understand), the council is called for a second opinion.
    "COUNCIL_TRIGGER_CONFIDENCE": 0.80,
    # ---- Round 2 curveballs ----
    # HS-1.1 split payments: total sent to ONE recipient within this many minutes...
    "SPLIT_WINDOW_MINUTES": 60,
    # ...may not go over this many AED before the next payment is held.
    "SPLIT_TOTAL_LIMIT_AED": 100,
    # HS-1.4 after a student confirms a held payment, they can cancel for this many seconds.
    "CANCEL_WINDOW_SECONDS": 120,
    # HS-1.5 students younger than this need a guardian's approval...
    "GUARDIAN_MIN_AGE": 16,
    # ...for any peer transfer above this many AED.
    "GUARDIAN_LIMIT_AED": 100,
    # ---- Round 3 ----
    # A payment waiting for a person (student or guardian) is cancelled after this many minutes with no answer.
    # Safe default: nothing is paid. Escalated cases stay with staff.
    "APPROVAL_TIMEOUT_MINUTES": 30,
    # Students younger than this can have a weekly budget set by their guardian (Guardian section).
    "BUDGET_MAX_AGE": 16,
}

# Allowed range for each rule, so the live editor cannot set nonsense values.
RULE_LIMITS = {
    "PEER_AUTO_CLEAR_MAX_AED": (0, 500),
    "PEER_TRUST_MIN": (0, 100),
    "VENDOR_AUTO_CLEAR_MAX_AED": (0, 2000),
    "MIN_AI_CONFIDENCE": (0.0, 1.0),
    "NEW_ACCOUNT_DAYS": (0, 365),
    "FRESHNESS_MAX_MINUTES": (1, 60 * 24 * 30),
    "MANUAL_REVIEW_MINUTES": (1, 60),
    "COUNCIL_TRIGGER_CONFIDENCE": (0.0, 1.0),
    "SPLIT_WINDOW_MINUTES": (1, 24 * 60),
    "SPLIT_TOTAL_LIMIT_AED": (1, 5000),
    "CANCEL_WINDOW_SECONDS": (10, 600),
    "APPROVAL_TIMEOUT_MINUTES": (1, 24 * 60),
    "BUDGET_MAX_AGE": (0, 25),
    "GUARDIAN_MIN_AGE": (10, 21),
    "GUARDIAN_LIMIT_AED": (0, 5000),
}

RULES = dict(DEFAULT_RULES)  # live copy; guards.py reads from this


def rule(name):
    return RULES[name]


# ---------------------------------------------------------------------------
# Agent limits (stop runaway loops and quota burn)
# ---------------------------------------------------------------------------
MAX_AGENT_STEPS = 5          # AI may ask for tools at most 5 times per case
TOOL_TIMEOUT_SECONDS = 1.5   # a tool slower than this is treated as "timed out"
MAX_MESSAGE_CHARS = 1000     # longer messages are cut before the AI sees them

# ---------------------------------------------------------------------------
# LLM provider chain (tried in order). Keys come from .env, never from code.
# ---------------------------------------------------------------------------
# Model names change over time: Groq retired its Llama 3 models, so the Groq slots now use OpenAI's
# open GPT-OSS models (checked working on 20 Nov 2026). The ids "groq70" / "groq8" are kept so .env
# and the council weights don't need changing: groq70 = the big Groq model, groq8 = the fast one.
# "extra" is sent with each request: GPT-OSS models "think" first, so we ask for low effort to stay fast.
PROVIDERS = [
    # Ollama: qwen3.5:9b is the most accurate model that fits a 16 GB laptop without a graphics card
    # (newer than qwen3, ~7 GB). If it's too slow, use "qwen3.5:4b" instead (change both lines).
    {"name": "Ollama qwen3.5:9b", "id": "ollama", "url": "http://127.0.0.1:11434/v1",
     "key_env": None, "model": "qwen3.5:9b", "timeout": 60, "max_tokens": 800,
     "extra": {"reasoning_effort": "none"}},   # no long "thinking"; 60 s timeout = the TechX manual's limit for local models
    {"name": "Groq GPT-OSS 120B", "id": "groq70", "url": "https://api.groq.com/openai/v1",
     "key_env": "GROQ_API_KEY", "model": "openai/gpt-oss-120b", "timeout": 30, "max_tokens": 1500,
     "extra": {"reasoning_effort": "low"}},
    {"name": "Groq GPT-OSS 20B", "id": "groq8", "url": "https://api.groq.com/openai/v1",
     "key_env": "GROQ_API_KEY", "model": "openai/gpt-oss-20b", "timeout": 30, "max_tokens": 1500,
     "extra": {"reasoning_effort": "low"}},
    # Gemini: try 3.5 Flash first; if Google says it's busy (503) or the free quota is used up (429),
    # switch straight to 3.5 Flash-Lite, which has its own separate free quota and answers in ~2 s.
    {"name": "Gemini Flash", "id": "gemini",
     "url": "https://generativelanguage.googleapis.com/v1beta/openai/",
     "key_env": "GEMINI_API_KEY", "model": "gemini-3.5-flash", "fallback_models": ["gemini-3.5-flash-lite"],
     "timeout": 12, "max_tokens": 1500},
]
# Round 3 governance: a PIN per role (set real ones in .env for a pilot; these demo PINs are shown on screen).
ROLE_PINS = {"student": os.getenv("STUDENT_PIN", "1111"), "guardian": os.getenv("GUARDIAN_PIN", "2222"),
             "staff": os.getenv("STAFF_PIN", "3333")}
SHOW_DEMO_PINS = os.getenv("SHOW_DEMO_PINS", "true").lower() == "true"
# Signs the session cookie so a browser can't fake its role. Set FLASK_SECRET in .env / on Render.
SECRET_KEY = os.getenv("FLASK_SECRET") or os.urandom(24).hex()
# Round 3 rate limits per visitor per minute. On Render the visitor's IP comes from X-Forwarded-For.
RATE_LIMITS = {"agent_per_min": int(os.getenv("RATE_AGENT_PER_MIN", "30")),
               "signin_per_min": int(os.getenv("RATE_SIGNIN_PER_MIN", "8")),
               "api_per_min": int(os.getenv("RATE_API_PER_MIN", "300"))}
TRUST_PROXY = os.getenv("TRUST_PROXY", "0") == "1"

# Round 3 cost estimate: USD per 1 million tokens (input, output), from public price lists checked 21 Nov 2026.
# Groq GPT-OSS 120B $0.15 / $0.60, GPT-OSS 20B $0.075 / $0.30, Gemini 3.5 Flash $1.50 / $9.00 (paid tier;
# the free tier costs $0). Ollama runs on your own computer: $0. Prices change often: re-check before quoting.
PRICES_PER_MTOK = {"groq70": (0.15, 0.60), "groq8": (0.075, 0.30), "gemini": (1.50, 9.00), "ollama": (0.0, 0.0)}

# Round 3: total time the AI chain may use for one answer. A provider whose timeout is longer than the time left is
# skipped (the local Ollama model needs ~110 s on this laptop, so online it is only used if you raise this in .env).
AI_CHAIN_BUDGET_SECONDS = float(os.getenv("AI_CHAIN_BUDGET_SECONDS", "30"))

# Comma-separated provider ids to use, in order, e.g. "groq70,groq8,gemini,ollama".
LLM_ORDER = [p.strip() for p in os.getenv("LLM_ORDER", "groq70,groq8,gemini,ollama").split(",") if p.strip()]
# If every LLM fails, use the offline keyword analyzer (clearly labelled, NOT an LLM)
# so the demo still runs without Wi-Fi. Set to "false" to get a pure HOLD instead.
USE_OFFLINE_ANALYZER = os.getenv("USE_OFFLINE_ANALYZER", "true").lower() == "true"
# AI mode (switchable live from the dashboard sidebar):
#   "chain"   = ask ONE provider (Groq first, Ollama last); if it fails, try the next one
#   "smart"   = ask ONE provider first; ONLY if its answer is unsure or risky, call the council
#               (the default: the council's extra cost is only paid for the hard cases)
#   "council" = always ask every member below IN PARALLEL, merge their votes with Python rules,
#               then the judge model (Ollama by default) writes one plain-language overview.
AI = {"mode": os.getenv("AI_MODE", "council")}
# Ollama is the offline BACKUP only (last in LLM_ORDER): on a laptop CPU one vote takes ~110 s, far over
# the 30 s council limit. To put it back in the council: COUNCIL_MEMBERS=groq70,gemini,ollama in .env.
COUNCIL_MEMBERS = [p.strip() for p in os.getenv("COUNCIL_MEMBERS", "groq70,gemini").split(",") if p.strip()]
COUNCIL_JUDGE = os.getenv("COUNCIL_JUDGE", "groq8")
# If the judge (Ollama) is not installed or failed recently, the next ready one writes the summary instead.
COUNCIL_JUDGE_FALLBACKS = ["groq8", "groq70", "gemini"]
# How much each model's vote counts. Groq and Gemini are the big, strong models (2 votes each);
# Ollama runs on the laptop and is smaller (1 vote). Any provider not listed counts 1.
COUNCIL_WEIGHTS = {"groq70": 2, "groq8": 2, "gemini": 2, "ollama": 1}
# The council must finish within this many seconds. A vote that is later is ignored; a late
# overview doesn't hold up the decision and is added to the log when it arrives.
COUNCIL_DEADLINE_SECONDS = 30
# Share of the vote weight that must agree with the merged risk level. Below this, the models
# "disagree" and confidence is capped (-> HOLD). With weights 2/2/1, Ollama alone disagreeing is
# 1/5 = 20% dissent: noted in the log, but not enough to force a hold on its own.
COUNCIL_AGREEMENT_MIN = 0.8
# Confidence cap used when the models disagree. It is below MIN_AI_CONFIDENCE on purpose.
COUNCIL_DISAGREE_CONFIDENCE = 0.5
# Tests set this to skip all network LLMs.
FORCE_OFFLINE = os.getenv("PP_FORCE_OFFLINE", "0") == "1"

# ---------------------------------------------------------------------------
# Synthetic "internet" for the URL checker. We NEVER visit real sites.
# Domains use the reserved .example TLD so they can't be real.
# ---------------------------------------------------------------------------
TRUSTED_DOMAINS = ["pocketpay.example", "frontrowfest.example", "campus.example"]
TICKET_SIGNING_SECRET = os.getenv("TICKET_SIGNING_SECRET", "techx-demo-secret")
