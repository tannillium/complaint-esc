"""Keyword lexicon: catches what toxic-bert misses or under-scores.

toxic-bert is good at insults and profanity but scores a polite
"I'd like to speak to a manager" as harmless, even though it's the
strongest escalation signal we have. So we keep a small phrase list.

Each hit is returned as "<category>:<phrase>", e.g. "manager:speak to a manager",
so features can count categories separately.
"""
import re

PHRASES = {
    "manager": [
        "speak to a manager", "talk to a manager", "your manager", "a manager",
        "supervisor", "someone in charge", "escalate", "higher up",
    ],
    "threat": [
        "leaving a review", "bad review", "report this", "reporting this", "lawyer",
        "legal action", "chargeback", "cancel my account", "never buy",
    ],
    "insult": [
        "useless", "idiot", "idiots", "incompetent", "pathetic", "clueless",
        "garbage", "worst", "joke", "terrible",
    ],
    "profanity": ["damn", "hell", "crap", "wtf", "shit", "fuck"],
}

_PATTERNS = [
    (cat, phrase, re.compile(rf"\b{re.escape(phrase)}\b", re.IGNORECASE))
    for cat, phrases in PHRASES.items() for phrase in phrases
]


def find_abusive(text: str) -> list[str]:
    hits = [(cat, phrase) for cat, phrase, rx in _PATTERNS if rx.search(text)]
    # "speak to a manager" also matches "a manager": keep only the longer phrase.
    kept = [(c, p) for c, p in hits if not any(p != q and p in q for _, q in hits)]
    return [f"{c}:{p}" for c, p in kept]


def count_category(hits: list[str], category: str) -> int:
    return sum(1 for h in hits if h.startswith(category + ":"))
