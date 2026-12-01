FROM python:3.11-slim-bookworm

ENV DEBIAN_FRONTEND=noninteractive
ENV PYTHONUNBUFFERED=1

RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    libsndfile1 \
    git \
    build-essential \
    curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir torch torchaudio --index-url https://download.pytorch.org/whl/cpu && \
    pip install --no-cache-dir \
    "wyoming>=1.5.0" \
    soundfile \
    pydub \
    scipy \
    aiohttp \
    cached-path \
    f5-tts ruaccent==1.6.0

RUN mkdir -p /app/cache /app/voicepack

COPY baranov_jarvis_reference.wav /app/baranov_jarvis_reference.wav
COPY voice_config.json /app/voice_config.json
COPY stress_dict.zlib /app/stress_dict.zlib
COPY clean_tts_module.py /app/clean_tts_module.py
COPY render_voicepack.py /app/render_voicepack.py
COPY voicepack /app/voicepack
COPY f5_server.py /app/server.py

EXPOSE 10200 10202

CMD ["python", "/app/server.py"]
