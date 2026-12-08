"""Message templates for simulated conversations.

Customer messages are picked by mood bucket, which comes from the hidden
frustration level. Slots: {product}, {subject} (lower-cased ticket subject).
Keep the wording varied: the sentiment model will read these, and a handful
of repeated sentences would make the data too easy.
"""
import re

import numpy as np

# ------------------------------------------------------------------ customer
CALM = [
    "Hi, I'm still having trouble with my {product}. Could you take a look?",
    "Thanks for getting back to me. I tried that but the {subject} is still there.",
    "Okay, I'll give that a try and let you know.",
    "Sure, here are the details. I bought the {product} a while ago.",
    "That makes sense. Is there anything else I should check?",
    "No worries, I can wait a bit. Just want to get the {subject} sorted.",
    "Appreciate the help so far. What's the next step?",
    "I restarted it like you said. Still seeing the same thing though.",
    "Could you confirm whether this is covered under warranty?",
    "Thanks, that's helpful. One more question about the {product}.",
]
ANNOYED = [
    "I already tried that. The {subject} is still not fixed.",
    "This is taking longer than I expected, to be honest.",
    "I've explained this twice now. My {product} still doesn't work.",
    "Can we speed this up please? I've been waiting a while.",
    "That didn't help. Do you have an actual fix for the {subject}?",
    "I'm getting a bit frustrated here. Nothing you suggested has worked.",
    "Why does it take so long to get a simple answer?",
    "Not great. I paid a lot for this {product} and it keeps failing.",
    "Is there someone who actually knows about the {subject}?",
    "Honestly I expected better support than this.",
]
ANGRY = [
    "This is ridiculous. I've been dealing with this {subject} for days.",
    "You keep sending me the same useless steps. It does NOT work.",
    "I'm really unhappy. The {product} is broken and nobody is helping.",
    "Why do I have to repeat myself every time someone new replies?",
    "Unacceptable. I want this fixed today or I want my money back.",
    "I've wasted hours on this. Your support is terrible.",
    "Stop telling me to restart it. I've done that ten times.",
    "This is the worst customer service I've ever had.",
    "If this isn't solved soon I'm leaving a review everywhere I can.",
    "Do you even read my messages? The {subject} is still there!",
]
FURIOUS = [
    "I am DONE with this. Absolutely pathetic service.",
    "This is a joke. Refund me now, I'm sick of the {product}.",
    "Every single answer has been useless. Fix it or give my money back.",
    "I can't believe how bad this is. Worst company ever.",
    "I'm reporting this. You have wasted my entire week.",
    "Unbelievable. Nobody here has a clue about the {subject}.",
]
MANAGER_REQUEST = [
    "I want to speak to a manager. Now.",
    "Get me your supervisor, I'm not talking to you anymore.",
    "Escalate this to a manager immediately.",
    "Put me through to someone in charge, this is going nowhere.",
    "I demand to speak to your manager about this {subject}.",
]
# Mild profanity / insults. The step-3 lexicon and toxic-bert should catch these.
ABUSE = [
    "You people are useless idiots.",
    "What the hell is wrong with you?",
    "This damn {product} is garbage and so is your support.",
    "Are you all incompetent or what?",
    "Stop wasting my time with this crap.",
    "Pathetic. Absolutely clueless, all of you.",
]
THANKS = [
    "That fixed it, thank you so much!",
    "Great, it's working now. Thanks for the help!",
    "Perfect, all sorted. Really appreciate it.",
    "Thanks, that solved the {subject}. Have a good day!",
    "Brilliant, much better now. Thank you.",
]
GRUDGING_THANKS = [
    "Fine, it works now. Took long enough.",
    "Okay, that finally did it.",
    "It's working. Would have been nice to get this answer earlier.",
]

# ------------------------------------------------------------------ agent
AGENT_REPLY = [
    "Thanks for the details. Could you try restarting the {product} and let me know?",
    "I understand, sorry for the trouble. Let me check your account.",
    "Could you share the order number so I can look into the {subject}?",
    "I'm sorry about that. Please try updating to the latest software version.",
    "Thanks for your patience. I'm checking this with our technical team.",
    "I see the issue. Could you try resetting the settings to default?",
    "Apologies for the delay. Can you confirm which model of {product} you have?",
    "I understand how frustrating this is. Let's try one more thing.",
    "I've looked into it. This might need a replacement part.",
    "Thanks for waiting. Could you send a photo or screenshot of the problem?",
]
AGENT_TRANSFER = [
    "Hi, I'm taking over this chat from my colleague. Let me read through what happened.",
    "Hello, I've been assigned to your case now. Give me a moment to catch up.",
]
AGENT_RESOLVE = [
    "I've applied a fix on our side. Could you check if the {subject} is gone now?",
    "I've processed that for you. You should see it within a few minutes.",
    "That should be sorted now. Please confirm it works on your end.",
]
AGENT_ESCALATE = [
    "I understand. I'm escalating this to my supervisor now.",
    "I'm sorry. I'm passing this to a senior team member right away.",
]

CUSTOMER_BUCKETS = [(0.35, CALM), (0.6, ANNOYED), (0.8, ANGRY), (1.01, FURIOUS)]

_BAD_SENTENCE = re.compile(r"[<>{}=*/\\]|StringProperty|^\W*$")


def clean_description(desc: str, product: str) -> str:
    """Kaggle descriptions: keep only the clean sentences of the first paragraph."""
    first = desc.replace("{product_purchased}", product).split("\n\n")[0]
    sentences = re.split(r"(?<=[.?!])\s+", first)
    kept = [s for s in sentences if not _BAD_SENTENCE.search(s)][:3]
    return " ".join(kept) or f"I'm having an issue with my {product}."


def fill(template: str, product: str, subject: str) -> str:
    return template.format(product=product, subject=subject.lower())


def pick(rng: np.random.Generator, pool: list[str]) -> str:
    return pool[rng.integers(len(pool))]


def customer_pool(frustration: float) -> list[str]:
    for upper, pool in CUSTOMER_BUCKETS:
        if frustration < upper:
            return pool
    return FURIOUS


def shout(text: str, frustration: float, rng: np.random.Generator) -> str:
    """Add CAPITALS and extra '!' as frustration rises (feeds caps_ratio)."""
    if frustration > 0.85 and rng.random() < 0.25:
        return text.upper()
    p_caps = max(0.0, frustration - 0.5) * 0.6
    words = [w.upper() if rng.random() < p_caps else w for w in text.split(" ")]
    text = " ".join(words)
    if frustration > 0.6 and text.endswith((".", "!")):
        text = text[:-1] + "!" * int(1 + rng.integers(0, 1 + int(frustration * 3)))
    return text
