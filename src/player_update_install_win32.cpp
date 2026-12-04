#ifdef _WIN32
#include "player_update_install_win32.h"
#include "player_update_install.h"
#include "player_update_storage.h"
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <algorithm>
#include <cwchar>
#include <windows.h>
namespace {
std::string utf8(const wchar_t *s) {
  if (!s)
    return {};
  int n = WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, s, -1, nullptr, 0,
                              nullptr, nullptr);
  if (!n)
    return {};
  std::string out(n, '\0');
  WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, s, -1, out.data(), n,
                      nullptr, nullptr);
  out.pop_back();
  return out;
}
} // namespace
extern "C" int mag_update_create_private_directory(const wchar_t *path) {
  try {
    if (!path || !*path) return 0;
    std::error_code error;
    return mag::update::storage::create_private_directory(path, error) && !error ? 1 : 0;
  } catch (const std::exception &) { return 0; }
}
extern "C" int mag_update_launch(const wchar_t *config, const wchar_t *request,
                                 const wchar_t *root, const wchar_t *cache,
                                 unsigned long pid, wchar_t *error,
                                 unsigned long capacity) {
  std::string why;
  mag::update::Config c;
  bool ok = false;
  try {
    ok = mag::update::parse_config(utf8(config), c, why) && request && root &&
         cache && mag::update::launch_update(c, request, root, cache, pid, why);
  } catch (const std::exception &e) {
    why = e.what();
  }
  if (!ok && error && capacity) {
    int n = MultiByteToWideChar(CP_UTF8, 0, why.data(), (int)why.size(),
                                nullptr, 0);
    std::wstring text(n, L'\0');
    if (n)
      MultiByteToWideChar(CP_UTF8, 0, why.data(), (int)why.size(), text.data(),
                          n);
    auto count = std::min<size_t>(capacity - 1, text.size());
    std::wmemcpy(error, text.data(), count);
    error[count] = 0;
  }
  return ok ? 1 : 0;
}
#endif
