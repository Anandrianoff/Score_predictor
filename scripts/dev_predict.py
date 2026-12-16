"""Preview predictions for the latest match day in the local development database."""

from __future__ import annotations

import argparse
import logging
from datetime import timedelta

from score_predictor.isolation import add_mode, cli_profile, guarded


logger = logging.getLogger(__name__)
DB_NAME = "DbScore_test"


@guarded
def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    add_mode(parser)
    selected = cli_profile(parser.parse_args(), "dev_predict", modes=("dev",))
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    selected.check_database()
    model_path = selected.artifact("GLICKO_RF_MODEL_PATH")

    from sqlalchemy import func, select
    from sqlalchemy.exc import OperationalError, ProgrammingError, SQLAlchemyError
    from sqlalchemy.orm import Session, aliased

    from score_predictor.data.connection import engine
    from score_predictor.data.models import Match, MatchResult, Team
    from score_predictor.ml.features.glicko_match import build_match_features
    from score_predictor.ml.serving.model_io import load_model_artifacts

    artifacts = load_model_artifacts(model_path)
    connection_engine = engine()
    try:
        with Session(connection_engine) as session:
            if session.scalar(select(func.current_database())) != DB_NAME:
                logger.error("Подключение dev должно вести в базу %s.", DB_NAME)
                return 1
            latest = session.scalar(select(func.max(Match.start_match)))
            if latest is None:
                logger.info("В %s нет матчей с указанной датой начала.", DB_NAME)
                return 0

            # start_match is a timestamp without time zone stored as Moscow local time.
            day = latest.date()
            home_team = aliased(Team)
            away_team = aliased(Team)
            # Local databases may predate the optional Glicko v2 experiment columns.
            matches = session.execute(
                select(
                    Match.start_match,
                    Match.psch,
                    Match.pscd,
                    Match.psca,
                    Match.glicko_home_rating,
                    Match.glicko_home_rd,
                    Match.glicko_home_vol,
                    Match.glicko_away_rating,
                    Match.glicko_away_rd,
                    Match.glicko_away_vol,
                    home_team.team_name_rus.label("home"),
                    away_team.team_name_rus.label("away"),
                )
                .join(home_team, home_team.team_id == Match.home_team)
                .join(away_team, away_team.team_id == Match.away_team)
                .where(Match.start_match >= day, Match.start_match < day + timedelta(days=1))
                .order_by(Match.start_match, Match.match_id)
            ).all()
            logger.info("В %s найдено матчей за %s (МСК): %d.", DB_NAME, day, len(matches))
            scaler = artifacts["scaler"]
            model = artifacts["model"]
            encoder = artifacts["label_encoder"]
            columns = artifacts["feature_columns"]
            lines = ["────── Прогнозы dev ──────", f"📅 Прогнозы на {day:%d.%m.%Y} (МСК)"]
            for number, match in enumerate(matches, start=1):
                # glicko_rf_v2.py adds 10 to the home rating before computing derived features.
                features = build_match_features(match, match.glicko_home_rating + 10)
                scaled = scaler.transform(features[columns].to_numpy())
                result = MatchResult[encoder.inverse_transform(model.predict(scaled))[0]]
                winner = {
                    MatchResult.home: match.home,
                    MatchResult.draw: "ничья",
                    MatchResult.away: match.away,
                }[result]
                lines.extend([
                    f"{number}. {match.home} — {match.away} ({match.start_match:%H:%M})",
                    f"Предполагаемый победитель: {winner}",
                    "",
                ])
    except OperationalError:
        logger.error(
            "Не удалось подключиться к локальной базе %s. Проверьте PostgreSQL, порт и учётные данные dev.",
            DB_NAME,
        )
        return 1
    except ProgrammingError as error:
        logger.error(
            "Не удалось прочитать схему локальной базы %s (SQLSTATE %s). Проверьте таблицы matches и teams.",
            DB_NAME,
            getattr(error.orig, "pgcode", None) or "—",
        )
        return 1
    except SQLAlchemyError:
        logger.error("Не удалось прочитать матчи из локальной базы %s.", DB_NAME)
        return 1
    except FileNotFoundError:
        logger.error("Файл сохранённой модели отсутствует: %s", model_path.name)
        return 1
    finally:
        connection_engine.dispose()

    lines.append("────── Конец прогноза ──────")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
