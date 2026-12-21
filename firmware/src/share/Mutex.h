#ifndef _MUTEX_H
#define _MUTEX_H
#include <M5Unified.h>

extern SemaphoreHandle_t mutexAudio;
extern SemaphoreHandle_t mutexI2C;

void initMutex(void);
void enterMutexAudio(void);
void exitMutexAudio(void);
void enterMutexI2C(void);
void exitMutexI2C(void);

#endif