FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app

WORKDIR /app

# Dependências primeiro, numa camada própria: só reinstala quando o pyproject.toml muda.
# Um pacote "app" vazio basta para o pip resolver as dependências; o código entra depois.
COPY pyproject.toml README.md ./
RUN mkdir app && touch app/__init__.py \
    && pip install --no-cache-dir . \
    && pip uninstall -y global-flight-disruption-monitor \
    && rm -rf app build *.egg-info

# Código do projeto (muda a cada git pull, mas copiar é instantâneo).
COPY app ./app
COPY alembic.ini ./
COPY migrations ./migrations
COPY scripts ./scripts

CMD ["uvicorn", "app.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
