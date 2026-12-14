FROM python:3.12-slim

WORKDIR /app

# ffmpeg: last-frame extraction and concatenation of long-video segments (video_stitch.py)
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
# Defence in depth: secrets must never be baked into an image layer.
RUN rm -f /app/.env /app/.env.* && rm -rf /app/.git

CMD ["python", "main.py"]
