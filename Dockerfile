FROM python:3.13-slim

WORKDIR /Score_predictor

RUN apt-get update && apt-get install -y build-essential libssl-dev && rm -rf /var/lib/apt/lists/*

COPY requirements.txt pyproject.toml README.md ./
COPY src/ ./src/

RUN pip install --no-cache-dir -r requirements.txt && pip install --no-cache-dir -e .

# The deployment mounts profiles, policies, and model artifacts read-only.

CMD ["score-bot"]
