#ifdef CCTV_IDLE_MODE

#include "CctvStreamer.h"

#include <M5Unified.h>
#include <WiFi.h>
#include <esp_camera.h>
#include <esp_heap_caps.h>
#include <esp_http_server.h>
#include <esp_timer.h>
#include <img_converters.h>
#include <lwip/sockets.h>

#include "share/Mutex.h"

CctvStreamer cctv_streamer;

namespace {

constexpr const char* kMjpegContentType =
    "multipart/x-mixed-replace;boundary=frame";
constexpr const char* kMjpegBoundary = "\r\n--frame\r\n";
constexpr const char* kMjpegPartFmt =
    "Content-Type: image/jpeg\r\nContent-Length: %u\r\n\r\n";

void writeLe32(uint8_t* dst, uint32_t val) {
  dst[0] = static_cast<uint8_t>(val & 0xFF);
  dst[1] = static_cast<uint8_t>((val >> 8) & 0xFF);
  dst[2] = static_cast<uint8_t>((val >> 16) & 0xFF);
  dst[3] = static_cast<uint8_t>((val >> 24) & 0xFF);
}

void writeLe16(uint8_t* dst, uint16_t val) {
  dst[0] = static_cast<uint8_t>(val & 0xFF);
  dst[1] = static_cast<uint8_t>((val >> 8) & 0xFF);
}

void buildStreamingWavHeader(uint8_t header[44], uint32_t sample_rate) {
  // Large placeholder size for live HTTP streaming WAV clients.
  constexpr uint32_t kDataSize = 0x7FFFF000U;
  constexpr uint32_t kRiffSize = kDataSize + 36U;
  constexpr uint16_t kChannels = 1;
  constexpr uint16_t kBitsPerSample = 16;
  const uint32_t byte_rate = sample_rate * kChannels * (kBitsPerSample / 8);
  const uint16_t block_align = kChannels * (kBitsPerSample / 8);

  header[0] = 'R';
  header[1] = 'I';
  header[2] = 'F';
  header[3] = 'F';
  writeLe32(header + 4, kRiffSize);
  header[8] = 'W';
  header[9] = 'A';
  header[10] = 'V';
  header[11] = 'E';
  header[12] = 'f';
  header[13] = 'm';
  header[14] = 't';
  header[15] = ' ';
  writeLe32(header + 16, 16);
  writeLe16(header + 20, 1);  // PCM
  writeLe16(header + 22, kChannels);
  writeLe32(header + 24, sample_rate);
  writeLe32(header + 28, byte_rate);
  writeLe16(header + 32, block_align);
  writeLe16(header + 34, kBitsPerSample);
  header[36] = 'd';
  header[37] = 'a';
  header[38] = 't';
  header[39] = 'a';
  writeLe32(header + 40, kDataSize);
}

void setTcpNoDelay(httpd_req_t* req) {
  int fd = httpd_req_to_sockfd(req);
  if (fd >= 0) {
    int nodelay = 1;
    setsockopt(fd, IPPROTO_TCP, TCP_NODELAY, &nodelay, sizeof(nodelay));
  }
}

camera_config_t makeCoreS3CameraConfig() {
  camera_config_t cfg = {};
  cfg.pin_pwdn = -1;
  cfg.pin_reset = -1;
  cfg.pin_xclk = 2;
  cfg.pin_sccb_sda = 12;
  cfg.pin_sccb_scl = 11;

  cfg.pin_d7 = 47;
  cfg.pin_d6 = 48;
  cfg.pin_d5 = 16;
  cfg.pin_d4 = 15;
  cfg.pin_d3 = 42;
  cfg.pin_d2 = 41;
  cfg.pin_d1 = 40;
  cfg.pin_d0 = 39;

  cfg.pin_vsync = 46;
  cfg.pin_href = 38;
  cfg.pin_pclk = 45;

  cfg.xclk_freq_hz = 20000000;
  cfg.ledc_timer = LEDC_TIMER_0;
  cfg.ledc_channel = LEDC_CHANNEL_0;

  cfg.pixel_format = PIXFORMAT_RGB565;
  cfg.frame_size = FRAMESIZE_QVGA;
  cfg.jpeg_quality = 0;  // Software frame2jpg() controls JPEG quality.
  cfg.fb_count = 2;
  cfg.fb_location = CAMERA_FB_IN_PSRAM;
  cfg.grab_mode = CAMERA_GRAB_LATEST;
  return cfg;
}

esp_err_t mjpegStreamHandler(httpd_req_t* req);
esp_err_t snapshotHandler(httpd_req_t* req);
esp_err_t audioWavHandler(httpd_req_t* req);
esp_err_t audioPcmHandler(httpd_req_t* req);
esp_err_t audioStreamCommon(httpd_req_t* req, bool with_wav_header);

}  // namespace

CctvStreamer::CctvStreamer() : stream_config_(cctv_logic::defaultStreamConfig()) {}

bool CctvStreamer::ensureMutexes() {
  if (mutex_camera_ == nullptr) {
    mutex_camera_ = xSemaphoreCreateMutex();
  }
  if (mutex_metrics_ == nullptr) {
    mutex_metrics_ = xSemaphoreCreateMutex();
  }
  return mutex_camera_ != nullptr && mutex_metrics_ != nullptr;
}

bool CctvStreamer::initCamera() {
  if (camera_ready_) {
    return true;
  }

  camera_config_t cfg = makeCoreS3CameraConfig();
  enterMutexI2C();
  M5.In_I2C.release();
  esp_err_t err = esp_camera_init(&cfg);
  if (err == ESP_OK) {
    sensor_t* s = esp_camera_sensor_get();
    if (s != nullptr) {
      s->set_hmirror(s, 0);
    }
    camera_ready_ = true;
  }
  exitMutexI2C();

  if (err != ESP_OK) {
    Serial.printf("[CCTV] esp_camera_init failed: 0x%x\n", err);
    return false;
  }
  Serial.println("[CCTV] Camera initialized (GC0308 RGB565 QVGA)");
  return true;
}

bool CctvStreamer::startVideoServer() {
  if (video_server_ != nullptr) {
    return true;
  }

  httpd_config_t cfg = HTTPD_DEFAULT_CONFIG();
  cfg.server_port = kVideoPort;
  cfg.ctrl_port = kVideoCtrlPort;
  cfg.max_open_sockets = 4;
  cfg.max_uri_handlers = 4;
  cfg.lru_purge_enable = true;
  cfg.recv_wait_timeout = 5;
  cfg.send_wait_timeout = 5;
  cfg.stack_size = 8192;
  cfg.task_priority = 5;

  httpd_handle_t server = nullptr;
  esp_err_t err = httpd_start(&server, &cfg);
  if (err != ESP_OK) {
    Serial.printf("[CCTV] Video HTTP server start failed: 0x%x\n", err);
    video_server_ = nullptr;
    return false;
  }
  video_server_ = server;

  httpd_uri_t mjpeg_uri = {
      .uri = "/stream/mjpeg",
      .method = HTTP_GET,
      .handler = mjpegStreamHandler,
      .user_ctx = this,
  };
  httpd_uri_t snap_uri = {
      .uri = "/snapshot.jpg",
      .method = HTTP_GET,
      .handler = snapshotHandler,
      .user_ctx = this,
  };
  httpd_register_uri_handler(server, &mjpeg_uri);
  httpd_register_uri_handler(server, &snap_uri);
  Serial.printf("[CCTV] Video HTTP server started on :%u\n", kVideoPort);
  return true;
}

bool CctvStreamer::startAudioServer() {
  if (audio_server_ != nullptr) {
    return true;
  }

  httpd_config_t cfg = HTTPD_DEFAULT_CONFIG();
  cfg.server_port = kAudioPort;
  cfg.ctrl_port = kAudioCtrlPort;
  cfg.max_open_sockets = 4;
  cfg.max_uri_handlers = 4;
  cfg.lru_purge_enable = true;
  cfg.recv_wait_timeout = 5;
  cfg.send_wait_timeout = 5;
  cfg.stack_size = 8192;
  cfg.task_priority = 5;

  httpd_handle_t server = nullptr;
  esp_err_t err = httpd_start(&server, &cfg);
  if (err != ESP_OK) {
    Serial.printf("[CCTV] Audio HTTP server start failed: 0x%x\n", err);
    audio_server_ = nullptr;
    return false;
  }
  audio_server_ = server;

  httpd_uri_t wav_uri = {
      .uri = "/stream/audio",
      .method = HTTP_GET,
      .handler = audioWavHandler,
      .user_ctx = this,
  };
  httpd_uri_t pcm_uri = {
      .uri = "/stream/pcm",
      .method = HTTP_GET,
      .handler = audioPcmHandler,
      .user_ctx = this,
  };
  httpd_register_uri_handler(server, &wav_uri);
  httpd_register_uri_handler(server, &pcm_uri);
  Serial.printf("[CCTV] Audio HTTP server started on :%u\n", kAudioPort);
  return true;
}

bool CctvStreamer::begin() {
  // Always disable Wi-Fi modem sleep before serving streams to prevent stalls.
  WiFi.setSleep(false);

  if (started_) {
    return camera_ready_ && video_server_ != nullptr && audio_server_ != nullptr;
  }
  if (!ensureMutexes()) {
    Serial.println("[CCTV] Failed to create streamer mutexes");
    return false;
  }

  bool cam_ok = initCamera();
  bool video_ok = startVideoServer();
  bool audio_ok = startAudioServer();
  started_ = video_ok || audio_ok;
  return cam_ok && video_ok && audio_ok;
}

void CctvStreamer::stop() {
  if (video_server_ != nullptr) {
    httpd_stop(static_cast<httpd_handle_t>(video_server_));
    video_server_ = nullptr;
  }
  if (audio_server_ != nullptr) {
    httpd_stop(static_cast<httpd_handle_t>(audio_server_));
    audio_server_ = nullptr;
  }
  started_ = false;
}

cctv_logic::StreamConfig CctvStreamer::getStreamConfig() {
  ensureMutexes();
  xSemaphoreTake(mutex_metrics_, portMAX_DELAY);
  cctv_logic::StreamConfig copy = stream_config_;
  xSemaphoreGive(mutex_metrics_);
  return copy;
}

cctv_logic::StreamConfigResult CctvStreamer::updateStreamConfig(
    const cctv_logic::StreamConfigRequest& request) {
  ensureMutexes();
  xSemaphoreTake(mutex_metrics_, portMAX_DELAY);
  cctv_logic::StreamConfigResult res =
      cctv_logic::applyStreamConfig(stream_config_, request);
  if (res.status == cctv_logic::StreamConfigStatus::Applied) {
    stream_config_ = res.applied;
  }
  xSemaphoreGive(mutex_metrics_);
  return res;
}

void CctvStreamer::resetMetrics() {
  ensureMutexes();
  xSemaphoreTake(mutex_metrics_, portMAX_DELAY);
  frames_sent_ = 0;
  frames_dropped_ = 0;
  encode_ms_sum_ = 0;
  encode_ms_count_ = 0;
  encode_ms_max_ = 0;
  http_send_ms_sum_ = 0;
  http_send_ms_count_ = 0;
  tx_slow_frames_ = 0;
  last_jpeg_bytes_ = 0;
  audio_chunks_sent_ = 0;
  psram_alloc_fails_ = 0;
  mjpeg_disconnects_ = 0;
  audio_disconnects_ = 0;
  fps_window_start_ms_ = millis();
  fps_window_frames_ = 0;
  last_frame_sent_ms_ = 0;
  actual_fps_ = 0.0f;
  wifi_disconnects_ = 0;
  wifi_reconnects_ = 0;
  xSemaphoreGive(mutex_metrics_);
}

void CctvStreamer::noteWifiDisconnect() {
  if (mutex_metrics_ == nullptr) {
    return;
  }
  xSemaphoreTake(mutex_metrics_, portMAX_DELAY);
  ++wifi_disconnects_;
  xSemaphoreGive(mutex_metrics_);
}

void CctvStreamer::noteWifiReconnect() {
  if (mutex_metrics_ == nullptr) {
    return;
  }
  xSemaphoreTake(mutex_metrics_, portMAX_DELAY);
  ++wifi_reconnects_;
  xSemaphoreGive(mutex_metrics_);
}

void CctvStreamer::recordFrameSent(uint32_t encode_ms,
                                   uint32_t send_ms,
                                   size_t jpeg_bytes) {
  uint32_t now_ms = millis();
  xSemaphoreTake(mutex_metrics_, portMAX_DELAY);
  ++frames_sent_;
  encode_ms_sum_ += encode_ms;
  ++encode_ms_count_;
  if (encode_ms > encode_ms_max_) {
    encode_ms_max_ = encode_ms;
  }
  http_send_ms_sum_ += send_ms;
  ++http_send_ms_count_;
  if (send_ms > kTxSlowThresholdMs) {
    ++tx_slow_frames_;
  }
  last_jpeg_bytes_ = static_cast<uint32_t>(jpeg_bytes);
  last_frame_sent_ms_ = now_ms;

  if (fps_window_start_ms_ == 0) {
    fps_window_start_ms_ = now_ms;
  }
  ++fps_window_frames_;
  uint32_t elapsed = now_ms - fps_window_start_ms_;
  if (elapsed >= 1000) {
    actual_fps_ = (static_cast<float>(fps_window_frames_) * 1000.0f) /
                  static_cast<float>(elapsed);
    fps_window_start_ms_ = now_ms;
    fps_window_frames_ = 0;
  }
  xSemaphoreGive(mutex_metrics_);
}

void CctvStreamer::recordFrameDropped(bool alloc_fail) {
  xSemaphoreTake(mutex_metrics_, portMAX_DELAY);
  ++frames_dropped_;
  if (alloc_fail) {
    ++psram_alloc_fails_;
  }
  xSemaphoreGive(mutex_metrics_);
}

void CctvStreamer::recordAudioChunkSent() {
  xSemaphoreTake(mutex_metrics_, portMAX_DELAY);
  ++audio_chunks_sent_;
  xSemaphoreGive(mutex_metrics_);
}

void CctvStreamer::setMjpegStreaming(bool active, bool count_disconnect) {
  xSemaphoreTake(mutex_metrics_, portMAX_DELAY);
  mjpeg_streaming_ = active;
  if (count_disconnect) {
    ++mjpeg_disconnects_;
  }
  xSemaphoreGive(mutex_metrics_);
}

void CctvStreamer::setAudioStreaming(bool active, bool count_disconnect) {
  xSemaphoreTake(mutex_metrics_, portMAX_DELAY);
  audio_streaming_ = active;
  if (count_disconnect) {
    ++audio_disconnects_;
  }
  xSemaphoreGive(mutex_metrics_);
}

bool CctvStreamer::captureJpeg(uint8_t** out_buf,
                               size_t* out_len,
                               uint32_t* out_encode_ms) {
  *out_buf = nullptr;
  *out_len = 0;
  *out_encode_ms = 0;

  if (!camera_ready_) {
    recordFrameDropped(false);
    return false;
  }

  const int quality = getStreamConfig().quality;
  xSemaphoreTake(mutex_camera_, portMAX_DELAY);
  camera_fb_t* fb = esp_camera_fb_get();
  if (fb == nullptr) {
    xSemaphoreGive(mutex_camera_);
    recordFrameDropped(false);
    return false;
  }

  const int64_t enc_start_us = esp_timer_get_time();
  uint8_t* jpg_buf = nullptr;
  size_t jpg_len = 0;
  const bool ok = frame2jpg(fb, quality, &jpg_buf, &jpg_len);
  const int64_t enc_end_us = esp_timer_get_time();
  esp_camera_fb_return(fb);
  xSemaphoreGive(mutex_camera_);

  if (!ok || jpg_buf == nullptr || jpg_len == 0) {
    if (jpg_buf != nullptr) {
      free(jpg_buf);
    }
    recordFrameDropped(true);
    return false;
  }

  *out_buf = jpg_buf;
  *out_len = jpg_len;
  *out_encode_ms = static_cast<uint32_t>((enc_end_us - enc_start_us) / 1000);
  return true;
}

namespace {

esp_err_t mjpegStreamHandler(httpd_req_t* req) {
  auto* self = static_cast<CctvStreamer*>(req->user_ctx);
  if (self == nullptr) {
    return ESP_FAIL;
  }
  if (!self->isCameraReady()) {
    httpd_resp_set_status(req, "503 Service Unavailable");
    return httpd_resp_sendstr(req, "Camera not ready");
  }

  setTcpNoDelay(req);
  httpd_resp_set_type(req, kMjpegContentType);
  httpd_resp_set_hdr(req, "Cache-Control", "no-store");
  httpd_resp_set_hdr(req, "Pragma", "no-cache");
  httpd_resp_set_hdr(req, "Access-Control-Allow-Origin", "*");

  self->setMjpegStreaming(true, false);
  const size_t boundary_len = strlen(kMjpegBoundary);
  char part_header[96];
  uint8_t* tx_buf = nullptr;
  size_t tx_cap = 0;
  uint32_t consecutive_capture_fails = 0;
  constexpr uint32_t kMaxConsecutiveCaptureFails = 50;
  esp_err_t res = ESP_OK;

  while (true) {
    const uint32_t iter_start_ms = millis();
    const int target_fps = self->getStreamConfig().fps;
    const uint32_t frame_interval_ms =
        target_fps > 0 ? (1000U / static_cast<uint32_t>(target_fps)) : 100U;

    uint8_t* jpg_buf = nullptr;
    size_t jpg_len = 0;
    uint32_t encode_ms = 0;
    if (!self->captureJpeg(&jpg_buf, &jpg_len, &encode_ms)) {
      ++consecutive_capture_fails;
      if (!self->isCameraReady() ||
          consecutive_capture_fails >= kMaxConsecutiveCaptureFails) {
        Serial.printf("[CCTV] MJPEG aborting after %u capture failures\n",
                      consecutive_capture_fails);
        res = ESP_FAIL;
        break;
      }
      vTaskDelay(pdMS_TO_TICKS(10));
      continue;
    }
    consecutive_capture_fails = 0;

    int hlen = snprintf(part_header, sizeof(part_header), kMjpegPartFmt,
                        static_cast<unsigned>(jpg_len));
    const size_t header_len =
        (hlen > 0 && static_cast<size_t>(hlen) < sizeof(part_header))
            ? static_cast<size_t>(hlen)
            : 0;
    const size_t total_len = boundary_len + header_len + jpg_len;

    if (header_len > 0 && total_len > tx_cap) {
      const size_t new_cap = total_len + 1024U;
      uint8_t* new_buf = static_cast<uint8_t*>(
          heap_caps_malloc(new_cap, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT));
      if (new_buf == nullptr) {
        new_buf = static_cast<uint8_t*>(malloc(new_cap));
      }
      if (new_buf != nullptr) {
        free(tx_buf);
        tx_buf = new_buf;
        tx_cap = new_cap;
      }
    }

    const int64_t send_start_us = esp_timer_get_time();
    if (header_len > 0 && tx_buf != nullptr && total_len <= tx_cap) {
      // Coalesce boundary, header, and JPEG into one chunk to avoid 3 tiny TCP_NODELAY packets.
      memcpy(tx_buf, kMjpegBoundary, boundary_len);
      memcpy(tx_buf + boundary_len, part_header, header_len);
      memcpy(tx_buf + boundary_len + header_len, jpg_buf, jpg_len);
      res = httpd_resp_send_chunk(req, reinterpret_cast<const char*>(tx_buf),
                                  total_len);
    } else {
      res = httpd_resp_send_chunk(req, kMjpegBoundary, boundary_len);
      if (res == ESP_OK && header_len > 0) {
        res = httpd_resp_send_chunk(req, part_header, header_len);
      }
      if (res == ESP_OK) {
        res = httpd_resp_send_chunk(req, reinterpret_cast<const char*>(jpg_buf),
                                    jpg_len);
      }
    }
    const int64_t send_end_us = esp_timer_get_time();
    free(jpg_buf);
    jpg_buf = nullptr;

    if (res != ESP_OK) {
      break;
    }

    const uint32_t send_ms =
        static_cast<uint32_t>((send_end_us - send_start_us) / 1000);
    self->recordFrameSent(encode_ms, send_ms, jpg_len);

    // Yield at least 5 ms every loop iteration so Wi-Fi/Avatar/HTTP stay responsive.
    const uint32_t elapsed_ms = millis() - iter_start_ms;
    const uint32_t delay_ms =
        (elapsed_ms < frame_interval_ms &&
         (frame_interval_ms - elapsed_ms) >= 5U)
            ? (frame_interval_ms - elapsed_ms)
            : 5U;
    vTaskDelay(pdMS_TO_TICKS(delay_ms));
  }

  free(tx_buf);
  self->setMjpegStreaming(false, true);
  return res;
}

esp_err_t snapshotHandler(httpd_req_t* req) {
  auto* self = static_cast<CctvStreamer*>(req->user_ctx);
  if (self == nullptr) {
    return ESP_FAIL;
  }

  uint8_t* jpg_buf = nullptr;
  size_t jpg_len = 0;
  uint32_t encode_ms = 0;
  if (!self->captureJpeg(&jpg_buf, &jpg_len, &encode_ms)) {
    httpd_resp_set_status(req, "503 Service Unavailable");
    return httpd_resp_sendstr(req, "Camera capture failed");
  }

  httpd_resp_set_type(req, "image/jpeg");
  httpd_resp_set_hdr(req, "Cache-Control", "no-store");
  httpd_resp_set_hdr(req, "Access-Control-Allow-Origin", "*");
  const int64_t send_start_us = esp_timer_get_time();
  esp_err_t res =
      httpd_resp_send(req, reinterpret_cast<const char*>(jpg_buf), jpg_len);
  const int64_t send_end_us = esp_timer_get_time();
  free(jpg_buf);
  jpg_buf = nullptr;

  if (res == ESP_OK) {
    const uint32_t send_ms =
        static_cast<uint32_t>((send_end_us - send_start_us) / 1000);
    self->recordFrameSent(encode_ms, send_ms, jpg_len);
  }
  return res;
}

esp_err_t audioWavHandler(httpd_req_t* req) {
  return audioStreamCommon(req, true);
}

esp_err_t audioPcmHandler(httpd_req_t* req) {
  return audioStreamCommon(req, false);
}

esp_err_t audioStreamCommon(httpd_req_t* req,
                                          bool with_wav_header) {
  auto* self = static_cast<CctvStreamer*>(req->user_ctx);
  if (self == nullptr) {
    return ESP_FAIL;
  }

  const size_t chunk_bytes = CctvStreamer::kAudioChunkSamples * sizeof(int16_t);
  int16_t* pcm_buf0 = static_cast<int16_t*>(malloc(chunk_bytes));
  int16_t* pcm_buf1 = static_cast<int16_t*>(malloc(chunk_bytes));
  if (pcm_buf0 == nullptr || pcm_buf1 == nullptr) {
    if (pcm_buf0 != nullptr) free(pcm_buf0);
    if (pcm_buf1 != nullptr) free(pcm_buf1);
    httpd_resp_set_status(req, "503 Service Unavailable");
    return httpd_resp_sendstr(req, "Audio buffer alloc failed");
  }

  setTcpNoDelay(req);
  httpd_resp_set_type(req, with_wav_header ? "audio/wav"
                                           : "application/octet-stream");
  httpd_resp_set_hdr(req, "Cache-Control", "no-store");
  httpd_resp_set_hdr(req, "Access-Control-Allow-Origin", "*");

  self->setAudioStreaming(true, false);
  esp_err_t res = ESP_OK;

  if (with_wav_header) {
    uint8_t header[44];
    buildStreamingWavHeader(header, CctvStreamer::kAudioSampleRate);
    res = httpd_resp_send_chunk(req, reinterpret_cast<const char*>(header),
                                sizeof(header));
  }

  if (res == ESP_OK) {
    enterMutexAudio();
    int16_t* buffers[2] = {pcm_buf0, pcm_buf1};
    int cur = 0;

    bool rec0_ok = M5.Mic.record(buffers[0], CctvStreamer::kAudioChunkSamples,
                                 CctvStreamer::kAudioSampleRate);
    bool rec1_ok =
        rec0_ok && M5.Mic.record(buffers[1], CctvStreamer::kAudioChunkSamples,
                                 CctvStreamer::kAudioSampleRate);
    if (!rec0_ok || !rec1_ok) {
      res = ESP_FAIL;
    }

    while (res == ESP_OK) {
      // Wait until the older queued buffer (buffers[cur]) completes DMA.
      while (M5.Mic.isRecording() >= 2) {
        vTaskDelay(pdMS_TO_TICKS(5));
      }

      res = httpd_resp_send_chunk(
          req, reinterpret_cast<const char*>(buffers[cur]), chunk_bytes);
      if (res != ESP_OK) {
        break;
      }
      self->recordAudioChunkSent();

      if (!M5.Mic.record(buffers[cur], CctvStreamer::kAudioChunkSamples,
                         CctvStreamer::kAudioSampleRate)) {
        res = ESP_FAIL;
        break;
      }
      cur ^= 1;
      vTaskDelay(pdMS_TO_TICKS(5));
    }

    // Drain any in-flight mic DMA before freeing ping-pong buffers.
    while (M5.Mic.isRecording()) {
      vTaskDelay(pdMS_TO_TICKS(2));
    }
    exitMutexAudio();
  }

  free(pcm_buf0);
  free(pcm_buf1);
  self->setAudioStreaming(false, true);
  return res;
}

}  // namespace

CctvMetricsSnapshot CctvStreamer::getMetrics() {
  ensureMutexes();
  CctvMetricsSnapshot snap;
  const uint32_t now_ms = millis();

  xSemaphoreTake(mutex_metrics_, portMAX_DELAY);
  snap.target_fps = stream_config_.fps;
  snap.quality = stream_config_.quality;
  snap.width = stream_config_.width;
  snap.height = stream_config_.height;
  snap.frames_sent = frames_sent_;
  snap.frames_dropped = frames_dropped_;
  const uint32_t total = frames_sent_ + frames_dropped_;
  snap.drop_rate_pct =
      total > 0 ? (static_cast<float>(frames_dropped_) * 100.0f) /
                      static_cast<float>(total)
                : 0.0f;
  snap.jpeg_encode_ms_avg =
      encode_ms_count_ > 0
          ? static_cast<float>(encode_ms_sum_) /
                static_cast<float>(encode_ms_count_)
          : 0.0f;
  snap.jpeg_encode_ms_max = encode_ms_max_;
  snap.http_send_ms_avg =
      http_send_ms_count_ > 0
          ? static_cast<float>(http_send_ms_sum_) /
                static_cast<float>(http_send_ms_count_)
          : 0.0f;
  snap.tx_slow_frames = tx_slow_frames_;
  snap.last_jpeg_bytes = last_jpeg_bytes_;
  snap.audio_chunks_sent = audio_chunks_sent_;
  snap.mjpeg_streaming = mjpeg_streaming_;
  snap.audio_streaming = audio_streaming_;
  snap.mjpeg_disconnects = mjpeg_disconnects_;
  snap.audio_disconnects = audio_disconnects_;
  snap.psram_alloc_fails = psram_alloc_fails_;
  snap.actual_fps = (mjpeg_streaming_ && last_frame_sent_ms_ != 0 &&
                     (now_ms - last_frame_sent_ms_) <= 3000U)
                        ? actual_fps_
                        : 0.0f;
  snap.wifi_disconnects = wifi_disconnects_;
  snap.wifi_reconnects = wifi_reconnects_;
  xSemaphoreGive(mutex_metrics_);

  snap.psram_free = heap_caps_get_free_size(MALLOC_CAP_SPIRAM);
  snap.psram_min_free = heap_caps_get_minimum_free_size(MALLOC_CAP_SPIRAM);
  snap.heap_free = heap_caps_get_free_size(MALLOC_CAP_INTERNAL);
  snap.heap_min_free = heap_caps_get_minimum_free_size(MALLOC_CAP_INTERNAL);
  snap.wifi_rssi = (WiFi.status() == WL_CONNECTED) ? WiFi.RSSI() : 0;
  snap.wifi_channel = (WiFi.status() == WL_CONNECTED) ? WiFi.channel() : 0;
  return snap;
}

String CctvStreamer::buildMetricsJson() {
  CctvMetricsSnapshot m = getMetrics();
  JsonDocument doc;

  JsonObject stream = doc["stream"].to<JsonObject>();
  stream["resolution"] = cctv_logic::kFixedResolution;
  stream["width"] = m.width;
  stream["height"] = m.height;
  stream["quality"] = m.quality;
  stream["target_fps"] = m.target_fps;
  stream["actual_fps"] = m.actual_fps;
  stream["frames_sent"] = m.frames_sent;
  stream["frames_dropped"] = m.frames_dropped;
  stream["drop_rate_pct"] = m.drop_rate_pct;
  stream["jpeg_encode_ms_avg"] = m.jpeg_encode_ms_avg;
  stream["jpeg_encode_ms_max"] = m.jpeg_encode_ms_max;
  stream["http_send_ms_avg"] = m.http_send_ms_avg;
  stream["tx_slow_frames"] = m.tx_slow_frames;
  stream["last_jpeg_bytes"] = m.last_jpeg_bytes;
  stream["audio_chunks_sent"] = m.audio_chunks_sent;
  stream["mjpeg_streaming"] = m.mjpeg_streaming;
  stream["audio_streaming"] = m.audio_streaming;
  stream["mjpeg_disconnects"] = m.mjpeg_disconnects;
  stream["audio_disconnects"] = m.audio_disconnects;

  JsonObject sys = doc["system"].to<JsonObject>();
  sys["psram_free"] = m.psram_free;
  sys["psram_min_free"] = m.psram_min_free;
  sys["psram_alloc_fails"] = m.psram_alloc_fails;
  sys["heap_free"] = m.heap_free;
  sys["heap_min_free"] = m.heap_min_free;
  sys["wifi_rssi"] = m.wifi_rssi;
  sys["wifi_channel"] = m.wifi_channel;
  sys["wifi_disconnects"] = m.wifi_disconnects;
  sys["wifi_reconnects"] = m.wifi_reconnects;

  String out;
  serializeJson(doc, out);
  return out;
}

#endif  // CCTV_IDLE_MODE
