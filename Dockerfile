# CHILL ZONE BOT on Railway (or any Docker host)
FROM python:3.12-slim

# ffmpeg = music · libopus/libsodium = voice · Noto fonts = Tamil letters on the cards
RUN apt-get update && apt-get install -y --no-install-recommends \
        ffmpeg libopus0 libsodium23 fonts-dejavu-core fonts-noto-core ca-certificates git \
    && rm -rf /var/lib/apt/lists/*

# Deno: yt-dlp uses it to read YouTube quickly
COPY --from=denoland/deno:bin /deno /usr/local/bin/deno

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# PO-token helper: makes YouTube treat the bot like a real browser, so it blocks the server far less.
# Built next to the plugin version pip installed. If the build ever fails, the bot still starts.
RUN VER=$(python -c "import importlib.metadata as m; print(m.version('bgutil-ytdlp-pot-provider'))") \
    && git clone --depth 1 --single-branch --branch "$VER" \
         https://github.com/Brainicism/bgutil-ytdlp-pot-provider.git /root/bgutil-ytdlp-pot-provider \
    && cd /root/bgutil-ytdlp-pot-provider/server \
    && deno install --allow-scripts=npm:canvas --frozen \
    || echo "PO-token helper not built - YouTube still works with cookies"

COPY . .
ENV PYTHONUNBUFFERED=1 DATA_DIR=/data
CMD ["python", "run.py"]
