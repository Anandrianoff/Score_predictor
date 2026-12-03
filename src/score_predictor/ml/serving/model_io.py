from __future__ import annotations

import sys
from typing import Any

import joblib

from score_predictor.ml.models import threshold_classifier
from score_predictor.ml.models.threshold_classifier import ThresholdRFClassifier  # noqa: F401

# Joblib resolves classes by the original module path used at pickle time.
# Existing artifacts under `Trained models/` were pickled when the class lived
# at top-level `ThresholdRFClassifier` (under the old `ML Core/` sys.path hack).
# Register an alias so legacy pickles still load after the package reorg.
sys.modules.setdefault("ThresholdRFClassifier", threshold_classifier)


def load_model_artifacts(model_path: str | Any) -> dict[str, Any]:
    """Load trained model bundle (model, scaler, feature_columns, label_encoder, ...)."""
    model_path = str(model_path)
    model_artifacts: dict[str, Any] = joblib.load(model_path)

    model = model_artifacts.get("model")
    if model is None:
        raise ValueError("Model not found in artifacts!")

    return model_artifacts
