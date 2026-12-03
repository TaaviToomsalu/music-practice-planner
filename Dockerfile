FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt \
    && groupadd --gid 1001 planner \
    && useradd --uid 1001 --gid planner --home-dir /app --no-create-home --shell /usr/sbin/nologin planner

COPY --chown=planner:planner . ./
RUN mkdir -p /app/data && chown planner:planner /app/data

USER planner:planner
EXPOSE 8000

CMD ["gunicorn", "--workers=2", "--timeout=120", "--bind=0.0.0.0:8000", "--access-logfile=-", "--error-logfile=-", "web_app:app"]
