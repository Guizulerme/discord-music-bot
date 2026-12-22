
FROM denoland/deno:bin-2.9.5 AS deno

FROM python:3.12-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

# Dependências do sistema Linux
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    libopus0 \
    libsodium23 \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Runtime JavaScript
COPY --from=deno /deno /usr/local/bin/deno

# Dependências Python
COPY requirements.txt .
RUN python -m pip install --no-cache-dir -r requirements.txt

# Código da aplicação
COPY main.py config.py ./
COPY cogs/ ./cogs/
COPY services/ ./services/
COPY views/ ./views/
COPY utils/ ./utils/
COPY tests/ ./tests/

# Usuário sem privilégios administrativos
RUN useradd --create-home --uid 10001 musicbot \
    && mkdir -p /app/data /app/logs \
    && chown -R musicbot:musicbot /app

USER musicbot

CMD ["python", "main.py"]
