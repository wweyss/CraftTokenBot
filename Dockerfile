FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
# Defence in depth: secrets must never be baked into an image layer.
RUN rm -f /app/.env /app/.env.* && rm -rf /app/.git

CMD ["python", "main.py"]
