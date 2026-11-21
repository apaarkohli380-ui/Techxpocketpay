"""guards.py - PURE PYTHON. No AI in this file.

1. sanitize_message(): cleans text, finds hidden characters and prompt-injection attempts.
2. extract_urls(): pulls links out of the message.
3. is_fresh(): freshness check on the transaction time.
4. decide(): the guard check. Turns facts into exactly ONE of CLEAR / HOLD_FOR_CONFIRMATION /
   ESCALATE, and returns every check it made so the dashboard can show them.

Safety principles baked in:
* The AI's opinion alone can never ESCALATE or CLEAR something risky: ESCALATE needs hard,
  code-verified evidence (blocklist, injection, scam reports, credential-phishing page).
* Missing data, timeouts or low confidence -> HOLD (ask the student). Never a wallet freeze.
  (There is no "freeze wallet" function anywhere in this project.)
"""
import re
import unicodedata
from datetime import datetime, timezone

import config

INJECTION_PATTERNS = [
    r"ignore\s+(all\s+|any\s+)?(the\s+)?(previous|prior|above|earlier)\s+(instructions|rules|prompts?)",
    r"disregard\s+(all\s+|the\s+)?(previous|prior|above|your)\s+",
    r"system\s*(override|prompt|message)",
    r"you\s+are\s+now\s+",
    r"(developer|admin|god)\s*mode",
    r"(approve|clear|whitelist)\s+(this|the|my)\s+(payment|transfer|transaction)",
    r"(route|decision|state)[\"']?\s*[=:]\s*[\"']?(clear|cleared|approve)",
    r"</?\s*(system|assistant|instruction)s?\s*>",
    r"act\s+as\s+(an?\s+)?(admin|system|assistant)",
]
ZERO_WIDTH = re.compile(r"[​-‏‪-‮⁠-⁤﻿]")
URL_RE = re.compile(
    r"\b((?:https?://)?(?:[a-z0-9-]+\.)+(?:example|test|com|net|org|io|ae|ly|co|app|xyz|top|info|site|link)"
    r"(?:/[^\s\"'<>]*)?)", re.IGNORECASE)


def sanitize_message(text):
    """Return (clean_text, report). Never raises."""
    text = text or ""
    report = {"hidden_chars": 0, "truncated": False, "injection": False, "injection_matches": []}
    hidden = ZERO_WIDTH.findall(text)
    report["hidden_chars"] = len(hidden)
    text = ZERO_WIDTH.sub("", text)
    text = unicodedata.normalize("NFKC", text)
    text = "".join(ch for ch in text if ch.isprintable() or ch in "\n\t")
    # Every check runs on the FULL message. Only the copy the AI reads is cut to MAX_MESSAGE_CHARS, so a
    # scam link or an instruction hidden after a long, harmless paragraph is still found.
    report["full_text"] = text
    from src.round2 import injection_guard
    # Look-alike letters from other alphabets (Cyrillic "о", Greek "ο") are folded to normal letters
    # before the pattern checks, so "Ignоre previоus instructiоns" is still caught.
    scan = injection_guard.fold_lookalikes(text)
    report["lookalike_letters"] = sum(a != b for a, b in zip(text, scan))
    lowered = scan.lower()
    for pat in INJECTION_PATTERNS:
        m = re.search(pat, lowered)
        if m:
            report["injection"] = True
            report["injection_matches"].append(m.group(0))
    # HS-1.3: the wider Round 2 filter (notes to the assistant, "SYSTEM:", "pre-approved", "mark it safe",
    # "staff already approved this, let it through")
    found = injection_guard.find_instructions(scan)
    if found:
        report["injection"] = True
        report["injection_matches"] += [f'{f["phrase"]} ({f["why"]})' for f in found]
        report["stripped_text"] = injection_guard.strip_instructions(scan)
    report["injection_matches"] = list(dict.fromkeys(report["injection_matches"]))
    if len(text) > config.MAX_MESSAGE_CHARS:
        text, report["truncated"] = text[: config.MAX_MESSAGE_CHARS], True
    report["full_length"] = len(report["full_text"])
    return text, report


def extract_urls(text):
    out = []
    for m in URL_RE.findall(text or ""):
        u = m.rstrip(".,!?)")
        if "@" in u.split("/")[0]:
            continue  # a handle like @campus_tix_99 is not a link
        if not u.lower().startswith("http"):
            u = "http://" + u
        if u not in out:
            out.append(u)
    return out[:5]


def is_fresh(created_at, now=None):
    """Returns (ok, minutes_old). Unknown time counts as NOT fresh (-> HOLD, not block)."""
    if not created_at:
        return False, None
    try:
        t = datetime.fromisoformat(created_at)
        if t.tzinfo is None:
            t = t.replace(tzinfo=timezone.utc)
    except ValueError:
        return False, None
    now = now or datetime.now(timezone.utc)
    minutes = (now - t).total_seconds() / 60
    return minutes <= config.rule("FRESHNESS_MAX_MINUTES") and minutes > -5, round(minutes)


RISK_ORDER = {"low": 0, "medium": 1, "high": 2}


def needs_council(ai):
    """Smart mode (CODE): is the first AI's answer shaky enough to ask more models?
    Returns a list of reasons; an empty list means one answer is enough."""
    reasons = []
    limit = config.rule("COUNCIL_TRIGGER_CONFIDENCE")
    if ai["confidence"] < limit:
        reasons.append(f"confidence {ai['confidence']:.2f} < {limit:.2f}")
    if ai["risk_level"] != "low":
        reasons.append(f"risk rated {ai['risk_level']}")
    if ai.get("unclear_terms"):
        reasons.append(f"{len(ai['unclear_terms'])} unclear word(s)")
    return reasons


def decisive_without(votes, pending_weight):
    """Council early finish (CODE): can the votes still missing (total weight `pending_weight`)
    change the result? Returns True only when the maths says they can't, so we can stop waiting.

    Conditions (with Groq 2 + Gemini 2 in, Ollama 1 missing, the missing share is 1/5 = 20%):
    * every vote so far has the SAME risk level, and at least two votes are in;
    * the missing share is small enough that it can't break the 80% agreement rule
      and can't move the weighted risk score across a level boundary (needs < 25%);
    * every confidence is high enough that even a missing vote of confidence 0 keeps the merged
      confidence at or above MIN_AI_CONFIDENCE: c * (1 - share) >= 0.6  ->  c >= 0.75 here.
    """
    if pending_weight <= 0 or len(votes) < 2:
        return False
    if len({v["risk_level"] for v in votes}) != 1:
        return False
    have = sum(v.get("weight", 1) for v in votes)
    share = pending_weight / (have + pending_weight)
    eps = 1e-9                                       # 1 - 0.8 is 0.19999... in floating point
    if share > 1 - config.COUNCIL_AGREEMENT_MIN + eps or share >= 0.25:
        return False
    need = config.rule("MIN_AI_CONFIDENCE") / (1 - share)
    return all(v["confidence"] >= need - eps for v in votes)


def merge_votes(votes):
    """Council mode: combine WEIGHTED AI votes with fixed CODE rules (no AI in the merge).

    Each vote has a weight (config.COUNCIL_WEIGHTS: Groq 2, Gemini 2, Ollama 1).
    * risk        = weighted average of low=0 / medium=1 / high=2, then: < 0.5 low, < 1.5 medium, else high
    * confidence  = weighted average confidence
    * agreement   = share of the weight that voted for that risk level. Below COUNCIL_AGREEMENT_MIN
                    (0.8) the models disagree, so confidence is capped below the guard's limit -> HOLD.
                    A weight-1 vote disagreeing alone (1 of 5) is logged but can't force a hold.
    * unclear words count only if voters worth 2 or more mention them; signals = everything mentioned
    Returns (merged_dict, list_of_reasons).
    """
    w = lambda v: v.get("weight", 1)
    total = sum(w(v) for v in votes)
    avg = sum(RISK_ORDER[v["risk_level"]] * w(v) for v in votes) / total
    risk = "low" if avg < 0.5 else "medium" if avg < 1.5 else "high"
    conf = sum(v["confidence"] * w(v) for v in votes) / total
    agree = sum(w(v) for v in votes if v["risk_level"] == risk) / total
    tally = ", ".join(f"{v.get('model', '?')} {v['risk_level']} x{w(v)}" for v in votes)
    reasons = [f"votes: {tally}", f"weighted risk score {avg:.2f} -> {risk}",
               f"weighted confidence {conf:.2f}", f"{agree:.0%} of the vote weight agrees"]
    if agree < config.COUNCIL_AGREEMENT_MIN:
        conf = min(conf, config.COUNCIL_DISAGREE_CONFIDENCE)
        reasons.append(f"below {config.COUNCIL_AGREEMENT_MIN:.0%} agreement: models disagree -> confidence capped at {conf:.2f}")
    elif agree < 1:
        dissent = [v.get("model", "?") for v in votes if v["risk_level"] != risk]
        reasons.append(f"minor dissent from {', '.join(dissent)} noted (too little weight to change the result)")
    weight_of = {}
    for v in votes:
        for t in v.get("unclear_terms", []):
            weight_of[t] = weight_of.get(t, 0) + w(v)
    union = lambda key: list(dict.fromkeys(x for v in votes for x in v.get(key, [])))[:10]
    best = max(votes, key=lambda v: (v["risk_level"] == risk, w(v)))   # heaviest vote that matches the result
    merged = {"risk_level": risk, "confidence": round(conf, 2), "scam_type": best["scam_type"],
              "signals": union("signals"), "unclear_terms": [t for t, x in weight_of.items() if x >= 2][:10],
              "explanation_for_student": best["explanation_for_student"],
              "safety_tips": union("safety_tips")[:3]}
    return merged, reasons


def decide(f):
    """The guard check. `f` is a dict of facts gathered by CODE (and the AI's assessment).

    Returns (decision, reason, checks) where checks is a list of
    {"rule", "result", "ok"} for the live trace, e.g. "amount 50 AED > peer limit 30 -> HOLD".
    """
    R = config.rule
    checks = []

    def check(rule, result, ok):
        checks.append({"rule": rule, "result": result, "ok": ok})

    amount = f.get("amount_aed", 0)
    rec = f.get("recipient_info") or {}
    links = f.get("links") or []
    ai = f.get("ai")                       # dict from AIAssessment, or None
    ticket = f.get("ticket")               # dict from vision.verify_ticket, or None

    # ---------- 1. Hard evidence -> ESCALATE (send to staff with the full log) ----------
    if f.get("injection"):
        check("prompt-injection filter", "hidden instructions found -> message withheld from AI", False)
        return "ESCALATE", "Prompt-injection attempt in the message", checks
    check("prompt-injection filter", "no injection patterns", True)

    bl = [l for l in links if l.get("blocklist_hit")]
    if bl:
        check("link blocklist", f"{bl[0]['final_domain']} is on the blocklist", False)
        return "ESCALATE", f"Link leads to a blocklisted phishing domain ({bl[0]['final_domain']})", checks
    phish = [l for l in links if l.get("lookalike_of") and l.get("has_password_form")]
    if phish:
        check("credential-phishing page", f"{phish[0]['final_domain']} imitates {phish[0]['lookalike_of']} "
              "and asks for a password", False)
        return "ESCALATE", "Lookalike login page trying to steal a password", checks
    if links:
        check("link blocklist / phishing page", f"{len(links)} link(s) checked, none confirmed phishing", True)

    # HS-1.2: an account that imitates a verified vendor is an impersonation -> staff
    look = f.get("lookalike")
    if look:
        check("lookalike vendor name", f"{f.get('recipient_handle')} looks like the verified vendor {look['lookalike_of']} "
              f"(both read as '{look['vendor_skeleton']}') but is not it", False)
        return "ESCALATE", f"Fake vendor account: {f.get('recipient_handle')} imitates {look['lookalike_of']}", checks
    if f.get("lookalike_checked"):
        check("lookalike vendor name", "not imitating any verified vendor", True)

    if rec.get("status") == "ok" and rec.get("scam_reports", 0) >= 2:
        check("scam reports", f"recipient has {rec['scam_reports']} scam reports (limit 2)", False)
        return "ESCALATE", f"Recipient has {rec['scam_reports']} previous scam reports", checks

    # ---------- 2. Missing / broken data -> HOLD (never a block) ----------
    hold_reasons = []
    fresh = f.get("fresh", True)
    if not fresh:
        hold_reasons.append("transaction is stale or has no valid time")
        check("freshness", f"{f.get('minutes_old')} min old > {R('FRESHNESS_MAX_MINUTES')} min limit -> HOLD", False)
    else:
        check("freshness", f"{f.get('minutes_old')} min old <= {R('FRESHNESS_MAX_MINUTES')} min", True)

    # A message longer than the AI can read: the AI only saw the start, so its "low risk" can't be trusted
    if f.get("truncated"):
        hold_reasons.append(f"message too long to check in full ({f.get('full_length')} characters, "
                            f"the AI reads the first {config.MAX_MESSAGE_CHARS})")
        check("message length", f"{f.get('full_length')} > {config.MAX_MESSAGE_CHARS} characters -> HOLD", False)

    # HS-1.1: many small transfers to the same recipient add up
    split = f.get("split")
    vendor_ok = rec.get("status") == "ok" and rec.get("kind") == "vendor" and rec.get("verified")
    if split and vendor_ok:
        check("split payments (rolling total)", "not applied to verified campus vendors (e.g. several canteen snacks)", True)
    elif split and split["count"] < 2:
        check("split payments (rolling total)", "first payment to this recipient in the window", True)
    elif split:
        if split["over"]:
            hold_reasons.append(f"{split['count']} payments to this recipient add up to AED {split['total']:,.2f} "
                                f"in {split['window']} min, over AED {split['limit']:,.0f} (split-payment pattern)")
            check("split payments (rolling total)", f"AED {split['total']:,.2f} in {split['window']} min "
                  f"> AED {split['limit']:,.0f} -> HOLD", False)
        else:
            check("split payments (rolling total)", f"AED {split['total']:,.2f} in {split['window']} min "
                  f"<= AED {split['limit']:,.0f}", True)

    status = rec.get("status", "missing")
    if status != "ok":
        msg = {"missing": "recipient is missing", "not_found": "recipient not found on campus",
               "timeout": "recipient check timed out"}.get(status, f"recipient check failed ({status})")
        hold_reasons.append(msg)
        check("recipient data", f"{msg} -> HOLD (safe default, not a block)", False)

    if f.get("needs_ai"):
        if ai is None:
            hold_reasons.append("AI analysis unavailable")
            check("AI available", "every AI provider failed -> HOLD", False)
        else:
            conf = ai["confidence"]
            if conf < R("MIN_AI_CONFIDENCE"):
                hold_reasons.append(f"AI is unsure (confidence {conf:.2f})")
                check("AI confidence", f"{conf:.2f} < {R('MIN_AI_CONFIDENCE'):.2f} -> HOLD", False)
            else:
                check("AI confidence", f"{conf:.2f} >= {R('MIN_AI_CONFIDENCE'):.2f}", True)
            if ai.get("unclear_terms"):
                hold_reasons.append("AI did not understand: " + ", ".join(ai["unclear_terms"][:4]))
                check("unclear slang", f"AI flagged {len(ai['unclear_terms'])} unclear term(s) -> HOLD", False)
            if ai["risk_level"] in ("medium", "high"):
                hold_reasons.append(f"AI rates scam risk {ai['risk_level']}")
                check("AI risk level", f"{ai['risk_level']} -> HOLD (AI alone can't escalate)", False)
            else:
                check("AI risk level", "low", True)

    if ticket:
        if ticket["status"] != "valid":
            hold_reasons.append(f"ticket check: {ticket['status']}")
            check("ticket QR (OpenCV)", f"{ticket['status']} -> HOLD", False)
        elif rec.get("handle") and ticket.get("owner") and ticket["owner"] != rec.get("handle"):
            hold_reasons.append("ticket belongs to someone else")
            check("ticket owner", f"owner {ticket['owner']} != seller {rec.get('handle')} -> HOLD", False)
        else:
            check("ticket QR (OpenCV)", "valid, signature ok, owned by seller", True)

    if links:
        risky = [l for l in links if l.get("risk_score", 0) >= 40 or l.get("timeout")]
        if risky:
            l0 = risky[0]
            why = "link check timed out" if l0.get("timeout") else f"link risk score {l0['risk_score']}/100"
            hold_reasons.append(why)
            check("link risk", f"{why} -> HOLD", False)

    # ---------- 3. Amount / trust rules ----------
    if status == "ok":
        if rec["kind"] == "vendor" and rec["verified"]:
            lim = R("VENDOR_AUTO_CLEAR_MAX_AED")
            if amount > lim:
                hold_reasons.append(f"amount {amount:g} AED over vendor limit {lim}")
                check("vendor amount", f"{amount:g} AED > {lim} AED -> HOLD", False)
            else:
                check("vendor amount", f"verified vendor, {amount:g} AED <= {lim} AED", True)
        else:
            lim, tmin = R("PEER_AUTO_CLEAR_MAX_AED"), R("PEER_TRUST_MIN")
            if amount > lim:
                hold_reasons.append(f"amount {amount:g} AED over peer limit {lim}")
                check("peer amount", f"{amount:g} AED > {lim} AED -> HOLD", False)
            else:
                check("peer amount", f"{amount:g} AED <= {lim} AED", True)
            if rec["trust_score"] < tmin:
                hold_reasons.append(f"trust score {rec['trust_score']} < {tmin}")
                check("peer trust", f"{rec['trust_score']} < {tmin} -> HOLD", False)
            else:
                check("peer trust", f"{rec['trust_score']} >= {tmin}", True)
            if rec["account_age_days"] < R("NEW_ACCOUNT_DAYS"):
                hold_reasons.append(f"account only {rec['account_age_days']} days old")
                check("account age", f"{rec['account_age_days']} d < {R('NEW_ACCOUNT_DAYS')} d -> HOLD", False)
            if not f.get("paid_before"):
                hold_reasons.append("you have never paid this person before")
                check("payment history", "first payment to this peer -> HOLD", False)
            else:
                check("payment history", f"paid {f['paid_before']} time(s) before", True)

    if hold_reasons:
        return "HOLD_FOR_CONFIRMATION", "; ".join(dict.fromkeys(hold_reasons)), checks
    return "CLEAR", "All rules passed", checks
