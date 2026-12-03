"""Sync matches and Glicko ratings from the sstats API.

Time policy: `Match.start_match` is stored as naive datetime in Moscow time
(`Europe/Moscow`). The schema column is TIMESTAMP WITHOUT TIME ZONE; we treat
its contents as MSK by convention. The bot's APScheduler is also configured for
Europe/Moscow, so display and scheduling stay consistent regardless of the
host machine's TZ.
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from typing import Any, Optional
from zoneinfo import ZoneInfo

import requests
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from score_predictor.config import get_settings
from score_predictor.data import models as DataModels


settings = get_settings()

engine = create_engine(settings.sqlalchemy_url)
SessionFactory = sessionmaker(engine)

Base_url = settings.sstats_base_url

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

MSK = ZoneInfo("Europe/Moscow")
LEAGUE_ID = 235  # РПЛ


class SstatsApiError(RuntimeError):
    """Raised when the sstats API returns a non-OK status. Callers can decide
    whether to treat it as a hard failure (backfill: failed day) or swallow it
    (production bot: log + skip)."""


def _parse_api_datetime(dt: Optional[str]) -> Optional[datetime]:
    """API returns ISO8601 in UTC ('Z'). Convert to naive MSK datetime."""
    if not dt:
        return None
    utc_aware = datetime.fromisoformat(dt.replace("Z", "+00:00"))
    msk_aware = utc_aware.astimezone(MSK)
    return msk_aware.replace(tzinfo=None)


def _safe_get(dct: dict[str, Any], path: list[str]) -> Any:
    cur: Any = dct
    for key in path:
        if not isinstance(cur, dict):
            return None
        cur = cur.get(key)
    return cur


def _ensure_team(session: Session, team_obj: dict[str, Any]) -> Optional[DataModels.Team]:
    team_api_id = team_obj.get("id")
    team_name = team_obj.get("name") or team_obj.get("shortName") or ""
    if team_api_id is None:
        logger.warning(f"Команда без team_api_id (obj={team_obj})")
        return None

    existing = DataModels.get_team_by_api_id(session, team_api_id)
    if existing:
        return existing

    return DataModels.add_team(
        session=session,
        team_name=team_name or str(team_api_id),
        team_api_id=int(team_api_id),
        team_name_rus=team_name or str(team_api_id),
        team_name_model=team_name or str(team_api_id),
    )


def _apply_odds_to_match(match_to_update: DataModels.Match, match_response: dict[str, Any]) -> None:
    # API отдаёт closing-odds (на момент ближе к закрытию линии) и для прошедших матчей —
    # они нужны для обучения. Сохраняем всегда, когда есть.
    if match_response.get("odds") is None:
        return

    for odd in match_response.get("odds", []):
        if odd.get("marketId") != 1:
            continue
        for odd_outcome in odd.get("odds") or []:
            name = (odd_outcome.get("name") or "").lower()
            if name == "home":
                match_to_update.psch = odd_outcome.get("value")
            elif name == "draw":
                match_to_update.pscd = odd_outcome.get("value")
            elif name == "away":
                match_to_update.psca = odd_outcome.get("value")


def _apply_match_common_fields(match_to_update: DataModels.Match, match_response: dict[str, Any]) -> None:
    # TODO 04_05: after the first production release, handle rescheduling and
    # cancellation with the saved forecast and virtual bet before updating kickoff.
    match_to_update.start_match = _parse_api_datetime(match_response.get("date"))
    match_to_update.home_goals = match_response.get("homeFTResult")
    match_to_update.away_goals = match_response.get("awayFTResult")
    _apply_odds_to_match(match_to_update, match_response)

    if (
        match_to_update.home_goals is not None
        and match_to_update.away_goals is not None
        and match_response.get("statusName") == "Finished"
    ):
        if match_to_update.away_goals > match_to_update.home_goals:
            match_to_update.winner = DataModels.MatchResult.away
        elif match_to_update.home_goals > match_to_update.away_goals:
            match_to_update.winner = DataModels.MatchResult.home
        else:
            match_to_update.winner = DataModels.MatchResult.draw


def refresh_match_glicko(match_to_update: DataModels.Match) -> None:
    """Fetch /Games/glicko/{id} for a single match and update its glicko fields."""
    if not match_to_update.match_api_id:
        return
    url = Base_url + f"/Games/glicko/{match_to_update.match_api_id}"
    logger.info(f"Запрос к Glicko API: {url}")
    response = requests.get(url, timeout=30)
    payload = response.json()
    logger.info(f"Ответ от Glicko API: {response.status_code}")
    if payload.get("status") != "OK":
        return
    glicko_data = _safe_get(payload, ["data", "glicko"]) or {}
    match_to_update.glicko_home_rating = glicko_data.get("homeRating")
    match_to_update.glicko_home_rd = glicko_data.get("homeRd")
    match_to_update.glicko_home_vol = glicko_data.get("homeVolatility")
    match_to_update.glicko_away_rating = glicko_data.get("awayRating")
    match_to_update.glicko_away_rd = glicko_data.get("awayRd")
    match_to_update.glicko_away_vol = glicko_data.get("awayVolatility")


def sync_matches_for_date(target_date: date) -> int:
    """Sync РПЛ matches for `target_date` into the DB.

    Queries /Games/list with a `[target_date, target_date + 1 day]` window
    (sstats requires a non-empty window, From==To returns 0 matches).
    Upserts each returned match by match_api_id, refreshes glicko, and stores
    pre-match odds if the match has not started yet. Returns the count of
    processed matches.
    """
    date_from = target_date.strftime("%Y-%m-%d")
    date_to = (target_date + timedelta(days=1)).strftime("%Y-%m-%d")

    request_url = f"{Base_url}/Games/list?LeagueId={LEAGUE_ID}&From={date_from}&To={date_to}"
    response = requests.get(request_url, timeout=30)
    data = response.json()
    logger.info(f"Матчей для обновления: {data.get('count')} (запрос: {request_url})")
    if data.get("status") != "OK":
        raise SstatsApiError(
            f"API вернул не OK для списка матчей: status={data.get('status')!r} "
            f"(date={date_from}, url={request_url})"
        )

    processed = 0

    with SessionFactory() as session:
        for match_response in data.get("data", []):
            match_api_id = match_response.get("id")
            if match_api_id is None:
                continue
            try:
                match_api_id_int = int(match_api_id)
            except Exception:
                logger.warning(f"Некорректный match_api_id={match_api_id}")
                continue

            logger.info(
                f"Обновление/добавление матча: "
                f"{_safe_get(match_response, ['homeTeam', 'name'])} vs "
                f"{_safe_get(match_response, ['awayTeam', 'name'])} "
                f"({match_response.get('date')}, api_id={match_api_id_int})"
            )

            match_to_update = DataModels.get_match_by_api_id(session, match_api_id_int)
            season = _safe_get(match_response, ["season", "year"])

            if match_to_update is None:
                home_team = _ensure_team(session, match_response.get("homeTeam") or {})
                away_team = _ensure_team(session, match_response.get("awayTeam") or {})
                if home_team is None or away_team is None:
                    logger.warning(f"Не удалось определить команды для матча api_id={match_api_id_int}")
                    continue

                match_to_update = DataModels.add_match(
                    session=session,
                    home_team_id=home_team.team_id,
                    away_team_id=away_team.team_id,
                    match_api_id=match_api_id_int,
                    start_match=_parse_api_datetime(match_response.get("date")) or datetime.now(),
                    season=str(season) if season is not None else None,
                )
                if match_to_update is None:
                    continue

            _apply_match_common_fields(match_to_update, match_response)
            if season is not None:
                match_to_update.season = str(season)

            # refresh_match_glicko(match_to_update)

            logger.info(
                f"match_id={match_to_update.match_id} api_id={match_to_update.match_api_id} "
                f"season={match_to_update.season} start_match={match_to_update.start_match} "
                f"psch={match_to_update.psch} pscd={match_to_update.pscd} psca={match_to_update.psca} "
                f"home_goals={match_to_update.home_goals} away_goals={match_to_update.away_goals} "
                f"winner={match_to_update.winner}"
            )
            session.commit()
            processed += 1

    return processed
