#pragma once
#ifdef _WIN32
#include <stddef.h>
#ifdef __cplusplus
extern "C" {
#endif
void mag_update_capture_environment(void);
int mag_update_launch(const wchar_t *config, const wchar_t *request,
                      const wchar_t *root, const wchar_t *cache,
                      unsigned long pid, wchar_t *error,
                      unsigned long capacity);
#ifdef __cplusplus
}
#endif
#endif
