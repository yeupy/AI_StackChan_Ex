#ifndef _CCTV_IDLE_MOD_H
#define _CCTV_IDLE_MOD_H

#ifdef CCTV_IDLE_MODE

#include "mod/ModBase.h"

class CctvIdleMod : public ModBase {
public:
  CctvIdleMod();
  void init(void) override;
  void pause(void) override;
  void idle(void) override;
};

#endif  // CCTV_IDLE_MODE

#endif  // _CCTV_IDLE_MOD_H
