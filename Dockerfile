FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app
COPY pyproject.toml ./
COPY app ./app
COPY alembic.ini ./
COPY migrations ./migrations
# Files can arrive readable only by their owner (e.g. mode 600 on the Mac); the app runs as
# another user, so make everything readable before installing.
RUN chmod -R a+rX /app && pip install .

# Configuration comes only from environment variables (a .env locally, the platform's
# secret store in the cloud). No file is written inside the container.
RUN useradd --create-home gfdm
USER gfdm

CMD ["python", "-m", "app.check"]
