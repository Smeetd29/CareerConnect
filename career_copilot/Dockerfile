FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    libpq-dev \
    curl \
    && rm -rf /var/lib/apt/lists/*

# The shared requirements.txt lives in backend/ (the "backend" build context in docker-compose.yml)
COPY --from=backend requirements.txt .
RUN sed '/^# AI models/,$d' requirements.txt > base.txt && pip install --no-cache-dir -r base.txt

COPY . .

EXPOSE 8000
