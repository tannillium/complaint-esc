"""Pretrained text models: sentiment and toxicity.

Model names and versions come from config/models.yaml, so swapping in a
fine-tuned model later is a config change, not a code change. Every result
carries the version string so it can be stored next to the prediction.

The same TextScorer is used by the batch script (all history) and by the
API (one live message), so both produce identical scores.
"""
from __future__ import annotations

from functools import lru_cache

import torch
from transformers import AutoModelForSequenceClassification, AutoTokenizer

from app.config import get_settings
from app.nlp.lexicon import find_abusive


def pick_device() -> torch.device:
    if torch.backends.mps.is_available():   # Apple Silicon GPU
        return torch.device("mps")
    if torch.cuda.is_available():
        return torch.device("cuda")
    return torch.device("cpu")


class _HFClassifier:
    def __init__(self, name: str, device: torch.device):
        # Use the local copy if we have one: otherwise transformers asks the
        # Hugging Face servers for updates on every start, which can hang.
        try:
            self.tokenizer = AutoTokenizer.from_pretrained(name, local_files_only=True)
            model = AutoModelForSequenceClassification.from_pretrained(name, local_files_only=True)
        except OSError:  # not downloaded yet
            self.tokenizer = AutoTokenizer.from_pretrained(name)
            model = AutoModelForSequenceClassification.from_pretrained(name)
        self.model = model.to(device).eval()
        self.device = device
        self.labels = [self.model.config.id2label[i].lower() for i in range(self.model.config.num_labels)]

    @torch.inference_mode()
    def logits(self, texts: list[str]) -> torch.Tensor:
        enc = self.tokenizer(texts, padding=True, truncation=True, max_length=128, return_tensors="pt")
        return self.model(**enc.to(self.device)).logits.float().cpu()


class TextScorer:
    def __init__(self):
        cfg = get_settings().models
        device = pick_device()
        self.sentiment_version = cfg["sentiment"]["version"]
        self.toxicity_version = cfg["toxicity"]["version"]
        self._sentiment = _HFClassifier(cfg["sentiment"]["name"], device)
        self._toxicity = _HFClassifier(cfg["toxicity"]["name"], device)
        # toxic-bert has 6 independent labels (toxic, insult, obscene...); we use "toxic".
        self._toxic_col = self._toxicity.labels.index("toxic")

    def score(self, texts: list[str]) -> list[dict]:
        # Sentiment: one label wins, so softmax over negative/neutral/positive.
        probs = self._sentiment.logits(texts).softmax(-1)
        # Toxicity: labels are independent, so a sigmoid per label.
        tox = self._toxicity.logits(texts).sigmoid()[:, self._toxic_col]
        out = []
        for text, p, t in zip(texts, probs.tolist(), tox.tolist()):
            pd = dict(zip(self._sentiment.labels, p))
            out.append({
                "sentiment_label": max(pd, key=pd.get),
                # One number for trends and features: -1 (very negative) to +1 (very positive).
                "sentiment_score": pd["positive"] - pd["negative"],
                "sentiment_probs": {k: round(v, 4) for k, v in pd.items()},
                "toxicity_score": t,
                "abusive_keywords": find_abusive(text),
                "sentiment_model_version": self.sentiment_version,
                "toxicity_model_version": self.toxicity_version,
            })
        return out


@lru_cache
def get_scorer() -> TextScorer:
    """Load once per process (the models take a few seconds and ~1 GB of memory)."""
    return TextScorer()
