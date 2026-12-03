// Windows synthetic installer payload only. Never shipped: execute the test entry using an
// existing local Python from the trusted fixture environment; no request selects a command.
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <shellapi.h>
#include <string>
static std::wstring quote(const std::wstring &s) {
  std::wstring q = L"\"";
  size_t slashes = 0;
  for (wchar_t c : s) {
    if (c == L'\\') { ++slashes; continue; }
    q.append(c == L'"' ? slashes * 2 + 1 : slashes, L'\\');
    slashes = 0; q += c;
  }
  q.append(slashes * 2, L'\\');
  return q + L'"';
}
static std::wstring environment(const wchar_t *key) {
  wchar_t value[32768];
  auto size = GetEnvironmentVariableW(key, value, 32768);
  return size && size < 32768 ? std::wstring(value, size) : std::wstring();
}
int main() {
  auto python = environment(L"MAG_SYNTHETIC_PYTHON");
  auto entry = environment(L"MAG_SYNTHETIC_PIPELINE_ENTRY");
  wchar_t executable[32768];
  auto size = GetModuleFileNameW(nullptr, executable, 32768);
  if (python.empty() || entry.empty() || !size || size >= 32768) return 90;
  if (!SetEnvironmentVariableW(L"MAG_SYNTHETIC_INSTALLER_EXE", executable)) return 91;
  int argc = 0;
  auto argv = CommandLineToArgvW(GetCommandLineW(), &argc);
  if (!argv) return 92;
  std::wstring command = quote(python) + L" " + quote(entry);
  for (int i = 1; i < argc; ++i) command += L" " + quote(argv[i]);
  LocalFree(argv);
  STARTUPINFOW startup{}; startup.cb = sizeof(startup);
  PROCESS_INFORMATION child{};
  if (!CreateProcessW(python.c_str(), command.data(), nullptr, nullptr, FALSE,
                      CREATE_NO_WINDOW, nullptr, nullptr, &startup, &child)) return 93;
  CloseHandle(child.hThread);
  if (WaitForSingleObject(child.hProcess, 30000) != WAIT_OBJECT_0) {
    // Only the exact synthetic child created above, never a PID from an update request.
    TerminateProcess(child.hProcess, 94);
    WaitForSingleObject(child.hProcess, 2000);
    CloseHandle(child.hProcess); return 94;
  }
  DWORD status = 95; GetExitCodeProcess(child.hProcess, &status);
  CloseHandle(child.hProcess); return (int)status;
}
