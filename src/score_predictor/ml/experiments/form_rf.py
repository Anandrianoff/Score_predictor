from sqlalchemy import text

import pandas as pd
import numpy as np
from sklearn.preprocessing import LabelEncoder, StandardScaler
from sklearn.ensemble import RandomForestClassifier
from score_predictor.data.connection import training_snapshot
from score_predictor.isolation import guarded
from score_predictor.ml.experiments.glicko_rf_v2 import publish_new_model, training_arguments
from score_predictor.utils import team_stats as utils


FORM_TRAINING_SQL = text("""
    SELECT home.team_name AS "Home", away.team_name AS "Away",
           start_match AS "Date", season AS "Season",
           home_goals AS "HG", away_goals AS "AG", psch AS "PSCH",
           pscd AS "PSCD", psca AS "PSCA", winner AS "Res"
    FROM matches
    JOIN teams AS home ON home_team = home.team_id
    JOIN teams AS away ON away_team = away.team_id
    WHERE start_match < :cutoff AND winner IN ('away', 'draw', 'home')
          AND home_goals IS NOT NULL AND away_goals IS NOT NULL
    ORDER BY season, start_match, match_id
""")


def read_form_matches(connection, cutoff):
    matches = pd.read_sql(FORM_TRAINING_SQL, connection, params={"cutoff": cutoff})
    matches["Res"] = matches["Res"].map({"home": "H", "draw": "D", "away": "A"})
    encoder = LabelEncoder()
    matches["Result_encoded"] = encoder.fit_transform(matches["Res"])
    return matches, encoder


def create_features(df):
    """Создание признаков для всех матчей"""
    features = []
    
    for idx, row in df.iterrows():
        home_team = row['Home']
        away_team = row['Away']
        match_date = row['Date']
        
        # Форма команд (последние 5 матчей с весами)
        home_form = utils.calculate_team_form(home_team, match_date, df)
        away_form = utils.calculate_team_form(away_team, match_date, df)
        
        # Общая статистика команд
        home_stats = utils.calculate_team_stats(home_team, match_date, df)
        away_stats = utils.calculate_team_stats(away_team, match_date, df)
        
        # Коэффициенты букмекеров (нормализованные)
        psch = row.get('PSCH', np.nan)
        pscd = row.get('PSCD', np.nan)
        psca = row.get('PSCA', np.nan)
        
        # Преимущество домашней команды
        home_advantage = 1 if home_stats['avg_points_per_match'] > away_stats['avg_points_per_match'] else 0
        
        feature_row = {
            # Форма команд
            'home_form_points': home_form['form_points'],
            'away_form_points': away_form['form_points'],
            'home_form_goals_scored': home_form['form_goals_scored'],
            'away_form_goals_scored': away_form['form_goals_scored'],
            'home_form_goals_conceded': home_form['form_goals_conceded'],
            'away_form_goals_conceded': away_form['form_goals_conceded'],
            'home_form_matches': home_form['form_matches_played'],
            'away_form_matches': away_form['form_matches_played'],
            'home_avg_form_points': home_form['avg_form_points'],
            'away_avg_form_points': away_form['avg_form_points'],
            
            # Общая статистика
            'home_total_points': home_stats['total_points'],
            'away_total_points': away_stats['total_points'],
            'home_total_goals_scored': home_stats['total_goals_scored'],
            'away_total_goals_scored': away_stats['total_goals_scored'],
            'home_total_goals_conceded': home_stats['total_goals_conceded'],
            'away_total_goals_conceded': away_stats['total_goals_conceded'],
            'home_matches_played': home_stats['total_matches'],
            'away_matches_played': away_stats['total_matches'],
            'home_avg_points': home_stats['avg_points_per_match'],
            'away_avg_points': away_stats['avg_points_per_match'],
            
            # Разница в форме и статистике
            'form_points_diff': home_form['form_points'] - away_form['form_points'],
            'avg_points_diff': home_stats['avg_points_per_match'] - away_stats['avg_points_per_match'],
            'goals_scored_diff': home_stats['total_goals_scored']/max(1, home_stats['total_matches']) - 
                                away_stats['total_goals_scored']/max(1, away_stats['total_matches']),
            'goals_conceded_diff': home_stats['total_goals_conceded']/max(1, home_stats['total_matches']) - 
                                  away_stats['total_goals_conceded']/max(1, away_stats['total_matches']),
            
            # Преимущество домашней команды
            'home_advantage': home_advantage,
            
            # Букмекерские коэффициенты (если есть)
            'psch': psch,
            'pscd': pscd,
            'psca': psca,
            
            # Целевая переменная
            'target': row['Result_encoded']
        }
        
        features.append(feature_row)
    
    return pd.DataFrame(features)


@guarded
def main():
    selected, args = training_arguments("Train the experimental form model.", writes_model=True)
    output = selected.output(args.output)
    with training_snapshot() as (connection, version):
        df, label_encoder = read_form_matches(connection, args.cutoff)
        # Создание признаков
        print("Создание признаков...")
        features_df = create_features(df)

        # Удаление строк с NaN (первые матчи сезона без истории)
        features_df = features_df.dropna().reset_index(drop=True)

        print(f"Размер датасета с признаками: {features_df.shape}")
        print(f"Распределение классов:\n{features_df['target'].value_counts()}")

        # Разделение на признаки и целевую переменную
        X = features_df.drop('target', axis=1)
        y = features_df['target']

        # Масштабирование признаков
        scaler = StandardScaler()
        X_scaled = scaler.fit_transform(X)

        X_train = X_scaled
        y_train = y

        print(f"Обучающая выборка: {X_train.shape}")

        # Обучение random forest
        print("\n" + "="*50)
        print("Обучение Random Forest...")
        rf_model = RandomForestClassifier(
            n_estimators=200,
            max_depth=15,
            min_samples_split=10,
            min_samples_leaf=5,
            random_state=42,
            n_jobs=-1
        )
        rf_model.fit(X_train, y_train)

        # Запаковываем в модель
        model_artifacts = {
            'model': rf_model,
            'scaler': scaler,
            'feature_columns': X.columns.tolist(),
            'label_encoder': label_encoder,
            'model_name': "random_forest",
        }
        model_artifacts.update(dataset_version=version, training_cutoff=args.cutoff.isoformat(), training_rows=len(y))
        publish_new_model(model_artifacts, output)
    print(f"dataset_version={version} cutoff={args.cutoff} rows={len(y)} artifact={output.name}")


if __name__ == "__main__":
    raise SystemExit(main())
