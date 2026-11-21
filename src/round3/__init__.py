"""Round 3: make the agent pilot-ready.

Each file adds one capability. As in Round 2, none of them decides a payment on its own: guards.decide()
still picks Clear / Hold / Escalate and db.update_payment_state() still makes every change.

* approval_timeout.py  unanswered approvals fall back to the safe default (cancel, nothing paid)
* recipients.py        15 preset recipients in three risk tiers, and adding your own
* audit.py             compact audit trail and CSV export (time, input, tools, decision, approver)
* burst.py             run a batch of inputs back to back and report latency / failures
* qr_scan.py           QR & link scanner agent: decode any QR, then check the link, payee or ticket
* inbox_scan.py        EXPERIMENTAL: scan pasted emails / chats for money-request scams (needs consent)
"""
