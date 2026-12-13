#pragma once
#include <stddef.h>
#include <stdint.h>
#include <stdlib.h>
#include "esp_heap_caps.h"
#include "esp_http_client.h"
#include "esp_log.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

namespace jarvis_music {

static const int SAMPLE_RATE = 16000;
static const int MAX_SECONDS = 9;
static const size_t MAX_SAMPLES = SAMPLE_RATE * MAX_SECONDS;

static int16_t *pcm_buf = nullptr;
static int16_t *ring_buf = nullptr;
static volatile bool cap_active = false;
static volatile bool cap_uploading = false;
static volatile size_t cap_count = 0;
static volatile size_t ring_write_idx = 0;
static volatile size_t ring_total = 0;

inline void ensure_bufs() {
  if (!pcm_buf) {
    pcm_buf = (int16_t *)heap_caps_malloc(MAX_SAMPLES * sizeof(int16_t), MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (!pcm_buf) {
      pcm_buf = (int16_t *)malloc(MAX_SAMPLES * sizeof(int16_t));
    }
  }
  if (!ring_buf) {
    ring_buf = (int16_t *)heap_caps_malloc(MAX_SAMPLES * sizeof(int16_t), MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
  }
}

inline void start_capture() {
  ensure_bufs();
  if (!pcm_buf) {
    ESP_LOGE("music_cap", "Failed to allocate PSRAM capture buffer");
    return;
  }
  cap_count = 0;
  cap_uploading = false;
  cap_active = true;
}

inline int32_t feed_32bit_samples(const uint8_t *data, size_t len_bytes, bool allow_ring) {
  const int32_t *samples = reinterpret_cast<const int32_t *>(data);
  size_t count = len_bytes / 4;
  int32_t peak = 0;
  if (allow_ring && !ring_buf) {
    ensure_bufs();
  }
  for (size_t i = 0; i < count; i++) {
    int16_t s16 = (int16_t)(samples[i] >> 16);
    if (cap_active && cap_count < MAX_SAMPLES && pcm_buf) {
      pcm_buf[cap_count++] = s16;
    } else if (allow_ring && !cap_uploading && ring_buf) {
      ring_buf[ring_write_idx] = s16;
      ring_write_idx = (ring_write_idx + 1) % MAX_SAMPLES;
      if (ring_total < MAX_SAMPLES) ring_total++;
    }
    int32_t abs_s = s16 < 0 ? -((int32_t)s16) : (int32_t)s16;
    if (abs_s > peak) peak = abs_s;
  }
  if (cap_active && cap_count >= MAX_SAMPLES) {
    cap_active = false;
  }
  return peak;
}

inline size_t prepare_ring_snapshot(size_t trim_tail_samples = 28800) {
  ensure_bufs();
  if (!pcm_buf || !ring_buf || ring_total == 0) return 0;
  size_t avail = ring_total;
  if (avail <= trim_tail_samples + SAMPLE_RATE * 2) {
    trim_tail_samples = 0;
  }
  size_t copy_cnt = avail - trim_tail_samples;
  if (copy_cnt > MAX_SAMPLES) copy_cnt = MAX_SAMPLES;

  size_t end_pos = (ring_write_idx + MAX_SAMPLES - trim_tail_samples) % MAX_SAMPLES;
  size_t start_pos = (end_pos + MAX_SAMPLES - copy_cnt) % MAX_SAMPLES;
  for (size_t i = 0; i < copy_cnt; i++) {
    pcm_buf[i] = ring_buf[(start_pos + i) % MAX_SAMPLES];
  }
  cap_count = copy_cnt;
  return copy_cnt;
}

static void upload_task(void *arg) {
  size_t bytes_to_send = cap_count * sizeof(int16_t);
  bool is_ring = (arg != nullptr);
  if (pcm_buf && bytes_to_send > 16000) {
    esp_http_client_config_t cfg = {};
    cfg.url = is_ring
      ? "http://192.168.1.141:8787/media/upload_pcm?rate=16000&source=ring"
      : "http://192.168.1.141:8787/media/upload_pcm?rate=16000&source=active";
    cfg.method = HTTP_METHOD_POST;
    cfg.timeout_ms = 15000;
    esp_http_client_handle_t client = esp_http_client_init(&cfg);
    if (client) {
      esp_http_client_set_header(client, "Content-Type", "application/octet-stream");
      esp_http_client_set_post_field(client, (const char *)pcm_buf, (int)bytes_to_send);
      esp_err_t err = esp_http_client_perform(client);
      if (err == ESP_OK) {
        ESP_LOGI("music_cap", "Uploaded %u bytes (ring=%d), status=%d", (unsigned)bytes_to_send, (int)is_ring, esp_http_client_get_status_code(client));
      } else {
        ESP_LOGW("music_cap", "Upload error: %s", esp_err_to_name(err));
      }
      esp_http_client_cleanup(client);
    }
  }
  cap_uploading = false;
  vTaskDelete(nullptr);
}

inline void start_upload(bool is_ring = false) {
  cap_active = false;
  cap_uploading = true;
  if (xTaskCreate(upload_task, "music_up", 6144, is_ring ? (void *)1 : nullptr, 4, nullptr) != pdPASS) {
    ESP_LOGE("music_cap", "xTaskCreate failed");
    cap_uploading = false;
  }
}

}  // namespace jarvis_music
