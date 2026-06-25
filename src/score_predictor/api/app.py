"""Flask API exposing form-based match predictions."""

from __future__ import annotations

import flask

from score_predictor.config import get_settings
from score_predictor.ml.serving.form_predictor import predict_form_match
from score_predictor.ml.serving.model_io import load_model_artifacts


settings = get_settings()
model_path = str(settings.form_model_path)
matches_history_path = str(settings.form_matches_history_csv)


app = flask.Flask(__name__)


@app.route("/")
def test():
    return "Hello web"


@app.route("/predict", methods=["get"])
def predict():
    print(flask.request.args)

    match_params = {
        "home_team": flask.request.args.get("home_team"),
        "away_team": flask.request.args.get("away_team"),
        "date": flask.request.args.get("date"),
        "psch": flask.request.args.get("psch"),
        "pscd": flask.request.args.get("pscd"),
        "psca": flask.request.args.get("psca"),
    }
    print(match_params)
    return predict_form_match(model_path, matches_history_path, match_params)


@app.route("/matches", methods=["get"])
def matches():
    return ""


def run() -> None:
    """Entry point for `score-api` console script (see pyproject.toml)."""
    load_model_artifacts(model_path)
    app.run()


if __name__ == "__main__":
    run()
