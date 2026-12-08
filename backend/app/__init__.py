# macOS: PyTorch ships its own OpenMP library (libomp) and XGBoost uses
# Homebrew's. If torch is imported first, loading XGBoost afterwards crashes the
# process with a segmentation fault. Importing XGBoost here, before anything in
# the app can import torch, makes the safe order automatic.
import xgboost  # noqa: F401
