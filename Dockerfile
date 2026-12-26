# Telegram video downloader bot
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    DOWNLOAD_DIR=/app/downloads

# FFmpeg is required to merge, remux to MP4 and extract audio.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Node.js 22+ lets yt-dlp solve YouTube's JavaScript challenges (better YouTube support).
COPY --from=node:22-bookworm-slim /usr/local/bin/node /usr/local/bin/node

WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY bot.py config.py downloader.py formats.py platforms.py security.py storage.py ./

# Run as an unprivileged user.
RUN useradd --create-home --uid 10001 botuser \
    && mkdir -p /app/downloads \
    && chown -R botuser:botuser /app
USER botuser

# Long polling: no ports need to be exposed.
CMD ["python", "bot.py"]
