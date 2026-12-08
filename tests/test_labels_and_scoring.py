import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.features import FEATURES  # noqa: E402
from app.labels import label_messages  # noqa: E402
from test_features import CONV, CTX  # noqa: E402

MODEL = ROOT / "backend" / "models" / "escalation_xgb.json"


def test_no_escalation_means_all_zero():
    assert label_messages([1, 2, 3], None, lookahead=3) == [0, 0, 0]


def test_trigger_message_itself_is_positive():
    # Escalation triggered at message 6, lookahead 3: messages 3,4,5,6 are positive.
    assert label_messages([1, 2, 3, 4, 5, 6], 6, lookahead=3) == [0, 0, 1, 1, 1, 1]


def test_lookahead_zero_only_marks_the_trigger():
    assert label_messages([1, 2, 3], 3, lookahead=0) == [0, 0, 1]


@pytest.mark.skipif(not MODEL.exists(), reason="train the model first (scripts/train_escalation.py)")
def test_risk_model_scores_and_explains():
    from app.features import build_features
    from app.scoring import RiskModel

    model = RiskModel(MODEL)
    rows = build_features(CTX, CONV)
    out = model.predict(rows)
    assert len(out) == len(rows)
    for r in out:
        assert 0 <= r["score"] <= 100
        assert r["model_version"] == model.version
        assert all(x["impact"] > 0 and x["label"] for x in r["top_reasons"])
    # The conversation gets angrier (insult, then manager request): risk must rise.
    assert out[-1]["score"] > out[0]["score"]
    # An unseen product must not crash scoring (new products appear in real life).
    model.predict([{**rows[-1], "product": "Brand New Gadget 3000"}])
    assert set(model.features) <= set(FEATURES)


@pytest.mark.skipif(not MODEL.exists(), reason="train the model first (scripts/train_escalation.py)")
def test_reason_points_add_up_to_the_score():
    """All features' points must sum to score - baseline, at low AND high risk."""
    import numpy as np
    import xgboost as xgb

    from app.features import build_features
    from app.scoring import RiskModel, _to_points, to_frame

    model = RiskModel(MODEL)
    rows = build_features(CTX, CONV)
    dm = xgb.DMatrix(to_frame(rows, model.features, model.categories), enable_categorical=True)
    probs = model.booster.predict(dm)
    contribs = model.booster.predict(dm, pred_contribs=True)
    for p, c in zip(probs, contribs):
        baseline = 100 / (1 + np.exp(-c[-1]))
        assert _to_points(c[:-1], float(c[-1]), float(p)).sum() == pytest.approx(p * 100 - baseline, abs=0.01)
