FROM python:3.12-alpine

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=Europe/Rome

RUN apk add --no-cache tzdata && \
    pip install --no-cache-dir aiohttp pypdf

WORKDIR /app
COPY app/ /app/

CMD ["python3", "/app/server.py"]
