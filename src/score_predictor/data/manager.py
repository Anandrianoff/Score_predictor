from datetime import datetime, timedelta
from typing import Optional
from score_predictor.data import api_models
from score_predictor.data import models as DataModels
from score_predictor.data.api_models import BetResultsDTO, MatchesResponse
from score_predictor.data.connection import session as Session


def make_bet(
    match_id: int,
    bet_amount: float,
    bet_type: DataModels.MatchResult,
    bet_odds: float,
):
    with Session() as session:
        return DataModels.add_bet(session, match_id, bet_amount, bet_type, bet_odds)


def update_bet_result_by_match_id(match_id: int, winner_fact: DataModels.MatchResult):
    with Session() as session:
        bets = DataModels.get_bets_by_match_id(session, match_id)
        if bets:
            bet = bets[0]
            print(f"Нашлась ставка с id {bet.bet_id} и кэф {bet.bet_odds}")
            DataModels.update_bet_result(session, bet.bet_id, winner_fact)
            return bet
        return None


def get_matches_by_date(date) -> MatchesResponse:
    matches_response = MatchesResponse()
    matches_response.date = date
    matches_response.matches = []
    with Session() as session:
        matches = DataModels.get_matches_by_date(session, date)
        if matches:
            for match in matches:
                filled_match = api_models.MatchDTO()
                filled_match.match_id = match.match_id
                filled_match.home_team_id = match.home_team
                filled_match.home_team_name_rus = DataModels.get_team_by_id(
                    session, match.home_team
                ).team_name_rus
                filled_match.away_team_id = match.away_team
                filled_match.away_team_name_rus = DataModels.get_team_by_id(
                    session, match.away_team
                ).team_name_rus
                filled_match.start_match = match.start_match
                filled_match.home_goals = match.home_goals
                filled_match.away_goals = match.away_goals
                filled_match.winner_predict = match.predicted_score
                filled_match.odd = None
                filled_match.winner_fact = match.winner
                print(match.predicted_score)
                if match.predicted_score == DataModels.MatchResult.home:
                    filled_match.odd = match.psch
                elif match.predicted_score == DataModels.MatchResult.draw:
                    filled_match.odd = match.pscd
                elif match.predicted_score == DataModels.MatchResult.away:
                    filled_match.odd = match.psca
                bets = DataModels.get_bets_by_match_id(session, match.match_id)
                if bets:
                    bet = min(bets, key=lambda item: item.bet_id)
                    filled_match.bet_amount = bet.bet_amount
                    filled_match.bet_odds = bet.bet_odds
                    filled_match.bet_profit = bet.bet_profit
                print(f"filled_match: {filled_match.__dict__}")
                matches_response.matches.append(filled_match)
    return matches_response


def get_bet_results_by_date(start_date: Optional[datetime] = None, end_date: Optional[datetime] = None) -> Optional[BetResultsDTO]:
    if start_date is None:
        start_date = datetime.now()
    if end_date is None:
        end_date = datetime.now() + timedelta(days=1)

    with Session() as session:
        matches = DataModels.get_matches_by_date(session, start_date, end_date)
        if matches:
            bet_results = BetResultsDTO()
            bet_results.bet_amount = 0
            bet_results.bet_profit = 0
            bet_results.matches_count = 0
            bet_results.guess_matches = 0
            bet_results.not_guess_matches = 0
            for match in matches:
                bets = DataModels.get_bets_by_match_id(session, match.match_id)
                if bets:
                    for bet in bets:
                        if bet.bet_result is None or bet.bet_profit is None:
                            continue
                        bet_results.matches_count += 1
                        print(f"{match.match_id}, {bet.bet_type}, {bet.bet_result}")
                        bet_results.bet_amount += bet.bet_amount
                        bet_results.bet_profit += bet.bet_profit
                        if bet.bet_type == bet.bet_result:
                            bet_results.guess_matches += 1
                        else:
                            bet_results.not_guess_matches += 1
            return bet_results
    return None
