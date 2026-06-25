"""Bankroll management — single point of truth for the betting balance.

Balance is derived: `SUM(transactions.amount)`. The `transactions` table is the
event log; no snapshot column is maintained. Every bet movement (placement,
settlement, deposit) goes through a `BankrollManager` method so that the log
stays consistent.
"""

from __future__ import annotations

import logging
from datetime import datetime

from sqlalchemy import func
from sqlalchemy.orm import Session

from score_predictor.data.models import Bet, MatchResult, Transaction, TransactionType


logger = logging.getLogger(__name__)


class BankrollManager:
    def __init__(self, session: Session):
        self._session = session

    def get_balance(self) -> float:
        """Current balance = SUM(transactions.amount). 0.0 if no transactions yet."""
        total = self._session.query(func.sum(Transaction.amount)).scalar()
        return float(total or 0.0)

    def deposit(self, amount: float) -> Transaction:
        """Add funds to the bankroll. Not linked to any bet (bet_id is NULL)."""
        if amount <= 0:
            raise ValueError(f"Deposit amount must be positive, got {amount}")
        tx = Transaction(
            date_time=datetime.now(),
            amount=float(amount),
            type=TransactionType.deposit,
            bet_id=None,
        )
        self._session.add(tx)
        self._session.flush()
        logger.info(f"Deposit {amount:.2f} → balance {self.get_balance():.2f}")
        return tx

    def deduct_bet(self, bet: Bet) -> Transaction:
        """Record bet placement: amount = -bet.bet_amount, type=bet."""
        tx = Transaction(
            date_time=datetime.now(),
            amount=-float(bet.bet_amount),
            type=TransactionType.bet,
            bet_id=int(bet.bet_id),
        )
        self._session.add(tx)
        self._session.flush()
        logger.info(
            f"Bet {bet.bet_id}: deducted {bet.bet_amount:.2f} → balance {self.get_balance():.2f}"
        )
        return tx

    def settle_bet(self, bet: Bet) -> Transaction:
        """Record bet settlement after match result is known.

        Requires `bet.bet_result` and `bet.bet_profit` to be set already
        (i.e. `update_bet_result` was called).

        - Won  (bet_type == bet_result):  amount = bet.bet_amount + bet.bet_profit
          (stake returns + profit; e.g. 1000 staked @ odds 2.0 won → +2000)
        - Lost: amount = 0
          (stake already deducted on placement; settlement row written for audit)
        """
        if bet.bet_result is None:
            raise ValueError(f"Bet {bet.bet_id} has no bet_result yet; cannot settle")

        won = bet.bet_type == bet.bet_result
        if won:
            payout = float(bet.bet_amount) + float(bet.bet_profit or 0.0)
        else:
            payout = 0.0

        tx = Transaction(
            date_time=datetime.now(),
            amount=payout,
            type=TransactionType.settle,
            bet_id=int(bet.bet_id),
        )
        self._session.add(tx)
        self._session.flush()
        outcome = "won" if won else "lost"
        logger.info(
            f"Bet {bet.bet_id}: settled ({outcome}), payout {payout:.2f} → balance {self.get_balance():.2f}"
        )
        return tx
