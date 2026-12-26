# CHILL ZONE BOT on Railway (or any Docker host)
FROM python:3.12-slim

# ffmpeg = music · libopus/libsodium = voice · Noto fonts = Tamil letters on the cards
RUN apt-get update && apt-get install -y --no-install-recommends \
        ffmpeg libopus0 libsodium23 fonts-dejavu-core fonts-noto-core ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Deno: yt-dlp uses it to read YouTube quickly
COPY --from=denoland/deno:bin /deno /usr/local/bin/deno

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
ENV PYTHONUNBUFFERED=1 DATA_DIR=/data
CMD ["python", "run.py"]
