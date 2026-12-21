#ifndef _CCTV_STREAMER_H
#define _CCTV_STREAMER_H

#ifdef CCTV_IDLE_MODE

#include <Arduino.h>
#include <ArduinoJson.h>
#include <freertos/FreeRTOS.h>
#include <freertos/semphr.h>

#include "cctv_stream_config.h"

struct CctvMetricsSnapshot {
  int target_fps = cctv_logic::kDefaultFps;
  int quality = cctv_logic::kDefaultQuality;
  int width = cctv_logic::kFixedWidth;
  int height = cctv_logic::kFixedHeight;
  float actual_fps = 0.0f;
  uint32_t frames_sent = 0;
  uint32_t frames_dropped = 0;
  float drop_rate_pct = 0.0f;
  float jpeg_encode_ms_avg = 0.0f;
  uint32_t jpeg_encode_ms_max = 0;
  float http_send_ms_avg = 0.0f;
  uint32_t tx_slow_frames = 0;
  uint32_t last_jpeg_bytes = 0;
  uint32_t audio_chunks_sent = 0;
  bool mjpeg_streaming = false;
  bool audio_streaming = false;
  uint32_t mjpeg_disconnects = 0;
  uint32_t audio_disconnects = 0;
  uint32_t psram_free = 0;
  uint32_t psram_min_free = 0;
  uint32_t psram_alloc_fails = 0;
  uint32_t heap_free = 0;
  uint32_t heap_min_free = 0;
  int wifi_rssi = 0;
  int wifi_channel = 0;
  uint32_t wifi_disconnects = 0;
  uint32_t wifi_reconnects = 0;
};

class CctvStreamer {
public:
  static constexpr uint16_t kVideoPort = 81;
  static constexpr uint16_t kAudioPort = 82;
  static constexpr uint16_t kVideoCtrlPort = 32768;
  static constexpr uint16_t kAudioCtrlPort = 32769;
  static constexpr uint32_t kAudioSampleRate = 16000;
  static constexpr size_t kAudioChunkSamples = 512;
  static constexpr uint32_t kTxSlowThresholdMs = 100;

  CctvStreamer();
  bool begin();
  void stop();

  bool isCameraReady() const { return camera_ready_; }
  cctv_logic::StreamConfig getStreamConfig();
  cctv_logic::StreamConfigResult updateStreamConfig(
      const cctv_logic::StreamConfigRequest& request);
  void resetMetrics();
  CctvMetricsSnapshot getMetrics();
  String buildMetricsJson();

  void noteWifiDisconnect();
  void noteWifiReconnect();

  // Internal helpers invoked by esp_http_server handlers in CctvStreamer.cpp.
  bool captureJpeg(uint8_t** out_buf, size_t* out_len, uint32_t* out_encode_ms);
  void recordFrameSent(uint32_t encode_ms, uint32_t send_ms, size_t jpeg_bytes);
  void recordAudioChunkSent();
  void setMjpegStreaming(bool active, bool count_disconnect);
  void setAudioStreaming(bool active, bool count_disconnect);

private:
  bool ensureMutexes();
  bool initCamera();
  bool startVideoServer();
  bool startAudioServer();
  void recordFrameDropped(bool alloc_fail);

  // Opaque httpd_handle_t pointers keep esp_http_server.h out of WebAPI.cpp.
  void* video_server_ = nullptr;
  void* audio_server_ = nullptr;
  SemaphoreHandle_t mutex_camera_ = nullptr;
  SemaphoreHandle_t mutex_metrics_ = nullptr;
  bool camera_ready_ = false;
  bool started_ = false;

  cctv_logic::StreamConfig stream_config_;

  uint32_t frames_sent_ = 0;
  uint32_t frames_dropped_ = 0;
  uint64_t encode_ms_sum_ = 0;
  uint32_t encode_ms_count_ = 0;
  uint32_t encode_ms_max_ = 0;
  uint64_t http_send_ms_sum_ = 0;
  uint32_t http_send_ms_count_ = 0;
  uint32_t tx_slow_frames_ = 0;
  uint32_t last_jpeg_bytes_ = 0;
  uint32_t audio_chunks_sent_ = 0;
  uint32_t psram_alloc_fails_ = 0;

  bool mjpeg_streaming_ = false;
  bool audio_streaming_ = false;
  uint32_t mjpeg_disconnects_ = 0;
  uint32_t audio_disconnects_ = 0;

  uint32_t fps_window_start_ms_ = 0;
  uint32_t fps_window_frames_ = 0;
  uint32_t last_frame_sent_ms_ = 0;
  float actual_fps_ = 0.0f;

  uint32_t wifi_disconnects_ = 0;
  uint32_t wifi_reconnects_ = 0;
};

extern CctvStreamer cctv_streamer;

#endif  // CCTV_IDLE_MODE

#endif  // _CCTV_STREAMER_H
