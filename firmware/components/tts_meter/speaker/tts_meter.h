#pragma once

#ifdef USE_ESP32

#include <cmath>
#include <cstdint>
#include <freertos/FreeRTOS.h>
#include <esp_timer.h>

#include "esphome/components/speaker/speaker.h"
#include "esphome/core/component.h"

namespace esphome {
namespace tts_meter {

// Transparent pass-through speaker that measures exact 16-bit PCM RMS of every
// 20ms slice BEFORE the DAC/mixer buffer and aligns it to the exact I2S hardware
// DMA playout clock via add_audio_output_callback().
class TtsMeterSpeaker : public speaker::Speaker, public Component {
 public:
  void set_output_speaker(speaker::Speaker *out) { this->output_speaker_ = out; }

  void setup() override {
    if (this->output_speaker_ != nullptr) {
      this->output_speaker_->add_audio_output_callback([this](uint32_t new_frames, int64_t write_ts_us) {
        if (new_frames == 0)
          return;
        portENTER_CRITICAL(&this->mux_);
        this->played_frames_ += (int64_t) new_frames;
        this->last_out_ts_us_ = write_ts_us;
        portEXIT_CRITICAL(&this->mux_);
        this->audio_output_callback_(new_frames, write_ts_us);
      });
    }
  }

  void loop() override {
    if (this->output_speaker_ == nullptr)
      return;
    if (this->output_speaker_->is_running()) {
      this->state_ = speaker::STATE_RUNNING;
    } else if (this->output_speaker_->is_stopped()) {
      this->state_ = speaker::STATE_STOPPED;
    } else {
      this->state_ = speaker::STATE_STARTING;
    }
  }

  void start() override {
    if (this->output_speaker_ == nullptr)
      return;
    this->reset_meter_();
    this->output_speaker_->set_audio_stream_info(this->audio_stream_info_);
    this->output_speaker_->start();
    this->state_ = this->output_speaker_->is_running() ? speaker::STATE_RUNNING : speaker::STATE_STARTING;
  }

  void stop() override {
    if (this->output_speaker_ != nullptr) {
      this->output_speaker_->stop();
    }
    this->reset_meter_();
    this->state_ = speaker::STATE_STOPPED;
  }

  void finish() override {
    if (this->output_speaker_ != nullptr) {
      this->output_speaker_->finish();
    }
  }

  bool has_buffered_data() const override {
    return this->output_speaker_ != nullptr && this->output_speaker_->has_buffered_data();
  }

  void set_volume(float volume) override {
    this->volume_ = volume;
    if (this->output_speaker_ != nullptr)
      this->output_speaker_->set_volume(volume);
  }
  float get_volume() override {
    return this->output_speaker_ != nullptr ? this->output_speaker_->get_volume() : this->volume_;
  }

  void set_mute_state(bool mute_state) override {
    this->mute_state_ = mute_state;
    if (this->output_speaker_ != nullptr)
      this->output_speaker_->set_mute_state(mute_state);
  }
  bool get_mute_state() override {
    return this->output_speaker_ != nullptr ? this->output_speaker_->get_mute_state() : this->mute_state_;
  }

  void set_pause_state(bool pause_state) override {
    if (this->output_speaker_ != nullptr)
      this->output_speaker_->set_pause_state(pause_state);
  }
  bool get_pause_state() const override {
    return this->output_speaker_ != nullptr && this->output_speaker_->get_pause_state();
  }

  size_t play(const uint8_t *data, size_t length) override { return this->play(data, length, 0); }

  size_t play(const uint8_t *data, size_t length, TickType_t ticks_to_wait) override {
    if (this->output_speaker_ == nullptr || data == nullptr || length == 0)
      return 0;

    // Ensure stream info propagates on first packet (set_audio_stream_info is non-virtual on Speaker)
    if (!this->output_speaker_->is_running()) {
      this->output_speaker_->set_audio_stream_info(this->audio_stream_info_);
    }

    size_t written = this->output_speaker_->play(data, length, ticks_to_wait);
    if (this->output_speaker_->is_running()) {
      this->state_ = speaker::STATE_RUNNING;
    }

    if (written >= 2) {
      uint8_t ch = this->audio_stream_info_.get_channels();
      if (ch == 0)
        ch = 1;
      uint32_t sr = this->audio_stream_info_.get_sample_rate();
      if (sr == 0)
        sr = 48000;
      uint32_t bytes_per_frame = (uint32_t) ch * 2U;
      uint32_t frames = (uint32_t) (written / bytes_per_frame);
      uint32_t bucket_frames = sr / 50U;  // 20 ms per envelope bucket
      if (bucket_frames < 120U)
        bucket_frames = 120U;

      const int16_t *pcm = reinterpret_cast<const int16_t *>(data);
      portENTER_CRITICAL(&this->mux_);
      if (this->sample_rate_ != sr) {
        this->sample_rate_ = sr;
      }
      for (uint32_t f = 0; f < frames; f++) {
        int32_t s = pcm[f * ch];
        if (s < 0)
          s = -s;
        this->acc_sum_ += (uint64_t) s;
        this->acc_frames_++;
        this->written_frames_++;
        if (this->acc_frames_ >= bucket_frames) {
          uint32_t avg = (uint32_t) (this->acc_sum_ / this->acc_frames_);
          if (avg > 32767U)
            avg = 32767U;
          this->buckets_[this->head_] = {this->written_frames_, (uint16_t) avg};
          this->head_ = (this->head_ + 1U) & RING_MASK;
          if (this->head_ == this->tail_) {
            this->tail_ = (this->tail_ + 1U) & RING_MASK;
          }
          this->acc_sum_ = 0;
          this->acc_frames_ = 0;
        }
      }
      portEXIT_CRITICAL(&this->mux_);
    }
    return written;
  }

  bool is_active() const {
    int64_t now_us = esp_timer_get_time();
    portENTER_CRITICAL(&this->mux_);
    bool act = (this->last_out_ts_us_ > 0 && (now_us - this->last_out_ts_us_) < 300000LL);
    portEXIT_CRITICAL(&this->mux_);
    return act;
  }

  // Returns exact mean-abs PCM amplitude (0..32767) currently exiting the speaker DAC.
  // Returns 0 whenever no audio DMA callback has arrived within 160 ms (silence/idle).
  uint16_t current_level() {
    int64_t now_us = esp_timer_get_time();
    uint16_t out = 0;
    portENTER_CRITICAL(&this->mux_);
    if (this->last_out_ts_us_ > 0 && (now_us - this->last_out_ts_us_) < 160000LL) {
      int64_t target = this->played_frames_;
      // Pop strictly older buckets to keep tail_ close to the current frame
      while (this->tail_ != this->head_) {
        const Bucket &b = this->buckets_[this->tail_];
        if (b.end_frame < target) {
          out = b.level;
          this->tail_ = (this->tail_ + 1U) & RING_MASK;
        } else {
          out = b.level;
          break;
        }
      }
      if (this->tail_ == this->head_) {
        out = 0;
      }
    }
    portEXIT_CRITICAL(&this->mux_);
    return out;
  }

 protected:
  struct Bucket {
    int64_t end_frame;
    uint16_t level;
  };
  static constexpr uint32_t RING_SIZE = 256;  // 256 * 20 ms = 5.12 s lookahead
  static constexpr uint32_t RING_MASK = RING_SIZE - 1;

  void reset_meter_() {
    portENTER_CRITICAL(&this->mux_);
    this->written_frames_ = 0;
    this->played_frames_ = 0;
    this->last_out_ts_us_ = 0;
    this->acc_sum_ = 0;
    this->acc_frames_ = 0;
    this->head_ = 0;
    this->tail_ = 0;
    portEXIT_CRITICAL(&this->mux_);
  }

  speaker::Speaker *output_speaker_{nullptr};
  mutable portMUX_TYPE mux_ = portMUX_INITIALIZER_UNLOCKED;
  Bucket buckets_[RING_SIZE]{};
  uint32_t head_{0};
  uint32_t tail_{0};
  uint32_t sample_rate_{48000};
  uint32_t acc_frames_{0};
  uint64_t acc_sum_{0};
  int64_t written_frames_{0};
  int64_t played_frames_{0};
  int64_t last_out_ts_us_{0};
};

}  // namespace tts_meter
}  // namespace esphome

#endif
