"""Glicko-2 rating engine — локальная имплементация.

# [GLICKO V2 EXPERIMENT] — весь модуль является частью эксперимента "v2".
# Используется для расчёта собственных Glicko-2 рейтингов в параллель с sstats
# и записи их в колонки `matches.glicko_*_v2`. После завершения эксперимента —
# либо удалить (если sstats окажется лучше), либо превратить в основную логику.

Использует библиотеку `glicko2` с PyPI. Стандартные параметры Glickman 2012:
- initial rating: 1500
- initial RD: 350
- initial volatility: 0.06
- tau (system constant): 0.5

ВАЖНО:
- home advantage в расчёте НЕ учитывается (по решению на уровне эксперимента
  это компенсируется в обучении модели через отдельную фичу).
- Один матч обрабатывается как один rating period (упрощение от стандарта
  Glicko-2, где один период может включать несколько матчей одной команды).
"""

from __future__ import annotations

import logging
from typing import Iterable, Optional

from glicko2 import Player
from sqlalchemy.orm import Session

from score_predictor.data import models as DataModels
from score_predictor.data.models import Match, MatchResult


logger = logging.getLogger(__name__)


INITIAL_RATING = 1500.0
INITIAL_RD = 350.0
INITIAL_VOL = 0.06


class GlickoEngine:
    """Хранит текущее состояние рейтингов всех команд и обновляет его по матчам.

    Использование:
        eng = GlickoEngine()
        for match in matches_in_chronological_order:
            eng.apply_match(match)   # запишет snapshot в match.glicko_*_v2 и обновит рейтинги
    """

    def __init__(
        self,
        initial_rating: float = INITIAL_RATING,
        initial_rd: float = INITIAL_RD,
        initial_vol: float = INITIAL_VOL,
    ):
        self.initial_rating = initial_rating
        self.initial_rd = initial_rd
        self.initial_vol = initial_vol
        self._teams: dict[int, Player] = {}

    def _player(self, team_id: int) -> Player:
        if team_id not in self._teams:
            self._teams[team_id] = Player(
                rating=self.initial_rating,
                rd=self.initial_rd,
                vol=self.initial_vol,
            )
        return self._teams[team_id]

    def snapshot(self, team_id: int) -> tuple[float, float, float]:
        """Возвращает (rating, rd, vol) команды на текущий момент."""
        p = self._player(team_id)
        return p.getRating(), p.getRd(), p.vol

    def write_pre_match_snapshot(self, match: Match) -> None:
        """Записывает текущие рейтинги команд в `match.glicko_*_v2` (pre-match)."""
        h_rating, h_rd, h_vol = self.snapshot(match.home_team)
        a_rating, a_rd, a_vol = self.snapshot(match.away_team)
        match.glicko_home_rating_v2 = h_rating
        match.glicko_home_rd_v2 = h_rd
        match.glicko_home_vol_v2 = h_vol
        match.glicko_away_rating_v2 = a_rating
        match.glicko_away_rd_v2 = a_rd
        match.glicko_away_vol_v2 = a_vol

    def update_after_match(self, home_team_id: int, away_team_id: int, winner: MatchResult) -> None:
        """Обновляет рейтинги обеих команд по результату."""
        home_player = self._player(home_team_id)
        away_player = self._player(away_team_id)

        # Снимок ДО — обновления должны быть независимыми друг от друга.
        h_rating_pre = home_player.getRating()
        h_rd_pre = home_player.getRd()
        a_rating_pre = away_player.getRating()
        a_rd_pre = away_player.getRd()

        if winner == MatchResult.home:
            home_outcome, away_outcome = 1.0, 0.0
        elif winner == MatchResult.away:
            home_outcome, away_outcome = 0.0, 1.0
        else:  # draw
            home_outcome, away_outcome = 0.5, 0.5

        home_player.update_player([a_rating_pre], [a_rd_pre], [home_outcome])
        away_player.update_player([h_rating_pre], [h_rd_pre], [away_outcome])

    def apply_match(self, match: Match) -> None:
        """Полный цикл: пишет pre-match snapshot, затем обновляет рейтинги если матч завершён."""
        self.write_pre_match_snapshot(match)
        if match.winner is not None:
            self.update_after_match(match.home_team, match.away_team, match.winner)


def recompute_all_v2(session: Session, commit_every: int = 200) -> int:
    """Пересчитывает Glicko v2 для всех матчей в БД хронологически.

    Идемпотентно — пишет в `_v2` колонки, не трогает оригинальные `glicko_*`.
    Возвращает количество обработанных матчей.
    """
    matches: list[Match] = (
        session.query(Match)
        .filter(Match.start_match.isnot(None))
        .order_by(Match.start_match.asc(), Match.match_id.asc())
        .all()
    )
    if not matches:
        logger.info("В БД нет матчей со start_match — нечего пересчитывать.")
        return 0

    logger.info(f"Запуск пересчёта Glicko v2 для {len(matches)} матчей...")
    engine = GlickoEngine()
    processed = 0
    for match in matches:
        engine.apply_match(match)
        processed += 1
        if processed % commit_every == 0:
            session.commit()
            logger.info(f"Обработано {processed}/{len(matches)}")

    session.commit()
    logger.info(f"Готово. Обработано всего: {processed}")
    return processed
