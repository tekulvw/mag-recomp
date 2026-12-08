#include "player_update_install.h"
#include "player_update_restore.h"
#include "player_sha256.h"
#include "player_update_json.h"
#include "player_update_storage.h"
#include <algorithm>
#include <cerrno>
#include <chrono>
#include <cstdlib>
#include <fstream>
#include <limits>
#include <map>
#include <random>
#include <set>
#include <sstream>
#include <stdexcept>
#include <thread>
#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <aclapi.h>
#include <windows.h>
#else
#include <fcntl.h>
#include <signal.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>
#ifdef __APPLE__
#include <libproc.h>
#include <sys/proc_info.h>
#endif
#endif
namespace mag::update {
#ifdef _WIN32
namespace {
std::wstring desktop_environment;
}
#endif
namespace fs = std::filesystem;
namespace {
constexpr std::size_t expanded_limit = 256u * 1024 * 1024, member_limit = 2048;
[[noreturn]] void reject(const std::string &s) { throw std::runtime_error(s); }
fs::path utf8_path(const std::string &s) {
#ifdef __cpp_char8_t
  return fs::path(
      std::u8string(reinterpret_cast<const char8_t *>(s.data()), s.size()));
#else
  return fs::u8path(s);
#endif
}
std::string path_text(const fs::path &p) {
  auto s = p.u8string();
  return std::string(reinterpret_cast<const char *>(s.data()), s.size());
}
std::string digest(const std::string &s) {
  return mag::sha256_hex(reinterpret_cast<const uint8_t *>(s.data()), s.size());
}
bool hex(const std::string &s, std::size_t n) {
  return s.size() == n && std::all_of(s.begin(), s.end(), [](char c) {
           return (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f');
         });
}
std::string text(const JsonValue &j, const char *k) {
  auto v = j.get(k);
  if (!v || v->kind != JsonValue::Kind::String ||
      v->text.find('\0') != std::string::npos)
    reject(std::string("Invalid field: ") + k);
  return v->text;
}
uint64_t number(const JsonValue &j, const char *k) {
  auto v = j.get(k);
  if (!v || v->kind != JsonValue::Kind::Number || v->text.empty() ||
      v->text.size() > 18 ||
      !std::all_of(v->text.begin(), v->text.end(),
                   [](char c) { return c >= '0' && c <= '9'; }))
    reject(std::string("Invalid integer: ") + k);
  return std::stoull(v->text);
}
void true_field(const JsonValue &j, const char *k) {
  auto v = j.get(k);
  if (!v || v->kind != JsonValue::Kind::Bool || !v->boolean)
    reject(std::string("Release missing ") + k);
}
void ordinary(const fs::path &p, bool directory = false) {
  auto s = fs::symlink_status(p);
  if (directory ? !fs::is_directory(s) : !fs::is_regular_file(s))
    reject("Update path must be ordinary: " + path_text(p));
#ifdef _WIN32
  auto a = GetFileAttributesW(p.c_str());
  if (a == INVALID_FILE_ATTRIBUTES || (a & FILE_ATTRIBUTE_REPARSE_POINT))
    reject("Update path is a reparse point");
#endif
}
void ancestry(const fs::path &p) {
  if (!p.is_absolute())
    reject("Update path must be absolute");
  for (auto q = p; !q.empty(); q = q.parent_path()) {
    ordinary(q, true);
    if (q == q.parent_path())
      break;
  }
}
void private_directory(const fs::path &p) {
  ancestry(p);
#ifndef _WIN32
  struct stat st{};
  if (lstat(p.c_str(), &st) || st.st_uid != getuid() || (st.st_mode & 0077))
    reject("Update cache must be owned by this user and private");
#else
  HANDLE token = nullptr;
  if (!OpenProcessToken(GetCurrentProcess(), TOKEN_QUERY, &token))
    reject("Cannot inspect current update user");
  DWORD bytes = 0;
  GetTokenInformation(token, TokenUser, nullptr, 0, &bytes);
  std::vector<unsigned char> user(bytes);
  bool known = bytes && GetTokenInformation(token, TokenUser, user.data(),
                                            bytes, &bytes);
  CloseHandle(token);
  if (!known)
    reject("Cannot inspect current update user");
  PSID current = ((TOKEN_USER *)user.data())->User.Sid, owner = nullptr;
  PACL acl = nullptr;
  PSECURITY_DESCRIPTOR sd = nullptr;
  if (GetNamedSecurityInfoW(
          const_cast<wchar_t *>(p.c_str()), SE_FILE_OBJECT,
          DACL_SECURITY_INFORMATION | OWNER_SECURITY_INFORMATION, &owner,
          nullptr, &acl, nullptr, &sd) != ERROR_SUCCESS ||
      !acl || !owner) {
    if (sd)
      LocalFree(sd);
    reject("Cannot verify update cache permissions");
  }
  bool unsafe = !EqualSid(owner, current);
  for (DWORD i = 0; i < acl->AceCount; ++i) {
    void *raw = nullptr;
    if (!GetAce(acl, i, &raw)) {
      unsafe = true;
      break;
    }
    auto *h = (ACE_HEADER *)raw;
    if (h->AceType == ACCESS_DENIED_ACE_TYPE)
      continue;
    if (h->AceType != ACCESS_ALLOWED_ACE_TYPE) {
      unsafe = true;
      break;
    }
    auto *a = (ACCESS_ALLOWED_ACE *)raw;
    PSID sid = &a->SidStart;
    if (a->Mask && !EqualSid(sid, current) &&
        !IsWellKnownSid(sid, WinLocalSystemSid) &&
        !IsWellKnownSid(sid, WinBuiltinAdministratorsSid))
      unsafe = true;
  }
  LocalFree(sd);
  if (unsafe)
    reject("Update cache is not private to the desktop user");

#endif
}
std::string read(const fs::path &p, std::size_t limit) {
  ordinary(p);
  if (fs::hard_link_count(p) != 1)
    reject("Update files must not have hard-link aliases");
  auto n = fs::file_size(p);
  if (n > limit)
    reject("Update file exceeds limit");
  std::ifstream f(p, std::ios::binary);
  std::string s((std::size_t)n, '\0');
  if (!f.read(s.data(), (std::streamsize)n) || f.peek() != EOF)
    reject("Update file changed or could not be read");
  return s;
}
JsonValue json(const std::string &s, std::size_t limit) {
  JsonValue j;
  if (!parse_json_document(s, j, limit) || j.kind != JsonValue::Kind::Object)
    reject("Invalid update JSON");
  return j;
}
#ifdef _WIN32
std::wstring wide(const std::string &s) {
  int n = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, s.data(),
                              (int)s.size(), nullptr, 0);
  if (!n && !s.empty())
    reject("Invalid UTF-8 argument");
  std::wstring w(n, L'\0');
  if (n)
    MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, s.data(), (int)s.size(),
                        w.data(), n);
  return w;
}
std::wstring quote(const std::wstring &s) {
  std::wstring q = L"\"";
  size_t bs = 0;
  for (wchar_t c : s) {
    if (c == L'\\') {
      ++bs;
      continue;
    }
    q.append(c == L'"' ? bs * 2 + 1 : bs, L'\\');
    bs = 0;
    q += c;
  }
  q.append(bs * 2, L'\\');
  return q + L'"';
}
fs::path system_tool(const wchar_t *name) {
  wchar_t p[MAX_PATH];
  auto n = GetSystemDirectoryW(p, MAX_PATH);
  if (!n || n >= MAX_PATH)
    reject("Cannot locate system tools");
  return fs::path(p) / name;
}
#endif
// No shell; every argument is a separate value. Output is capped while running
// and wall time bounded. The detached installer inherits the supervisor's
// normal desktop environment.
// A detached launch reports the started process ID through spawned.
void process(const std::vector<std::string> &args, std::string *out = nullptr,
             bool detached = false, const fs::path &working_directory = {},
             std::uint64_t *spawned = nullptr) {
#ifdef _WIN32
  std::wstring cmd;
  for (const auto &a : args) {
    if (!cmd.empty())
      cmd += L' ';
    cmd += quote(wide(a));
  }
  HANDLE rd = nullptr, wr = nullptr;
  SECURITY_ATTRIBUTES sa{sizeof(sa), nullptr, TRUE};
  if (out) {
    if (!CreatePipe(&rd, &wr, &sa, 0))
      reject("Cannot create extractor pipe");
    SetHandleInformation(rd, HANDLE_FLAG_INHERIT, 0);
  }
  STARTUPINFOW si{};
  si.cb = sizeof(si);
  if (out) {
    si.dwFlags = STARTF_USESTDHANDLES;
    si.hStdOutput = wr;
    si.hStdError = GetStdHandle(STD_ERROR_HANDLE);
    si.hStdInput = GetStdHandle(STD_INPUT_HANDLE);
  }
  PROCESS_INFORMATION pi{};
  DWORD flags = detached ? (DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP |
                            CREATE_UNICODE_ENVIRONMENT)
                         : CREATE_NO_WINDOW;
  if (detached) {
    if (desktop_environment.empty())
      reject("Normal desktop environment was not captured");
    BOOL in_job = FALSE;
    if (!IsProcessInJob(GetCurrentProcess(), nullptr, &in_job))
      reject("Cannot inspect update process job");
    if (in_job)
      flags |= CREATE_BREAKAWAY_FROM_JOB;
  }
  if (!CreateProcessW(wide(args[0]).c_str(), cmd.data(), nullptr, nullptr,
                      out != nullptr, flags,
                      detached
                          ? const_cast<wchar_t *>(desktop_environment.c_str())
                          : nullptr,
                      working_directory.empty() ? nullptr : working_directory.c_str(), &si, &pi)) {
    if (rd)
      CloseHandle(rd);
    if (wr)
      CloseHandle(wr);
    reject("Cannot start verified update process");
  }
  if (wr)
    CloseHandle(wr);
  CloseHandle(pi.hThread);
  if (detached) {
    if (spawned)
      *spawned = pi.dwProcessId;
    CloseHandle(pi.hProcess);
    return;
  }
  auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(60);
  bool bad = false;
  for (;;) {
    if (out) {
      DWORD avail = 0;
      if (PeekNamedPipe(rd, nullptr, 0, nullptr, &avail, nullptr) && avail) {
        char b[65536];
        DWORD n = 0;
        if (ReadFile(rd, b, std::min<DWORD>(sizeof b, avail), &n, nullptr)) {
          out->append(b, n);
          if (out->size() > expanded_limit) {
            bad = true;
            break;
          }
        }
      }
    }
    if (WaitForSingleObject(pi.hProcess, 0) == WAIT_OBJECT_0) {
      if (out) {
        DWORD avail = 0;
        if (PeekNamedPipe(rd, nullptr, 0, nullptr, &avail, nullptr) && avail)
          continue;
      }
      break;
    }
    if (std::chrono::steady_clock::now() > deadline) {
      bad = true;
      break;
    }
    std::this_thread::sleep_for(std::chrono::milliseconds(5));
  }
  if (bad)
    TerminateProcess(pi.hProcess, 1);
  DWORD status = 1;
  GetExitCodeProcess(pi.hProcess, &status);
  if (rd)
    CloseHandle(rd);
  CloseHandle(pi.hProcess);
  if (bad || status)
    reject("Extractor failed, exceeded size limit or timed out");
#else
  int pipefd[2] = {-1, -1}, execfd[2], pidfd[2] = {-1, -1};
  if (pipe(execfd))
    reject("Cannot create update status pipe");
  fcntl(execfd[1], F_SETFD, FD_CLOEXEC);
  if (out && pipe(pipefd)) {
    close(execfd[0]);
    close(execfd[1]);
    reject("Cannot create extractor pipe");
  }
  // The intermediate child of a detached launch reports its child's PID here.
  if (detached && pipe(pidfd)) {
    close(execfd[0]);
    close(execfd[1]);
    reject("Cannot create update process pipe");
  }
  pid_t pid = fork();
  if (pid < 0)
    reject("Cannot fork update process");
  if (!pid) {
    close(execfd[0]);
    if (detached) {
      if (setsid() < 0)
        _exit(126);
      pid_t child = fork();
      if (child < 0)
        _exit(126);
      if (child) {
        (void)!write(pidfd[1], &child, sizeof child);
        _exit(0);
      }
      int nullfd = open("/dev/null", O_RDWR);
      if (nullfd >= 0) {
        dup2(nullfd, 0);
        dup2(nullfd, 1);
        dup2(nullfd, 2);
        if (nullfd > 2)
          close(nullfd);
      }
    }
    if (out) {
      close(pipefd[0]);
      dup2(pipefd[1], 1);
      close(pipefd[1]);
    }
    // Release inherited session-lock descriptors on exec, including the
    // supervisor's flock.
    if (detached) {
      long maximum = sysconf(_SC_OPEN_MAX);
      if (maximum < 0)
        maximum = 65536;
      for (int fd = 3; fd < maximum; ++fd)
        if (fd != execfd[1])
          close(fd);
    }
    if (!working_directory.empty() && chdir(working_directory.c_str())) {
      char failed = 1;
      (void)!write(execfd[1], &failed, 1);
      _exit(127);
    }
    std::vector<char *> v;
    for (const auto &a : args)
      v.push_back(const_cast<char *>(a.c_str()));
    v.push_back(nullptr);
    execv(v[0], v.data());
    char failed = 1;
    (void)!write(execfd[1], &failed, 1);
    _exit(127);
  }
  close(execfd[1]);
  if (out) {
    close(pipefd[1]);
    fcntl(pipefd[0], F_SETFL, O_NONBLOCK);
  }
  if (detached) {
    close(pidfd[1]);
    fcntl(pidfd[0], F_SETFL, O_NONBLOCK);
  }
  fcntl(execfd[0], F_SETFL, O_NONBLOCK);
  auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(60);
  int status = 0;
  bool bad = false, done = false;
  for (;;) {
    if (out) {
      char b[65536];
      ssize_t n;
      while ((n = ::read(pipefd[0], b, sizeof b)) > 0) {
        out->append(b, (size_t)n);
        if (out->size() > expanded_limit) {
          bad = true;
          break;
        }
      }
    }
    if (bad)
      break;
    if (!done) {
      auto r = waitpid(pid, &status, WNOHANG);
      if (r == pid) {
        done = true;
        if (out)
          continue;
      } else if (r < 0) {
        bad = true;
        break;
      }
    }
    if (done) {
      if (!detached)
        break;
      char flag;
      auto n = ::read(execfd[0], &flag, 1);
      if (n == 0)
        break;
      if (n > 0) {
        bad = true;
        break;
      }
    }
    if (std::chrono::steady_clock::now() > deadline) {
      bad = true;
      break;
    }
    std::this_thread::sleep_for(std::chrono::milliseconds(5));
  }
  if (bad && !done) {
    kill(pid, SIGKILL);
    waitpid(pid, &status, 0);
  }
  if (out)
    close(pipefd[0]);
  char flag;
  auto failed = ::read(execfd[0], &flag, 1);
  close(execfd[0]);
  if (detached) {
    pid_t child = 0;
    if (::read(pidfd[0], &child, sizeof child) == (ssize_t)sizeof child &&
        child > 0 && spawned)
      *spawned = (std::uint64_t)child;
    close(pidfd[0]);
  }
  if (bad || failed > 0 || !WIFEXITED(status) || WEXITSTATUS(status))
    reject("Extractor/update process failed, exceeded limit or timed out");
#endif
}
struct Member {
  uint64_t size;
  unsigned mode;
};
using Members = std::map<std::string, Member>;
void member(Members &m, std::set<std::string> &folded, const std::string &name,
            uint64_t size, unsigned mode, uint64_t &total) {
  if (!safe_archive_path(name) || m.size() >= member_limit ||
      size > expanded_limit || total > expanded_limit - size ||
      (mode != 0644 && mode != 0755))
    reject("Unsafe archive member, mode or expansion");
  auto f = name;
  std::transform(f.begin(), f.end(), f.begin(),
                 [](unsigned char c) { return char(std::tolower(c)); });
  if (!folded.insert(f).second)
    reject("Duplicate or colliding archive member");
  total += size;
  m.emplace(name, Member{size, mode});
}
uint64_t octal(const std::string &s, size_t p, size_t n) {
  uint64_t v = 0;
  bool end = false;
  for (size_t i = p; i < p + n; ++i) {
    char c = s.at(i);
    if (c == '\0' || c == ' ') {
      end = true;
      continue;
    }
    if (end || c < '0' || c > '7' || v > (UINT64_MAX >> 3))
      reject("Malformed TAR integer");
    v = v * 8 + (c - '0');
  }
  return v;
}
std::string tartext(const std::string &s, size_t p, size_t n) {
  auto z = s.find('\0', p);
  if (z == std::string::npos || z >= p + n)
    reject("Malformed TAR path");
  for (size_t i = z; i < p + n; ++i)
    if (s[i])
      reject("Malformed TAR padding");
  return s.substr(p, z - p);
}
Members preflight_tar(const std::string &s) {
  Members m;
  std::set<std::string> folded;
  uint64_t total = 0;
  size_t p = 0;
  bool trailer = false;
  while (p + 512 <= s.size()) {
    if (std::all_of(s.begin() + p, s.begin() + p + 512,
                    [](char c) { return !c; })) {
      trailer = true;
      break;
    }
    auto h = s.substr(p, 512);
    if (h.compare(257, 6, std::string("ustar\0", 6)) ||
        (h[156] != '0' && h[156] != '\0'))
      reject("Only plain USTAR regular files are allowed");
    uint64_t sum = 8 * 32;
    for (size_t i = 0; i < 512; ++i)
      if (i < 148 || i >= 156)
        sum += (unsigned char)h[i];
    if (octal(h, 148, 8) != sum)
      reject("TAR checksum mismatch");
    auto name = tartext(h, 0, 100), prefix = tartext(h, 345, 155);
    if (!prefix.empty())
      name = prefix + "/" + name;
    auto n = octal(h, 124, 12);
    member(m, folded, name, n, (unsigned)octal(h, 100, 8), total);
    p += 512;
    if (n > s.size() - p)
      reject("Truncated TAR member");
    p += (size_t)n;
    size_t pad = (512 - n % 512) % 512;
    if (pad > s.size() - p)
      reject("Truncated TAR padding");
    for (size_t i = 0; i < pad; ++i)
      if (s[p + i])
        reject("Nonzero TAR padding");
    p += pad;
  }
  // Python's canonical USTAR writer appends two zero blocks, then rounds the
  // archive to a 10240-byte record. At the worst alignment this is 10752 zero
  // bytes after the final member (1024 end blocks plus 9728 record padding).
  if (!trailer || s.size() - p < 1024 || s.size() - p > 10752 ||
      !std::all_of(s.begin() + p, s.end(), [](char c) { return !c; }))
    reject("Malformed TAR trailer");
  return m;
}
uint32_t le(const std::string &s, size_t p, size_t n) {
  if (p > s.size() || n > s.size() - p)
    reject("Truncated ZIP");
  uint32_t v = 0;
  for (size_t i = 0; i < n; ++i)
    v |= uint32_t((unsigned char)s[p + i]) << (8 * i);
  return v;
}
Members preflight_zip(const std::string &s) {
  if (s.size() < 22)
    reject("Truncated ZIP");
  size_t end = s.size() - 22;
  if (le(s, end, 4) != 0x06054b50 || le(s, end + 4, 4) || le(s, end + 20, 2) ||
      le(s, end + 8, 2) != le(s, end + 10, 2))
    reject("Unsupported ZIP trailer");
  auto count = le(s, end + 10, 2), size = le(s, end + 12, 4),
       start = le(s, end + 16, 4);
  if (count > member_limit || uint64_t(start) + size != end)
    reject("Malformed ZIP directory");
  Members m;
  std::set<std::string> folded;
  uint64_t total = 0;
  size_t p = start, local = 0;
  for (uint32_t i = 0; i < count; ++i) {
    if (le(s, p, 4) != 0x02014b50 || le(s, p + 8, 2) & ~0x800u ||
        le(s, p + 34, 2) || (le(s, p + 10, 2) != 0 && le(s, p + 10, 2) != 8))
      reject("Unsupported ZIP member");
    auto n = le(s, p + 28, 2), extra = le(s, p + 30, 2),
         comment = le(s, p + 32, 2), packed = le(s, p + 20, 4),
         unpacked = le(s, p + 24, 4), off = le(s, p + 42, 4),
         attr = le(s, p + 38, 4);
    if (!n || extra || comment || off != local || le(s, p + 4, 2) >> 8 != 3 ||
        ((attr >> 16) & 0170000) != 0100000)
      reject("ZIP must contain ordinary files only");
    if (p + 46 + n > end)
      reject("Truncated ZIP name");
    auto name = s.substr(p + 46, n);
    member(m, folded, name, unpacked, (attr >> 16) & 07777, total);
    if (le(s, off, 4) != 0x04034b50 || le(s, off + 6, 2) != le(s, p + 8, 2) ||
        le(s, off + 8, 2) != le(s, p + 10, 2) ||
        le(s, off + 14, 4) != le(s, p + 16, 4) ||
        le(s, off + 18, 4) != packed || le(s, off + 22, 4) != unpacked ||
        le(s, off + 26, 2) != n || le(s, off + 28, 2) ||
        s.substr(off + 30, n) != name)
      reject("ZIP local/central header mismatch");
    local = uint64_t(off) + 30 + n + packed;
    if (local > start)
      reject("Overlapping ZIP members");
    p += 46 + n;
  }
  if (p != end || local != start)
    reject("Unexpected ZIP content");
  return m;
}
std::string binary_path(const std::string &p) {
  if (p == "macos-arm64")
    return "MAG Installer.app/Contents/MacOS/mag-installer";
  if (p == "windows-x86_64")
    return "mag-installer.exe";
  if (p == "linux-x86_64")
    return "mag-installer";
  reject("Unsupported update platform");
}
void verify_tree(const fs::path &stage, const std::string &prefix,
                 const Members &members, const Config &c,
                 const std::string &tag, const std::string &source) {
  std::set<std::string> actual;
  for (auto &i : fs::recursive_directory_iterator(stage)) {
    auto s = i.symlink_status();
    if (fs::is_directory(s)) {
      ordinary(i.path(), true);
      continue;
    }
    ordinary(i.path());
    // Archive and inventory names always use '/', including on Windows.
    const auto relative = i.path().lexically_relative(stage).generic_u8string();
    actual.emplace(reinterpret_cast<const char *>(relative.data()), relative.size());
  }
  if (actual.size() != members.size())
    reject("Extracted inventory has extra/missing files");
  for (auto &[name, record] : members) {
    if (!actual.count(name))
      reject("Missing extracted file");
    auto path = stage / utf8_path(name);
    ordinary(path);
    if (fs::file_size(path) != record.size)
      reject("Extracted size mismatch");
#ifndef _WIN32
    struct stat st{};
    if (lstat(path.c_str(), &st) || (st.st_mode & 07777) != record.mode)
      reject("Extracted mode mismatch");
#endif
  }
  auto base = stage / utf8_path(prefix);
  auto provenance = json(read(base / "PROVENANCE.json", 65536), 65536);
  if (provenance.keys.size() != 13 ||
      number(provenance, "schema_version") != 2 ||
      text(provenance, "version") != tag ||
      text(provenance, "target") != c.platform ||
      text(provenance, "kind") != "release" ||
      text(provenance, "source_revision") != source ||
      text(provenance, "source_repository") != c.repository ||
      text(provenance, "source_encoding") != "UTF-8-LF" ||
      !hex(text(provenance, "tooling_revision"), 40) ||
      !hex(text(provenance, "source_registry_sha256"), 64) ||
      text(provenance, "pyinstaller_version").empty() ||
      text(provenance, "python_version").empty())
    reject("Installer provenance mismatch");
  true_field(provenance, "smoke_verified");
  true_field(provenance, "release_ready");
  auto inventory =
      json(read(base / "INVENTORY.json", 2u * 1024 * 1024), 2u * 1024 * 1024);
  auto files = inventory.get("files");
  if (number(inventory, "schema_version") != 1 || inventory.keys.size() != 2 ||
      !files || files->kind != JsonValue::Kind::Object ||
      files->keys.size() + 1 != members.size())
    reject("Invalid exact installer inventory");
  auto binary = binary_path(c.platform);
  bool executable = false;
  for (size_t i = 0; i < files->keys.size(); ++i) {
    auto &name = files->keys[i];
    auto &r = files->values[i];
    if (!safe_archive_path(name) || r.kind != JsonValue::Kind::Object ||
        r.keys.size() != 3)
      reject("Invalid inventory record");
    auto it = members.find(prefix + "/" + name);
    unsigned mode = name == binary ? 0755 : 0644;
    if (it == members.end() || it->second.size != number(r, "size") ||
        it->second.mode != number(r, "mode") || it->second.mode != mode ||
        digest(read(base / utf8_path(name), expanded_limit)) !=
            text(r, "sha256"))
      reject("Installer inventory hash, size or mode mismatch");
    if (name == binary)
      executable = it->second.size > 0;
  }
  if (!executable || !members.count(prefix + "/INVENTORY.json") ||
      members.at(prefix + "/INVENTORY.json").mode != 0644)
    reject("Installer executable/inventory absent");
#ifdef __APPLE__
  if (c.platform == "macos-arm64")
    process({"/usr/bin/codesign", "--verify", "--deep", "--strict",
             path_text(base / "MAG Installer.app")});
#endif
}
fs::path reference_path(const fs::path &root, const fs::path &cache) {
  return cache / ("restore-" + digest(path_text(root.lexically_normal())) + ".json");
}
std::string metadata(const JsonValue &req, const fs::path &root,
                     const std::string &from, const std::string &extra = {}) {
  std::string out = "{\"schema_version\":" + std::string(extra.empty() ? "1" : "2");
  for (auto key : {"tag", "archive", "archive_sha256", "sums_sha256", "source_revision"})
    out += "," + portal::json_string(key) + ":" + portal::json_string(text(req, key));
  out += ",\"archive_size\":" + std::to_string(number(req, "archive_size"));
  return out + ",\"output\":" + portal::json_string(path_text(root)) +
         ",\"from_version\":" + portal::json_string(from) + extra + "}";
}
// A memo of file digests this user's updater computed, keyed by path, size and
// modification time. It only spares the startup restore offer from re-reading
// unchanged files. It is never authority: preparing a restore and launching
// the installer hash every byte again without it.
constexpr const char *memo_name = "verified-files.json";
constexpr std::size_t memo_limit = 32768, memo_rows = 32;
struct Stamp {
  std::uint64_t size = 0;
  std::string modified;
  bool operator==(const Stamp &other) const {
    return size == other.size && modified == other.modified;
  }
};
Stamp stamp(const fs::path &p) {
  ordinary(p);
  if (fs::hard_link_count(p) != 1)
    reject("Update files must not have hard-link aliases");
  const auto since = fs::last_write_time(p).time_since_epoch();
  return {fs::file_size(p),
          std::to_string(
              std::chrono::duration_cast<std::chrono::nanoseconds>(since).count())};
}
struct Memo {
  struct Row {
    std::string path, modified, sha256;
    std::uint64_t size = 0;
  };
  fs::path file;
  std::string loaded;
  bool present = false, changed = false;
  std::vector<Row> rows;
};
Memo load_memo(const fs::path &cache) {
  Memo m;
  m.file = cache / memo_name;
  try {
    if (fs::symlink_status(m.file).type() == fs::file_type::not_found)
      return m;
    m.present = true;
    m.loaded = read(m.file, memo_limit);
    auto j = json(m.loaded, memo_limit);
    const auto *entries = j.get("entries");
    if (j.keys.size() != 2 || number(j, "schema_version") != 1 || !entries ||
        entries->kind != JsonValue::Kind::Array || entries->items.size() > memo_rows)
      reject("Unknown verified-file memo");
    for (const auto &e : entries->items) {
      if (e.kind != JsonValue::Kind::Object || e.keys.size() != 4)
        reject("Unknown verified-file memo row");
      Memo::Row row{text(e, "path"), text(e, "modified"), text(e, "sha256"),
                    number(e, "size")};
      if (!hex(row.sha256, 64))
        reject("Unknown verified-file memo digest");
      m.rows.push_back(row);
    }
  } catch (const std::exception &) {
    // An unreadable memo only costs a full hash; it is rewritten when possible.
    m.rows.clear();
  }
  return m;
}
void remember(Memo &m, const std::string &path, const Stamp &s,
              const std::string &sha256) {
  m.rows.erase(std::remove_if(m.rows.begin(), m.rows.end(),
                              [&](const Memo::Row &r) { return r.path == path; }),
               m.rows.end());
  m.rows.insert(m.rows.begin(), Memo::Row{path, s.modified, sha256, s.size});
  if (m.rows.size() > memo_rows)
    m.rows.resize(memo_rows);
  m.changed = true;
}
void atomic_record(const fs::path &path, const std::string &bytes,
                   const std::string *before, std::size_t limit = 32768);
void save_memo(Memo &m) {
  if (!m.changed)
    return;
  try {
    std::string body;
    for (;;) {
      body = "{\"schema_version\":1,\"entries\":[";
      for (std::size_t i = 0; i < m.rows.size(); ++i)
        body += std::string(i ? "," : "") + "{\"path\":" + portal::json_string(m.rows[i].path) +
                ",\"size\":" + std::to_string(m.rows[i].size) +
                ",\"modified\":" + portal::json_string(m.rows[i].modified) +
                ",\"sha256\":" + portal::json_string(m.rows[i].sha256) + "}";
      body += "]}";
      if (body.size() <= memo_limit || m.rows.empty())
        break;
      m.rows.pop_back();
    }
    if (body.size() > memo_limit)
      return;
    atomic_record(m.file, body, m.present ? &m.loaded : nullptr, memo_limit);
    m.present = true;
    m.loaded = body;
    m.changed = false;
  } catch (const std::exception &) {
    // Advisory only: another launcher may have replaced it concurrently.
  }
}
struct Hashed {
  std::string sha256;
  std::uint64_t size = 0;
};
// Streams the file in bounded chunks. With a memo, an unchanged path, size and
// modification time reuses the earlier digest instead of reading the bytes.
Hashed hash_file(const fs::path &path, std::uint64_t limit, Memo *memo) {
  const auto before = stamp(path);
  if (before.size > limit)
    reject("Update file exceeds limit");
  const auto key = path_text(path);
  if (memo)
    for (const auto &row : memo->rows)
      if (row.path == key && row.size == before.size && row.modified == before.modified)
        return {row.sha256, row.size};
  mag::Sha256 hash;
  std::ifstream stream(path, std::ios::binary);
  if (!stream)
    reject("Update file could not be read");
  std::vector<char> bytes(1u << 20);
  std::uint64_t total = 0;
  while (stream) {
    stream.read(bytes.data(), (std::streamsize)bytes.size());
    const auto n = (std::size_t)stream.gcount();
    total += n;
    if (total > limit)
      reject("Update file exceeds limit");
    hash.update(reinterpret_cast<const uint8_t *>(bytes.data()), n);
  }
  if (!stream.eof() || total != before.size)
    reject("Update file changed or could not be read");
  Hashed result{hash.finish(), total};
  if (memo && stamp(path) == before)
    remember(*memo, key, before, result.sha256);
  return result;
}
void verify_cached(const Config &c, const JsonValue &req, const fs::path &cache, Memo *memo) {
  auto tag = text(req, "tag"), archive = text(req, "archive"), source = text(req, "source_revision");
  Version v;
  if (c.keys.empty() || !parse_version(tag, v, true) || archive != archive_name(tag, c.platform) || !hex(source, 40))
    reject("Invalid retained installer metadata");
  private_directory(cache / utf8_path(tag));
  auto sums = read(cache / utf8_path(tag) / "SHA256SUMS.txt", sums_limit);
  auto signature = read(cache / utf8_path(tag) / "SHA256SUMS.txt.minisig", signature_limit);
  std::string comment, why, signedtag, signedsource, sha;
  if (!verify_minisign(sums, signature, c.keys, comment, why) ||
      !parse_release_comment(comment, signedtag, signedsource) || signedtag != tag || signedsource != source ||
      digest(sums) != text(req, "sums_sha256") || !archive_sum(sums, tag, archive, sha, why) ||
      sha != text(req, "archive_sha256")) reject("Retained installer signature/metadata changed");
  const auto retained = hash_file(cache / utf8_path(tag) / utf8_path(archive),
                                  (std::uint64_t)archive_limit, memo);
  if (!retained.size || retained.size != number(req, "archive_size") || retained.sha256 != sha)
    reject("Retained installer archive changed");
}
JsonValue reference(const fs::path &root, const fs::path &cache) {
  auto record = json(read(reference_path(root, cache), 32768), 32768);
  const auto *installer = record.get("installer");
  if (record.keys.size() != 3 || number(record, "schema_version") != 1 ||
      text(record, "output") != path_text(root) || !installer || installer->kind != JsonValue::Kind::Object ||
      installer->keys.size() != 9 || number(*installer, "schema_version") != 1 ||
      text(*installer, "output") != path_text(root)) reject("Unknown retained installer reference; preserved");
  Version v;
  if (!parse_version(text(*installer, "from_version"), v)) reject("Invalid retained installer version");
  // Read every field, including types, before recognizing an existing reference as ours.
  (void)metadata(*installer, root, text(*installer, "from_version"));
  return *installer;
}
std::string runtime_version(const fs::path &app, const Config &c) {
  ancestry(app);
  const auto resources = app / (c.platform == "macos-arm64" ? "Contents/Resources" : "resources");
  ancestry(resources);
  auto runtime = json(read(resources / "runtime.json", 2u * 1024 * 1024), 2u * 1024 * 1024);
  if (number(runtime, "schema_version") != 2) reject("Invalid installed runtime");
  auto version = text(runtime, "version"); Version parsed;
  if (!parse_version(version, parsed)) reject("Invalid installed runtime version");
  return version;
}
std::string file_sha256(const fs::path &path, Memo *memo) {
  ancestry(path.parent_path());
  return hash_file(path, std::numeric_limits<std::uint64_t>::max(), memo).sha256;
}
void verify_previous_app(const fs::path &app, const Config &c, Memo *memo) {
  const auto resources = app / (c.platform == "macos-arm64" ? "Contents/Resources" : "resources");
  auto runtime = json(read(resources / "runtime.json", 2u * 1024 * 1024), 2u * 1024 * 1024);
  ancestry(resources / "package-receipts");
  for (auto role : {"launcher", "engine"}) {
    auto relative = text(runtime, role);
    if (!safe_archive_path(relative)) reject("Unsafe previous app binary path");
    auto receipt = json(read(resources / "package-receipts" / (std::string(role) + ".json"), 2u * 1024 * 1024), 2u * 1024 * 1024);
    const auto sha = text(receipt, "binary_sha256");
    if (!hex(sha, 64) || file_sha256(app / utf8_path(relative), memo) != sha) reject("Previous app binary does not match its receipt");
  }
  auto supervisor = app / (c.platform == "macos-arm64" ? "Contents/MacOS/MAG" : c.platform == "windows-x86_64" ? "MAG.exe" : "MAG");
  ancestry(supervisor.parent_path()); ordinary(supervisor);
#ifndef _WIN32
  if (access(supervisor.c_str(), X_OK)) reject("Previous app supervisor is not executable");
#endif
}
std::pair<std::string, std::string> previous_snapshot(const Config &c, const fs::path &root,
                                                      Memo *memo = nullptr) {
  if (root != root.lexically_normal()) reject("Installation path is not normalized");
  ancestry(root);
  const auto appname = c.platform == "macos-arm64" ? "MAG.app" : "MAG";
  if (runtime_version(root / appname, c) != c.version) reject("Installed version changed");
  auto build = root.parent_path() / (root.filename().native() + fs::path("-build").native());
  auto kept = build / "previous";
  ancestry(kept);
  auto bytes = read(kept / "previous.json", 16384);
  auto record = json(bytes, 16384);
  auto game = record.get("game");
  if (record.keys.size() != 5 || number(record, "schema_version") != 1 || !game ||
      game->kind != JsonValue::Kind::Bool || text(record, "kept").empty() || text(record, "swap").empty())
    reject("Invalid previous-version receipt");
  const auto version = text(record, "version");
  if (runtime_version(kept / appname, c) != version || version == c.version) reject("Previous version changed");
  verify_previous_app(kept / appname, c, memo);
  return {version, digest(bytes)};
}
// Same-user cache metadata is not authority: all referenced signed bytes are verified again.
// Publish only over recognized records; a new request is published without replacement.
void atomic_record(const fs::path &path, const std::string &bytes, const std::string *before,
                   std::size_t limit) {
  private_directory(path.parent_path());
  std::random_device random;
  fs::path temp;
  bool made = false;
  for (unsigned i = 0; i < 32 && !made; ++i) {
    temp = path; temp += "." + std::to_string(random()) + ".pending";
#ifdef _WIN32
    HANDLE handle = CreateFileW(temp.c_str(), GENERIC_WRITE, 0, nullptr, CREATE_NEW, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (handle == INVALID_HANDLE_VALUE) continue;
    made = true; DWORD written = 0;
    bool ok = WriteFile(handle, bytes.data(), (DWORD)bytes.size(), &written, nullptr) && written == bytes.size() && FlushFileBuffers(handle);
    CloseHandle(handle);
#else
    int fd = ::open(temp.c_str(), O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0600);
    if (fd < 0) continue;
    made = true;
    bool ok = ::write(fd, bytes.data(), bytes.size()) == (ssize_t)bytes.size() && fsync(fd) == 0;
    close(fd);
#endif
    if (!ok) { fs::remove(temp); reject("Cannot write restore metadata"); }
  }
  if (!made) reject("Cannot create restore metadata");
  try {
    private_directory(path.parent_path());
    if (before && read(path, limit) != *before) reject("Restore reference changed; preserved");
#ifdef _WIN32
    if (!MoveFileExW(temp.c_str(), path.c_str(), MOVEFILE_WRITE_THROUGH | (before ? MOVEFILE_REPLACE_EXISTING : 0)))
      reject("Cannot publish restore metadata; existing file preserved");
#else
    if (before) fs::rename(temp, path);
    else if (::link(temp.c_str(), path.c_str())) reject("Cannot publish restore metadata; existing file preserved");
#endif
    std::error_code ignored; fs::remove(temp, ignored);
  } catch (...) { std::error_code ignored; fs::remove(temp, ignored); throw; }
}
void retain_installer(const JsonValue &req, const fs::path &root, const fs::path &cache) {
  const auto path = reference_path(root, cache);
  std::string before;
  const bool exists = fs::symlink_status(path).type() != fs::file_type::not_found;
  if (exists) { (void)reference(root, cache); before = read(path, 32768); }
  const auto bytes = "{\"schema_version\":1,\"output\":" + portal::json_string(path_text(root)) +
                     ",\"installer\":" + metadata(req, root, text(req, "from_version")) + "}";
  atomic_record(path, bytes, exists ? &before : nullptr);
}
// Records a digest launch_update just verified from these exact bytes, so the
// next startup offer need not read the retained archive again.
void remember_verified(const fs::path &cache, const fs::path &path, const Stamp &before,
                       const std::string &sha256) {
  try {
    if (!(stamp(path) == before))
      return;
    auto memo = load_memo(cache);
    remember(memo, path_text(path), before, sha256);
    save_memo(memo);
  } catch (const std::exception &) {
  }
}

// A process named by PID, start time and executable, as the installer's own
// parent wait identifies it. Unknown means it could not be inspected safely.
enum class Presence { Gone, Running, Unknown };
struct Identity {
  std::string start, executable;
  bool operator==(const Identity &other) const {
    return start == other.start && executable == other.executable;
  }
};
Presence process_identity(std::uint64_t pid, Identity &out) {
  if (!pid || pid > 0x7fffffffu)
    return Presence::Unknown;
#ifdef _WIN32
  HANDLE h = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, FALSE, (DWORD)pid);
  if (!h)
    return GetLastError() == ERROR_INVALID_PARAMETER ? Presence::Gone : Presence::Unknown;
  Presence presence = Presence::Unknown;
  DWORD code = 0;
  FILETIME created{}, exited{}, kernel{}, user{};
  std::wstring name(32768, L'\0');
  DWORD size = (DWORD)name.size();
  if (GetExitCodeProcess(h, &code)) {
    if (code != STILL_ACTIVE)
      presence = Presence::Gone;
    else if (GetProcessTimes(h, &created, &exited, &kernel, &user) &&
             QueryFullProcessImageNameW(h, 0, name.data(), &size)) {
      name.resize(size);
      out.start = std::to_string((std::uint64_t(created.dwHighDateTime) << 32) |
                                 created.dwLowDateTime);
      out.executable = path_text(fs::path(name));
      presence = Presence::Running;
    }
  }
  CloseHandle(h);
  return presence;
#elif defined(__APPLE__)
  proc_bsdinfo info{};
  errno = 0;
  const int n = proc_pidinfo((int)pid, PROC_PIDTBSDINFO, 0, &info, sizeof info);
  if (n <= 0)
    return errno == ESRCH || errno == ENOENT ? Presence::Gone : Presence::Unknown;
  if (n != (int)sizeof info)
    return Presence::Unknown;
  if (info.pbi_status == 5) // SZOMB: exited, not yet reaped
    return Presence::Gone;
  char path[PROC_PIDPATHINFO_MAXSIZE] = {};
  errno = 0;
  if (proc_pidpath((int)pid, path, sizeof path) <= 0)
    return errno == ESRCH || errno == ENOENT ? Presence::Gone : Presence::Unknown;
  out.start = std::to_string((std::uint64_t)info.pbi_start_tvsec) + "." +
              std::to_string((std::uint64_t)info.pbi_start_tvusec);
  out.executable = path;
  return Presence::Running;
#elif defined(__linux__)
  const auto base = "/proc/" + std::to_string(pid);
  const int fd = ::open((base + "/stat").c_str(), O_RDONLY | O_CLOEXEC);
  if (fd < 0)
    return errno == ENOENT || errno == ESRCH ? Presence::Gone : Presence::Unknown;
  char buffer[4096];
  const auto n = ::read(fd, buffer, sizeof buffer);
  const int read_error = errno;
  close(fd);
  if (n <= 0)
    return n < 0 && read_error == ESRCH ? Presence::Gone : Presence::Unknown;
  const std::string record(buffer, (std::size_t)n);
  const auto name_end = record.rfind(')');
  if (name_end == std::string::npos)
    return Presence::Unknown;
  std::istringstream fields(record.substr(name_end + 1));
  std::vector<std::string> field;
  for (std::string word; field.size() < 20 && fields >> word;)
    field.push_back(word);
  if (field.size() < 20)
    return Presence::Unknown;
  if (field[0] == "Z" || field[0] == "X")
    return Presence::Gone;
  char path[4096];
  const auto length = readlink((base + "/exe").c_str(), path, sizeof path);
  if (length < 0)
    return errno == ENOENT || errno == ESRCH ? Presence::Gone : Presence::Unknown;
  if ((std::size_t)length >= sizeof path)
    return Presence::Unknown;
  out.start = field[19];
  out.executable.assign(path, (std::size_t)length);
  return Presence::Running;
#else
  (void)out;
  return Presence::Unknown;
#endif
}

// Staging and retained-installer removal. Only plain directories and regular
// files are removed; a link, reparse point or special file anywhere preserves
// the whole tree, and removal never descends through one.
bool plain(const fs::path &p, const fs::file_status &s) {
  if (fs::is_symlink(s) || !(fs::is_directory(s) || fs::is_regular_file(s)))
    return false;
#ifdef _WIN32
  const auto a = GetFileAttributesW(p.c_str());
  if (a == INVALID_FILE_ATTRIBUTES || (a & FILE_ATTRIBUTE_REPARSE_POINT))
    return false;
#else
  (void)p;
#endif
  return true;
}
bool plain_tree(const fs::path &dir, std::size_t &budget, unsigned depth) {
  if (depth > 32)
    return false;
  std::error_code e;
  for (fs::directory_iterator it(dir, e), end; !e && it != end; it.increment(e)) {
    if (!budget)
      return false;
    --budget;
    const auto s = fs::symlink_status(it->path(), e);
    if (e || !plain(it->path(), s))
      return false;
    if (fs::is_directory(s) && !plain_tree(it->path(), budget, depth + 1))
      return false;
  }
  return !e;
}
bool remove_plain_tree(const fs::path &dir) {
  std::vector<fs::path> children;
  std::error_code e;
  for (fs::directory_iterator it(dir, e), end; !e && it != end; it.increment(e))
    children.push_back(it->path());
  if (e)
    return false;
  bool complete = true;
  for (const auto &child : children) {
    const auto s = fs::symlink_status(child, e);
    if (e || !plain(child, s))
      complete = false;
    else if (fs::is_directory(s))
      complete = remove_plain_tree(child) && complete;
    else if (!fs::remove(child, e))
      complete = false;
  }
  return complete && fs::remove(dir, e);
}
bool remove_owned_tree(const fs::path &dir, std::string &why) {
  std::size_t budget = 200000;
  if (!plain_tree(dir, budget, 0)) {
    why = "holds a link, reparse point or special file; preserved";
    return false;
  }
  if (!remove_plain_tree(dir)) {
    why = "could not be removed completely";
    return false;
  }
  return true;
}
fs::file_time_type::duration age(const fs::path &p) {
  const auto elapsed = fs::file_time_type::clock::now() - fs::last_write_time(p);
  return elapsed < fs::file_time_type::duration::zero() ? fs::file_time_type::duration::zero()
                                                        : elapsed;
}
bool digits(const std::string &s, std::size_t from, std::size_t to) {
  return to > from && std::all_of(s.begin() + from, s.begin() + to,
                                  [](char c) { return c >= '0' && c <= '9'; });
}
// install-<supervisor pid>-<clock>-<attempt>, as launch_update names staging.
bool staging_name(const std::string &name) {
  if (name.rfind("install-", 0) != 0)
    return false;
  const auto a = name.find('-', 8), b = a == std::string::npos ? a : name.find('-', a + 1);
  return b != std::string::npos && digits(name, 8, a) && digits(name, a + 1, b) &&
         digits(name, b + 1, name.size());
}
constexpr auto ended_owner_age = std::chrono::hours(1);
constexpr auto unrecorded_owner_age = std::chrono::hours(24);
constexpr auto unused_release_age = std::chrono::hours(24);
constexpr const char *owner_name = "owner.json";

} // namespace
std::filesystem::path default_update_cache(const std::string &platform) {
#ifdef _WIN32
  (void)platform;
  const wchar_t *v = _wgetenv(L"LOCALAPPDATA");
  return v && *v ? fs::path(v) / L"MAG" / L"updates" : fs::path();
#else
  const char *h = getenv("HOME");
  if (!h || *h != '/')
    return {};
  if (platform.rfind("macos-", 0) == 0)
    return fs::path(h) / "Library/Caches/MAG/updates";
  const char *x = getenv("XDG_CACHE_HOME");
  return (x && *x == '/' ? fs::path(x) : fs::path(h) / ".cache") /
         "MAG/updates";
#endif
}
bool safe_archive_path(const std::string &path) {
  if (path.empty() || path.size() > 1024 || path.front() == '/' ||
      path.back() == '/')
    return false;
  size_t p = 0;
  while (p < path.size()) {
    auto end = path.find('/', p);
    if (end == std::string::npos)
      end = path.size();
    auto part = path.substr(p, end - p);
    if (part.empty() || part == "." || part == ".." || part.back() == '.' ||
        part.back() == ' ')
      return false;
    for (unsigned char c : part)
      if (c < 32 || c > 126 || c == '\\' || c == ':' || c == '<' || c == '>' ||
          c == '"' || c == '|' || c == '?' || c == '*')
        return false;
    auto stem = part.substr(0, part.find('.'));
    std::transform(stem.begin(), stem.end(), stem.begin(),
                   [](unsigned char c) { return char(std::tolower(c)); });
    if (stem == "con" || stem == "prn" || stem == "aux" || stem == "nul" ||
        (stem.size() == 4 &&
         (stem.substr(0, 3) == "com" || stem.substr(0, 3) == "lpt") &&
         stem[3] >= '1' && stem[3] <= '9'))
      return false;
    p = end + 1;
  }
  return true;
}
bool record_staging_owner(const fs::path &stage, std::uint64_t pid, std::string &error) {
  try {
    Identity owner;
    if (process_identity(pid, owner) != Presence::Running)
      reject("The update installer is not running");
    atomic_record(stage / owner_name,
                  "{\"schema_version\":1,\"pid\":" + std::to_string(pid) +
                      ",\"start\":" + portal::json_string(owner.start) +
                      ",\"executable\":" + portal::json_string(owner.executable) + "}",
                  nullptr);
    return true;
  } catch (const std::exception &e) {
    error = e.what();
    return false;
  }
}
CacheSweep sweep_update_cache(const Config &c, const fs::path &cache) {
  CacheSweep result;
  const auto keep = [&](const fs::path &p, const std::string &why) {
    result.kept.push_back(path_text(p.filename()) + ": " + why);
  };
  const auto discard = [&](const fs::path &p) {
    std::string why;
    if (remove_owned_tree(p, why))
      result.removed.push_back(path_text(p.filename()));
    else
      keep(p, why);
  };
  Version current;
  std::vector<fs::path> entries;
  try {
    if (!parse_version(c.version, current))
      reject("no installed version");
    private_directory(cache);
    std::error_code e;
    for (fs::directory_iterator it(cache, e), end; !e && it != end; it.increment(e))
      entries.push_back(it->path());
    if (e)
      reject("cannot list the update cache");
  } catch (const std::exception &e) {
    result.kept.push_back(std::string("update cache: ") + e.what());
    return result;
  }
  // Every installation sharing this cache keeps its retained restore installer.
  std::set<std::string> retained;
  bool references_known = true;
  for (const auto &p : entries) {
    const auto name = path_text(p.filename());
    if (name.rfind("restore-", 0) != 0 || name.size() < 13 ||
        name.compare(name.size() - 5, 5, ".json"))
      continue;
    try {
      const auto root = utf8_path(text(json(read(p, 32768), 32768), "output"));
      if (reference_path(root, cache) != p)
        reject("Restore reference does not name its installation");
      retained.insert(text(reference(root, cache), "tag"));
    } catch (const std::exception &) {
      references_known = false;
    }
  }
  for (const auto &p : entries) {
    const auto name = path_text(p.filename());
    Version release;
    try {
      if (staging_name(name)) {
        private_directory(p);
        auto minimum = std::chrono::duration_cast<fs::file_time_type::duration>(
            unrecorded_owner_age);
        const auto owner_path = p / owner_name;
        if (fs::symlink_status(owner_path).type() != fs::file_type::not_found) {
          const auto owner = json(read(owner_path, 16384), 16384);
          const auto pid = number(owner, "pid");
          const Identity recorded{text(owner, "start"), text(owner, "executable")};
          if (owner.keys.size() != 4 || number(owner, "schema_version") != 1 || !pid)
            reject("Unknown staging owner record");
          Identity now;
          const auto presence = process_identity(pid, now);
          if (presence == Presence::Unknown) {
            keep(p, "its installer cannot be inspected");
            continue;
          }
          if (presence == Presence::Running && now == recorded) {
            keep(p, "its installer is still running");
            continue;
          }
          minimum = std::chrono::duration_cast<fs::file_time_type::duration>(ended_owner_age);
        }
        if (age(p) < minimum)
          keep(p, "recent");
        else
          discard(p);
      } else if (parse_version(name, release, true)) {
        if (!references_known)
          keep(p, "a restore reference could not be read");
        else if (retained.count(name))
          keep(p, "retained for restore");
        else if (compare(release, current) > 0)
          keep(p, "newer than this installation");
        else {
          private_directory(p);
          auto newest = age(p);
          std::error_code e;
          for (fs::directory_iterator it(p, e), end; !e && it != end; it.increment(e))
            if (plain(it->path(), fs::symlink_status(it->path())))
              newest = std::min(newest, age(it->path()));
          if (e)
            reject("cannot list release cache");
          if (newest < std::chrono::duration_cast<fs::file_time_type::duration>(unused_release_age))
            keep(p, "recent");
          else
            discard(p);
        }
      }
    } catch (const std::exception &e) {
      keep(p, std::string(e.what()) + "; preserved");
    }
  }
  return result;
}
bool launch_update(const Config &c, const fs::path &request,
                   const fs::path &root, const fs::path &cache, uint64_t pid,
                   std::string &error) {
  fs::path stage;
  bool launched = false;
  try {
    Version current;
    if (c.keys.empty() || !parse_version(c.version, current) || !pid)
      reject("Update configuration is disabled");
    ancestry(root);
    private_directory(cache);
    auto req = json(read(request, 16384), 16384);
    const bool restore = number(req, "schema_version") == 2;
    if ((restore ? req.keys.size() != 13 || text(req, "action") != "restore" :
                   req.keys.size() != 9 || number(req, "schema_version") != 1) ||
        text(req, "from_version") != c.version ||
        utf8_path(text(req, "output")).lexically_normal() !=
            root.lexically_normal())
      reject("Update request does not name this installation/version");
    auto tag = text(req, "tag"), archive = text(req, "archive"),
         source = text(req, "source_revision");
    Version next;
    if (!parse_version(tag, next, true) || (!restore && compare(next, current) <= 0) ||
        archive != archive_name(tag, c.platform) || !hex(source, 40))
      reject("Update tag/archive/source mismatch");
    if (restore) {
      const auto saved = reference(root, cache);
      if (digest(read(reference_path(root, cache), 32768)) != text(req, "installer_reference_sha256") ||
          metadata(saved, root, c.version) != metadata(req, root, c.version))
        reject("Restore installer reference changed");
      const auto previous = previous_snapshot(c, root);
      if (previous.first != text(req, "previous_version") || previous.second != text(req, "previous_receipt_sha256"))
        reject("Consented previous version changed");
    }
    auto tagdir = cache / utf8_path(tag);
    private_directory(tagdir);
    auto sums = read(tagdir / "SHA256SUMS.txt", sums_limit),
         signature = read(tagdir / "SHA256SUMS.txt.minisig", signature_limit);
    std::string comment, why, signedtag, signedsource, sha;
    if (!verify_minisign(sums, signature, c.keys, comment, why) ||
        !parse_release_comment(comment, signedtag, signedsource) ||
        signedtag != tag || signedsource != source ||
        digest(sums) != text(req, "sums_sha256") ||
        !archive_sum(sums, tag, archive, sha, why) ||
        sha != text(req, "archive_sha256"))
      reject("Update signed metadata mismatch: " + why);
    const auto archive_path = tagdir / utf8_path(archive);
    const auto archive_stamp = stamp(archive_path);
    auto bytes = read(archive_path, archive_limit);
    if (bytes.empty() || bytes.size() != number(req, "archive_size") ||
        digest(bytes) != sha)
      reject("Update archive hash/size mismatch");
    // This archive becomes the retained restore installer.
    if (!restore)
      remember_verified(cache, archive_path, archive_stamp, sha);
    // Fresh private extraction directory. Copy verified bytes there so cache
    // replacement cannot race the system extractor. Never reuse or extract over
    // an existing directory.
    for (unsigned i = 0; i < 100; ++i) {
      auto stamp = std::chrono::steady_clock::now().time_since_epoch().count();
      const auto candidate = cache / ("install-" + std::to_string(pid) + "-" +
                       std::to_string(stamp) + "-" + std::to_string(i));
      std::error_code creation_error;
      if (storage::create_private_directory(candidate, creation_error)) {
        stage = candidate;
        break;
      }
      if (creation_error)
        reject("Cannot create private update staging: " + creation_error.message());
      stage.clear();
    }
    if (stage.empty())
      reject("Cannot create private update staging");
#ifndef _WIN32
    if (chmod(stage.c_str(), 0700))
      reject("Cannot protect update staging");
#endif
    private_directory(stage);
    auto copy = stage / utf8_path(archive);
    {
      std::ofstream f(copy, std::ios::binary);
      if (!f.write(bytes.data(), (std::streamsize)bytes.size()))
        reject("Cannot stage verified archive");
    }
    Members members;
    if (c.platform != "linux-x86_64")
      members = preflight_zip(bytes);
    else {
      std::string unpacked;
      process({"/usr/bin/gzip", "-dc", path_text(copy)}, &unpacked);
      members = preflight_tar(unpacked);
    }
    std::string prefix = archive.substr(
        0, archive.size() - (c.platform == "linux-x86_64" ? 7 : 4));
    for (auto &[name, m] : members) {
      (void)m;
      if (name.rfind(prefix + "/", 0) != 0)
        reject("Archive has unexpected top-level root");
    }
    std::map<std::string, std::string> spellings;
    for (const auto &entry : members) {
      const auto &name = entry.first;
      for (size_t end = name.find('/');; end = name.find('/', end + 1)) {
        auto part = name.substr(0, end), folded = part;
        std::transform(folded.begin(), folded.end(), folded.begin(),
                       [](unsigned char c) { return char(std::tolower(c)); });
        auto inserted = spellings.emplace(folded, part);
        if (!inserted.second && inserted.first->second != part)
          reject("Archive directory case collision");
        if (end == std::string::npos)
          break;
        if (members.count(part))
          reject("Archive file is used as a directory");
      }
    }
    auto payload = stage / "payload";
    std::error_code payload_error;
    if (!storage::create_private_directory(payload, payload_error))
      reject("Cannot create extraction directory: " + payload_error.message());
#ifdef _WIN32
    // The system tar may use the legacy code page for its argv paths. Keep its
    // arguments ASCII and pass the private Unicode staging path through the
    // wide CreateProcessW working-directory parameter instead.
    process({path_text(system_tool(L"tar.exe")), "-xf", archive, "-C", "payload"},
            nullptr, false, stage);
#else
    // Every member has already been restricted to ordinary files with exactly
    // 0644 or 0755 modes. Preserve those approved modes even under umask 077;
    // exact post-extraction verification still checks every file.
    process({"/usr/bin/tar", "-xpf", path_text(copy), "-C", path_text(payload)});
#endif
    verify_tree(payload, prefix, members, c, tag, source);
    // Verify bytes a final time immediately before executing, including the
    // exact executable.
    if (digest(read(copy, archive_limit)) != sha)
      reject("Staged installer archive changed");
    verify_tree(payload, prefix, members, c, tag, source);
    auto binary =
        payload / utf8_path(prefix) / utf8_path(binary_path(c.platform));
    std::vector<std::string> arguments{path_text(binary), "update", "--output", path_text(root),
             "--from-version", c.version, "--expect-version", tag,
             "--expect-source", source, "--wait-pid", std::to_string(pid),
             "--relaunch", "--handoff-window"};
    if (restore) {
      const auto previous = previous_snapshot(c, root);
      if (previous.first != text(req, "previous_version") || previous.second != text(req, "previous_receipt_sha256") ||
          digest(read(reference_path(root, cache), 32768)) != text(req, "installer_reference_sha256") ||
          metadata(reference(root, cache), root, c.version) != metadata(req, root, c.version))
        reject("Restore consent or installer reference changed before launch");
      arguments.insert(arguments.end(), {"--restore-previous", "--expect-previous-version", previous.first,
                                        "--expect-previous-receipt", previous.second});
    } else retain_installer(req, root, cache);
    std::uint64_t installer = 0;
    process(arguments, nullptr, true, {}, &installer);
    // The installer now runs from this staging, so it is never removed here. A
    // later launch sweeps it once this recorded owner has exited.
    launched = true;
    std::string unrecorded;
    if (installer)
      (void)record_staging_owner(stage, installer, unrecorded);
    return true;
  } catch (const std::exception &e) {
    error = e.what();
    if (!stage.empty() && !launched) {
      std::error_code ignored;
      fs::remove_all(stage, ignored);
    }
    return false;
  }
}
RestoreOffer restore_offer(const Config &c, const fs::path &root, const fs::path &cache,
                           bool memoized) {
  RestoreOffer offer;
  Memo memo;
  Memo *use = nullptr;
  try {
    private_directory(cache);
    if (memoized) {
      memo = load_memo(cache);
      use = &memo;
    }
    const auto previous = previous_snapshot(c, root, use);
    const auto saved = reference(root, cache);
    verify_cached(c, saved, cache, use);
    offer.version = previous.first;
    offer.previous_receipt_sha256 = previous.second;
    offer.request_json = metadata(saved, root, c.version,
        ",\"action\":\"restore\",\"previous_version\":" + portal::json_string(previous.first) +
        ",\"previous_receipt_sha256\":" + portal::json_string(previous.second) +
        ",\"installer_reference_sha256\":" + portal::json_string(digest(read(reference_path(root, cache), 32768))));
    offer.available = true;
  } catch (const std::exception &e) { offer.error = e.what(); }
  // The memo holds only digests of bytes actually read, never a verdict.
  if (use)
    save_memo(memo);
  return offer;
}
bool prepare_restore(const Config &c, const fs::path &root, const fs::path &cache,
                     const fs::path &request, const RestoreOffer &consented, std::string &error) {
  try {
    // Strict: every byte is hashed again; the startup memo is not consulted.
    const auto fresh = restore_offer(c, root, cache, false);
    if (!consented.available || !fresh.available || consented.version != fresh.version ||
        consented.previous_receipt_sha256 != fresh.previous_receipt_sha256 || consented.request_json != fresh.request_json)
      reject("The previous version or verified installer changed. Open Settings and confirm again.");
    if (!request.is_absolute()) reject("Restore request path must be absolute");
    ancestry(request.parent_path());
    atomic_record(request, fresh.request_json, nullptr);
    return true;
  } catch (const std::exception &e) { error = e.what(); return false; }
}
} // namespace mag::update

#ifdef _WIN32
extern "C" void mag_update_capture_environment(void) {
  auto block = GetEnvironmentStringsW();
  if (!block)
    return;
  const wchar_t *end = block;
  while (*end)
    end += wcslen(end) + 1;
  ++end;
  mag::update::desktop_environment.assign(block, (size_t)(end - block));
  FreeEnvironmentStringsW(block);
}
#endif
