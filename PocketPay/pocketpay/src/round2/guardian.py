"""HS-1.5 - Guardian approval for younger students.

New school rule: students under 16 need a parent or guardian to approve any PEER transfer above
AED 100. The student's own "yes" is no longer enough.

The rule (plain Python):
  * The student's age is read from the dataset (students.age).
  * approvals_needed() decides which approvals a payment needs. For an under-16 sender, a peer
    recipient and an amount over GUARDIAN_LIMIT_AED, it returns ["guardian"].
  * The agent then moves the payment to PENDING_GUARDIAN instead of clearing it or asking the student.
    Only the GUARDIAN role can approve it (the gateway rejects the student's "confirm" and logs it).
    The student or the guardian can still cancel. Proven scams still go to staff first (ESCALATE).
Shop payments (vendors) and small amounts are not affected.
"""
import config


def approvals_needed(student, recipient_info, amount):
    """Return a list of extra approver roles, e.g. ["guardian"], or [] if none are needed."""
    age = (student or {}).get("age")
    if age is None:
        return []
    is_peer = (recipient_info or {}).get("kind", "peer") != "vendor"
    if age < config.rule("GUARDIAN_MIN_AGE") and is_peer and amount > config.rule("GUARDIAN_LIMIT_AED"):
        return ["guardian"]
    return []


def explain(student, amount):
    return (f"{student.get('handle')} is {student.get('age')}, under {int(config.rule('GUARDIAN_MIN_AGE'))}, and this is a "
            f"peer transfer of AED {amount:,.2f}, over AED {config.rule('GUARDIAN_LIMIT_AED'):,.0f}: a guardian must approve")
