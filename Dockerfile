FROM python:3.13-slim

WORKDIR /Score_predictor

RUN apt-get update && apt-get install -y build-essential libssl-dev && rm -rf /var/lib/apt/lists/*

COPY requirements.txt pyproject.toml ./
COPY src/ ./src/

RUN pip install --no-cache-dir -r requirements.txt && pip install --no-cache-dir -e .

# Joblib artifacts + CSV used by `score_predictor.workers.predictor` / API
# (paths from `.env` / defaults). Build context must contain these dirs
# (can be empty if you mount models at runtime instead).

CMD ["score-bot"]
