FROM python:3.12-slim

WORKDIR /app

# Dipendenze di sistema minime
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Crea directory runtime
RUN mkdir -p logs data

# Variabile obbligatoria: TELEGRAM_BOT_TOKEN
ENV PYTHONUNBUFFERED=1
ENV PYTHONPATH=/app

CMD ["python", "telegram_bot.py"]
