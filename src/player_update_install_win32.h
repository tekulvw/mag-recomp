#pragma once
#ifdef _WIN32
#include <stddef.h>
#ifdef __cplusplus
extern "C" {
#endif
void mag_update_capture_environment(void);
// Create a fresh current-user-owned private directory; preserve every existing path.
int mag_update_create_private_directory(const wchar_t *path);
int mag_update_launch(const wchar_t *config, const wchar_t *request,
                      const wchar_t *root, const wchar_t *cache,
                      unsigned long pid, wchar_t *error,
                      unsigned long capacity);
#ifdef __cplusplus
}
#endif
#endif
