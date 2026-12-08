"""Train the XGBoost escalation model and report how good it is.

Usage (from the project root, after scripts/build_features.py):
    uv run python scripts/train_escalation.py

Saves backend/models/escalation_xgb.json (+ .meta.json with the feature list,
category lists, version and test metrics) and data/processed/escalation_report.json.
"""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import psycopg
import xgboost as xgb
from sklearn.metrics import average_precision_score, roc_auc_score

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.config import get_settings  # noqa: E402
from app.features import CATEGORICAL_FEATURES, FEATURE_LABELS, FEATURES  # noqa: E402
from app.labels import label_messages  # noqa: E402
from app.scoring import RiskModel, meta_path  # noqa: E402

FEATURES_PATH = ROOT / "data" / "processed" / "features.parquet"
REPORT_PATH = ROOT / "data" / "processed" / "escalation_report.json"

PARAMS = {
    "objective": "binary:logistic",
    "eval_metric": ["aucpr", "logloss"],
    "tree_method": "hist",
    "max_depth": 5,             # how many questions one tree can ask in a row
    "eta": 0.05,                # learning rate: small steps, more trees
    "subsample": 0.8,           # each tree sees 80% of rows...
    "colsample_bytree": 0.8,    # ...and 80% of features (less overfitting)
    "min_child_weight": 5,      # don't make rules from tiny groups of messages
    "seed": 42,
}


def load(lookahead: int) -> pd.DataFrame:
    df = pd.read_parquet(FEATURES_PATH)
    df = df[df.ticket_status != "open"].copy()          # open tickets: future unknown
    with psycopg.connect(get_settings().database_url) as conn:
        triggers = dict(conn.execute("""
            SELECT t.id, m.id FROM tickets t
            JOIN messages m ON m.ticket_id = t.id AND m.sender = 'customer' AND m.sent_at = t.escalated_at
            WHERE t.status = 'escalated'""").fetchall())
    msg_no_of = dict(zip(df.message_id, df.msg_no))
    df["label"] = 0
    for tid, g in df.groupby("ticket_id"):
        trig = msg_no_of.get(triggers.get(tid))
        df.loc[g.index, "label"] = label_messages(g.msg_no.tolist(), trig, lookahead)
    df["trigger_msg_no"] = df.ticket_id.map(lambda t: msg_no_of.get(triggers.get(t)))
    missing = set(df.loc[df.ticket_status == "escalated", "ticket_id"]) - set(triggers)
    assert not missing, f"{len(missing)} escalated tickets have no trigger message"
    return df


def time_split(df: pd.DataFrame):
    """Oldest 68% train, next 12% validation (early stopping), newest 20% test."""
    starts = df.groupby("ticket_id").sent_at.min().sort_values()
    n = len(starts)
    train_ids = set(starts.index[: int(n * 0.68)])
    val_ids = set(starts.index[int(n * 0.68): int(n * 0.80)])
    test_ids = set(starts.index[int(n * 0.80):])
    pick = lambda ids: df[df.ticket_id.isin(ids)]  # noqa: E731
    return pick(train_ids), pick(val_ids), pick(test_ids)


def evaluate(test: pd.DataFrame, probs: np.ndarray, thresholds=(50, 60, 70, 80)) -> dict:
    test = test.assign(score=probs * 100)
    report = {
        "rows": len(test), "tickets": test.ticket_id.nunique(),
        "positive_rate": round(float(test.label.mean()), 4),
        "roc_auc": round(float(roc_auc_score(test.label, probs)), 4),
        "pr_auc": round(float(average_precision_score(test.label, probs)), 4),
        "thresholds": {},
    }
    esc = test[test.ticket_status == "escalated"]
    calm = test[test.ticket_status != "escalated"]
    for thr in thresholds:
        flagged = test.score >= thr
        tp = int((flagged & (test.label == 1)).sum())
        # Ticket level: when did each escalated ticket first cross the threshold?
        first_alert = esc[esc.score >= thr].groupby("ticket_id").msg_no.min()
        trig = esc.groupby("ticket_id").trigger_msg_no.first()
        lead = (trig - first_alert.reindex(trig.index)).dropna()
        report["thresholds"][thr] = {
            "message_precision": round(tp / max(int(flagged.sum()), 1), 3),
            "message_recall": round(tp / max(int(test.label.sum()), 1), 3),
            "escalations_caught": round(len(lead) / len(trig), 3),
            # Alerted strictly BEFORE the trigger message = a real early warning.
            "escalations_warned_early": round(float((lead > 0).sum()) / len(trig), 3),
            "median_messages_of_warning": float(lead[lead > 0].median()) if (lead > 0).any() else 0.0,
            "calm_tickets_falsely_alerted": round(
                calm[calm.score >= thr].ticket_id.nunique() / max(calm.ticket_id.nunique(), 1), 3),
        }
    # Calibration: does "risk 70" really mean ~70% of such messages escalate?
    bins = pd.cut(test.score, [0, 10, 30, 50, 70, 90, 100], include_lowest=True)
    cal = test.groupby(bins, observed=True).agg(predicted=("score", "mean"), actual=("label", "mean"),
                                                n=("label", "size"))
    report["calibration"] = [{"bin": str(b), "predicted": round(r.predicted, 1),
                              "actual": round(r.actual * 100, 1), "n": int(r.n)} for b, r in cal.iterrows()]
    return report


def main() -> None:
    cfg = get_settings().models["escalation"]
    lookahead = cfg["label"]["lookahead_messages"]
    model_path = ROOT / cfg["path"]
    feats = [f for f in FEATURES if f not in cfg.get("exclude_features", [])]
    cat_feats = [c for c in CATEGORICAL_FEATURES if c in feats]

    df = load(lookahead)
    train, val, test = time_split(df)
    print(f"Rows  train {len(train)} / val {len(val)} / test {len(test)}   "
          f"(positive rate {df.label.mean():.1%}, lookahead {lookahead})")

    categories = {c: sorted(df[c].astype(str).unique()) for c in cat_feats}

    def dmatrix(part: pd.DataFrame) -> xgb.DMatrix:
        X = part[feats].copy()
        for c in cat_feats:
            X[c] = pd.Categorical(X[c].astype(str), categories=categories[c])
        return xgb.DMatrix(X, label=part.label, enable_categorical=True)

    dtrain, dval, dtest = dmatrix(train), dmatrix(val), dmatrix(test)
    booster = xgb.train(PARAMS, dtrain, num_boost_round=3000, evals=[(dval, "val")],
                        early_stopping_rounds=100, verbose_eval=False)
    print(f"Stopped at {booster.best_iteration + 1} trees (validation stopped improving)")
    booster = booster[: booster.best_iteration + 1]   # keep only the useful trees

    probs = booster.predict(dtest)
    report = evaluate(test, probs)

    # Global importance: average size of each feature's SHAP contribution on the test set.
    contribs = booster.predict(dtest, pred_contribs=True)[:, :-1]
    imp = pd.Series(np.abs(contribs).mean(0), index=feats).sort_values(ascending=False)
    report["importance"] = [{"feature": f, "label": FEATURE_LABELS[f], "mean_abs_shap": round(float(v), 4)}
                            for f, v in imp.items()]

    model_path.parent.mkdir(parents=True, exist_ok=True)
    booster.save_model(model_path)
    meta = {"version": cfg["version"], "trained_at": datetime.now(timezone.utc).isoformat(),
            "features": feats, "categories": categories, "params": PARAMS,
            "trees": booster.num_boosted_rounds(),
            "label": cfg["label"], "test_metrics": {k: report[k] for k in ("roc_auc", "pr_auc", "positive_rate")},
            "note": "Trained on SYNTHETIC conversations: learns the simulator's rules, not real customers."}
    meta_path(model_path).write_text(json.dumps(meta, indent=2))
    REPORT_PATH.write_text(json.dumps(report, indent=2))

    # Reload through the production code path and check it gives identical scores.
    rows = test[FEATURES].head(500).to_dict("records")   # full rows, as the API will pass them
    served = np.array([r["score"] for r in RiskModel(model_path).predict(rows)])
    assert np.allclose(served, probs[:500] * 100, atol=0.01), "served model disagrees with trained model"
    print(f"Saved {model_path.relative_to(ROOT)} (reload check passed)\n")
    print_report(report)


def print_report(r: dict) -> None:
    print(f"TEST SET: {r['tickets']} newest tickets, {r['rows']} messages, "
          f"{r['positive_rate']:.1%} labelled 'escalates'")
    print(f"ROC AUC {r['roc_auc']}   PR AUC {r['pr_auc']}  (PR AUC of random guessing = {r['positive_rate']})\n")
    print(f"{'threshold':>9} {'precision':>9} {'recall':>7} {'caught':>7} {'warned early':>12} "
          f"{'msgs ahead':>10} {'false alarms':>12}")
    for thr, m in r["thresholds"].items():
        print(f"{thr:>9} {m['message_precision']:>9.0%} {m['message_recall']:>7.0%} {m['escalations_caught']:>7.0%} "
              f"{m['escalations_warned_early']:>12.0%} {m['median_messages_of_warning']:>10.1f} "
              f"{m['calm_tickets_falsely_alerted']:>12.0%}")
    print("\nCalibration (predicted risk vs. actual escalation rate):")
    for c in r["calibration"]:
        print(f"  {c['bin']:>14}: predicted {c['predicted']:5.1f}  actual {c['actual']:5.1f}  (n={c['n']})")
    print("\nTop 10 features (mean |SHAP|):")
    for f in r["importance"][:10]:
        print(f"  {f['mean_abs_shap']:.3f}  {f['label']}")


if __name__ == "__main__":
    main()
