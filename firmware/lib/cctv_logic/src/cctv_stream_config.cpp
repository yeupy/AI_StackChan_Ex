#include "cctv_stream_config.h"

#include <cctype>
#include <cstring>

namespace cctv_logic {
namespace {

bool equalsIgnoreCase(const char* a, const char* b) {
  if (a == nullptr || b == nullptr) {
    return false;
  }
  while (*a != '\0' && *b != '\0') {
    if (std::tolower(static_cast<unsigned char>(*a)) !=
        std::tolower(static_cast<unsigned char>(*b))) {
      return false;
    }
    ++a;
    ++b;
  }
  return *a == '\0' && *b == '\0';
}

int clampInt(int value, int min_value, int max_value, bool* clamped) {
  if (value < min_value) {
    *clamped = true;
    return min_value;
  }
  if (value > max_value) {
    *clamped = true;
    return max_value;
  }
  return value;
}

}  // namespace

StreamConfig defaultStreamConfig() {
  StreamConfig cfg;
  cfg.fps = kDefaultFps;
  cfg.quality = kDefaultQuality;
  cfg.width = kFixedWidth;
  cfg.height = kFixedHeight;
  return cfg;
}

bool isFixedResolutionName(const char* name) {
  if (name == nullptr) {
    return false;
  }
  return equalsIgnoreCase(name, kFixedResolution) ||
         equalsIgnoreCase(name, "320x240");
}

StreamConfigResult applyStreamConfig(const StreamConfig& current,
                                     const StreamConfigRequest& request) {
  StreamConfigResult result;
  result.status = StreamConfigStatus::Applied;
  result.clamped = false;
  result.applied = current;
  result.error = "";

  // Enforce fixed QVGA resolution at runtime to avoid GC0308/PSRAM instability.
  if (request.has_resolution && request.resolution != nullptr &&
      request.resolution[0] != '\0' &&
      !isFixedResolutionName(request.resolution)) {
    result.status = StreamConfigStatus::Rejected;
    result.error = "runtime resolution change is disabled; fixed at qvga (320x240)";
    return result;
  }
  if (request.has_width && request.width != kFixedWidth) {
    result.status = StreamConfigStatus::Rejected;
    result.error = "runtime resolution change is disabled; fixed at qvga (320x240)";
    return result;
  }
  if (request.has_height && request.height != kFixedHeight) {
    result.status = StreamConfigStatus::Rejected;
    result.error = "runtime resolution change is disabled; fixed at qvga (320x240)";
    return result;
  }

  result.applied.width = kFixedWidth;
  result.applied.height = kFixedHeight;

  if (request.has_fps) {
    result.applied.fps = clampInt(request.fps, kMinFps, kMaxFps, &result.clamped);
  }
  if (request.has_quality) {
    result.applied.quality =
        clampInt(request.quality, kMinQuality, kMaxQuality, &result.clamped);
  }

  return result;
}

}  // namespace cctv_logic
