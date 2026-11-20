"""Round 2 curveballs (TechX Dubai'26, Domain 1). One file per curveball, all pure Python:

    injection_guard.py   HS-1.3  messages that talk to the AI
    split_payments.py    HS-1.1  many small transfers to one recipient
    lookalike_names.py   HS-1.2  fake accounts that imitate a verified vendor
    cancel_window.py     HS-1.4  2-minute "wait, cancel it!" window after confirming
    guardian.py          HS-1.5  guardian approval for students under 16

They only produce FACTS or answer yes/no questions. The final route is still chosen in
guards.decide(), and every state change still goes through db.update_payment_state().
"""
