# Small magic-link auth process. python:3.12-slim + psycopg, one worker, no extra services.
FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app

WORKDIR /app
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir --disable-pip-version-check -r /tmp/requirements.txt \
    && rm /tmp/requirements.txt
COPY . /app/auth

USER nobody
EXPOSE 8787
CMD ["python", "-m", "auth.server"]
