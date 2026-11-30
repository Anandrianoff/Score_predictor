"""Glicko and bookmaker features for prediction on a stored match."""

import numpy as np
import pandas as pd


def build_match_features(match, home_rating, *, home_advantage=0):
    """Build the existing worker's features from the given base home rating."""
    psch = float(match.psch) if match.psch is not None else np.nan
    pscd = float(match.pscd) if match.pscd is not None else np.nan
    psca = float(match.psca) if match.psca is not None else np.nan
    away_rating = match.glicko_away_rating
    home_rd = match.glicko_home_rd
    away_rd = match.glicko_away_rd

    return pd.DataFrame([{
        "psch": psch,
        "pscd": pscd,
        "psca": psca,
        "glicko_home_rating": home_rating + home_advantage,
        "glicko_home_rd": home_rd,
        "glicko_home_vol": match.glicko_home_vol,
        "glicko_away_rating": away_rating,
        "glicko_away_rd": away_rd,
        "glicko_away_vol": match.glicko_away_vol,
        "rating_diff": home_rating - away_rating,
        "rating_sum": home_rating + away_rating,
        "rating_ratio": home_rating / (away_rating + 1e-6),
        "home_rd_inv": 1 / (home_rd + 1e-6),
        "away_rd_inv": 1 / (away_rd + 1e-6),
        "rd_diff": home_rd - away_rd,
        "rating_vs_bookie": (match.psch if match.psch is not None else 0)
        - (1 / (1 + 10 ** ((away_rating - home_rating) / 400))),
    }])
