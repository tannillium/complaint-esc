"""Turn feature rows into a 0-100 risk score with the top reasons (SHAP).

Used by: the training script (evaluation), scripts/backfill_risk.py
(history) and the API (live). One code path for all three.

How the explanation works: XGBoost has TreeSHAP built in (pred_contribs).
For each prediction it splits the model's output (in log-odds) into one
contribution per feature, plus a baseline. They add up exactly:
    baseline + sum(contributions) = log-odds of escalation
We show the biggest positive ones as "reasons for the risk", converted
to risk points so supervisors can read them.

Converting to points: log-odds aren't linear in risk, so we share out the
real gap between the model's average risk (baseline) and this score in
proportion to each feature's log-odds contribution. The points of all
features then add up exactly to (score - baseline risk), at any score.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd
import xgboost as xgb

from app.config import ROOT, get_settings
from app.features import CATEGORICAL_FEATURES, FEATURE_LABELS, FEATURES

TOP_REASONS = 3


def meta_path(model_path: Path) -> Path:
    return model_path.with_suffix(".meta.json")


def to_frame(rows: list[dict], features: list[str], categories: dict[str, list[str]]) -> pd.DataFrame:
    """Feature dicts -> DataFrame with exactly the training columns and category codes.
    Categories must be the SAME list as in training, or "iPhone" could become a
    different internal code and the model would silently read the wrong product."""
    df = pd.DataFrame(rows, columns=features)
    for col in [c for c in CATEGORICAL_FEATURES if c in features]:
        df[col] = pd.Categorical(df[col], categories=categories[col])   # unseen -> NaN, handled by XGBoost
    return df


class RiskModel:
    def __init__(self, model_path: Path):
        self.booster = xgb.Booster()
        self.booster.load_model(model_path)
        meta = json.loads(meta_path(model_path).read_text())
        self.version: str = meta["version"]
        self.categories: dict[str, list[str]] = meta["categories"]
        self.features: list[str] = meta["features"]   # the model's own list (config may exclude some)
        unknown = set(self.features) - set(FEATURES)
        assert not unknown, f"model uses features that no longer exist: {unknown}; retrain it"

    def predict(self, rows: list[dict]) -> list[dict]:
        if not rows:
            return []
        dm = xgb.DMatrix(to_frame(rows, self.features, self.categories), enable_categorical=True)
        probs = self.booster.predict(dm)
        all_contribs = self.booster.predict(dm, pred_contribs=True)
        contribs, bias = all_contribs[:, :-1], all_contribs[:, -1]       # last column = baseline
        out = []
        for p, c, b, row in zip(probs, contribs, bias, rows):
            points = _to_points(c, float(b), float(p))
            order = np.argsort(-c)[:TOP_REASONS]
            reasons = [{
                "feature": self.features[i],
                "label": FEATURE_LABELS[self.features[i]],
                "value": _jsonable(row[self.features[i]]),
                "impact": round(float(c[i]), 3),          # log-odds, exact SHAP value
                "points": round(float(points[i]), 1),     # approximate risk points
            } for i in order if c[i] > 0]
            out.append({"score": round(float(p) * 100, 2), "top_reasons": reasons,
                        "model_version": self.version})
        return out


def _to_points(contribs: np.ndarray, bias: float, p: float) -> np.ndarray:
    """SHAP log-odds -> risk points that sum to (score - baseline risk)."""
    p0 = 1 / (1 + np.exp(-bias))                  # risk with no information (the baseline)
    total_logit = float(contribs.sum())           # = logit(p) - bias
    if abs(total_logit) < 1e-6:                   # score == baseline: use the local slope
        return contribs * p * (1 - p) * 100
    return contribs * (p - p0) * 100 / total_logit


def _jsonable(v):
    return round(float(v), 3) if isinstance(v, (int, float, np.number)) else v


@lru_cache
def get_risk_model() -> RiskModel:
    return RiskModel(ROOT / get_settings().models["escalation"]["path"])
