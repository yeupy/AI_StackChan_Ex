#include <unity.h>

#include "cctv_stream_config.h"

using namespace cctv_logic;

void setUp(void) {}
void tearDown(void) {}

void test_normal_fps_and_quality_apply(void) {
  StreamConfig current = defaultStreamConfig();
  StreamConfigRequest req;
  req.has_fps = true;
  req.fps = 8;
  req.has_quality = true;
  req.quality = 75;

  StreamConfigResult res = applyStreamConfig(current, req);
  TEST_ASSERT_EQUAL_INT(static_cast<int>(StreamConfigStatus::Applied),
                        static_cast<int>(res.status));
  TEST_ASSERT_FALSE(res.clamped);
  TEST_ASSERT_EQUAL_INT(8, res.applied.fps);
  TEST_ASSERT_EQUAL_INT(75, res.applied.quality);
  TEST_ASSERT_EQUAL_INT(kFixedWidth, res.applied.width);
  TEST_ASSERT_EQUAL_INT(kFixedHeight, res.applied.height);
}

void test_out_of_range_values_are_clamped(void) {
  StreamConfig current = defaultStreamConfig();
  StreamConfigRequest req;
  req.has_fps = true;
  req.fps = 99;
  req.has_quality = true;
  req.quality = 5;

  StreamConfigResult res = applyStreamConfig(current, req);
  TEST_ASSERT_EQUAL_INT(static_cast<int>(StreamConfigStatus::Applied),
                        static_cast<int>(res.status));
  TEST_ASSERT_TRUE(res.clamped);
  TEST_ASSERT_EQUAL_INT(kMaxFps, res.applied.fps);
  TEST_ASSERT_EQUAL_INT(kMinQuality, res.applied.quality);
}

void test_runtime_resolution_change_is_rejected(void) {
  StreamConfig current = defaultStreamConfig();
  StreamConfigRequest req;
  req.has_fps = true;
  req.fps = 8;
  req.has_resolution = true;
  req.resolution = "vga";

  StreamConfigResult res = applyStreamConfig(current, req);
  TEST_ASSERT_EQUAL_INT(static_cast<int>(StreamConfigStatus::Rejected),
                        static_cast<int>(res.status));
  TEST_ASSERT_EQUAL_INT(current.fps, res.applied.fps);
  TEST_ASSERT_EQUAL_INT(current.quality, res.applied.quality);
  TEST_ASSERT_EQUAL_INT(kFixedWidth, res.applied.width);
  TEST_ASSERT_EQUAL_INT(kFixedHeight, res.applied.height);
}

void test_dimension_change_is_rejected(void) {
  StreamConfig current = defaultStreamConfig();
  StreamConfigRequest req;
  req.has_width = true;
  req.width = 640;
  req.has_height = true;
  req.height = 480;

  StreamConfigResult res = applyStreamConfig(current, req);
  TEST_ASSERT_EQUAL_INT(static_cast<int>(StreamConfigStatus::Rejected),
                        static_cast<int>(res.status));
  TEST_ASSERT_EQUAL_INT(kFixedWidth, res.applied.width);
  TEST_ASSERT_EQUAL_INT(kFixedHeight, res.applied.height);
}

void test_same_qvga_resolution_is_allowed(void) {
  StreamConfig current = defaultStreamConfig();
  StreamConfigRequest req;
  req.has_resolution = true;
  req.resolution = "QVGA";
  req.has_fps = true;
  req.fps = 10;
  req.has_quality = true;
  req.quality = 80;

  StreamConfigResult res = applyStreamConfig(current, req);
  TEST_ASSERT_EQUAL_INT(static_cast<int>(StreamConfigStatus::Applied),
                        static_cast<int>(res.status));
  TEST_ASSERT_FALSE(res.clamped);
  TEST_ASSERT_EQUAL_INT(10, res.applied.fps);
  TEST_ASSERT_EQUAL_INT(80, res.applied.quality);
}

int main(int argc, char** argv) {
  (void)argc;
  (void)argv;
  UNITY_BEGIN();
  RUN_TEST(test_normal_fps_and_quality_apply);
  RUN_TEST(test_out_of_range_values_are_clamped);
  RUN_TEST(test_runtime_resolution_change_is_rejected);
  RUN_TEST(test_dimension_change_is_rejected);
  RUN_TEST(test_same_qvga_resolution_is_allowed);
  return UNITY_END();
}
