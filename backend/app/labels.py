"""Escalation labels: the "right answer" the model learns from.

Customer message k is labelled 1 ("will escalate") if the escalation is
triggered at message k itself or within the next N customer messages.

Why include message k itself: if the trigger is "get me a manager", the
conversation ends there. Counting only LATER messages would label that
message 0, and the model would learn that asking for a manager is safe.

Open tickets have no known future, so they get no labels at all.
"""
from __future__ import annotations


def label_messages(msg_nos: list[int], trigger_msg_no: int | None, lookahead: int) -> list[int]:
    """msg_nos: customer message numbers (1, 2, 3...) of one ticket.
    trigger_msg_no: the customer message number that triggered escalation, or None."""
    if trigger_msg_no is None:
        return [0] * len(msg_nos)
    return [int(k <= trigger_msg_no <= k + lookahead) for k in msg_nos]
