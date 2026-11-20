"""link_checker.py - inspect_link(url): a SANDBOXED URL checker (stretch goal A).

SAFETY: this never opens a real website. Domains are looked up in a fake DNS/WHOIS table
(domain_registry). If the domain is known, its "page" is a local HTML file in fake_sites/.
Unknown domains get lexical checks only (they are never fetched).
The AI never opens links itself; it only reads the facts returned here.
"""
import json
import re
import time
import unicodedata
from html.parser import HTMLParser
from urllib.parse import urlparse

import config
from src import db

HOMOGLYPHS = str.maketrans({"0": "o", "1": "l", "3": "e", "4": "a", "5": "s", "7": "t", "@": "a", "$": "s"})
BAIT_WORDS = ["login", "verify", "claim", "free", "prize", "urgent", "secure", "wallet", "unlock", "bonus"]


def levenshtein(a, b):
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def lookalike_of(domain):
    """Return the trusted domain this one imitates, or None."""
    if domain in config.TRUSTED_DOMAINS:
        return None
    label = domain.split(".")[0]
    if label.startswith("xn--"):  # punycode: decode, then strip accents (pöcketpay -> pocketpay)
        try:
            label = label.encode().decode("idna")
            label = "".join(c for c in unicodedata.normalize("NFKD", label) if not unicodedata.combining(c))
        except UnicodeError:
            pass
    norm = label.translate(HOMOGLYPHS).replace("rn", "m").replace("-", "")
    for trusted in config.TRUSTED_DOMAINS:
        t = trusted.split(".")[0].replace("-", "")
        if norm == t or (len(t) >= 5 and t in norm) or levenshtein(norm, t) <= 2:
            return trusted
    return None


class FormScanner(HTMLParser):
    def __init__(self):
        super().__init__()
        self.password = False
        self.payment = False
        self.title = ""
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        a = {k: (v or "").lower() for k, v in attrs}
        if tag == "title":
            self._in_title = True
        if tag == "input":
            blob = " ".join([a.get("type", ""), a.get("name", ""), a.get("placeholder", ""),
                             a.get("autocomplete", "")])
            if a.get("type") == "password" or "pin" in blob or "otp" in blob:
                self.password = True
            if any(w in blob for w in ["card", "cvv", "cvc", "cc-number", "expiry", "iban"]):
                self.payment = True

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._in_title:
            self.title += data.strip()


def _inspect(url):
    facts = {"url": url, "redirect_chain": [url], "timeout": False, "fetched": False,
             "domain_age_days": None, "blocklist_hit": False, "has_password_form": False,
             "has_payment_form": False, "lookalike_of": None, "page_title": None, "flags": []}
    if not re.match(r"^https?://", url, re.I):
        url = "http://" + url
    conn = db.connect()
    try:
        current = url
        for _ in range(5):  # follow at most 5 (fake) redirects
            p = urlparse(current)
            domain = (p.hostname or "").lower()
            reg = db.row(conn, "SELECT * FROM domain_registry WHERE domain=?", domain)
            if reg and reg["simulate_timeout"]:
                time.sleep(config.TOOL_TIMEOUT_SECONDS + 1)
            if reg and reg["redirects_to"]:
                current = reg["redirects_to"]
                facts["redirect_chain"].append(current)
                continue
            break
        p = urlparse(current)
        domain = (p.hostname or "").lower()
        facts.update(final_url=current, final_domain=domain)
        reg = db.row(conn, "SELECT * FROM domain_registry WHERE domain=?", domain)
    finally:
        conn.close()

    if reg:
        facts["domain_age_days"] = reg["age_days"]
        facts["blocklist_hit"] = bool(reg["blocklisted"])
        if reg["local_page"]:
            html = (config.FAKE_SITES_DIR / reg["local_page"]).read_text(encoding="utf-8")
            sc = FormScanner()
            sc.feed(html)
            facts.update(fetched=True, has_password_form=sc.password, has_payment_form=sc.payment,
                         page_title=sc.title[:80], local_page=reg["local_page"])
    else:
        facts["flags"].append("domain not in registry: not fetched (sandbox)")

    facts["lookalike_of"] = lookalike_of(domain)
    # Lexical red flags work for ANY url, even unknown ones
    if re.match(r"^\d+\.\d+\.\d+\.\d+$", domain):
        facts["flags"].append("raw IP address instead of a name")
    if domain.startswith("xn--") or ".xn--" in domain:
        facts["flags"].append("punycode (possible look-alike characters)")
    if "@" in url.split("//", 1)[-1].split("/")[0]:
        facts["flags"].append("'@' in address hides the real host")
    is_ip = bool(re.match(r"^\d+\.\d+\.\d+\.\d+$", domain))
    if domain.count(".") >= 3 and not is_ip:
        facts["flags"].append("many sub-domains")
    if len(url) > 90:
        facts["flags"].append("very long URL")
    if url.lower().startswith("http://"):
        facts["flags"].append("not HTTPS")
    bait = [w for w in BAIT_WORDS if w in url.lower()]
    if bait:
        facts["flags"].append("bait words: " + ", ".join(bait))
    if len(facts["redirect_chain"]) > 1:
        facts["flags"].append(f"redirects {len(facts['redirect_chain']) - 1} time(s)")
    facts["risk_score"] = risk_score(facts)
    return facts


def risk_score(f):
    """Deterministic 0-100 score (CODE, not AI)."""
    s = 0
    if f["blocklist_hit"]:
        s += 70
    if f["lookalike_of"]:
        s += 30
    if f["has_password_form"]:
        s += 20
    if f["has_payment_form"]:
        s += 15
    age = f["domain_age_days"]
    if age is None:
        s += 15
    elif age < 30:
        s += 25
    for x in f["flags"]:
        if x.startswith("domain not in registry"):
            continue
        strong = x.startswith(("raw IP", "punycode", "'@'"))
        s += 25 if strong else 5
    return min(100, s)


def rule_verdict(f):
    """CODE verdict for the standalone checker: SAFE / SUSPICIOUS / DANGEROUS / UNKNOWN."""
    if f.get("timeout"):
        return "UNKNOWN"
    if f["blocklist_hit"] or (f["lookalike_of"] and f["has_password_form"]):
        return "DANGEROUS"
    if f["risk_score"] >= 40:
        return "SUSPICIOUS"
    return "SAFE"


def inspect_link(url):
    """Public tool. Validates input, enforces a timeout, never raises."""
    from src.tools import with_timeout
    url = str(url or "").strip()[:300]
    if not url or " " in url:
        return {"url": url, "error": "invalid url", "risk_score": 50, "timeout": False,
                "blocklist_hit": False, "lookalike_of": None, "has_password_form": False}
    res = with_timeout(_inspect, url, seconds=config.TOOL_TIMEOUT_SECONDS)
    if res.get("status") in ("timeout", "error"):
        return {"url": url, "final_url": url, "final_domain": urlparse(url if "//" in url else "http://" + url).hostname,
                "timeout": res["status"] == "timeout", "error": res.get("error"), "risk_score": 50,
                "blocklist_hit": False, "lookalike_of": None, "has_password_form": False,
                "has_payment_form": False, "domain_age_days": None, "redirect_chain": [url], "flags": [res.get("error")]}
    return res


def save_link_check(conn, facts, ai_verdict=None, ai_reason=None, rule_decision=None):
    with conn:
        cur = conn.execute(
            "INSERT INTO link_checks (url, final_url, domain_age_days, has_payment_form, blocklist_hit, ai_verdict, "
            "ai_reason, rule_decision, checked_at, facts) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (facts.get("url"), facts.get("final_url"), facts.get("domain_age_days"),
             int(bool(facts.get("has_payment_form"))), int(bool(facts.get("blocklist_hit"))),
             ai_verdict, ai_reason, rule_decision, db.now_iso(), json.dumps(facts, default=str)))
    return cur.lastrowid
