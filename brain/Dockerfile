FROM node:22-alpine AS web-builder
WORKDIR /web
COPY web-ui/package*.json ./
RUN npm ci --no-audit --no-fund
COPY web-ui/ ./
RUN npm run build

FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY brain/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY brain/app ./app
COPY --from=web-builder /web/out ./web_dist
COPY brain/firmware ./firmware

ENV PYTHONUNBUFFERED=1
EXPOSE 8787 10306

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8787"]
