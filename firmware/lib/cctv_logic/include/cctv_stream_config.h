#ifndef CCTV_STREAM_CONFIG_H_
#define CCTV_STREAM_CONFIG_H_

namespace cctv_logic {

constexpr const char* kFixedResolution = "qvga";
constexpr int kFixedWidth = 320;
constexpr int kFixedHeight = 240;

constexpr int kDefaultFps = 10;
constexpr int kMinFps = 1;
constexpr int kMaxFps = 12;

constexpr int kDefaultQuality = 80;
constexpr int kMinQuality = 20;
constexpr int kMaxQuality = 95;

struct StreamConfig {
  int fps;
  int quality;
  int width;
  int height;
};

struct StreamConfigRequest {
  bool has_fps = false;
  int fps = 0;
  bool has_quality = false;
  int quality = 0;
  bool has_resolution = false;
  const char* resolution = nullptr;
  bool has_width = false;
  int width = 0;
  bool has_height = false;
  int height = 0;
};

enum class StreamConfigStatus {
  Applied,
  Rejected
};

struct StreamConfigResult {
  StreamConfigStatus status;
  bool clamped;
  StreamConfig applied;
  const char* error;
};

StreamConfig defaultStreamConfig();
bool isFixedResolutionName(const char* name);
StreamConfigResult applyStreamConfig(const StreamConfig& current,
                                     const StreamConfigRequest& request);

}  // namespace cctv_logic

#endif  // CCTV_STREAM_CONFIG_H_
