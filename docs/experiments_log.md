# Лог экспериментов с моделью

Хронологическая история всех попыток улучшить прогнозную модель РПЛ.
Каждая запись — одна гипотеза, один прогон, фиксированные условия сравнения.

## Шаблон записи

```markdown
## #NNN — YYYY-MM-DD — короткое название

**Гипотеза:** что хотим проверить (одно-два предложения).

**Изменения относительно предыдущей итерации:**
- что добавили / убрали / поменяли

**Датасет:**
- источник, диапазон дат
- размер train / test
- фильтры (например, `glicko_home_rd > 0`)
- фиксированный split? (да/нет, какой)

**Модель и конфиг:**
- тип модели (например, ThresholdRFClassifier)
- список фичей
- ключевые гиперпараметры
- thresholds / class_weight

**Метрики на test:**
- Accuracy: 0.xx
- F1 macro: 0.xx
- F1 weighted: 0.xx
- Brier score (multiclass): 0.xx       ← когда добавим
- Log loss: 0.xx                        ← когда добавим
- ROI на Kelly-backtest: ±xx%           ← когда добавим
- Precision/Recall по классам:
  | Класс | Precision | Recall | F1 | Support |
  |-------|-----------|--------|----|---------|
  | away  |           |        |    |         |
  | draw  |           |        |    |         |
  | home  |           |        |    |         |

**Confusion matrix (rows=real, cols=predicted):**
```
            pred=away  pred=draw  pred=home
real=away        x         x         x
real=draw        x         x         x
real=home        x         x         x
```

**Выводы:** что увидели, что подтвердилось / опровергнулось.

**Следующий шаг:** конкретная гипотеза для следующей итерации.

---
```

## #001 — 2026-06-25 — Baseline: ThresholdRF на одном сезоне

**Гипотеза:** Отправная точка. Просто прогон текущей модели на текущих данных, без изменений. Фиксируем результат, с которым будем сравнивать дальнейшие итерации.

**Изменения относительно предыдущей итерации:** —

**Датасет:**
- Источник: прод-БД, таблица `matches`
- Фильтр: `glicko_home_rd > 0 AND start_match < '2026-03-03'`
- Train + test: ~870 матчей (по выводу из лога), test 174 матча
- Split: случайный (не walk-forward) — **проблема для оценки concept drift**
- Фиксированный split: нет (`random_state=42`, но split каждый раз генерируется)

**Модель и конфиг:**
- `ThresholdRFClassifier` (поверх RandomForest)
- Фичи (16): glicko_home_rating/rd/vol, glicko_away_rating/rd/vol, psch, pscd, psca, rating_diff, rating_sum, rating_ratio, home_rd_inv, away_rd_inv, rd_diff, rating_vs_bookie
- Thresholds: `{0: 0.6, 1: 0.5, 2: 0.3}`
- class_weight: `{0: 1.0, 1: 2.0, 2: 0.8}`
- n_estimators=100, max_depth=15, min_samples_split=10
- StandardScaler перед обучением
- home_advantage = +10 к рейтингу хозяев

**Маппинг классов** (LabelEncoder для enum `a/d/h`):
- 0 = away
- 1 = draw
- 2 = home

**Метрики на test (174 матча):**
- Accuracy: **0.54**
- F1 macro: **0.46**
- F1 weighted: **0.50**
- Brier score: не считалось
- Log loss: не считалось
- ROI на Kelly-backtest: не считалось

| Класс | Precision | Recall | F1 | Support |
|-------|-----------|--------|------|---------|
| away  | 0.54      | 0.27   | 0.36 | 49      |
| draw  | 0.45      | 0.29   | 0.35 | 45      |
| home  | 0.56      | 0.85   | 0.68 | 80      |

**Confusion matrix (rows=real, cols=predicted):**
```
            pred=away  pred=draw  pred=home
real=away      13          9         27
real=draw       6         13         26
real=home       5          7         68
```

**Выводы:**
- Accuracy 0.54 выше baseline «всегда home» (0.46) на ~8 п.п., но 95% CI для accuracy ±7-8 п.п. — статистически едва различимо.
- Модель смещена в home: recall 0.85 при precision 0.56. Большинство предсказаний — «home», что отражает класс с самым низким порогом (0.3).
- Away и draw почти не распознаются (recall 0.27 и 0.29) — пороги 0.6 и 0.5 слишком агрессивны на маленьком датасете.
- Главная проблема для дальнейшей оценки: нет фиксированного test set, нет walk-forward валидации, нет Brier / log-loss / Kelly-backtest.
- Без калибровки и backtest нельзя оценить пригодность для ставок — все метрики говорят про класс, не про вероятность.

**Следующий шаг:**
1. Проверить, отдаёт ли sstats API glicko для матчей старых сезонов (2019-2024).
2. Перед расширением датасета — добавить в обучающий скрипт `Brier score`, `log_loss` и зафиксировать fixed test set (например, последние 100 матчей по дате).
3. Затем backfill +1 сезон, переобучение, сравнение с этим baseline.

---
