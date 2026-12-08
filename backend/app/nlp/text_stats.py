"""Cheap text features that need no model."""
from __future__ import annotations


def caps_ratio(text: str) -> float:
    """Share of letters written in CAPITALS (0-1). Same rule as the SQL in generate_synthetic.py."""
    letters = [c for c in text if c.isascii() and c.isalpha()]
    if not letters:
        return 0.0
    return sum(c.isupper() for c in letters) / len(letters)


def typing_speed(text: str, typing_duration_ms: int | None) -> float | None:
    """Characters per second, or None when the browser snippet sent no timing."""
    if not typing_duration_ms:
        return None
    return len(text) / (typing_duration_ms / 1000)
