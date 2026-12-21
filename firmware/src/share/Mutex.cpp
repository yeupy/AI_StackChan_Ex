#include <M5Unified.h>
#include "share/Mutex.h"

SemaphoreHandle_t mutexAudio;
SemaphoreHandle_t mutexI2C;

void initMutex(void)
{
    mutexAudio = xSemaphoreCreateMutex();  // セマフォをMutexとして定義
    mutexI2C = xSemaphoreCreateRecursiveMutex();
}

void enterMutexAudio(void)
{
    xSemaphoreTake(mutexAudio, portMAX_DELAY);
}

void exitMutexAudio(void)
{
    xSemaphoreGive(mutexAudio);
}

void enterMutexI2C(void)
{
    if (mutexI2C != nullptr) {
        xSemaphoreTakeRecursive(mutexI2C, portMAX_DELAY);
    }
}

void exitMutexI2C(void)
{
    if (mutexI2C != nullptr) {
        xSemaphoreGiveRecursive(mutexI2C);
    }
}