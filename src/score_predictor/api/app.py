"""Flask API exposing form-based match predictions."""

from __future__ import annotations

import flask

from score_predictor.config import get_settings
from score_predictor.isolation import guarded, select_profile
from score_predictor.ml.serving.form_predictor import predict_form_match
from score_predictor.ml.serving.model_io import load_model_artifacts


app = flask.Flask(__name__)


@app.route("/")
def test():
    return "Hello web"


@app.route("/predict", methods=["get"])
def predict():
    match_params = {
        "home_team": flask.request.args.get("home_team"),
        "away_team": flask.request.args.get("away_team"),
        "date": flask.request.args.get("date"),
        "psch": flask.request.args.get("psch"),
        "pscd": flask.request.args.get("pscd"),
        "psca": flask.request.args.get("psca"),
    }
    try:
        selected = select_profile("api", service=True)
        return predict_form_match(
            selected.artifact("FORM_MODEL_PATH"), selected.artifact("FORM_MATCHES_HISTORY_CSV"), match_params,
        )
    except Exception:
        return {"error": "Prediction could not be completed"}, 503


@app.route("/matches", methods=["get"])
def matches():
    return ""


@guarded
def run():
    select_profile("api", service=True)
    settings = get_settings()
    model_path = settings.form_model_path
    settings.form_matches_history_csv
    load_model_artifacts(model_path)
    app.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(run())
