import enum
import logging
from datetime import datetime, timedelta
from typing import Optional

from psycopg2 import IntegrityError
from sqlalchemy import Float, ForeignKey, String
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column


from score_predictor.isolation import IsolationError

logger = logging.getLogger(__name__)


class Base(DeclarativeBase):
    pass


class Team(Base):
    __tablename__ = "teams"

    team_id: Mapped[int] = mapped_column(primary_key=True)
    team_name: Mapped[str] = mapped_column(String)
    team_name_rus: Mapped[str] = mapped_column(String)
    team_name_model: Mapped[str] = mapped_column(String)
    team_api_id: Mapped[Optional[int]]


class MatchResult(enum.Enum):
    home = "h"
    away = "a"
    draw = "d"


class TransactionType(enum.Enum):
    bet = "bet"
    settle = "settle"
    deposit = "deposit"


class Match(Base):
    __tablename__ = "matches"

    match_id: Mapped[int] = mapped_column(primary_key=True)
    match_api_id: Mapped[Optional[int]]
    home_team: Mapped[int] = mapped_column(ForeignKey("teams.team_id"))
    away_team: Mapped[int] = mapped_column(ForeignKey("teams.team_id"))
    season: Mapped[Optional[str]] = mapped_column(String)
    start_match: Mapped[Optional[datetime]]
    home_goals: Mapped[Optional[int]]
    away_goals: Mapped[Optional[int]]
    winner: Mapped[Optional[MatchResult]]
    psch: Mapped[Optional[float]]
    pscd: Mapped[Optional[float]]
    psca: Mapped[Optional[float]]
    glicko_home_rating: Mapped[Optional[float]]
    glicko_home_rd: Mapped[Optional[float]]
    glicko_home_vol: Mapped[Optional[float]]
    glicko_away_rating: Mapped[Optional[float]]
    glicko_away_rd: Mapped[Optional[float]]
    glicko_away_vol: Mapped[Optional[float]]
    predicted_score: Mapped[Optional[MatchResult]]
    predict_proba: Mapped[Optional[float]] = mapped_column(Float)

    # [GLICKO V2 EXPERIMENT] Локальный расчёт Glicko-2 в параллель с sstats.
    # Удалить эти 6 колонок (либо оригинальные glicko_*) после эксперимента.
    glicko_home_rating_v2: Mapped[Optional[float]]
    glicko_home_rd_v2: Mapped[Optional[float]]
    glicko_home_vol_v2: Mapped[Optional[float]]
    glicko_away_rating_v2: Mapped[Optional[float]]
    glicko_away_rd_v2: Mapped[Optional[float]]
    glicko_away_vol_v2: Mapped[Optional[float]]


class Bet(Base):
    __tablename__ = "bets"

    bet_id: Mapped[int] = mapped_column(primary_key=True)
    match_id: Mapped[int] = mapped_column(ForeignKey("matches.match_id"))
    bet_amount: Mapped[float]
    bet_type: Mapped[MatchResult]
    bet_odds: Mapped[float]
    bet_result: Mapped[Optional[MatchResult]]
    bet_profit: Mapped[Optional[float]]
    kelly_criterion: Mapped[Optional[float]] = mapped_column(Float)


class Predictions_all_models(Base):
    __tablename__ = "predictions_all_models"

    id: Mapped[int] = mapped_column(primary_key=True)
    match_id: Mapped[int] = mapped_column(ForeignKey("matches.match_id"))
    is_main_model: Mapped[bool]
    model_name: Mapped[str]
    predicted_result: Mapped[MatchResult]


class Transaction(Base):
    __tablename__ = "transactions"

    id: Mapped[int] = mapped_column(primary_key=True)
    date_time: Mapped[datetime] = mapped_column()
    amount: Mapped[float] = mapped_column(Float)
    type: Mapped[TransactionType]
    # NULL для deposit (нет связанной ставки); для bet/settle — id ставки
    bet_id: Mapped[Optional[int]] = mapped_column(ForeignKey("bets.bet_id"), nullable=True)


def add_prediction(
    session: Session,
    match_id: int,
    main_model: bool,
    model_name: str,
    predicted_result: MatchResult,
) -> Optional[Predictions_all_models]:
    try:
        match = get_match_by_id(session, match_id)
        if not match:
            logger.error(f"Матч с ID {match_id} не найден")
            return None

        prediction = Predictions_all_models(
            match_id=match_id,
            is_main_model=main_model,
            model_name=model_name,
            predicted_result=predicted_result,
        )

        session.add(prediction)
        session.commit()

        logger.info(f"✅ Предсказание #{prediction.id} добавлена на матч ID {match_id}. Модель {model_name}")
        return prediction
    except IsolationError:
        raise
    except Exception as e:
        session.rollback()
        logger.error(f"Ошибка при добавлении предсказания на матч ID {match_id}. Модель {model_name}: {type(e).__name__}")
        return None


def update_bet_result(
    session: Session,
    bet_id: int,
    match_result: MatchResult,
) -> Optional[Bet]:
    try:
        bet = session.get(Bet, bet_id)
        if not bet:
            logger.error(f"Ставка с ID {bet_id} не найдена")
            return None

        bet.bet_result = match_result

        if bet.bet_type == match_result:
            bet.bet_profit = bet.bet_amount * bet.bet_odds - bet.bet_amount
        else:
            bet.bet_profit = -bet.bet_amount

        session.commit()
        logger.info(f"✅ Ставка #{bet_id} обновлена с результатом {match_result} и прибылью {bet.bet_profit}")
        return bet
    except IsolationError:
        raise
    except Exception as e:
        session.rollback()
        logger.error(f"Ошибка при обновлении ставки с ID {bet_id}: {type(e).__name__}")
        return None


def add_bet(
    session: Session,
    match_id: int,
    bet_amount: float,
    bet_type: MatchResult,
    bet_odds: float,
) -> Optional[Bet]:
    try:
        match = get_match_by_id(session, match_id)
        if not match:
            logger.error(f"Матч с ID {match_id} не найден")
            return None

        new_bet = Bet(
            match_id=match_id,
            bet_amount=bet_amount,
            bet_type=bet_type,
            bet_odds=bet_odds,
        )

        session.add(new_bet)
        session.commit()
        logger.info(f"✅ Ставка #{new_bet.bet_id} добавлена на матч ID {match_id}")
        return new_bet
    except IntegrityError as e:
        session.rollback()
        logger.error(f"Ошибка целостности данных при добавлении ставки на матч ID {match_id}: {type(e).__name__}")
        return None
    except IsolationError:
        raise
    except Exception as e:
        session.rollback()
        logger.error(f"Неожиданная ошибка при добавлении ставки на матч ID {match_id}: {type(e).__name__}")
        return None


def get_bets_by_match_id(session: Session, match_id: int) -> list[Bet]:
    try:
        bets = session.query(Bet).filter(Bet.match_id == match_id).all()
        logger.info(f"Найдено {len(bets)} ставок для матча ID {match_id}")
        return bets
    except IsolationError:
        raise
    except Exception as e:
        logger.error(f"Ошибка при получении ставок для матча ID {match_id}: {type(e).__name__}")
        return []


def add_team(
    session: Session,
    team_name: str,
    team_api_id: Optional[int] = None,
    team_name_rus: Optional[str] = None,
    team_name_model: Optional[str] = None,
) -> Optional[Team]:
    try:
        existing_team = session.query(Team).filter(Team.team_name == team_name).first()
        if existing_team:
            logger.warning(f"Команда '{team_name}' уже существует с ID {existing_team.team_id}")
            return existing_team

        new_team = Team(
            team_name=team_name,
            team_api_id=team_api_id,
            team_name_rus=team_name_rus,
            team_name_model=team_name_model,
        )

        session.add(new_team)
        session.commit()
        logger.info(f"✅ Команда '{team_name}' успешно добавлена с ID {new_team.team_id}")
        return new_team
    except IntegrityError as e:
        session.rollback()
        logger.error(f"Ошибка целостности данных при добавлении команды '{team_name}': {type(e).__name__}")
        return None
    except IsolationError:
        raise
    except Exception as e:
        session.rollback()
        logger.error(f"Неожиданная ошибка при добавлении команды '{team_name}': {type(e).__name__}")
        return None


def add_match(
    session: Session,
    home_team_id: int,
    away_team_id: int,
    match_api_id: Optional[int] = None,
    start_match: Optional[datetime] = None,
    season: Optional[str] = None,
    home_goals: Optional[int] = None,
    away_goals: Optional[int] = None,
    psch: Optional[float] = None,
    pscd: Optional[float] = None,
    psca: Optional[float] = None,
    winner: Optional[MatchResult] = None,
    home_rating: Optional[float] = None,
    home_rd: Optional[float] = None,
    home_vol: Optional[float] = None,
    away_rating: Optional[float] = None,
    away_rd: Optional[float] = None,
    away_vol: Optional[float] = None,
    predicted_score: Optional[MatchResult] = None,
) -> Optional[Match]:
    try:
        home_team = session.get(Team, home_team_id)
        away_team = session.get(Team, away_team_id)

        if not home_team:
            logger.error(f"Домашняя команда с ID {home_team_id} не найдена")
            return None
        if not away_team:
            logger.error(f"Гостевая команда с ID {away_team_id} не найдена")
            return None

        if home_goals is not None and away_goals is not None and winner is None:
            if home_goals > away_goals:
                winner = MatchResult.home
            elif home_goals < away_goals:
                winner = MatchResult.away
            else:
                winner = MatchResult.draw

        new_match = Match(
            home_team=home_team_id,
            away_team=away_team_id,
            start_match=start_match or datetime.now(),
            season=season,
            home_goals=home_goals,
            away_goals=away_goals,
            winner=winner,
            psch=psch,
            pscd=pscd,
            psca=psca,
            glicko_home_rating=home_rating,
            glicko_home_rd=home_rd,
            glicko_home_vol=home_vol,
            glicko_away_rating=away_rating,
            glicko_away_rd=away_rd,
            glicko_away_vol=away_vol,
            predicted_score=predicted_score,
            match_api_id=match_api_id,
        )

        session.add(new_match)
        session.commit()
        logger.info(
            f"✅ Матч #{new_match.match_id} добавлен: "
            f"{home_team.team_name} vs {away_team.team_name} "
            f"({home_goals}:{away_goals})"
        )
        return new_match
    except IntegrityError as e:
        session.rollback()
        logger.error(f"Ошибка целостности данных при добавлении матча: {type(e).__name__}")
        return None
    except IsolationError:
        raise
    except Exception as e:
        session.rollback()
        logger.error(f"Неожиданная ошибка при добавлении матча: {type(e).__name__}")
        return None


def get_team_by_api_id(session: Session, team_api_id: int) -> Optional[Team]:
    try:
        logger.info(f"Поиск команды с API ID '{team_api_id}'")
        team = session.query(Team).filter(Team.team_api_id == team_api_id).first()
        if team:
            logger.info(f"Команда с API ID '{team_api_id}' найдена: {team.team_name} (ID {team.team_id})")
        else:
            logger.warning(f"Команда с API ID '{team_api_id}' не найдена")
        return team
    except IsolationError:
        raise
    except Exception as e:
        logger.error(f"Ошибка при получении команды по API ID '{team_api_id}': {type(e).__name__}")
        return None


def get_matches_by_date(session: Session, date: datetime, end_date: Optional[datetime] = None) -> list[Match]:
    try:
        if isinstance(date, str):
            date = datetime.strptime(date, "%Y-%m-%d")

        if end_date:
            if isinstance(end_date, str):
                end_date = datetime.strptime(end_date, "%Y-%m-%d")
        else:
            end_date = date + timedelta(days=1)

        matches = (
            session.query(Match)
            .filter(Match.start_match >= date, Match.start_match < end_date)
            .order_by(Match.start_match)
            .all()
        )
        logger.info(f"Найдено {len(matches)} матчей с {date} по {end_date}")
        return matches
    except IsolationError:
        raise
    except Exception as e:
        logger.error(f"Ошибка при получении матчей за период: {type(e).__name__}")
        return []


def get_team_by_id(session: Session, team_id: int) -> Optional[Team]:
    try:
        team = session.get(Team, team_id)
        if team:
            logger.info(f"Команда с ID {team_id} найдена: {team.team_name}")
        else:
            logger.warning(f"Команда с ID {team_id} не найдена")
        return team
    except IsolationError:
        raise
    except Exception as e:
        logger.error(f"Ошибка при получении команды с ID {team_id}: {type(e).__name__}")
        return None


def get_match_by_api_id(session: Session, match_api_id: int) -> Optional[Match]:
    try:
        logger.info(f"Поиск матча с API ID '{match_api_id}'")
        match = session.query(Match).filter(Match.match_api_id == match_api_id).first()
        if match:
            logger.info(
                f"Матч с API ID '{match_api_id}' найден: {match.home_team} vs {match.away_team} (ID {match.match_id})"
            )
        else:
            logger.warning(f"Матч с API ID '{match_api_id}' не найден")
        return match
    except IsolationError:
        raise
    except Exception as e:
        logger.error(f"Ошибка при получении матча по API ID '{match_api_id}': {type(e).__name__}")
        return None


def get_match_by_id(session: Session, match_id: int) -> Optional[Match]:
    try:
        match = session.get(Match, match_id)
        if match:
            logger.info(f"Матч с ID {match_id} найден: {match.home_team} vs {match.away_team}")
        else:
            logger.warning(f"Матч с ID {match_id} не найден")
        return match
    except IsolationError:
        raise
    except Exception as e:
        logger.error(f"Ошибка при получении матча с ID {match_id}: {type(e).__name__}")
        return None
