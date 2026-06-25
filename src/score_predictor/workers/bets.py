"""Place bets (Kelly-sized) and settle them when match results are known."""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from typing import Optional

from score_predictor.data import manager as DataManager
from score_predictor.data import models as DataModels
from score_predictor.data.bankroll import BankrollManager


logger = logging.getLogger(__name__)


def _format_result(result: Optional[DataModels.MatchResult]) -> str:
    if result is None:
        return "None"
    if result == DataModels.MatchResult.home:
        return "home"
    if result == DataModels.MatchResult.draw:
        return "draw"
    return "away"


def make_bets_for_date(match_date: date, bet_size: float | None = None) -> int:
    """Create Kelly-sized bets for all matches in `match_date`.

    `bet_size` is ignored (kept for backward compatibility with old callers).
    Bet amount is derived from the current bankroll and the Kelly criterion.
    """
    created = 0

    start_dt = datetime.combine(match_date, datetime.min.time())
    end_dt = start_dt + timedelta(days=1)

    with DataManager.Session() as session:
        bm = BankrollManager(session)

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
            proba_f = float(match.predict_proba)
            if odd_f <= 1:
                continue

            bankroll = bm.get_balance()
            kelly_criterion = (odd_f * proba_f - 1.0) / (odd_f - 1.0)
            bet_amount = bankroll * (kelly_criterion / 4.0)
            if bet_amount < 0:
                bet_amount = 0.0

            bet = DataModels.Bet(
                match_id=match.match_id,
                bet_amount=float(bet_amount),
                bet_type=match.predicted_score,
                bet_odds=float(odd_f),
                kelly_criterion=float(kelly_criterion),
            )
            session.add(bet)
            session.flush()

            bm.deduct_bet(bet)
            session.commit()
            created += 1

    logger.info(f"Created {created} bets for {match_date}")
    return created


def settle_bets_for_date(match_date: date) -> int:
    """Update bet_result for all finished matches on `match_date` and write the
    matching settle transactions through BankrollManager.
    """
    settled = 0

    start_dt = datetime.combine(match_date, datetime.min.time())
    end_dt = start_dt + timedelta(days=1)

    with DataManager.Session() as session:
        bm = BankrollManager(session)
        matches = DataModels.get_matches_by_date(session, start_dt, end_dt)
        for m in matches:
            if m.winner is None:
                continue
            bets = DataModels.get_bets_by_match_id(session, m.match_id)
            for bet in bets:
                if bet.bet_result is not None:
                    # Already settled; skip (idempotency).
                    continue
                DataModels.update_bet_result(session, bet.bet_id, m.winner)
                bm.settle_bet(bet)
                settled += 1
        session.commit()

    logger.info(f"Settled {settled} bets for {match_date}")
    return settled
