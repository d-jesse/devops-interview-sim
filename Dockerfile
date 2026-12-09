FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DB_PATH=/app/db/app.db

WORKDIR /app

# Pick up OS security fixes published since the base image was built.
RUN apt-get update \
    && apt-get upgrade -y \
    && rm -rf /var/lib/apt/lists/*

# Dependencies first, so editing application code doesn't invalidate
# the layer that takes longest to build. pip is removed afterwards: the
# running app never installs anything, and pip bundles its own copies
# of libraries that otherwise sit in the image collecting CVEs.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && pip uninstall -y pip

# Reported by /api/healthz, so a running container can be traced to a commit:
#   docker build --build-arg APP_VERSION=$(git rev-parse HEAD) .
ARG APP_VERSION=unknown
ENV APP_VERSION=$APP_VERSION

COPY app ./app
COPY static ./static
COPY private ./private

# Runs as an unprivileged user. The only path it can write is the
# database directory; the question bank is mounted read-only at run
# time and is never part of the image (see .dockerignore).
RUN useradd --system --uid 10001 --no-create-home app \
    && mkdir -p /app/db /app/data \
    && chown app:app /app/db
USER app

EXPOSE 8010

HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8010/api/healthz', timeout=2)"]

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8010"]
