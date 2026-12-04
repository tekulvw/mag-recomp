#pragma once
// Creation, rather than repair, of updater-owned directories. Existing paths
// are never changed. The supervisor independently verifies their ownership and
// ACL.
#include <filesystem>
#include <system_error>
#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#include <sddl.h>
#include <string>
#include <vector>
#endif

namespace mag::update::storage {
inline bool create_private_directory(const std::filesystem::path &path,
                                     std::error_code &error) {
#ifdef _WIN32
  HANDLE token = nullptr;
  if (!OpenProcessToken(GetCurrentProcess(), TOKEN_QUERY, &token)) {
    error = std::error_code(GetLastError(), std::system_category());
    return false;
  }
  DWORD size = 0;
  GetTokenInformation(token, TokenUser, nullptr, 0, &size);
  std::vector<unsigned char> user(size);
  if (!size ||
      !GetTokenInformation(token, TokenUser, user.data(), size, &size)) {
    const DWORD code = GetLastError();
    CloseHandle(token);
    error = std::error_code(code, std::system_category());
    return false;
  }
  CloseHandle(token);
  LPWSTR sid = nullptr;
  if (!ConvertSidToStringSidW(
          reinterpret_cast<TOKEN_USER *>(user.data())->User.Sid, &sid)) {
    error = std::error_code(GetLastError(), std::system_category());
    return false;
  }
  // Elevated tokens may default a new directory's owner to Administrators.
  // Name TokenUser explicitly, and atomically prevent inherited broad ACEs.
  // Child files and directories inherit only these three trusted principals.
  const std::wstring current(sid);
  LocalFree(sid);
  const std::wstring rules = L"O:" + current + L"D:P(A;OICI;FA;;;" + current +
                             L")(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)";
  PSECURITY_DESCRIPTOR descriptor = nullptr;
  if (!ConvertStringSecurityDescriptorToSecurityDescriptorW(
          rules.c_str(), SDDL_REVISION_1, &descriptor, nullptr)) {
    error = std::error_code(GetLastError(), std::system_category());
    return false;
  }
  SECURITY_ATTRIBUTES attributes{sizeof(attributes), descriptor, FALSE};
  const bool made = CreateDirectoryW(path.c_str(), &attributes) != FALSE;
  const DWORD code = made ? ERROR_SUCCESS : GetLastError();
  LocalFree(descriptor);
  if (code == ERROR_ALREADY_EXISTS) {
    error.clear();
    return false;
  }
  error = std::error_code(code, std::system_category());
  return made;
#else
  return std::filesystem::create_directory(path, error);
#endif
}
} // namespace mag::update::storage
