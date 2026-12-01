# J.A.R.V.I.S — Локальный голосовой ассистент для умного дома

Полноценная русскоязычная умная колонка на базе **ESP32-S3 (Korvo-2 / ESPHome)**, **Home Assistant**, **GigaAM STT**, кастомного голоса **Вячеслава Баранова (Piper + Studio DSP)** + британского **Kokoro** для двуязычных ответов, локальной оффлайн-модели **Qwen 2.5 (`jarvis-ultra` через Ollama)** и собственной веб-панели управления без обязательных `.env`-файлов.

---

## Возможности

- **Два локальных wake word на ESP32 (`micro_wake_word`):**
  - `Джарвис` (кастомная русская модель `ru_jarvis_mww`) + резервный `Hey Jarvis`.
  - Локальный **barge-in «Стоп»**: во время ответа колонки или звонка таймера включается лёгкая модель `stop.tflite`, мгновенно прерывающая звук на самом устройстве.
- **Распознавание и синтез речи:**
  - **GigaAM RNN-T (`wyoming-gigaam`)** + прокси `wyoming_tee` (порт `10306`), который в реальном времени замеряет громкость речи (dBFS) для режима шёпота.
  - **Голос Баранова (`ru_RU-baranov-medium`)** через `wyoming-piper` + `tts-gateway` (ударения `stress_dict.zlib`, Studio DSP и мгновенный кэш/голосовой пакет из 45 WAV-фраз, включая нулевую задержку на *«Минуту, сэр, уточняю информацию»*).
  - **Двуязычный переводчик:** русский текст озвучивается Барановым, а английские фразы в кавычках — британским мужским голосом **Kokoro (`bm_george`)**.
- **Онлайн + оффлайн интеллект:**
  - Основной диалог и поиск: **Gemini** + локальный **SearXNG**.
  - Автоматический оффлайн-фоллбек: **Ollama (`jarvis-ultra:latest` на базе `qwen2.5:1.5b`)** с русской системной инструкцией из `ollama/Modelfile`.
- **Умный дом, быт и мультимедиа (`jarvis-brain` + `web-ui`):**
  - Веб-интерфейс (Next.js) на порту `8787`: дашборд, долговременная векторная память, словарь произношения, будильники, напоминания, календарь, режим «Кино» / «Ночь» / «Не беспокоить», ночной буфер уведомлений.
  - **Music Assistant DJ:** *«что сейчас играет?»*, лайки и дизлайки треков, воспроизведение любимого + мини-плеер в браузере.
  - **Интерком:** команды `/say` и `/intercom` (голосовое в родном голосе) в Telegram-боте, а также запись с микрофона и текст прямо из веб-панели.
  - **Акустическая охрана:** ESP32 публикует уровень шума комнаты в `dBFS`; при включённой охране (`guard_mode`) и спокойной/отсутствующей уборке пылесоса отправляет тревогу в Telegram при резких или устойчивых громких звуках.
  - **Голосовые рутины («Если → То»):** регулярное расписание (*«Каждый будний день в 08:30...»*) и реакции на изменение состояний Home Assistant.
  - **SSH-инспектор серверов:** безопасное read-only подключение к домашним/удалённым хостам для проверки нагрузки, дисков и Docker.
  - **Настройка без `.env`:** все токены, адрес Home Assistant, Telegram-бот, Gemini API ключ и USB-прошивка ESP32 настраиваются прямо из веб-интерфейса.

---

## Архитектура

```text
  [ESP32-S3 Korvo-2]  ──Wake/Audio──▶  [Home Assistant Assist]
     (micro_wake_word:                   │         ▲         │
      "Джарвис" / "Стоп",                │ STT     │ Agent   │ TTS
      ambient_noise dBFS)                ▼         │         ▼
                                 [wyoming_tee]     │   [tts-gateway :10200]
                                   (:10306)        │     ├── wyoming-piper (Baranov :10201)
                                       │           │     └── wyoming-kokoro (EN :10205)
                                       ▼           │
                              [wyoming-gigaam]     │
                                  (:10305)         ▼
                                            [ha_conversation_fast.py]
                                              ├──▶ [jarvis-brain :8787] (SQLite, Web UI, Telegram, Routines, Guard)
                                              ├──▶ Gemini API (через Web UI / опциональный proxy)
                                              ├──▶ SearXNG (:8080)
                                              └──▶ Ollama (jarvis-ultra / qwen2.5:1.5b :11434)
```

---

## Структура репозитория

- `firmware/` — конфигурация ESPHome (`esp32_s3_voice.yaml`), TFLite-модели `ru_jarvis_mww` и `stop`, WAV-звуки и `secrets.example.yaml`.
- `brain/` — FastAPI-сервис `jarvis-brain`, многоэтапный `Dockerfile` (собирает и `web-ui`), SQLite-хранилище, планировщик, Telegram-шлюз и `wyoming_tee`.
- `web-ui/` — фронтенд на Next.js 16 (профиль, память, музыка, интерком, охрана, рутины, мастер настроек и USB-прошивальщик).
- `tts-gateway/` — шлюз синтеза (`f5_server.py`), обученная модель голоса Баранова (`piper-models/ru_RU-baranov-medium.onnx`), словарь ударений `stress_dict.zlib` и голосовой пакет (`voicepack/`).
- `ha-agent/` — патч разговорного агента для Home Assistant (`ha_conversation_fast.py`) и шаблон виртуальных устройств (`virtual_devices_package.yaml`).
- `ollama/` — `Modelfile` для сборки быстрой локальной оффлайн-модели `jarvis-ultra` на базе `qwen2.5:1.5b`.
- `deploy/` — скрипт `install_ha_agent.py` для установки агента в контейнер Home Assistant.

---

## Быстрый старт (без правки `.env`)

### 1. Запуск серверных сервисов
На сервере Linux с Docker и Docker Compose:

```bash
git clone https://github.com/Artrax90/jarvis.git
cd jarvis
docker compose up -d --build
```

При первом старте автоматически:
- соберутся `web-ui`, `jarvis-brain` (`8787` и `10306`) и `tts-gateway` (`10200`);
- поднимется `wyoming-piper` с включённой моделью Баранова (`10201`), `wyoming-kokoro` (`10205`), `wyoming-gigaam` (`10305`), `searxng` (`8080`) и `music-assistant` (`8095`);
- контейнер `ollama-init` автоматически скачает `qwen2.5:1.5b` и соберёт оффлайн-модель `jarvis-ultra:latest`.

### 2. Настройка через веб-интерфейс
Открой **`http://<IP_сервера>:8787`** и перейди во вкладку **Настройки**:
1. Укажи адрес **Home Assistant** и **Long-Lived Access Token**, нажми проверку/синхронизацию — колонка и медиаплеер определятся автоматически.
2. Укажи **Gemini API Key** (при необходимости адрес прокси) для основного онлайн-режима.
3. Укажи **Telegram Bot Token**, отправь боту `/start` и нажми автоопределение `chat_id`.

### 3. Схема подключения и прошивка ESP32-S3

![Схема подключения ESP32-S3, INMP441, MAX98357A и WS2812B](docs/wiring_esp32_s3.jpg)

Распиновка по умолчанию в [firmware/esp32_s3_voice.yaml](firmware/esp32_s3_voice.yaml) (ESP32-S3-DevKitC-1 N8R2 / N16R8):

| Модуль | Пин модуля | Пин ESP32-S3 |
| --- | --- | --- |
| **INMP441** (микрофон) | `SCK` (`BCLK`) | `GPIO2` |
| **INMP441** (микрофон) | `WS` (`LRCLK`) | `GPIO3` |
| **INMP441** (микрофон) | `SD` (`DIN`) | `GPIO4` |
| **INMP441** (микрофон) | `VDD` / `GND` / `L/R` | `3.3V` / `GND` / `GND` |
| **MAX98357A** (усилитель) | `LRC` (`LRCLK`) | `GPIO6` |
| **MAX98357A** (усилитель) | `BCLK` | `GPIO7` |
| **MAX98357A** (усилитель) | `DIN` (`DOUT` ESP) | `GPIO8` |
| **MAX98357A** (усилитель) | `Vin` / `GND` | `5V` / `GND` |
| **WS2812B** (подсветка) | `DIN` | `GPIO48` (встроенный LED; для внешней ленты задайте нужный GPIO в `esp32_s3_voice.yaml`) |

> На платах ESP32-S3 DevKitC / N8R2 обратите внимание на контактные площадки **5V / IN-OUT (5V Connection Pads)**, если используете пин `5V` или питание встроенного RGB-диода.

Вариант А (прошивка из консоли ESPHome):
```bash
cd firmware
cp secrets.example.yaml secrets.yaml
# Заполни Wi-Fi SSID, пароль и API-ключ в secrets.yaml
esphome run esp32_s3_voice.yaml
```
Вариант Б (через веб-морду): положи собранный `esp32-s3-jarvis.factory.bin` в `brain/firmware/` и прошей колонку по USB на вкладке **Прошивка** в веб-панели.

### 4. Подключение к Home Assistant
Установи разговорный агент в контейнер Home Assistant:
```bash
# Если HA на этом же сервере:
python3 deploy/install_ha_agent.py --container homeassistant

# Или по SSH на другой хост с HA:
python3 deploy/install_ha_agent.py --ssh root@<HA_HOST> --container homeassistant
```

Затем в Home Assistant → **Настройки → Голосовые ассистенты** создай пайплайн:
- **Speech-to-text:** Wyoming `10306` (GigaAM через `wyoming_tee`)
- **Агент диалога:** Ollama (`jarvis-ultra:latest` — обрабатывается нашим `ha_conversation_fast.py`)
- **Text-to-speech:** Wyoming `10200` (`tts-gateway`: Баранов + Kokoro)

> **Примечание по умному дому:** базовые команды Home Assistant (свет, розетки, таймеры, сценарии) работают сразу со всеми твоими устройствами. Несколько персональных шорткатов в начале `ha-agent/ha_conversation_fast.py` (`SPECIFIC_CHECKS` / `fast_devs`) приведены как пример — при желании замени `entity_id` на свои или просто игнорируй, при отсутствии сущности код безопасно их пропускает.
