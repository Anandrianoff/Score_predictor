"""Run all configured models against today's matches; persist predictions in the DB."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

from score_predictor.config import get_settings
from score_predictor.data import models as DataModels
from score_predictor.data.connection import engine, session as Session
from score_predictor.isolation import profile
from score_predictor.ml.features.glicko_match import build_match_features
from score_predictor.ml.models.threshold_classifier import ThresholdRFClassifier
from score_predictor.utils import team_stats as utils


logger = logging.getLogger(__name__)


def load_model(model_path):
    """Load trained model and its artifacts."""
    model_artifacts = joblib.load(model_path)

    model = model_artifacts.get("model")
    scaler = model_artifacts.get("scaler")
    feature_columns = model_artifacts.get("feature_columns")
    label_encoder = model_artifacts.get("label_encoder")
    model_name = model_artifacts.get("model_name", "unknown")

    if model is None:
        raise ValueError("Model not found in artifacts!")

    logger.info("OK: Model loaded successfully")
    logger.info("OK: Model type: %s", type(model).__name__)
    logger.info("OK: Model name: %s", model_name)
    logger.info(
        "OK: Number of features: %s",
        len(feature_columns) if feature_columns else "not specified",
    )
    logger.info("OK: Scaler: %s", "loaded" if scaler else "not used")
    logger.info("OK: Label encoder: %s", "loaded" if label_encoder else "not used")

    return model_artifacts


def prepare_prediction():
    settings = get_settings()
    model_path = settings.glicko_rf_model_path
    artifacts = load_model(model_path)
    selected = profile()
    for key in ("scaler", "label_encoder"):
        if artifacts.get(key) is None:
            selected.fail("GLICKO_RF_MODEL_PATH", f"artifact is missing {key}")
    if artifacts.get("model_name") == "glicko_rf_v2":
        if not artifacts.get("feature_columns") or not isinstance(artifacts.get("home_advantage"), (int, float)):
            selected.fail("GLICKO_RF_MODEL_PATH", "artifact is missing its feature contract")
        return model_path, artifacts, None, None
    settings.glicko_home_advantage
    secondary_path = settings.rf_thresholds_model_path
    secondary = load_model(secondary_path)
    if secondary.get("scaler") is None or secondary.get("label_encoder") is None:
        selected.fail("RF_THRESHOLDS_MODEL_PATH", "artifact is missing its scaler or encoder")
    return model_path, artifacts, secondary_path, secondary


def update_prediction(today=None, *, prepared=None):
    today = today or (datetime.now().strftime("%Y-%m-%d"))
    random_forest_model_name, rf_model_artifacts, rf_thresholds_model_name, rf_thresholds_model_artifacts = (
        prepared if prepared is not None else prepare_prediction()
    )
    if rf_model_artifacts.get("model_name") == "glicko_rf_v2":
        return _update_glicko_rf_v2(today, rf_model_artifacts, random_forest_model_name)

    rf_model = rf_model_artifacts.get("model")
    rf_scaler = rf_model_artifacts.get("scaler")
    rf_label_encoder = rf_model_artifacts.get("label_encoder")
    home_advantage = get_settings().glicko_home_advantage
    rft_model = rf_thresholds_model_artifacts.get("model")
    rft_scaler = rf_thresholds_model_artifacts.get("scaler")
    rft_label_encoder = rf_thresholds_model_artifacts.get("label_encoder")
    with Session() as session:
        today_matches = DataModels.get_matches_by_date(session, today)
        for match in today_matches:
            features_df = build_match_features(
                match, match.glicko_home_rating, home_advantage=home_advantage
            )

            # Основное предсказание (ThresholdRFClassifier).
            rft_features_scaled = rft_scaler.transform(features_df)
            rft_proba_row = rft_model.predict_proba(rft_features_scaled)[0]
            rft_prediction_encoded = rft_model.predict(rft_features_scaled)[0]
            logger.info(
                f"Предсказание для матча основной моделью id={match.match_id} "
                f"({match.start_match}): {rft_prediction_encoded}"
            )
            rft_prediction = rft_label_encoder.inverse_transform([rft_prediction_encoded])[0]
            if isinstance(rft_model, ThresholdRFClassifier):
                match.predict_proba = float(rft_proba_row[int(rft_prediction_encoded)])
            else:
                cls_idx = np.where(rft_model.classes_ == rft_prediction_encoded)[0]
                match.predict_proba = (
                    float(rft_proba_row[cls_idx[0]]) if len(cls_idx) else float(np.max(rft_proba_row))
                )
            DataModels.add_prediction(
                session,
                match.match_id,
                True,
                Path(rf_thresholds_model_name).name,
                rft_prediction,
            )
            match.predicted_score = rft_prediction

            # Сравнительное предсказание второй моделью.
            rf_features_scaled = rf_scaler.transform(features_df)
            rf_prediction = rf_model.predict(rf_features_scaled)[0]
            logger.info(
                f"Предсказание для матча ВТОРОЙ МОДЕЛЬЮ id={match.match_id} "
                f"({match.start_match}): {rf_prediction}"
            )
            rf_prediction = rf_label_encoder.inverse_transform([rf_prediction])[0]
            DataModels.add_prediction(
                session,
                match.match_id,
                False,
                Path(random_forest_model_name).name,
                rf_prediction,
            )
            session.commit()


def _update_glicko_rf_v2(today, artifacts, model_path):
    model = artifacts["model"]
    scaler = artifacts["scaler"]
    label_encoder = artifacts["label_encoder"]
    feature_columns = artifacts["feature_columns"]
    rating_bonus = artifacts["home_advantage"]
    with Session() as session:
        for match in DataModels.get_matches_by_date(session, today):
            ratings = (
                match.glicko_home_rating, match.glicko_away_rating,
                match.glicko_home_rd, match.glicko_away_rd,
            )
            if any(value is None for value in ratings):
                logger.info("Skipping match %s with missing Glicko ratings", match.match_id)
                continue

            # V2 applies the home advantage before deriving rating differences and ratios.
            features = build_match_features(match, match.glicko_home_rating + rating_bonus)
            inputs = features[feature_columns].to_numpy(dtype=float)
            if not np.isfinite(inputs).all():
                logger.info("Skipping match %s with incomplete prediction features", match.match_id)
                continue

            probabilities = model.predict_proba(scaler.transform(inputs))[0]
            best_index = int(np.argmax(probabilities))
            outcome = label_encoder.inverse_transform([model.classes_[best_index]])[0]
            match.predicted_score = DataModels.MatchResult[outcome]
            match.predict_proba = float(probabilities[best_index])
            session.add(DataModels.Predictions_all_models(
                match_id=match.match_id,
                is_main_model=True,
                model_name=model_path.name,
                predicted_result=match.predicted_score,
            ))
            session.commit()


# Будет использоваться, когда в модели появится форма команд.
def update_prediction_with_form():
    today = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")
    tomorrow = (datetime.now() - timedelta(days=0)).strftime("%Y-%m-%d")
    last_year = (datetime.now() - timedelta(days=185)).strftime("%Y-%m-%d")
    model_path = str(get_settings().form_model_path)
    model_artifacts = load_model(model_path)
    model = model_artifacts.get("model")
    scaler = model_artifacts.get("scaler")
    query = (
        f"select t_h.team_name_model as Home, t_a.team_name_model as Away, "
        f"start_match as date, home_goals as HG, away_goals as AG, "
        f"psch as PSCH, pscd as PSCD, psca as PSCA "
        f"from matches join teams as t_h on home_team = t_h.team_id "
        f"join teams as t_a on away_team=t_a.team_id "
        f"where start_match >= '{last_year}' order by start_match asc"
    )
    df = pd.read_sql_query(query, engine())
    with Session() as session:
        today_matches = session.query(DataModels.Match).filter(
            DataModels.Match.start_match.between(
                datetime.fromisoformat(today), datetime.fromisoformat(tomorrow)
            )
        )
        for match in today_matches:
            home_team = (
                session.query(DataModels.Team)
                .filter(DataModels.Team.team_id == match.home_team)
                .first()
                .team_name_model
            )
            away_team = (
                session.query(DataModels.Team)
                .filter(DataModels.Team.team_id == match.away_team)
                .first()
                .team_name_model
            )

            home_form = utils.calculate_team_form(home_team, today, df)
            away_form = utils.calculate_team_form(away_team, today, df)
            home_stats = utils.calculate_team_stats(home_team, today, df)
            away_stats = utils.calculate_team_stats(away_team, today, df)

            psch = float(match.psch) if match.psch is not None else np.nan
            pscd = float(match.pscd) if match.pscd is not None else np.nan
            psca = float(match.psca) if match.psca is not None else np.nan

            home_adv = 1 if home_stats["avg_points_per_match"] > away_stats["avg_points_per_match"] else 0

            match_parameters_prepared = {
                "home_form_points": float(home_form["form_points"]),
                "away_form_points": float(away_form["form_points"]),
                "home_form_goals_scored": float(home_form["form_goals_scored"]),
                "away_form_goals_scored": float(away_form["form_goals_scored"]),
                "home_form_goals_conceded": float(home_form["form_goals_conceded"]),
                "away_form_goals_conceded": float(away_form["form_goals_conceded"]),
                "home_form_matches": float(home_form["form_matches_played"]),
                "away_form_matches": float(away_form["form_matches_played"]),
                "home_avg_form_points": float(home_form["avg_form_points"]),
                "away_avg_form_points": float(away_form["avg_form_points"]),
                "home_total_points": float(home_stats["total_points"]),
                "away_total_points": float(away_stats["total_points"]),
                "home_total_goals_scored": float(home_stats["total_goals_scored"]),
                "away_total_goals_scored": float(away_stats["total_goals_scored"]),
                "home_total_goals_conceded": float(home_stats["total_goals_conceded"]),
                "away_total_goals_conceded": float(away_stats["total_goals_conceded"]),
                "home_matches_played": float(home_stats["total_matches"]),
                "away_matches_played": float(away_stats["total_matches"]),
                "home_avg_points": float(home_stats["avg_points_per_match"]),
                "away_avg_points": float(away_stats["avg_points_per_match"]),
                "form_points_diff": float(home_form["form_points"] - away_form["form_points"]),
                "avg_points_diff": float(
                    home_stats["avg_points_per_match"] - away_stats["avg_points_per_match"]
                ),
                "goals_scored_diff": float(
                    home_stats["total_goals_scored"] / max(1, home_stats["total_matches"])
                    - away_stats["total_goals_scored"] / max(1, away_stats["total_matches"])
                ),
                "goals_conceded_diff": float(
                    home_stats["total_goals_conceded"] / max(1, home_stats["total_matches"])
                    - away_stats["total_goals_conceded"] / max(1, away_stats["total_matches"])
                ),
                "home_advantage": float(home_adv),
                "psch": psch,
                "pscd": pscd,
                "psca": psca,
            }

            features_df = pd.DataFrame([match_parameters_prepared])
            features_scaled = scaler.transform(features_df)
            prediction = model.predict(features_scaled)[0]
            logger.info(
                f"Предсказание для матча {home_team} vs {away_team} ({match.start_match}): {prediction}"
            )

            if hasattr(model, "predict_proba"):
                probabilities = model.predict_proba(features_scaled)[0]
            else:
                probabilities = [0, 0, 0]

            if probabilities[0] > probabilities[1] and probabilities[0] > probabilities[2]:
                match.predicted_score = DataModels.MatchResult.home
            elif probabilities[1] > probabilities[0] and probabilities[1] > probabilities[2]:
                match.predicted_score = DataModels.MatchResult.draw
            else:
                match.predicted_score = DataModels.MatchResult.away
            session.commit()
            logger.info(
                f"Обновлено предсказание для матча {home_team} vs {away_team} ({match.start_match}): "
                f"{match.predicted_score}, "
                f"вероятности - Home: {probabilities[0]:.2f}, Draw: {probabilities[1]:.2f}, "
                f"Away: {probabilities[2]:.2f}"
            )
    return
