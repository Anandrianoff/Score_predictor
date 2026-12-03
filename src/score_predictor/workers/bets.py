"""Place fixed virtual bets and settle them when match results are known."""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
import math

from score_predictor.data import manager as DataManager
from score_predictor.data import models as DataModels


logger = logging.getLogger(__name__)


FIXED_BET_AMOUNT = 1000


def make_bets_for_date(match_date: date, bet_size: float | None = None) -> int:
    """Create one fixed virtual bet per match with a forecast and usable odds.

    `bet_size` is ignored (kept for backward compatibility with old callers).
    Bankroll movements are disabled in V1.
    """
    created = 0

    start_dt = datetime.combine(match_date, datetime.min.time())
    end_dt = start_dt + timedelta(days=1)

    with DataManager.Session() as session:
        matches = DataModels.get_matches_by_date(session, start_dt, end_dt)
        for match in matches:
            if match.predicted_score is None or match.predict_proba is None:
                continue

            if match.predicted_score == DataModels.MatchResult.home:
                odd = match.psch
            elif match.predicted_score == DataModels.MatchResult.draw:
                odd = match.pscd
            else:
                odd = match.psca

            if odd is None:
                continue

            odd_f = float(odd)
            if not math.isfinite(odd_f) or odd_f <= 1:
                continue

            session.get(DataModels.Match, match.match_id, with_for_update=True)
            if DataModels.get_bets_by_match_id(session, match.match_id):
                continue

            bet = DataModels.Bet(
                match_id=match.match_id,
                bet_amount=FIXED_BET_AMOUNT,
                bet_type=match.predicted_score,
                bet_odds=float(odd_f),
            )
            session.add(bet)
            session.commit()
            created += 1

    logger.info(f"Created {created} bets for {match_date}")
    return created


def settle_bets_for_date(match_date: date) -> int:
    """Record results and profit for virtual bets on finished matches."""
    settled = 0

    start_dt = datetime.combine(match_date, datetime.min.time())
    end_dt = start_dt + timedelta(days=1)

    with DataManager.Session() as session:
        matches = DataModels.get_matches_by_date(session, start_dt, end_dt)
        for m in matches:
            if m.winner is None:
                continue
            bets = DataModels.get_bets_by_match_id(session, m.match_id)
            for bet in bets:
                if bet.bet_result is not None:
                    # Already settled; skip (idempotency).
                    continue
                if DataModels.update_bet_result(session, bet.bet_id, m.winner) is not None:
                    settled += 1
        session.commit()

    logger.info(f"Settled {settled} bets for {match_date}")
    return settled
