#ifdef CCTV_IDLE_MODE

#include "CctvIdleMod.h"

#include <Avatar.h>

using namespace m5avatar;

extern Avatar avatar;

CctvIdleMod::CctvIdleMod() {
  modName = "IDLE_CCTV";
}

void CctvIdleMod::init(void) {
  avatar.set_isSubWindowEnable(false);
  avatar.setFaceOffsetX(0);
  avatar.setFaceOffsetY(0);
  avatar.setExpression(Expression::Neutral);
}

void CctvIdleMod::pause(void) {
  // Single-mode CCTV idle screen; nothing to tear down.
}

void CctvIdleMod::idle(void) {
  // F00 keeps Avatar in Neutral only.
}

#endif  // CCTV_IDLE_MODE
