"""Operation-scoped configuration access for model and worker code."""

from score_predictor.isolation import ROOT, profile


class Settings:
    repo_root = ROOT

    @property
    def is_test(self):
        return profile().mode == "test"

    @property
    def db_name(self):
        return profile().require("DB_NAME")

    @property
    def sstats_base_url(self):
        selected = profile()
        selected.check_sstats()
        return selected.require("SSTATS_BASE_URL").rstrip("/")

    @property
    def form_model_path(self):
        return profile().artifact("FORM_MODEL_PATH")

    @property
    def form_matches_history_csv(self):
        return profile().artifact("FORM_MATCHES_HISTORY_CSV")

    @property
    def glicko_rf_model_path(self):
        return profile().artifact("GLICKO_RF_MODEL_PATH")

    @property
    def rf_thresholds_model_path(self):
        return profile().artifact("RF_THRESHOLDS_MODEL_PATH")

    @property
    def glicko_home_advantage(self):
        selected = profile()
        try:
            return float(selected.values.get("GLICKO_HOME_ADVANTAGE", 10))
        except (ValueError, TypeError):
            selected.fail("GLICKO_HOME_ADVANTAGE", "expected a number")

    @property
    def default_dataset_csv(self):
        return profile().artifact("DEFAULT_DATASET_CSV")


def get_settings() -> Settings:
    profile()
    return Settings()
