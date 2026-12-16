"""Sync matches and Glicko ratings from the sstats API.

Time policy: `Match.start_match` is stored as naive datetime in Moscow time
(`Europe/Moscow`). The schema column is TIMESTAMP WITHOUT TIME ZONE; we treat
its contents as MSK by convention. The bot's APScheduler is also configured for
Europe/Moscow, so display and scheduling stay consistent regardless of the
host machine's TZ.
"""

from __future__ import annotations

import logging
import math
from datetime import date, datetime, timedelta
from typing import Any, Optional
from zoneinfo import ZoneInfo

import requests
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from score_predictor.config import get_settings
from score_predictor.data import models as DataModels
from score_predictor.data.connection import session as SessionFactory
from score_predictor.isolation import profile



logger = logging.getLogger(__name__)

MSK = ZoneInfo("Europe/Moscow")
_HISTORY_PAGE_LIMIT = 1000
LEAGUE_ID = 235  # РПЛ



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
        logger.warning("Match API returned a team without an ID")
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


def _api_get(path):
    selected = profile()
    url = get_settings().sstats_base_url + path
    params = {}
    if selected.rules["SSTATS_AUTH"] == "query":
        params["apikey"] = selected.require("SSTATS_API_KEY")
    try:
        response = requests.get(url, params=params, timeout=30, allow_redirects=False)
        if response.status_code != 200:
            selected.fail("SSTATS_BASE_URL", "match API returned an unsuccessful status")
        return response.json()
    except (requests.RequestException, ValueError):
        selected.fail("SSTATS_BASE_URL", "match API request failed")


def refresh_match_glicko(match_to_update: DataModels.Match) -> None:
    """Fetch /Games/glicko/{id} for a single match and update its glicko fields."""
    if not match_to_update.match_api_id:
        return
    payload = _api_get(f"/Games/glicko/{match_to_update.match_api_id}")
    if payload.get("status") != "OK":
        return
    glicko_data = _safe_get(payload, ["data", "glicko"]) or {}
    match_to_update.glicko_home_rating = glicko_data.get("homeRating")
    match_to_update.glicko_home_rd = glicko_data.get("homeRd")
    match_to_update.glicko_home_vol = glicko_data.get("homeVolatility")
    match_to_update.glicko_away_rating = glicko_data.get("awayRating")
    match_to_update.glicko_away_rd = glicko_data.get("awayRd")
    match_to_update.glicko_away_vol = glicko_data.get("awayVolatility")


def _validate_history(match, external_id):
    values = (
        match.psch, match.pscd, match.psca,
        match.glicko_home_rating, match.glicko_home_rd, match.glicko_home_vol,
        match.glicko_away_rating, match.glicko_away_rd, match.glicko_away_vol,
    )
    if not all(value is not None and math.isfinite(value) and value > 0 for value in values):
        profile().fail("dataset", f"incomplete odds or Glicko features for match {external_id}")
    if match.winner is None or min(match.home_goals, match.away_goals) < 0:
        profile().fail("dataset", f"invalid result for match {external_id}")


def _verify_history_page(payload: dict) -> None:
    size = len(payload["data"])
    totals = (payload.get("TotalCount"), payload.get("totalCount"))
    counts = (payload.get("count"), *totals)
    offset = payload.get("offset")
    if (
        any(count is not None and str(count) != str(size) for count in counts)
        or (offset is not None and str(offset) != "0")
        or size > _HISTORY_PAGE_LIMIT
        or (size == _HISTORY_PAGE_LIMIT and all(total is None for total in totals))
    ):
        profile().fail("dataset", "historical match response does not contain the complete result")


def sync_matches_for_date(target_date: date, *, history_ids: set[int] | None = None) -> int:
    """Sync РПЛ matches for `target_date` into the DB.

    Queries /Games/list with a `[target_date, target_date + 1 day]` window
    (sstats requires a non-empty window, From==To returns 0 matches).
    Upserts each returned match by match_api_id, refreshes glicko, and stores
    pre-match odds if the match has not started yet. Returns the count of
    processed matches.
    """
    date_from = target_date.strftime("%Y-%m-%d")
    date_to = (target_date + timedelta(days=1)).strftime("%Y-%m-%d")

    history = history_ids is not None
    path = f"/Games/list?LeagueId={LEAGUE_ID}&From={date_from}&To={date_to}"
    if history:
        path += f"&Limit={_HISTORY_PAGE_LIMIT}&Offset=0"
    data = _api_get(path)
    if not isinstance(data, dict) or data.get("status") != "OK" or not isinstance(data.get("data"), list):
        profile().fail("SSTATS_BASE_URL", "invalid match API response")
    if history:
        _verify_history_page(data)

    processed = 0

    with SessionFactory() as session:
        for match_response in data.get("data", []):
            match_api_id = match_response.get("id")
            if match_api_id is None:
                if history:
                    profile().fail("dataset", "history response contains a match without an external ID")
                continue
            try:
                match_api_id_int = int(match_api_id)
            except (TypeError, ValueError):
                if history:
                    profile().fail("dataset", "history response has an invalid match ID")
                logger.warning("Match API returned an invalid match ID")
                continue

            if history_ids is not None:
                start = _parse_api_datetime(match_response.get("date"))
                if start is None:
                    profile().fail("dataset", f"missing date for match {match_api_id_int}")
                if start.date() != target_date:
                    # The external range includes the next day and uses UTC.
                    if abs((start.date() - target_date).days) > 1:
                        profile().fail("dataset", f"out-of-range match {match_api_id_int}")
                    continue
                league_id = match_response.get("leagueId") or _safe_get(match_response, ["league", "id"])
                if league_id is not None and str(league_id) != str(LEAGUE_ID):
                    profile().fail("dataset", f"wrong league for match {match_api_id_int}")
                if match_api_id_int <= 0 or match_api_id_int in history_ids:
                    profile().fail("dataset", f"duplicate or invalid external ID {match_api_id_int} in history package")
                history_ids.add(match_api_id_int)
                if (
                    match_response.get("statusName") != "Finished"
                    or match_response.get("homeFTResult") is None
                    or match_response.get("awayFTResult") is None
                ):
                    profile().fail("dataset", f"missing final result for match {match_api_id_int}")
                if session.scalar(select(func.count()).select_from(DataModels.Match).where(
                    DataModels.Match.match_api_id == match_api_id_int,
                )) > 1:
                    profile().fail("dataset", f"duplicate stored match {match_api_id_int}")


            match_to_update = DataModels.get_match_by_api_id(session, match_api_id_int)
            season = _safe_get(match_response, ["season", "year"])

            if match_to_update is None:
                home_team = _ensure_team(session, match_response.get("homeTeam") or {})
                away_team = _ensure_team(session, match_response.get("awayTeam") or {})
                if home_team is None or away_team is None:
                    if history:
                        profile().fail("dataset", f"unresolved teams for match {match_api_id_int}")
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
                    if history:
                        profile().fail("dataset", f"cannot store match {match_api_id_int}")
                    continue

            _apply_match_common_fields(match_to_update, match_response)
            if season is not None:
                match_to_update.season = str(season)

            if history:
                if any(value is None for value in (
                    match_to_update.glicko_home_rating, match_to_update.glicko_home_rd,
                    match_to_update.glicko_home_vol, match_to_update.glicko_away_rating,
                    match_to_update.glicko_away_rd, match_to_update.glicko_away_vol,
                )):
                    refresh_match_glicko(match_to_update)
                _validate_history(match_to_update, match_api_id_int)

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
